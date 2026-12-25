package dev.liquidglass.core

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Color
import android.os.Build
import android.view.HapticFeedbackConstants
import android.view.View

/** Glass surface finish matching Liquid Glass UI's surface provider. */
enum class GlassSurface {
    LIQUID,
    FROSTED,
    HYBRID,
    CLEAR
}

/** Whether a glass component is transparent clear glass or adopts a tint fill color. */
enum class GlassMaterial {
    CLEAR,
    TINTED
}

/** Optical tuning parameters for a glass lens/surface. */
data class GlassOptics(
    val bevelDp: Float = 18f,
    val refractionDp: Float = 14f,
    val magnification: Float = 0.08f,
    val dispersion: Float = 0.22f,
    val blurPx: Float = 10f,
    val frostAmount: Float = 0.25f,
    val rimIntensity: Float = 0.55f,
    val innerShade: Float = 0.10f,
    val topReflection: Float = 0.30f,
    val caustic: Float = 0.08f
) {
    companion object {
        // Exact constants ported from `glass-surface.tsx` (FROSTED / CLEAR / HYBRID) & `engine.ts` (LIQUID)
        val LIQUID = GlassOptics(
            bevelDp = 16f,
            refractionDp = 15f,
            magnification = 0.08f,
            dispersion = 0.12f,
            blurPx = 0f,
            frostAmount = 0.0f,
            rimIntensity = 0.55f,
            innerShade = 0.10f,
            topReflection = 0.30f,
            caustic = 0.08f
        )
        val FROSTED = GlassOptics(
            bevelDp = 14f,
            refractionDp = 14f,
            magnification = 0.0f,
            dispersion = 0.0f,
            blurPx = 10f,
            frostAmount = 1.0f,
            rimIntensity = 0.55f,
            innerShade = 0.10f,
            topReflection = 0.30f,
            caustic = 0.08f
        )
        val HYBRID = GlassOptics(
            bevelDp = 16f,
            refractionDp = 14f,
            magnification = 0.0f,
            dispersion = 0.0f,
            blurPx = 10f,
            frostAmount = 1.0f,
            rimIntensity = 0.55f,
            innerShade = 0.10f,
            topReflection = 0.30f,
            caustic = 0.08f
        )
        val CLEAR = GlassOptics(
            bevelDp = 18f,
            refractionDp = 18f,
            magnification = 0.08f,
            dispersion = 0.22f,
            blurPx = 0f,
            frostAmount = 0.0f,
            rimIntensity = 0.55f,
            innerShade = 0.10f,
            topReflection = 0.30f,
            caustic = 0.08f
        )
        val LENS_CAPSULE = GlassOptics(
            bevelDp = 14f,
            refractionDp = 14f,
            magnification = 0.12f,
            dispersion = 0.22f,
            blurPx = 0f,
            frostAmount = 0.0f,
            rimIntensity = 0.55f,
            innerShade = 0.10f,
            topReflection = 0.30f,
            caustic = 0.08f
        )

        fun forSurface(surface: GlassSurface): GlassOptics = when (surface) {
            GlassSurface.LIQUID -> LIQUID
            GlassSurface.FROSTED -> FROSTED
            GlassSurface.HYBRID -> HYBRID
            GlassSurface.CLEAR -> CLEAR
        }
    }
}

/** Palette tokens matching `controls/glass/tokens.ts`. */
data class GlassPalette(
    val isDark: Boolean,
    val surface: Int,
    val track: Int,
    val accent: Int,
    val accentDeep: Int,
    val frostCenter: Int,
    val frostEdge: Int,
    val text: Int,
    val textMuted: Int,
    val well: Int,
    val danger: Int,
    val success: Int,
    val warning: Int,
    val scrim: Int,
    val controlSurface: Int = surface
) {
    companion object {
        val LIGHT = GlassPalette(
            isDark = false,
            surface = Color.parseColor("#FFFFFF"),
            track = Color.parseColor("#C6C5C9"),
            accent = Color.parseColor("#3291FF"),
            accentDeep = Color.parseColor("#02458F"),
            frostCenter = Color.parseColor("#F9FAFC"),
            frostEdge = Color.parseColor("#E2E4E9"),
            text = Color.parseColor("#1D1D1F"),
            textMuted = Color.parseColor("#6E6E75"),
            well = Color.argb(14, 0, 0, 0),
            danger = Color.parseColor("#FF3B30"),
            success = Color.parseColor("#34C759"),
            warning = Color.parseColor("#FF9500"),
            scrim = Color.argb(76, 10, 12, 20),
            controlSurface = Color.parseColor("#DEDFE2")
        )

        val DARK = GlassPalette(
            isDark = true,
            surface = Color.parseColor("#0B0B0E"),
            track = Color.parseColor("#34353B"),
            accent = Color.parseColor("#3291FF"),
            accentDeep = Color.parseColor("#02458F"),
            frostCenter = Color.parseColor("#2A2C31"),
            frostEdge = Color.parseColor("#1C1D21"),
            text = Color.parseColor("#F5F5F7"),
            textMuted = Color.parseColor("#8D8D95"),
            well = Color.argb(16, 255, 255, 255),
            danger = Color.parseColor("#FF453A"),
            success = Color.parseColor("#30D158"),
            warning = Color.parseColor("#FF9F0A"),
            scrim = Color.argb(135, 0, 0, 0),
            controlSurface = Color.parseColor("#17181C")
        )
    }
}

