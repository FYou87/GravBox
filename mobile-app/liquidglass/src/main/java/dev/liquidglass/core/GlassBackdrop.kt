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
import java.util.WeakHashMap
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sqrt

/**
 * Provides BOTH sharp and smoothly gamma-weighted Gaussian-blurred backdrop shaders to descendant
 * and window-overlay Liquid Glass views — matching `engine.ts`'s dual-texture architecture
 * (`uBack` + `uFrostPic`) with ping-pong double buffering so RenderThread never reads a bitmap
 * being overwritten mid-frame.
 */
class GlassBackdropLayout @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : FrameLayout(context, attrs, defStyleAttr) {

    var captureScale: Float = 0.5f

    /** Target frosted blur sigma in dp (matches `FROSTED.frost = 10` in `glass-surface.tsx`). */
    var frostBlurDp: Float = 10f
        set(value) {
            if (field != value) {
                field = value
                markBackdropDirty()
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
        var lastBlurDark: Boolean = false
    )

    private class RequesterShaders(
        var sharpBmp: Bitmap,
        var sharpShader: BitmapShader,
        var frostBmp: Bitmap,
        var frostShader: BitmapShader
    )

    private val entries = WeakHashMap<View, CacheEntry>()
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

    private var lastScrollDirtyMs = 0L
    private var scrollSettleScheduled = false
    private val scrollSettleRunnable = Runnable {
        scrollSettleScheduled = false
        markFloatingEntriesDirty()
        invalidateFloatingChildren()
    }

    private val scrollListener = ViewTreeObserver.OnScrollChangedListener {
        val now = SystemClock.uptimeMillis()
        if (now - lastScrollDirtyMs >= 32L) {
            lastScrollDirtyMs = now
            markFloatingEntriesDirty()
            invalidateFloatingChildren()
        }
        if (!scrollSettleScheduled) {
            scrollSettleScheduled = true
            postDelayed(scrollSettleRunnable, 90L)
        }
    }

    private val themeListener: () -> Unit = {
        markBackdropDirty()
        invalidate()
    }

    fun markBackdropDirty() {
        defaultEntry?.let { it.dirty = true; it.frostDirty = true }
        for (entry in entries.values) {
            entry.dirty = true
            entry.frostDirty = true
        }
    }

    /**
     * Marks entries dirty for views that sit *above* scrollable content (overlays + top-level
     * floating siblings like `GlassTabBar`), without redundantly re-blurring a static background
     * layer (child 0) when a nested `ScrollView` scrolls.
     */
    private fun markFloatingEntriesDirty() {
        defaultEntry?.let { it.dirty = true; it.frostDirty = true }
        val staticBg = childCount > 0 && getChildAt(0).let { it !is ViewGroup && it.scrollX == 0 && it.scrollY == 0 }
        for ((key, entry) in entries) {
            val idx = indexOfChild(key)
            if (!staticBg || idx > 1 || idx < 0) {
                entry.dirty = true
                entry.frostDirty = true
            }
        }
    }

    private fun invalidateFloatingChildren() {
        for (i in 2 until childCount) {
            getChildAt(i).invalidate()
        }
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        GlassConfig.addThemeListener(themeListener)
        viewTreeObserver.addOnScrollChangedListener(scrollListener)
    }

    override fun onDetachedFromWindow() {
        removeCallbacks(scrollSettleRunnable)
        scrollSettleScheduled = false
        GlassConfig.removeThemeListener(themeListener)
        if (viewTreeObserver.isAlive) {
            viewTreeObserver.removeOnScrollChangedListener(scrollListener)
        }
        releaseAll()
        super.onDetachedFromWindow()
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        if (w <= 0 || h <= 0) releaseAll() else markBackdropDirty()
    }

    override fun onScrollChanged(l: Int, t: Int, oldl: Int, oldt: Int) {
        super.onScrollChanged(l, t, oldl, oldt)
        markBackdropDirty()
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
     * space. Each top-level child branch ping-pongs between double-buffered bitmaps so RenderThread
     * never reads pixels being overwritten mid-frame, and each requester keeps its own
     * [BitmapShader] instances so [BitmapShader.setLocalMatrix] never collides across sibling views.
     */
    fun getBackdropPairFor(requester: View, forceRefresh: Boolean = false): BackdropPair? {
        if (isCapturing || width <= 0 || height <= 0) return null
        val scale = captureScale.coerceIn(0.25f, 0.75f)
        val bw = maxOf(1, (width * scale).toInt())
        val bh = maxOf(1, (height * scale).toInt())
        val fScale = 0.25f
        val fw = maxOf(1, (width * fScale).toInt())
        val fh = maxOf(1, (height * fScale).toInt())

        val topChild = topChildFor(requester)
        val entry = ensureEntry(topChild, bw, bh, fw, fh)
        val nowNs = System.nanoTime()
        val isDark = GlassConfig.palette.isDark
        val shouldCapture = entry.dirty || (forceRefresh && (nowNs - entry.lastCaptureNs >= 10_000_000L))

        if (shouldCapture) {
            // Ping-pong to the off-duty buffer so any in-flight RenderThread display list keeps its pixels intact.
            val nextSlot = (entry.activeSlot + 1) and 1
            val sharpBmp = entry.sharpBmps[nextSlot]
            val sharpCanvas = entry.sharpCanvases[nextSlot]
            sharpBmp.eraseColor(GlassConfig.palette.surface)
            val saveCount = sharpCanvas.save()
            sharpCanvas.scale(scale, scale)
            isCapturing = true
            try {
                background?.draw(sharpCanvas)
                val limitIdx = if (topChild == null) childCount else indexOfChild(topChild).let { if (it < 0) childCount else it }
                for (i in 0 until limitIdx) {
                    val child = getChildAt(i)
                    if (child.visibility == View.VISIBLE && child !== topChild) {
                        child.draw(sharpCanvas)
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
        }

        val slot = entry.activeSlot
        val activeSharp = entry.sharpBmps[slot]
        val activeFrost = entry.frostBmps[slot]

        if (entry.frostDirty || entry.lastBlurDark != isDark) {
            val fc = entry.frostCanvases[slot]
            srcRect.set(0, 0, activeSharp.width, activeSharp.height)
            dstRect.set(0, 0, fw, fh)
            fc.drawBitmap(activeSharp, srcRect, dstRect, filterPaint)
            // Density-calibrated 3-pass separable box blur matching `FROSTED.frost = 10` CSS px:
            // variance = passes * ((2R+1)^2 - 1) / 12  =>  (2R+1)^2 = 4 * sigmaSmall^2 + 1
            val density = resources.displayMetrics.density
            val sigmaSmall = (frostBlurDp * density * fScale).coerceAtLeast(0.5f)
            val radius = ((sqrt((4.0 * sigmaSmall * sigmaSmall + 1.0)) - 1.0) * 0.5).roundToInt().coerceIn(1, 14)
            fastGammaBoxBlur(activeFrost, radius = radius, passes = 3, isDark = isDark)
            entry.frostDirty = false
            entry.lastBlurDark = isDark
        }

        val shaders = ensureRequesterShaders(requester, activeSharp, activeFrost)

        getLocationInWindow(selfLoc)
        requester.getLocationInWindow(tempLoc)
        val dx = (selfLoc[0] - tempLoc[0]).toFloat()
        val dy = (selfLoc[1] - tempLoc[1]).toFloat()

        shaderMatrix.reset()
        shaderMatrix.setScale(1f / scale, 1f / scale)
        shaderMatrix.postTranslate(dx, dy)
        shaders.sharpShader.setLocalMatrix(shaderMatrix)

        frostMatrix.reset()
        frostMatrix.setScale(1f / fScale, 1f / fScale)
        frostMatrix.postTranslate(dx, dy)
        shaders.frostShader.setLocalMatrix(frostMatrix)

        return BackdropPair(shaders.sharpShader, shaders.frostShader, isFullScreen = true)
    }

    /** Convenience wrapper for callers that only need the sharp texture. */
    fun getBackdropShaderFor(requester: View, forceRefresh: Boolean = false): BitmapShader? =
        getBackdropPairFor(requester, forceRefresh)?.sharp

    /**
     * Separable O(W*H) 3-pass box blur approximating a true Gaussian sigma with:
     * - Exact `FROSTED` gamma weighting (`gamma = 1.4` light / `0.8` dark per `glass-surface.tsx`)
     * - 12-bit intermediate precision (`0..4095`) and half-up rounding `(sum + div/2) / div`
     *   eliminating multi-pass integer truncation darkening.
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
        val wm1 = w - 1
        val hm1 = h - 1

        repeat(passes) {
            // Horizontal pass: A -> B
            for (y in 0 until h) {
                val rowOff = y * w
                var rSum = 0; var gSum = 0; var bSum = 0
                for (i in -radius..radius) {
                    val idx = rowOff + i.coerceIn(0, wm1)
                    rSum += rA[idx]; gSum += gA[idx]; bSum += bA[idx]
                }
                for (x in 0 until w) {
                    val dstIdx = rowOff + x
                    rB[dstIdx] = (rSum + halfDiv) / div
                    gB[dstIdx] = (gSum + halfDiv) / div
                    bB[dstIdx] = (bSum + halfDiv) / div
                    val outIdx = rowOff + (x - radius).coerceIn(0, wm1)
                    val inIdx = rowOff + (x + radius + 1).coerceIn(0, wm1)
                    rSum += rA[inIdx] - rA[outIdx]
                    gSum += gA[inIdx] - gA[outIdx]
                    bSum += bA[inIdx] - bA[outIdx]
                }
            }
            // Vertical pass: B -> A
            for (x in 0 until w) {
                var rSum = 0; var gSum = 0; var bSum = 0
                for (i in -radius..radius) {
                    val idx = i.coerceIn(0, hm1) * w + x
                    rSum += rB[idx]; gSum += gB[idx]; bSum += bB[idx]
                }
                for (y in 0 until h) {
                    val dstIdx = y * w + x
                    rA[dstIdx] = (rSum + halfDiv) / div
                    gA[dstIdx] = (gSum + halfDiv) / div
                    bA[dstIdx] = (bSum + halfDiv) / div
                    val outIdx = (y - radius).coerceIn(0, hm1) * w + x
                    val inIdx = (y + radius + 1).coerceIn(0, hm1) * w + x
                    rSum += rB[inIdx] - rB[outIdx]
                    gSum += gB[inIdx] - gB[outIdx]
                    bSum += bB[inIdx] - bB[outIdx]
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

    private fun ensureEntry(key: View?, bw: Int, bh: Int, fw: Int, fh: Int): CacheEntry {
        val existing = if (key == null) defaultEntry else entries[key]
        if (existing != null &&
            !existing.sharpBmps[0].isRecycled && !existing.sharpBmps[1].isRecycled &&
            existing.sharpBmps[0].width == bw && existing.sharpBmps[0].height == bh &&
            !existing.frostBmps[0].isRecycled && !existing.frostBmps[1].isRecycled &&
            existing.frostBmps[0].width == fw && existing.frostBmps[0].height == fh
        ) {
            return existing
        }
        val sharp0 = Bitmap.createBitmap(bw, bh, Bitmap.Config.ARGB_8888)
        val sharp1 = Bitmap.createBitmap(bw, bh, Bitmap.Config.ARGB_8888)
        val frost0 = Bitmap.createBitmap(fw, fh, Bitmap.Config.ARGB_8888)
        val frost1 = Bitmap.createBitmap(fw, fh, Bitmap.Config.ARGB_8888)
        val created = CacheEntry(
            sharpBmps = arrayOf(sharp0, sharp1),
            sharpCanvases = arrayOf(Canvas(sharp0), Canvas(sharp1)),
            frostBmps = arrayOf(frost0, frost1),
            frostCanvases = arrayOf(Canvas(frost0), Canvas(frost1)),
            activeSlot = 0,
            dirty = true,
            frostDirty = true
        )
        if (key == null) defaultEntry = created else entries[key] = created
        return created
    }

    private fun releaseAll() {
        defaultEntry = null
        entries.clear()
        requesterShaders.clear()
    }

    companion object {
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
         */
        fun findNearest(view: View): GlassBackdropLayout? {
            var p = view.parent
            while (p is ViewGroup) {
                if (p is GlassBackdropLayout) return p
                p = p.parent
            }
            val root = view.rootView as? ViewGroup ?: return null
            return findInTree(root)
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
