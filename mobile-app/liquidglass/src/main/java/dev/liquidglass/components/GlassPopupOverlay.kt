package dev.liquidglass.components

import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Rect
import android.graphics.RectF
import android.os.Build
import android.view.Gravity
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.window.OnBackInvokedCallback
import android.window.OnBackInvokedDispatcher
import dev.liquidglass.core.GlassBackdropLayout
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassRenderer
import dev.liquidglass.core.GlassSprings
import dev.liquidglass.core.GlassSurface
import dev.liquidglass.core.SpringParams
import dev.liquidglass.core.SpringState
import dev.liquidglass.core.dp
import java.lang.ref.WeakReference
import kotlin.math.abs
import kotlin.math.sin

enum class GlassPopupOpening {
    /** Select / Dropdown: stretches a liquid neck between trigger and panel before snapping. */
    STRETCH,
    /** Popover: trigger smoothly unfolds into a compact panel right where it is. */
    MORPH,
    /** Menu: grows smoothly into a full menu toward whichever side has more room. */
    GROW
}

/**
 * Shared floating overlay container powering `GlassSelect`, `GlassDropdownMenu`,
 * `GlassPopover`, and `GlassMenu`. Attaches to the Activity content root, handles system
 * Back / predictive-back & Escape dismissal cleanly, and uses `METABALL_AGSL` for real
 * liquid neck stretching, morphing, and staggered option arrival (`glass-popup.tsx`).
 */
