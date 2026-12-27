package dev.liquidglass.components

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapShader
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.Typeface
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.View
import dev.liquidglass.core.GlassBackdropLayout
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassDrawParams
import dev.liquidglass.core.GlassIconType
import dev.liquidglass.core.GlassIcons
import dev.liquidglass.core.GlassMath
import dev.liquidglass.core.GlassOptics
import dev.liquidglass.core.GlassRenderer
import dev.liquidglass.core.GlassSurface
import dev.liquidglass.core.SpringParams
import dev.liquidglass.core.SpringState
import dev.liquidglass.core.blendColor
import dev.liquidglass.core.dp
import dev.liquidglass.core.glassHapticTick
import dev.liquidglass.core.glassSp
import dev.liquidglass.core.withAlpha
import java.lang.ref.WeakReference
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.roundToInt

data class GlassTabItem(val label: String, val icon: GlassIconType)

/**
 * `GlassTabBar` (Navigate) — matches `glass-tab-bar.tsx` + `glass-tab-bar-motion.ts`:
 * - Resting selection is a quiet flat pill inside the frosted floating bar (`bg-black/[0.075]` light,
 *   `dark:bg-black/[0.34]` dark, `#0055B3` / `#7AC0FF` active accent) — NEVER punches through to raw page text!
 * - Pressing or dragging lifts the selection (`hang = 0.22s` minimum hold) into an overhanging clear
 *   magnifying lens (`+16dp` lift, `magnify = 0.16`, velocity squash/stretch) that bends the bar & tab icons/labels!
 * - Dragging inside or past any edge pulls and stretches the entire bar in 2D (`pullX` & `pullY`) with rubber-band resistance.
 */
