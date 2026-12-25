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
import dev.liquidglass.core.withAlpha
import java.lang.ref.WeakReference
import kotlin.math.hypot

data class GlassGroupAction(
    val label: String,
    val icon: GlassIconType? = null,
    val separatorBefore: Boolean = false
)

/**
 * `GlassButtonGroup` (Share) — related actions sharing a single continuous body of liquid glass.
 * Matches `glass-button-group.tsx`: half-height subtle separators (`opacity 0.20`), unified press
 * swell across the shared glass body, and localized radial press light without jarring text tinting.
 */
class GlassButtonGroup @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    var actions: List<GlassGroupAction> = listOf(
        GlassGroupAction("Back"),
        GlassGroupAction("Archive"),
        GlassGroupAction("Report"),
        GlassGroupAction("Snooze")
    )
        set(value) {
            field = value.ifEmpty { listOf(GlassGroupAction("OK")) }
            requestLayout()
            invalidate()
        }

    var vertical: Boolean = false
        set(value) {
            field = value
            requestLayout()
            invalidate()
        }

    var showDividers: Boolean = true
        set(value) {
            field = value
            invalidate()
        }

    private var surfaceOverride: GlassSurface? = null
    var surface: GlassSurface
        get() = surfaceOverride ?: GlassConfig.defaultSurface
        set(value) {
            surfaceOverride = value
            invalidate()
        }

    var onActionClicked: ((index: Int, action: GlassGroupAction) -> Unit)? = null

    private val renderer = GlassRenderer()
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        textAlign = Paint.Align.CENTER
        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        textSize = context.glassSp(13.5f)
    }
    private val dividerPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val activePillPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val fontMetrics = Paint.FontMetrics()
    private var cachedBackdrop: WeakReference<GlassBackdropLayout>? = null
    private var backdropResolved = false
    private var insideGlassSurface = false
    private var attached = false

    private val lightRiseParams = SpringParams(omega = 26.18f, zeta = 0.80f)
    private val lightFadeParams = SpringParams(omega = 14.96f, zeta = 1.0f)

    private val pressSpring = SpringState(0f, 0f)
    private val lightSpring = SpringState(0f, 0f)
    private var pressedIdx = -1
    private var pressOriginX = 0f
    private var pressOriginY = 0f
    private var pointerX = 0f
    private var pointerY = 0f
    private var animating = false
    private var lastFrameNs = 0L

    private val themeListener: () -> Unit = {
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

    private fun scheduleTick() {
        if (!animating) {
            animating = true
            lastFrameNs = 0L
            syncHardwareLayer()
            postOnAnimation(tick)
        }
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
            val goal = if (pressedIdx >= 0) 1f else 0f
            val lGoal = if (pressedIdx >= 0) {
                if (GlassConfig.palette.isDark) GlassLightSpec.STRENGTH_DARK else GlassLightSpec.STRENGTH_LIGHT
            } else 0f
            val m1 = pressSpring.step(goal, GlassSprings.PRESS, dt, rm)
            val m2 = lightSpring.step(
                lGoal,
                if (lGoal > lightSpring.x) lightRiseParams else lightFadeParams,
                dt,
                rm
            )
            invalidate()
            if (m1 || m2) postOnAnimation(this) else {
                animating = false
                lastFrameNs = 0L
                syncHardwareLayer()
            }
        }
    }

    private fun hitIndex(x: Float, y: Float): Int {
        val inset = dp(8f)
        val n = actions.size.coerceAtLeast(1)
        return if (vertical) {
            val cell = (height - inset * 2f) / n
            ((y - inset) / cell).toInt().coerceIn(0, n - 1)
        } else {
            val cell = (width - inset * 2f) / n
            ((x - inset) / cell).toInt().coerceIn(0, n - 1)
        }
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        val cx = width * 0.5f
        val cy = height * 0.5f
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                pressedIdx = hitIndex(event.x, event.y)
                pressOriginX = event.x - cx
                pressOriginY = event.y - cy
                pointerX = pressOriginX
                pointerY = pressOriginY
                glassHapticClick()
                scheduleTick()
            }
            MotionEvent.ACTION_MOVE -> {
                pointerX = event.x - cx
                pointerY = event.y - cy
                if (event.x >= 0f && event.x <= width && event.y >= 0f && event.y <= height) {
                    val next = hitIndex(event.x, event.y)
                    if (next != pressedIdx) {
                        pressedIdx = next
                        pressOriginX = event.x - cx
                        pressOriginY = event.y - cy
                    }
                } else {
                    pressedIdx = -1
                }
                scheduleTick()
            }
            MotionEvent.ACTION_UP -> {
                val inside = event.x >= 0f && event.x <= width && event.y >= 0f && event.y <= height
                val idx = hitIndex(event.x, event.y)
                pressedIdx = -1
                scheduleTick()
                if (inside) {
                    onActionClicked?.invoke(idx, actions[idx])
                }
            }
            MotionEvent.ACTION_CANCEL -> {
                pressedIdx = -1
                scheduleTick()
            }
        }
        return true
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val inset = dp(8f) * 2f
        val n = actions.size.coerceAtLeast(1)
        if (vertical) {
            setMeasuredDimension(
                resolveSize((dp(180f) + inset).toInt(), widthMeasureSpec),
                resolveSize((dp(42f) * n + dp(8f) + inset).toInt(), heightMeasureSpec)
            )
        } else {
            val maxText = actions.maxOf { textPaint.measureText(it.label) + if (it.icon != null) dp(22f) else 0f }
            val cellW = maxOf(dp(72f), maxText + dp(24f))
            setMeasuredDimension(
                resolveSize((cellW * n + dp(8f) + inset).toInt(), widthMeasureSpec),
                resolveSize((dp(44f) + inset).toInt(), heightMeasureSpec)
            )
        }
    }

    override fun onDraw(canvas: Canvas) {
        if (width <= 0 || height <= 0) return
        val d = resources.displayMetrics.density
        val inset = dp(8f)
        val p = GlassConfig.palette
        val hw = ((width - inset * 2f) * 0.5f).coerceAtLeast(1f)
        val hh = ((height - inset * 2f) * 0.5f).coerceAtLeast(1f)
        val maxScale = 1f + dp(5f) / maxOf(hw, hh)
        val scale = (1f + pressSpring.x * 0.035f).coerceAtMost(maxScale)
        val effectiveSurface = surface
        val len = hypot(pointerX.toDouble(), pointerY.toDouble()).toFloat()
        val ldX = if (lightSpring.x > 0.01f && len > 2f) pointerX / len else 0.55f
        val ldY = if (lightSpring.x > 0.01f && len > 2f) pointerY / len else -0.83f
        val pair = resolveBackdrop()?.getBackdropPairFor(this)

        renderer.drawLens(
            canvas,
            GlassDrawParams(
                viewWidth = width.toFloat(),
                viewHeight = height.toFloat(),
                centerX = width * 0.5f,
                centerY = height * 0.5f,
                halfW = hw,
                halfH = hh,
                stretchX = scale,
                stretchY = scale,
                cornerRadius = if (vertical) dp(20f) else hh,
                density = d,
                surface = effectiveSurface,
                optics = GlassOptics.forSurface(effectiveSurface),
                palette = p,
                lightDirX = ldX,
                lightDirY = ldY,
                lightMix = if (lightSpring.x > 0.01f) 0.72f else 0f,
                pointerX = pressOriginX,
                pointerY = pressOriginY,
                pointerRadius = (minOf(hw, hh) * 2.2f).coerceAtLeast(48f * d),
                pointerStrength = lightSpring.x,
                shadowOffset = if (vertical) 4f else 6f,
                shadowSoft = if (vertical) 5f else 6f,
                shadowOpacity = if (p.isDark) 0.14f else 0.04f
            ),
            pair
        )

        canvas.save()
        canvas.scale(1f + pressSpring.x * 0.018f, 1f + pressSpring.x * 0.018f, width * 0.5f, height * 0.5f)

        val n = actions.size.coerceAtLeast(1)
        val innerPad = dp(4f)
        // Half-height hairline rule (`rules.md = h-4 = 16dp`, `opacity-20` in glass-button-group.tsx)
        dividerPaint.strokeWidth = dp(0.9f)
        dividerPaint.color = withAlpha(p.text, 0.18f)
        textPaint.getFontMetrics(fontMetrics)

        actions.forEachIndexed { i, act ->
            val cellCx: Float
            val cellCy: Float
            val cellW: Float
            val cellH: Float
            val drawSep = (showDividers && i > 0) || act.separatorBefore
            if (vertical) {
                cellW = hw * 2f - innerPad * 2f
                cellH = (hh * 2f - innerPad * 2f) / n
                cellCx = width * 0.5f
                cellCy = inset + innerPad + cellH * (i + 0.5f)
                if (drawSep && i > 0) {
                    val ly = inset + innerPad + cellH * i
                    canvas.drawLine(inset + dp(14f), ly, width - inset - dp(14f), ly, dividerPaint)
                }
            } else {
                cellW = (hw * 2f - innerPad * 2f) / n
                cellH = hh * 2f - innerPad * 2f
                cellCx = inset + innerPad + cellW * (i + 0.5f)
                cellCy = height * 0.5f
                if (drawSep && i > 0) {
                    val lx = inset + innerPad + cellW * i
                    val halfRule = dp(8f)
                    canvas.drawLine(lx, cellCy - halfRule, lx, cellCy + halfRule, dividerPaint)
                }
            }

            if (i == pressedIdx && pressSpring.x > 0.02f) {
                activePillPaint.color = withAlpha(if (p.isDark) Color.WHITE else Color.BLACK, 0.06f * pressSpring.x.coerceIn(0f, 1f))
                val r = cellH * 0.5f
                canvas.drawRoundRect(
                    cellCx - cellW * 0.48f,
                    cellCy - cellH * 0.46f,
                    cellCx + cellW * 0.48f,
                    cellCy + cellH * 0.46f,
                    r,
                    r,
                    activePillPaint
                )
            }

            val fg = p.text
            textPaint.color = fg
            val baseY = cellCy - (fontMetrics.ascent + fontMetrics.descent) * 0.5f
            if (act.icon != null) {
                val tw = textPaint.measureText(act.label)
                val gap = if (act.label.isNotEmpty()) dp(6f) else 0f
                val isz = dp(15.5f)
                val startX = cellCx - (tw + isz + gap) * 0.5f
                GlassIcons.draw(canvas, act.icon, startX + isz * 0.5f, cellCy, isz, fg, dp(1.8f))
                if (act.label.isNotEmpty()) {
                    textPaint.textAlign = Paint.Align.LEFT
                    canvas.drawText(act.label, startX + isz + gap, baseY, textPaint)
                    textPaint.textAlign = Paint.Align.CENTER
                }
            } else {
                canvas.drawText(act.label, cellCx, baseY, textPaint)
            }
        }
        canvas.restore()
    }
}
