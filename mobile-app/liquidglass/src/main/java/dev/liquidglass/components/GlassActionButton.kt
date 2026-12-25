package dev.liquidglass.components

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.View
import dev.liquidglass.core.GlassBackdropLayout
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassIconType
import dev.liquidglass.core.GlassIcons
import dev.liquidglass.core.GlassLightSpec
import dev.liquidglass.core.GlassRenderer
import dev.liquidglass.core.GlassSprings
import dev.liquidglass.core.GlassSurface
import dev.liquidglass.core.SpringParams
import dev.liquidglass.core.SpringState
import dev.liquidglass.core.dp
import dev.liquidglass.core.glassHapticClick
import dev.liquidglass.core.glassHapticConfirm
import dev.liquidglass.core.glassSp
import java.lang.ref.WeakReference

enum class GlassActionState {
    IDLE,
    LOADING,
    DONE
}

/**
 * `GlassActionButton` (Merge) — matches `glass-action-button.tsx`:
 * - Idle: `[ Deploy to production ]  ( → )` — arrow floats apart on the right as a metaball droplet.
 * - Loading: `[ Deploying…    ◌ ]` — droplet melts into right end; spinner turns where the arrow was.
 * - Done: `[ Deployed    ✓ ]` — self-drawing checkmark draws on the right while the glass pulses/swells
 *   and the label reveals letter-by-letter (`GlassSwap`).
 */
