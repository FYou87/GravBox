package dev.liquidglass.components

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapShader
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Shader
import android.graphics.Typeface
import android.util.AttributeSet
import android.view.View
import dev.liquidglass.core.GlassBackdropLayout
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassDrawParams
import dev.liquidglass.core.GlassOptics
import dev.liquidglass.core.GlassRenderer
import dev.liquidglass.core.GlassSurface
import dev.liquidglass.core.dp
import dev.liquidglass.core.glassSp
import dev.liquidglass.core.withAlpha
import java.lang.ref.WeakReference

/**
 * `GlassBadge` (Flow) — matches `glass-badge.tsx`:
 * A compact (`68×24dp` capsule) tinted liquid glass drop (`tintMix = 0.82f`, default `#3291FF`)
 * with crisp white text and a `4×4` square separator dot flowing beneath the glass so the curved
 * rims bend every passing letter, while the blurred backdrop behind the badge shows softly through.
 */
class GlassBadge @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    var text: String = "New"
        set(value) {
            field = value
            requestLayout()
            invalidate()
        }

    /** Loops per second at rest (`0.4` in `glass-badge.tsx`), or dp/sec if > 4. */
    var speedDpPerSec: Float = 26f

    private var surfaceOverride: GlassSurface? = null
    var surface: GlassSurface
        get() = surfaceOverride ?: GlassConfig.defaultSurface
        set(value) {
            surfaceOverride = value
            invalidate()
        }

    var tintColor: Int = Color.parseColor("#3291FF")
        set(value) {
            field = value
            invalidate()
        }

    var tintMix: Float = 0.82f
        set(value) {
            field = value
            invalidate()
        }

    var marquee: Boolean = true
        set(value) {
            if (field != value) {
                field = value
                if (value) startLoop() else stopLoop()
                invalidate()
            }
        }

    private val renderer = GlassRenderer()
    private val backdropPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val tintFillPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val dotPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        textSize = context.glassSp(11.5f)
    }
    private val fontMetrics = Paint.FontMetrics()
    private val darkInkColor = 0xFF1D1D1F.toInt()
    private val badgeOptics = GlassOptics.CLEAR.copy(
        bevelDp = 10f,
        refractionDp = 12f,
        magnification = 0.10f,
        dispersion = 0.22f,
        frostAmount = 0f,
        blurPx = 0f
    )
    private val fallbackClip = Path()
    private var cachedBackdrop: WeakReference<GlassBackdropLayout>? = null
    private var backdropResolved = false

    private var flowBitmap: Bitmap? = null
    private var flowCanvas: Canvas? = null
    private var flowShader: BitmapShader? = null
    private var scrollX = 0f
    private var running = false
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

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        GlassConfig.addThemeListener(themeListener)
        val found = GlassBackdropLayout.findNearest(this)
        cachedBackdrop = found?.let { WeakReference(it) }
        backdropResolved = found != null
        if (marquee && isShown && !GlassConfig.isReducedMotion()) startLoop()
    }

    override fun onDetachedFromWindow() {
        GlassConfig.removeThemeListener(themeListener)
        stopLoop()
        cachedBackdrop = null
        backdropResolved = false
        flowBitmap = null
        flowCanvas = null
        flowShader = null
        super.onDetachedFromWindow()
    }

    override fun onVisibilityChanged(changedView: View, visibility: Int) {
        super.onVisibilityChanged(changedView, visibility)
        if (visibility == VISIBLE && isShown && isAttachedToWindow && marquee && !GlassConfig.isReducedMotion()) {
            startLoop()
        } else if (!isShown && running) {
            stopLoop()
        }
    }

    private fun startLoop() {
        if (!running && isAttachedToWindow && isShown && marquee && !GlassConfig.isReducedMotion()) {
            running = true
            lastFrameNs = 0L
            postOnAnimation(tick)
        }
    }

    private fun stopLoop() {
        running = false
        lastFrameNs = 0L
        removeCallbacks(tick)
    }

    private val tick = object : Runnable {
        override fun run() {
            if (!running || !isAttachedToWindow || !marquee || GlassConfig.isReducedMotion() || !isShown) {
                running = false
                lastFrameNs = 0L
                return
            }
            val now = System.nanoTime()
            val dt = if (lastFrameNs == 0L) 1f / 60f else ((now - lastFrameNs) / 1e9f).coerceIn(0f, 1f / 30f)
            lastFrameNs = now
            scrollX += dp(speedDpPerSec) * dt
            invalidate()
            postOnAnimation(this)
        }
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        // Compact 68x24dp capsule + 5dp shadow inset on each side (78x34dp total box)
        val inset = dp(5f) * 2f
        val minContentW = dp(68f)
        val measuredLabelW = textPaint.measureText(text) + dp(26f)
        val pillW = maxOf(minContentW, measuredLabelW.coerceAtMost(dp(92f)))
        val pillH = dp(24f)
        setMeasuredDimension(
            resolveSize((pillW + inset).toInt(), widthMeasureSpec),
            resolveSize((pillH + inset).toInt(), heightMeasureSpec)
        )
    }

    private fun drawMarqueeText(
        target: Canvas,
        wordW: Float,
        stepW: Float,
        dotSz: Float,
        cy: Float,
        baseY: Float
    ) {
        if (marquee && !GlassConfig.isReducedMotion()) {
            val offset = scrollX % stepW
            var x = -offset - stepW
            while (x < width + stepW) {
                target.drawText(text, x + dp(7f), baseY, textPaint)
                target.drawRect(x - dotSz * 0.5f, cy - dotSz * 0.5f, x + dotSz * 0.5f, cy + dotSz * 0.5f, dotPaint)
                x += stepW
            }
        } else {
            target.drawText(text, (width - wordW) * 0.5f, baseY, textPaint)
        }
    }

    override fun onDraw(canvas: Canvas) {
        if (width <= 0 || height <= 0) return
        val p = GlassConfig.palette
        val d = resources.displayMetrics.density
        val inset = dp(5f)
        val hw = ((width - inset * 2f) * 0.5f).coerceAtLeast(1f)
        val hh = ((height - inset * 2f) * 0.5f).coerceAtLeast(1f)

        if (flowBitmap == null || flowBitmap?.width != width || flowBitmap?.height != height) {
            val b = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
            flowBitmap = b
            flowCanvas = Canvas(b)
            flowShader = BitmapShader(b, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP)
        }
        val fc = flowCanvas ?: return
        flowBitmap?.eraseColor(p.surface)

        // 1. Paint live blurred backdrop behind the badge (`snap.small` in `glass-badge.tsx:168`)
        val pair = resolveBackdrop()?.getBackdropPairFor(this)
        if (pair != null) {
            backdropPaint.shader = pair.frost
            fc.drawRect(0f, 0f, width.toFloat(), height.toFloat(), backdropPaint)
            backdropPaint.shader = null
        }

        // 2. Overlay tinted badge color (`tint = 0.82` default) BEFORE text so text stays crisp white!
        val mix = tintMix.coerceIn(0f, 1f)
        if (mix > 0.01f && tintColor != Color.TRANSPARENT) {
            tintFillPaint.color = withAlpha(tintColor, mix)
            fc.drawRect(0f, 0f, width.toFloat(), height.toFloat(), tintFillPaint)
        }

        // 3. Draw flowing text + 4dp square dot (`glass-badge.tsx:182-193`)
        val fg = if (mix >= 0.45f) {
            val lum = (0.299 * Color.red(tintColor) + 0.587 * Color.green(tintColor) + 0.114 * Color.blue(tintColor)) / 255.0
            if (lum > 0.66) darkInkColor else Color.WHITE
        } else {
            p.text
        }
        textPaint.color = fg
        dotPaint.color = withAlpha(fg, 0.88f)
        textPaint.getFontMetrics(fontMetrics)
        val baseY = height * 0.5f - (fontMetrics.ascent + fontMetrics.descent) * 0.5f
        val wordW = textPaint.measureText(text)
        val stepW = (wordW + dp(14f)).coerceAtLeast(dp(24f))
        val dotSz = dp(3.2f)
        val cy = height * 0.5f

        drawMarqueeText(fc, wordW, stepW, dotSz, cy, baseY)

        // 4. Refract through curved clear glass drop (`refract = 22 * OPTICS`, `magnify = 0.10`, `dispersion = 0.12`)
        renderer.drawLens(
            canvas,
            GlassDrawParams(
                viewWidth = width.toFloat(),
                viewHeight = height.toFloat(),
                centerX = width * 0.5f,
                centerY = cy,
                halfW = hw,
                halfH = hh,
                cornerRadius = hh,
                density = d,
                surface = GlassSurface.CLEAR,
                tintColor = Color.TRANSPARENT,
                tintMix = 0f,
                optics = badgeOptics,
                palette = p,
                shadowOffset = 3f,
                shadowSoft = 5f,
                shadowOpacity = if (p.isDark) 0.16f else 0.08f,
                backFallbackColor = p.surface
            ),
            flowShader
        )

        // API 26–32 fallback: clip crisp text directly inside tinted capsule
        if (!renderer.isUsingAgsl) {
            fallbackClip.reset()
            fallbackClip.addRoundRect(inset, inset, width - inset, height - inset, hh, hh, Path.Direction.CW)
            canvas.save()
            canvas.clipPath(fallbackClip)
            if (mix > 0.01f && tintColor != Color.TRANSPARENT) {
                tintFillPaint.color = withAlpha(tintColor, mix)
                canvas.drawRect(inset, inset, width - inset, height - inset, tintFillPaint)
            }
            drawMarqueeText(canvas, wordW, stepW, dotSz, cy, baseY)
            canvas.restore()
        }
    }
}
