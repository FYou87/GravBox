package com.gravbox.mobile.ui

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.Shader
import android.view.View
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
 */
class GravBoxBackdropView(context: Context) : View(context) {

    var style: GravBoxBackdropStyle = GravBoxBackdropStyle.AURORA
        set(value) {
            if (field != value) {
                field = value
                invalidate()
            }
        }

    private val bgPaint = Paint()
    private val linePaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val orbPaint = Paint(Paint.ANTI_ALIAS_FLAG)

    override fun onDraw(canvas: Canvas) {
        val w = width.toFloat()
        val h = height.toFloat()
        if (w <= 0f || h <= 0f) return
        val isDark = GlassConfig.isDark
        bgPaint.color = GlassConfig.palette.surface
        canvas.drawRect(0f, 0f, w, h, bgPaint)

        if (style == GravBoxBackdropStyle.AURORA) {
            drawOrb(
                canvas,
                w * 0.16f,
                h * 0.17f,
                maxOf(w, h) * 0.44f,
                if (isDark) Color.parseColor("#2563EB") else Color.parseColor("#93C5FD"),
                if (isDark) 0.30f else 0.34f,
            )
            drawOrb(
                canvas,
                w * 0.86f,
                h * 0.25f,
                maxOf(w, h) * 0.38f,
                if (isDark) Color.parseColor("#7C3AED") else Color.parseColor("#DDD6FE"),
                if (isDark) 0.28f else 0.38f,
            )
            drawOrb(
                canvas,
                w * 0.20f,
                h * 0.70f,
                maxOf(w, h) * 0.36f,
                if (isDark) Color.parseColor("#0891B2") else Color.parseColor("#99F6E4"),
                if (isDark) 0.24f else 0.32f,
            )
            drawOrb(
                canvas,
                w * 0.82f,
                h * 0.80f,
                maxOf(w, h) * 0.38f,
                if (isDark) Color.parseColor("#EA580C") else Color.parseColor("#FED7AA"),
                if (isDark) 0.20f else 0.26f,
            )
        }

        // Signature fine architectural grid (40dp cells, soft radial edge fade)
        val cell = dp(40f)
        val baseLineColor = if (isDark) Color.WHITE else Color.BLACK
        val maxAlpha = if (style == GravBoxBackdropStyle.GRID) {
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
