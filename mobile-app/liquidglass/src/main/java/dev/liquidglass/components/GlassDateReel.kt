package dev.liquidglass.components

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.Region
import android.graphics.Typeface
import android.os.Build
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.VelocityTracker
import android.view.View
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassMath
import dev.liquidglass.core.GlassSprings
import dev.liquidglass.core.SpringState
import dev.liquidglass.core.dp
import dev.liquidglass.core.glassHapticTick
import dev.liquidglass.core.glassSp
import dev.liquidglass.core.withAlpha
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.asin
import kotlin.math.cos
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sin

/**
 * `GlassDateReel` (Spin) — exact port of `glass-date-reel.tsx` (`DATE_REEL`):
 * - Month and Day wheels wrap cyclically (`cyclic = true`, eliminating end-of-year blank gaps!),
 *   automatically clamping valid days per month/leap-year (`daysInMonth`), while Year ends with
 *   rubber-band stretch (`limit = 3 rows, resistance = 0.5`).
 * - True 3D cylindrical drum geometry: `angle = 20°` per row, `radius = 3.36 * row`, eye perspective
 *   `depth = 4 * radius`, `scaleX = p`, `scaleY = p * cos(theta)`, `opacity = cos(theta)^1.5` (`SIDE = 5`).
 * - Quiet flat selection band (`bg-black/[0.05]` light / `dark:bg-white/[0.10]`, `rounded-12dp`)
 *   with crisp full-opacity clipped text inside the band and faded 3D drum rows outside!
 * - Supports drag, exponential-friction flick (`e^-3t`), settle spring (`ω=17.5, ζ=1.04`), and
 *   tapping above/below the band (`asin(y/R) / angle`) to spin that entry in!
 */
