package dev.liquidglass.components

import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.util.AttributeSet
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.widget.LinearLayout
import android.widget.TextView
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassIconType
import dev.liquidglass.core.dpPx
import dev.liquidglass.core.glassHapticClick
import dev.liquidglass.core.withAlpha

/**
 * `GlassPopover` (Unfold) — trigger button unfolds/morphs right in place into an anchored
 * frosted glass surface (`glass-popover.tsx`), hiding its own label while open and spelling
 * the label back letter-by-letter when closed.
 */
class GlassPopover @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : GlassButton(context, attrs, defStyleAttr) {

    var popoverTitle: String = "Remind me"
    var popoverBody: String = "Get a gentle nudge when the next release ships."
    var popoverWidthDp: Float = 256f
    var popoverHeightDp: Float = 162f
    var contentBuilder: ((dismiss: () -> Unit) -> View)? = null

    private var activeOverlay: GlassPopupOverlay? = null

    init {
        text = "Remind me"
        icon = GlassIconType.BELL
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
        val holder = arrayOfNulls<GlassPopupOverlay>(1)
        val dismiss = { holder[0]?.dismiss(); Unit }
        val custom = contentBuilder?.invoke(dismiss)
        val view = custom ?: LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_VERTICAL
            val pad = dpPx(18f)
            setPadding(pad, dpPx(16f), pad, dpPx(16f))
            val p = GlassConfig.palette
            addView(TextView(context).apply {
                text = popoverTitle
                typeface = Typeface.DEFAULT_BOLD
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 15.5f)
                setTextColor(p.text)
            })
            addView(TextView(context).apply {
                text = popoverBody
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 13.5f)
                setTextColor(p.textMuted)
                setPadding(0, dpPx(4f), 0, dpPx(12f))
            })
            val actionPill = TextView(context).apply {
                text = "Got it"
                typeface = Typeface.DEFAULT_BOLD
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 13.5f)
                setTextColor(p.text)
                gravity = Gravity.CENTER
                background = GradientDrawable().apply {
                    cornerRadius = dpPx(20f).toFloat()
                    setColor(withAlpha(if (p.isDark) Color.WHITE else Color.BLACK, if (p.isDark) 0.14f else 0.08f))
                }
                setOnClickListener {
                    glassHapticClick()
                    dismiss()
                }
            }
            addView(actionPill, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dpPx(38f)))
        }
        val overlay = GlassPopupOverlay(
            context = context,
            anchorView = this,
            opening = GlassPopupOpening.MORPH,
            panelWidthPx = dpPx(popoverWidthDp),
            panelHeightPx = dpPx(popoverHeightDp),
            contentView = view,
            onDismissed = { activeOverlay = null }
        )
        holder[0] = overlay
        activeOverlay = overlay
        overlay.show()
    }
}