class GlassTabBar @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    var items: List<GlassTabItem> = listOf(
        GlassTabItem("Overview", GlassIconType.HOME),
        GlassTabItem("Controls", GlassIconType.SLIDERS),
        GlassTabItem("Pickers", GlassIconType.CALENDAR),
        GlassTabItem("Overlays", GlassIconType.LAYERS)
    )
        set(value) {
            val nextItems = value.ifEmpty { listOf(GlassTabItem("Home", GlassIconType.HOME)) }
            val countChanged = field.size != nextItems.size
            field = nextItems
            val clamped = selectedIndex.coerceIn(0, field.lastIndex)
            if (countChanged) {
                // Switching tab-bar item count (e.g. 3↔2 mode switch) resets any in-flight lift/drag cleanly
                held = false
                dragged = false
                raised = false
                lowering = false
                raisedForSec = 0f
                pullTargetX = 0f
                pullTargetY = 0f
                lastHapticIdx = -1
                liftSpring.snap(0f)
                clearSpring.snap(0f)
                pullXSpring.snap(0f)
                pullYSpring.snap(0f)
                barGrowSpring.snap(1f)
            }
            selectedIndexBacking = clamped
            posSpring.snap(clamped.toFloat())
            invalidate()
        }

    private var selectedIndexBacking: Int = 0
    var selectedIndex: Int
        get() = selectedIndexBacking
        set(value) {
            val next = value.coerceIn(0, maxOf(0, items.lastIndex))
            if (selectedIndexBacking != next) {
                selectedIndexBacking = next
                val hasCallback = onTabSelected != null
                if (!isAttachedToWindow || GlassConfig.isReducedMotion() || !hasCallback) {
                    // Programmatic sync (e.g. while `onTabSelected` is detached during mode switch)
                    // settles immediately without stranding the lens mid-air.
                    raised = false
                    lowering = false
                    raisedForSec = 0f
                    posSpring.snap(next.toFloat())
                    liftSpring.snap(0f)
                    clearSpring.snap(0f)
                    invalidate()
                } else {
                    raised = true
                    raisedForSec = 0f
                    lowering = true
                    scheduleTick()
                }
                onTabSelected?.invoke(next)
            }
        }

    private var surfaceOverride: GlassSurface? = null
    var surface: GlassSurface
        get() = surfaceOverride ?: GlassConfig.defaultSurface
        set(value) {
            surfaceOverride = value
            invalidate()
        }

    var onTabSelected: ((Int) -> Unit)? = null

    private val renderer = GlassRenderer()
    private val pillPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val lensBgPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val lensTintPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val pillRect = RectF()
    private val barRect = RectF()
    private val lensClipRect = Rect()
    private val labelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        textAlign = Paint.Align.CENTER
        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        textSize = context.glassSp(10.5f)
    }
    private val fontMetrics = Paint.FontMetrics()
    private val accentDarkColor = 0xFF7AC0FF.toInt()
    private val accentLightColor = 0xFF0055B3.toInt()
    private val darkBackFallback = 0xFF1D1F24.toInt()
    private val lightBackFallback = 0xFFECEEF2.toInt()
    private val barOpticsLiquid = GlassOptics.LIQUID.copy(bevelDp = 14f, refractionDp = 6f, frostAmount = 0.22f)
    private val barOpticsFrosted = GlassOptics.FROSTED.copy(bevelDp = 14f, refractionDp = 6f, frostAmount = 1.0f)
    private var cachedBackdrop: WeakReference<GlassBackdropLayout>? = null
    private var backdropResolved = false

    private val barBmps = arrayOfNulls<Bitmap>(2)
    private val barCanvases = arrayOfNulls<Canvas>(2)
    private val barShaders = arrayOfNulls<BitmapShader>(2)
    private var barSlot = 0

    // Cached static bar backdrop for lifted lens compositing (avoids ~10ms/frame CPU BitmapShader rasterization!)
    private var barBgBmp: Bitmap? = null
    private var barBgCanvas: Canvas? = null
    private var barBgDirty = true
    private var barBgDark = false
    private var barBgSurface: GlassSurface? = null
    private var barBgShaderRef: WeakReference<BitmapShader>? = null
    private var barBgPullKey = 0
    private var barBgLastRefreshNs = 0L

    // Exact period springs from `glass-tab-bar-motion.ts`: omega = 2*PI / response
    private val settleParams = SpringParams(omega = 15.71f, zeta = 0.85f) // response 0.40, damping 0.85
    private val followParams = SpringParams(omega = 31.42f, zeta = 0.85f) // response 0.20, damping 0.85
    private val riseParams = SpringParams(omega = 25.13f, zeta = 1.0f)    // response 0.25, damping 1.0
    private val fadeParams = SpringParams(omega = 15.71f, zeta = 1.0f)    // response 0.40, damping 1.0
    private val barHoldParams = SpringParams(omega = 20.5f, zeta = 0.625f)
    private val barReleaseParams = SpringParams(omega = 17.4f, zeta = 0.55f)

    private val posSpring = SpringState(0f, 0f)
    private val pullXSpring = SpringState(0f, 0f)
    private val pullYSpring = SpringState(0f, 0f)
    private val barGrowSpring = SpringState(1f, 0f)
    private val liftSpring = SpringState(0f, 0f)
    private val clearSpring = SpringState(0f, 0f)

    private var held = false
    private var dragged = false
    private var raised = false
    private var lowering = false
    private var raisedForSec = 0f
    private var downX = 0f
    private var downY = 0f
    private var downIdx = 0
    private var dragPos = 0f
    private var pullTargetX = 0f
    private var pullTargetY = 0f
    private var lastHapticIdx = -1
    private var animating = false
    private var lastFrameNs = 0L

    private val themeListener: () -> Unit = {
        barBgDirty = true
        invalidate()
    }

    /** Marks the cached dock backdrop dirty (e.g. when switching Aurora/Grid backdrop styles). */
    fun invalidateBackdrop() {
        barBgDirty = true
        invalidate()
    }

    private fun resolveBackdrop(): GlassBackdropLayout? {
        val existing = cachedBackdrop?.get()
        if (existing != null) return existing
        if (cachedBackdrop != null) {
            cachedBackdrop = null
            backdropResolved = false
        }
        if (!backdropResolved && isAttachedToWindow) {
            backdropResolved = true
            val found = GlassBackdropLayout.findNearest(this)
            if (found != null) cachedBackdrop = WeakReference(found)
            return found
        }
        return null
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        GlassConfig.addThemeListener(themeListener)
        val found = GlassBackdropLayout.findNearest(this)
        cachedBackdrop = found?.let { WeakReference(it) }
        backdropResolved = found != null
    }

    override fun onDetachedFromWindow() {
        GlassConfig.removeThemeListener(themeListener)
        removeCallbacks(tick)
        cachedBackdrop = null
        backdropResolved = false
        barBmps.fill(null)
        barCanvases.fill(null)
        barShaders.fill(null)
        barSlot = 0
        barBgBmp = null
        barBgCanvas = null
        barBgShaderRef = null
        barBgDirty = true
        animating = false
        lastFrameNs = 0L
        super.onDetachedFromWindow()
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        barBgDirty = true
    }

    override fun onVisibilityChanged(changedView: View, visibility: Int) {
        super.onVisibilityChanged(changedView, visibility)
        if (visibility != VISIBLE && animating && !held) {
            removeCallbacks(tick)
            animating = false
            lastFrameNs = 0L
            raised = false
            lowering = false
            posSpring.snap(selectedIndex.toFloat())
            liftSpring.snap(0f)
            clearSpring.snap(0f)
            pullXSpring.snap(0f)
            pullYSpring.snap(0f)
            barGrowSpring.snap(1f)
        }
    }

    private fun scheduleTick() {
        if (!animating) {
            animating = true
            lastFrameNs = 0L
            postOnAnimation(tick)
        }
    }

    private val tick = object : Runnable {
        override fun run() {
            if (!animating || !isAttachedToWindow) {
                animating = false
                lastFrameNs = 0L
                return
            }
            val now = System.nanoTime()
            val dt = if (lastFrameNs == 0L) 1f / 60f else ((now - lastFrameNs) / 1e9f).coerceIn(0f, 1f / 30f)
            lastFrameNs = now
            val rm = GlassConfig.isReducedMotion()

            val goalPos = if (held && dragged) dragPos else if (held) downIdx.toFloat() else selectedIndex.toFloat()
            val m1 = posSpring.step(goalPos, if (held && dragged) followParams else settleParams, dt, rm)

            if (raised) raisedForSec += dt
            val nearTarget = abs(posSpring.x - goalPos) < 0.08f
            val hangSec = if (lowering) 0.16f else 0.22f
            if (!held && nearTarget && raisedForSec >= hangSec) {
                raised = false
                lowering = false
            }

            val m2 = liftSpring.step(if (raised) 1f else 0f, riseParams, dt, rm)
            val m3 = clearSpring.step(if (raised) 1f else 0f, if (raised) riseParams else fadeParams, dt, rm)
            val barSp = if (held) barHoldParams else barReleaseParams
            val m4 = pullXSpring.step(if (held) pullTargetX else 0f, barSp, dt, rm)
            val m5 = pullYSpring.step(if (held) pullTargetY else 0f, barSp, dt, rm)
            val m6 = barGrowSpring.step(if (held) 1.022f else 1f, barSp, dt, rm)

            invalidate()
            if (m1 || m2 || m3 || m4 || m5 || m6 || held || raised) {
                postOnAnimation(this)
            } else {
                animating = false
                lastFrameNs = 0L
            }
        }
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        val marginH = dp(18f)
        val barH = dp(62f)
        val barTop = (height - barH) * 0.5f
        val innerW = (width - marginH * 2f).coerceAtLeast(1f)
        val segW = innerW / items.size.coerceAtLeast(1)
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                held = true
                dragged = false
                downX = event.x
                downY = event.y
                val rel = event.x - marginH
                val raw = ((rel - segW * 0.5f) / segW).coerceIn(0f, items.lastIndex.toFloat())
                downIdx = Math.round(raw).coerceIn(0, items.lastIndex)
                dragPos = downIdx.toFloat()
                pullTargetX = 0f
                pullTargetY = 0f
                raised = true
                lowering = false
                raisedForSec = 0f
                lastHapticIdx = downIdx
                glassHapticTick()
                parent?.requestDisallowInterceptTouchEvent(true)
                scheduleTick()
            }
            MotionEvent.ACTION_MOVE -> {
                if (!held) return false
                if (!dragged && (abs(event.x - downX) > dp(3f) || abs(event.y - downY) > dp(3f))) {
                    dragged = true
                }
                val relX = event.x - marginH
                val relY = event.y - barTop
                val raw = (relX - segW * 0.5f) / segW
                dragPos = raw.coerceIn(0f, items.lastIndex.toFloat())

                // Exact `pullTo` law from `glass-tab-bar-motion.ts`: 25% inside bar, 100% outside bar, rubber-banded up to 28dp
                val startRelX = downX - marginH
                val startRelY = downY - barTop
                val wayX = relX - startRelX
                val insideX = relX.coerceIn(0f, innerW) - startRelX.coerceIn(0f, innerW)
                val effDx = kotlin.math.sign(wayX) * (abs(wayX) - 0.75f * abs(insideX))
                val wayY = relY - startRelY
                val insideY = relY.coerceIn(0f, barH) - startRelY.coerceIn(0f, barH)
                val effDy = kotlin.math.sign(wayY) * (abs(wayY) - 0.75f * abs(insideY))

                pullTargetX = GlassMath.rubberBand(effDx, dp(26f), 0.55f)
                pullTargetY = GlassMath.rubberBand(effDy, dp(16f), 0.55f)

                val idx = Math.round(dragPos).coerceIn(0, items.lastIndex)
                if (idx != lastHapticIdx) {
                    glassHapticTick()
                    lastHapticIdx = idx
                }
                scheduleTick()
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                if (!held) return false
                val choose = event.actionMasked == MotionEvent.ACTION_UP
                val nextIdx = if (dragged) Math.round(dragPos).coerceIn(0, items.lastIndex) else downIdx
                held = false
                dragged = false
                pullTargetX = 0f
                pullTargetY = 0f
                lowering = true
                lastHapticIdx = -1
                parent?.requestDisallowInterceptTouchEvent(false)
                if (choose) {
                    if (nextIdx != selectedIndex) {
                        val prevHeldFor = raisedForSec
                        selectedIndex = nextIdx
                        // Preserve already-elapsed lift hold so tap-to-switch doesn't double-hang,
                        // while ensuring at least a clean 0.14s travel window.
                        raisedForSec = prevHeldFor.coerceAtMost(0.06f)
                    } else {
                        onTabSelected?.invoke(nextIdx)
                    }
                }
                scheduleTick()
            }
        }
        return true
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val h = dp(96f).toInt()
        setMeasuredDimension(
            resolveSize(dp(348f).toInt(), widthMeasureSpec),
            resolveSize(h, heightMeasureSpec)
        )
    }

    private fun drawTabItemsOnly(
        targetCanvas: Canvas,
        barCx: Float,
        barCy: Float,
        barW: Float,
        sx: Float,
        up: Float,
        forLensTexture: Boolean
    ) {
        val p = GlassConfig.palette
        // Tab icons & labels (`#0055B3` light / `#7AC0FF` dark per `glass-tab-bar.tsx:482`)
        val accentCol = if (p.isDark) accentDarkColor else accentLightColor
        val inactiveCol = withAlpha(p.text, if (p.isDark) 0.68f else 0.62f)
        val rowIn = dp(8f) * sx
        val segW = (barW * sx - rowIn * 2f) / items.size.coerceAtLeast(1)
        val rowLeft = barCx - (barW * sx) * 0.5f + rowIn
        labelPaint.getFontMetrics(fontMetrics)
        val textBaseOff = dp(15.5f) - (fontMetrics.ascent + fontMetrics.descent) * 0.5f
        // Smoothly fade outer accent out as the lifted lens takes over (eliminates hard pop at up=0.25!)
        val outerAccentScale = 1f - GlassMath.smoothstep(0.10f, 0.45f, up)

        items.forEachIndexed { i, item ->
            val cx = rowLeft + segW * (i + 0.5f)
            val dist = abs(posSpring.x - i)
            val active = if (forLensTexture) {
                // Inside the lens texture, nearby item takes the vibrant accent color so the lens magnifies it in color!
                (1f - dist * 0.9f).coerceIn(0f, 1f)
            } else {
                // Outside the lifted lens, smoothly transition accent highlight to neutral as lens rises
                (1f - dist).coerceIn(0f, 1f) * outerAccentScale
            }
            val col = blendColor(inactiveCol, accentCol, active)
            GlassIcons.draw(
                targetCanvas,
                item.icon,
                cx,
                barCy - dp(8.5f),
                dp(21f),
                col,
                dp(1.9f)
            )
            labelPaint.color = col
            targetCanvas.drawText(item.label, cx, barCy + textBaseOff - dp(2.5f), labelPaint)
        }
    }

    private fun ensureBarBgCache(
        barCx: Float,
        barCy: Float,
        barW: Float,
        barH: Float,
        sx: Float,
        sy: Float,
        barSurface: GlassSurface,
        pair: GlassBackdropLayout.BackdropPair?
    ): Bitmap? {
        val p = GlassConfig.palette
        val bgShader = if (barSurface == GlassSurface.LIQUID) pair?.sharp else pair?.frost
        val pullKey = ((barCx - width * 0.5f) * 0.5f).roundToInt() * 31 +
            ((barCy - height * 0.5f) * 0.5f).roundToInt() * 7 +
            ((sx - 1f) * 50f).roundToInt()
        val nowNs = System.nanoTime()
        val needsResize = barBgBmp == null || barBgBmp?.width != width || barBgBmp?.height != height
        // Refresh cached backdrop on size/theme/surface/shader-instance/pull changes or periodic settle
        val needsRebuild = barBgDirty ||
            needsResize ||
            barBgDark != p.isDark ||
            barBgSurface != barSurface ||
            barBgShaderRef?.get() !== bgShader ||
            barBgPullKey != pullKey ||
            (nowNs - barBgLastRefreshNs >= 180_000_000L)

        if (needsResize) {
            val b = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
            barBgBmp = b
            barBgCanvas = Canvas(b)
        }
        val bg = barBgBmp ?: return null
        val bgCanvas = barBgCanvas ?: return null
        if (!needsRebuild) return bg

        val halfW = barW * 0.5f * sx
        val halfH = barH * 0.5f * sy
        val barR = (barH * 0.5f * minOf(sx, sy)).coerceAtMost(minOf(halfW, halfH))
        barRect.set(barCx - halfW, barCy - halfH, barCx + halfW, barCy + halfH)

        if (bgShader != null) {
            lensBgPaint.shader = bgShader
            bgCanvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), lensBgPaint)
            lensBgPaint.shader = null
        } else {
            bgCanvas.drawColor(if (p.isDark) darkBackFallback else lightBackFallback)
        }

        // Match AGSL FROSTED / LIQUID translucent bar tone without darkening dark mode into an opaque hole
        if (barSurface != GlassSurface.LIQUID) {
            lensTintPaint.color = if (p.isDark) {
                Color.argb(56, 48, 52, 62)
            } else {
                Color.argb(122, 250, 251, 254)
            }
            bgCanvas.drawRoundRect(barRect, barR, barR, lensTintPaint)
        } else {
            lensTintPaint.color = if (p.isDark) {
                Color.argb(38, 255, 255, 255)
            } else {
                Color.argb(60, 255, 255, 255)
            }
            bgCanvas.drawRoundRect(barRect, barR, barR, lensTintPaint)
        }

        barBgDirty = false
        barBgDark = p.isDark
        barBgSurface = barSurface
        barBgShaderRef = bgShader?.let { WeakReference(it) }
        barBgPullKey = pullKey
        barBgLastRefreshNs = nowNs
        return bg
    }

    private fun drawBarAndItems(
        targetCanvas: Canvas,
        barCx: Float,
        barCy: Float,
        barW: Float,
        barH: Float,
        sx: Float,
        sy: Float,
        up: Float,
        pillCx: Float,
        pillHw: Float,
        pillHh: Float,
        pair: GlassBackdropLayout.BackdropPair?,
        forLensTexture: Boolean
    ) {
        val d = resources.displayMetrics.density
        val p = GlassConfig.palette
        val effectiveSurface = surface
        val barSurface = if (effectiveSurface == GlassSurface.LIQUID) GlassSurface.LIQUID else GlassSurface.FROSTED

        // 1. Outer floating glass bar (samples real page backdrop behind the tab bar)
        if (!forLensTexture) {
            renderer.drawLens(
                targetCanvas,
                GlassDrawParams(
                    viewWidth = width.toFloat(),
                    viewHeight = height.toFloat(),
                    centerX = barCx,
                    centerY = barCy,
                    halfW = barW * 0.5f,
                    halfH = barH * 0.5f,
                    stretchX = sx,
                    stretchY = sy,
                    cornerRadius = barH * 0.5f,
                    density = d,
                    surface = barSurface,
                    optics = if (barSurface == GlassSurface.LIQUID) barOpticsLiquid else barOpticsFrosted,
                    palette = p,
                    shadowOffset = 8f,
                    shadowSoft = 18f,
                    shadowOpacity = if (p.isDark) 0.20f else 0.11f
                ),
                pair
            )
        }

        // 2. Resting selection pill (flat translucent fill — NEVER samples raw page backdrop!)
        val pillOpacity = (1f - up).coerceIn(0f, 1f)
        if (!forLensTexture && pillOpacity > 0.01f) {
            pillRect.set(pillCx - pillHw, barCy - pillHh, pillCx + pillHw, barCy + pillHh)
            pillPaint.color = if (barSurface == GlassSurface.LIQUID && p.isDark) {
                withAlpha(Color.WHITE, 0.12f * pillOpacity)
            } else {
                withAlpha(Color.BLACK, (if (p.isDark) 0.34f else 0.075f) * pillOpacity)
            }
            targetCanvas.drawRoundRect(pillRect, pillHh, pillHh, pillPaint)
        }

        // 3. Tab icons & labels
        drawTabItemsOnly(
            targetCanvas = targetCanvas,
            barCx = barCx,
            barCy = barCy,
            barW = barW,
            sx = sx,
            up = up,
            forLensTexture = forLensTexture
        )
    }

    override fun onDraw(canvas: Canvas) {
        if (width <= 0 || height <= 0) return
        val d = resources.displayMetrics.density
        val p = GlassConfig.palette
        val marginH = dp(18f)
        val barH = dp(62f)
        val barW = (width - marginH * 2f).coerceAtLeast(dp(120f))

        val pxOff = pullXSpring.x
        val pyOff = pullYSpring.x
        val strain = ((abs(pxOff) - abs(pyOff)) / barW).coerceIn(-0.08f, 0.08f)
        val sx = (barGrowSpring.x + strain).coerceAtLeast(0.9f)
        val sy = (barGrowSpring.x - strain).coerceAtLeast(0.9f)
        val barCx = width * 0.5f + pxOff
        val barCy = height * 0.5f + pyOff

        val rowIn = dp(8f) * sx
        val pillOver = dp(4f)
        val segW = (barW * sx - rowIn * 2f) / items.size.coerceAtLeast(1)
        val rowLeft = barCx - (barW * sx) * 0.5f + rowIn

        val up = clearSpring.x.coerceIn(0f, 1f)
        val lift = liftSpring.x.coerceIn(0f, 1.15f)
        val vel = abs(posSpring.v).coerceAtMost(3.5f)
        val flexX = 1f + vel * 0.022f
        val flexY = 1f - vel * 0.012f

        val lensCx = rowLeft + segW * (posSpring.x + 0.5f)
        val basePillHw = segW * 0.5f + pillOver * 0.5f
        val basePillHh = (barH * sy - dp(8f)) * 0.5f
        val liftGrowPx = dp(10f) * lift
        val lensHw = (basePillHw + liftGrowPx * 0.5f) * flexX
        val lensHh = (basePillHh + liftGrowPx * 0.5f) * flexY

        val pair = resolveBackdrop()?.getBackdropPairFor(this, forceRefresh = false)

        // Draw the bar + resting pill + tabs onto screen
        drawBarAndItems(
            targetCanvas = canvas,
            barCx = barCx,
            barCy = barCy,
            barW = barW,
            barH = barH,
            sx = sx,
            sy = sy,
            up = up,
            pillCx = lensCx,
            pillHw = basePillHw,
            pillHh = basePillHh,
            pair = pair,
            forLensTexture = false
        )

        // Only when lifted (`up > 0.015f`), ping-pong composite the cached bar background + accent labels
        // ONLY inside the clipped lens ROI (fast ~0.15ms memcpy instead of 10ms full-bar CPU shader!)
        if (up > 0.015f) {
            val effectiveSurface = surface
            val barSurface = if (effectiveSurface == GlassSurface.LIQUID) GlassSurface.LIQUID else GlassSurface.FROSTED
            val bgCache = ensureBarBgCache(barCx, barCy, barW, barH, sx, sy, barSurface, pair)

            val slot = barSlot xor 1
            barSlot = slot
            var bmp = barBmps[slot]
            if (bmp == null || bmp.width != width || bmp.height != height) {
                bmp = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
                barBmps[slot] = bmp
                barCanvases[slot] = Canvas(bmp)
                barShaders[slot] = BitmapShader(bmp, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP)
            }
            val bc = barCanvases[slot] ?: return

            val padPx = dp(20f)
            val clipL = floor((lensCx - lensHw - padPx).toDouble()).toInt().coerceIn(0, width)
            val clipT = floor((barCy - lensHh - padPx).toDouble()).toInt().coerceIn(0, height)
            val clipR = ceil((lensCx + lensHw + padPx).toDouble()).toInt().coerceIn(clipL, width)
            val clipB = ceil((barCy + lensHh + padPx).toDouble()).toInt().coerceIn(clipT, height)
            lensClipRect.set(clipL, clipT, clipR, clipB)

            val saveCount = bc.save()
            bc.clipRect(lensClipRect)
            if (bgCache != null) {
                bc.drawBitmap(bgCache, lensClipRect, lensClipRect, null)
            } else {
                bc.drawColor(if (p.isDark) darkBackFallback else lightBackFallback)
            }
            drawTabItemsOnly(
                targetCanvas = bc,
                barCx = barCx,
                barCy = barCy,
                barW = barW,
                sx = sx,
                up = up,
                forLensTexture = true
            )
            bc.restoreToCount(saveCount)

            // Smooth cross-fade (`saveLayerAlpha` only during brief fade-in/fade-out `up < 0.96f`)
            // so the lifted crystal lens never pops in/out at the `up = 0.015f` threshold!
            val lensFade = GlassMath.smoothstep(0.015f, 0.28f, up)
            val savedLayer = if (lensFade < 0.995f) {
                val pad = dp(24f)
                canvas.saveLayerAlpha(
                    (lensCx - lensHw - pad).coerceAtLeast(0f),
                    (barCy - lensHh - pad).coerceAtLeast(0f),
                    (lensCx + lensHw + pad).coerceAtMost(width.toFloat()),
                    (barCy + lensHh + pad).coerceAtMost(height.toFloat()),
                    (lensFade * 255f).toInt().coerceIn(0, 255)
                )
            } else {
                -1
            }

            // Use GlassSurface.LIQUID so AGSL runs the self-contained dome lens branch:
            // refraction is confined strictly to the outer ~6dp rim bevel (`bevelDp * 0.35`),
            // keeping active icons & CJK labels crystal-clear with smooth dome magnification!
            renderer.drawLens(
                canvas,
                GlassDrawParams(
                    viewWidth = width.toFloat(),
                    viewHeight = height.toFloat(),
                    centerX = lensCx,
                    centerY = barCy,
                    halfW = lensHw,
                    halfH = lensHh,
                    cornerRadius = lensHh,
                    density = d,
                    surface = GlassSurface.LIQUID,
                    optics = GlassOptics.LENS_CAPSULE.copy(
                        bevelDp = 18f,
                        refractionDp = 7.5f * up,
                        magnification = 0.12f * lift.coerceIn(0f, 1f),
                        dispersion = 0.22f * up,
                        frostAmount = 0f,
                        blurPx = 0f,
                        rimIntensity = (if (p.isDark) 0.72f else 0.52f) * up,
                        innerShade = (if (p.isDark) 0.04f else 0.06f) * up,
                        topReflection = (if (p.isDark) 0.06f else 0.12f) * up,
                        caustic = 0.06f * up
                    ),
                    palette = p,
                    pointerStrength = 0.06f * up,
                    pointerRadius = lensHw * 1.4f,
                    shadowOffset = 4f * up,
                    shadowSoft = 9f * up,
                    shadowOpacity = (if (p.isDark) 0.16f else 0.09f) * up,
                    backFallbackColor = if (p.isDark) darkBackFallback else lightBackFallback
                ),
                barShaders[slot]
            )
            if (savedLayer >= 0) {
                canvas.restoreToCount(savedLayer)
            }
        }
    }
}
