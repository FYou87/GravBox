package dev.liquidglass.components

import android.app.Activity
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapShader
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.RuntimeShader
import android.graphics.Shader
import android.os.Build
import android.view.View
import android.view.ViewGroup
import dev.liquidglass.core.GlassBackdropLayout
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassShaders
import kotlin.math.sin

enum class GlassSweepDirection(val code: Float) {
    TOP_TO_BOTTOM(0f),
    BOTTOM_TO_TOP(1f),
    LEFT_TO_RIGHT(2f),
    RIGHT_TO_LEFT(3f)
}

/**
 * `GlassSweep` (`sweepPage`) — sweeps a refractive wave of color across the screen,
 * bending the underlying page with AGSL `WAVE_SWEEP_AGSL` (API 33+) or a smooth luminous
 * band fallback (API 26–32), and calling [onSwapPage] right beneath the wave crest!
 */
object GlassSweep {

    fun sweepPage(
        activity: Activity,
        direction: GlassSweepDirection = GlassSweepDirection.TOP_TO_BOTTOM,
        colors: IntArray = intArrayOf(
            Color.parseColor("#18C8FF"),
            Color.parseColor("#2F6BFF"),
            Color.parseColor("#5B3DFF"),
            Color.parseColor("#19E0C4")
        ),
        durationMs: Long = 950L,
        onSwapPage: () -> Unit
    ) {
        if (GlassConfig.isReducedMotion()) {
            onSwapPage()
            return
        }
        val root = activity.findViewById<ViewGroup>(android.R.id.content) ?: run {
            onSwapPage()
            return
        }
        val backdrop = findBackdrop(root)
        val snapshot = backdrop?.captureFullSnapshot(scaleFactor = 0.5f)
        val overlay = SweepWaveOverlay(activity, snapshot, direction, colors, durationMs, onSwapPage)
        root.addView(overlay, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        overlay.start()
    }

    private fun findBackdrop(vg: ViewGroup): GlassBackdropLayout? {
        if (vg is GlassBackdropLayout) return vg
        for (i in 0 until vg.childCount) {
            val c = vg.getChildAt(i)
            if (c is GlassBackdropLayout) return c
            if (c is ViewGroup) {
                val f = findBackdrop(c)
                if (f != null) return f
            }
        }
        return null
    }
}

private class SweepWaveOverlay(
    context: Context,
    private var snapshot: Bitmap?,
    private val direction: GlassSweepDirection,
    private val colors: IntArray,
    private val durationMs: Long,
    private val onSwapPage: () -> Unit
) : View(context) {

    private var waveShader: RuntimeShader? = null
    private var backShader: BitmapShader? = null
    private val shaderMatrix = Matrix()
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val col1 = colors.getOrElse(0) { Color.CYAN }
    private val col2 = colors.getOrElse(1) { Color.BLUE }
    private val col3 = colors.getOrElse(2) { Color.MAGENTA }
    private val col4 = colors.getOrElse(3) { Color.GREEN }
    private val c1R = Color.red(col1) / 255f
    private val c1G = Color.green(col1) / 255f
    private val c1B = Color.blue(col1) / 255f
    private val c2R = Color.red(col2) / 255f
    private val c2G = Color.green(col2) / 255f
    private val c2B = Color.blue(col2) / 255f
    private val c3R = Color.red(col3) / 255f
    private val c3G = Color.green(col3) / 255f
    private val c3B = Color.blue(col3) / 255f
    private val c4R = Color.red(col4) / 255f
    private val c4G = Color.green(col4) / 255f
    private val c4B = Color.blue(col4) / 255f
    private var progress = 0f
    private var swapped = false
    private var running = false
    private var startNs = 0L

    init {
        val snap = snapshot
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && snap != null) {
            waveShader = try { GlassShaders.createWaveSweepShader() } catch (_: Throwable) { null }
            backShader = BitmapShader(snap, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP)
        }
    }

    fun start() {
        running = true
        startNs = System.nanoTime()
        postOnAnimation(tick)
    }

