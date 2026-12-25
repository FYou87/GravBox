package dev.liquidglass.components

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import android.text.StaticLayout
import android.text.TextPaint
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.View
import dev.liquidglass.core.GlassBackdropLayout
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassDrawParams
import dev.liquidglass.core.GlassIconType
import dev.liquidglass.core.GlassIcons
import dev.liquidglass.core.GlassOptics
import dev.liquidglass.core.GlassRenderer
import dev.liquidglass.core.GlassSurface
import dev.liquidglass.core.SpringParams
import dev.liquidglass.core.SpringState
import dev.liquidglass.core.dp
import dev.liquidglass.core.glassHapticClick
import dev.liquidglass.core.glassSp
import dev.liquidglass.core.withAlpha
import java.lang.ref.WeakReference

data class GlassAccordionItem(val title: String, val body: String)

enum class GlassAccordionVariant {
    /** Default (`glass-accordion.tsx`): compact `w-fit` pills with circled `+` that morph in both width & height into cards. */
    PILLS,
    /** Joined block of tiles that part by 10dp with bouncy spring spacing when one opens. */
    TILES
}

/**
 * `GlassAccordion` (Expand) — matches `glass-accordion.tsx`:
 * - `PILLS` (default): closed items are compact `w-fit` pills (`54dp` tall, `rounded-27dp`, circled `+`
 *   icon + label). Pressing a pill morphs **both width and height** smoothly into a rounded glass card
 *   while siblings glide apart, its pill trigger fades out, and the card content + close button rise in!
 * - `TILES`: full-width block of tiles that part with `10dp` gap and `18dp` corners on a bouncy spring.
 */
