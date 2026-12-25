package dev.liquidglass.components

import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.util.TypedValue
import android.view.Gravity
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import android.window.OnBackInvokedCallback
import android.window.OnBackInvokedDispatcher
import dev.liquidglass.core.GlassBackdropLayout
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassDrawParams
import dev.liquidglass.core.GlassOptics
import dev.liquidglass.core.GlassRenderer
import dev.liquidglass.core.GlassSurface
import dev.liquidglass.core.SpringParams
import dev.liquidglass.core.SpringState
import dev.liquidglass.core.dp
import dev.liquidglass.core.dpPx
import dev.liquidglass.core.glassHapticClick
import dev.liquidglass.core.withAlpha
import java.lang.ref.WeakReference

/**
 * `GlassDialog` (Rise) — matches `glass-dialog.tsx`:
 * - Apple HIG Alert layout: `38dp` concentric pane corners, `dim = 0.30` page scrim, `17sp` semibold
 *   title, `15sp` description, and two equal-width (`48dp` tall, `10dp` gap) capsule buttons (`Cancel`
 *   quiet `bg-current/10`, `Save` solid `#0088FF` / `#0091FF`).
 * - Rises from `92%` scale about its own center (`ω=16, ζ=0.6`, zero Y shift so backdrop refraction
 *   stays aligned!) and sinks fast (`97%`) on dismiss.
 * - Full Android Back / predictive-back (`OnBackInvokedCallback`) and Escape key support.
 */
object GlassDialog {