/**
 * Global configuration and capability reporting for Liquid Glass Android.
 * Equivalent to `GlassSurfaceProvider` + `setGlassTempo`.
 */
object GlassConfig {
    var defaultSurface: GlassSurface = GlassSurface.HYBRID
    var tempo: GlassTempo = GlassTempo.DEFAULT
    var isDark: Boolean = false
    var paletteOverride: GlassPalette? = null

    val palette: GlassPalette
        get() = paletteOverride ?: if (isDark) GlassPalette.DARK else GlassPalette.LIGHT

    val supportsAgsl: Boolean
        get() = Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU

    val supportsRenderEffectBlur: Boolean
        get() = Build.VERSION.SDK_INT >= Build.VERSION_CODES.S

    val tierLabel: String
        get() = when {
            supportsAgsl -> "API ${Build.VERSION.SDK_INT} · AGSL Refraction"
            supportsRenderEffectBlur -> "API ${Build.VERSION.SDK_INT} · RenderEffect Blur"
            else -> "API ${Build.VERSION.SDK_INT} · Canvas Fallback"
        }

    fun isReducedMotion(): Boolean {
        return try {
            !ValueAnimator.areAnimatorsEnabled()
        } catch (_: Throwable) {
            false
        }
    }

    private val listeners = LinkedHashSet<() -> Unit>()

    fun addThemeListener(listener: () -> Unit) {
        listeners.add(listener)
    }

    fun removeThemeListener(listener: () -> Unit) {
        listeners.remove(listener)
    }

    fun notifyThemeChanged() {
        listeners.toList().forEach { it() }
    }

    fun setTheme(dark: Boolean, surface: GlassSurface = defaultSurface) {
        val changed = (isDark != dark || defaultSurface != surface)
        isDark = dark
        defaultSurface = surface
        if (changed) notifyThemeChanged()
    }
}

fun Context.glassDp(value: Float): Float = value * resources.displayMetrics.density
fun Context.glassDpPx(value: Float): Int = (value * resources.displayMetrics.density + 0.5f).toInt()
fun Context.glassSp(value: Float): Float = value * resources.displayMetrics.scaledDensity

fun View.dp(value: Float): Float = context.glassDp(value)
fun View.dpPx(value: Float): Int = context.glassDpPx(value)

fun View.glassHapticClick() {
    performHapticFeedback(HapticFeedbackConstants.KEYBOARD_TAP)
}

fun View.glassHapticTick() {
    val flag = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O_MR1) {
        HapticFeedbackConstants.TEXT_HANDLE_MOVE
    } else {
        HapticFeedbackConstants.CLOCK_TICK
    }
    performHapticFeedback(flag)
}

fun View.glassHapticConfirm() {
    val flag = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
        HapticFeedbackConstants.CONFIRM
    } else {
        HapticFeedbackConstants.LONG_PRESS
    }
    performHapticFeedback(flag)
}

fun blendColor(c1: Int, c2: Int, ratio: Float): Int {
    val t = ratio.coerceIn(0f, 1f)
    val a = (Color.alpha(c1) + (Color.alpha(c2) - Color.alpha(c1)) * t).toInt()
    val r = (Color.red(c1) + (Color.red(c2) - Color.red(c1)) * t).toInt()
    val g = (Color.green(c1) + (Color.green(c2) - Color.green(c1)) * t).toInt()
    val b = (Color.blue(c1) + (Color.blue(c2) - Color.blue(c1)) * t).toInt()
    return Color.argb(a, r, g, b)
}

fun withAlpha(color: Int, alpha: Float): Int {
    return Color.argb(
        (alpha.coerceIn(0f, 1f) * 255f).toInt(),
        Color.red(color),
        Color.green(color),
        Color.blue(color)
    )
}
