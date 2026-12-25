package dev.liquidglass.core

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapShader
import android.graphics.Canvas
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.Shader
import android.os.SystemClock
import android.util.AttributeSet
import android.view.View
import android.view.ViewGroup
import android.view.ViewTreeObserver
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.ScrollView
import java.lang.ref.WeakReference
import java.util.WeakHashMap
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sqrt

/**
 * Provides BOTH sharp and smoothly gamma-weighted Gaussian-blurred backdrop shaders to descendant
 * and window-overlay Liquid Glass views — matching `engine.ts`'s dual-texture architecture
 * (`uBack` + `uFrostPic`) with ping-pong double buffering so RenderThread never reads a bitmap
 * being overwritten mid-frame.
 *
 * High-performance pipeline:
 * 1. **Static background fast-path** (`topChild` at index 1 over a static child 0): captures child 0
 *    once when dirty (size/theme/style change) and never re-captures or re-blurs during scrolling.
 * 2. **Region-of-Interest (ROI) capture** for floating overlays (`topChild` index >= 2 like
 *    `GlassTabBar`, or compact window overlays like `GlassToaster`): allocates ROI-sized double
 *    buffers padded by `36dp`, clips `sharpCanvas` strictly to the ROI so off-ROI cards are
 *    quick-rejected, blurs only ~10% of screen pixels with a density-calibrated 2-pass gamma blur
 *    at `0.20x` scale, and maps `BitmapShader.setLocalMatrix` pixel-accurately to the ROI origin.
 * 3. **Scroll delta & velocity throttling + debounced settle**: ignores spurious non-scrolling
 *    tree observer events, throttles live ROI capture during slow scroll (`64ms`), skips heavy
 *    mid-fling captures at extreme velocity (capped by `180ms` staleness), and guarantees a crisp
 *    final capture `70ms` after scroll stops.
 * 4. **Zero-walk `findNearest(view)`** backed by a `WeakHashMap<View, WeakReference<GlassBackdropLayout>>`.
 */
class GlassBackdropLayout @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : FrameLayout(context, attrs, defStyleAttr) {

    var captureScale: Float = 0.5f
        set(value) {
            if (field != value) {
                field = value
                markStaticBackgroundDirty()
            }
        }

    /** Target frosted blur sigma in dp (matches `FROSTED.frost = 10` in `glass-surface.tsx`). */
    var frostBlurDp: Float = 10f
        set(value) {
            if (field != value) {
                field = value
                markStaticBackgroundDirty()
            }
        }

    private class CacheEntry(
        val sharpBmps: Array<Bitmap>,
        val sharpCanvases: Array<Canvas>,
        val frostBmps: Array<Bitmap>,
        val frostCanvases: Array<Canvas>,
        var activeSlot: Int = 0,
        var dirty: Boolean = true,
        var frostDirty: Boolean = true,
        var lastCaptureNs: Long = 0L,
        var lastBlurDark: Boolean = false,
        var lastSurfaceColor: Int = 0,
        var roiLeft: Int = 0,
        var roiTop: Int = 0,
        var roiRight: Int = 0,
        var roiBottom: Int = 0,
        var capturedScale: Float = 0.5f
    )

    private class RequesterShaders(
        var sharpBmp: Bitmap,
        var sharpShader: BitmapShader,
        var frostBmp: Bitmap,
        var frostShader: BitmapShader
    )

    private val entries = WeakHashMap<View, CacheEntry>()
    private val roiEntries = WeakHashMap<View, CacheEntry>()
    private val requesterShaders = WeakHashMap<View, RequesterShaders>()
    private var defaultEntry: CacheEntry? = null
    private val shaderMatrix = Matrix()
    private val frostMatrix = Matrix()
    private val tempLoc = IntArray(2)
    private val selfLoc = IntArray(2)
    private val srcRect = Rect()
    private val dstRect = Rect()
    private val filterPaint = Paint(Paint.FILTER_BITMAP_FLAG)
    private var isCapturing = false

    private var scratchPixels: IntArray = IntArray(0)
    private var rA: IntArray = IntArray(0)
    private var gA: IntArray = IntArray(0)
    private var bA: IntArray = IntArray(0)
    private var rB: IntArray = IntArray(0)
    private var gB: IntArray = IntArray(0)
    private var bB: IntArray = IntArray(0)
    private var rCol: IntArray = IntArray(0)
    private var gCol: IntArray = IntArray(0)
    private var bCol: IntArray = IntArray(0)

    private var lastScrollDirtyMs = 0L
    private var lastScrollEventMs = 0L
    private var lastScrollSumX = 0
    private var lastScrollSumY = 0

    private val scrollSettleRunnable = Runnable {
        lastScrollDirtyMs = SystemClock.uptimeMillis()
        markFloatingEntriesDirty()
        invalidateFloatingRequesters()
    }