    fun show(
        activity: Activity,
        title: String,
        description: String,
        confirmText: String = "Save",
        cancelText: String = "Cancel",
        customContent: View? = null,
        onConfirm: (() -> Unit)? = null,
        onCancel: (() -> Unit)? = null
    ): () -> Unit {
        val root = activity.findViewById<ViewGroup>(android.R.id.content)
        val overlay = GlassDialogOverlay(
            context = activity,
            title = title,
            description = description,
            confirmText = confirmText,
            cancelText = cancelText,
            customContent = customContent,
            onConfirm = onConfirm,
            onCancel = onCancel
        )
        root.addView(overlay, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        overlay.open(activity)
        return { overlay.dismiss(cancelled = false) }
    }
}

internal class GlassDialogOverlay(
    context: Context,
    title: String,
    description: String,
    confirmText: String,
    cancelText: String,
    customContent: View?,
    private val onConfirm: (() -> Unit)?,
    private val onCancel: (() -> Unit)?
) : FrameLayout(context) {

    private val renderer = GlassRenderer()
    private val scrimPaint = Paint()
    private val dialogOptics = GlassOptics.FROSTED.copy(
        bevelDp = 16f,
        refractionDp = 6f,
        frostAmount = 0.94f
    )
    private var cachedBackdrop: WeakReference<GlassBackdropLayout>? = null
    private var backdropResolved = false
    private val paneContainer: LinearLayout
    private val openSpring = SpringState(0f, 0f)
    private val openParams = SpringParams(omega = 16f, zeta = 0.60f)
    private val closeParams = SpringParams(omega = 26f, zeta = 1.0f)

    private var target = 1f
    private var closing = false
    private var removed = false
    private var animating = false
    private var lastFrameNs = 0L
    private var previousFocusRef: WeakReference<View>? = null
    private var backCallback: Any? = null
    private var backRegistered = false

    private val themeListener: () -> Unit = { invalidate() }

    init {
        setWillNotDraw(false)
        clipChildren = false
        isFocusable = true
        isFocusableInTouchMode = true
        descendantFocusability = FOCUS_AFTER_DESCENDANTS
        val p = GlassConfig.palette

        paneContainer = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dpPx(22f), dpPx(23f), dpPx(22f), dpPx(15f))
            alpha = 0f

            addView(TextView(context).apply {
                text = title
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 17.5f)
                typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                setTextColor(p.text)
                setPadding(dpPx(2f), 0, dpPx(2f), 0)
            })
            if (description.isNotEmpty()) {
                addView(TextView(context).apply {
                    text = description
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
                    setLineSpacing(dp(2f), 1f)
                    setTextColor(withAlpha(p.text, 0.72f))
                    setPadding(dpPx(2f), dpPx(6f), dpPx(2f), dpPx(16f))
                })
            }
            if (customContent != null) {
                addView(
                    customContent,
                    LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                        bottomMargin = dpPx(14f)
                    }
                )
            }

            // Apple HIG equal-width 48dp capsule buttons (`14dp` outer inset + `24dp` radius = `38dp` concentric pane corners!)
            val footer = LinearLayout(context).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
            }
            val cancelBtn = buildCapsuleAction(
                label = cancelText,
                solid = false,
                isDark = p.isDark,
                textColor = p.text
            ) {
                dismiss(cancelled = true)
            }
            val confirmBtn = buildCapsuleAction(
                label = confirmText,
                solid = true,
                isDark = p.isDark,
                textColor = Color.WHITE
            ) {
                onConfirm?.invoke()
                dismiss(cancelled = false)
            }
            footer.addView(
                cancelBtn,
                LinearLayout.LayoutParams(0, dpPx(48f), 1f).apply {
                    rightMargin = dpPx(10f)
                }
            )
            footer.addView(
                confirmBtn,
                LinearLayout.LayoutParams(0, dpPx(48f), 1f)
            )
            addView(
                footer,
                LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                    leftMargin = -dpPx(6f)
                    rightMargin = -dpPx(6f)
                }
            )
        }

        val paneW = minOf((resources.displayMetrics.widthPixels - dpPx(32f)), dpPx(372f))
        addView(paneContainer, LayoutParams(paneW, LayoutParams.WRAP_CONTENT, Gravity.CENTER))
    }

    private fun buildCapsuleAction(
        label: String,
        solid: Boolean,
        isDark: Boolean,
        textColor: Int,
        onTap: () -> Unit
    ): TextView {
        val bgCol = if (solid) {
            Color.parseColor(if (isDark) "#0091FF" else "#0088FF")
        } else {
            withAlpha(if (isDark) Color.WHITE else Color.BLACK, if (isDark) 0.12f else 0.08f)
        }
        return TextView(context).apply {
            text = label
            gravity = Gravity.CENTER
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
            setTextColor(textColor)
            background = GradientDrawable().apply {
                cornerRadius = dp(999f)
                setColor(bgCol)
            }
            isClickable = true
            isFocusable = true
            setOnTouchListener { v, ev ->
                when (ev.actionMasked) {
                    MotionEvent.ACTION_DOWN -> v.animate().scaleX(0.97f).scaleY(0.97f).setDuration(90).start()
                    MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> v.animate().scaleX(1f).scaleY(1f).setDuration(130).start()
                }
                false
            }
            setOnClickListener {
                glassHapticClick()
                onTap()
            }
        }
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
                ?: (parent as? ViewGroup)?.let { findBackdrop(it) }
            if (found != null) cachedBackdrop = WeakReference(found)
            return found
        }
        return null
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        GlassConfig.addThemeListener(themeListener)
        val found = GlassBackdropLayout.findNearest(this)
            ?: (parent as? ViewGroup)?.let { findBackdrop(it) }
        cachedBackdrop = found?.let { WeakReference(it) }
        backdropResolved = found != null
    }

    override fun onDetachedFromWindow() {
        GlassConfig.removeThemeListener(themeListener)
        removeCallbacks(tick)
        cachedBackdrop = null
        backdropResolved = false
        unregisterBackCallback()
        animating = false
        lastFrameNs = 0L
        super.onDetachedFromWindow()
    }

    fun open(activity: Activity) {
        previousFocusRef = WeakReference(activity.currentFocus)
        registerBackCallback(activity)
        requestFocus()
        target = 1f
        closing = false
        scheduleTick()
    }

    fun dismiss(cancelled: Boolean = false) {
        if (closing || removed) return
        if (cancelled) onCancel?.invoke()
        closing = true
        target = 0f
        unregisterBackCallback()
        scheduleTick()
    }

    private fun registerBackCallback(activity: Activity) {
        if (backRegistered) return
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val cb = OnBackInvokedCallback { dismiss(cancelled = true) }
            activity.onBackInvokedDispatcher.registerOnBackInvokedCallback(
                OnBackInvokedDispatcher.PRIORITY_OVERLAY,
                cb
            )
            backCallback = cb
            backRegistered = true
        }
    }

    private fun unregisterBackCallback() {
        if (!backRegistered) return
        backRegistered = false
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val cb = backCallback as? OnBackInvokedCallback
            val act = findActivity(context)
            if (cb != null && act != null) {
                try {
                    act.onBackInvokedDispatcher.unregisterOnBackInvokedCallback(cb)
                } catch (_: Throwable) {
                }
            }
        }
        backCallback = null
    }

    private fun findActivity(ctx: Context?): Activity? {
        var cur = ctx
        while (cur is ContextWrapper) {
            if (cur is Activity) return cur
            cur = cur.baseContext
        }
        return null
    }

    override fun dispatchKeyEventPreIme(event: KeyEvent): Boolean {
        if (event.keyCode == KeyEvent.KEYCODE_BACK || event.keyCode == KeyEvent.KEYCODE_ESCAPE) {
            if (event.action == KeyEvent.ACTION_UP && !closing) {
                dismiss(cancelled = true)
            }
            return true
        }
        return super.dispatchKeyEventPreIme(event)
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        if (event.keyCode == KeyEvent.KEYCODE_BACK || event.keyCode == KeyEvent.KEYCODE_ESCAPE) {
            if (event.action == KeyEvent.ACTION_UP && !closing) {
                dismiss(cancelled = true)
            }
            return true
        }
        return super.dispatchKeyEvent(event)
    }

    private fun scheduleTick() {
        if (!animating) {
            animating = true
            lastFrameNs = 0L
            postOnAnimation(tick)
        }
    }

    private val tick = object : Runnable {
        override fun run() {
            if (!animating || !isAttachedToWindow) {
                animating = false
                lastFrameNs = 0L
                return
            }
            val now = System.nanoTime()
            val dt = if (lastFrameNs == 0L) 1f / 60f else ((now - lastFrameNs) / 1e9f).coerceIn(0f, 1f / 30f)
            lastFrameNs = now
            val moving = openSpring.step(
                target,
                if (closing) closeParams else openParams,
                dt,
                GlassConfig.isReducedMotion()
            )
            val t = openSpring.x
            // Exact `glass-dialog.tsx:108`: center scale from `0.92` on open (`0.97` on close), zero Y translation!
            val scale = if (closing) (0.97f + 0.03f * t.coerceIn(0f, 1f)) else (0.92f + 0.08f * t)
            paneContainer.scaleX = scale
            paneContainer.scaleY = scale
            paneContainer.alpha = if (closing) t.coerceIn(0f, 1f) else (t / 0.45f).coerceIn(0f, 1f)
            invalidate()
            if (moving) postOnAnimation(this) else {
                animating = false
                if (closing && !removed) {
                    removed = true
                    (parent as? ViewGroup)?.removeView(this@GlassDialogOverlay)
                    previousFocusRef?.get()?.takeIf { it.isAttachedToWindow }?.requestFocus()
                }
            }
        }
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (event.actionMasked == MotionEvent.ACTION_DOWN) {
            val x = event.x
            val y = event.y
            if (x < paneContainer.left || x > paneContainer.right || y < paneContainer.top || y > paneContainer.bottom) {
                dismiss(cancelled = true)
            }
        }
        return true
    }

    override fun onDraw(canvas: Canvas) {
        val t = openSpring.x.coerceIn(0f, 1.12f)
        val tc = t.coerceIn(0f, 1f)
        val p = GlassConfig.palette
        val d = resources.displayMetrics.density

        // Exact `DIM = 0.30` page scrim (`glass-dialog.tsx:96`)
        scrimPaint.color = Color.argb((77f * tc).toInt().coerceIn(0, 120), 0, 0, 0)
        canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), scrimPaint)

        if (paneContainer.width > 0 && paneContainer.height > 0 && tc > 0.02f) {
            val scale = if (closing) (0.97f + 0.03f * tc) else (0.92f + 0.08f * t)
            val cx = (paneContainer.left + paneContainer.right) * 0.5f
            val cy = (paneContainer.top + paneContainer.bottom) * 0.5f
            val pair = resolveBackdrop()?.getBackdropPairFor(this)

            renderer.drawLens(
                canvas,
                GlassDrawParams(
                    viewWidth = width.toFloat(),
                    viewHeight = height.toFloat(),
                    centerX = cx,
                    centerY = cy,
                    halfW = paneContainer.width * 0.5f,
                    halfH = paneContainer.height * 0.5f,
                    stretchX = scale,
                    stretchY = scale,
                    cornerRadius = dp(38f),
                    density = d,
                    surface = GlassSurface.FROSTED,
                    optics = dialogOptics,
                    palette = p,
                    shadowOffset = 14f,
                    shadowSoft = 26f,
                    shadowOpacity = (if (p.isDark) 0.26f else 0.16f) * tc
                ),
                pair
            )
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
