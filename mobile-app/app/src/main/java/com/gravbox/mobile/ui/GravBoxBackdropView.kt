package com.gravbox.mobile.ui

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.Shader
import android.view.View
import dev.liquidglass.core.GlassBackdropLayout
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.dp
import dev.liquidglass.core.withAlpha
import kotlin.math.hypot

enum class GravBoxBackdropStyle {
    AURORA,
    GRID,
}

/**
 * Architectural fine-grid & ambient Aurora backdrop ported directly from `liquid-glass-android`'s
 * `BackdropCanvasView` so every `GlassCard`, `GlassButton`, `GlassInput`, and floating `GlassTabBar`
 * exhibits crisp real-time AGSL edge refraction and chromatic tint spill in both Light and Dark mode.
 *
 * Pre-renders the procedural aurora orbs and ~3,360 fine-grid segments into an offscreen cached
 * [Bitmap] keyed on `(width, height, style, GlassConfig.isDark, surfaceColor)` so every `onDraw()`
 * and `GlassBackdropLayout` capture reduces to a single `canvas.drawBitmap()`.
 */
class GravBoxBackdropView(context: Context) : View(context) {

    var style: GravBoxBackdropStyle = GravBoxBackdropStyle.AURORA
        set(value) {
            if (field != value) {
                field = value
                (parent as? GlassBackdropLayout)?.markStaticBackgroundDirty()
                invalidate()
            }
        }

    private val bgPaint = Paint()
    private val linePaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val orbPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val bitmapPaint = Paint(Paint.FILTER_BITMAP_FLAG)

    private var cachedBmp: Bitmap? = null
    private var cachedWidth: Int = 0
    private var cachedHeight: Int = 0
    private var cachedStyle: GravBoxBackdropStyle? = null
    private var cachedDark: Boolean = false
    private var cachedSurface: Int = 0

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        if (w <= 0 || h <= 0) {
            // Drop reference for GC without calling Bitmap.recycle() so HWUI RenderThread stays safe.
            cachedBmp = null
            cachedWidth = 0
            cachedHeight = 0
        }
    }

    override fun onDetachedFromWindow() {
        // Drop reference for GC without calling Bitmap.recycle() so HWUI RenderThread stays safe.
        cachedBmp = null
        cachedWidth = 0
        cachedHeight = 0
        super.onDetachedFromWindow()
    }

    override fun onDraw(canvas: Canvas) {
        val w = width
        val h = height
        if (w <= 0 || h <= 0) return

        val isDark = GlassConfig.isDark
        val surface = GlassConfig.palette.surface
        val curStyle = style

        var bmp = cachedBmp
        if (bmp == null ||
            cachedWidth != w ||
            cachedHeight != h ||
            cachedStyle != curStyle ||
            cachedDark != isDark ||
            cachedSurface != surface
        ) {
            // Allocate a fresh Bitmap rather than mutating/recycling the previous one while RenderThread
            // may still sample it; the previous Bitmap reference is simply dropped for GC.
            bmp = try {
                Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).also { created ->
                    renderBackdrop(Canvas(created), w.toFloat(), h.toFloat(), curStyle, isDark, surface)
                }
            } catch (_: OutOfMemoryError) {
                null
            }
            cachedBmp = bmp
            cachedWidth = w
            cachedHeight = h
            cachedStyle = curStyle
            cachedDark = isDark
            cachedSurface = surface
        }

        if (bmp != null) {
            canvas.drawBitmap(bmp, 0f, 0f, bitmapPaint)
        } else {
            renderBackdrop(canvas, w.toFloat(), h.toFloat(), curStyle, isDark, surface)
        }
    }

    private fun renderBackdrop(
        canvas: Canvas,
        w: Float,
        h: Float,
        curStyle: GravBoxBackdropStyle,
        isDark: Boolean,
        surfaceColor: Int,
    ) {
        bgPaint.color = surfaceColor
        canvas.drawRect(0f, 0f, w, h, bgPaint)

        if (curStyle == GravBoxBackdropStyle.AURORA) {
            val maxDim = maxOf(w, h)
            drawOrb(
                canvas,
                w * 0.16f,
                h * 0.17f,
                maxDim * 0.44f,
                if (isDark) Color.parseColor("#2563EB") else Color.parseColor("#93C5FD"),
                if (isDark) 0.30f else 0.34f,
            )
            drawOrb(
                canvas,
                w * 0.86f,
                h * 0.25f,
                maxDim * 0.38f,
                if (isDark) Color.parseColor("#7C3AED") else Color.parseColor("#DDD6FE"),
                if (isDark) 0.28f else 0.38f,
            )
            drawOrb(
                canvas,
                w * 0.20f,
                h * 0.70f,
                maxDim * 0.36f,
                if (isDark) Color.parseColor("#0891B2") else Color.parseColor("#99F6E4"),
                if (isDark) 0.24f else 0.32f,
            )
            drawOrb(
                canvas,
                w * 0.82f,
                h * 0.80f,
                maxDim * 0.38f,
                if (isDark) Color.parseColor("#EA580C") else Color.parseColor("#FED7AA"),
                if (isDark) 0.20f else 0.26f,
            )
            orbPaint.shader = null
        }

        // Signature fine architectural grid (40dp cells, soft radial edge fade)
        val cell = dp(40f)
        val baseLineColor = if (isDark) Color.WHITE else Color.BLACK
        val maxAlpha = if (curStyle == GravBoxBackdropStyle.GRID) {
            if (isDark) 0.10f else 0.085f
        } else {
            if (isDark) 0.058f else 0.050f
        }
        linePaint.strokeWidth = dp(0.75f).coerceAtLeast(1f)

        val cx = w * 0.5f
        val cy = h * 0.45f
        val rx = maxOf(w * 0.55f, 1f)
        val ry = maxOf(h * 0.55f, 1f)

        val cols = (w / cell).toInt() + 1
        val rows = (h / cell).toInt() + 1
        for (c in 0..cols) {
            val x = c * cell
            for (r in 0..rows) {
                val y = r * cell
                val dist = hypot((x - cx) / rx, (y - cy) / ry)
                val fade = ((1f - dist) / 0.55f).coerceIn(0f, 1f)
                if (fade <= 0.02f) continue
                linePaint.color = withAlpha(baseLineColor, maxAlpha * fade)
                canvas.drawLine(x, y, (x + cell).coerceAtMost(w), y, linePaint)
                canvas.drawLine(x, y, x, (y + cell).coerceAtMost(h), linePaint)
            }
        }
    }

    private fun drawOrb(canvas: Canvas, cx: Float, cy: Float, r: Float, color: Int, alpha: Float) {
        orbPaint.shader = RadialGradient(
            cx,
            cy,
            r.coerceAtLeast(1f),
            intArrayOf(withAlpha(color, alpha), withAlpha(color, alpha * 0.35f), Color.TRANSPARENT),
            floatArrayOf(0f, 0.45f, 1f),
            Shader.TileMode.CLAMP,
        )
        canvas.drawCircle(cx, cy, r, orbPaint)
    }
}
