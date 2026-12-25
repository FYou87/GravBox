package dev.liquidglass.components

import android.content.Context
import android.graphics.Color
import android.util.AttributeSet
import dev.liquidglass.core.GlassMaterial
import dev.liquidglass.core.GlassSurface
import dev.liquidglass.core.GlassSurfaceView
import dev.liquidglass.core.dpPx

/**
 * `GlassCard` (Hold) — holds arbitrary Android child views on a frosted, clear, hybrid, or
 * liquid glass slab (`rounded-[28px]` per `glass-card.tsx`) whose rounded rim bends whatever
 * sits or scrolls behind it.
 */
class GlassCard @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : GlassSurfaceView(context, attrs, defStyleAttr) {

    init {
        cornerRadiusDp = 28f
        glassSurface = GlassSurface.FROSTED
        glassMaterial = GlassMaterial.CLEAR
        shadowOffsetDp = 8f
        shadowSoftDp = 12f
        shadowOpacity = 0.06f
        val p = dpPx(20f)
        setPadding(p, p, p, p)
    }

    fun setTint(color: Int, mix: Float = 0.25f) {
        glassTintColor = color
        glassTintMix = mix
        glassMaterial = if (mix >= 0.45f) GlassMaterial.TINTED else GlassMaterial.CLEAR
    }

    fun setClearGlass() {
        glassSurface = GlassSurface.CLEAR
        glassMaterial = GlassMaterial.CLEAR
        glassTintColor = Color.TRANSPARENT
        glassTintMix = 0f
    }
}