    private fun computeDirectScrollState(outSums: IntArray): Boolean {
        var sumX = scrollX
        var sumY = scrollY
        var hasDirectScrollable = false
        for (i in 0 until childCount) {
            val c = getChildAt(i)
            if (c.visibility != View.VISIBLE) continue
            sumX += c.scrollX
            sumY += c.scrollY
            if (c is ScrollView ||
                c is HorizontalScrollView ||
                (c is ViewGroup && (c.scrollX != 0 || c.scrollY != 0 ||
                    c.canScrollVertically(1) || c.canScrollVertically(-1) ||
                    c.canScrollHorizontally(1) || c.canScrollHorizontally(-1)))
            ) {
                hasDirectScrollable = true
            }
        }
        outSums[0] = sumX
        outSums[1] = sumY
        return hasDirectScrollable
    }

    private val scrollSumsTmp = IntArray(2)

    private val scrollListener = ViewTreeObserver.OnScrollChangedListener {
        if (!hasFloatingConsumers()) return@OnScrollChangedListener

        val hasDirectScrollable = computeDirectScrollState(scrollSumsTmp)
        val sumX = scrollSumsTmp[0]
        val sumY = scrollSumsTmp[1]

        val now = SystemClock.uptimeMillis()
        val movePx: Int
        if (hasDirectScrollable) {
            movePx = abs(sumX - lastScrollSumX) + abs(sumY - lastScrollSumY)
            if (movePx == 0) return@OnScrollChangedListener
            lastScrollSumX = sumX
            lastScrollSumY = sumY
        } else {
            movePx = 0
        }

        // Always debounce settle so a crisp capture runs shortly after scroll stops.
        removeCallbacks(scrollSettleRunnable)
        postDelayed(scrollSettleRunnable, SCROLL_SETTLE_MS)

        val elapsed = now - lastScrollDirtyMs
        val shouldRefreshNow = if (hasDirectScrollable) {
            val stepDt = (now - lastScrollEventMs).coerceAtLeast(8L)
            val density = resources.displayMetrics.density.coerceAtLeast(1f)
            val speedDpPerSec = (movePx / density) * (1000f / stepDt)
            if (speedDpPerSec >= FAST_SCROLL_SKIP_DP_PER_SEC) {
                elapsed >= FAST_SCROLL_MAX_STALE_MS
            } else {
                elapsed >= SCROLL_THROTTLE_MS
            }
        } else {
            elapsed >= SCROLL_THROTTLE_MS
        }
        lastScrollEventMs = now

        if (shouldRefreshNow) {
            lastScrollDirtyMs = now
            markFloatingEntriesDirty()
            invalidateFloatingRequesters()
        }
    }

    private var staticBgDirty = true

    private val themeListener: () -> Unit = {
        markStaticBackgroundDirty()
        invalidate()
    }

    /**
     * Marks the static background layer (child 0) dirty in addition to all floating/overlay layers.
     * Invoked when child 0's content or backdrop sampling parameters change (backdrop style, theme,
     * size, captureScale, or frostBlurDp).
     */
    fun markStaticBackgroundDirty() {
        staticBgDirty = true
        markAllEntriesDirty()
    }

    private fun markAllEntriesDirty() {
        defaultEntry?.let { it.dirty = true; it.frostDirty = true }
        for (entry in entries.values) {
            entry.dirty = true
            entry.frostDirty = true
        }
        for (entry in roiEntries.values) {
            entry.dirty = true
            entry.frostDirty = true
        }
    }

    /**
     * Marks floating/overlay backdrop caches dirty (e.g. on page/tab content rebuild) without
     * redundantly re-capturing and re-blurring an unchanged static background layer (child 0).
     */
    fun markBackdropDirty() {
        if (!isStaticBackground()) {
            staticBgDirty = true
            markAllEntriesDirty()
            return
        }
        defaultEntry?.let { it.dirty = true; it.frostDirty = true }
        for (entry in roiEntries.values) {
            entry.dirty = true
            entry.frostDirty = true
        }
        for ((key, entry) in entries) {
            val idx = indexOfChild(key)
            if (idx != 1 || staticBgDirty) {
                entry.dirty = true
                entry.frostDirty = true
            }
        }
    }

    private fun isStaticBackground(): Boolean {
        if (childCount == 0) return false
        val bg = getChildAt(0)
        return bg !is ViewGroup && bg.scrollX == 0 && bg.scrollY == 0
    }

    private fun hasFloatingConsumers(): Boolean {
        if (roiEntries.isNotEmpty() || defaultEntry != null) return true
        val staticBg = isStaticBackground()
        if (!staticBg && entries.isNotEmpty()) return true
        for (key in entries.keys) {
            val idx = indexOfChild(key)
            if (idx > 1 || idx < 0) return true
        }
        return false
    }

