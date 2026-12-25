package dev.liquidglass.components

import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.util.AttributeSet
import android.util.TypedValue
import android.view.Gravity
import android.widget.LinearLayout
import android.widget.TextView
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassIconType
import dev.liquidglass.core.dpPx
import dev.liquidglass.core.glassHapticClick
import dev.liquidglass.core.withAlpha

/**
 * `GlassSelect` (Stretch) — the option list and its trigger button behave as one liquid body:
 * a metaball neck stretches between them, thins, and snaps as options reveal in staggered order.
 */
class GlassSelect @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : GlassButton(context, attrs, defStyleAttr) {

    var options: List<String> = listOf("Standard (3–5 days)", "Express (1–2 days)", "Overnight Air", "Pickup")
        set(value) {
            field = value
            if (selectedIndex in value.indices) text = value[selectedIndex]
        }

    var placeholder: String = "Choose a speed"
        set(value) {
            field = value
            if (selectedIndex < 0) text = value
        }

    var selectedIndex: Int = -1
        set(value) {
            field = value
            text = if (value in options.indices) options[value] else placeholder
        }

    var onOptionSelected: ((index: Int, value: String) -> Unit)? = null

    private var activeOverlay: GlassPopupOverlay? = null

    init {
        text = placeholder
        icon = GlassIconType.CHEVRON_DOWN
        iconAtStart = false
        buttonSize = GlassButtonSize.MD
        onClick = { openDropdown() }
    }

    override fun onDetachedFromWindow() {
        activeOverlay?.dismissImmediate()
        activeOverlay = null
        super.onDetachedFromWindow()
    }

    private fun openDropdown() {
        if (activeOverlay != null) {
            activeOverlay?.dismiss()
            return
        }
        val p = GlassConfig.palette
        val list = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            val pad = dpPx(6f)
            setPadding(pad, pad, pad, pad)
        }
        val itemH = dpPx(42f)
        val totalH = itemH * options.size + dpPx(12f)
        val totalW = maxOf(width, dpPx(224f))

        val overlayHolder = arrayOfNulls<GlassPopupOverlay>(1)
        options.forEachIndexed { i, opt ->
            val selected = (i == selectedIndex)
            val tv = TextView(context).apply {
                text = if (selected) "✓   $opt" else opt
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 14.5f)
                typeface = if (selected) Typeface.DEFAULT_BOLD else Typeface.DEFAULT
                setTextColor(if (selected) p.accent else p.text)
                gravity = Gravity.CENTER_VERTICAL
                setPadding(dpPx(14f), 0, dpPx(14f), 0)
                if (selected) {
                    background = GradientDrawable().apply {
                        cornerRadius = dpPx(14f).toFloat()
                        setColor(withAlpha(if (p.isDark) Color.WHITE else Color.BLACK, if (p.isDark) 0.10f else 0.06f))
                    }
                }
                setOnClickListener {
                    glassHapticClick()
                    selectedIndex = i
                    onOptionSelected?.invoke(i, opt)
                    overlayHolder[0]?.dismiss()
                }
            }
            list.addView(tv, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, itemH))
        }

        val overlay = GlassPopupOverlay(
            context = context,
            anchorView = this,
            opening = GlassPopupOpening.STRETCH,
            panelWidthPx = totalW,
            panelHeightPx = totalH,
            contentView = list,
            onDismissed = { activeOverlay = null }
        )
        overlayHolder[0] = overlay
        activeOverlay = overlay
        overlay.show()
    }
}
