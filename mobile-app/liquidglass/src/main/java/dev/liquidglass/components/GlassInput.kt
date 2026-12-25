package dev.liquidglass.components

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.util.AttributeSet
import android.util.TypedValue
import android.view.Gravity
import android.view.MotionEvent
import android.widget.EditText
import android.widget.FrameLayout
import dev.liquidglass.core.GlassBackdropLayout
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
 * `GlassInput` (Type) — matches `glass-input.tsx`:
 * A liquid glass text field whose clear (`×`) button is a metaball droplet of the field itself:
 * melted seamlessly into the right end while empty, pinching off as its own droplet while filled,
 * with `EditText` bounds dynamically tracking the body pill width so text never collides with the rim.
 */
class GlassInput @JvmOverloads constructor(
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
        hint = "Email"
        inputType = InputType.TYPE_CLASS_TEXT
    }

    private var surfaceOverride: GlassSurface? = null
    var surface: GlassSurface
        get() = surfaceOverride ?: GlassConfig.defaultSurface
        set(value) {
            surfaceOverride = value
            invalidate()
        }

    var onTextChanged: ((String) -> Unit)? = null

    private val renderer = GlassRenderer()
    private var cachedBackdrop: WeakReference<GlassBackdropLayout>? = null
    private var backdropResolved = false
    private val emptyDrop = floatArrayOf(0f, 0f, 0f, 0f)
    private val clearDrop = floatArrayOf(0f, 0f, 0f, 0f)
    private val dropSpring = SpringState(0f, 0f) // 0 = melted in, 1 = separated out
    private val focusSpring = SpringState(0f, 0f)
    private var dropTarget = 0f
    private var focusTarget = 0f
    private var animating = false
    private var lastFrameNs = 0L
    private var lastRightMargin = -1

    private var clearCx = 0f
    private var clearCy = 0f
    private var clearR = 0f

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
            leftMargin = inset + dpPx(18f)
            rightMargin = inset + dpPx(18f)
            topMargin = inset
            bottomMargin = inset
        }
        addView(editText, lp)
        applyColors()

        editText.setOnFocusChangeListener { _, hasFocus ->
            focusTarget = if (hasFocus) 1f else 0f
            scheduleTick()
        }
        editText.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
            override fun afterTextChanged(s: Editable?) {
                val txt = s?.toString().orEmpty()
                dropTarget = if (txt.isNotEmpty()) 1f else 0f
                if (!isAttachedToWindow || GlassConfig.isReducedMotion()) {
                    dropSpring.snap(dropTarget)
                    syncEditTextRightMargin()
                    invalidate()
                } else {
                    scheduleTick()
                }
                onTextChanged?.invoke(txt)
            }
        })
    }

    var hint: String
        get() = editText.hint?.toString().orEmpty()
        set(value) { editText.hint = value }

    var text: String
        get() = editText.text?.toString().orEmpty()
        set(value) {
            editText.setText(value)
            editText.setSelection(value.length)
            if (!isAttachedToWindow || GlassConfig.isReducedMotion()) {
                dropTarget = if (value.isNotEmpty()) 1f else 0f
                dropSpring.snap(dropTarget)
                syncEditTextRightMargin()
            }
        }

    private fun applyColors() {
        val p = GlassConfig.palette
        editText.setTextColor(p.text)
        editText.setHintTextColor(p.textMuted)
    }

    private fun syncEditTextRightMargin() {
        val inset = dp(8f)
        val fieldH = (if (height > 0) height - inset * 2f else dp(48f)).coerceAtLeast(dp(36f))
        val dropletR = fieldH * 0.5f * 0.88f
        val gap = dp(8f)
        val sep = dropSpring.x.coerceIn(0f, 1.05f)
        // Apart (`APART = 1.25 * h` in `glass-input.tsx:91`): full droplet slot + gap + 18dp inner pad
        val targetRight = (inset + (dropletR * 2f + gap) * sep + dp(18f)).toInt()
        if (kotlin.math.abs(targetRight - lastRightMargin) >= 2) {
            lastRightMargin = targetRight
            val lp = editText.layoutParams as LayoutParams
            lp.rightMargin = targetRight
            editText.layoutParams = lp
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
        syncEditTextRightMargin()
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
        syncEditTextRightMargin()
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
            val rm = GlassConfig.isReducedMotion()
            val m1 = dropSpring.step(
                dropTarget,
                if (dropTarget > dropSpring.x) GlassSprings.DROPLET_OUT else GlassSprings.DROPLET_IN,
                dt,
                rm
            )
            val m2 = focusSpring.step(focusTarget, GlassSprings.PRESS, dt, rm)
            syncEditTextRightMargin()
            invalidate()
            if (m1 || m2) postOnAnimation(this) else {
                animating = false
                lastFrameNs = 0L
            }
        }
    }

    override fun onInterceptTouchEvent(ev: MotionEvent): Boolean {
        if (dropSpring.x > 0.45f && ev.actionMasked == MotionEvent.ACTION_DOWN) {
            val dx = ev.x - clearCx
            val dy = ev.y - clearCy
            if (dx * dx + dy * dy <= (clearR * 1.45f) * (clearR * 1.45f)) {
                return true
            }
        }
        return super.onInterceptTouchEvent(ev)
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (dropSpring.x > 0.45f && event.actionMasked == MotionEvent.ACTION_UP) {
            val dx = event.x - clearCx
            val dy = event.y - clearCy
            if (dx * dx + dy * dy <= (clearR * 1.45f) * (clearR * 1.45f)) {
                editText.setText("")
                editText.requestFocus()
                glassHapticClick()
                return true
            }
        }
        return super.onTouchEvent(event)
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val h = dp(64f).toInt()
        super.onMeasure(widthMeasureSpec, MeasureSpec.makeMeasureSpec(h, MeasureSpec.EXACTLY))
    }

    override fun onDraw(canvas: Canvas) {
        if (width <= 0 || height <= 0) return
        val d = resources.displayMetrics.density
        val inset = dp(8f)
        val p = GlassConfig.palette
        val cy = height * 0.5f
        val fieldH = height - inset * 2f
        val fieldR = fieldH * 0.5f
        val sep = dropSpring.x.coerceIn(0f, 1.12f)
        val sepClamped = sep.coerceIn(0f, 1f)
        val gap = dp(8f)
        val dropletR = fieldR * 0.88f
        val bodyW = (width - inset * 2f - (dropletR * 2f + gap) * sep.coerceAtLeast(0f)).coerceAtLeast(fieldH)
        val bodyCx = inset + bodyW * 0.5f
        val bodyHx = bodyW * 0.5f
        val bodyHy = fieldR

        clearR = dropletR * sepClamped
        clearCx = inset + bodyW + gap * sep + dropletR * (0.2f + 0.8f * sepClamped)
        clearCy = cy
        clearDrop[0] = clearCx
        clearDrop[1] = clearCy
        clearDrop[2] = clearR
        clearDrop[3] = clearR

        val pair = resolveBackdrop()?.getBackdropPairFor(this)
        renderer.drawMetaball(
            canvas = canvas,
            viewW = width.toFloat(),
            viewH = height.toFloat(),
            bodyCx = bodyCx,
            bodyCy = cy,
            bodyHx = bodyHx,
            bodyHy = bodyHy,
            bodyR = bodyHy,
            drop1 = clearDrop,
            drop2 = emptyDrop,
            drop3 = emptyDrop,
            smoothPx = dp(11f),
            density = d,
            surface = surface,
            tintColor = if (focusSpring.x > 0.02f) p.accent else Color.TRANSPARENT,
            tintMix = focusSpring.x * 0.06f,
            pointerX = bodyCx,
            pointerY = cy,
            pointerStrength = focusSpring.x * 0.06f,
            pair = pair
        )

        // Cross fades & scales in out of soft blur once droplet pinches off (`glass-input.tsx:311`)
        if (sepClamped > 0.35f) {
            val a = ((sepClamped - 0.35f) / 0.65f).coerceIn(0f, 1f)
            val iconScale = 0.45f + 0.55f * a
            val iconColor = (p.text and 0x00FFFFFF) or (((a * 195).toInt()) shl 24)
            GlassIcons.draw(canvas, GlassIconType.CLOSE, clearCx, clearCy, dp(15f) * iconScale, iconColor, dp(2f))
        }
    }
}