    /**
     * Marks entries dirty for views that sit *above* scrollable content (overlays + top-level
     * floating siblings like `GlassTabBar`), without redundantly re-blurring a static background
     * layer (child 0) when a nested `ScrollView` scrolls.
     */
    private fun markFloatingEntriesDirty() {
        defaultEntry?.let { it.dirty = true; it.frostDirty = true }
        for (entry in roiEntries.values) {
            entry.dirty = true
            entry.frostDirty = true
        }
        val staticBg = isStaticBackground()
        for ((key, entry) in entries) {
            val idx = indexOfChild(key)
            if (!staticBg || idx > 1 || idx < 0) {
                entry.dirty = true
                entry.frostDirty = true
            }
        }
    }

    /**
     * Invalidates only floating glass views that actively consume scrolled backdrop layers
     * (skipping static non-glass sibling views such as scrims).
     */
    private fun invalidateFloatingRequesters() {
        for (requester in roiEntries.keys) {
            if (requester.isAttachedToWindow && requester.isShown) {
                requester.invalidate()
            }
        }
        val staticBg = isStaticBackground()
        for (key in entries.keys) {
            val idx = indexOfChild(key)
            if ((!staticBg || idx > 1 || idx < 0) && key.isAttachedToWindow && key.isShown) {
                key.invalidate()
            }
        }
        if (defaultEntry != null) {
            for (requester in requesterShaders.keys) {
                if (requester.isAttachedToWindow && requester.isShown && topChildFor(requester) == null) {
                    requester.invalidate()
                }
            }
        }
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        computeDirectScrollState(scrollSumsTmp)
        lastScrollSumX = scrollSumsTmp[0]
        lastScrollSumY = scrollSumsTmp[1]
        lastScrollEventMs = SystemClock.uptimeMillis()
        GlassConfig.addThemeListener(themeListener)
        viewTreeObserver.addOnScrollChangedListener(scrollListener)
    }

    override fun onDetachedFromWindow() {
        removeCallbacks(scrollSettleRunnable)
        lastScrollSumX = 0
        lastScrollSumY = 0
        GlassConfig.removeThemeListener(themeListener)
        if (viewTreeObserver.isAlive) {
            viewTreeObserver.removeOnScrollChangedListener(scrollListener)
        }
        releaseAll()
        super.onDetachedFromWindow()
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        if (w <= 0 || h <= 0) releaseAll() else markStaticBackgroundDirty()
    }

    override fun onScrollChanged(l: Int, t: Int, oldl: Int, oldt: Int) {
        super.onScrollChanged(l, t, oldl, oldt)
        markStaticBackgroundDirty()
    }

    override fun onViewAdded(child: View?) {
        super.onViewAdded(child)
        if (childCount <= 1 || (child != null && indexOfChild(child) == 0)) {
            markStaticBackgroundDirty()
        }
    }

    override fun onViewRemoved(child: View?) {
        super.onViewRemoved(child)
        if (childCount == 0) {
            staticBgDirty = true
        }
    }

    private fun topChildFor(target: View?): View? {
        if (target == null) return null
        var cur: View? = target
        while (cur != null) {
            val p = cur.parent
            if (p === this) return cur
            cur = if (p is View) p else null
        }
        return null
    }

    data class BackdropPair(
        val sharp: BitmapShader,
        val frost: BitmapShader,
        val isFullScreen: Boolean = true
    )

