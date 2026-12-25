package dev.liquidglass.core

import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF

/**
 * Lightweight vector path icons built directly on Canvas so the library has zero icon dependencies.
 */
enum class GlassIconType {
    ARROW_RIGHT,
    CHECK,
    CHEVRON_DOWN,
    CHEVRON_UP,
    SEARCH,
    CLOSE,
    PLUS,
    MINUS,
    PLAY,
    SPARKLE,
    BELL,
    SUN,
    MOON,
    HOME,
    SLIDERS,
    LAYERS,
    CALENDAR,
    COPY,
    SHARE,
    TRASH,
    MORE,
    INFO,
    STAR,
    BOOKMARK,
    MUSIC,
    USER,
    MAIL,
    LINK,
    SHIELD,
    TERMINAL,
    REFRESH,
    DOWNLOAD
}

object GlassIcons {
    private val path = Path()
    private val rect = RectF()
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
    }

    fun draw(
        canvas: Canvas,
        type: GlassIconType,
        cx: Float,
        cy: Float,
        size: Float,
        color: Int,
        strokeWidth: Float = size * 0.11f,
        progress: Float = 1f
    ) {
        paint.color = color
        paint.style = Paint.Style.STROKE
        paint.strokeWidth = strokeWidth
        paint.strokeCap = Paint.Cap.ROUND
        paint.strokeJoin = Paint.Join.ROUND
        val r = size * 0.36f
        path.reset()
        when (type) {
            GlassIconType.ARROW_RIGHT -> {
                path.moveTo(cx - r, cy)
                path.lineTo(cx + r, cy)
                path.moveTo(cx + r * 0.15f, cy - r * 0.72f)
                path.lineTo(cx + r, cy)
                path.lineTo(cx + r * 0.15f, cy + r * 0.72f)
            }
            GlassIconType.CHECK -> {
                val p = progress.coerceIn(0f, 1f)
                val x0 = cx - r * 0.85f; val y0 = cy + r * 0.05f
                val x1 = cx - r * 0.2f; val y1 = cy + r * 0.72f
                val x2 = cx + r * 0.92f; val y2 = cy - r * 0.65f
                path.moveTo(x0, y0)
                if (p <= 0.42f) {
                    val t = p / 0.42f
                    path.lineTo(x0 + (x1 - x0) * t, y0 + (y1 - y0) * t)
                } else {
                    val t = (p - 0.42f) / 0.58f
                    path.lineTo(x1, y1)
                    path.lineTo(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t)
                }
            }
            GlassIconType.CHEVRON_DOWN -> {
                path.moveTo(cx - r * 0.78f, cy - r * 0.32f)
                path.lineTo(cx, cy + r * 0.48f)
                path.lineTo(cx + r * 0.78f, cy - r * 0.32f)
            }
            GlassIconType.CHEVRON_UP -> {
                path.moveTo(cx - r * 0.78f, cy + r * 0.32f)
                path.lineTo(cx, cy - r * 0.48f)
                path.lineTo(cx + r * 0.78f, cy + r * 0.32f)
            }
            GlassIconType.SEARCH -> {
                canvas.drawCircle(cx - r * 0.16f, cy - r * 0.16f, r * 0.62f, paint)
                path.moveTo(cx + r * 0.3f, cy + r * 0.3f)
                path.lineTo(cx + r * 0.88f, cy + r * 0.88f)
            }
            GlassIconType.CLOSE -> {
                path.moveTo(cx - r * 0.68f, cy - r * 0.68f)
                path.lineTo(cx + r * 0.68f, cy + r * 0.68f)
                path.moveTo(cx + r * 0.68f, cy - r * 0.68f)
                path.lineTo(cx - r * 0.68f, cy + r * 0.68f)
            }
            GlassIconType.PLUS -> {
                path.moveTo(cx - r * 0.75f, cy); path.lineTo(cx + r * 0.75f, cy)
                path.moveTo(cx, cy - r * 0.75f); path.lineTo(cx, cy + r * 0.75f)
            }
            GlassIconType.MINUS -> {
                path.moveTo(cx - r * 0.75f, cy); path.lineTo(cx + r * 0.75f, cy)
            }
            GlassIconType.PLAY -> {
                paint.style = Paint.Style.FILL
                path.moveTo(cx - r * 0.55f, cy - r * 0.78f)
                path.lineTo(cx + r * 0.78f, cy)
                path.lineTo(cx - r * 0.55f, cy + r * 0.78f)
                path.close()
            }
            GlassIconType.SPARKLE -> {
                paint.style = Paint.Style.FILL
                path.moveTo(cx, cy - r * 0.95f)
                path.quadTo(cx + r * 0.12f, cy - r * 0.12f, cx + r * 0.95f, cy)
                path.quadTo(cx + r * 0.12f, cy + r * 0.12f, cx, cy + r * 0.95f)
                path.quadTo(cx - r * 0.12f, cy + r * 0.12f, cx - r * 0.95f, cy)
                path.quadTo(cx - r * 0.12f, cy - r * 0.12f, cx, cy - r * 0.95f)
                path.close()
            }
            GlassIconType.BELL -> {
                path.moveTo(cx - r * 0.72f, cy + r * 0.42f)
                path.lineTo(cx + r * 0.72f, cy + r * 0.42f)
                path.moveTo(cx - r * 0.52f, cy + r * 0.42f)
                path.lineTo(cx - r * 0.52f, cy - r * 0.1f)
                rect.set(cx - r * 0.52f, cy - r * 0.7f, cx + r * 0.52f, cy + r * 0.34f)
                path.arcTo(rect, 180f, 180f, false)
                path.lineTo(cx + r * 0.52f, cy + r * 0.42f)
                path.moveTo(cx - r * 0.18f, cy + r * 0.72f)
                path.lineTo(cx + r * 0.18f, cy + r * 0.72f)
            }
            GlassIconType.SUN -> {
                canvas.drawCircle(cx, cy, r * 0.42f, paint)
                for (i in 0 until 8) {
                    val a = Math.toRadians(i * 45.0)
                    val x0 = cx + (Math.cos(a) * r * 0.68).toFloat()
                    val y0 = cy + (Math.sin(a) * r * 0.68).toFloat()
                    val x1 = cx + (Math.cos(a) * r * 0.96).toFloat()
                    val y1 = cy + (Math.sin(a) * r * 0.96).toFloat()
                    path.moveTo(x0, y0); path.lineTo(x1, y1)
                }
            }
            GlassIconType.MOON -> {
                rect.set(cx - r * 0.75f, cy - r * 0.75f, cx + r * 0.75f, cy + r * 0.75f)
                path.addArc(rect, 40f, 260f)
                path.quadTo(cx - r * 0.15f, cy - r * 0.1f, cx + r * 0.57f, cy + r * 0.48f)
            }
            GlassIconType.HOME -> {
                path.moveTo(cx - r * 0.85f, cy - r * 0.05f)
                path.lineTo(cx, cy - r * 0.82f)
                path.lineTo(cx + r * 0.85f, cy - r * 0.05f)
                path.moveTo(cx - r * 0.62f, cy + r * 0.12f)
                path.lineTo(cx - r * 0.62f, cy + r * 0.8f)
                path.lineTo(cx + r * 0.62f, cy + r * 0.8f)
                path.lineTo(cx + r * 0.62f, cy + r * 0.12f)
            }
            GlassIconType.SLIDERS -> {
                path.moveTo(cx - r * 0.8f, cy - r * 0.48f); path.lineTo(cx + r * 0.8f, cy - r * 0.48f)
                path.moveTo(cx - r * 0.8f, cy + r * 0.48f); path.lineTo(cx + r * 0.8f, cy + r * 0.48f)
                canvas.drawCircle(cx - r * 0.25f, cy - r * 0.48f, r * 0.22f, paint)
                canvas.drawCircle(cx + r * 0.3f, cy + r * 0.48f, r * 0.22f, paint)
            }
            GlassIconType.LAYERS -> {
                path.moveTo(cx, cy - r * 0.8f)
                path.lineTo(cx + r * 0.85f, cy - r * 0.25f)
                path.lineTo(cx, cy + r * 0.3f)
                path.lineTo(cx - r * 0.85f, cy - r * 0.25f)
                path.close()
                path.moveTo(cx - r * 0.82f, cy + r * 0.22f)
                path.lineTo(cx, cy + r * 0.78f)
                path.lineTo(cx + r * 0.82f, cy + r * 0.22f)
            }
            GlassIconType.CALENDAR -> {
                rect.set(cx - r * 0.78f, cy - r * 0.56f, cx + r * 0.78f, cy + r * 0.8f)
                path.addRoundRect(rect, r * 0.2f, r * 0.2f, Path.Direction.CW)
                path.moveTo(cx - r * 0.78f, cy - r * 0.1f); path.lineTo(cx + r * 0.78f, cy - r * 0.1f)
                path.moveTo(cx - r * 0.35f, cy - r * 0.82f); path.lineTo(cx - r * 0.35f, cy - r * 0.36f)
                path.moveTo(cx + r * 0.35f, cy - r * 0.82f); path.lineTo(cx + r * 0.35f, cy - r * 0.36f)
            }
            GlassIconType.COPY -> {
                rect.set(cx - r * 0.28f, cy - r * 0.28f, cx + r * 0.76f, cy + r * 0.76f)
                path.addRoundRect(rect, r * 0.18f, r * 0.18f, Path.Direction.CW)
                path.moveTo(cx - r * 0.28f, cy + r * 0.32f)
                path.lineTo(cx - r * 0.72f, cy + r * 0.32f)
                path.lineTo(cx - r * 0.72f, cy - r * 0.72f)
                path.lineTo(cx + r * 0.32f, cy - r * 0.72f)
                path.lineTo(cx + r * 0.32f, cy - r * 0.28f)
            }
            GlassIconType.SHARE -> {
                canvas.drawCircle(cx - r * 0.58f, cy, r * 0.2f, paint)
                canvas.drawCircle(cx + r * 0.55f, cy - r * 0.55f, r * 0.2f, paint)
                canvas.drawCircle(cx + r * 0.55f, cy + r * 0.55f, r * 0.2f, paint)
                path.moveTo(cx - r * 0.4f, cy - r * 0.1f); path.lineTo(cx + r * 0.38f, cy - r * 0.46f)
                path.moveTo(cx - r * 0.4f, cy + r * 0.1f); path.lineTo(cx + r * 0.38f, cy + r * 0.46f)
            }
            GlassIconType.TRASH -> {
                path.moveTo(cx - r * 0.8f, cy - r * 0.46f); path.lineTo(cx + r * 0.8f, cy - r * 0.46f)
                path.moveTo(cx - r * 0.32f, cy - r * 0.46f); path.lineTo(cx - r * 0.32f, cy - r * 0.76f)
                path.lineTo(cx + r * 0.32f, cy - r * 0.76f); path.lineTo(cx + r * 0.32f, cy - r * 0.46f)
                path.moveTo(cx - r * 0.56f, cy - r * 0.46f)
                path.lineTo(cx - r * 0.48f, cy + r * 0.76f)
                path.lineTo(cx + r * 0.48f, cy + r * 0.76f)
                path.lineTo(cx + r * 0.56f, cy - r * 0.46f)
            }
            GlassIconType.MORE -> {
                paint.style = Paint.Style.FILL
                canvas.drawCircle(cx - r * 0.65f, cy, r * 0.16f, paint)
                canvas.drawCircle(cx, cy, r * 0.16f, paint)
                canvas.drawCircle(cx + r * 0.65f, cy, r * 0.16f, paint)
            }
            GlassIconType.INFO -> {
                canvas.drawCircle(cx, cy, r * 0.8f, paint)
                path.moveTo(cx, cy - r * 0.08f); path.lineTo(cx, cy + r * 0.44f)
                paint.style = Paint.Style.FILL
                canvas.drawCircle(cx, cy - r * 0.38f, r * 0.11f, paint)
            }
            GlassIconType.STAR -> {
                for (i in 0 until 10) {
                    val ang = Math.toRadians((-90 + i * 36).toDouble())
                    val rad = if (i % 2 == 0) r * 0.9f else r * 0.4f
                    val x = cx + (Math.cos(ang) * rad).toFloat()
                    val y = cy + (Math.sin(ang) * rad).toFloat()
                    if (i == 0) path.moveTo(x, y) else path.lineTo(x, y)
                }
                path.close()
            }
            GlassIconType.BOOKMARK -> {
                path.moveTo(cx - r * 0.55f, cy - r * 0.8f)
                path.lineTo(cx + r * 0.55f, cy - r * 0.8f)
                path.lineTo(cx + r * 0.55f, cy + r * 0.8f)
                path.lineTo(cx, cy + r * 0.32f)
                path.lineTo(cx - r * 0.55f, cy + r * 0.8f)
                path.close()
            }
            GlassIconType.MUSIC -> {
                path.moveTo(cx - r * 0.25f, cy + r * 0.48f)
                path.lineTo(cx - r * 0.25f, cy - r * 0.58f)
                path.lineTo(cx + r * 0.65f, cy - r * 0.78f)
                path.lineTo(cx + r * 0.65f, cy + r * 0.3f)
                canvas.drawCircle(cx - r * 0.5f, cy + r * 0.5f, r * 0.25f, paint)
                canvas.drawCircle(cx + r * 0.4f, cy + r * 0.32f, r * 0.25f, paint)
            }
            GlassIconType.USER -> {
                canvas.drawCircle(cx, cy - r * 0.34f, r * 0.36f, paint)
                rect.set(cx - r * 0.72f, cy + r * 0.14f, cx + r * 0.72f, cy + r * 1.15f)
                path.addArc(rect, 195f, 150f)
            }
            GlassIconType.MAIL -> {
                rect.set(cx - r * 0.82f, cy - r * 0.56f, cx + r * 0.82f, cy + r * 0.56f)
                path.addRoundRect(rect, r * 0.16f, r * 0.16f, Path.Direction.CW)
                path.moveTo(cx - r * 0.76f, cy - r * 0.45f)
                path.lineTo(cx, cy + r * 0.12f)
                path.lineTo(cx + r * 0.76f, cy - r * 0.45f)
            }
            GlassIconType.LINK -> {
                // Two interlocking capsule rings rotated diagonally
                path.moveTo(cx - r * 0.18f, cy + r * 0.18f)
                path.lineTo(cx + r * 0.18f, cy - r * 0.18f)
                rect.set(cx - r * 0.82f, cy - r * 0.20f, cx + r * 0.12f, cy + r * 0.74f)
                path.addArc(rect, 45f, 195f)
                rect.set(cx - r * 0.12f, cy - r * 0.74f, cx + r * 0.82f, cy + r * 0.20f)
                path.addArc(rect, 225f, 195f)
            }
            GlassIconType.SHIELD -> {
                path.moveTo(cx, cy - r * 0.86f)
                path.lineTo(cx + r * 0.74f, cy - r * 0.52f)
                path.lineTo(cx + r * 0.74f, cy + r * 0.04f)
                path.quadTo(cx + r * 0.74f, cy + r * 0.62f, cx, cy + r * 0.88f)
                path.quadTo(cx - r * 0.74f, cy + r * 0.62f, cx - r * 0.74f, cy + r * 0.04f)
                path.lineTo(cx - r * 0.74f, cy - r * 0.52f)
                path.close()
            }
            GlassIconType.TERMINAL -> {
                rect.set(cx - r * 0.84f, cy - r * 0.64f, cx + r * 0.84f, cy + r * 0.64f)
                path.addRoundRect(rect, r * 0.20f, r * 0.20f, Path.Direction.CW)
                path.moveTo(cx - r * 0.46f, cy - r * 0.22f)
                path.lineTo(cx - r * 0.14f, cy + r * 0.04f)
                path.lineTo(cx - r * 0.46f, cy + r * 0.30f)
                path.moveTo(cx + r * 0.06f, cy + r * 0.30f)
                path.lineTo(cx + r * 0.48f, cy + r * 0.30f)
            }
            GlassIconType.REFRESH -> {
                rect.set(cx - r * 0.74f, cy - r * 0.74f, cx + r * 0.74f, cy + r * 0.74f)
                path.addArc(rect, -60f, 290f)
                // Arrowhead at top-right of arc
                val ax = cx + r * 0.37f
                val ay = cy - r * 0.64f
                path.moveTo(ax - r * 0.30f, ay - r * 0.10f)
                path.lineTo(ax + r * 0.08f, ay + r * 0.04f)
                path.lineTo(ax - r * 0.06f, ay + r * 0.38f)
            }
            GlassIconType.DOWNLOAD -> {
                path.moveTo(cx, cy - r * 0.76f)
                path.lineTo(cx, cy + r * 0.30f)
                path.moveTo(cx - r * 0.44f, cy - r * 0.08f)
                path.lineTo(cx, cy + r * 0.34f)
                path.lineTo(cx + r * 0.44f, cy - r * 0.08f)
                path.moveTo(cx - r * 0.76f, cy + r * 0.42f)
                path.lineTo(cx - r * 0.76f, cy + r * 0.76f)
                path.lineTo(cx + r * 0.76f, cy + r * 0.76f)
                path.lineTo(cx + r * 0.76f, cy + r * 0.42f)
            }
        }
        if (!path.isEmpty) canvas.drawPath(path, paint)
    }
}
