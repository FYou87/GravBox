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
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.RuntimeShader
import android.graphics.Shader
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.view.PixelCopy
import android.view.View
import android.view.ViewGroup
import androidx.annotation.RequiresApi
import dev.liquidglass.core.GlassBackdropLayout
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassShaders
import java.lang.ref.WeakReference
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
 * band fallback (API 26–32).
 *
 * Zero-stutter transition pipeline:
 * 1. Captures the current hardware-rendered screen via [PixelCopy] (falls back to
 *    [GlassBackdropLayout.captureFullSnapshot] if unavailable).
 * 2. Mounts a full-screen overlay holding that pixel-exact old-theme snapshot while executing
 *    [onSwapPage] underneath so the new theme finishes inflating, laying out, and building GPU
 *    layers BEFORE the wave clock starts.
 * 3. Sweeps the curved chromatic glass wave smoothly from `0 → 1` at locked 120Hz with zero
 *    mid-animation view rebuilds or frame hitches.
 */
object GlassSweep {

    private var sharedWaveShader: Any? = null
    private var activeOverlayRef: WeakReference<SweepWaveOverlay>? = null
    private val mainHandler = Handler(Looper.getMainLooper())

    @RequiresApi(33)
    internal fun obtainWaveShader(): RuntimeShader? {
        if (Looper.myLooper() === Looper.getMainLooper()) {
            (sharedWaveShader as? RuntimeShader)?.let { return it }
            return try {
                GlassShaders.createWaveSweepShader().also { sharedWaveShader = it }
            } catch (_: Throwable) {
                null
            }
        }
        return try {
            GlassShaders.createWaveSweepShader()
        } catch (_: Throwable) {
            null
        }
    }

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
        // Ignore overlapping taps while a sweep is already running
        val existing = activeOverlayRef?.get()
        if (existing != null && existing.isAttachedToWindow) {
            return
        }

