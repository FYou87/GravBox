package dev.liquidglass.components

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapShader
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.Typeface
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.View
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassDrawParams
import dev.liquidglass.core.GlassMaterial
import dev.liquidglass.core.GlassOptics
import dev.liquidglass.core.GlassRenderer
import dev.liquidglass.core.GlassSprings
import dev.liquidglass.core.GlassSurface
import dev.liquidglass.core.SpringParams
import dev.liquidglass.core.SpringState
import dev.liquidglass.core.dp
import dev.liquidglass.core.glassHapticConfirm
import dev.liquidglass.core.glassHapticTick
import dev.liquidglass.core.glassSp
import dev.liquidglass.core.withAlpha
import kotlin.math.abs
import kotlin.math.exp

/**
 * `GlassSlideToConfirm` (Drag) — matches `glass-slide-to-confirm.tsx`:
 * - Idle: thumb rests at start; continuous 2.0s band shimmer crosses the dim instruction label.
 * - Drag: clear refractive lens swells (`+12%`), stretches with speed (`+20% W / -12% H`), pulls a
 *   trailing accent fill (`TAIL: ω=17, ζ=0.8`) connected by a pinching liquid bridge, and bulges
 *   the surrounding track membrane (`MEMBRANE: ω=24, ζ=0.32`).
 * - Confirm (on reaching end while dragging, releasing >= 0.88, or flick >= 0.6 px/ms past 0.5):
 *   track collapses from left into a circle around the thumb (`DRAW: ω=13.4, ζ=1`), confirmed label
 *   appears beside it, thumb dissolves into `accentColor`, pops (`+12%`), and its chevron 3-point
 *   stroke bends smoothly into a checkmark!
 */