    /**
     * Returns both sharp and silky gamma-blurred backdrop shaders mapped into [requester]'s local
     * space. Each layer ping-pongs between double-buffered bitmaps so RenderThread never reads
     * pixels being overwritten mid-frame, and each requester keeps its own [BitmapShader]
     * instances so [BitmapShader.setLocalMatrix] never collides across sibling views.
     */
    fun getBackdropPairFor(requester: View, forceRefresh: Boolean = false): BackdropPair? {
        if (isCapturing || width <= 0 || height <= 0) return null
        val scale = captureScale.coerceIn(0.25f, 0.75f)
        val fScale = FROST_SCALE
        val density = resources.displayMetrics.density.coerceAtLeast(1f)
        val palette = GlassConfig.palette
        val isDark = palette.isDark
        val surfaceColor = palette.surface
        val nowNs = System.nanoTime()

        getLocationInWindow(selfLoc)
        requester.getLocationInWindow(tempLoc)
        val dx = (selfLoc[0] - tempLoc[0]).toFloat()
        val dy = (selfLoc[1] - tempLoc[1]).toFloat()

        val topChild = topChildFor(requester)
        val topIdx = if (topChild == null) -1 else indexOfChild(topChild)
        val isFloatingOverlay = topChild == null || topIdx >= 2

        val entry: CacheEntry
        val shouldCapture: Boolean
        val effectiveScale: Float
        val captureLeft: Int
        val captureTop: Int
        val captureRight: Int
        val captureBottom: Int

        if (isFloatingOverlay && requester.width > 0 && requester.height > 0) {
            val reqLeft = tempLoc[0] - selfLoc[0]
            val reqTop = tempLoc[1] - selfLoc[1]
            val reqW = (requester.width * requester.scaleX).roundToInt().coerceAtLeast(1)
            val reqH = (requester.height * requester.scaleY).roundToInt().coerceAtLeast(1)
            val reqRight = reqLeft + reqW
            val reqBottom = reqTop + reqH

            val marginPx = (ROI_MARGIN_DP * density).roundToInt()
            val desiredLeft = (reqLeft - marginPx).coerceIn(0, maxOf(0, width - 1))
            val desiredTop = (reqTop - marginPx).coerceIn(0, maxOf(0, height - 1))
            val desiredRight = (reqRight + marginPx).coerceIn(desiredLeft + 1, width)
            val desiredBottom = (reqBottom + marginPx).coerceIn(desiredTop + 1, height)

            val coversFullLayout = (desiredRight - desiredLeft) >= width - 4 &&
                (desiredBottom - desiredTop) >= height - 4

            if (coversFullLayout) {
                effectiveScale = scale
                val bw = maxOf(1, ceil(width * effectiveScale).toInt())
                val bh = maxOf(1, ceil(height * effectiveScale).toInt())
                val fw = maxOf(1, (width * fScale).roundToInt())
                val fh = maxOf(1, (height * fScale).roundToInt())
                entry = ensureEntry(topChild, bw, bh, fw, fh)
                captureLeft = 0
                captureTop = 0
                captureRight = width
                captureBottom = height
                shouldCapture = entry.dirty ||
                    entry.capturedScale != effectiveScale ||
                    entry.lastSurfaceColor != surfaceColor ||
                    (forceRefresh && (nowNs - entry.lastCaptureNs >= 10_000_000L))
            } else {
                effectiveScale = minOf(scale, ROI_SHARP_SCALE)
                val existingRoi = roiEntries[requester]
                val minMarginPx = (ROI_MIN_MARGIN_DP * density).roundToInt()
                val needLeft = (reqLeft - minMarginPx).coerceIn(0, maxOf(0, width - 1))
                val needTop = (reqTop - minMarginPx).coerceIn(0, maxOf(0, height - 1))
                val needRight = (reqRight + minMarginPx).coerceIn(needLeft + 1, width)
                val needBottom = (reqBottom + minMarginPx).coerceIn(needTop + 1, height)

                val roiContainsRequester = existingRoi != null &&
                    !existingRoi.sharpBmps[0].isRecycled &&
                    !existingRoi.sharpBmps[1].isRecycled &&
                    !existingRoi.frostBmps[0].isRecycled &&
                    !existingRoi.frostBmps[1].isRecycled &&
                    existingRoi.roiLeft <= needLeft &&
                    existingRoi.roiTop <= needTop &&
                    existingRoi.roiRight >= needRight &&
                    existingRoi.roiBottom >= needBottom

                val needsRecapture = existingRoi == null ||
                    existingRoi.dirty ||
                    existingRoi.capturedScale != effectiveScale ||
                    existingRoi.lastSurfaceColor != surfaceColor ||
                    !roiContainsRequester ||
                    (forceRefresh && (nowNs - existingRoi.lastCaptureNs >= 10_000_000L))

                if (!needsRecapture && existingRoi != null) {
                    entry = existingRoi
                    captureLeft = existingRoi.roiLeft
                    captureTop = existingRoi.roiTop
                    captureRight = existingRoi.roiRight
                    captureBottom = existingRoi.roiBottom
                    shouldCapture = false
                } else {
                    val roiW = (desiredRight - desiredLeft).coerceAtLeast(1)
                    val roiH = (desiredBottom - desiredTop).coerceAtLeast(1)
                    val bw = maxOf(1, ceil(roiW * effectiveScale).toInt())
                    val bh = maxOf(1, ceil(roiH * effectiveScale).toInt())
                    val fw = maxOf(1, (roiW * fScale).roundToInt())
                    val fh = maxOf(1, (roiH * fScale).roundToInt())
                    entry = ensureRoiEntry(requester, bw, bh, fw, fh)
                    captureLeft = desiredLeft
                    captureTop = desiredTop
                    captureRight = desiredRight
                    captureBottom = desiredBottom
                    shouldCapture = true
                }
            }
        } else {
            // Static background fast-path (e.g. child 1 ScrollView over static child 0) and full-layout fallback.
            effectiveScale = scale
            val bw = maxOf(1, ceil(width * effectiveScale).toInt())
            val bh = maxOf(1, ceil(height * effectiveScale).toInt())
            val fw = maxOf(1, (width * fScale).roundToInt())
            val fh = maxOf(1, (height * fScale).roundToInt())
            entry = ensureEntry(topChild, bw, bh, fw, fh)
            captureLeft = 0
            captureTop = 0
            captureRight = width
            captureBottom = height
            shouldCapture = entry.dirty ||
                (topIdx == 1 && staticBgDirty) ||
                entry.capturedScale != effectiveScale ||
                entry.lastSurfaceColor != surfaceColor ||
                (forceRefresh && (nowNs - entry.lastCaptureNs >= 10_000_000L))
        }

        if (shouldCapture) {
            // Ping-pong to the off-duty buffer so any in-flight RenderThread display list keeps its pixels intact.
            val nextSlot = (entry.activeSlot + 1) and 1
            val sharpBmp = entry.sharpBmps[nextSlot]
            val sharpCanvas = entry.sharpCanvases[nextSlot]
            sharpBmp.eraseColor(surfaceColor)
            val saveCount = sharpCanvas.save()
            sharpCanvas.scale(effectiveScale, effectiveScale)
            if (captureLeft != 0 || captureTop != 0) {
                sharpCanvas.translate(-captureLeft.toFloat(), -captureTop.toFloat())
            }
            isCapturing = true
            try {
                background?.draw(sharpCanvas)
                val limitIdx = if (topChild == null || topIdx < 0) childCount else topIdx
                for (i in 0 until limitIdx) {
                    val child = getChildAt(i)
                    if (child.visibility != View.VISIBLE || child === topChild || child.alpha <= 0.001f) {
                        continue
                    }
                    val simpleTransform = child.scaleX == 1f && child.scaleY == 1f && child.rotation == 0f
                    if (simpleTransform) {
                        val cLeft = child.left + child.translationX
                        val cTop = child.top + child.translationY
                        val cRight = cLeft + child.width
                        val cBottom = cTop + child.height
                        if (cRight <= captureLeft || cLeft >= captureRight || cBottom <= captureTop || cTop >= captureBottom) {
                            continue
                        }
                        val childSave = sharpCanvas.save()
                        sharpCanvas.clipRect(cLeft, cTop, cRight, cBottom)
                        val tx = cLeft - child.scrollX
                        val ty = cTop - child.scrollY
                        if (tx != 0f || ty != 0f) {
                            sharpCanvas.translate(tx, ty)
                        }
                        child.draw(sharpCanvas)
                        sharpCanvas.restoreToCount(childSave)
                    } else {
                        val childSave = sharpCanvas.save()
                        if (child.left != 0 || child.top != 0) {
                            sharpCanvas.translate(child.left.toFloat(), child.top.toFloat())
                        }
                        sharpCanvas.concat(child.matrix)
                        sharpCanvas.clipRect(0, 0, child.width, child.height)
                        if (child.scrollX != 0 || child.scrollY != 0) {
                            sharpCanvas.translate(-child.scrollX.toFloat(), -child.scrollY.toFloat())
                        }
                        child.draw(sharpCanvas)
                        sharpCanvas.restoreToCount(childSave)
                    }
                }
            } finally {
                isCapturing = false
                sharpCanvas.restoreToCount(saveCount)
            }
            entry.activeSlot = nextSlot
            entry.dirty = false
            entry.frostDirty = true
            entry.lastCaptureNs = nowNs
            entry.lastSurfaceColor = surfaceColor
            entry.roiLeft = captureLeft
            entry.roiTop = captureTop
            entry.roiRight = captureRight
            entry.roiBottom = captureBottom
            entry.capturedScale = effectiveScale
            if (topIdx == 1 && isStaticBackground()) {
                staticBgDirty = false
            }
        }

        val slot = entry.activeSlot
        val activeSharp = entry.sharpBmps[slot]
        val activeFrost = entry.frostBmps[slot]

        if (entry.frostDirty || entry.lastBlurDark != isDark) {
            val fc = entry.frostCanvases[slot]
            srcRect.set(0, 0, activeSharp.width, activeSharp.height)
            dstRect.set(0, 0, activeFrost.width, activeFrost.height)
            fc.drawBitmap(activeSharp, srcRect, dstRect, filterPaint)
            // Density-calibrated 2-pass separable box blur matching `FROSTED.frost = 10` CSS px:
            // variance = 2 * ((2R+1)^2 - 1) / 12  =>  (2R+1)^2 = 6 * sigmaSmall^2 + 1
            val sigmaSmall = (frostBlurDp * density * fScale).coerceAtLeast(0.5f)
            val radius = ((sqrt(6.0 * sigmaSmall * sigmaSmall + 1.0) - 1.0) * 0.5).roundToInt().coerceIn(1, 14)
            fastGammaBoxBlur(activeFrost, radius = radius, passes = 2, isDark = isDark)
            entry.frostDirty = false
            entry.lastBlurDark = isDark
        }

        val shaders = ensureRequesterShaders(requester, activeSharp, activeFrost)
        val actualScale = entry.capturedScale
        val originDx = dx + entry.roiLeft
        val originDy = dy + entry.roiTop

        shaderMatrix.reset()
        shaderMatrix.setScale(1f / actualScale, 1f / actualScale)
        shaderMatrix.postTranslate(originDx, originDy)
        shaders.sharpShader.setLocalMatrix(shaderMatrix)

        val frostScaleX = (activeSharp.width / actualScale) / activeFrost.width.toFloat()
        val frostScaleY = (activeSharp.height / actualScale) / activeFrost.height.toFloat()
        frostMatrix.reset()
        frostMatrix.setScale(frostScaleX, frostScaleY)
        frostMatrix.postTranslate(originDx, originDy)
        shaders.frostShader.setLocalMatrix(frostMatrix)

        return BackdropPair(shaders.sharpShader, shaders.frostShader, isFullScreen = true)
    }

