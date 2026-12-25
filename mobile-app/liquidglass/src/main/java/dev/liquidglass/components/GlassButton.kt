package dev.liquidglass.components

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Typeface
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.View
import dev.liquidglass.core.GlassBackdropLayout
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassDrawParams
import dev.liquidglass.core.GlassIconType
import dev.liquidglass.core.GlassIcons
import dev.liquidglass.core.GlassLightSpec
import dev.liquidglass.core.GlassMaterial
import dev.liquidglass.core.GlassMath
import dev.liquidglass.core.GlassOptics
import dev.liquidglass.core.GlassRenderer
import dev.liquidglass.core.GlassSprings
import dev.liquidglass.core.GlassSurface
import dev.liquidglass.core.GlassSurfaceView
import dev.liquidglass.core.SpringParams
import dev.liquidglass.core.SpringState
import dev.liquidglass.core.dp
import dev.liquidglass.core.glassHapticClick
import dev.liquidglass.core.glassSp
import java.lang.ref.WeakReference
import kotlin.math.abs
import kotlin.math.hypot

enum class GlassButtonSize(val heightDp: Float, val padHDp: Float, val textSp: Float, val iconDp: Float) {
    XS(32f, 12f, 12f, 14f),
    SM(38f, 16f, 13f, 15f),
    MD(44f, 20f, 14.5f, 17f),
    LG(52f, 24f, 16f, 19f),
    XL(64f, 30f, 18f, 22f)
}

/**
 * `GlassButton` (Press) — swells under touch with spring physics, pins radial touch light where
 * the finger landed while steering specular rim lighting toward pointer travel, pulls & stretches
 * like gel when dragged (`pull = true`), and bends the real backdrop via AGSL `RuntimeShader`.
 */
