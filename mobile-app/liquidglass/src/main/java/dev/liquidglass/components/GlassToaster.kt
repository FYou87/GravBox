package dev.liquidglass.components

import android.app.Activity
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Handler
import android.os.Looper
import android.util.TypedValue
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import dev.liquidglass.core.GlassBackdropLayout
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassDrawParams
import dev.liquidglass.core.GlassIconType
import dev.liquidglass.core.GlassIcons
import dev.liquidglass.core.GlassOptics
import dev.liquidglass.core.GlassRenderer
import dev.liquidglass.core.GlassSurface
import dev.liquidglass.core.dp
import dev.liquidglass.core.dpPx
import dev.liquidglass.core.glassHapticClick
import dev.liquidglass.core.withAlpha
import java.lang.ref.WeakReference
import java.util.WeakHashMap
import kotlin.math.abs

data class GlassToastItem(
    val id: Long,
    val title: String,
    val description: String = "",
    val actionLabel: String? = null,
    val onAction: (() -> Unit)? = null,
    val icon: GlassIconType = GlassIconType.BELL
)

/**
 * `GlassToaster` (Arrive) — matches `glass-toast.tsx`:
 * - Stores `WeakReference<Activity>` (zero `WeakHashMap` Activity leak!) and removes its overlay when empty.
 * - Samples live `GlassBackdropLayout` backdrop (`tint = 0.6, blur = 10.25dp`) for real frosted glass toasts.
 * - Respects `WindowInsetsCompat.Type.systemBars().top` so the stack never collides with the status bar.
 * - Collapsed pile hides inner text on background cards (`idx > 0`) so text never bleeds through the front toast!
 * - Tapping a pile unfolds the full list under glass `"Show less"` & `"Clear"` buttons; swipe horizontally to dismiss.
 */
class GlassToaster private constructor(activity: Activity) {

    private val activityRef = WeakReference(activity)
    private val items = mutableListOf<GlassToastItem>()
    private val mainHandler = Handler(Looper.getMainLooper())
    private val dismissTokens = HashMap<Long, Runnable>()
    private var nextId = 1L
    private var overlay: GlassToastOverlay? = null

    fun show(
        title: String,
        description: String = "",
        actionLabel: String? = null,
        onAction: (() -> Unit)? = null,
        icon: GlassIconType = GlassIconType.BELL,
        durationMs: Long = 5000L
    ) {
        val ov = ensureOverlay() ?: return
        val item = GlassToastItem(nextId++, title, description, actionLabel, onAction, icon)
        items.add(0, item)
        ov.sync(items, triggerLean = true)
        if (durationMs > 0L) {
            val r = Runnable { dismiss(item.id) }
            dismissTokens[item.id] = r
            mainHandler.postDelayed(r, durationMs)
        }
    }

    fun dismiss(id: Long) {
        dismissTokens.remove(id)?.let { mainHandler.removeCallbacks(it) }
        if (items.removeAll { it.id == id }) {
            overlay?.sync(items, triggerLean = false)
            cleanupIfEmpty()
        }
    }

    fun clear() {
        dismissTokens.values.forEach { mainHandler.removeCallbacks(it) }
        dismissTokens.clear()
        items.clear()
        overlay?.sync(items, triggerLean = false)
        cleanupIfEmpty()
    }

    private fun cleanupIfEmpty() {
        if (items.isEmpty()) {
            val ov = overlay
            overlay = null
            (ov?.parent as? ViewGroup)?.removeView(ov)
        }
    }