    /** Convenience wrapper for callers that only need the sharp texture. */
    fun getBackdropShaderFor(requester: View, forceRefresh: Boolean = false): BitmapShader? =
        getBackdropPairFor(requester, forceRefresh)?.sharp

    /**
     * Separable O(W*H) 2-pass gamma-weighted box blur approximating a true Gaussian sigma with:
     * - Exact `FROSTED` gamma weighting (`gamma = 1.4` light / `0.8` dark per `glass-surface.tsx`)
     * - 12-bit intermediate precision (`0..4095`) and exact fixed-point division (zero integer
     *   truncation darkening, zero per-pixel integer division instructions)
     * - Cache-friendly row-major vertical sweep.
     */
    private fun fastGammaBoxBlur(bmp: Bitmap, radius: Int, passes: Int, isDark: Boolean) {
        val w = bmp.width
        val h = bmp.height
        val count = w * h
        if (w <= 2 || h <= 2 || radius <= 0) return

        if (scratchPixels.size < count) {
            scratchPixels = IntArray(count)
            rA = IntArray(count); gA = IntArray(count); bA = IntArray(count)
            rB = IntArray(count); gB = IntArray(count); bB = IntArray(count)
        }
        if (rCol.size < w) {
            rCol = IntArray(w); gCol = IntArray(w); bCol = IntArray(w)
        }
        val pixels = scratchPixels
        bmp.getPixels(pixels, 0, w, 0, 0, w, h)

        val toLut = if (isDark) DARK_TO_GAMMA else LIGHT_TO_GAMMA
        val fromLut = if (isDark) DARK_FROM_GAMMA else LIGHT_FROM_GAMMA

        for (i in 0 until count) {
            val c = pixels[i]
            rA[i] = toLut[(c shr 16) and 0xFF]
            gA[i] = toLut[(c shr 8) and 0xFF]
            bA[i] = toLut[c and 0xFF]
        }

        val div = radius * 2 + 1
        val halfDiv = div ushr 1
        // Exact ceiling reciprocal for 22-bit shift: bit-identical to `(sum + halfDiv) / div`
        // for all `div in 3..29` and `sum in 0..div*4095`.
        val invDiv = ((1L shl 22) + (div - 1L)) / div
        val initMul = radius + 1
        val wm1 = w - 1
        val hm1 = h - 1

        repeat(passes) {
            // Horizontal pass: A -> B
            for (y in 0 until h) {
                val rowOff = y * w
                var rSum = rA[rowOff] * initMul
                var gSum = gA[rowOff] * initMul
                var bSum = bA[rowOff] * initMul
                for (i in 1..radius) {
                    val idx = rowOff + if (i > wm1) wm1 else i
                    rSum += rA[idx]; gSum += gA[idx]; bSum += bA[idx]
                }
                for (x in 0 until w) {
                    val dstIdx = rowOff + x
                    rB[dstIdx] = (((rSum + halfDiv).toLong() * invDiv) ushr 22).toInt()
                    gB[dstIdx] = (((gSum + halfDiv).toLong() * invDiv) ushr 22).toInt()
                    bB[dstIdx] = (((bSum + halfDiv).toLong() * invDiv) ushr 22).toInt()
                    val ox = x - radius
                    val ix = x + radius + 1
                    val outIdx = rowOff + if (ox < 0) 0 else if (ox > wm1) wm1 else ox
                    val inIdx = rowOff + if (ix > wm1) wm1 else ix
                    rSum += rA[inIdx] - rA[outIdx]
                    gSum += gA[inIdx] - gA[outIdx]
                    bSum += bA[inIdx] - bA[outIdx]
                }
            }
            // Row-major vertical pass: B -> A (sequential L1 cache access)
            for (x in 0 until w) {
                rCol[x] = rB[x] * initMul
                gCol[x] = gB[x] * initMul
                bCol[x] = bB[x] * initMul
            }
            for (i in 1..radius) {
                val rowOff = (if (i > hm1) hm1 else i) * w
                for (x in 0 until w) {
                    rCol[x] += rB[rowOff + x]
                    gCol[x] += gB[rowOff + x]
                    bCol[x] += bB[rowOff + x]
                }
            }
            for (y in 0 until h) {
                val dstOff = y * w
                val oy = y - radius
                val iy = y + radius + 1
                val outOff = (if (oy < 0) 0 else if (oy > hm1) hm1 else oy) * w
                val inOff = (if (iy > hm1) hm1 else iy) * w
                for (x in 0 until w) {
                    val dstIdx = dstOff + x
                    rA[dstIdx] = (((rCol[x] + halfDiv).toLong() * invDiv) ushr 22).toInt()
                    gA[dstIdx] = (((gCol[x] + halfDiv).toLong() * invDiv) ushr 22).toInt()
                    bA[dstIdx] = (((bCol[x] + halfDiv).toLong() * invDiv) ushr 22).toInt()
                    rCol[x] += rB[inOff + x] - rB[outOff + x]
                    gCol[x] += gB[inOff + x] - gB[outOff + x]
                    bCol[x] += bB[inOff + x] - bB[outOff + x]
                }
            }
        }

        for (i in 0 until count) {
            val r = fromLut[rA[i].coerceIn(0, 4095)]
            val g = fromLut[gA[i].coerceIn(0, 4095)]
            val b = fromLut[bA[i].coerceIn(0, 4095)]
            pixels[i] = (0xFF shl 24) or (r shl 16) or (g shl 8) or b
        }
        bmp.setPixels(pixels, 0, w, 0, 0, w, h)
    }