        val backdrop = findBackdrop(root)
        val launchWithSnapshot: (Bitmap?) -> Unit = { snap ->
            if (!activity.isFinishing && !activity.isDestroyed && root.isAttachedToWindow) {
                val overlay = SweepWaveOverlay(activity, snap, direction, colors, durationMs)
                activeOverlayRef = WeakReference(overlay)
                root.addView(
                    overlay,
                    ViewGroup.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.MATCH_PARENT
                    )
                )
                // Swap theme underneath while `overlay` covers 100% of the screen with `snap`,
                // then start the wave clock after the new theme finishes laying out & warming GPU FBOs!
                onSwapPage()
                overlay.beginAfterSettle()
            } else {
                onSwapPage()
            }
        }

        val w = root.width
        val h = root.height
        val window = activity.window
        if (window != null && w > 0 && h > 0) {
            val loc = IntArray(2)
            root.getLocationInWindow(loc)
            val decorW = window.decorView.width
            val decorH = window.decorView.height
            val left = loc[0].coerceIn(0, maxOf(0, decorW - 1))
            val top = loc[1].coerceIn(0, maxOf(0, decorH - 1))
            val right = (loc[0] + w).coerceIn(left + 1, maxOf(left + 1, decorW))
            val bottom = (loc[1] + h).coerceIn(top + 1, maxOf(top + 1, decorH))
            val srcRect = Rect(left, top, right, bottom)
            val copyBmp = try {
                Bitmap.createBitmap(srcRect.width(), srcRect.height(), Bitmap.Config.ARGB_8888)
            } catch (_: OutOfMemoryError) {
                try {
                    Bitmap.createBitmap(
                        maxOf(1, srcRect.width() / 2),
                        maxOf(1, srcRect.height() / 2),
                        Bitmap.Config.ARGB_8888
                    )
                } catch (_: OutOfMemoryError) {
                    null
                }
            }
            if (copyBmp != null) {
                try {
                    @Suppress("DEPRECATION")
                    PixelCopy.request(
                        window,
                        srcRect,
                        copyBmp,
                        { copyResult ->
                            if (copyResult == PixelCopy.SUCCESS) {
                                launchWithSnapshot(copyBmp)
                            } else {
                                launchWithSnapshot(backdrop?.captureFullSnapshot(scaleFactor = 0.5f))
                            }
                        },
                        mainHandler
                    )
                    return
                } catch (_: Throwable) {
                    // Fall through to software snapshot fallback below
                }
            }
        }

        launchWithSnapshot(backdrop?.captureFullSnapshot(scaleFactor = 0.5f))
    }

    internal fun clearActiveOverlay(overlay: SweepWaveOverlay) {
        if (activeOverlayRef?.get() === overlay) {
            activeOverlayRef = null
        }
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

internal class SweepWaveOverlay(
    context: Context,
    private var snapshot: Bitmap?,
    private val direction: GlassSweepDirection,
    private val colors: IntArray,
    private val durationMs: Long
) : View(context) {

    private var waveShader: RuntimeShader? = null
    private var backShader: BitmapShader? = null
    private val shaderMatrix = Matrix()
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val bmpPaint = Paint(Paint.FILTER_BITMAP_FLAG)
    private val viewRect = RectF()
    private val fallbackColors = intArrayOf(
        Color.TRANSPARENT,
        colors.getOrElse(0) { Color.CYAN },
        colors.getOrElse(2) { Color.MAGENTA },
        Color.TRANSPARENT
    )
    private val fallbackStops = floatArrayOf(0f, 0.35f, 0.65f, 1f)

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
    private var clockStarted = false
    private var running = false
    private var startNs = 0L

    private val settleStep2 = Runnable {
        if (!running || !isAttachedToWindow) return@Runnable
        clockStarted = true
        startNs = System.nanoTime()
        progress = 0f
        postOnAnimation(tick)
    }

    private val settleStep1 = Runnable {
        if (!running || !isAttachedToWindow) return@Runnable
        postOnAnimation(settleStep2)
    }

    init {
        val snap = snapshot
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && snap != null) {
            waveShader = GlassSweep.obtainWaveShader()
            backShader = BitmapShader(snap, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP)
        }
    }

    /**
     * Holds the pixel-exact old snapshot for 2 animation frames while the newly swapped theme
     * finishes laying out and building GPU layers underneath, then starts the wave smoothly at 0.
     */
    fun beginAfterSettle() {
        running = true
        clockStarted = false
        progress = 0f
        invalidate()
        post(settleStep1)
    }

    override fun onDetachedFromWindow() {
        running = false
        removeCallbacks(settleStep1)
        removeCallbacks(settleStep2)
        removeCallbacks(tick)
        GlassSweep.clearActiveOverlay(this)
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
            invalidate()
            if (raw < 1f) {
                postOnAnimation(this)
            } else {
                running = false
                GlassSweep.clearActiveOverlay(this@SweepWaveOverlay)
                releaseResources()
                (parent as? ViewGroup)?.removeView(this@SweepWaveOverlay)
            }
        }
    }

    override fun onDraw(canvas: Canvas) {
        val w = width.toFloat()
        val h = height.toFloat()
        if (w <= 1f || h <= 1f) return
        val snap = snapshot

        // During the 2-frame settle before the wave starts, hold the pixel-exact old screen
        if (!clockStarted) {
            if (snap != null) {
                viewRect.set(0f, 0f, w, h)
                canvas.drawBitmap(snap, null, viewRect, bmpPaint)
            }
            return
        }

        val shader = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) waveShader else null
        val bg = backShader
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
            paint.alpha = 255
            canvas.drawRect(0f, 0f, w, h, paint)
            return
        }

        // Smooth wipe + luminous gradient band fallback (API 26–32)
        val sideways = direction == GlassSweepDirection.LEFT_TO_RIGHT || direction == GlassSweepDirection.RIGHT_TO_LEFT
        val reverse = direction == GlassSweepDirection.BOTTOM_TO_TOP || direction == GlassSweepDirection.RIGHT_TO_LEFT
        val pPos = if (reverse) 1f - progress else progress
        if (snap != null) {
            viewRect.set(0f, 0f, w, h)
            canvas.save()
            when (direction) {
                GlassSweepDirection.TOP_TO_BOTTOM -> canvas.clipRect(0f, progress * h, w, h)
                GlassSweepDirection.BOTTOM_TO_TOP -> canvas.clipRect(0f, 0f, w, (1f - progress) * h)
                GlassSweepDirection.LEFT_TO_RIGHT -> canvas.clipRect(progress * w, 0f, w, h)
                GlassSweepDirection.RIGHT_TO_LEFT -> canvas.clipRect(0f, 0f, (1f - progress) * w, h)
            }
            canvas.drawBitmap(snap, null, viewRect, bmpPaint)
            canvas.restore()
        }

        val alphaFade = sin(progress * Math.PI).toFloat().coerceIn(0f, 1f)
        if (sideways) {
            val x0 = (pPos - 0.35f) * w
            val x1 = (pPos + 0.35f) * w
            paint.shader = LinearGradient(x0, 0f, x1, h * 0.15f, fallbackColors, fallbackStops, Shader.TileMode.CLAMP)
        } else {
            val y0 = (pPos - 0.35f) * h
            val y1 = (pPos + 0.35f) * h
            paint.shader = LinearGradient(0f, y0, w * 0.15f, y1, fallbackColors, fallbackStops, Shader.TileMode.CLAMP)
        }
        paint.alpha = (alphaFade * 225).toInt()
        canvas.drawRect(0f, 0f, w, h, paint)
    }
}
