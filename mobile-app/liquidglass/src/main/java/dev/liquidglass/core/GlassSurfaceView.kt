package dev.liquidglass.core

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.util.AttributeSet
import android.view.MotionEvent
import android.widget.FrameLayout
import java.lang.ref.WeakReference
import kotlin.math.hypot

/**
 * Base glass container view (analogous to `GlassLayer` in Liquid Glass UI).
 * Draws the refractive / frosted glass slab behind its children, tracks touch springs
 * and pinned pointer light, preserves explicit per-view surfaces across attach/theme switches,
 * and stops animating completely when settled.
 */
open class GlassSurfaceView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : FrameLayout(context, attrs, defStyleAttr) {

    private var explicitSurface: GlassSurface? = null

    var glassSurface: GlassSurface
        get() = explicitSurface ?: GlassConfig.defaultSurface
        set(value) {
            explicitSurface = value
            optics = GlassOptics.forSurface(value)
            invalidate()
        }

    /** Clears an explicit surface override so this view follows [GlassConfig.defaultSurface]. */
    fun clearExplicitSurface() {
        explicitSurface = null
        optics = GlassOptics.forSurface(glassSurface)
        invalidate()
    }

    var glassMaterial: GlassMaterial = GlassMaterial.CLEAR
        set(value) {
            field = value
            invalidate()
        }

    var glassTintColor: Int = Color.TRANSPARENT
        set(value) {
            field = value
            invalidate()
        }

    var glassTintMix: Float = 0f
        set(value) {
            field = value
            invalidate()
        }

    var cornerRadiusDp: Float = 24f
        set(value) {
            field = value
            invalidate()
        }

    var optics: GlassOptics = GlassOptics.forSurface(glassSurface)
        set(value) {
            field = value
            invalidate()
        }

    var interactive: Boolean = false
    var liveBackdrop: Boolean = false
        set(value) {
            if (field != value) {
                field = value
                syncHardwareLayer()
                invalidate()
            }
        }

    var shadowOffsetDp: Float = 8f
        set(value) { field = value; invalidate() }

    var shadowSoftDp: Float = 12f
        set(value) { field = value; invalidate() }

    var shadowOpacity: Float = 0.06f
        set(value) { field = value; invalidate() }

    var shadowInsetDp: Float = 6f
        set(value) { field = value; invalidate() }

    var squircleCorners: Boolean = true
        set(value) { field = value; invalidate() }

    protected val renderer = GlassRenderer()
    private val pressSpring = SpringState(0f, 0f)
    private val lightSpring = SpringState(0f, 0f)
    private var pressTarget = 0f
    private var lightTarget = 0f
    // Pinned press origin for radial LIGHT (`engine.ts:552` — stays where press landed)
    private var pressOriginX = 0f
    private var pressOriginY = 0f
    // Live pointer position for directional rim highlight lean (`uLightDir`)
    private var pointerX = 0f
    private var pointerY = 0f
    private var lastFrameNs = 0L
    private var animating = false

    private var cachedBackdropRef: WeakReference<GlassBackdropLayout>? = null
    private var cachedDrawParams: GlassDrawParams? = null

    private val themeListener: () -> Unit = {
        if (explicitSurface == null) {
            optics = GlassOptics.forSurface(glassSurface)
        }
        cachedDrawParams = null
        invalidate()
    }

    init {
        setWillNotDraw(false)
        clipChildren = false
        clipToPadding = false
    }

    private fun resolveBackdrop(): GlassBackdropLayout? {
        val cached = cachedBackdropRef?.get()
        if (cached != null && cached.isAttachedToWindow) return cached
        val found = GlassBackdropLayout.findNearest(this)
        cachedBackdropRef = if (found != null) WeakReference(found) else null
        return found
    }