    /** Captures a fresh snapshot of this layout for `GlassSweep`. */
    fun captureFullSnapshot(scaleFactor: Float = 0.5f): Bitmap? {
        if (isCapturing || width <= 0 || height <= 0) return null
        val s = scaleFactor.coerceIn(0.25f, 1f)
        val bmp = Bitmap.createBitmap(
            maxOf(1, (width * s).toInt()),
            maxOf(1, (height * s).toInt()),
            Bitmap.Config.ARGB_8888
        )
        val c = Canvas(bmp)
        c.scale(s, s)
        isCapturing = true
        try {
            draw(c)
        } finally {
            isCapturing = false
        }
        return bmp
    }

    private fun ensureRequesterShaders(
        requester: View,
        sharpBmp: Bitmap,
        frostBmp: Bitmap
    ): RequesterShaders {
        val existing = requesterShaders[requester]
        if (existing != null && existing.sharpBmp === sharpBmp && existing.frostBmp === frostBmp) {
            return existing
        }
        val created = RequesterShaders(
            sharpBmp = sharpBmp,
            sharpShader = BitmapShader(sharpBmp, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP),
            frostBmp = frostBmp,
            frostShader = BitmapShader(frostBmp, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP)
        )
        requesterShaders[requester] = created
        return created
    }

