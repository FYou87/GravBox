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

/**
 * `GlassMenu` (Grow) — the button's glass grows continuously into a full contextual menu,
 * automatically choosing above or below depending on available screen space (`glass-menu.tsx`).
 */
class GlassMenu @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : GlassButton(context, attrs, defStyleAttr) {

    var items: List<GlassMenuItem> = listOf(
        GlassMenuItem("Copy link", "⌘C"),
        GlassMenuItem("Save preset", "⌘S"),
        GlassMenuItem("Export tokens", "JSON"),
        GlassMenuItem("Reset defaults", destructive = true)
    )

    private var activeOverlay: GlassPopupOverlay? = null

    init {
        text = "Menu"
        icon = GlassIconType.MORE
        iconAtStart = true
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
            val pad = dpPx(8f)
            setPadding(pad, pad, pad, pad)
        }
        val holder = arrayOfNulls<GlassPopupOverlay>(1)
        val rowH = dpPx(46f)
        items.forEach { item ->
            val row = LinearLayout(context).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(dpPx(14f), 0, dpPx(14f), 0)
                addView(TextView(context).apply {
                    text = item.title
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 14.5f)
                    typeface = if (item.destructive) Typeface.DEFAULT_BOLD else Typeface.DEFAULT
                    setTextColor(if (item.destructive) p.danger else p.text)
                }, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
                if (item.subtitle != null) {
                    addView(TextView(context).apply {
                        text = item.subtitle
                        setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
                        setTextColor(p.textMuted)
                    })
                }
                setOnClickListener {
                    glassHapticClick()
                    item.onSelect?.invoke()
                    holder[0]?.dismiss()
                }
            }
            box.addView(row, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, rowH))
        }
        val overlay = GlassPopupOverlay(
            context = context,
            anchorView = this,
            opening = GlassPopupOpening.GROW,
            panelWidthPx = dpPx(236f),
            panelHeightPx = rowH * items.size + dpPx(16f),
            contentView = box,
            onDismissed = { activeOverlay = null }
        )
        holder[0] = overlay
        activeOverlay = overlay
        overlay.show()
    }
}