class GlassActionButton @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    var idleLabel: String = "Deploy to production"
        set(value) {
            field = value
            if (state == GlassActionState.IDLE) syncLabelTarget(animateSwap = false)
            requestLayout()
            invalidate()
        }
    var loadingLabel: String = "Deploying…"
        set(value) {
            field = value
            if (state == GlassActionState.LOADING) syncLabelTarget(animateSwap = false)
            requestLayout()
            invalidate()
        }
    var doneLabel: String = "Deployed"
        set(value) {
            field = value
            if (state == GlassActionState.DONE) syncLabelTarget(animateSwap = false)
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

    var tintColor: Int = Color.TRANSPARENT
    var tintMix: Float = 0f
    var onAction: ((complete: () -> Unit) -> Unit)? = null

    var state: GlassActionState = GlassActionState.IDLE
        private set

    private val renderer = GlassRenderer()
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        textSize = context.glassSp(14.5f)
    }
    private val spinPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
    }
    private val arcRect = RectF()
    private val fontMetrics = Paint.FontMetrics()
    private val emptyDrop = floatArrayOf(0f, 0f, 0f, 0f)
    private val arrowDrop = floatArrayOf(0f, 0f, 0f, 0f)
    private var cachedBackdrop: WeakReference<GlassBackdropLayout>? = null
    private var backdropResolved = false

    private val widthSpringParams = SpringParams(omega = 18f, zeta = 0.88f)
    private val checkSpringParams = SpringParams(omega = 16f, zeta = 0.95f)
    private val lightRiseParams = SpringParams(omega = 26.18f, zeta = 0.80f)
    private val lightFadeParams = SpringParams(omega = 14.96f, zeta = 1.0f)

    // 1.0 = droplet separated out, 0.0 = melted completely into main pill
    private val mergeSpring = SpringState(1f, 0f)
    private val pressSpring = SpringState(0f, 0f)
    private val pulseSpring = SpringState(0f, 0f)
    private val checkSpring = SpringState(0f, 0f)
    private val lightSpring = SpringState(0f, 0f)
    private val labelWidthSpring = SpringState(0f, 0f)

    private var mergeTarget = 1f
    private var pressTarget = 0f
    private var pulseHoldSec = 0f
    private var checkTarget = 0f
    private var lightTarget = 0f
    private var labelWidthTarget = 0f
    private var spinDeg = 0f
    private var pressOriginX = 0f
    private var pressOriginY = 0f
    private var swapStartNs = 0L
    private var swapActive = false
    private var actionSeq = 0
    private var animating = false
    private var lastFrameNs = 0L

    private val themeListener: () -> Unit = {
        invalidate()
    }

    init {
        isClickable = true
        isFocusable = true
        val initW = textPaint.measureText(idleLabel)
        labelWidthTarget = initW
        labelWidthSpring.snap(initW)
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
        if (state == GlassActionState.LOADING && isShown) scheduleTick()
    }

    override fun onDetachedFromWindow() {
        GlassConfig.removeThemeListener(themeListener)
        removeCallbacks(tick)
        cachedBackdrop = null
        backdropResolved = false
        actionSeq++
        animating = false
        lastFrameNs = 0L
        super.onDetachedFromWindow()
    }

    override fun onVisibilityChanged(changedView: View, visibility: Int) {
        super.onVisibilityChanged(changedView, visibility)
        if (visibility == VISIBLE && isShown && isAttachedToWindow && state == GlassActionState.LOADING) {
            scheduleTick()
        } else if (!isShown && animating && state == GlassActionState.LOADING) {
            removeCallbacks(tick)
            animating = false
            lastFrameNs = 0L
        }
    }

    private fun activeLabel(): String = when (state) {
        GlassActionState.IDLE -> idleLabel
        GlassActionState.LOADING -> loadingLabel
        GlassActionState.DONE -> doneLabel
    }

    private fun syncLabelTarget(animateSwap: Boolean) {
        val lbl = activeLabel()
        labelWidthTarget = textPaint.measureText(lbl)
        if (!isAttachedToWindow || GlassConfig.isReducedMotion()) {
            labelWidthSpring.snap(labelWidthTarget)
            swapActive = false
        } else if (animateSwap) {
            swapStartNs = System.nanoTime()
            swapActive = true
        }
    }

    fun startAction() {
        if (state != GlassActionState.IDLE) return
        val seq = ++actionSeq
        state = GlassActionState.LOADING
        mergeTarget = 0f
        checkTarget = 0f
        checkSpring.snap(0f)
        syncLabelTarget(animateSwap = true)
        glassHapticClick()
        scheduleTick()
        val cb = onAction
        if (cb != null) {
            cb { if (seq == actionSeq) markDone() }
        } else {
            postDelayed({ if (seq == actionSeq && state == GlassActionState.LOADING) markDone() }, 1350L)
        }
    }

    fun markDone() {
        if (state == GlassActionState.DONE) return
        state = GlassActionState.DONE
        mergeTarget = 0f
        checkTarget = 1f
        // Success swell pulse (`pulseHold` in glass-action-button.tsx: check 0.54s + wait 0.6s)
        pulseHoldSec = 0.85f
        syncLabelTarget(animateSwap = true)
        glassHapticConfirm()
        scheduleTick()
    }

    fun reset() {
        actionSeq++
        val changed = state != GlassActionState.IDLE
        state = GlassActionState.IDLE
        mergeTarget = 1f
        checkTarget = 0f
        pulseHoldSec = 0f
        syncLabelTarget(animateSwap = changed)
        scheduleTick()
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
            if (pulseHoldSec > 0f) pulseHoldSec = (pulseHoldSec - dt).coerceAtLeast(0f)

            val m1 = mergeSpring.step(
                mergeTarget,
                if (mergeTarget < mergeSpring.x) GlassSprings.DROPLET_IN else GlassSprings.DROPLET_OUT,
                dt,
                rm
            )
            val m2 = pressSpring.step(pressTarget, GlassSprings.PRESS, dt, rm)
            val m3 = pulseSpring.step(if (pulseHoldSec > 0f) 1f else 0f, GlassSprings.PRESS, dt, rm)
            val m4 = checkSpring.step(checkTarget, checkSpringParams, dt, rm)
            val m5 = lightSpring.step(
                lightTarget,
                if (lightTarget > lightSpring.x) lightRiseParams else lightFadeParams,
                dt,
                rm
            )
            val m6 = labelWidthSpring.step(labelWidthTarget, widthSpringParams, dt, rm)

            val loading = state == GlassActionState.LOADING && isShown
            if (loading) spinDeg = (spinDeg + dt * 420f) % 360f
            if (swapActive) {
                val elapsed = (now - swapStartNs) / 1e9f
                if (elapsed >= 0.28f + activeLabel().length * 0.01f) swapActive = false
            }
            invalidate()
            if (m1 || m2 || m3 || m4 || m5 || m6 || loading || swapActive || pulseHoldSec > 0f) {
                postOnAnimation(this)
            } else {
                animating = false
                lastFrameNs = 0L
            }
        }
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                pressOriginX = event.x
                pressOriginY = event.y
                pressTarget = 1f
                lightTarget = if (GlassConfig.palette.isDark) GlassLightSpec.STRENGTH_DARK else GlassLightSpec.STRENGTH_LIGHT
                scheduleTick()
            }
            MotionEvent.ACTION_UP -> {
                pressTarget = 0f
                lightTarget = 0f
                scheduleTick()
                val slop = dp(10f)
                if (event.x >= -slop && event.x <= width + slop && event.y >= -slop && event.y <= height + slop) {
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
        super.performClick()
        if (state == GlassActionState.IDLE) startAction()
        return true
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val inset = dp(8f) * 2f
        val maxLabel = maxOf(
            textPaint.measureText(idleLabel),
            textPaint.measureText(loadingLabel),
            textPaint.measureText(doneLabel)
        )
        val pillH = dp(48f)
        // Apart: padLeft(22dp) + label + padRight(20dp) + gap(12dp) + droplet(48dp)
        val maxTotalW = dp(22f) + maxLabel + dp(20f) + dp(12f) + pillH
        val w = (maxTotalW + inset + dp(6f)).toInt()
        val h = (pillH + inset).toInt()
        setMeasuredDimension(
            resolveSize(w, widthMeasureSpec),
            resolveSize(h, heightMeasureSpec)
        )
    }

    override fun onDraw(canvas: Canvas) {
        if (width <= 0 || height <= 0) return
        val d = resources.displayMetrics.density
        val inset = dp(8f)
        val p = GlassConfig.palette
        val cy = height * 0.5f
        val pillH = (height - inset * 2f).coerceAtLeast(dp(36f))
        val pillR = pillH * 0.5f
        val sep = mergeSpring.x.coerceIn(0f, 1.12f)
        val sepClamped = sep.coerceIn(0f, 1f)
        val padL = dp(22f)
        val padIdleR = dp(20f)
        val mergedSlot = dp(42f) // Right icon slot when merged (`sizes.lg.merged = 42` in glass-action-button.tsx)
        val gap = dp(11f)        // Gap between body and separated droplet (`0.25 * h`)

        val curLabelW = labelWidthSpring.x.coerceAtLeast(dp(24f))
        val rightSpace = padIdleR * sepClamped + mergedSlot * (1f - sepClamped)
        val bodyW = (padL + curLabelW + rightSpace).coerceAtLeast(pillH)

        val swell = 1f + pressSpring.x * 0.035f + pulseSpring.x * 0.045f
        val bodyCx = inset + bodyW * 0.5f
        val bodyHx = bodyW * 0.5f * swell
        val bodyHy = pillR * (1f + pressSpring.x * 0.045f + pulseSpring.x * 0.055f)

        val dropletR = pillR * (0.94f + 0.06f * sepClamped)
        val dropCx = inset + bodyW + gap * sep - dropletR * (1f - sepClamped) * 0.55f + dropletR * sepClamped
        val dropRadius = (dropletR * sepClamped).coerceAtLeast(0f)
        arrowDrop[0] = dropCx
        arrowDrop[1] = cy
        arrowDrop[2] = dropRadius
        arrowDrop[3] = dropRadius

        val pair = resolveBackdrop()?.getBackdropPairFor(this)

        renderer.drawMetaball(
            canvas = canvas,
            viewW = width.toFloat(),
            viewH = height.toFloat(),
            bodyCx = bodyCx,
            bodyCy = cy,
            bodyHx = bodyHx,
            bodyHy = bodyHy,
            bodyR = bodyHy,
            drop1 = arrowDrop,
            drop2 = emptyDrop,
            drop3 = emptyDrop,
            smoothPx = dp(12f),
            density = d,
            surface = surface,
            tintColor = tintColor,
            tintMix = tintMix,
            pointerX = pressOriginX,
            pointerY = pressOriginY,
            pointerStrength = (lightSpring.x + pulseSpring.x * 0.16f).coerceAtMost(0.45f),
            pair = pair
        )

        val label = activeLabel()
        val fg = p.text
        textPaint.color = fg
        textPaint.getFontMetrics(fontMetrics)
        val baseY = cy - (fontMetrics.ascent + fontMetrics.descent) * 0.5f
        val contentScale = 1f + pulseSpring.x * 0.025f

        canvas.save()
        canvas.scale(contentScale, contentScale, bodyCx, cy)
        var x = inset + padL
        if (swapActive) {
            val elapsed = (System.nanoTime() - swapStartNs) / 1e9f
            val rgb = fg and 0x00FFFFFF
            val baseA = (fg ushr 24) and 0xFF
            for (i in label.indices) {
                val cw = textPaint.measureText(label, i, i + 1)
                val prog = ((elapsed - i * 0.010f) / 0.25f).coerceIn(0f, 1f)
                val ease = 1f - (1f - prog) * (1f - prog) * (1f - prog)
                textPaint.color = rgb or (((baseA * ease).toInt()) shl 24)
                canvas.drawText(label, i, i + 1, x, baseY + (1f - ease) * dp(4f), textPaint)
                x += cw
            }
        } else {
            canvas.drawText(label, x, baseY, textPaint)
        }

        // Right-end slot where the droplet merged in: spinner while LOADING, self-drawing check when DONE
        val mergedIconCx = inset + bodyW - mergedSlot * 0.5f - dp(2f)
        val iconSz = dp(18f)
        if (state == GlassActionState.LOADING) {
            val spinAlpha = (1f - sepClamped * 1.4f).coerceIn(0f, 1f)
            if (spinAlpha > 0.02f) {
                spinPaint.color = (fg and 0x00FFFFFF) or (((spinAlpha * 255).toInt()) shl 24)
                spinPaint.strokeWidth = dp(2.2f)
                val sr = iconSz * 0.38f
                arcRect.set(mergedIconCx - sr, cy - sr, mergedIconCx + sr, cy + sr)
                canvas.drawArc(arcRect, spinDeg, 260f, false, spinPaint)
            }
        } else if (state == GlassActionState.DONE) {
            val ck = checkSpring.x.coerceIn(0f, 1f)
            if (ck > 0.02f) {
                GlassIcons.draw(canvas, GlassIconType.CHECK, mergedIconCx, cy, iconSz, fg, dp(2.35f), ck)
            }
        }
        canvas.restore()

        // Arrow riding inside the separated droplet on the right
        if (sepClamped > 0.14f) {
            val aAlpha = ((sepClamped - 0.14f) / 0.65f).coerceIn(0f, 1f)
            val arrowColor = (fg and 0x00FFFFFF) or (((aAlpha * 255).toInt()) shl 24)
            GlassIcons.draw(canvas, GlassIconType.ARROW_RIGHT, dropCx, cy, dp(18.5f), arrowColor, dp(2.1f))
        }
    }
}