    private fun createCacheEntry(bw: Int, bh: Int, fw: Int, fh: Int): CacheEntry {
        val sharp0 = Bitmap.createBitmap(bw, bh, Bitmap.Config.ARGB_8888)
        val sharp1 = Bitmap.createBitmap(bw, bh, Bitmap.Config.ARGB_8888)
        val frost0 = Bitmap.createBitmap(fw, fh, Bitmap.Config.ARGB_8888)
        val frost1 = Bitmap.createBitmap(fw, fh, Bitmap.Config.ARGB_8888)
        return CacheEntry(
            sharpBmps = arrayOf(sharp0, sharp1),
            sharpCanvases = arrayOf(Canvas(sharp0), Canvas(sharp1)),
            frostBmps = arrayOf(frost0, frost1),
            frostCanvases = arrayOf(Canvas(frost0), Canvas(frost1)),
            activeSlot = 0,
            dirty = true,
            frostDirty = true
        )
    }

    private fun isEntryCompatible(entry: CacheEntry?, bw: Int, bh: Int, fw: Int, fh: Int): Boolean =
        entry != null &&
            !entry.sharpBmps[0].isRecycled && !entry.sharpBmps[1].isRecycled &&
            entry.sharpBmps[0].width == bw && entry.sharpBmps[0].height == bh &&
            !entry.frostBmps[0].isRecycled && !entry.frostBmps[1].isRecycled &&
            entry.frostBmps[0].width == fw && entry.frostBmps[0].height == fh

