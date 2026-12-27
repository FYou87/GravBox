package dev.liquidglass.components

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapShader
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.Typeface
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.View
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassDrawParams
import dev.liquidglass.core.GlassOptics
import dev.liquidglass.core.GlassRenderer
import dev.liquidglass.core.GlassSprings
import dev.liquidglass.core.GlassSurface
import dev.liquidglass.core.SpringState
import dev.liquidglass.core.dp
import dev.liquidglass.core.glassHapticTick
import dev.liquidglass.core.glassSp
import dev.liquidglass.core.withAlpha
import kotlin.math.abs

/**
 * `GlassTabs` (Travel) — matches `glass-tabs.tsx` + `glass-lens.tsx`:
 * - Resting state: clean flat highlight pill (`bg-black/[0.075]` / `dark:bg-black/[0.34]` on frosted/hybrid,
 *   `bg-white` / `dark:bg-neutral-700` on liquid) with sharp active text.
 * - Traveling / held / dragged: swells into an overhanging clear refractive glass lens (`+12% W, +35% H`)
 *   that physically bends & magnifies the tab labels underneath with zero unrefracted double-text ghosting.
 */
class GlassTabs @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    var options: List<String> = listOf("Day", "Week", "Month", "Year")
        set(value) {
            field = value.ifEmpty { listOf("Tab") }
            selectedIndex = selectedIndex.coerceIn(0, field.lastIndex)
            posSpring.snap(selectedIndex.toFloat())
            requestLayout()
            invalidate()
        }

    var selectedIndex: Int = 0
        set(value) {
            val next = value.coerceIn(0, maxOf(0, options.lastIndex))
            if (field != next) {
                field = next
                if (!isAttachedToWindow || GlassConfig.isReducedMotion()) {
                    posSpring.snap(next.toFloat())
                    liftSpring.snap(0f)
                    invalidate()
                } else {
                    scheduleTick()
                }
                onSelectionChanged?.invoke(next, options[next])
            }
        }

    private var surfaceOverride: GlassSurface? = null
    var surface: GlassSurface
        get() = surfaceOverride ?: GlassConfig.defaultSurface
        set(value) {
            surfaceOverride = value
            invalidate()
        }

    var onSelectionChanged: ((index: Int, label: String) -> Unit)? = null

    private val renderer = GlassRenderer()
    private val trackPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val borderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }
    private val pillPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        textAlign = Paint.Align.CENTER
        textSize = context.glassSp(13.5f)
    }
    private val trackRect = RectF()
    private val pillRect = RectF()
    private val fontMetrics = Paint.FontMetrics()
    private val darkLiquidPillColor = 0xFF3E4047.toInt()
    private val darkBackFallback = 0xFF22242A.toInt()
    private val lightBackFallback = 0xFFF3F4F7.toInt()
    private val sceneBmps = arrayOfNulls<Bitmap>(2)
    private val sceneCanvases = arrayOfNulls<Canvas>(2)
    private val sceneShaders = arrayOfNulls<BitmapShader>(2)
    private var sceneSlot = 0

    private val posSpring = SpringState(0f, 0f)
    private val liftSpring = SpringState(0f, 0f) // 0 = resting pill, 1 = lifted clear refractive lens
    private var pressed = false
    private var dragging = false
    private var holdOpened = false
    private var downX = 0f
    private var downIdx = 0
    private var dragTarget = 0f
    private var lastHapticIdx = -1
    private var animating = false
    private var lastFrameNs = 0L

    private val holdRunnable = Runnable {
        if (pressed && !dragging) {
            holdOpened = true
            dragging = true
            dragTarget = downIdx.toFloat()
            scheduleTick()
        }
    }

    private val themeListener: () -> Unit = {
        invalidate()
    }

    init {
        isClickable = true
        isFocusable = true
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        GlassConfig.addThemeListener(themeListener)
    }

    override fun onDetachedFromWindow() {
        GlassConfig.removeThemeListener(themeListener)
        removeCallbacks(holdRunnable)
        removeCallbacks(tick)
        sceneBmps.fill(null)
        sceneCanvases.fill(null)
        sceneShaders.fill(null)
        sceneSlot = 0
        animating = false
        lastFrameNs = 0L
        super.onDetachedFromWindow()
    }

    override fun onVisibilityChanged(changedView: View, visibility: Int) {
        super.onVisibilityChanged(changedView, visibility)
        if (visibility != VISIBLE && animating && !pressed && !dragging) {
            removeCallbacks(holdRunnable)
            removeCallbacks(tick)
            animating = false
            lastFrameNs = 0L
            posSpring.snap(selectedIndex.toFloat())
            liftSpring.snap(0f)
        }
    }

    fun select(index: Int, notify: Boolean = true) {
        val next = index.coerceIn(0, maxOf(0, options.lastIndex))
        if (notify) {
            selectedIndex = next
        } else {
            selectedIndex = next
            if (!isAttachedToWindow) posSpring.snap(next.toFloat())
        }
        if (isAttachedToWindow) scheduleTick()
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
            val targetPos = if (dragging) dragTarget else selectedIndex.toFloat()
            val m1 = posSpring.step(targetPos, if (dragging) GlassSprings.DRAG else GlassSprings.SLIDE, dt, rm)
            val traveling = !dragging && abs(posSpring.x - targetPos) > 0.06f
            val liftGoal = if (dragging || traveling || (pressed && downIdx == selectedIndex)) 1f else 0f
            val m2 = liftSpring.step(liftGoal, GlassSprings.PRESS, dt, rm)
            invalidate()
            if (m1 || m2 || pressed || dragging) {
                postOnAnimation(this)
            } else {
                animating = false
                lastFrameNs = 0L
            }
        }
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        val padX = dp(8f)
        val innerW = (width - padX * 2f).coerceAtLeast(1f)
        val segW = innerW / options.size.coerceAtLeast(1)
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                pressed = true
                dragging = false
                holdOpened = false
                downX = event.x
                val raw = ((event.x - padX - segW * 0.5f) / segW).coerceIn(0f, options.lastIndex.toFloat())
                downIdx = Math.round(raw).coerceIn(0, options.lastIndex)
                dragTarget = raw
                lastHapticIdx = downIdx
                glassHapticTick()
                if (downIdx != selectedIndex) {
                    postDelayed(holdRunnable, 100L)
                }
                parent?.requestDisallowInterceptTouchEvent(true)
                scheduleTick()
            }
            MotionEvent.ACTION_MOVE -> {
                if (!dragging && abs(event.x - downX) > dp(4f)) {
                    removeCallbacks(holdRunnable)
                    dragging = true
                }
                if (dragging) {
                    val raw = ((event.x - padX - segW * 0.5f) / segW).coerceIn(-0.14f, options.lastIndex + 0.14f)
                    dragTarget = raw
                    val idx = Math.round(raw).coerceIn(0, options.lastIndex)
                    if (idx != lastHapticIdx) {
                        glassHapticTick()
                        lastHapticIdx = idx
                    }
                    scheduleTick()
                }
            }
            MotionEvent.ACTION_UP -> {
                removeCallbacks(holdRunnable)
                val targetIdx = if (dragging || holdOpened) {
                    Math.round(dragTarget).coerceIn(0, options.lastIndex)
                } else {
                    downIdx
                }
                pressed = false
                dragging = false
                holdOpened = false
                selectedIndex = targetIdx
                lastHapticIdx = -1
                parent?.requestDisallowInterceptTouchEvent(false)
                scheduleTick()
            }
            MotionEvent.ACTION_CANCEL -> {
                removeCallbacks(holdRunnable)
                pressed = false
                dragging = false
                holdOpened = false
                lastHapticIdx = -1
                parent?.requestDisallowInterceptTouchEvent(false)
                scheduleTick()
            }
        }
        return true
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        // 42dp track centered inside 62dp view so +35% vertical travel swell never clips!
        val h = dp(62f).toInt()
        val desiredW = maxOf(dp(260f).toInt(), options.size * dp(74f).toInt())
        setMeasuredDimension(
            resolveSize(desiredW, widthMeasureSpec),
            resolveSize(h, heightMeasureSpec)
        )
    }

    private fun drawTabsScene(
        target: Canvas,
        padX: Float,
        trackTop: Float,
        trackBottom: Float,
        trackH: Float,
        segW: Float,
        lensCx: Float,
        lensCy: Float,
        baseHw: Float,
        baseHh: Float,
        lensHw: Float,
        lensHh: Float,
        stretchX: Float,
        stretchY: Float,
        pc: Float,
        isLiquid: Boolean
    ) {
        val p = GlassConfig.palette

        // 1. Track fill + subtle hairline border
        trackRect.set(padX, trackTop, width - padX, trackBottom)
        trackPaint.color = if (isLiquid) {
            if (p.isDark) withAlpha(Color.WHITE, 0.08f) else withAlpha(Color.BLACK, 0.055f)
        } else {
            if (p.isDark) Color.argb(175, 36, 38, 43) else Color.argb(185, 244, 245, 248)
        }
        target.drawRoundRect(trackRect, trackH * 0.5f, trackH * 0.5f, trackPaint)
        borderPaint.strokeWidth = dp(0.85f)
        borderPaint.color = withAlpha(if (p.isDark) Color.WHITE else Color.BLACK, if (p.isDark) 0.13f else 0.08f)
        target.drawRoundRect(trackRect, trackH * 0.5f, trackH * 0.5f, borderPaint)

        // 2. Resting highlight pill (`data-glass-highlight`) fades out as clear lens opens (`1 - pc`)
        val pillAlpha = (1f - pc).coerceIn(0f, 1f)
        if (pillAlpha > 0.01f) {
            pillRect.set(lensCx - baseHw, lensCy - baseHh, lensCx + baseHw, lensCy + baseHh)
            if (isLiquid) {
                pillPaint.color = withAlpha(if (p.isDark) darkLiquidPillColor else Color.WHITE, pillAlpha)
            } else {
                pillPaint.color = withAlpha(Color.BLACK, (if (p.isDark) 0.34f else 0.075f) * pillAlpha)
            }
            target.drawRoundRect(pillRect, baseHh, baseHh, pillPaint)
        }

        // 3. Labels: muted outside the lens, sharp selected color inside lens bounds!
        textPaint.getFontMetrics(fontMetrics)
        val baseY = lensCy - (fontMetrics.ascent + fontMetrics.descent) * 0.5f
        textPaint.color = p.textMuted
        for (i in options.indices) {
            val cx = padX + segW * (i + 0.5f)
            target.drawText(options[i], cx, baseY, textPaint)
        }
        target.save()
        target.clipRect(
            lensCx - lensHw * stretchX,
            lensCy - lensHh * stretchY,
            lensCx + lensHw * stretchX,
            lensCy + lensHh * stretchY
        )
        textPaint.color = p.text
        for (i in options.indices) {
            val cx = padX + segW * (i + 0.5f)
            target.drawText(options[i], cx, baseY, textPaint)
        }
        target.restore()
    }

    override fun onDraw(canvas: Canvas) {
        if (width <= 0 || height <= 0) return
        val p = GlassConfig.palette
        val d = resources.displayMetrics.density
        val padX = dp(8f)
        val trackH = dp(42f)
        val trackTop = (height - trackH) * 0.5f
        val trackBottom = trackTop + trackH
        val innerPad = dp(4f)
        val innerW = width - padX * 2f
        val segW = innerW / options.size.coerceAtLeast(1)
        val lensPos = posSpring.x.coerceIn(-0.16f, options.lastIndex + 0.16f)
        val lift = liftSpring.x
        val pc = lift.coerceIn(0f, 1f)
        val effectiveSurface = surface
        val isLiquid = effectiveSurface == GlassSurface.LIQUID

        val lensCx = padX + segW * (lensPos + 0.5f)
        val lensCy = height * 0.5f
        val baseHw = (segW - innerPad * 2f) * 0.5f
        val baseHh = (trackH - innerPad * 2f) * 0.5f
        // Exact TRAVEL_W = +12%, TRAVEL_H = +35% from `glass-lens.tsx`
        val swellW = 1f + 0.12f * lift.coerceIn(-0.1f, 1.15f)
        val swellH = 1f + 0.35f * lift.coerceIn(-0.1f, 1.15f)
        val vel = abs(posSpring.v).coerceAtMost(3f)
        val stretchX = 1f + vel * 0.035f
        val stretchY = 1f - vel * 0.015f
        val lensHw = baseHw * swellW
        val lensHh = baseHh * swellH

        if (pc <= 0.015f) {
            // Resting fast path: draw track + resting pill + labels directly onto canvas (zero offscreen bitmap!)
            drawTabsScene(
                target = canvas,
                padX = padX,
                trackTop = trackTop,
                trackBottom = trackBottom,
                trackH = trackH,
                segW = segW,
                lensCx = lensCx,
                lensCy = lensCy,
                baseHw = baseHw,
                baseHh = baseHh,
                lensHw = lensHw,
                lensHh = lensHh,
                stretchX = stretchX,
                stretchY = stretchY,
                pc = pc,
                isLiquid = isLiquid
            )
            return
        }

        sceneSlot = sceneSlot xor 1
        var curBmp = sceneBmps[sceneSlot]
        if (curBmp == null || curBmp.width != width || curBmp.height != height) {
            curBmp = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
            sceneBmps[sceneSlot] = curBmp
            sceneCanvases[sceneSlot] = Canvas(curBmp)
            sceneShaders[sceneSlot] = BitmapShader(curBmp, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP)
        }
        val sc = sceneCanvases[sceneSlot] ?: return
        val curShader = sceneShaders[sceneSlot]
        curBmp.eraseColor(Color.TRANSPARENT)

        drawTabsScene(
            target = sc,
            padX = padX,
            trackTop = trackTop,
            trackBottom = trackBottom,
            trackH = trackH,
            segW = segW,
            lensCx = lensCx,
            lensCy = lensCy,
            baseHw = baseHw,
            baseHh = baseHh,
            lensHw = lensHw,
            lensHh = lensHh,
            stretchX = stretchX,
            stretchY = stretchY,
            pc = pc,
            isLiquid = isLiquid
        )

        // Draw track + resting pill + labels to screen
        canvas.drawBitmap(curBmp, 0f, 0f, null)

        // 4. When lifted/traveling, render the overhanging magnifying refractive lens (no unrefracted overlay text!)
        val optics = GlassOptics.LENS_CAPSULE.copy(
            bevelDp = 12f + 10f * pc,
            refractionDp = (4f + 18f * pc) * pc,
            magnification = 0.12f * pc,
            dispersion = 0.24f * pc,
            frostAmount = 0f,
            blurPx = 0f,
            rimIntensity = 0.85f * pc
        )
        renderer.drawLens(
            canvas,
            GlassDrawParams(
                viewWidth = width.toFloat(),
                viewHeight = height.toFloat(),
                centerX = lensCx,
                centerY = lensCy,
                halfW = lensHw,
                halfH = lensHh,
                stretchX = stretchX,
                stretchY = stretchY,
                cornerRadius = lensHh,
                density = d,
                surface = GlassSurface.CLEAR,
                optics = optics,
                palette = p,
                pointerStrength = pc * 0.10f,
                pointerRadius = lensHw * 1.4f,
                shadowOffset = 4f * pc,
                shadowSoft = 8f * pc,
                shadowOpacity = (if (p.isDark) 0.16f else 0.08f) * pc,
                backFallbackColor = if (p.isDark) darkBackFallback else lightBackFallback
            ),
            curShader
        )
    }
}