    private fun syncHardwareLayer(w: Int = width, h: Int = height) {
        val shouldUseHw = !liveBackdrop &&
            isAttachedToWindow &&
            w > 0 &&
            h > 0 &&
            w.toLong() * h.toLong() <= MAX_HARDWARE_LAYER_PIXELS
        val desired = if (shouldUseHw) LAYER_TYPE_HARDWARE else LAYER_TYPE_NONE
        if (layerType != desired) {
            setLayerType(desired, null)
        }
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        GlassConfig.addThemeListener(themeListener)
        cachedBackdropRef = GlassBackdropLayout.findNearest(this)?.let { WeakReference(it) }
        if (explicitSurface == null) {
            optics = GlassOptics.forSurface(glassSurface)
        }
        syncHardwareLayer()
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        syncHardwareLayer(w, h)
    }

    override fun onDetachedFromWindow() {
        removeCallbacks(frameTick)
        GlassConfig.removeThemeListener(themeListener)
        cachedBackdropRef = null
        cachedDrawParams = null
        animating = false
        lastFrameNs = 0L
        if (layerType != LAYER_TYPE_NONE) {
            setLayerType(LAYER_TYPE_NONE, null)
        }
        super.onDetachedFromWindow()
    }

    private val frameTick = object : Runnable {
        override fun run() {
            val now = System.nanoTime()
            val dt = if (lastFrameNs == 0L) 1f / 60f else ((now - lastFrameNs) / 1e9f).coerceIn(0f, 1f / 30f)
            lastFrameNs = now
            val rm = GlassConfig.isReducedMotion()
            val movingA = pressSpring.step(pressTarget, GlassSprings.PRESS, dt, rm)
            val movingB = lightSpring.step(
                lightTarget,
                if (lightTarget > 0.001f) GlassSprings.LIGHT_RISE else GlassSprings.LIGHT_FADE,
                dt,
                rm
            )
            invalidate()
            if (movingA || movingB) {
                postOnAnimation(this)
            } else {
                animating = false
                lastFrameNs = 0L
            }
        }
    }