internal class GlassPopupOverlay(
    context: Context,
    private val anchorView: View,
    private val opening: GlassPopupOpening,
    private val panelWidthPx: Int,
    private val panelHeightPx: Int,
    private val contentView: View,
    private val onDismissed: (() -> Unit)? = null
) : FrameLayout(context) {

    private val renderer = GlassRenderer()
    private val progressSpring = SpringState(0f, 0f)
    private val edgeSpring = SpringState(0f, 0f)
    private val sizeSpring = SpringState(0f, 0f)
    private val growEdgeParams = SpringParams(omega = 24f, zeta = 0.78f)
    private val growSizeParams = SpringParams(omega = 20f, zeta = 0.84f)

    private var target = 1f
    private var closing = false
    private var dismissed = false
    private var animating = false
    private var lastFrameNs = 0L
    private var revealElapsedSec = 0f

    private val anchorRect = RectF()
    private val targetRect = RectF()
    private val hitRect = Rect()
    private val emptyDrop = floatArrayOf(0f, 0f, 0f, 0f)
    private val neckDrop = floatArrayOf(0f, 0f, 0f, 0f)
    private val anchorDrop = floatArrayOf(0f, 0f, 0f, 0f)
    private val locTmp = IntArray(2)
    private val rootLoc = IntArray(2)
    private var cachedBackdrop: WeakReference<GlassBackdropLayout>? = null
    private var backdropResolved = false

    private var openBelow = true
    private var previousFocusRef: WeakReference<View>? = null
    private var backCallback: Any? = null
    private var backRegistered = false

    private val themeListener: () -> Unit = { invalidate() }

    init {
        setWillNotDraw(false)
        clipChildren = false
        clipToPadding = false
        isFocusable = true
        isFocusableInTouchMode = true
        descendantFocusability = FOCUS_AFTER_DESCENDANTS
        contentView.alpha = 0f
        addView(contentView, LayoutParams(panelWidthPx, panelHeightPx))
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
            val found = GlassBackdropLayout.findNearest(anchorView)
                ?: GlassBackdropLayout.findNearest(this)
                ?: (parent as? ViewGroup)?.let { findBackdropInTree(it) }
            if (found != null) cachedBackdrop = WeakReference(found)
            return found
        }
        return null
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        GlassConfig.addThemeListener(themeListener)
        val found = GlassBackdropLayout.findNearest(anchorView)
            ?: GlassBackdropLayout.findNearest(this)
            ?: (parent as? ViewGroup)?.let { findBackdropInTree(it) }
        cachedBackdrop = found?.let { WeakReference(it) }
        backdropResolved = found != null
    }

    override fun onDetachedFromWindow() {
        GlassConfig.removeThemeListener(themeListener)
        removeCallbacks(tick)
        cachedBackdrop = null
        backdropResolved = false
        unregisterBackCallback()
        restoreAnchorState(triggerReveal = false)
        animating = false
        lastFrameNs = 0L
        super.onDetachedFromWindow()
    }

    fun show() {
        val activity = findActivity(anchorView.context)
        val root = activity?.findViewById<ViewGroup>(android.R.id.content) ?: (anchorView.rootView as? ViewGroup) ?: return
        previousFocusRef = WeakReference(activity?.currentFocus)
        root.addView(this, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        registerBackCallback(activity)
        requestFocus()
        post {
            if (dismissed) return@post
            computeRects(root)
            val lp = contentView.layoutParams as LayoutParams
            lp.leftMargin = targetRect.left.toInt()
            lp.topMargin = targetRect.top.toInt()
            lp.gravity = Gravity.TOP or Gravity.START
            contentView.layoutParams = lp
            target = 1f
            closing = false
            revealElapsedSec = 0f
            scheduleTick()
        }
    }

    fun dismiss() {
        if (closing || dismissed) return
        closing = true
        target = 0f
        unregisterBackCallback()
        scheduleTick()
    }

    fun dismissImmediate() {
        if (dismissed) return
        dismissed = true
        closing = true
        removeCallbacks(tick)
        animating = false
        lastFrameNs = 0L
        cachedBackdrop = null
        backdropResolved = false
        unregisterBackCallback()
        restoreAnchorState(triggerReveal = false)
        (parent as? ViewGroup)?.removeView(this)
        onDismissed?.invoke()
    }

    private fun restoreAnchorState(triggerReveal: Boolean) {
        anchorView.translationY = 0f
        if (opening == GlassPopupOpening.MORPH || opening == GlassPopupOpening.GROW) {
            anchorView.alpha = 1f
            if (triggerReveal && opening == GlassPopupOpening.MORPH) {
                (anchorView as? GlassButton)?.triggerTextReveal()
            }
        }
    }

    private fun registerBackCallback(activity: Activity?) {
        if (backRegistered || activity == null) return
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val cb = OnBackInvokedCallback { dismiss() }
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
            val activity = findActivity(anchorView.context)
            if (cb != null && activity != null) {
                try {
                    activity.onBackInvokedDispatcher.unregisterOnBackInvokedCallback(cb)
                } catch (_: Throwable) {
                }
            }
        }
        backCallback = null
    }

    override fun dispatchKeyEventPreIme(event: KeyEvent): Boolean {
        if (event.keyCode == KeyEvent.KEYCODE_BACK || event.keyCode == KeyEvent.KEYCODE_ESCAPE) {
            if (event.action == KeyEvent.ACTION_UP && !closing) {
                dismiss()
            }
            return true
        }
        return super.dispatchKeyEventPreIme(event)
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        if (event.keyCode == KeyEvent.KEYCODE_BACK || event.keyCode == KeyEvent.KEYCODE_ESCAPE) {
            if (event.action == KeyEvent.ACTION_UP && !closing) {
                dismiss()
            }
            return true
        }
        return super.dispatchKeyEvent(event)
    }

    private fun findActivity(ctx: Context?): Activity? {
        var cur = ctx
        while (cur is ContextWrapper) {
            if (cur is Activity) return cur
            cur = cur.baseContext
        }
        return null
    }

    private fun computeRects(root: ViewGroup) {
        root.getLocationInWindow(rootLoc)
        anchorView.getLocationInWindow(locTmp)
        val ax = (locTmp[0] - rootLoc[0]).toFloat()
        val ay = (locTmp[1] - rootLoc[1]).toFloat()
        anchorRect.set(ax, ay, ax + anchorView.width, ay + anchorView.height)

        val spaceBelow = root.height - anchorRect.bottom - dp(16f)
        val spaceAbove = anchorRect.top - dp(16f)
        openBelow = spaceBelow >= panelHeightPx || spaceBelow >= spaceAbove

        val gap = if (opening == GlassPopupOpening.STRETCH) dp(12f) else dp(8f)
        val left = (anchorRect.centerX() - panelWidthPx * 0.5f)
            .coerceIn(dp(14f), (root.width - panelWidthPx - dp(14f)).coerceAtLeast(dp(14f)))
        val top = when {
            opening == GlassPopupOpening.MORPH -> {
                (anchorRect.centerY() - panelHeightPx * 0.5f)
                    .coerceIn(dp(14f), (root.height - panelHeightPx - dp(14f)).coerceAtLeast(dp(14f)))
            }
            openBelow -> {
                (anchorRect.bottom + gap).coerceAtMost((root.height - panelHeightPx - dp(14f)).coerceAtLeast(dp(14f)))
            }
            else -> {
                (anchorRect.top - gap - panelHeightPx).coerceAtLeast(dp(14f))
            }
        }
        targetRect.set(left, top, left + panelWidthPx, top + panelHeightPx)
    }

    private fun scheduleTick() {
        if (!animating) {
            animating = true
            lastFrameNs = 0L
            postOnAnimation(tick)
        }
    }

    private fun applyStaggeredItemReveal(t: Float, dt: Float) {
        val vg = contentView as? ViewGroup ?: return
        if (opening != GlassPopupOpening.STRETCH) {
            for (i in 0 until vg.childCount) {
                val ch = vg.getChildAt(i)
                ch.alpha = 1f
                ch.translationY = 0f
            }
            return
        }
        if (!closing && t > 0.28f) {
            revealElapsedSec += dt
        }
        for (i in 0 until vg.childCount) {
            val ch = vg.getChildAt(i)
            if (closing) {
                ch.alpha = ((t - 0.55f) / 0.45f).coerceIn(0f, 1f)
                ch.translationY = 0f
            } else {
                val slot = minOf(i, 7)
                val prog = ((revealElapsedSec - slot * 0.028f) / 0.16f).coerceIn(0f, 1f)
                val ease = 1f - (1f - prog) * (1f - prog)
                ch.alpha = ease
                ch.translationY = (1f - ease) * dp(6f)
            }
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
            val rm = GlassConfig.isReducedMotion()
            val sp = if (closing) GlassSprings.QUICK_POPUP_CLOSE else GlassSprings.QUICK_POPUP_OPEN
            val m1 = progressSpring.step(target, sp, dt, rm)
            val m2 = edgeSpring.step(target, if (closing) sp else growEdgeParams, dt, rm)
            val m3 = sizeSpring.step(target, if (closing) sp else growSizeParams, dt, rm)

            val t = progressSpring.x.coerceIn(0f, 1.08f)
            val tc = t.coerceIn(0f, 1f)

            when (opening) {
                GlassPopupOpening.STRETCH -> {
                    val dir = if (openBelow) 1f else -1f
                    val sag = if (!closing && tc < 0.72f) sin(tc / 0.72f * Math.PI).toFloat() * dp(3.2f) else 0f
                    anchorView.translationY = dir * sag
                    contentView.alpha = ((tc - 0.25f) / 0.45f).coerceIn(0f, 1f)
                    contentView.scaleX = 0.94f + 0.06f * t.coerceIn(0f, 1.03f)
                    contentView.scaleY = 0.94f + 0.06f * t.coerceIn(0f, 1.03f)
                }
                GlassPopupOpening.MORPH -> {
                    // Trigger unfolds into the popover (`glass-popover.tsx`: trigger hides & spells back on close)
                    anchorView.alpha = (1f - tc * 3.0f).coerceIn(0f, 1f)
                    contentView.alpha = ((tc - 0.30f) / 0.55f).coerceIn(0f, 1f)
                    val s = 0.84f + 0.16f * t.coerceIn(0f, 1.04f)
                    contentView.scaleX = s
                    contentView.scaleY = s
                }
                GlassPopupOpening.GROW -> {
                    // Trigger's own glass grows into the menu (`glass-menu.tsx`)
                    anchorView.alpha = (1f - tc * 3.5f).coerceIn(0f, 1f)
                    contentView.alpha = ((tc - 0.28f) / 0.52f).coerceIn(0f, 1f)
                    val s = 0.92f + 0.08f * sizeSpring.x.coerceIn(0f, 1.04f)
                    contentView.scaleX = s
                    contentView.scaleY = s
                }
            }

            applyStaggeredItemReveal(tc, dt)
            val itemsStillRevealing = !closing && opening == GlassPopupOpening.STRETCH &&
                (contentView as? ViewGroup)?.let { revealElapsedSec < minOf(it.childCount, 7) * 0.028f + 0.18f } == true

            invalidate()
            if (m1 || m2 || m3 || itemsStillRevealing) {
                postOnAnimation(this)
            } else {
                animating = false
                if (closing && !dismissed) {
                    dismissed = true
                    restoreAnchorState(triggerReveal = true)
                    (parent as? ViewGroup)?.removeView(this@GlassPopupOverlay)
                    previousFocusRef?.get()?.takeIf { it.isAttachedToWindow }?.requestFocus()
                    onDismissed?.invoke()
                }
            }
        }
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (event.actionMasked == MotionEvent.ACTION_DOWN) {
            contentView.getHitRect(hitRect)
            if (!hitRect.contains(event.x.toInt(), event.y.toInt())) {
                dismiss()
                return true
            }
        }
        return true
    }

    override fun onDraw(canvas: Canvas) {
        if (width <= 0 || height <= 0 || targetRect.isEmpty) return
        val d = resources.displayMetrics.density
        val t = progressSpring.x.coerceIn(0f, 1.08f)
        val tc = t.coerceIn(0f, 1f)

        val eT = if (opening == GlassPopupOpening.GROW) edgeSpring.x.coerceIn(0f, 1.08f) else t
        val sT = if (opening == GlassPopupOpening.GROW) sizeSpring.x.coerceIn(0f, 1.08f) else t

        val curCx = anchorRect.centerX() + (targetRect.centerX() - anchorRect.centerX()) * eT
        val curCy = anchorRect.centerY() + (targetRect.centerY() - anchorRect.centerY()) * eT
        val curW = anchorRect.width() + (targetRect.width() - anchorRect.width()) * sT
        val curH = anchorRect.height() + (targetRect.height() - anchorRect.height()) * sT

        val hx = (curW * 0.5f).coerceAtLeast(dp(12f))
        val hy = (curH * 0.5f).coerceAtLeast(dp(12f))

        // Corner radius: stays pill-round during early morph/grow, then settles into 24dp card corners!
        val pillR = minOf(hx, hy)
        val cardR = dp(24f).coerceAtMost(pillR)
        val cornerBlend = ((tc - 0.45f) / 0.55f).coerceIn(0f, 1f)
        val bodyR = pillR + (cardR - pillR) * cornerBlend

        // Liquid stretching waist neck between anchor and popup during STRETCH (`tc < 0.74f`, thins & snaps!)
        if (opening == GlassPopupOpening.STRETCH && tc in 0.03f..0.74f) {
            val phase = (tc / 0.74f).coerceIn(0f, 1f)
            val neckStrength = sin(phase * Math.PI).toFloat()
            val curTop = curCy - hy
            val curBottom = curCy + hy
            val ny = if (openBelow) (anchorRect.bottom + curTop) * 0.5f else (anchorRect.top + curBottom) * 0.5f
            val spanHalfY = (if (openBelow) abs(curTop - anchorRect.bottom) else abs(anchorRect.top - curBottom)) * 0.55f + dp(8f)

            neckDrop[0] = anchorRect.centerX()
            neckDrop[1] = ny
            neckDrop[2] = (anchorRect.width() * 0.24f * (1f - phase * 0.72f)).coerceAtLeast(dp(4f)) * neckStrength
            neckDrop[3] = spanHalfY * neckStrength

            anchorDrop[0] = anchorRect.centerX()
            anchorDrop[1] = anchorRect.centerY() + anchorView.translationY
            anchorDrop[2] = anchorRect.width() * 0.36f * (1f - phase * 0.45f)
            anchorDrop[3] = anchorRect.height() * 0.36f * (1f - phase * 0.45f)
        } else {
            neckDrop[2] = 0f; neckDrop[3] = 0f
            anchorDrop[2] = 0f; anchorDrop[3] = 0f
        }

        val pair = resolveBackdrop()?.getBackdropPairFor(this)

        renderer.drawMetaball(
            canvas = canvas,
            viewW = width.toFloat(),
            viewH = height.toFloat(),
            bodyCx = curCx,
            bodyCy = curCy,
            bodyHx = hx,
            bodyHy = hy,
            bodyR = bodyR,
            drop1 = neckDrop,
            drop2 = anchorDrop,
            drop3 = emptyDrop,
            smoothPx = if (opening == GlassPopupOpening.STRETCH) dp(18f) else dp(6f),
            density = d,
            surface = GlassSurface.FROSTED,
            tintColor = Color.TRANSPARENT,
            tintMix = 0f,
            pointerX = curCx,
            pointerY = curCy,
            pointerStrength = 0f,
            pair = pair
        )
    }

    private fun findBackdropInTree(vg: ViewGroup): GlassBackdropLayout? {
        if (vg is GlassBackdropLayout) return vg
        for (i in 0 until vg.childCount) {
            val c = vg.getChildAt(i)
            if (c is GlassBackdropLayout) return c
            if (c is ViewGroup) {
                val found = findBackdropInTree(c)
                if (found != null) return found
            }
        }
        return null
    }
}
