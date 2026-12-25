package dev.liquidglass.components

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.text.Editable
import android.text.TextWatcher
import android.util.AttributeSet
import android.util.TypedValue
import android.view.Gravity
import android.view.MotionEvent
import android.widget.EditText
import android.widget.FrameLayout
import dev.liquidglass.core.GlassBackdropLayout
import dev.liquidglass.core.GlassBudSpec
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassIconType
import dev.liquidglass.core.GlassIcons
import dev.liquidglass.core.GlassRenderer
import dev.liquidglass.core.GlassSprings
import dev.liquidglass.core.GlassSurface
import dev.liquidglass.core.SpringState
import dev.liquidglass.core.dp
import dev.liquidglass.core.dpPx
import dev.liquidglass.core.glassHapticClick
import java.lang.ref.WeakReference

/**
 * `GlassSearch` (Find) — matches `glass-search.tsx`:
 * One liquid glass field whose layered droplets bud off in staggered formation (`GlassBudSpec`:
 * wait 117ms, lead 50ms, stagger 20ms) when idle/empty and melt back into the body when typing,
 * dynamically expanding the `EditText` across the full field width with zero dead right space!
 */
class GlassSearch @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : FrameLayout(context, attrs, defStyleAttr) {

    val editText: EditText = EditText(context).apply {
        background = null
        setSingleLine(true)
        includeFontPadding = false
        gravity = Gravity.CENTER_VERTICAL
        setPadding(0, 0, 0, 0)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 15.5f)
        hint = "Search glass…"
    }

    private var surfaceOverride: GlassSurface? = null
    var surface: GlassSurface
        get() = surfaceOverride ?: GlassConfig.defaultSurface
        set(value) {
            surfaceOverride = value
            invalidate()
        }

    var onQueryChanged: ((String) -> Unit)? = null
    var onActionDropletClicked: ((index: Int) -> Unit)? = null

    private val renderer = GlassRenderer()
    private val drop1 = floatArrayOf(0f, 0f, 0f, 0f)
    private val drop2 = floatArrayOf(0f, 0f, 0f, 0f)
    private val drop3 = floatArrayOf(0f, 0f, 0f, 0f)
    private val drops = arrayOf(drop1, drop2, drop3)
    private val dropProgs = FloatArray(3)
    private var cachedBackdrop: WeakReference<GlassBackdropLayout>? = null
    private var backdropResolved = false

    // 1 = droplets budded out, 0 = melted inside field
    private val bodySpring = SpringState(1f, 0f)
    private val d1Spring = SpringState(1f, 0f)
    private val d2Spring = SpringState(1f, 0f)
    private val clearSpring = SpringState(0f, 0f)

    private var budOut = true
    private var budStartNs = 0L
    private var animating = false
    private var lastFrameNs = 0L
    private var lastAppliedRightMargin = -1
    private val dropletIcons = listOf(GlassIconType.SPARKLE, GlassIconType.SLIDERS, GlassIconType.CLOSE)

    private val themeListener: () -> Unit = {
        applyColors()
        invalidate()
    }

    init {
        setWillNotDraw(false)
        clipChildren = false
        clipToPadding = false
        val inset = dpPx(8f)
        val lp = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT).apply {
            leftMargin = inset + dpPx(44f)
            rightMargin = inset + dpPx(116f)
            topMargin = inset
            bottomMargin = inset
        }
        addView(editText, lp)
        applyColors()

        editText.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
            override fun afterTextChanged(s: Editable?) {
                val q = s?.toString().orEmpty()
                setBudded(q.isEmpty())
                onQueryChanged?.invoke(q)
            }
        })
    }

    private fun applyColors() {
        val p = GlassConfig.palette
        editText.setTextColor(p.text)
        editText.setHintTextColor(p.textMuted)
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
            if (found != null) cachedBackdrop = WeakReference(found)
            return found
        }
        return null
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        GlassConfig.addThemeListener(themeListener)
        val found = GlassBackdropLayout.findNearest(this)
        cachedBackdrop = found?.let { WeakReference(it) }
        backdropResolved = found != null
        applyColors()
        syncEditTextBounds()
    }

    override fun onDetachedFromWindow() {
        GlassConfig.removeThemeListener(themeListener)
        removeCallbacks(tick)
        cachedBackdrop = null
        backdropResolved = false
        animating = false
        lastFrameNs = 0L
        super.onDetachedFromWindow()
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        syncEditTextBounds()
    }

    private fun syncEditTextBounds() {
        if (width <= 0 || height <= 0) return
        val inset = dp(8f)
        val fieldH = (height - inset * 2f).coerceAtLeast(dp(36f))
        val dropR = fieldH * 0.5f * 0.88f
        val gap = dp(8f)
        val slot = dropR * 2f + gap
        val b = bodySpring.x.coerceIn(0f, 1.06f)
        val c = clearSpring.x.coerceIn(0f, 1.06f)
        // Right space shrinks smoothly from 2 action droplets when idle to 1 clear droplet when typing!
        val rightOccupied = slot * 2f * b + (dropR * 2f + gap) * c * (1f - b.coerceIn(0f, 1f))
        val targetRightMargin = (inset + rightOccupied + dp(16f)).toInt()
        if (kotlin.math.abs(targetRightMargin - lastAppliedRightMargin) >= 2) {
            lastAppliedRightMargin = targetRightMargin
            val lp = editText.layoutParams as LayoutParams
            lp.rightMargin = targetRightMargin
            editText.layoutParams = lp
        }
    }

    fun setBudded(out: Boolean) {
        val hasQuery = editText.text?.isNotEmpty() == true
        if (budOut == out && (clearSpring.x > 0.5f) == hasQuery) return
        budOut = out
        budStartNs = System.nanoTime()
        if (!isAttachedToWindow || GlassConfig.isReducedMotion()) {
            val v = if (out) 1f else 0f
            bodySpring.snap(v)
            d1Spring.snap(v)
            d2Spring.snap(v)
            clearSpring.snap(if (hasQuery) 1f else 0f)
            syncEditTextBounds()
            invalidate()
            return
        }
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
            val elapsed = (now - budStartNs) / 1e9f
            val rm = GlassConfig.isReducedMotion()
            val sp = if (budOut) GlassSprings.BUD_OUT else GlassSprings.BUD_IN
            val hasQuery = editText.text?.isNotEmpty() == true

            val mBody = bodySpring.step(if (budOut) 1f else 0f, GlassSprings.BUD_BODY, dt, rm)
            val t1 = if (budOut && elapsed >= GlassBudSpec.WAIT_SEC) 1f else if (!budOut) 0f else d1Spring.x
            val t2 = if (budOut && elapsed >= GlassBudSpec.WAIT_SEC + GlassBudSpec.LEAD_SEC) 1f else if (!budOut) 0f else d2Spring.x

            val m1 = d1Spring.step(t1, sp, dt, rm)
            val m2 = d2Spring.step(t2, sp, dt, rm)
            val clearGoal = if (!budOut && hasQuery) 1f else 0f
            val mClear = clearSpring.step(
                clearGoal,
                if (clearGoal > clearSpring.x) GlassSprings.DROPLET_OUT else GlassSprings.DROPLET_IN,
                dt,
                rm
            )
            val waitingMore = budOut && elapsed < (GlassBudSpec.WAIT_SEC + GlassBudSpec.LEAD_SEC + 0.05f)
            syncEditTextBounds()
            invalidate()
            if (mBody || m1 || m2 || mClear || waitingMore) {
                postOnAnimation(this)
            } else {
                animating = false
                lastFrameNs = 0L
            }
        }
    }

    override fun onInterceptTouchEvent(ev: MotionEvent): Boolean {
        if (ev.actionMasked == MotionEvent.ACTION_DOWN) {
            for (i in drops.indices) {
                val dr = drops[i]
                if (dr[2] > dp(10f)) {
                    val dx = ev.x - dr[0]
                    val dy = ev.y - dr[1]
                    if (dx * dx + dy * dy <= (dr[2] * 1.35f) * (dr[2] * 1.35f)) return true
                }
            }
        }
        return super.onInterceptTouchEvent(ev)
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (event.actionMasked == MotionEvent.ACTION_UP) {
            for (i in drops.indices) {
                val dr = drops[i]
                if (dr[2] > dp(10f)) {
                    val dx = event.x - dr[0]
                    val dy = event.y - dr[1]
                    if (dx * dx + dy * dy <= (dr[2] * 1.35f) * (dr[2] * 1.35f)) {
                        glassHapticClick()
                        if (i == 2) {
                            editText.setText("")
                        } else {
                            onActionDropletClicked?.invoke(i)
                        }
                        return true
                    }
                }
            }
        }
        return super.onTouchEvent(event)
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        super.onMeasure(widthMeasureSpec, MeasureSpec.makeMeasureSpec(dp(64f).toInt(), MeasureSpec.EXACTLY))
    }

    override fun onDraw(canvas: Canvas) {
        if (width <= 0 || height <= 0) return
        val d = resources.displayMetrics.density
        val inset = dp(8f)
        val p = GlassConfig.palette
        val cy = height * 0.5f
        val fieldH = height - inset * 2f
        val r = fieldH * 0.5f
        val dropR = r * 0.88f
        val gap = dp(8f)
        val slot = dropR * 2f + gap

        val b = bodySpring.x.coerceIn(0f, 1.06f)
        val c = clearSpring.x.coerceIn(0f, 1.08f)
        val rightOccupied = slot * 2f * b + (dropR * 2f + gap) * c * (1f - b.coerceIn(0f, 1f))
        val bodyW = (width - inset * 2f - rightOccupied).coerceAtLeast(dp(120f))
        val bodyCx = inset + bodyW * 0.5f

        val p1 = d1Spring.x.coerceIn(0f, 1.08f)
        val p2 = d2Spring.x.coerceIn(0f, 1.08f)

        val anchorEnd = inset + bodyW
        drop1[0] = anchorEnd + gap * p1 + dropR * p1
        drop1[1] = cy
        drop1[2] = if (p1 > 0.02f) dropR * (GlassBudSpec.SEED + (1f - GlassBudSpec.SEED) * p1.coerceAtMost(1.04f)) else 0f
        drop1[3] = drop1[2]

        drop2[0] = anchorEnd + slot * p2 + gap * p2 + dropR * p2
        drop2[1] = cy
        drop2[2] = if (p2 > 0.02f) dropR * (GlassBudSpec.SEED + (1f - GlassBudSpec.SEED) * p2.coerceAtMost(1.04f)) else 0f
        drop2[3] = drop2[2]

        // Clear (`×`) droplet pinches off the right end when user types text!
        drop3[0] = anchorEnd + gap * c + dropR * (0.2f + 0.8f * c)
        drop3[1] = cy
        drop3[2] = dropR * c.coerceIn(0f, 1f)
        drop3[3] = drop3[2]

        val pair = resolveBackdrop()?.getBackdropPairFor(this)
        renderer.drawMetaball(
            canvas = canvas,
            viewW = width.toFloat(),
            viewH = height.toFloat(),
            bodyCx = bodyCx,
            bodyCy = cy,
            bodyHx = bodyW * 0.5f,
            bodyHy = r,
            bodyR = r,
            drop1 = drop1,
            drop2 = drop2,
            drop3 = drop3,
            smoothPx = fieldH * GlassBudSpec.SOFTNESS,
            density = d,
            surface = surface,
            tintColor = Color.TRANSPARENT,
            tintMix = 0f,
            pointerX = bodyCx,
            pointerY = cy,
            pointerStrength = 0f,
            pair = pair
        )

        // Magnifier icon inside field
        GlassIcons.draw(canvas, GlassIconType.SEARCH, inset + dp(23f), cy, dp(18f), p.textMuted, dp(2f))

        // Droplet icons (`iconFrom = 0.65..0.99`, `iconScale = 0.4..1.0` from `glass-search.tsx:184-187`)
        dropProgs[0] = p1.coerceIn(0f, 1f)
        dropProgs[1] = p2.coerceIn(0f, 1f)
        dropProgs[2] = c.coerceIn(0f, 1f)
        for (i in 0..2) {
            val dr = drops[i]
            val out = dropProgs[i]
            val focus = ((out - 0.55f) / 0.44f).coerceIn(0f, 1f)
            if (dr[2] > dp(10f) && focus > 0.02f) {
                val iconScale = 0.45f + 0.55f * focus
                val col = (p.text and 0x00FFFFFF) or (((focus * 230).toInt()) shl 24)
                GlassIcons.draw(canvas, dropletIcons[i], dr[0], dr[1], dp(16f) * iconScale, col, dp(1.85f))
            }
        }
    }
}