open class GlassButton @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    var text: String = "Button"
        set(value) {
            if (field != value) {
                val animateSwap = isAttachedToWindow && field.isNotEmpty() && !GlassConfig.isReducedMotion()
                field = value
                if (animateSwap) {
                    swapStartNs = System.nanoTime()
                    swapActive = true
                    scheduleTick()
                }
                requestLayout()
                invalidate()
            }
        }

    var buttonSize: GlassButtonSize = GlassButtonSize.MD
        set(value) {
            field = value
            textPaint.textSize = context.glassSp(value.textSp)
            requestLayout()
            invalidate()
        }

    private var surfaceOverride: GlassSurface? = null
    var surface: GlassSurface
        get() = surfaceOverride ?: GlassConfig.defaultSurface
        set(value) {
            surfaceOverride = value
            invalidate()
        }

    fun clearSurfaceOverride() {
        surfaceOverride = null
        invalidate()
    }

    var material: GlassMaterial = GlassMaterial.CLEAR
        set(value) {
            field = value
            invalidate()
        }

    var tintColor: Int = Color.TRANSPARENT
        set(value) {
            field = value
            invalidate()
        }

    var tintMix: Float = 0f
        set(value) {
            field = value
            invalidate()
        }

    var cornerRadiusDp: Float = 999f
        set(value) {
            field = value
            invalidate()
        }

    var icon: GlassIconType? = null
        set(value) {
            field = value
            requestLayout()
            invalidate()
        }

    var iconAtStart: Boolean = true
        set(value) {
            field = value
            invalidate()
        }

    var customTextColor: Int? = null
        set(value) {
            field = value
            invalidate()
        }

    /** Hold and drag: button follows pointer slightly via rubber-band and stretches along pull. */
    var pull: Boolean = true

    var shadowInsetDp: Float = 8f

    var onClick: (() -> Unit)? = null

    private val renderer = GlassRenderer()
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        textSize = context.glassSp(buttonSize.textSp)
    }
    private val fontMetrics = Paint.FontMetrics()
    private val darkInkColor = 0xFF1D1D1F.toInt()
    private var cachedBackdrop: WeakReference<GlassBackdropLayout>? = null
    private var backdropResolved = false
    private var insideGlassSurface = false
    private var attached = false

    private val lightRiseSpring = SpringParams(omega = 26.18f, zeta = 0.80f)
    private val lightFadeSpring = SpringParams(omega = 14.96f, zeta = 1.0f)
    private val pullSpring = SpringParams(omega = 20f, zeta = 0.62f)

    private val pressSpring = SpringState(0f, 0f)
    private val lightSpring = SpringState(0f, 0f)
    private val pullXSpring = SpringState(0f, 0f)
    private val pullYSpring = SpringState(0f, 0f)

    private var pressTarget = 0f
    private var lightTarget = 0f
    private var pullTargetX = 0f
    private var pullTargetY = 0f
    private var downX = 0f
    private var downY = 0f
    private var pressOriginX = 0f
    private var pressOriginY = 0f
    private var pointerX = 0f
    private var pointerY = 0f
    private var swapStartNs = 0L
    private var swapActive = false
    private var animating = false
    private var lastFrameNs = 0L

    private val themeListener: () -> Unit = {
        invalidate()
    }

    init {
        isClickable = true
        isFocusable = true
        val targetAlpha = if (!isEnabled) 0.42f else 1f
        if (alpha != targetAlpha) alpha = targetAlpha
    }

    override fun setEnabled(enabled: Boolean) {
        super.setEnabled(enabled)
        val targetAlpha = if (!enabled) 0.42f else 1f
        if (alpha != targetAlpha) alpha = targetAlpha
    }

    fun triggerTextReveal() {
        if (!GlassConfig.isReducedMotion() && text.isNotEmpty()) {
            swapStartNs = System.nanoTime()
            swapActive = true
            scheduleTick()
        }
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

    private fun hasGlassSurfaceAncestor(): Boolean {
        var p = parent
        while (p is View) {
            if (p is GlassSurfaceView) return true
            p = p.parent
        }
        return false
    }

    private fun syncHardwareLayer() {
        val wantHw = attached &&
            !insideGlassSurface &&
            !animating &&
            !swapActive &&
            width > 0 &&
            height > 0 &&
            width.toLong() * height.toLong() <= 1_500_000L
        val target = if (wantHw) LAYER_TYPE_HARDWARE else LAYER_TYPE_NONE
        if (layerType != target) {
            setLayerType(target, null)
        }
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        attached = true
        GlassConfig.addThemeListener(themeListener)
        val found = GlassBackdropLayout.findNearest(this)
        cachedBackdrop = found?.let { WeakReference(it) }
        backdropResolved = found != null
        insideGlassSurface = hasGlassSurfaceAncestor()
        syncHardwareLayer()
    }

    override fun onDetachedFromWindow() {
        attached = false
        GlassConfig.removeThemeListener(themeListener)
        removeCallbacks(tick)
        cachedBackdrop = null
        backdropResolved = false
        insideGlassSurface = false
        animating = false
        swapActive = false
        lastFrameNs = 0L
        if (layerType != LAYER_TYPE_NONE) {
            setLayerType(LAYER_TYPE_NONE, null)
        }
        super.onDetachedFromWindow()
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        syncHardwareLayer()
    }

    private val tick = object : Runnable {
        override fun run() {
            if (!animating || !isAttachedToWindow) {
                animating = false
                lastFrameNs = 0L
                syncHardwareLayer()
                return
            }
            val now = System.nanoTime()
            val dt = if (lastFrameNs == 0L) 1f / 60f else ((now - lastFrameNs) / 1e9f).coerceIn(0f, 1f / 30f)
            lastFrameNs = now
            val rm = GlassConfig.isReducedMotion()
            val m1 = pressSpring.step(pressTarget, GlassSprings.PRESS, dt, rm)
            val m2 = lightSpring.step(
                lightTarget,
                if (lightTarget > lightSpring.x) lightRiseSpring else lightFadeSpring,
                dt,
                rm
            )
            val m3 = pullXSpring.step(pullTargetX, pullSpring, dt, rm)
            val m4 = pullYSpring.step(pullTargetY, pullSpring, dt, rm)
            if (swapActive) {
                val elapsed = (now - swapStartNs) / 1e9f
                if (elapsed >= 0.34f + text.length * 0.01f) swapActive = false
            }
            invalidate()
            if (m1 || m2 || m3 || m4 || swapActive) {
                postOnAnimation(this)
            } else {
                animating = false
                lastFrameNs = 0L
                syncHardwareLayer()
            }
        }
    }

    private fun scheduleTick() {
        if (!animating) {
            animating = true
            lastFrameNs = 0L
            syncHardwareLayer()
            postOnAnimation(tick)
        } else {
            syncHardwareLayer()
        }
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (!isEnabled) return false
        val cx = width * 0.5f
        val cy = height * 0.5f
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                downX = event.x
                downY = event.y
                pressOriginX = event.x - cx
                pressOriginY = event.y - cy
                pointerX = pressOriginX
                pointerY = pressOriginY
                pressTarget = 1f
                pullTargetX = 0f
                pullTargetY = 0f
                lightTarget = if (GlassConfig.palette.isDark) GlassLightSpec.STRENGTH_DARK else GlassLightSpec.STRENGTH_LIGHT
                glassHapticClick()
                scheduleTick()
            }
            MotionEvent.ACTION_MOVE -> {
                pointerX = event.x - cx
                pointerY = event.y - cy
                if (pull && !GlassConfig.isReducedMotion()) {
                    val maxPull = dp(9f)
                    pullTargetX = GlassMath.rubberBand((event.x - downX) * 0.35f, maxPull, 0.55f)
                    pullTargetY = GlassMath.rubberBand((event.y - downY) * 0.35f, maxPull, 0.55f)
                    scheduleTick()
                } else {
                    invalidate()
                }
            }
            MotionEvent.ACTION_UP -> {
                pressTarget = 0f
                lightTarget = 0f
                pullTargetX = 0f
                pullTargetY = 0f
                scheduleTick()
                val slop = dp(12f)
                if (event.x >= -slop && event.x <= width + slop && event.y >= -slop && event.y <= height + slop) {
                    performClick()
                }
            }
            MotionEvent.ACTION_CANCEL -> {
                pressTarget = 0f
                lightTarget = 0f
                pullTargetX = 0f
                pullTargetY = 0f
                scheduleTick()
            }
        }
        return true
    }

    override fun performClick(): Boolean {
        super.performClick()
        onClick?.invoke()
        return true
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val inset = dp(shadowInsetDp) * 2f
        textPaint.textSize = context.glassSp(buttonSize.textSp)
        val labelW = if (text.isNotEmpty()) textPaint.measureText(text) else 0f
        val iconW = if (icon != null) dp(buttonSize.iconDp) else 0f
        val gap = if (icon != null && text.isNotEmpty()) dp(8f) else 0f
        val contentW = labelW + iconW + gap + dp(buttonSize.padHDp) * 2f
        val w = (contentW + inset).toInt()
        val h = (dp(buttonSize.heightDp) + inset).toInt()
        setMeasuredDimension(
            resolveSize(w, widthMeasureSpec),
            resolveSize(h, heightMeasureSpec)
        )
    }

    override fun onDraw(canvas: Canvas) {
        if (width <= 0 || height <= 0) return
        val d = resources.displayMetrics.density
        val inset = dp(shadowInsetDp)
        val pxOff = pullXSpring.x
        val pyOff = pullYSpring.x
        val cx = width * 0.5f + pxOff
        val cy = height * 0.5f + pyOff
        val hw = ((width - inset * 2f) * 0.5f).coerceAtLeast(1f)
        val hh = ((height - inset * 2f) * 0.5f).coerceAtLeast(1f)
        val maxGrowFactor = 1f + (dp(6f) / hw.coerceAtLeast(dp(24f)))
        val swell = (1f + pressSpring.x * 0.065f).coerceAtMost(maxGrowFactor)
        val strain = ((abs(pxOff) - abs(pyOff)) / dp(140f)).coerceIn(-0.055f, 0.055f)
        val stretchX = (swell + strain).coerceAtLeast(0.85f)
        val stretchY = (swell - strain).coerceAtLeast(0.85f)

        val cr = minOf(cornerRadiusDp * d, minOf(hw, hh))
        val p = GlassConfig.palette
        val effectiveSurface = surface
        val len = hypot(pointerX.toDouble(), pointerY.toDouble()).toFloat()
        val ldX = if (lightSpring.x > 0.01f && len > 2f) pointerX / len else 0.55f
        val ldY = if (lightSpring.x > 0.01f && len > 2f) pointerY / len else -0.83f
        val pair = resolveBackdrop()?.getBackdropPairFor(this)

        canvas.save()
        renderer.drawLens(
            canvas,
            GlassDrawParams(
                viewWidth = width.toFloat(),
                viewHeight = height.toFloat(),
                centerX = cx,
                centerY = cy,
                halfW = hw,
                halfH = hh,
                stretchX = stretchX,
                stretchY = stretchY,
                cornerRadius = cr,
                density = d,
                surface = effectiveSurface,
                material = material,
                tintColor = tintColor,
                tintMix = tintMix,
                optics = GlassOptics.forSurface(effectiveSurface),
                palette = p,
                lightDirX = ldX,
                lightDirY = ldY,
                lightMix = if (lightSpring.x > 0.01f) 0.78f else 0.0f,
                pointerX = pressOriginX,
                pointerY = pressOriginY,
                pointerRadius = (maxOf(hw, hh) * 1.4f).coerceIn(36f * d, 180f * d),
                pointerStrength = lightSpring.x,
                shadowOffset = 6f,
                shadowSoft = 5f + pressSpring.x * 3f,
                shadowOpacity = if (p.isDark) 0.14f else 0.04f
            ),
            pair
        )

        // Draw content moving & scaling harmoniously with press swell + gel pull
        canvas.translate(cx, cy)
        canvas.scale(1f + pressSpring.x * 0.028f + strain * 0.5f, 1f + pressSpring.x * 0.028f - strain * 0.5f)

        val fg = customTextColor ?: when {
            material == GlassMaterial.TINTED && tintColor != Color.TRANSPARENT -> {
                val lum = (0.299 * Color.red(tintColor) + 0.587 * Color.green(tintColor) + 0.114 * Color.blue(tintColor)) / 255.0
                if (lum > 0.62) darkInkColor else Color.WHITE
            }
            else -> p.text
        }
        textPaint.color = fg
        val iconSz = dp(buttonSize.iconDp)
        val gap = if (icon != null && text.isNotEmpty()) dp(8f) else 0f
        val textW = if (text.isNotEmpty()) textPaint.measureText(text) else 0f
        val totalW = textW + (if (icon != null) iconSz else 0f) + gap
        var cursorX = -totalW * 0.5f

        if (icon != null && iconAtStart) {
            GlassIcons.draw(canvas, icon!!, cursorX + iconSz * 0.5f, 0f, iconSz, fg, iconSz * 0.115f)
            cursorX += iconSz + gap
        }
        if (text.isNotEmpty()) {
            textPaint.getFontMetrics(fontMetrics)
            val baseY = -(fontMetrics.ascent + fontMetrics.descent) * 0.5f
            if (swapActive) {
                val elapsed = (System.nanoTime() - swapStartNs) / 1e9f
                val rgb = fg and 0x00FFFFFF
                val baseA = (fg ushr 24) and 0xFF
                for (i in text.indices) {
                    val cw = textPaint.measureText(text, i, i + 1)
                    val prog = ((elapsed - i * 0.010f) / 0.25f).coerceIn(0f, 1f)
                    val ease = 1f - (1f - prog) * (1f - prog) * (1f - prog)
                    textPaint.color = rgb or (((baseA * ease).toInt()) shl 24)
                    canvas.drawText(text, i, i + 1, cursorX, baseY + (1f - ease) * dp(4.5f), textPaint)
                    cursorX += cw
                }
            } else {
                canvas.drawText(text, cursorX, baseY, textPaint)
                cursorX += textW
            }
            cursorX += gap
        }
        if (icon != null && !iconAtStart) {
            GlassIcons.draw(canvas, icon!!, cursorX + iconSz * 0.5f, 0f, iconSz, fg, iconSz * 0.115f)
        }
        canvas.restore()
    }
}