class GlassDateReel @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    var months: List<String> = listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
        set(value) {
            field = value.ifEmpty { listOf("Jan") }
            invalidate()
        }

    var days: List<String> = (1..31).map { it.toString() }
        set(value) {
            field = value.ifEmpty { listOf("1") }
            invalidate()
        }

    var years: List<String> = (1990..2035).map { it.toString() }
        set(value) {
            field = value.ifEmpty { listOf("2026") }
            invalidate()
        }

    var onDateChanged: ((month: Int, day: Int, year: Int) -> Unit)? = null

    private val bandPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        textAlign = Paint.Align.CENTER
        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        fontFeatureSettings = "tnum"
        textSize = context.glassSp(18f)
    }
    private val bandRect = RectF()
    private val bandPath = Path()
    private val fontMetrics = Paint.FontMetrics()
    private var cachedBandW = -1
    private var cachedBandH = -1

    // Exact `DATE_REEL` constants from `glass-date-reel.tsx:74-88`
    private val rowAngleRad = (20.0 * PI / 180.0).toFloat()
    private val radiusRows = 3.36f
    private val depthRadii = 4.0f
    private val fadeExp = 1.5f
    private val sideRows = 5

    // Unbounded continuous positions for cyclic Month (0) & Day (1); bounded for Year (2)
    // Default: Dec (11), 25 (index 24), 2026 (index 36 in 1990..2035)
    private val springs = arrayOf(SpringState(11f, 0f), SpringState(24f, 0f), SpringState(36f, 0f))
    private val targets = floatArrayOf(11f, 24f, 36f)
    private var activeCol = -1
    private var downY = 0f
    private var dragStartPos = 0f
    private var maxDragDeltaPx = 0f
    private var velocityTracker: VelocityTracker? = null
    private var lastTickSlot = intArrayOf(11, 24, 36)
    private var animating = false
    private var lastFrameNs = 0L

    private val themeListener: () -> Unit = {
        invalidate()
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        GlassConfig.addThemeListener(themeListener)
    }

    override fun onDetachedFromWindow() {
        GlassConfig.removeThemeListener(themeListener)
        removeCallbacks(tick)
        velocityTracker?.recycle()
        velocityTracker = null
        animating = false
        lastFrameNs = 0L
        super.onDetachedFromWindow()
    }

    private fun posMod(a: Int, n: Int): Int {
        if (n <= 0) return 0
        val r = a % n
        return if (r < 0) r + n else r
    }

    private fun isCyclic(col: Int): Boolean = col == 0 || col == 1

    private fun currentYearInt(): Int {
        val yIdx = targets[2].roundToInt().coerceIn(0, years.lastIndex)
        return years[yIdx].toIntOrNull() ?: 2026
    }

    private fun currentMonth1Based(): Int {
        return posMod(targets[0].roundToInt(), months.size) + 1
    }

    private fun daysInCurrentMonth(): Int {
        val maxDefined = days.size.coerceAtLeast(1)
        if (maxDefined != 31) return maxDefined
        val y = currentYearInt()
        val m = currentMonth1Based()
        val dim = when (m) {
            2 -> if ((y % 4 == 0 && y % 100 != 0) || (y % 400 == 0)) 29 else 28
            4, 6, 9, 11 -> 30
            else -> 31
        }
        return dim.coerceAtMost(maxDefined)
    }

    private fun columnCount(col: Int): Int = when (col) {
        0 -> months.size.coerceAtLeast(1)
        1 -> daysInCurrentMonth()
        else -> years.size.coerceAtLeast(1)
    }

    private fun labelAt(col: Int, index: Int): String {
        val count = columnCount(col)
        return when (col) {
            0 -> months[posMod(index, count)]
            1 -> days[posMod(index, count)]
            else -> if (index in 0 until count) years[index] else ""
        }
    }

    fun getSelectedDate(): Triple<Int, Int, Int> {
        val m = currentMonth1Based()
        val dCount = daysInCurrentMonth()
        val d = posMod(targets[1].roundToInt(), dCount) + 1
        val y = currentYearInt()
        return Triple(m, d, y)
    }

    private fun clampDayIfMonthShortened() {
        val oldDayCount = 31
        val newDayCount = daysInCurrentMonth()
        val curSlot = posMod(targets[1].roundToInt(), oldDayCount)
        if (curSlot >= newDayCount) {
            val clampedSlot = newDayCount - 1
            val delta = clampedSlot - curSlot
            targets[1] += delta
            scheduleTick()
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
            val rm = GlassConfig.isReducedMotion()
            var moving = false
            for (c in 0..2) {
                if (c != activeCol) {
                    if (springs[c].step(targets[c], GlassSprings.REEL_SETTLE, dt, rm)) {
                        moving = true
                    } else if (isCyclic(c)) {
                        // Normalize cyclic index once at rest so numbers stay small
                        val cnt = columnCount(c)
                        val wrapped = posMod(targets[c].roundToInt(), cnt).toFloat()
                        springs[c].snap(wrapped)
                        targets[c] = wrapped
                    }
                }
                val cnt = columnCount(c)
                val snapped = if (isCyclic(c)) {
                    posMod(springs[c].x.roundToInt(), cnt)
                } else {
                    springs[c].x.roundToInt().coerceIn(0, cnt - 1)
                }
                if (snapped != lastTickSlot[c]) {
                    lastTickSlot[c] = snapped
                    glassHapticTick()
                }
            }
            invalidate()
            if (moving || activeCol >= 0) postOnAnimation(this) else {
                animating = false
                lastFrameNs = 0L
            }
        }
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        val dragRowPx = dp(40f)
        val rowH = dp(36f)
        val colW = width / 3f
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                activeCol = (event.x / colW).toInt().coerceIn(0, 2)
                downY = event.y
                dragStartPos = springs[activeCol].x
                maxDragDeltaPx = 0f
                velocityTracker?.recycle()
                velocityTracker = VelocityTracker.obtain()
                velocityTracker?.addMovement(event)
                parent?.requestDisallowInterceptTouchEvent(true)
                scheduleTick()
            }
            MotionEvent.ACTION_MOVE -> {
                if (activeCol < 0) return false
                velocityTracker?.addMovement(event)
                val totalDy = event.y - downY
                maxDragDeltaPx = maxOf(maxDragDeltaPx, abs(totalDy))
                val raw = dragStartPos - totalDy / dragRowPx
                val cnt = columnCount(activeCol)
                val maxIdx = (cnt - 1).toFloat()
                springs[activeCol].x = if (isCyclic(activeCol)) {
                    raw
                } else {
                    when {
                        raw < 0f -> -GlassMath.rubberBand(-raw, 3f, 0.5f)
                        raw > maxIdx -> maxIdx + GlassMath.rubberBand(raw - maxIdx, 3f, 0.5f)
                        else -> raw
                    }
                }
                springs[activeCol].v = 0f
                scheduleTick()
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                if (activeCol < 0) return false
                val col = activeCol
                velocityTracker?.addMovement(event)
                velocityTracker?.computeCurrentVelocity(1000)
                val vyPx = velocityTracker?.yVelocity ?: 0f
                val vyItems = -vyPx / dragRowPx
                val cnt = columnCount(col)
                val cy = height * 0.5f
                val drumR = radiusRows * rowH

                if (maxDragDeltaPx < dp(4f) && event.actionMasked == MotionEvent.ACTION_UP) {
                    // Tap above or below the band turns that entry smoothly into the band (`glass-date-reel.tsx:582`)
                    val normY = ((event.y - cy) / drumR).coerceIn(-0.98f, 0.98f)
                    val deltaRows = (asin(normY.toDouble()) / rowAngleRad).toFloat().roundToInt()
                    if (deltaRows != 0) {
                        val landed = (springs[col].x + deltaRows).roundToInt()
                        targets[col] = if (isCyclic(col)) landed.toFloat() else landed.coerceIn(0, cnt - 1).toFloat()
                    } else {
                        val landed = springs[col].x.roundToInt()
                        targets[col] = if (isCyclic(col)) landed.toFloat() else landed.coerceIn(0, cnt - 1).toFloat()
                    }
                } else {
                    // Exponential friction landing (`v / DATE_REEL.friction` where `friction = 3`)
                    val predicted = springs[col].x + vyItems / 3.0f
                    val landed = predicted.roundToInt()
                    targets[col] = if (isCyclic(col)) landed.toFloat() else landed.coerceIn(0, cnt - 1).toFloat()
                    springs[col].v = vyItems * 0.55f
                }

                activeCol = -1
                velocityTracker?.recycle()
                velocityTracker = null
                parent?.requestDisallowInterceptTouchEvent(false)
                if (col == 0 || col == 2) clampDayIfMonthShortened()
                val (m, d, y) = getSelectedDate()
                onDateChanged?.invoke(m, d, y)
                scheduleTick()
            }
        }
        return true
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        // Height = 2 * DATE_REEL.radius * DATE_REEL.row = 2 * 3.36 * 36 = 242dp (compact 228dp with tight top/bottom)
        val w = dp(310f).toInt()
        val h = dp(228f).toInt()
        setMeasuredDimension(resolveSize(w, widthMeasureSpec), resolveSize(h, heightMeasureSpec))
    }

    private fun drawDrumRows(canvas: Canvas, inLensBand: Boolean) {
        val p = GlassConfig.palette
        val rowH = dp(36f)
        val drumR = radiusRows * rowH
        val eyeD = depthRadii * drumR
        val colW = width / 3f
        val cy = height * 0.5f
        textPaint.getFontMetrics(fontMetrics)
        val baselineOff = -(fontMetrics.ascent + fontMetrics.descent) * 0.5f
        val span = if (inLensBand) 2 else sideRows

        for (c in 0..2) {
            val colCx = colW * (c + 0.5f)
            val pos = springs[c].x
            val base = pos.roundToInt()
            for (k in -span..span) {
                val idx = base + k
                val label = labelAt(c, idx)
                if (label.isEmpty()) continue
                val off = idx - pos
                val theta = off * rowAngleRad
                if (abs(theta) >= (PI * 0.5 - 0.01)) continue

                val cosT = cos(theta.toDouble()).toFloat()
                val sinT = sin(theta.toDouble()).toFloat()
                val persp = eyeD / (eyeD + drumR * (1f - cosT))
                val y = cy + drumR * sinT
                val sx = persp
                val sy = (persp * cosT).coerceAtLeast(0.05f)
                val alpha = if (inLensBand) 1f else cosT.toDouble().pow(fadeExp.toDouble()).toFloat().coerceIn(0f, 1f)
                if (alpha <= 0.01f) continue

                textPaint.color = withAlpha(if (inLensBand) p.text else p.textMuted, alpha)
                canvas.save()
                canvas.translate(colCx, y)
                canvas.scale(sx, sy)
                canvas.drawText(label, 0f, baselineOff, textPaint)
                canvas.restore()
            }
        }
    }

    override fun onDraw(canvas: Canvas) {
        if (width <= 0 || height <= 0) return
        val p = GlassConfig.palette
        if (cachedBandW != width || cachedBandH != height) {
            cachedBandW = width
            cachedBandH = height
            val rowH = dp(36f)
            val cy = height * 0.5f
            val bandInset = dp(6f)
            val bandR = dp(12f)
            bandRect.set(bandInset, cy - rowH * 0.5f, width - bandInset, cy + rowH * 0.5f)
            bandPath.reset()
            bandPath.addRoundRect(bandRect, bandR, bandR, Path.Direction.CW)
        }

        // 1. Quiet flat selection band across all 3 reels (`bg-black/[0.05]` / `dark:bg-white/[0.10]`)
        bandPaint.color = if (p.isDark) withAlpha(Color.WHITE, 0.10f) else withAlpha(Color.BLACK, 0.055f)
        canvas.drawPath(bandPath, bandPaint)

        // 2. Outer 3D drum rows (clipped outside the band so center rows don't double-paint)
        canvas.save()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            canvas.clipOutPath(bandPath)
        } else {
            @Suppress("DEPRECATION")
            canvas.clipPath(bandPath, Region.Op.DIFFERENCE)
        }
        drawDrumRows(canvas, inLensBand = false)
        canvas.restore()

        // 3. Sharp full-contrast copy inside the selection band (`reel.lens` in `glass-date-reel.tsx:303`)
        canvas.save()
        canvas.clipPath(bandPath)
        drawDrumRows(canvas, inLensBand = true)
        canvas.restore()
    }
}