    private fun ensureOverlay(): GlassToastOverlay? {
        val act = activityRef.get() ?: return null
        if (act.isFinishing || act.isDestroyed) return null
        val existing = overlay
        if (existing != null && existing.isAttachedToWindow) return existing
        val root = act.findViewById<ViewGroup>(android.R.id.content) ?: return null
        val created = GlassToastOverlay(act, ::dismiss, ::clear)
        root.addView(created, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        overlay = created
        return created
    }

    companion object {
        private val registry = WeakHashMap<Activity, GlassToaster>()
        fun of(activity: Activity): GlassToaster = registry.getOrPut(activity) { GlassToaster(activity) }
    }
}

private class GlassToastOverlay(
    context: Context,
    private val onDismissItem: (Long) -> Unit,
    private val onClearAll: () -> Unit
) : FrameLayout(context) {

    private val headerBar: LinearLayout
    private val cards = mutableListOf<ToastCardView>()
    private var expanded = false
    private var currentItems = emptyList<GlassToastItem>()
    private var topSystemInsetPx = 0

    init {
        clipChildren = false
        clipToPadding = false
        headerBar = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.END or Gravity.CENTER_VERTICAL
            visibility = View.GONE
            addView(GlassButton(context).apply {
                text = "Show less"
                buttonSize = GlassButtonSize.XS
                pull = false
                onClick = {
                    expanded = false
                    layoutCards()
                }
            }, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                rightMargin = dpPx(6f)
            })
            addView(GlassButton(context).apply {
                text = "Clear"
                buttonSize = GlassButtonSize.XS
                pull = false
                onClick = {
                    expanded = false
                    onClearAll()
                }
            })
        }
        val lp = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT, Gravity.TOP or Gravity.CENTER_HORIZONTAL).apply {
            topMargin = dpPx(48f)
            leftMargin = dpPx(16f)
            rightMargin = dpPx(16f)
        }
        addView(headerBar, lp)

        ViewCompat.setOnApplyWindowInsetsListener(this) { _, insets ->
            topSystemInsetPx = insets.getInsets(WindowInsetsCompat.Type.systemBars()).top
            (headerBar.layoutParams as? LayoutParams)?.let { hlp ->
                hlp.topMargin = topBarOffsetPx()
                headerBar.layoutParams = hlp
            }
            if (cards.isNotEmpty()) layoutCards(animate = false)
            insets
        }
    }

    private fun topBarOffsetPx(): Int {
        val liveTop = ViewCompat.getRootWindowInsets(this)
            ?.getInsets(WindowInsetsCompat.Type.systemBars())?.top ?: topSystemInsetPx
        return maxOf(liveTop + dpPx(10f), dpPx(44f))
    }

    fun sync(items: List<GlassToastItem>, triggerLean: Boolean) {
        currentItems = items.toList()
        if (items.isEmpty()) {
            expanded = false
            cards.forEach { removeView(it) }
            cards.clear()
            headerBar.visibility = View.GONE
            return
        }
        if (items.size < 2) expanded = false

        if (triggerLean && !GlassConfig.isReducedMotion()) {
            val root = parent as? ViewGroup
            val host = root?.getChildAt(0)
            if (host != null && host !== this) {
                host.animate().scaleX(0.988f).scaleY(0.988f).translationY(dp(3f)).setDuration(130)
                    .withEndAction {
                        host.animate().scaleX(1f).scaleY(1f).translationY(0f).setDuration(340).start()
                    }.start()
            }
        }

        cards.forEach { removeView(it) }
        cards.clear()
        val visible = items.take(if (expanded) 5 else 3)
        visible.forEachIndexed { idx, item ->
            val card = ToastCardView(
                context = context,
                item = item,
                onTapPile = {
                    if (currentItems.size > 1 && !expanded) {
                        expanded = true
                        sync(currentItems, triggerLean = false)
                    }
                },
                onDismiss = { onDismissItem(item.id) }
            )
            val lp = LayoutParams(LayoutParams.MATCH_PARENT, dpPx(76f), Gravity.TOP or Gravity.CENTER_HORIZONTAL).apply {
                leftMargin = dpPx(14f)
                rightMargin = dpPx(14f)
            }
            addView(card, lp)
            cards.add(card)
            card.z = (visible.size - idx).toFloat() * 4f
        }
        layoutCards(animate = true)
    }

    private fun layoutCards(animate: Boolean = true) {
        val showHead = expanded && currentItems.size > 1
        headerBar.visibility = if (showHead) View.VISIBLE else View.GONE
        val topBase = topBarOffsetPx().toFloat()
        (headerBar.layoutParams as? LayoutParams)?.let { hlp ->
            hlp.topMargin = topBase.toInt()
            headerBar.layoutParams = hlp
        }
        val cardsBaseY = if (showHead) topBase + dp(46f) else topBase
        cards.forEachIndexed { idx, card ->
            val targetY = if (expanded) cardsBaseY + idx * dp(82f) else cardsBaseY + idx * dp(10f)
            val targetScale = if (expanded) 1f else (1f - idx * 0.05f).coerceAtLeast(0.85f)
            // Exact `glass-toast.tsx:517`: toasts behind the front toast hide their content in a collapsed pile!
            card.setContentVisible(expanded || idx == 0)
            if (animate && !GlassConfig.isReducedMotion()) {
                if (idx == 0 && card.translationY == 0f) {
                    card.translationY = targetY - dp(14f)
                    card.scaleX = 0.88f
                    card.scaleY = 0.88f
                }
                card.animate()
                    .translationY(targetY)
                    .scaleX(targetScale)
                    .scaleY(targetScale)
                    .alpha(1f)
                    .setDuration(240)
                    .start()
            } else {
                card.translationY = targetY
                card.scaleX = targetScale
                card.scaleY = targetScale
                card.alpha = 1f
            }
        }
    }
}

