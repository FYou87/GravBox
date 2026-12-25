package dev.liquidglass.core

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Typeface
import android.util.AttributeSet
import android.view.View
import kotlin.math.abs

/**
 * `GlassCounter` — rolling digit drum display matching Liquid Glass UI's `glass-counter.tsx`.
 * Every digit spins smoothly on its own spring drum when the numeric value changes.
 */
class GlassCounter @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    var textSizeSp: Float = 44f
        set(value) {
            field = value
            paint.textSize = context.glassSp(value)
            requestLayout()
            invalidate()
        }

    var textColor: Int = GlassConfig.palette.text
        set(value) {
            field = value
            paint.color = value
            invalidate()
        }

    var suffix: String = ""
        set(value) {
            field = value
            requestLayout()
            invalidate()
        }

    var suffixScale: Float = 0.44f
    var decimalPlaces: Int = 0

    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        fontFeatureSettings = "tnum"
        textSize = context.glassSp(textSizeSp)
        color = textColor
    }
    private val suffixPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = Typeface.create(Typeface.DEFAULT, Typeface.NORMAL)
        textSize = context.glassSp(textSizeSp * suffixScale)
        color = GlassConfig.palette.textMuted
    }

    private var formatted = "0"
    private var digitSprings = mutableListOf<SpringState>()
    private var digitTargets = mutableListOf<Float>()
    private var animating = false
    private var lastFrameNs = 0L

    private val themeListener: () -> Unit = {
        textColor = GlassConfig.palette.text
        suffixPaint.color = GlassConfig.palette.textMuted
        invalidate()
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        GlassConfig.addThemeListener(themeListener)
        textColor = GlassConfig.palette.text
        suffixPaint.color = GlassConfig.palette.textMuted
    }

    override fun onDetachedFromWindow() {
        GlassConfig.removeThemeListener(themeListener)
        animating = false
        super.onDetachedFromWindow()
    }

    fun setValue(value: Double, animate: Boolean = true) {
        val next = if (decimalPlaces > 0) {
            String.format(java.util.Locale.US, "%,.${decimalPlaces}f", value)
        } else {
            String.format(java.util.Locale.US, "%,.0f", value)
        }
        if (next == formatted && digitSprings.size == next.length) return
        formatted = next
        val nextTargets = next.map { if (it.isDigit()) (it - '0').toFloat() else -1f }
        while (digitSprings.size < nextTargets.size) {
            val idx = digitSprings.size
            val initVal = if (!animate || nextTargets[idx] < 0f) nextTargets[idx] else 0f
            digitSprings.add(SpringState(initVal, 0f))
        }
        if (digitSprings.size > nextTargets.size) {
            digitSprings = digitSprings.takeLast(nextTargets.size).toMutableList()
        }
        digitTargets = nextTargets.toMutableList()
        if (!animate || GlassConfig.isReducedMotion()) {
            digitTargets.forEachIndexed { i, t -> digitSprings[i].snap(t) }
            requestLayout()
            invalidate()
            return
        }
        requestLayout()
        if (!animating) {
            animating = true
            lastFrameNs = 0L
            postOnAnimation(tick)
        }
    }

    private val tick = object : Runnable {
        override fun run() {
            val now = System.nanoTime()
            val dt = if (lastFrameNs == 0L) 1f / 60f else ((now - lastFrameNs) / 1e9f).coerceIn(0f, 0.05f)
            lastFrameNs = now
            var moving = false
            val params = SpringParams(omega = 13f, zeta = 0.88f)
            for (i in digitTargets.indices) {
                val target = digitTargets[i]
                if (target >= 0f) {
                    if (digitSprings[i].step(target, params, dt, GlassConfig.isReducedMotion())) {
                        moving = true
                    }
                } else {
                    digitSprings[i].snap(target)
                }
            }
            invalidate()
            if (moving) postOnAnimation(this) else {
                animating = false
                lastFrameNs = 0L
            }
        }
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        paint.textSize = context.glassSp(textSizeSp)
        suffixPaint.textSize = context.glassSp(textSizeSp * suffixScale)
        val digitW = paint.measureText("0")
        var totalW = 0f
        for (ch in formatted) {
            totalW += if (ch.isDigit()) digitW else paint.measureText(ch.toString())
        }
        if (suffix.isNotEmpty()) {
            totalW += dp(6f) + suffixPaint.measureText(suffix)
        }
        val fm = paint.fontMetrics
        val h = (fm.descent - fm.ascent) * 1.15f
        setMeasuredDimension(
            resolveSize((totalW + paddingLeft + paddingRight + dp(4f)).toInt(), widthMeasureSpec),
            resolveSize((h + paddingTop + paddingBottom).toInt(), heightMeasureSpec)
        )
    }

    override fun onDraw(canvas: Canvas) {
        paint.color = textColor
        val fm = paint.fontMetrics
        val lineH = fm.descent - fm.ascent
        val digitW = paint.measureText("0")
        var totalW = 0f
        for (ch in formatted) {
            totalW += if (ch.isDigit()) digitW else paint.measureText(ch.toString())
        }
        if (suffix.isNotEmpty()) totalW += dp(6f) + suffixPaint.measureText(suffix)
        var x = (width - totalW) * 0.5f
        val baselineY = height * 0.5f - (fm.ascent + fm.descent) * 0.5f

        canvas.save()
        canvas.clipRect(0f, height * 0.5f - lineH * 0.62f, width.toFloat(), height * 0.5f + lineH * 0.62f)
        formatted.forEachIndexed { i, ch ->
            if (ch.isDigit() && i < digitSprings.size) {
                val v = digitSprings[i].x.coerceIn(0f, 9f)
                val base = v.toInt()
                val frac = v - base
                val cw = digitW
                val prevAlpha = paint.alpha
                if (frac < 0.999f) {
                    paint.alpha = (prevAlpha * (1f - frac * 0.6f)).toInt()
                    canvas.drawText(base.toString(), x, baselineY - frac * lineH, paint)
                }
                if (frac > 0.001f && base < 9) {
                    paint.alpha = (prevAlpha * (0.4f + frac * 0.6f)).toInt()
                    canvas.drawText((base + 1).toString(), x, baselineY + (1f - frac) * lineH, paint)
                }
                paint.alpha = prevAlpha
                x += cw
            } else {
                val s = ch.toString()
                canvas.drawText(s, x, baselineY, paint)
                x += paint.measureText(s)
            }
        }
        canvas.restore()

        if (suffix.isNotEmpty()) {
            x += dp(6f)
            canvas.drawText(suffix, x, baselineY, suffixPaint)
        }
    }
}

