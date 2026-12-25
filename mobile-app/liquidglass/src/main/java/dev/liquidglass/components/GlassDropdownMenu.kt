package dev.liquidglass.components

import android.content.Context
import android.graphics.Typeface
import android.util.AttributeSet
import android.util.TypedValue
import android.view.Gravity
import android.widget.LinearLayout
import android.widget.TextView
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassIconType
import dev.liquidglass.core.dpPx
import dev.liquidglass.core.glassHapticClick

data class GlassMenuItem(
    val title: String,
    val subtitle: String? = null,
    val destructive: Boolean = false,
    val onSelect: (() -> Unit)? = null
)

/**
 * `GlassDropdownMenu` (Open) — actions pour smoothly out of the button that opens them,
 * using the shared liquid stretch neck popup engine with staggered per-item reveal.
 */
class GlassDropdownMenu @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : GlassButton(context, attrs, defStyleAttr) {

    var items: List<GlassMenuItem> = listOf(
        GlassMenuItem("Duplicate"),
        GlassMenuItem("Share link"),
        GlassMenuItem("Archive"),
        GlassMenuItem("Delete", destructive = true)
    )

    private var activeOverlay: GlassPopupOverlay? = null

    init {
        text = "Options"
        icon = GlassIconType.CHEVRON_DOWN
        iconAtStart = false
        onClick = { toggle() }
    }

    override fun onDetachedFromWindow() {
        activeOverlay?.dismissImmediate()
        activeOverlay = null
        super.onDetachedFromWindow()
    }

    fun toggle() {
        if (activeOverlay != null) {
            activeOverlay?.dismiss()
            return
        }
        val p = GlassConfig.palette
        val box = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            val pad = dpPx(6f)
            setPadding(pad, pad, pad, pad)
        }
        val rowH = dpPx(42f)
        val holder = arrayOfNulls<GlassPopupOverlay>(1)
        items.forEach { item ->
            val tv = TextView(context).apply {
                text = item.title
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 14.5f)
                typeface = if (item.destructive) Typeface.DEFAULT_BOLD else Typeface.DEFAULT
                setTextColor(if (item.destructive) p.danger else p.text)
                gravity = Gravity.CENTER_VERTICAL
                setPadding(dpPx(14f), 0, dpPx(14f), 0)
                setOnClickListener {
                    glassHapticClick()
                    item.onSelect?.invoke()
                    holder[0]?.dismiss()
                }
            }
            box.addView(tv, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, rowH))
        }
        val overlay = GlassPopupOverlay(
            context = context,
            anchorView = this,
            opening = GlassPopupOpening.STRETCH,
            panelWidthPx = dpPx(196f),
            panelHeightPx = rowH * items.size + dpPx(12f),
            contentView = box,
            onDismissed = { activeOverlay = null }
        )
        holder[0] = overlay
        activeOverlay = overlay
        overlay.show()
    }
}