private class ToastCardView(
    context: Context,
    private val item: GlassToastItem,
    private val onTapPile: () -> Unit,
    private val onDismiss: () -> Unit
) : FrameLayout(context) {

    private val renderer = GlassRenderer()
    private val toastOptics = GlassOptics.FROSTED.copy(
        blurPx = 11f,
        frostAmount = 0.92f,
        refractionDp = 6f,
        dispersion = 0.12f
    )
    private var cachedBackdrop: WeakReference<GlassBackdropLayout>? = null
    private var backdropResolved = false
    private val contentRow: LinearLayout
    private var contentVisible = true
    private var downRawX = 0f
    private var draggingSwipe = false

    init {
        setWillNotDraw(false)
        clipChildren = false
        val p = GlassConfig.palette
        contentRow = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dpPx(18f), dpPx(10f), dpPx(16f), dpPx(10f))
        }
        val textCol = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dpPx(30f), 0, dpPx(10f), 0)
        }
        textCol.addView(TextView(context).apply {
            text = item.title
            typeface = Typeface.DEFAULT_BOLD
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14.5f)
            setTextColor(p.text)
            setSingleLine(true)
        })
        if (item.description.isNotEmpty()) {
            textCol.addView(TextView(context).apply {
                text = item.description
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
                setTextColor(p.textMuted)
                setSingleLine(true)
            })
        }
        contentRow.addView(textCol, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        if (item.actionLabel != null) {
            // Soft rounded action pill (`BUTTON bg-current/10` in `glass-toast.tsx:231,554`)
            val pill = TextView(context).apply {
                text = item.actionLabel
                typeface = Typeface.DEFAULT_BOLD
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
                setTextColor(p.text)
                gravity = Gravity.CENTER
                setPadding(dpPx(14f), 0, dpPx(14f), 0)
                background = GradientDrawable().apply {
                    cornerRadius = dp(999f)
                    setColor(withAlpha(if (p.isDark) Color.WHITE else Color.BLACK, if (p.isDark) 0.14f else 0.08f))
                }
                setOnClickListener {
                    glassHapticClick()
                    item.onAction?.invoke()
                    onDismiss()
                }
            }
            contentRow.addView(pill, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, dpPx(32f)))
        }
        addView(contentRow, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
    }

    fun setContentVisible(visible: Boolean) {
        contentVisible = visible
        contentRow.alpha = if (visible) 1f else 0f
        invalidate()
    }

    override fun onInterceptTouchEvent(ev: MotionEvent): Boolean {
        when (ev.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                downRawX = ev.rawX
                draggingSwipe = false
            }
            MotionEvent.ACTION_MOVE -> {
                if (abs(ev.rawX - downRawX) > dp(10f)) {
                    draggingSwipe = true
                    return true
                }
            }
        }
        return super.onInterceptTouchEvent(ev)
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                downRawX = event.rawX
                draggingSwipe = false
            }
            MotionEvent.ACTION_MOVE -> {
                val dx = event.rawX - downRawX
                if (abs(dx) > dp(8f)) draggingSwipe = true
                if (draggingSwipe) {
                    translationX = dx
                    alpha = (1f - abs(dx) / dp(240f)).coerceIn(0.2f, 1f)
                    invalidate()
                }
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                if (abs(translationX) > dp(88f)) {
                    animate().translationX(if (translationX > 0) dp(420f) else -dp(420f)).alpha(0f)
                        .setDuration(170).withEndAction(onDismiss).start()
                } else {
                    animate().translationX(0f).alpha(1f).setDuration(170).start()
                    if (!draggingSwipe && event.actionMasked == MotionEvent.ACTION_UP) {
                        onTapPile()
                    }
                }
                draggingSwipe = false
            }
        }
        return true
    }

    private fun resolveBackdrop(): GlassBackdropLayout? {
        val existing = cachedBackdrop?.get()
        if (existing != null) return existing
        if (cachedBackdrop != null) {
            cachedBackdrop = null
            backdropResolved = false
        }
        if (!backdropResolved && isAttachedToWindow) {
            backdropResolved = true
            val found = GlassBackdropLayout.findNearest(this)
                ?: (rootView as? ViewGroup)?.let { findBackdrop(it) }
            if (found != null) cachedBackdrop = WeakReference(found)
            return found
        }
        return null
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        val found = GlassBackdropLayout.findNearest(this)
            ?: (rootView as? ViewGroup)?.let { findBackdrop(it) }
        cachedBackdrop = found?.let { WeakReference(it) }
        backdropResolved = found != null
    }

    override fun onDetachedFromWindow() {
        cachedBackdrop = null
        backdropResolved = false
        super.onDetachedFromWindow()
    }

    override fun onDraw(canvas: Canvas) {
        val d = resources.displayMetrics.density
        val p = GlassConfig.palette
        val inset = dp(5f)
        val pair = resolveBackdrop()?.getBackdropPairFor(this)

        renderer.drawLens(
            canvas,
            GlassDrawParams(
                viewWidth = width.toFloat(),
                viewHeight = height.toFloat(),
                centerX = width * 0.5f,
                centerY = height * 0.5f,
                halfW = (width - inset * 2f) * 0.5f,
                halfH = (height - inset * 2f) * 0.5f,
                cornerRadius = dp(22f),
                density = d,
                surface = GlassSurface.FROSTED,
                optics = toastOptics,
                palette = p,
                shadowOffset = 7f,
                shadowSoft = 14f,
                shadowOpacity = if (p.isDark) 0.20f else 0.10f
            ),
            pair
        )
        if (contentVisible) {
            GlassIcons.draw(canvas, item.icon, dp(27f), height * 0.5f, dp(19f), p.accent, dp(1.9f))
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