    protected fun scheduleTick() {
        if (!animating) {
            animating = true
            lastFrameNs = 0L
            postOnAnimation(frameTick)
        }
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (!interactive || !isEnabled) return super.onTouchEvent(event)
        val cx = width * 0.5f
        val cy = height * 0.5f
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                val lx = event.x - cx
                val ly = event.y - cy
                pressOriginX = lx
                pressOriginY = ly
                pointerX = lx
                pointerY = ly
                pressTarget = 1f
                lightTarget = if (GlassConfig.palette.isDark) GlassLightSpec.STRENGTH_DARK else GlassLightSpec.STRENGTH_LIGHT
                scheduleTick()
                glassHapticClick()
            }
            MotionEvent.ACTION_MOVE -> {
                pointerX = event.x - cx
                pointerY = event.y - cy
                invalidate()
            }
            MotionEvent.ACTION_UP -> {
                pressTarget = 0f
                lightTarget = 0f
                scheduleTick()
                if (event.x >= 0f && event.x <= width && event.y >= 0f && event.y <= height) {
                    performClick()
                }
            }
            MotionEvent.ACTION_CANCEL -> {
                pressTarget = 0f
                lightTarget = 0f
                scheduleTick()
            }
        }
        return true
    }

    override fun performClick(): Boolean {
        return super.performClick()
    }

    override fun onDraw(canvas: Canvas) {
        val w = width.toFloat()
        val h = height.toFloat()
        if (w <= 0f || h <= 0f) return
        val d = resources.displayMetrics.density
        val pad = shadowInsetDp * d
        val halfW = (w * 0.5f - pad).coerceAtLeast(1f)
        val halfH = (h * 0.5f - pad).coerceAtLeast(1f)
        val scale = 1f + pressSpring.x * 0.045f
        val lightActive = lightSpring.x > 0.01f
        val ldX: Float
        val ldY: Float
        if (lightActive) {
            val lightLen = hypot(pointerX.toDouble(), pointerY.toDouble()).toFloat()
            if (lightLen > 4f) {
                ldX = pointerX / lightLen
                ldY = pointerY / lightLen
            } else {
                ldX = 0.55f
                ldY = -0.83f
            }
        } else {
            ldX = 0.55f
            ldY = -0.83f
        }
        val pair = resolveBackdrop()?.getBackdropPairFor(this, forceRefresh = liveBackdrop)
        val maxSide = maxOf(halfW, halfH) * 2f
        val radiusPx = (maxSide * GlassLightSpec.SIZE_RATIO).coerceIn(GlassLightSpec.SIZE_MIN_DP * d, GlassLightSpec.SIZE_MAX_DP * d)
        val p = GlassConfig.palette
        val effectiveShadowOp = if (shadowOpacity <= 0f) {
            0f
        } else if (p.isDark) {
            (shadowOpacity * 2.2f).coerceAtMost(0.24f)
        } else {
            shadowOpacity
        }

        val surfaceNow = glassSurface
        val materialNow = glassMaterial
        val tintColorNow = glassTintColor
        val tintMixNow = glassTintMix
        val opticsNow = optics
        val cornerRadiusPx = cornerRadiusDp * d
        val lightMixNow = if (lightActive) 0.72f else 0.0f
        val pointerStrengthNow = lightSpring.x.coerceIn(0f, 1f)

        val cached = cachedDrawParams
        val params = if (cached != null &&
            cached.viewWidth == w &&
            cached.viewHeight == h &&
            cached.halfW == halfW &&
            cached.halfH == halfH &&
            cached.stretchX == scale &&
            cached.cornerRadius == cornerRadiusPx &&
            cached.density == d &&
            cached.surface == surfaceNow &&
            cached.material == materialNow &&
            cached.tintColor == tintColorNow &&
            cached.tintMix == tintMixNow &&
            cached.optics === opticsNow &&
            cached.palette === p &&
            cached.lightDirX == ldX &&
            cached.lightDirY == ldY &&
            cached.lightMix == lightMixNow &&
            cached.pointerX == pressOriginX &&
            cached.pointerY == pressOriginY &&
            cached.pointerRadius == radiusPx &&
            cached.pointerStrength == pointerStrengthNow &&
            cached.shadowOffset == shadowOffsetDp &&
            cached.shadowSoft == shadowSoftDp &&
            cached.shadowOpacity == effectiveShadowOp &&
            cached.squircle == squircleCorners
        ) {
            cached
        } else {
            GlassDrawParams(
                viewWidth = w,
                viewHeight = h,
                centerX = w * 0.5f,
                centerY = h * 0.5f,
                halfW = halfW,
                halfH = halfH,
                stretchX = scale,
                stretchY = scale,
                cornerRadius = cornerRadiusPx,
                density = d,
                surface = surfaceNow,
                material = materialNow,
                tintColor = tintColorNow,
                tintMix = tintMixNow,
                optics = opticsNow,
                palette = p,
                lightDirX = ldX,
                lightDirY = ldY,
                lightMix = lightMixNow,
                pointerX = pressOriginX,
                pointerY = pressOriginY,
                pointerRadius = radiusPx,
                pointerStrength = pointerStrengthNow,
                shadowOffset = shadowOffsetDp,
                shadowSoft = shadowSoftDp,
                shadowOpacity = effectiveShadowOp,
                squircle = squircleCorners
            ).also { cachedDrawParams = it }
        }

        renderer.drawLens(canvas, params, pair)
    }

    /** Ensure glass background updates cleanly if parent scrolls (`liveBackdrop = true`). */
    fun refreshBackdrop() {
        resolveBackdrop()?.markBackdropDirty()
        invalidate()
    }

    protected fun currentPressAmount(): Float = pressSpring.x

    companion object {
        private const val MAX_HARDWARE_LAYER_PIXELS = 3_500_000L
    }
}
