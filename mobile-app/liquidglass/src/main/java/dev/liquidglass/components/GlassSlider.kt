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
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassDrawParams
import dev.liquidglass.core.GlassOptics
import dev.liquidglass.core.GlassRenderer
import dev.liquidglass.core.GlassSprings
import dev.liquidglass.core.GlassSurface
import dev.liquidglass.core.SpringParams
import dev.liquidglass.core.SpringState
import dev.liquidglass.core.dp
import dev.liquidglass.core.glassHapticTick
import dev.liquidglass.core.withAlpha
import kotlin.math.abs

/**
 * `GlassSlider` (Slide) — matches `controls/RangeSlider.tsx` + `controls/glass/physics.ts`:
 * - Resting state (`open = 0`): solid creamy white pill (`49.5×25.5dp` on a clean `12dp` track,
 *   zero track dots, `#FFFFFF`→`#E9EBEF` in both light & dark themes).
 * - Held / dragged (`open -> 1` on `PRESS: ω=16, ζ=0.6`): opens into a wide clear refractive lens
 *   (`88×43dp`) with `PRESS_LEAD` offset and velocity-driven squash & stretch, physically bending
 *   the accent/track boundary underneath!
 */
class GlassSlider @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    var value: Float = 0.4f
        set(v) {
            val next = v.coerceIn(0f, 1f)
            if (field != next) {
                field = next
                if (!isAttachedToWindow || GlassConfig.isReducedMotion()) {
                    valSpring.snap(next)
                    invalidate()
                } else {
                    scheduleTick()
                }
                onValueChanged?.invoke(next)
            }
        }

    var accentColor: Int = Color.parseColor("#3291FF")
        set(value) {
            field = value
            invalidate()
        }

    var onValueChanged: ((Float) -> Unit)? = null

    private val renderer = GlassRenderer()
    private val trackPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG)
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

    private val scrubParams = SpringParams(omega = 30f, zeta = 1.0f)
    private val valSpring = SpringState(0.4f, 0f)
    private val openSpring = SpringState(0f, 0f) // 0 resting white pill, 1 wide clear refractive lens
    private var smoothStretch = 0f

    private var pressed = false
    private var dragStartX = 0f
    private var dragStartVal = 0.4f
    private var animating = false
    private var lastFrameNs = 0L
    private var lastStepBucket = -1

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
        if (visibility != VISIBLE && animating && !pressed) {
            removeCallbacks(tick)
            animating = false
            lastFrameNs = 0L
            valSpring.snap(value)
            openSpring.snap(0f)
            smoothStretch = 0f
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
            val m1 = valSpring.step(value, scrubParams, dt, rm)
            val m2 = openSpring.step(if (pressed) 1f else 0f, GlassSprings.PRESS, dt, rm)

            // Smoothed velocity squash & stretch (`RangeSlider.tsx:124-126`)
            val targetStretch = (valSpring.v * 0.045f).coerceIn(-0.07f, 0.07f)
            smoothStretch += (targetStretch - smoothStretch) * (dt * 18f).coerceIn(0f, 1f)
            if (abs(smoothStretch) < 1e-4f && !m1) smoothStretch = 0f

            invalidate()
            if (m1 || m2 || pressed || abs(smoothStretch) > 1e-4f) {
                postOnAnimation(this)
            } else {
                animating = false
                lastFrameNs = 0L
            }
        }
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        val padH = dp(26f)
        val trackW = (width - padH * 2f).coerceAtLeast(1f)
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                pressed = true
                val curKnobX = padH + trackW * valSpring.x.coerceIn(0f, 1f)
                val hitThumb = abs(event.x - curKnobX) <= dp(34f)
                val startV = if (hitThumb) {
                    value
                } else {
                    val jumped = ((event.x - padH) / trackW).coerceIn(0f, 1f)
                    value = jumped
                    jumped
                }
                dragStartX = event.x
                dragStartVal = startV
                lastStepBucket = (value * 20).toInt()
                glassHapticTick()
                parent?.requestDisallowInterceptTouchEvent(true)
                scheduleTick()
            }
            MotionEvent.ACTION_MOVE -> {
                if (!pressed) return false
                val dx = event.x - dragStartX
                val next = (dragStartVal + dx / trackW).coerceIn(0f, 1f)
                value = next
                val bucket = (next * 20).toInt()
                if (bucket != lastStepBucket) {
                    glassHapticTick()
                    lastStepBucket = bucket
                }
                scheduleTick()
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                pressed = false
                lastStepBucket = -1
                parent?.requestDisallowInterceptTouchEvent(false)
                scheduleTick()
            }
        }
        return true
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val w = dp(280f).toInt()
        val h = dp(58f).toInt()
        setMeasuredDimension(
            resolveSize(w, widthMeasureSpec),
            resolveSize(h, heightMeasureSpec)
        )
    }

    private fun drawSliderTracks(
        target: Canvas,
        padH: Float,
        cy: Float,
        trackH: Float,
        cur: Float,
        fillEnd: Float,
        trackColor: Int
    ) {
        // 1. Clean inactive track (`tokens.track`: `#C6C5C9` light / `#34353B` dark — zero dots!)
        rect.set(padH, cy - trackH * 0.5f, width - padH, cy + trackH * 0.5f)
        trackPaint.color = trackColor
        target.drawRoundRect(rect, trackH * 0.5f, trackH * 0.5f, trackPaint)

        // 2. Active accent track
        if (cur > 0.004f) {
            rect.set(padH, cy - trackH * 0.5f, fillEnd, cy + trackH * 0.5f)
            fillPaint.color = accentColor
            target.drawRoundRect(rect, trackH * 0.5f, trackH * 0.5f, fillPaint)
        }
    }

    override fun onDraw(canvas: Canvas) {
        if (width <= 0 || height <= 0) return
        val d = resources.displayMetrics.density
        val p = GlassConfig.palette
        val padH = dp(26f)
        val trackW = (width - padH * 2f).coerceAtLeast(1f)
        val cy = height * 0.5f
        val cur = valSpring.x.coerceIn(0f, 1f)
        val open = openSpring.x.coerceIn(-0.12f, 1.15f)
        val pc = open.coerceIn(0f, 1f)
        val trackH = dp(11f) // Matches `RangeSlider.tsx` `md` (12px) clean capsule track

        // Design units (`RangeSlider.tsx:52-55`): REST = 49.5x25.5dp, LENS = 88x43dp, PRESS_LEAD = 7.5dp
        val restHw = dp(23.5f)
        val restHh = dp(12.5f)
        val heldHw = dp(43f)
        val heldHh = dp(21f)
        val thumbHw = restHw + (heldHw - restHw) * open
        val thumbHh = restHh + (heldHh - restHh) * open

        val inset = thumbHw * (1f - 0.44f * pc)
        val rawX = padH + trackW * cur - dp(7.5f) * pc
        val knobX = rawX.coerceIn((padH * 0.35f + inset).coerceAtMost(width * 0.5f), (width - padH * 0.35f - inset).coerceAtLeast(width * 0.5f))
        val fillEnd = (padH + trackW * cur).coerceIn(padH + trackH, width - padH)

        val stretchX = 1f + abs(smoothStretch)
        val stretchY = 1f - abs(smoothStretch) * 0.45f
        val effHw = thumbHw * stretchX
        val effHh = thumbHh * stretchY

        // 3. When pressed/opening (`pc > 0.01f`), render tracks into `sceneBmp` and refract through wide clear AGSL lens!
        if (pc > 0.01f) {
            if (sceneBmp == null || sceneBmp?.width != width || sceneBmp?.height != height) {
                val b = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
                sceneBmp = b
                sceneCanvas = Canvas(b)
                sceneShader = BitmapShader(b, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP)
            }
            val sc = sceneCanvas ?: return
            sceneBmp?.eraseColor(Color.TRANSPARENT)
            drawSliderTracks(sc, padH, cy, trackH, cur, fillEnd, p.track)
            sceneBmp?.let { canvas.drawBitmap(it, 0f, 0f, null) }

            renderer.drawLens(
                canvas,
                GlassDrawParams(
                    viewWidth = width.toFloat(),
                    viewHeight = height.toFloat(),
                    centerX = knobX,
                    centerY = cy,
                    halfW = thumbHw,
                    halfH = thumbHh,
                    stretchX = stretchX,
                    stretchY = stretchY,
                    cornerRadius = thumbHh,
                    density = d,
                    surface = GlassSurface.CLEAR,
                    optics = GlassOptics.LENS_CAPSULE.copy(
                        bevelDp = 11f + 10f * pc,
                        refractionDp = (6f + 22f * pc) * pc,
                        magnification = 0.03f * pc,
                        dispersion = 0.24f * pc,
                        frostAmount = 0f,
                        blurPx = 0f
                    ),
                    palette = p,
                    shadowOffset = (3f + 4f * pc) * pc,
                    shadowSoft = (6f + 8f * pc),
                    shadowOpacity = (if (p.isDark) 0.20f else 0.12f) * pc,
                    backFallbackColor = if (p.isDark) darkBackFallback else lightBackFallback
                ),
                sceneShader
            )
        } else {
            // Resting fast path: draw tracks directly onto canvas (zero offscreen bitmap allocation/upload!)
            drawSliderTracks(canvas, padH, cy, trackH, cur, fillEnd, p.track)
        }

        // 4. Resting creamy white pill (`frostCenter=#FFFFFF`, `frostEdge=#E9EBEF` in both themes!)
        // Cross-fades smoothly out as `pc` approaches 1 (`RangeSlider.tsx:144-147`, `physics.ts:135`).
        val frostCover = (1f - pc) * (1f - pc * 0.75f)
        if (frostCover > 0.01f) {
            val a = frostCover.coerceIn(0f, 1f)
            rect.set(knobX - effHw, cy - effHh, knobX + effHw, cy + effHh)

            // Soft elevation shadow beneath the white resting pill
            shadowPaint.color = withAlpha(Color.BLACK, (if (p.isDark) 0.26f else 0.11f) * a)
            canvas.drawRoundRect(
                rect.left + dp(0.5f),
                rect.top + dp(2.2f),
                rect.right - dp(0.5f),
                rect.bottom + dp(2.6f),
                effHh,
                effHh,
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
            canvas.drawRoundRect(rect, effHh, effHh, pillPaint)
            pillPaint.shader = null
            pillPaint.alpha = 255

            pillBorderPaint.strokeWidth = dp(0.85f)
            pillBorderPaint.color = withAlpha(Color.BLACK, 0.09f * a)
            canvas.drawRoundRect(rect, effHh, effHh, pillBorderPaint)
        }
    }
}