/**
 * `GlassSwap` — reveals text letter by letter out of a soft fade/rise when a label changes.
 */
class GlassSwapText @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    var textSizeSp: Float = 15f
        set(value) {
            field = value
            paint.textSize = context.glassSp(value)
            requestLayout()
            invalidate()
        }

    var textColor: Int = GlassConfig.palette.text
        set(value) {
            field = value
            paint.color = value
            invalidate()
        }

    var bold: Boolean = true
        set(value) {
            field = value
            paint.typeface = if (value) Typeface.DEFAULT_BOLD else Typeface.DEFAULT
            requestLayout()
            invalidate()
        }

    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = Typeface.DEFAULT_BOLD
        textSize = context.glassSp(textSizeSp)
        color = textColor
    }

    var text: String = ""
        private set

    private var swapStartNs = 0L
    private var animating = false

    fun setTextAnimated(value: String, animate: Boolean = true) {
        if (value == text) return
        text = value
        requestLayout()
        if (!animate || GlassConfig.isReducedMotion()) {
            animating = false
            invalidate()
            return
        }
        swapStartNs = System.nanoTime()
        if (!animating) {
            animating = true
            postOnAnimation(tick)
        }
    }

    private val tick = object : Runnable {
        override fun run() {
            val elapsed = (System.nanoTime() - swapStartNs) / 1e9f
            val total = 0.36f + text.length * 0.012f
            invalidate()
            if (elapsed < total) {
                postOnAnimation(this)
            } else {
                animating = false
            }
        }
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val w = paint.measureText(text) + paddingLeft + paddingRight
        val fm = paint.fontMetrics
        val h = (fm.descent - fm.ascent) * 1.25f + paddingTop + paddingBottom
        setMeasuredDimension(
            resolveSize(w.toInt(), widthMeasureSpec),
            resolveSize(h.toInt(), heightMeasureSpec)
        )
    }

    override fun onDraw(canvas: Canvas) {
        val fm = paint.fontMetrics
        val baseY = height * 0.5f - (fm.ascent + fm.descent) * 0.5f
        val elapsed = if (animating) (System.nanoTime() - swapStartNs) / 1e9f else 99f
        var x = (width - paint.measureText(text)) * 0.5f
        val baseAlpha = (textColor ushr 24) and 0xFF
        val rgb = textColor and 0x00FFFFFF
        for (i in text.indices) {
            val s = text[i].toString()
            val cw = paint.measureText(s)
            val delay = i * 0.012f
            val p = ((elapsed - delay) / 0.28f).coerceIn(0f, 1f)
            val ease = 1f - (1f - p) * (1f - p) * (1f - p)
            val dy = (1f - ease) * dp(6f)
            paint.color = (rgb) or (((baseAlpha * ease).toInt()) shl 24)
            canvas.drawText(s, x, baseY + dy, paint)
            x += cw
        }
    }
}