class GlassSlideToConfirm @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    var label: String = "Slide to confirm"
        set(value) {
            if (field != value) {
                field = value
                trackDirty = true
                invalidate()
            }
        }
    var confirmedLabel: String = "Confirmed"
        set(value) {
            if (field != value) {
                field = value
                trackDirty = true
                invalidate()
            }
        }
    var accentColor: Int = Color.parseColor("#3291FF")
        set(value) {
            if (field != value) {
                field = value
                trackDirty = true
                invalidate()
            }
        }
    var fillTrail: Boolean = true
        set(value) {
            if (field != value) {
                field = value
                trackDirty = true
                invalidate()
            }
        }
    var shimmerEnabled: Boolean = true
        set(value) {
            if (field != value) {
                field = value
                trackDirty = true
                if (value && isAttachedToWindow && isShown && !confirmed && !GlassConfig.isReducedMotion()) {
                    scheduleTick()
                }
                invalidate()
            }
        }
    var onConfirmed: (() -> Unit)? = null

    var confirmed: Boolean = false
        private set

    private val renderer = GlassRenderer()
    private val trackPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val markPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
    }
    private val labelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        textAlign = Paint.Align.CENTER
        textSize = context.glassSp(15f)
    }
    private val statusPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        textAlign = Paint.Align.RIGHT
        textSize = context.glassSp(15f)
    }
    private val rect = RectF()
    private val fillPath = Path()
    private val bedPath = Path()
    private val markPath = Path()
    private val labelFontMetrics = Paint.FontMetrics()
    private val shimmerColors = IntArray(3)
    private val shimmerStops = floatArrayOf(0f, 0.5f, 1f)

    private var trackBmp: Bitmap? = null
    private var trackCanvas: Canvas? = null
    private var trackShader: BitmapShader? = null
    private var trackDirty = true
    private var lastTrackDark = false
    private var lastTrackProg = Float.NaN
    private var lastTrackTail = Float.NaN
    private var lastTrackCollapse = Float.NaN
    private var lastTrackBulge = Float.NaN
    private var lastTrackMorph = Float.NaN
    private var lastTrackThumbCx = Float.NaN
    private var lastTrackShimmer = Float.NaN
    private var lastTrackShimmerActive = false

    // Exact springs from `glass-slide-to-confirm.tsx`
    private val tailParams = SpringParams(omega = 17f, zeta = 0.8f)
    private val membraneParams = SpringParams(omega = 24f, zeta = 0.32f)
    private val drawParams = SpringParams(omega = 13.4f, zeta = 1.0f)
    private val morphParams = SpringParams(omega = 20f, zeta = 1.0f)
    private val homeParams = SpringParams(omega = 22f, zeta = 0.75f)

    private val posSpring = SpringState(0f, 0f)      // 0..1 thumb progress
    private val tailSpring = SpringState(0f, 0f)     // trailing fill tail
    private val liftSpring = SpringState(0f, 0f)     // 0 resting, 1 held/moving
    private val swellSpring = SpringState(0f, 0f)    // track membrane bulge
    private val collapseSpring = SpringState(0f, 0f) // 0 full track, 1 drawn into circle around thumb
    private val morphSpring = SpringState(0f, 0f)    // 0 chevron -> 1 checkmark
    private val popSpring = SpringState(0f, 0f)      // check arrival pop

    private var dragging = false
    private var reopening = false
    private var homing = false
    private var greeted = false
    private var dragStartX = 0f
    private var dragStartProg = 0f
    private var dragTarget = 0f
    private val touchTrail = ArrayDeque<Pair<Float, Long>>(12)
    private var animating = false
    private var lastFrameNs = 0L
    private var shimmerPhase = 0f

    private val themeListener: () -> Unit = {
        trackDirty = true
        invalidate()
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        GlassConfig.addThemeListener(themeListener)
        trackDirty = true
        if (shimmerEnabled && isShown && !GlassConfig.isReducedMotion() && !confirmed) scheduleTick()
    }

    override fun onDetachedFromWindow() {
        GlassConfig.removeThemeListener(themeListener)
        removeCallbacks(tick)
        trackBmp = null
        trackCanvas = null
        trackShader = null
        trackDirty = true
        animating = false
        lastFrameNs = 0L
        super.onDetachedFromWindow()
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        trackDirty = true
    }

    override fun onVisibilityChanged(changedView: View, visibility: Int) {
        super.onVisibilityChanged(changedView, visibility)
        if (visibility == VISIBLE && isShown && isAttachedToWindow) {
            if (shimmerEnabled && !confirmed && !GlassConfig.isReducedMotion()) {
                scheduleTick()
            }
        } else if (!isShown && animating && !dragging) {
            removeCallbacks(tick)
            animating = false
            lastFrameNs = 0L
            reopening = false
            homing = false
            val rest = if (confirmed) 1f else 0f
            posSpring.snap(rest)
            tailSpring.snap(rest)
            liftSpring.snap(0f)
            swellSpring.snap(0f)
            collapseSpring.snap(rest)
            morphSpring.snap(rest)
            popSpring.snap(0f)
            trackDirty = true
        }
    }

    fun reset() {
        if (!confirmed && dragTarget == 0f) return
        confirmed = false
        greeted = false
        dragTarget = 0f
        if (collapseSpring.x > 0.12f) {
            reopening = true
        } else {
            reopening = false
            homing = true
        }
        scheduleTick()
    }

    private fun commitConfirm() {
        if (confirmed) return
        confirmed = true
        dragging = false
        reopening = false
        dragTarget = 1f
        parent?.requestDisallowInterceptTouchEvent(false)
        glassHapticConfirm()
        onConfirmed?.invoke()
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

            // Reopening waits at the right end until the track opens (`REOPEN = 0.09`), then flies home!
            if (reopening && collapseSpring.x <= 0.09f) {
                reopening = false
                homing = true
            }

            val targetPos = when {
                confirmed || reopening -> 1f
                dragging -> dragTarget
                else -> 0f
            }
            val posParams = when {
                dragging -> GlassSprings.DRAG
                homing -> homeParams
                else -> GlassSprings.SLIDE
            }
            val m1 = posSpring.step(targetPos, posParams, dt, rm)
            if (!m1) homing = false

            val m2 = tailSpring.step(posSpring.x, tailParams, dt, rm)
            val traveling = !dragging && !confirmed && !reopening && abs(posSpring.x - targetPos) > 0.04f
            val m3 = liftSpring.step(if (dragging || traveling) 1f else 0f, GlassSprings.PRESS, dt, rm)
            val m4 = swellSpring.step(if (dragging) 1f else 0f, membraneParams, dt, rm)

            val collapseGoal = if (confirmed && posSpring.x >= 0.92f) 1f else 0f
            val m5 = collapseSpring.step(collapseGoal, drawParams, dt, rm)

            val fullyDrawn = confirmed && collapseSpring.x >= 0.94f
            if (fullyDrawn && !greeted && !rm) {
                greeted = true
                popSpring.v += 18f
            }
            val morphGoal = if (confirmed && collapseSpring.x >= 0.65f) 1f else 0f
            val m6 = morphSpring.step(morphGoal, morphParams, dt, rm)
            val m7 = popSpring.step(0f, GlassSprings.HOVER_X, dt, rm)

            val shimmerRunning = shimmerEnabled && !confirmed && !rm && isShown && collapseSpring.x < 0.35f
            if (shimmerRunning) {
                // 2.0-second shimmer sweep (`SHIMMER.seconds = 2` in `glass-slide-to-confirm.tsx`)
                shimmerPhase = (shimmerPhase + dt * 0.50f) % 1f
            }

            invalidate()
            if (m1 || m2 || m3 || m4 || m5 || m6 || m7 || dragging || reopening || shimmerRunning) {
                postOnAnimation(this)
            } else {
                animating = false
                lastFrameNs = 0L
            }
        }
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (confirmed || reopening) return super.onTouchEvent(event)
        val pad = dp(8f)
        val innerPad = dp(4f)
        val thumbR = (height - pad * 2f) * 0.5f - innerPad
        val travel = (width - pad * 2f - innerPad * 2f - thumbR * 2f).coerceAtLeast(1f)
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                val thumbCx = pad + innerPad + thumbR + posSpring.x * travel
                if (abs(event.x - thumbCx) <= thumbR * 1.6f) {
                    dragging = true
                    dragStartX = event.x
                    dragStartProg = posSpring.x
                    touchTrail.clear()
                    touchTrail.addLast(event.x to event.eventTime)
                    glassHapticTick()
                    parent?.requestDisallowInterceptTouchEvent(true)
                    scheduleTick()
                    return true
                }
                return false
            }
            MotionEvent.ACTION_MOVE -> {
                if (!dragging) return false
                val dx = event.x - dragStartX
                dragTarget = (dragStartProg + dx / travel).coerceIn(-0.06f, 1f)
                touchTrail.addLast(event.x to event.eventTime)
                while (touchTrail.size > 2 && event.eventTime - touchTrail.first().second > 80L) {
                    touchTrail.removeFirst()
                }
                // Reaching the end confirms immediately while finger is still down (`glass-slide-to-confirm.tsx:16`)
                if (dragTarget >= 0.985f) {
                    commitConfirm()
                    return true
                }
                scheduleTick()
                return true
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                if (!dragging) return false
                dragging = false
                parent?.requestDisallowInterceptTouchEvent(false)
                var speedPxMs = 0f
                if (touchTrail.size >= 2) {
                    val first = touchTrail.first()
                    val last = touchTrail.last()
                    val span = (last.second - first.second)
                    if (span in 1L..160L) {
                        speedPxMs = (last.first - first.first) / span.toFloat()
                    }
                }
                val chose = event.actionMasked == MotionEvent.ACTION_UP
                val flicked = speedPxMs >= 0.6f && dragTarget >= 0.5f
                if (chose && (dragTarget >= 0.88f || flicked)) {
                    commitConfirm()
                } else {
                    dragTarget = 0f
                    scheduleTick()
                }
                return true
            }
        }
        return super.onTouchEvent(event)
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val w = dp(300f).toInt()
        val h = dp(72f).toInt() // Extra vertical room for membrane bulge + thumb swell
        setMeasuredDimension(
            resolveSize(w, widthMeasureSpec),
            resolveSize(h, heightMeasureSpec)
        )
    }

    private fun renderTrackTexture(
        prog: Float,
        tailProg: Float,
        collapse: Float,
        bulgeAmp: Float,
        thumbCx: Float,
        thumbR: Float,
        travel: Float
    ) {
        if (width <= 0 || height <= 0) return
        if (trackBmp == null || trackBmp?.width != width || trackBmp?.height != height) {
            val b = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
            trackBmp = b
            trackCanvas = Canvas(b)
            trackShader = BitmapShader(b, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP)
        }
        val c = trackCanvas ?: return
        val p = GlassConfig.palette
        val pad = dp(8f)
        val innerPad = dp(4f)
        val trackH = height - pad * 2f
        val r = trackH * 0.5f
        trackBmp?.eraseColor(Color.TRANSPARENT)

        // Track left retreats into the thumb as `collapse` goes 0 -> 1 (`track.style.left = off`)
        val leftOff = collapse * (width - pad * 2f - trackH)
        val trackLeft = pad + leftOff
        val trackRight = width - pad
        val bedAlpha = (1f - morphSpring.x.coerceIn(0f, 1f)).coerceIn(0f, 1f)

        if (bedAlpha > 0.01f && trackRight - trackLeft >= trackH - 1f) {
            trackPaint.color = if (p.isDark) {
                withAlpha(Color.WHITE, 0.10f * bedAlpha)
            } else {
                withAlpha(Color.BLACK, 0.075f * bedAlpha)
            }
            if (bulgeAmp > dp(0.3f) && trackRight - trackLeft > trackH + dp(8f)) {
                // Membrane bell bulge around the held thumb (`BULGE = 0.043` in `glass-slide-to-confirm.tsx`)
                val reach = thumbR * 1.45f
                bedPath.reset()
                val x0 = trackLeft + r
                val x1 = trackRight - r
                val steps = 20
                bedPath.moveTo(x0, pad)
                for (i in 0..steps) {
                    val x = x0 + (x1 - x0) * (i.toFloat() / steps)
                    val dx = (x - thumbCx) / reach
                    val up = bulgeAmp * exp((-dx * dx).toDouble()).toFloat()
                    bedPath.lineTo(x, pad - up)
                }
                rect.set(trackRight - trackH, pad, trackRight, height - pad)
                bedPath.arcTo(rect, -90f, 180f, false)
                for (i in steps downTo 0) {
                    val x = x0 + (x1 - x0) * (i.toFloat() / steps)
                    val dx = (x - thumbCx) / reach
                    val down = bulgeAmp * exp((-dx * dx).toDouble()).toFloat()
                    bedPath.lineTo(x, height - pad + down)
                }
                rect.set(trackLeft, pad, trackLeft + trackH, height - pad)
                bedPath.arcTo(rect, 90f, 180f, false)
                bedPath.close()
                c.drawPath(bedPath, trackPaint)
            } else {
                rect.set(trackLeft, pad, trackRight, height - pad)
                c.drawRoundRect(rect, r, r, trackPaint)
            }
        }

        // Trailing accent fill with pinching liquid bridge between `tailCx` and `thumbCx`
        if (fillTrail && (prog > 0.008f || tailProg > 0.008f) && morphSpring.x < 0.99f) {
            val baseStart = pad + innerPad + thumbR
            val tailCx = (baseStart + tailProg.coerceIn(0f, 1f) * travel).coerceAtLeast(trackLeft + innerPad + thumbR)
            val headCx = (baseStart + prog.coerceIn(0f, 1f) * travel).coerceAtLeast(tailCx)
            val gap = (headCx - tailCx).coerceAtLeast(0f)
            val fillLeft = (trackLeft + innerPad).coerceAtMost(headCx - thumbR)
            val topY = height * 0.5f - thumbR
            val botY = height * 0.5f + thumbR
            val fillShow = (((maxOf(headCx, tailCx) - baseStart) / dp(8f)).coerceIn(0f, 1f)) * (1f - morphSpring.x.coerceIn(0f, 1f))

            if (fillShow > 0.01f) {
                fillPaint.color = withAlpha(accentColor, 0.92f * fillShow)
                if (gap > dp(2f) && tailCx > fillLeft + thumbR) {
                    val waist = minOf(0.20f * gap, 0.72f * thumbR)
                    val midX = tailCx + gap * 0.5f
                    fillPath.reset()
                    rect.set(fillLeft, topY, fillLeft + thumbR * 2f, botY)
                    fillPath.arcTo(rect, 90f, 180f, true)
                    fillPath.lineTo(tailCx, topY)
                    fillPath.cubicTo(midX, topY + waist, midX, topY + waist, headCx, topY)
                    rect.set(headCx - thumbR, topY, headCx + thumbR, botY)
                    fillPath.arcTo(rect, -90f, 180f, false)
                    fillPath.cubicTo(midX, botY - waist, midX, botY - waist, tailCx, botY)
                    fillPath.lineTo(fillLeft + thumbR, botY)
                    fillPath.close()
                    c.drawPath(fillPath, fillPaint)
                } else {
                    rect.set(fillLeft, topY, headCx + thumbR, botY)
                    c.drawRoundRect(rect, thumbR, thumbR, fillPaint)
                }
            }
        }

        // Dim instruction label + continuous band shimmer (refracted through the sliding glass thumb!)
        labelPaint.getFontMetrics(labelFontMetrics)
        val baseY = height * 0.5f - (labelFontMetrics.ascent + labelFontMetrics.descent) * 0.5f
        val fade = ((1f - 0.72f * prog.coerceIn(0f, 1f)) * (1f - (collapse * 3f).coerceIn(0f, 1f))).coerceIn(0f, 1f)
        if (fade > 0.01f) {
            val shiftX = dp(12f) * prog.coerceIn(0f, 1f)
            val tx = width * 0.5f + dp(16f) + shiftX
            labelPaint.color = withAlpha(p.textMuted, fade)
            labelPaint.shader = if (shimmerEnabled && !confirmed && !GlassConfig.isReducedMotion()) {
                val tw = labelPaint.measureText(label).coerceAtLeast(dp(80f))
                val bandCenter = (tx - tw * 0.75f) + shimmerPhase * (tw * 1.5f)
                val halfSpread = dp(38f)
                val edgeCol = withAlpha(p.textMuted, fade * 0.78f)
                shimmerColors[0] = edgeCol
                shimmerColors[1] = withAlpha(p.text, fade)
                shimmerColors[2] = edgeCol
                LinearGradient(
                    bandCenter - halfSpread, 0f, bandCenter + halfSpread, 0f,
                    shimmerColors,
                    shimmerStops,
                    Shader.TileMode.CLAMP
                )
            } else null
            c.drawText(label, tx, baseY, labelPaint)
            labelPaint.shader = null
        }

        // Confirmed status label standing cleanly to the left of the collapsed thumb circle!
        val statusAlpha = ((collapse - 0.45f) / 0.55f).coerceIn(0f, 1f)
        if (statusAlpha > 0.01f) {
            statusPaint.color = withAlpha(p.text, statusAlpha)
            c.drawText(confirmedLabel, thumbCx - thumbR - dp(14f), baseY, statusPaint)
        }
    }

    override fun onDraw(canvas: Canvas) {
        if (width <= 0 || height <= 0) return
        val d = resources.displayMetrics.density
        val p = GlassConfig.palette
        val pad = dp(8f)
        val innerPad = dp(4f)
        val trackH = height - pad * 2f
        val thumbR = (trackH * 0.5f - innerPad).coerceAtLeast(dp(16f))
        val travel = (width - pad * 2f - innerPad * 2f - thumbR * 2f).coerceAtLeast(1f)
        val prog = posSpring.x.coerceIn(-0.05f, 1.03f)
        val lift = liftSpring.x.coerceIn(0f, 1.18f)
        val collapse = collapseSpring.x.coerceIn(0f, 1f)
        val morph = morphSpring.x.coerceIn(0f, 1f)
        val speedNorm = (abs(posSpring.v) * 0.32f).coerceIn(0f, 1f)

        val thumbCx = pad + innerPad + thumbR + prog.coerceIn(0f, 1f) * travel
        val thumbCy = height * 0.5f
        val bulgeAmp = swellSpring.x.coerceAtLeast(0f) * trackH * 0.055f * (1f + 0.7f * speedNorm)

        val progClamped = prog.coerceIn(0f, 1f)
        val tailClamped = tailSpring.x.coerceIn(0f, 1f)
        val shimmerActive = shimmerEnabled && !confirmed && !GlassConfig.isReducedMotion()
        val needRenderTrack = trackDirty ||
            trackBmp == null || trackBmp?.width != width || trackBmp?.height != height ||
            lastTrackDark != p.isDark ||
            lastTrackProg != progClamped ||
            lastTrackTail != tailClamped ||
            lastTrackCollapse != collapse ||
            lastTrackBulge != bulgeAmp ||
            lastTrackMorph != morph ||
            lastTrackThumbCx != thumbCx ||
            lastTrackShimmerActive != shimmerActive ||
            (shimmerActive && lastTrackShimmer != shimmerPhase)

        if (needRenderTrack) {
            renderTrackTexture(
                prog = progClamped,
                tailProg = tailClamped,
                collapse = collapse,
                bulgeAmp = bulgeAmp,
                thumbCx = thumbCx,
                thumbR = thumbR,
                travel = travel
            )
            trackDirty = false
            lastTrackDark = p.isDark
            lastTrackProg = progClamped
            lastTrackTail = tailClamped
            lastTrackCollapse = collapse
            lastTrackBulge = bulgeAmp
            lastTrackMorph = morph
            lastTrackThumbCx = thumbCx
            lastTrackShimmerActive = shimmerActive
            lastTrackShimmer = shimmerPhase
        }
        trackBmp?.let { canvas.drawBitmap(it, 0f, 0f, null) }

        val swell = 1f + lift * 0.12f + popSpring.x * 0.12f
        val stretchX = (swell + speedNorm * 0.20f).coerceAtLeast(0.82f)
        val stretchY = (swell - speedNorm * 0.12f).coerceAtLeast(0.82f)

        // Thumb glass: clear/hybrid lens at idle & drag; dissolves into `accentColor` tinted glass when confirmed!
        renderer.drawLens(
            canvas,
            GlassDrawParams(
                viewWidth = width.toFloat(),
                viewHeight = height.toFloat(),
                centerX = thumbCx,
                centerY = thumbCy,
                halfW = thumbR,
                halfH = thumbR,
                stretchX = stretchX,
                stretchY = stretchY,
                cornerRadius = thumbR,
                density = d,
                surface = if (lift > 0.15f) GlassSurface.CLEAR else GlassConfig.defaultSurface,
                material = if (morph > 0.5f) GlassMaterial.TINTED else GlassMaterial.CLEAR,
                tintColor = if (morph > 0.02f) accentColor else Color.TRANSPARENT,
                tintMix = morph * 0.90f,
                optics = GlassOptics.LENS_CAPSULE.copy(
                    refractionDp = 12f + lift * 12f,
                    magnification = 0.08f * lift.coerceIn(0f, 1f),
                    dispersion = 0.28f + lift * 0.28f,
                    frostAmount = (1f - lift.coerceIn(0f, 1f)) * (1f - morph) * if (p.isDark) 0.25f else 0.48f,
                    blurPx = 0f
                ),
                palette = p,
                shadowOffset = 4f,
                shadowSoft = 7f,
                shadowOpacity = if (p.isDark) 0.16f else 0.06f,
                backFallbackColor = p.surface
            ),
            trackShader
        )

        // 3-point stroke morph from Chevron `[9.5,5.5 -> 16,12 -> 9.5,18.5]` to Check `[4.5,12.75 -> 10.5,18.75 -> 19.5,5.25]`
        val iconScale = dp(20f) / 24f
        val x0 = (9.5f + (4.5f - 9.5f) * morph - 12f) * iconScale
        val y0 = (5.5f + (12.75f - 5.5f) * morph - 12f) * iconScale
        val x1 = (16f + (10.5f - 16f) * morph - 12f) * iconScale
        val y1 = (12f + (18.75f - 12f) * morph - 12f) * iconScale
        val x2 = (9.5f + (19.5f - 9.5f) * morph - 12f) * iconScale
        val y2 = (18.5f + (5.25f - 18.5f) * morph - 12f) * iconScale

        markPath.reset()
        markPath.moveTo(thumbCx + x0, thumbCy + y0)
        markPath.lineTo(thumbCx + x1, thumbCy + y1)
        markPath.lineTo(thumbCx + x2, thumbCy + y2)

        markPaint.strokeWidth = dp(2.3f)
        markPaint.color = if (morph > 0.35f || (lift > 0.4f && prog > 0.15f && fillTrail)) Color.WHITE else p.text
        canvas.drawPath(markPath, markPaint)
    }
}
