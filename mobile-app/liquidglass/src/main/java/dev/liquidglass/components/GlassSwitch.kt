package dev.liquidglass.components

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapShader
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Shader
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassDrawParams
import dev.liquidglass.core.GlassOptics
import dev.liquidglass.core.GlassRenderer
import dev.liquidglass.core.GlassSprings
import dev.liquidglass.core.GlassSurface
import dev.liquidglass.core.SpringParams
import dev.liquidglass.core.SpringState
import dev.liquidglass.core.blendColor
import dev.liquidglass.core.dp
import dev.liquidglass.core.glassHapticTick
import dev.liquidglass.core.withAlpha
import kotlin.math.abs

/**
 * `GlassSwitch` (Flip) — matches `controls/Switch.tsx`:
 * - Clean 137:60 capsule track (`68×30dp`, zero inner glyphs) with a wide 81:51 white pill knob (`40×25.2dp`).
 * - Pressing, dragging, or flicking (`>= 0.11 px/ms` over 80ms) swells the knob (`lensScale = 1.48×`)
 *   into a clear refractive liquid lens while crossing the track, then settles back into a crisp white pill!
 */
class GlassSwitch @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    private var suppressCallback = false

    var checked: Boolean = false
        set(value) {
            if (field != value) {
                field = value
                if (!isAttachedToWindow || GlassConfig.isReducedMotion()) {
                    posSpring.snap(if (value) 1f else 0f)
                    lensSpring.snap(0f)
                    invalidate()
                } else {
                    scheduleTick()
                }
                if (!suppressCallback) {
                    onCheckedChanged?.invoke(value)
                }
            }
        }

    var activeColor: Int = Color.parseColor("#34C759")
        set(value) {
            field = value
            invalidate()
        }

    var onCheckedChanged: ((Boolean) -> Unit)? = null

    private val renderer = GlassRenderer()
    private val trackPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val pillPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val pillBorderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }
    private val shadowPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val rect = RectF()
    private val pillBottomColor = 0xFFECEEF2.toInt()
    private val darkBackFallback = 0xFF23252A.toInt()
    private val lightBackFallback = 0xFFF5F6F9.toInt()
    private var cachedPillGradient: LinearGradient? = null
    private var cachedPillTop = Float.NaN
    private var cachedPillBottom = Float.NaN
    private var sceneBmp: Bitmap? = null
    private var sceneCanvas: Canvas? = null
    private var sceneShader: BitmapShader? = null

    // Exact springs from `Switch.tsx:93-95`: drag (40, 1), settle (15, 1 - 0.30 = 0.70), press (16, 0.60)
    private val settleParams = SpringParams(omega = 15f, zeta = 0.70f)
    private val posSpring = SpringState(0f, 0f)
    private val lensSpring = SpringState(0f, 0f) // 0 resting white pill, 1 clear refractive lens

    private var pressed = false
    private var dragging = false
    private var startPos = 0f
    private var dragPos = 0f
    private var downX = 0f
    private var downY = 0f
    private val touchTrail = ArrayDeque<Pair<Float, Long>>(12)
    private var animating = false
    private var lastFrameNs = 0L

    private val themeListener: () -> Unit = {
        invalidate()
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        GlassConfig.addThemeListener(themeListener)
    }

    override fun onDetachedFromWindow() {
        GlassConfig.removeThemeListener(themeListener)
        removeCallbacks(tick)
        sceneBmp = null
        sceneCanvas = null
        sceneShader = null
        cachedPillGradient = null
        cachedPillTop = Float.NaN
        cachedPillBottom = Float.NaN
        animating = false
        lastFrameNs = 0L
        super.onDetachedFromWindow()
    }

    override fun onVisibilityChanged(changedView: View, visibility: Int) {
        super.onVisibilityChanged(changedView, visibility)
        if (visibility != VISIBLE && animating && !pressed && !dragging) {
            removeCallbacks(tick)
            animating = false
            lastFrameNs = 0L
            posSpring.snap(if (checked) 1f else 0f)
            lensSpring.snap(0f)
        }
    }

    fun setCheckedImmediate(value: Boolean) {
        suppressCallback = true
        try {
            checked = value
            posSpring.snap(if (value) 1f else 0f)
            lensSpring.snap(0f)
            invalidate()
        } finally {
            suppressCallback = false
        }
    }

    fun setCheckedSilent(value: Boolean, animate: Boolean = true) {
        suppressCallback = true
        try {
            if (animate && isAttachedToWindow && !GlassConfig.isReducedMotion()) {
                checked = value
                scheduleTick()
            } else {
                checked = value
                posSpring.snap(if (value) 1f else 0f)
                lensSpring.snap(0f)
                invalidate()
            }
        } finally {
            suppressCallback = false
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
            val target = if (dragging) dragPos else if (checked) 1f else 0f
            val m1 = posSpring.step(target, if (dragging) GlassSprings.DRAG else settleParams, dt, rm)
            val travelling = !dragging && abs(posSpring.x - target) > 0.08f
            val m2 = lensSpring.step(if (pressed || dragging || travelling) 1f else 0f, GlassSprings.PRESS, dt, rm)
            invalidate()
            if (m1 || m2 || pressed || dragging) {
                postOnAnimation(this)
            } else {
                animating = false
                lastFrameNs = 0L
            }
        }
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        val trackW = dp(68f)
        val knobW = dp(40f)
        val knobPad = dp(2.4f)
        val travel = (trackW - knobW - knobPad * 2f).coerceAtLeast(1f)
        val touchSlop = ViewConfiguration.get(context).scaledTouchSlop.toFloat().coerceAtLeast(dp(8f))
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                pressed = true
                dragging = false
                downX = event.x
                downY = event.y
                startPos = if (checked) 1f else 0f
                dragPos = posSpring.x.coerceIn(0f, 1f)
                touchTrail.clear()
                touchTrail.addLast(event.x to event.eventTime)
                parent?.requestDisallowInterceptTouchEvent(true)
                scheduleTick()
            }
            MotionEvent.ACTION_MOVE -> {
                if (!pressed) return false
                touchTrail.addLast(event.x to event.eventTime)
                while (touchTrail.size > 2 && event.eventTime - touchTrail.first().second > 80L) {
                    touchTrail.removeFirst()
                }
                val dx = event.x - downX
                val dy = event.y - downY
                if (!dragging && abs(dy) > touchSlop && abs(dy) > abs(dx) * 1.2f) {
                    // User is scrolling vertically; release touch cleanly without accidental toggle
                    pressed = false
                    dragging = false
                    parent?.requestDisallowInterceptTouchEvent(false)
                    scheduleTick()
                    return false
                }
                if (!dragging && abs(dx) > touchSlop) {
                    dragging = true
                }
                if (dragging) {
                    dragPos = (startPos + dx / travel).coerceIn(0f, 1f)
                    scheduleTick()
                }
            }
            MotionEvent.ACTION_UP -> {
                var speedPxMs = 0f
                if (touchTrail.size >= 2) {
                    val first = touchTrail.first()
                    val last = touchTrail.last()
                    val span = last.second - first.second
                    if (span in 1L..160L) {
                        speedPxMs = (last.first - first.first) / span.toFloat()
                    }
                }
                val wasDragging = dragging
                pressed = false
                dragging = false
                parent?.requestDisallowInterceptTouchEvent(false)
                // Exact flick rule from `Switch.tsx:149` (`FLICK.speed = 0.11` px/ms)
                val next = when {
                    !wasDragging -> !checked
                    abs(speedPxMs) >= 0.11f * resources.displayMetrics.density -> speedPxMs > 0f
                    else -> dragPos > 0.5f
                }
                checked = next
                glassHapticTick()
                scheduleTick()
            }
            MotionEvent.ACTION_CANCEL -> {
                pressed = false
                dragging = false
                parent?.requestDisallowInterceptTouchEvent(false)
                scheduleTick()
            }
        }
        return true
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        // 68x30dp track centered inside 88x50dp view so 1.48x lens swell never clips!
        val w = dp(88f).toInt()
        val h = dp(50f).toInt()
        setMeasuredDimension(resolveSize(w, widthMeasureSpec), resolveSize(h, heightMeasureSpec))
    }

    override fun onDraw(canvas: Canvas) {
        if (width <= 0 || height <= 0) return
        val d = resources.displayMetrics.density
        val p = GlassConfig.palette
        val trackW = dp(68f)
        val trackH = dp(30f)
        val trackLeft = (width - trackW) * 0.5f
        val cy = height * 0.5f
        val t = posSpring.x.coerceIn(-0.08f, 1.08f)
        val tc = t.coerceIn(0f, 1f)
        val lens = lensSpring.x.coerceIn(-0.10f, 1.18f)
        val pc = lens.coerceIn(0f, 1f)

        // Clean capsule track (`Switch.tsx:99-107`: zero inner glyphs!)
        trackPaint.color = blendColor(p.track, activeColor, tc)
        rect.set(trackLeft, cy - trackH * 0.5f, trackLeft + trackW, cy + trackH * 0.5f)

        // Wide pill knob (`KNOB = 81:51` -> `40x25.2dp` at rest, swelling `1.48x` when pressed/crossing)
        val knobPad = dp(2.4f)
        val restHw = dp(20f)
        val restHh = dp(12.6f)
        val lensScale = 1.48f
        val knobHw = restHw * (1f + (lensScale - 1f) * lens)
        val knobHh = restHh * (1f + (lensScale - 1f) * lens)
        val travel = (trackW - knobPad * 2f - restHw * 2f).coerceAtLeast(1f)
        val knobCx = trackLeft + knobPad + restHw + travel * t

        if (pc > 0.01f) {
            if (sceneBmp == null || sceneBmp?.width != width || sceneBmp?.height != height) {
                val b = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
                sceneBmp = b
                sceneCanvas = Canvas(b)
                sceneShader = BitmapShader(b, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP)
            }
            val sc = sceneCanvas ?: return
            sceneBmp?.eraseColor(Color.TRANSPARENT)
            sc.drawRoundRect(rect, trackH * 0.5f, trackH * 0.5f, trackPaint)
            sceneBmp?.let { canvas.drawBitmap(it, 0f, 0f, null) }

            renderer.drawLens(
                canvas,
                GlassDrawParams(
                    viewWidth = width.toFloat(),
                    viewHeight = height.toFloat(),
                    centerX = knobCx,
                    centerY = cy,
                    halfW = knobHw,
                    halfH = knobHh,
                    cornerRadius = knobHh,
                    density = d,
                    surface = GlassSurface.CLEAR,
                    optics = GlassOptics.LENS_CAPSULE.copy(
                        bevelDp = 11f + 6f * pc,
                        refractionDp = (6f + 16f * pc) * pc,
                        magnification = 0.05f * pc,
                        dispersion = 0.24f * pc,
                        frostAmount = 0f,
                        blurPx = 0f
                    ),
                    palette = p,
                    shadowOffset = 3.5f * pc,
                    shadowSoft = 7f,
                    shadowOpacity = (if (p.isDark) 0.20f else 0.11f) * pc,
                    backFallbackColor = if (p.isDark) darkBackFallback else lightBackFallback
                ),
                sceneShader
            )
        } else {
            // Resting fast path: draw track directly onto canvas (zero offscreen bitmap allocation/upload!)
            canvas.drawRoundRect(rect, trackH * 0.5f, trackH * 0.5f, trackPaint)
        }

        // Resting creamy white pill (`frostCenter=#FFFFFF`, `frostEdge=#E9EBEF` in both themes)
        val frostCover = (1f - pc) * (1f - pc * 0.72f)
        if (frostCover > 0.01f) {
            val a = frostCover.coerceIn(0f, 1f)
            rect.set(knobCx - knobHw, cy - knobHh, knobCx + knobHw, cy + knobHh)
            shadowPaint.color = withAlpha(Color.BLACK, (if (p.isDark) 0.24f else 0.11f) * a)
            canvas.drawRoundRect(
                rect.left + dp(0.5f),
                rect.top + dp(1.8f),
                rect.right - dp(0.5f),
                rect.bottom + dp(2.2f),
                knobHh,
                knobHh,
                shadowPaint
            )

            val gradBottom = maxOf(rect.bottom, rect.top + 1f)
            if (cachedPillGradient == null || cachedPillTop != rect.top || cachedPillBottom != gradBottom) {
                cachedPillTop = rect.top
                cachedPillBottom = gradBottom
                cachedPillGradient = LinearGradient(
                    0f, rect.top, 0f, gradBottom,
                    Color.WHITE,
                    pillBottomColor,
                    Shader.TileMode.CLAMP
                )
            }
            pillPaint.shader = cachedPillGradient
            pillPaint.alpha = (a * 255f).toInt().coerceIn(0, 255)
            canvas.drawRoundRect(rect, knobHh, knobHh, pillPaint)
            pillPaint.shader = null
            pillPaint.alpha = 255

            pillBorderPaint.strokeWidth = dp(0.8f)
            pillBorderPaint.color = withAlpha(Color.BLACK, 0.08f * a)
            canvas.drawRoundRect(rect, knobHh, knobHh, pillBorderPaint)
        }
    }
}