    private fun ensureEntry(key: View?, bw: Int, bh: Int, fw: Int, fh: Int): CacheEntry {
        val existing = if (key == null) defaultEntry else entries[key]
        if (isEntryCompatible(existing, bw, bh, fw, fh)) return existing!!
        val created = createCacheEntry(bw, bh, fw, fh)
        if (key == null) defaultEntry = created else entries[key] = created
        return created
    }

    private fun ensureRoiEntry(requester: View, bw: Int, bh: Int, fw: Int, fh: Int): CacheEntry {
        val existing = roiEntries[requester]
        if (isEntryCompatible(existing, bw, bh, fw, fh)) return existing!!
        val created = createCacheEntry(bw, bh, fw, fh)
        roiEntries[requester] = created
        return created
    }

    private fun releaseAll() {
        // Never call Bitmap.recycle() here; drop references so HWUI RenderThread finishes safely.
        staticBgDirty = true
        defaultEntry = null
        entries.clear()
        roiEntries.clear()
        requesterShaders.clear()
        scratchPixels = IntArray(0)
        rA = IntArray(0); gA = IntArray(0); bA = IntArray(0)
        rB = IntArray(0); gB = IntArray(0); bB = IntArray(0)
        rCol = IntArray(0); gCol = IntArray(0); bCol = IntArray(0)
    }

    companion object {
        private const val FROST_SCALE = 0.20f
        private const val ROI_SHARP_SCALE = 0.33f
        private const val ROI_MARGIN_DP = 36f
        private const val ROI_MIN_MARGIN_DP = 12f
        private const val SCROLL_THROTTLE_MS = 80L
        private const val SCROLL_SETTLE_MS = 70L
        private const val FAST_SCROLL_SKIP_DP_PER_SEC = 850f
        private const val FAST_SCROLL_MAX_STALE_MS = 180L

        private val nearestCache = WeakHashMap<View, WeakReference<GlassBackdropLayout>>()

        // Precomputed gamma LUTs matching `FROSTED.light.gamma = 1.4` and `FROSTED.dark.gamma = 0.8`.
        private val LIGHT_TO_GAMMA = IntArray(256) { i ->
            ((i / 255.0).pow(1.4) * 4095.0 + 0.5).toInt().coerceIn(0, 4095)
        }
        private val LIGHT_FROM_GAMMA = IntArray(4096) { j ->
            ((j / 4095.0).pow(1.0 / 1.4) * 255.0 + 0.5).toInt().coerceIn(0, 255)
        }
        private val DARK_TO_GAMMA = IntArray(256) { i ->
            ((i / 255.0).pow(0.8) * 4095.0 + 0.5).toInt().coerceIn(0, 4095)
        }
        private val DARK_FROM_GAMMA = IntArray(4096) { j ->
            ((j / 4095.0).pow(1.0 / 0.8) * 255.0 + 0.5).toInt().coerceIn(0, 255)
        }

        /**
         * Finds the nearest ancestor [GlassBackdropLayout], or falls back to searching the window's
         * `rootView` so window-level overlays (`GlassDialogOverlay`, `GlassToaster`, `GlassPopupOverlay`)
         * and their child glass controls get full AGSL frosted backdrops instead of Canvas2D fallback.
         *
         * Uses a zero-walk `WeakHashMap<View, WeakReference<GlassBackdropLayout>>` cache validated
         * against `windowToken` and `isAttachedToWindow` so callers never traverse the View tree
         * repeatedly on every frame.
         */
        fun findNearest(view: View): GlassBackdropLayout? {
            val token = view.windowToken
            if (token != null) {
                val cached = nearestCache[view]?.get()
                if (cached != null && cached.isAttachedToWindow && cached.windowToken === token) {
                    return cached
                }
            }
            var p = view.parent
            while (p is ViewGroup) {
                if (p is GlassBackdropLayout) {
                    if (token != null) nearestCache[view] = WeakReference(p)
                    return p
                }
                p = p.parent
            }
            val root = view.rootView as? ViewGroup ?: return null
            val found = findInTree(root)
            if (found != null && token != null) {
                nearestCache[view] = WeakReference(found)
            }
            return found
        }

        private fun findInTree(vg: ViewGroup): GlassBackdropLayout? {
            if (vg is GlassBackdropLayout) return vg
            for (i in 0 until vg.childCount) {
                val child = vg.getChildAt(i)
                if (child is GlassBackdropLayout) return child
                if (child is ViewGroup) {
                    val found = findInTree(child)
                    if (found != null) return found
                }
            }
            return null
        }
    }
}
