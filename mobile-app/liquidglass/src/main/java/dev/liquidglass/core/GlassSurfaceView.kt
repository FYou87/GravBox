package dev.liquidglass.core

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.util.AttributeSet
import android.view.MotionEvent
import android.widget.FrameLayout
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

    private val themeListener: () -> Unit = {
        if (explicitSurface == null) {
            optics = GlassOptics.forSurface(glassSurface)
        }
        invalidate()
    }

    init {
        setWillNotDraw(false)
        clipChildren = false
        clipToPadding = false
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        GlassConfig.addThemeListener(themeListener)
        if (explicitSurface == null) {
            optics = GlassOptics.forSurface(glassSurface)
        }
    }

    override fun onDetachedFromWindow() {
        GlassConfig.removeThemeListener(themeListener)
        animating = false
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
        val pad = dp(shadowInsetDp)
        val halfW = (w * 0.5f - pad).coerceAtLeast(1f)
        val halfH = (h * 0.5f - pad).coerceAtLeast(1f)
        val scale = 1f + pressSpring.x * 0.045f
        val lightLen = hypot(pointerX.toDouble(), pointerY.toDouble()).toFloat()
        val ldX = if (lightSpring.x > 0.01f && lightLen > 4f) pointerX / lightLen else 0.55f
        val ldY = if (lightSpring.x > 0.01f && lightLen > 4f) pointerY / lightLen else -0.83f
        val pair = GlassBackdropLayout.findNearest(this)?.getBackdropPairFor(this, forceRefresh = liveBackdrop)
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

        renderer.drawLens(
            canvas,
            GlassDrawParams(
                viewWidth = w,
                viewHeight = h,
                centerX = w * 0.5f,
                centerY = h * 0.5f,
                halfW = halfW,
                halfH = halfH,
                stretchX = scale,
                stretchY = scale,
                cornerRadius = cornerRadiusDp * d,
                density = d,
                surface = glassSurface,
                material = glassMaterial,
                tintColor = glassTintColor,
                tintMix = glassTintMix,
                optics = optics,
                palette = p,
                lightDirX = ldX,
                lightDirY = ldY,
                lightMix = if (lightSpring.x > 0.01f) 0.72f else 0.0f,
                pointerX = pressOriginX,
                pointerY = pressOriginY,
                pointerRadius = radiusPx,
                pointerStrength = lightSpring.x.coerceIn(0f, 1f),
                shadowOffset = shadowOffsetDp,
                shadowSoft = shadowSoftDp,
                shadowOpacity = effectiveShadowOp,
                squircle = squircleCorners
            ),
            pair
        )
    }

    /** Ensure glass background updates cleanly if parent scrolls (`liveBackdrop = true`). */
    fun refreshBackdrop() {
        GlassBackdropLayout.findNearest(this)?.markBackdropDirty()
        invalidate()
    }

    protected fun currentPressAmount(): Float = pressSpring.x
}