    override fun onDetachedFromWindow() {
        running = false
        removeCallbacks(tick)
        releaseResources()
        super.onDetachedFromWindow()
    }

    private fun releaseResources() {
        // Clear shader references without calling `Bitmap.recycle()` so HWUI RenderThread never hits use-after-free!
        paint.shader = null
        waveShader = null
        backShader = null
        snapshot = null
    }

    private val tick = object : Runnable {
        override fun run() {
            if (!running || !isAttachedToWindow) {
                running = false
                return
            }
            val elapsedMs = (System.nanoTime() - startNs) / 1e6f
            val raw = (elapsedMs / durationMs.toFloat()).coerceIn(0f, 1f)
            progress = raw * raw * (3f - 2f * raw)
            if (!swapped && progress >= 0.48f) {
                swapped = true
                onSwapPage()
            }
            invalidate()
            if (raw < 1f) {
                postOnAnimation(this)
            } else {
                running = false
                if (!swapped) {
                    swapped = true
                    onSwapPage()
                }
                releaseResources()
                (parent as? ViewGroup)?.removeView(this@SweepWaveOverlay)
            }
        }
    }

    override fun onDraw(canvas: Canvas) {
        val w = width.toFloat()
        val h = height.toFloat()
        if (w <= 1f || h <= 1f) return
        val shader = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) waveShader else null
        val bg = backShader
        val snap = snapshot
        if (shader != null && bg != null && snap != null && canvas.isHardwareAccelerated && Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            shaderMatrix.setScale(w / snap.width.toFloat(), h / snap.height.toFloat())
            bg.setLocalMatrix(shaderMatrix)
            shader.setInputShader("uBack", bg)
            shader.setFloatUniform("uSize", w, h)
            shader.setFloatUniform("uProgress", progress)
            shader.setFloatUniform("uOrigin", w * 0.5f, h * 0.5f)
            shader.setFloatUniform("uDir", direction.code)
            shader.setFloatUniform("uCol1", c1R, c1G, c1B)
            shader.setFloatUniform("uCol2", c2R, c2G, c2B)
            shader.setFloatUniform("uCol3", c3R, c3G, c3B)
            shader.setFloatUniform("uCol4", c4R, c4G, c4B)
            shader.setFloatUniform("uBandW", 0.22f)
            paint.shader = shader
            canvas.drawRect(0f, 0f, w, h, paint)
            return
        }

        // Smooth luminous gradient band fallback (API 26–32)
        val alphaFade = sin(progress * Math.PI).toFloat().coerceIn(0f, 1f)
        val sideways = direction == GlassSweepDirection.LEFT_TO_RIGHT || direction == GlassSweepDirection.RIGHT_TO_LEFT
        val pPos = if (direction == GlassSweepDirection.BOTTOM_TO_TOP || direction == GlassSweepDirection.RIGHT_TO_LEFT) 1f - progress else progress
        if (sideways) {
            val x0 = (pPos - 0.35f) * w
            val x1 = (pPos + 0.35f) * w
            paint.shader = LinearGradient(
                x0, 0f, x1, h * 0.15f,
                intArrayOf(
                    Color.TRANSPARENT,
                    colors.getOrElse(0) { Color.CYAN },
                    colors.getOrElse(2) { Color.MAGENTA },
                    Color.TRANSPARENT
                ),
                floatArrayOf(0f, 0.35f, 0.65f, 1f),
                Shader.TileMode.CLAMP
            )
        } else {
            val y0 = (pPos - 0.35f) * h
            val y1 = (pPos + 0.35f) * h
            paint.shader = LinearGradient(
                0f, y0, w * 0.15f, y1,
                intArrayOf(
                    Color.TRANSPARENT,
                    colors.getOrElse(0) { Color.CYAN },
                    colors.getOrElse(2) { Color.MAGENTA },
                    Color.TRANSPARENT
                ),
                floatArrayOf(0f, 0.35f, 0.65f, 1f),
                Shader.TileMode.CLAMP
            )
        }
        paint.alpha = (alphaFade * 225).toInt()
        canvas.drawRect(0f, 0f, w, h, paint)
    }
}