class GlassAccordion @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    var items: List<GlassAccordionItem> = listOf(
        GlassAccordionItem("Shahada", "The declaration of faith — simple, clear, and timeless."),
        GlassAccordionItem("Salah", "Five daily pauses that bring rhythm and stillness to the day."),
        GlassAccordionItem("Zakat", "Sharing a quiet portion of abundance with those around you."),
        GlassAccordionItem("Sawm", "A season of restraint, reflection, and renewed gratitude."),
        GlassAccordionItem("Hajj", "A lifelong journey gathering hearts from every corner.")
    )
        set(value) {
            field = value
            bodyLayoutCache.clear()
            springs = MutableList(value.size) { SpringState(if (it == expandedIndex) 1f else 0f, 0f) }
            requestLayout()
            invalidate()
        }

    var expandedIndex: Int = 1
        set(value) {
            if (field != value) {
                field = value
                if (!isAttachedToWindow || GlassConfig.isReducedMotion()) {
                    springs.forEachIndexed { i, sp -> sp.snap(if (i == value) 1f else 0f) }
                    requestLayout()
                    invalidate()
                } else {
                    scheduleTick()
                }
            }
        }

    var variant: GlassAccordionVariant = GlassAccordionVariant.PILLS
        set(value) {
            field = value
            requestLayout()
            invalidate()
        }

    private var surfaceOverride: GlassSurface? = null
    var surface: GlassSurface
        get() = surfaceOverride ?: GlassConfig.defaultSurface
        set(value) {
            surfaceOverride = value
            invalidate()
        }

    private val renderer = GlassRenderer()
    private val pillSpringParams = SpringParams(omega = 15.5f, zeta = 0.88f)
    private val tileSpringParams = SpringParams(omega = 17.3f, zeta = 0.58f) // `k=300, c=20` bouncy tile spring!

    private val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        textSize = context.glassSp(15.5f)
    }
    private val cardTitlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        textSize = context.glassSp(16.5f)
    }
    private val bodyPaint = TextPaint(Paint.ANTI_ALIAS_FLAG).apply {
        textSize = context.glassSp(14.5f)
    }
    private val circlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
    }
    private val closeBgPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val fontMetrics = Paint.FontMetrics()
    private var cachedBackdrop: WeakReference<GlassBackdropLayout>? = null
    private var backdropResolved = false

    private data class BodyLayoutKey(
        val text: String,
        val width: Int,
        val densityBits: Int,
        val scaledDensityBits: Int
    )
    private val bodyLayoutCache = HashMap<BodyLayoutKey, StaticLayout>()

    private var springs = MutableList(items.size) { SpringState(if (it == expandedIndex) 1f else 0f, 0f) }
    private val itemHitRects = mutableListOf<RectF>()
    private var itemHitCount = 0
    private var animating = false
    private var lastFrameNs = 0L

    private val themeListener: () -> Unit = {
        invalidate()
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
    }

    override fun onDetachedFromWindow() {
        GlassConfig.removeThemeListener(themeListener)
        removeCallbacks(tick)
        cachedBackdrop = null
        backdropResolved = false
        bodyLayoutCache.clear()
        animating = false
        lastFrameNs = 0L
        super.onDetachedFromWindow()
    }

    override fun onVisibilityChanged(changedView: View, visibility: Int) {
        super.onVisibilityChanged(changedView, visibility)
        if (visibility != VISIBLE && animating) {
            removeCallbacks(tick)
            animating = false
            lastFrameNs = 0L
            springs.forEachIndexed { i, sp -> sp.snap(if (i == expandedIndex) 1f else 0f) }
        }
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
            var moving = false
            val rm = GlassConfig.isReducedMotion()
            val params = if (variant == GlassAccordionVariant.TILES) tileSpringParams else pillSpringParams
            springs.forEachIndexed { i, sp ->
                val goal = if (i == expandedIndex) 1f else 0f
                if (sp.step(goal, params, dt, rm)) moving = true
            }
            requestLayout()
            invalidate()
            if (moving) postOnAnimation(this) else {
                animating = false
                lastFrameNs = 0L
            }
        }
    }

    private fun bodyLayout(text: String, maxW: Int): StaticLayout {
        val clampedW = maxW.coerceAtLeast(40)
        val dm = resources.displayMetrics
        val key = BodyLayoutKey(text, clampedW, dm.density.toBits(), dm.scaledDensity.toBits())
        return bodyLayoutCache.getOrPut(key) {
            StaticLayout.Builder.obtain(text, 0, text.length, bodyPaint, clampedW)
                .setLineSpacing(dp(3.5f), 1f)
                .build()
        }
    }

    private fun closedPillWidth(title: String): Float {
        // Left pad(14dp) + circled plus(26dp) + gap(11dp) + title + right pad(24dp)
        return dp(14f) + dp(26f) + dp(11f) + titlePaint.measureText(title) + dp(24f)
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val w = MeasureSpec.getSize(widthMeasureSpec).coerceAtLeast(dp(260f).toInt())
        val padH = dp(6f)
        val fullCardW = (w - padH * 2f).coerceAtMost(dp(400f))
        val contentW = (fullCardW - dp(44f)).toInt()
        val pillH = dp(54f)
        val baseGap = if (variant == GlassAccordionVariant.PILLS) dp(10f) else dp(2f)
        var totalH = dp(12f)

        items.forEachIndexed { i, item ->
            val open = springs.getOrNull(i)?.x?.coerceIn(-0.08f, 1.12f) ?: 0f
            val posOpen = open.coerceAtLeast(0f)
            val bodyH = bodyLayout(item.body, contentW).height + dp(22f)
            val extraGap = if (variant == GlassAccordionVariant.TILES) dp(10f) * posOpen else dp(2f) * posOpen
            totalH += pillH + bodyH * posOpen + baseGap + extraGap
        }
        setMeasuredDimension(w, resolveSize(totalH.toInt(), heightMeasureSpec))
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (event.actionMasked == MotionEvent.ACTION_UP) {
            val x = event.x
            val y = event.y
            for (i in 0 until itemHitCount) {
                if (itemHitRects[i].contains(x, y)) {
                    expandedIndex = if (expandedIndex == i) -1 else i
                    glassHapticClick()
                    return true
                }
            }
        }
        return true
    }

    override fun onDraw(canvas: Canvas) {
        if (width <= 0) return
        val d = resources.displayMetrics.density
        val p = GlassConfig.palette
        val padH = dp(6f)
        val pillH = dp(54f)
        val fullCardW = (width - padH * 2f).coerceAtMost(dp(400f))
        val contentW = (fullCardW - dp(44f)).toInt()
        val baseGap = if (variant == GlassAccordionVariant.PILLS) dp(10f) else dp(2f)
        val effectiveSurface = if (surfaceOverride != null) surface else GlassSurface.FROSTED
        val itemOptics = GlassOptics.forSurface(effectiveSurface).copy(
            bevelDp = 15f,
            refractionDp = 6f,
            frostAmount = if (effectiveSurface == GlassSurface.CLEAR) 0f else 0.92f
        )
        val pair = resolveBackdrop()?.getBackdropPairFor(this)

        while (itemHitRects.size < items.size) {
            itemHitRects.add(RectF())
        }
        itemHitCount = items.size
        var y = dp(6f)

        items.forEachIndexed { i, item ->
            val rawOpen = springs.getOrNull(i)?.x ?: 0f
            val open = rawOpen.coerceIn(0f, 1.10f)
            val openClamped = open.coerceIn(0f, 1f)
            val layout = bodyLayout(item.body, contentW)
            val bodyArea = layout.height + dp(22f)
            val curH = pillH + bodyArea * open

            // In `PILLS` mode, closed items are compact `w-fit` pills growing in width AND height into `fullCardW`!
            val closedW = if (variant == GlassAccordionVariant.PILLS) {
                closedPillWidth(item.title).coerceAtMost(fullCardW)
            } else {
                fullCardW
            }
            val curW = closedW + (fullCardW - closedW) * openClamped
            val left = padH
            val cx = left + curW * 0.5f
            val cy = y + curH * 0.5f
            val cr = if (variant == GlassAccordionVariant.PILLS) {
                dp(27f) - dp(3f) * openClamped
            } else {
                dp(18f)
            }

            renderer.drawLens(
                canvas,
                GlassDrawParams(
                    viewWidth = width.toFloat(),
                    viewHeight = height.toFloat(),
                    centerX = cx,
                    centerY = cy,
                    halfW = curW * 0.5f,
                    halfH = curH * 0.5f,
                    cornerRadius = cr,
                    density = d,
                    surface = effectiveSurface,
                    optics = itemOptics,
                    palette = p,
                    shadowOffset = 4f,
                    shadowSoft = 8f,
                    shadowOpacity = if (p.isDark) 0.16f else 0.055f
                ),
                pair
            )

            if (variant == GlassAccordionVariant.PILLS) {
                // 1. Closed pill face: circled `+` icon + title (`LABEL` in `glass-accordion.tsx:194` fades/scales out fast on open!)
                val pillAlpha = (1f - openClamped * 2.6f).coerceIn(0f, 1f)
                if (pillAlpha > 0.01f) {
                    val headerCy = y + pillH * 0.5f
                    val pillScale = 0.92f + 0.08f * pillAlpha
                    canvas.save()
                    canvas.scale(pillScale, pillScale, left + dp(20f), headerCy)
                    val iconCx = left + dp(27f)
                    val iconR = dp(11.5f)
                    val fgCol = withAlpha(p.text, pillAlpha)
                    circlePaint.strokeWidth = dp(1.5f)
                    circlePaint.color = withAlpha(p.text, pillAlpha * 0.72f)
                    canvas.drawCircle(iconCx, headerCy, iconR, circlePaint)
                    GlassIcons.draw(canvas, GlassIconType.PLUS, iconCx, headerCy, dp(13f), fgCol, dp(1.7f))

                    titlePaint.color = fgCol
                    titlePaint.getFontMetrics(fontMetrics)
                    canvas.drawText(item.title, left + dp(50f), headerCy - (fontMetrics.ascent + fontMetrics.descent) * 0.5f, titlePaint)
                    canvas.restore()
                }

                // 2. Expanded card face: bold header + top-right collapse button + rising body (`CONTENT` in `glass-accordion.tsx:203`)
                val cardAlpha = ((openClamped - 0.22f) / 0.78f).coerceIn(0f, 1f)
                if (cardAlpha > 0.01f) {
                    val riseY = (1f - cardAlpha) * dp(12f)
                    canvas.save()
                    canvas.clipRect(left, y, left + curW, y + curH)

                    val headerCy = y + dp(28f) + riseY * 0.4f
                    cardTitlePaint.color = withAlpha(p.text, cardAlpha)
                    cardTitlePaint.getFontMetrics(fontMetrics)
                    canvas.drawText(item.title, left + dp(22f), headerCy - (fontMetrics.ascent + fontMetrics.descent) * 0.5f, cardTitlePaint)

                    // Circular collapse (`×`) control in top-right corner of open card
                    val closeCx = left + curW - dp(26f)
                    closeBgPaint.color = withAlpha(if (p.isDark) Color.WHITE else Color.BLACK, (if (p.isDark) 0.12f else 0.07f) * cardAlpha)
                    canvas.drawCircle(closeCx, headerCy, dp(14f), closeBgPaint)
                    GlassIcons.draw(canvas, GlassIconType.CLOSE, closeCx, headerCy, dp(12.5f), withAlpha(p.text, cardAlpha * 0.8f), dp(1.8f))

                    bodyPaint.color = withAlpha(p.textMuted, cardAlpha)
                    canvas.translate(left + dp(22f), y + pillH - dp(2f) + riseY)
                    layout.draw(canvas)
                    canvas.restore()
                }
            } else {
                // `TILES` variant: full-width header + rotating chevron + expanding answer
                val headerCy = y + pillH * 0.5f
                titlePaint.color = p.text
                titlePaint.getFontMetrics(fontMetrics)
                canvas.drawText(item.title, left + dp(20f), headerCy - (fontMetrics.ascent + fontMetrics.descent) * 0.5f, titlePaint)

                canvas.save()
                canvas.translate(left + curW - dp(24f), headerCy)
                canvas.rotate(180f * openClamped)
                GlassIcons.draw(canvas, GlassIconType.CHEVRON_DOWN, 0f, 0f, dp(16f), p.textMuted, dp(2f))
                canvas.restore()

                if (openClamped > 0.08f) {
                    val bAlpha = ((openClamped - 0.12f) / 0.88f).coerceIn(0f, 1f)
                    bodyPaint.color = withAlpha(p.textMuted, bAlpha)
                    canvas.save()
                    canvas.clipRect(left, y + pillH * 0.85f, left + curW, y + curH - dp(4f))
                    canvas.translate(left + dp(20f), y + pillH + dp(2f) - (1f - openClamped) * dp(8f))
                    layout.draw(canvas)
                    canvas.restore()
                }
            }

            itemHitRects[i].set(left, y, left + curW, y + curH)
            val extraGap = if (variant == GlassAccordionVariant.TILES) dp(10f) * openClamped else dp(2f) * openClamped
            y += curH + baseGap + extraGap
        }
    }
}
