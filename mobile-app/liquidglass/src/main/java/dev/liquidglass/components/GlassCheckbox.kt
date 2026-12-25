package dev.liquidglass.components

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapShader
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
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
import dev.liquidglass.core.GlassOptics
import dev.liquidglass.core.GlassRenderer
import dev.liquidglass.core.GlassSprings
import dev.liquidglass.core.GlassSurface
import dev.liquidglass.core.SpringParams
import dev.liquidglass.core.SpringState
import dev.liquidglass.core.dp
import dev.liquidglass.core.glassHapticClick
import dev.liquidglass.core.glassSp
import dev.liquidglass.core.withAlpha
import java.lang.ref.WeakReference

/**
 * `GlassCheckbox` (Tick) — matches `controls/Checkbox.tsx` (`useGlassCap`):
 * Always glass! The recessed well, animated accent fill (`ω=18, ζ=1`), and self-drawing white
 * checkmark are painted **beneath** an overhanging `1.20×` clear refractive glass cap that bends
 * the box edges at rest (`REST_BEND = 0.55`) and swells `1.18×` under press.
 */
class GlassCheckbox @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    var label: String = "Remember this device"
        set(value) {
            field = value
            requestLayout()
            invalidate()
        }

    var checked: Boolean = false
        set(value) {
            if (field != value) {
                field = value
                if (!isAttachedToWindow || GlassConfig.isReducedMotion()) {
                    checkSpring.snap(if (value) 1f else 0f)
                    invalidate()
                } else {
                    scheduleTick()
                }
                onCheckedChanged?.invoke(value)
            }
        }

    var circular: Boolean = false
        set(value) {
            field = value
            invalidate()
        }

    var accentColor: Int = Color.parseColor("#3291FF")
        set(value) {
            field = value
            invalidate()
        }

    var onCheckedChanged: ((Boolean) -> Unit)? = null

    private val renderer = GlassRenderer()
    private val backdropPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val wellPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val wellBorderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }
    private val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        textSize = context.glassSp(14.5f)
        typeface = Typeface.create(Typeface.DEFAULT, Typeface.NORMAL)
    }
    private val boxRect = RectF()
    private val fontMetrics = Paint.FontMetrics()
    private var cachedBackdrop: WeakReference<GlassBackdropLayout>? = null
    private var backdropResolved = false

    private var capBmp: Bitmap? = null
    private var capCanvas: Canvas? = null
    private var capShader: BitmapShader? = null

    private val fillParams = SpringParams(omega = 18f, zeta = 1.0f)
    private val checkSpring = SpringState(0f, 0f)
    private val pressSpring = SpringState(0f, 0f)
    private var pressed = false
    private var animating = false
    private var lastFrameNs = 0L

    private val themeListener: () -> Unit = { invalidate() }

    init {
        isClickable = true
        isFocusable = true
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
        if (!animating) checkSpring.snap(if (checked) 1f else 0f)
    }

    override fun onDetachedFromWindow() {
        GlassConfig.removeThemeListener(themeListener)
        removeCallbacks(tick)
        cachedBackdrop = null
        backdropResolved = false
        capBmp = null
        capCanvas = null
        capShader = null
        animating = false
        lastFrameNs = 0L
        super.onDetachedFromWindow()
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
            val m1 = checkSpring.step(if (checked) 1f else 0f, fillParams, dt, rm)
            val m2 = pressSpring.step(if (pressed) 1f else 0f, GlassSprings.PRESS, dt, rm)
            invalidate()
            if (m1 || m2 || pressed) postOnAnimation(this) else {
                animating = false
                lastFrameNs = 0L
            }
        }
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                pressed = true
                scheduleTick()
            }
            MotionEvent.ACTION_UP -> {
                pressed = false
                if (event.x >= 0 && event.x <= width && event.y >= 0 && event.y <= height) {
                    checked = !checked
                    glassHapticClick()
                }
                scheduleTick()
            }
            MotionEvent.ACTION_CANCEL -> {
                pressed = false
                scheduleTick()
            }
        }
        return true
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val capSlot = dp(34f)
        val gap = if (label.isNotEmpty()) dp(10f) else 0f
        val textW = if (label.isNotEmpty()) textPaint.measureText(label) else 0f
        val w = (dp(8f) + capSlot + gap + textW + dp(8f)).toInt()
        val h = dp(44f).toInt()
        setMeasuredDimension(resolveSize(w, widthMeasureSpec), resolveSize(h, heightMeasureSpec))
    }

    private fun drawBoxContent(
        target: Canvas,
        cx: Float,
        cy: Float,
        boxHalf: Float,
        boxR: Float,
        ck: Float,
        isDark: Boolean
    ) {
        boxRect.set(cx - boxHalf, cy - boxHalf, cx + boxHalf, cy + boxHalf)
        wellPaint.color = if (isDark) Color.argb(32, 255, 255, 255) else Color.argb(20, 0, 0, 0)
        target.drawRoundRect(boxRect, boxR, boxR, wellPaint)

        if (ck < 0.98f) {
            wellBorderPaint.strokeWidth = dp(1f)
            wellBorderPaint.color = withAlpha(if (isDark) Color.WHITE else Color.BLACK, (if (isDark) 0.22f else 0.16f) * (1f - ck))
            target.drawRoundRect(boxRect, boxR, boxR, wellBorderPaint)
        }

        if (ck > 0.01f) {
            fillPaint.color = withAlpha(accentColor, ck)
            target.drawRoundRect(boxRect, boxR, boxR, fillPaint)
            GlassIcons.draw(
                target,
                GlassIconType.CHECK,
                cx,
                cy,
                boxHalf * 1.32f,
                withAlpha(Color.WHITE, ck),
                dp(2.35f),
                ck
            )
        }
    }

    override fun onDraw(canvas: Canvas) {
        if (width <= 0 || height <= 0) return
        val d = resources.displayMetrics.density
        val p = GlassConfig.palette
        val cy = height * 0.5f
        val boxHalf = dp(11.5f)        // 23dp recessed box (`Checkbox.tsx` `md = 22px`)
        val capBaseHalf = boxHalf * 1.20f // `CAP = 1.2` overhanging clear glass cap!
        val cx = dp(8f) + dp(17f)
        val pr = pressSpring.x.coerceIn(-0.10f, 1.18f)
        val swell = 1f + pr * 0.18f    // `swell = 1.18`
        val ck = checkSpring.x.coerceIn(0f, 1f)
        val boxR = if (circular) boxHalf else boxHalf * 0.60f
        val capR = if (circular) capBaseHalf else capBaseHalf * 0.60f

        val texW = dp(50f).toInt().coerceAtMost(width)
        if (capBmp == null || capBmp?.width != texW || capBmp?.height != height) {
            val b = Bitmap.createBitmap(texW, height, Bitmap.Config.ARGB_8888)
            capBmp = b
            capCanvas = Canvas(b)
            capShader = BitmapShader(b, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP)
        }
        val cc = capCanvas ?: return
        capBmp?.eraseColor(p.surface)

        val pair = resolveBackdrop()?.getBackdropPairFor(this)
        if (pair != null) {
            backdropPaint.shader = pair.sharp
            cc.drawRect(0f, 0f, texW.toFloat(), height.toFloat(), backdropPaint)
            backdropPaint.shader = null
        }

        // 1. Recessed box + animated accent fill + self-drawing checkmark painted BENEATH the clear glass cap!
        drawBoxContent(cc, cx, cy, boxHalf, boxR, ck, p.isDark)
        // Also paint recessed box directly onto canvas before overhanging lens so outer anti-aliased edge blends cleanly
        drawBoxContent(canvas, cx, cy, boxHalf, boxR, ck, p.isDark)

        // 2. Overhanging clear glass cap (`CAP = 1.2`, `REST_BEND = 0.55`, `swell = 1.18` on press!)
        val pc = pr.coerceIn(0f, 1f)
        renderer.drawLens(
            canvas,
            GlassDrawParams(
                viewWidth = texW.toFloat(),
                viewHeight = height.toFloat(),
                centerX = cx,
                centerY = cy,
                halfW = capBaseHalf,
                halfH = capBaseHalf,
                stretchX = swell,
                stretchY = swell,
                cornerRadius = capR,
                density = d,
                surface = GlassSurface.CLEAR,
                optics = GlassOptics.CLEAR.copy(
                    bevelDp = 9f + 4f * pc,
                    refractionDp = 5.5f + 6.5f * pc,
                    magnification = 0.04f + 0.06f * pc,
                    dispersion = 0.22f + 0.12f * pc,
                    frostAmount = 0f,
                    blurPx = 0f
                ),
                palette = p,
                pointerStrength = pc * 0.16f,
                pointerRadius = capBaseHalf * 2.2f,
                shadowOffset = 2.5f + 2f * pc,
                shadowSoft = 5f + 3f * pc,
                shadowOpacity = if (p.isDark) 0.16f else 0.07f,
                backFallbackColor = p.surface
            ),
            capShader
        )

        // API 26–32 fallback ensures checkmark remains visible over translucent cap
        if (!renderer.isUsingAgsl && ck > 0.02f) {
            GlassIcons.draw(canvas, GlassIconType.CHECK, cx, cy, boxHalf * 1.32f * swell, withAlpha(Color.WHITE, ck), dp(2.35f), ck)
        }

        // 3. Label
        if (label.isNotEmpty()) {
            textPaint.color = p.text
            textPaint.getFontMetrics(fontMetrics)
            val baseY = cy - (fontMetrics.ascent + fontMetrics.descent) * 0.5f
            canvas.drawText(label, dp(8f) + dp(34f) + dp(10f), baseY, textPaint)
        }
    }
}
