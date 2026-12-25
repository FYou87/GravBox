package dev.liquidglass.core

import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * Analytic damped harmonic oscillator ported directly from Liquid Glass UI (`physics.ts` / `engine.ts`).
 *
 * `omega` controls angular frequency (speed), `zeta` controls damping ratio:
 * - `zeta < 1`: underdamped (bouncy overshoot)
 * - `zeta == 1`: critically damped (fast settle, no overshoot)
 */
data class SpringParams(val omega: Float, val zeta: Float)

data class SpringState(var x: Float = 0f, var v: Float = 0f) {
    fun snap(value: Float) {
        x = value
        v = 0f
    }

    /**
     * Advances this spring toward [target] by [dt] seconds (clamped for stability).
     * Returns `true` if still moving (caller should schedule another frame).
     */
    fun step(target: Float, params: SpringParams, dt: Float, reducedMotion: Boolean = false): Boolean {
        if (reducedMotion) {
            x = target
            v = 0f
            return false
        }
        val clampedDt = dt.coerceIn(0f, 1f / 30f)
        if (clampedDt <= 0f) {
            return !isSettled(target)
        }
        val omega = params.omega
        val zeta = params.zeta
        val d = x - target
        if (zeta > 0.9995f) {
            val b = v + omega * d
            val e = exp((-omega * clampedDt).toDouble()).toFloat()
            x = target + (d + b * clampedDt) * e
            v = (v - omega * b * clampedDt) * e
        } else {
            val wd = (omega * sqrt((1f - zeta * zeta).toDouble())).toFloat()
            val b = (v + zeta * omega * d) / wd
            val e = exp((-zeta * omega * clampedDt).toDouble()).toFloat()
            val cosW = cos((wd * clampedDt).toDouble()).toFloat()
            val sinW = sin((wd * clampedDt).toDouble()).toFloat()
            val nx = (d * cosW + b * sinW) * e
            x = target + nx
            v = e * wd * (b * cosW - d * sinW) - zeta * omega * nx
        }
        if (isSettled(target)) {
            x = target
            v = 0f
            return false
        }
        return true
    }

    fun isSettled(target: Float): Boolean {
        val scale = maxOf(1f, abs(target))
        return abs(x - target) < 5e-4f * scale && abs(v) < 0.005f * scale
    }
}

enum class GlassTempo {
    DEFAULT,
    QUICK
}

object GlassSprings {
    val PRESS = SpringParams(omega = 16f, zeta = 0.6f)
    val HOVER_X = SpringParams(omega = 17f, zeta = 0.42f)
    val HOVER_Y = SpringParams(omega = 12f, zeta = 0.34f)
    val LIGHT_RISE = SpringParams(omega = 26.18f, zeta = 0.80f) // 2*pi / 0.24s, 1 - 0.20 bounce
    val LIGHT_FADE = SpringParams(omega = 14.96f, zeta = 1.0f)  // 2*pi / 0.42s, critically damped
    val DROPLET_OUT = SpringParams(omega = 5f, zeta = 0.72f)
    val DROPLET_IN = SpringParams(omega = 13f, zeta = 0.7f)
    val BUD_BODY = SpringParams(omega = 9f, zeta = 0.6f)
    val BUD_OUT = SpringParams(omega = 10.8f, zeta = 0.75f)
    val BUD_IN = SpringParams(omega = 31.46f, zeta = 1f)
    val SLIDE = SpringParams(omega = 14f, zeta = 0.75f)
    val DRAG = SpringParams(omega = 40f, zeta = 0.999f)
    val REEL_SETTLE = SpringParams(omega = 17.5f, zeta = 1.04f)
    val DIALOG_OPEN = SpringParams(omega = 16.5f, zeta = 0.72f)
    val DIALOG_CLOSE = SpringParams(omega = 22f, zeta = 0.96f)
    val ACCORDION = SpringParams(omega = 15f, zeta = 0.8f)
    val TAB_STRETCH = SpringParams(omega = 18f, zeta = 0.78f)
    val QUICK_POPUP_OPEN = SpringParams(omega = 24f, zeta = 0.76f)
    val QUICK_POPUP_CLOSE = SpringParams(omega = 28f, zeta = 0.98f)
}

object GlassLightSpec {
    const val STRENGTH_LIGHT = 0.3f
    const val STRENGTH_DARK = 0.16f
    const val PRESS = 1.0f
    const val SIZE_RATIO = 0.9f
    const val SIZE_MIN_DP = 36f
    const val SIZE_MAX_DP = 180f
    const val RISE_SEC = 0.24f
    const val RISE_BOUNCE = 0.2f
    const val FADE_SEC = 0.42f
}

object GlassBudSpec {
    const val WAIT_SEC = 0.117f
    const val LEAD_SEC = 0.05f
    const val STAGGER_SEC = 0.02f
    const val FROM = 0.5f
    const val SEED = 0.35f
    const val GROWN = 0.55f
    const val GROWN_STEP = 0.05f
    const val OVERSHOOT = 0.06f
    const val SOFTNESS = 0.26f
}

object GlassCohesionSpec {
    const val REACH = 1.2f
    const val REACH_MIN_DP = 2f
    const val REACH_MAX_DP = 6f
    const val LIGHT_BLEED = 0.07f
}

object GlassMath {
    fun clamp(v: Float, lo: Float, hi: Float): Float = v.coerceIn(lo, hi)

    fun lerp(a: Float, b: Float, t: Float): Float = a + (b - a) * t

    fun smoothstep(edge0: Float, edge1: Float, x: Float): Float {
        if (edge0 == edge1) return if (x < edge0) 0f else 1f
        val t = ((x - edge0) / (edge1 - edge0)).coerceIn(0f, 1f)
        return t * t * (3f - 2f * t)
    }

    /** iOS-style rubber band resistance past an end (`limit` = max drag stretch). */
    fun rubberBand(offset: Float, dimension: Float, coeff: Float = 0.55f): Float {
        if (dimension <= 0f) return 0f
        val sign = if (offset < 0f) -1f else 1f
        val absOffset = abs(offset)
        val result = (1f - 1f / (absOffset * coeff / dimension + 1f)) * dimension
        return sign * result
    }

    /** Polynomial smooth minimum for metaball necks and merging droplets. */
    fun smin(a: Float, b: Float, k: Float): Float {
        if (k <= 0.0001f) return minOf(a, b)
        val h = clamp(0.5f + 0.5f * (b - a) / k, 0f, 1f)
        return lerp(b, a, h) - k * h * (1f - h)
    }

    /** Signed distance to a rounded rectangle centered at origin with half-size [hx],[hy] and corner [r]. */
    fun sdRoundedBox(px: Float, py: Float, hx: Float, hy: Float, r: Float): Float {
        val radius = r.coerceIn(0f, minOf(hx, hy))
        val qx = abs(px) - hx + radius
        val qy = abs(py) - hy + radius
        val outside = sqrt((maxOf(qx, 0f) * maxOf(qx, 0f) + maxOf(qy, 0f) * maxOf(qy, 0f)).toDouble()).toFloat()
        val inside = minOf(maxOf(qx, qy), 0f)
        return outside + inside - radius
    }
}
