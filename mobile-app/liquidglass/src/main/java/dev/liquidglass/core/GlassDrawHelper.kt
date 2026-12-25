package dev.liquidglass.core

import android.graphics.BitmapShader
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.RuntimeShader
import android.graphics.Shader
import android.os.Build
import android.os.Looper
import kotlin.math.hypot

data class GlassDrawParams(
    val viewWidth: Float,
    val viewHeight: Float,
    val centerX: Float,
    val centerY: Float,
    val halfW: Float,
    val halfH: Float,
    val stretchX: Float = 1f,
    val stretchY: Float = 1f,
    val cornerRadius: Float,
    val density: Float,
    val surface: GlassSurface = GlassConfig.defaultSurface,
    val material: GlassMaterial = GlassMaterial.CLEAR,
    val tintColor: Int = Color.TRANSPARENT,
    val tintMix: Float = 0f,
    val optics: GlassOptics = GlassOptics.forSurface(surface),
    val palette: GlassPalette = GlassConfig.palette,
    val lightDirX: Float = 0.55f,
    val lightDirY: Float = -0.83f,
    val lightMix: Float = 0.0f,
    val pointerX: Float = 0f,
    val pointerY: Float = 0f,
    val pointerRadius: Float = 120f,
    val pointerStrength: Float = 0f,
    val shadowOffset: Float = 7f,
    val shadowSoft: Float = 2.2f,
    val shadowOpacity: Float = 0.012f,
    val backFallbackColor: Int? = null,
    val frostCover: Float = 0f,
    val frostCenterColor: Int? = null,
    val frostEdgeColor: Int? = null,
    val useControlSurface: Boolean = false,
    val floating: Boolean = false,
    val squircle: Boolean = false
)

class GlassRenderer {
    private var lensShader: RuntimeShader? = null
    private var lensShaderInitialized: Boolean = false
    private var metaballShader: RuntimeShader? = null
    private var metaballShaderInitialized: Boolean = false
    private val shaderPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val fallbackPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val strokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }
    private val shadowPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val rect = RectF()
    private val fallbackRect = RectF()
    private val shadowRect = RectF()

    // Cached fallback gradients (avoids per-frame LinearGradient/RadialGradient allocations during
    // software ROI backdrop capture and on API 26–32).
    private var cachedFillShader: LinearGradient? = null
    private var cachedFillTop: Float = Float.NaN
    private var cachedFillBottom: Float = Float.NaN
    private var cachedFillColor: Int = 0
    private var cachedFillDark: Boolean = false
    private val fillColors = IntArray(2)
    private val fillStops = floatArrayOf(0f, 1f)

    private var cachedRimShader: LinearGradient? = null
    private var cachedRimTop: Float = Float.NaN
    private var cachedRimBottom: Float = Float.NaN
    private var cachedRimDark: Boolean = false
    private val rimColors = IntArray(3)
    private val rimStops = floatArrayOf(0f, 0.48f, 1f)

    private var cachedPointerShader: RadialGradient? = null
    private var cachedPointerX: Float = Float.NaN
    private var cachedPointerY: Float = Float.NaN
    private var cachedPointerR: Float = Float.NaN
    private var cachedPointerColor: Int = 0

    private fun getOrCreateLensShader(): RuntimeShader? {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (isMainThread()) return getSharedLensShader()
            if (!lensShaderInitialized) {
                lensShaderInitialized = true
                lensShader = try { GlassShaders.createLensShader() } catch (_: Throwable) { null }
            }
            return lensShader
        }
        return null
    }

    private fun getOrCreateMetaballShader(): RuntimeShader? {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (isMainThread()) return getSharedMetaballShader()
            if (!metaballShaderInitialized) {
                metaballShaderInitialized = true
                metaballShader = try { GlassShaders.createMetaballShader() } catch (_: Throwable) { null }
            }
            return metaballShader
        }
        return null
    }

    val isUsingAgsl: Boolean
        get() = if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) {
            false
        } else if (isMainThread() && sharedLensInitialized) {
            sharedLensShader != null
        } else if (lensShaderInitialized) {
            lensShader != null
        } else {
            true
        }

    /** Single-texture convenience overload for self-contained controls (`GlassTabs`, `GlassSlider`, etc.). */
    fun drawLens(canvas: Canvas, params: GlassDrawParams, backdropShader: BitmapShader?) {
        val pair = backdropShader?.let { GlassBackdropLayout.BackdropPair(it, it, isFullScreen = false) }
        drawLens(canvas, params, pair)
    }

    /** Dual-texture render using exact `glass-surface.tsx` / `engine.ts` `faceGlass` & kit lighting constants. */
    fun drawLens(canvas: Canvas, params: GlassDrawParams, pair: GlassBackdropLayout.BackdropPair?) {
        val w = params.viewWidth
        val h = params.viewHeight
        if (w <= 0f || h <= 0f || params.halfW <= 0f || params.halfH <= 0f) return

        if (pair != null && canvas.isHardwareAccelerated && Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val shader = getOrCreateLensShader()
            if (shader != null) {
                val d = params.density.coerceAtLeast(1f)
                val p = params.palette
                val o = params.optics
                val isDark = p.isDark
                val isClear = params.surface == GlassSurface.CLEAR
                val isHybrid = params.surface == GlassSurface.HYBRID
                val isLiquid = params.surface == GlassSurface.LIQUID
                val isSolidTint = params.material == GlassMaterial.TINTED && params.tintColor != Color.TRANSPARENT

                // Apply stretch directly to half-size (glass-layer.tsx:1068) so local coords stay 1:1
                val scaledHalfW = (params.halfW * params.stretchX).coerceAtLeast(1f)
                val scaledHalfH = (params.halfH * params.stretchY).coerceAtLeast(1f)
                val minStretch = minOf(params.stretchX, params.stretchY).coerceAtLeast(0.05f)
                val scaledRadius = (params.cornerRadius * minStretch).coerceAtMost(minOf(scaledHalfW, scaledHalfH))
                val shorterDp = maxOf(1f, minOf(scaledHalfW, scaledHalfH) * 2f / d)

                // Exact constants from `glass-surface.tsx`
                val lift = if (isClear || isLiquid) 0f else if (isDark) 30f / 255f else 128f / 255f
                val gain = when {
                    isClear || isLiquid -> 1f
                    isHybrid && isDark -> 0.62f
                    isDark -> 0.83f
                    else -> 0.55f
                }
                val curve = when {
                    isClear || isLiquid -> 0f
                    isHybrid && isDark -> 0.34f
                    isDark -> 0.405f
                    else -> 0.06f
                }
                val sat = if (isClear || isLiquid) 1f else if (isDark) 1.3f else 1.2f
                val baseShine = when {
                    isClear -> if (isDark) 0.22f else 0.165f
                    else -> if (isDark) 0.275f else 0.198f
                }
                val shine = if (isHybrid && !isDark) baseShine * 1.5f else baseShine
                val sheen = if (isDark) 0.0825f else 0.099f
                val hairA = when {
                    isSolidTint || isLiquid || (isHybrid && isDark) -> 0.0f
                    isClear -> 0.34f
                    else -> if (isDark) 0.46f else 0.38f
                }
                val hairCap = if (isDark) 0.0f else 0.3f

                // Exact `engine.ts:3313` follow encoding:
                // < -0.5 => kitLight (-1 - lightMix) for LIQUID, TINTED, and Dark HYBRID;
                // >= 0   => faceFinish lean (HYBRID light leans with pointer, FROSTED/CLEAR stay overhead 0).
                val lightMix = params.lightMix.coerceIn(0f, 1f)
                val follow = when {
                    isSolidTint || isLiquid || (isHybrid && isDark) -> -1.0f - lightMix
                    isHybrid && !isDark -> lightMix
                    else -> 0.0f
                }

                // Exact `faceOf` bend parameters (`glass-surface.tsx:139-140`)
                val useFace = !isLiquid && !isSolidTint
                val faceBezelPx = if (useFace) minOf(20f, shorterDp * (if (isClear) 0.36f else 0.25f)) * d else 0f
                val facePullShare = if (useFace) minOf(if (isClear) 1.3f else 1.0f, 120f / shorterDp) else 0f
                val faceSplit = if (isClear) 0.22f else 0f
                val spillEnable = if (pair.isFullScreen) 1f else 0f

                val frostMix = when {
                    isClear || isLiquid -> 0f
                    isHybrid -> 1f
                    else -> o.frostAmount.coerceIn(0f, 1f)
                }

                val fallbackColor = params.backFallbackColor ?: if (params.useControlSurface) p.controlSurface else p.surface
                val tintSrc = if (params.tintColor != Color.TRANSPARENT) params.tintColor else p.accent
                val fcSrc = params.frostCenterColor ?: p.frostCenter
                val feSrc = params.frostEdgeColor ?: p.frostEdge

                val effectiveTintMix = if (isSolidTint) 0f else params.tintMix.coerceIn(0f, 1f)
                val lightLen = hypot(params.lightDirX.toDouble(), params.lightDirY.toDouble()).toFloat().coerceAtLeast(0.001f)

                val shOffDp = if (params.floating) 8f else params.shadowOffset
                val shSoftDp = if (params.floating) 24f else params.shadowSoft
                val shOp = if (params.floating) {
                    if (isDark) 0.18f else 0.12f
                } else {
                    params.shadowOpacity.coerceIn(0f, 0.35f)
                }

                shader.setInputShader("uBack", pair.sharp)
                shader.setInputShader("uFrostBack", pair.frost)
                shader.setFloatUniform("uSize", w, h)
                shader.setFloatUniform("uCenter", params.centerX, params.centerY)
                shader.setFloatUniform("uHalf", scaledHalfW, scaledHalfH)
                shader.setFloatUniform("uRadius", scaledRadius)
                shader.setFloatUniform("uUnit", d)
                shader.setFloatUniform("uBevel", (o.bevelDp * d).coerceAtLeast(4f))
                shader.setFloatUniform("uRefract", o.refractionDp * d)
                shader.setFloatUniform("uMag", o.magnification)
                shader.setFloatUniform("uDisp", o.dispersion)
                shader.setFloatUniform(
                    "uSurface",
                    Color.red(fallbackColor) / 255f,
                    Color.green(fallbackColor) / 255f,
                    Color.blue(fallbackColor) / 255f
                )
                shader.setFloatUniform("uFrostMix", frostMix)
                shader.setFloatUniform("uFaceTone", lift, gain, curve)
                shader.setFloatUniform("uSaturation", sat)
                shader.setFloatUniform("uFaceLight", shine, sheen)
                shader.setFloatUniform("uHairline", hairA, hairCap)
                shader.setFloatUniform("uFollow", follow)
                shader.setFloatUniform("uLightDir", params.lightDirX / lightLen, params.lightDirY / lightLen)
                shader.setFloatUniform(
                    "uTint",
                    Color.red(tintSrc) / 255f,
                    Color.green(tintSrc) / 255f,
                    Color.blue(tintSrc) / 255f
                )
                shader.setFloatUniform("uTintMix", effectiveTintMix)
                shader.setFloatUniform("uSolidTint", if (isSolidTint) 1f else 0f)
                shader.setFloatUniform(
                    "uLight",
                    params.pointerX,
                    params.pointerY,
                    params.pointerRadius.coerceAtLeast(16f),
                    params.pointerStrength.coerceIn(0f, 1f)
                )
                shader.setFloatUniform("uShSoft", (shSoftDp * d).coerceAtLeast(1f))
                shader.setFloatUniform("uShOff", shOffDp * d)
                shader.setFloatUniform("uShOp", shOp)
                shader.setFloatUniform("uIsDark", if (isDark) 1f else 0f)
                shader.setFloatUniform("uFaceBend", faceBezelPx, facePullShare, faceSplit, spillEnable)
                shader.setFloatUniform("uKitOptics", o.rimIntensity, o.innerShade, o.topReflection, o.caustic)
                shader.setFloatUniform(
                    "uFrostCenter",
                    Color.red(fcSrc) / 255f,
                    Color.green(fcSrc) / 255f,
                    Color.blue(fcSrc) / 255f
                )
                shader.setFloatUniform(
                    "uFrostEdge",
                    Color.red(feSrc) / 255f,
                    Color.green(feSrc) / 255f,
                    Color.blue(feSrc) / 255f
                )
                shader.setFloatUniform("uFrostCover", params.frostCover.coerceIn(0f, 1f))
                shader.setFloatUniform("uSquircle", if (params.squircle) 1f else 0f)

                shaderPaint.shader = shader
                canvas.drawRect(0f, 0f, w, h, shaderPaint)
                return
            }
        }

        drawFallbackLens(canvas, params)
    }

    /** Single-texture overload for `drawMetaball`. */
    fun drawMetaball(
        canvas: Canvas,
        viewW: Float,
        viewH: Float,
        bodyCx: Float,
        bodyCy: Float,
        bodyHx: Float,
        bodyHy: Float,
        bodyR: Float,
        drop1: FloatArray,
        drop2: FloatArray,
        drop3: FloatArray,
        smoothPx: Float,
        density: Float,
        surface: GlassSurface,
        tintColor: Int,
        tintMix: Float,
        pointerX: Float,
        pointerY: Float,
        pointerStrength: Float,
        backdropShader: BitmapShader?
    ) {
        val pair = backdropShader?.let { GlassBackdropLayout.BackdropPair(it, it, isFullScreen = false) }
        drawMetaball(
            canvas, viewW, viewH, bodyCx, bodyCy, bodyHx, bodyHy, bodyR,
            drop1, drop2, drop3, smoothPx, density, surface, tintColor, tintMix,
            pointerX, pointerY, pointerStrength, pair
        )
    }

    fun drawMetaball(
        canvas: Canvas,
        viewW: Float,
        viewH: Float,
        bodyCx: Float,
        bodyCy: Float,
        bodyHx: Float,
        bodyHy: Float,
        bodyR: Float,
        drop1: FloatArray,
        drop2: FloatArray,
        drop3: FloatArray,
        smoothPx: Float,
        density: Float,
        surface: GlassSurface,
        tintColor: Int,
        tintMix: Float,
        pointerX: Float,
        pointerY: Float,
        pointerStrength: Float,
        pair: GlassBackdropLayout.BackdropPair?
    ) {
        val d = density.coerceAtLeast(1f)
        val p = GlassConfig.palette
        val o = GlassOptics.forSurface(surface)
        val isDark = p.isDark
        val isClear = surface == GlassSurface.CLEAR
        val isHybrid = surface == GlassSurface.HYBRID
        val isLiquid = surface == GlassSurface.LIQUID
        val isSolidTint = tintColor != Color.TRANSPARENT && tintMix >= 0.72f
        if (pair != null && canvas.isHardwareAccelerated && Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val shader = getOrCreateMetaballShader()
            if (shader != null) {
                val shorterDp = maxOf(1f, minOf(bodyHx, bodyHy) * 2f / d)
                val panelT = ((shorterDp - 64f) / 96f).coerceIn(0f, 1f)

                val lift = if (isClear || isLiquid) 0f else if (isDark) 30f / 255f else 128f / 255f
                val gain = when {
                    isClear || isLiquid -> 1f
                    isHybrid && isDark -> 0.62f
                    isDark -> 0.83f
                    else -> 0.55f
                }
                val curve = when {
                    isClear || isLiquid -> 0f
                    isHybrid && isDark -> 0.34f
                    isDark -> 0.405f
                    else -> 0.06f
                }
                val sat = if (isClear || isLiquid) 1f else if (isDark) 1.3f else 1.2f
                val baseShine = when {
                    isClear -> if (isDark) 0.22f else 0.165f
                    else -> if (isDark) 0.275f else 0.198f
                }
                val shine = if (isHybrid && !isDark) baseShine * 1.5f else baseShine
                val sheen = if (isDark) 0.0825f else 0.099f
                val hairA = when {
                    isSolidTint || isLiquid || (isHybrid && isDark) -> 0.0f
                    isClear -> 0.34f
                    else -> if (isDark) 0.46f else 0.38f
                }
                val hairCap = if (isDark) 0.0f else 0.3f

                val dxL = pointerX - bodyCx
                val dyL = pointerY - bodyCy
                val lenL = hypot(dxL.toDouble(), dyL.toDouble()).toFloat()
                val ldx = if (pointerStrength > 0.01f && lenL > 2f) dxL / lenL else 0.55f
                val ldy = if (pointerStrength > 0.01f && lenL > 2f) dyL / lenL else -0.83f
                val activeMix = if (pointerStrength > 0.01f) (pointerStrength / 0.25f).coerceIn(0f, 1f) else 0f
                val follow = when {
                    isSolidTint || isLiquid || (isHybrid && isDark) -> -1.0f - activeMix
                    isHybrid && !isDark -> activeMix
                    else -> 0.0f
                }

                val useFace = !isLiquid && !isSolidTint
                val faceBezelPx = if (useFace) minOf(20f, shorterDp * (if (isClear) 0.36f else 0.25f)) * d else 0f
                val facePullShare = if (useFace) minOf(if (isClear) 1.3f else 1.0f, 120f / shorterDp) else 0f
                val faceSplit = if (isClear) 0.22f else 0f
                val spillEnable = if (pair.isFullScreen) 1f else 0f

                val frostMix = when {
                    isClear || isLiquid -> 0f
                    isHybrid -> 1f
                    else -> o.frostAmount.coerceIn(0f, 1f)
                }

                val shOffDp = GlassMath.lerp(7f, 8f, panelT)
                val shSoftDp = GlassMath.lerp(2.2f, 12f, panelT)
                val shOp = GlassMath.lerp(if (isDark) 0.06f else 0.012f, if (isDark) 0.14f else 0.06f, panelT)

                val surfSrc = p.surface
                val tintSrc = if (tintColor != Color.TRANSPARENT) tintColor else p.accent
                val lightRadius = (maxOf(bodyHx, bodyHy) * 2f * GlassLightSpec.SIZE_RATIO).coerceIn(36f * d, 180f * d)

                shader.setInputShader("uBack", pair.sharp)
                shader.setInputShader("uFrostBack", pair.frost)
                shader.setFloatUniform("uSize", viewW, viewH)
                shader.setFloatUniform("uUnit", d)
                shader.setFloatUniform("uBody", bodyCx, bodyCy, bodyHx, bodyHy)
                shader.setFloatUniform("uBodyR", bodyR)
                shader.setFloatUniform("uDrop1", drop1[0], drop1[1], drop1[2], drop1[3])
                shader.setFloatUniform("uDrop2", drop2[0], drop2[1], drop2[2], drop2[3])
                shader.setFloatUniform("uDrop3", drop3[0], drop3[1], drop3[2], drop3[3])
                shader.setFloatUniform("uSmooth", smoothPx)
                shader.setFloatUniform("uBevel", (o.bevelDp * d).coerceAtLeast(4f))
                shader.setFloatUniform("uRefract", o.refractionDp * d)
                shader.setFloatUniform("uDisp", o.dispersion)
                shader.setFloatUniform(
                    "uSurface",
                    Color.red(surfSrc) / 255f,
                    Color.green(surfSrc) / 255f,
                    Color.blue(surfSrc) / 255f
                )
                shader.setFloatUniform("uFrostMix", frostMix)
                shader.setFloatUniform("uFaceTone", lift, gain, curve)
                shader.setFloatUniform("uSaturation", sat)
                shader.setFloatUniform("uFaceLight", shine, sheen)
                shader.setFloatUniform("uHairline", hairA, hairCap)
                shader.setFloatUniform("uFollow", follow)
                shader.setFloatUniform(
                    "uTint",
                    Color.red(tintSrc) / 255f,
                    Color.green(tintSrc) / 255f,
                    Color.blue(tintSrc) / 255f
                )
                shader.setFloatUniform("uTintMix", if (isSolidTint) 0f else tintMix.coerceIn(0f, 1f))
                shader.setFloatUniform("uSolidTint", if (isSolidTint) 1f else 0f)
                shader.setFloatUniform("uLightDir", ldx, ldy)
                shader.setFloatUniform("uLight", pointerX, pointerY, lightRadius, pointerStrength.coerceIn(0f, 1f))
                shader.setFloatUniform("uIsDark", if (isDark) 1f else 0f)
                shader.setFloatUniform("uShOff", shOffDp * d)
                shader.setFloatUniform("uShSoft", (shSoftDp * d).coerceAtLeast(1f))
                shader.setFloatUniform("uShOp", shOp)
                shader.setFloatUniform("uFaceBend", faceBezelPx, facePullShare, faceSplit, spillEnable)
                shader.setFloatUniform("uKitOptics", o.rimIntensity, o.innerShade, o.topReflection, o.caustic)
                shaderPaint.shader = shader
                canvas.drawRect(0f, 0f, viewW, viewH, shaderPaint)
                return
            }
        }

        // Refined API 26–32 fallback
        fun drawCapsule(cx: Float, cy: Float, hx: Float, hy: Float, r: Float) {
            if (hx <= 0.5f || hy <= 0.5f) return
            drawFallbackLens(
                canvas,
                GlassDrawParams(
                    viewWidth = viewW,
                    viewHeight = viewH,
                    centerX = cx,
                    centerY = cy,
                    halfW = hx,
                    halfH = hy,
                    cornerRadius = r,
                    density = d,
                    surface = surface,
                    material = if (isSolidTint) GlassMaterial.TINTED else GlassMaterial.CLEAR,
                    tintColor = tintColor,
                    tintMix = tintMix,
                    shadowOffset = 5f,
                    shadowSoft = 6f,
                    shadowOpacity = if (p.isDark) 0.14f else 0.035f
                )
            )
        }
        drawCapsule(bodyCx, bodyCy, bodyHx, bodyHy, bodyR)
        if (drop1[2] > 1f && drop1[3] > 1f) {
            drawCapsule(drop1[0], drop1[1], drop1[2], drop1[3], minOf(drop1[2], drop1[3]))
        }
        if (drop2[2] > 1f && drop2[3] > 1f) {
            drawCapsule(drop2[0], drop2[1], drop2[2], drop2[3], minOf(drop2[2], drop2[3]))
        }
        if (drop3[2] > 1f && drop3[3] > 1f) {
            drawCapsule(drop3[0], drop3[1], drop3[2], drop3[3], minOf(drop3[2], drop3[3]))
        }
    }

    private fun drawFallbackLens(canvas: Canvas, params: GlassDrawParams) {
        val d = params.density.coerceAtLeast(1f)
        val hw = params.halfW * params.stretchX
        val hh = params.halfH * params.stretchY
        val r = (params.cornerRadius * minOf(params.stretchX, params.stretchY)).coerceAtMost(minOf(hw, hh))
        fallbackRect.set(params.centerX - hw, params.centerY - hh, params.centerX + hw, params.centerY + hh)
        val p = params.palette

        // Soft multi-ring ambient drop shadow (works identically on HW-accelerated API 26-37 without setShadowLayer bleed)
        if (params.shadowOpacity > 0.004f) {
            shadowPaint.shader = null
            shadowPaint.style = Paint.Style.FILL
            val offY = (params.shadowOffset * d * 0.45f).coerceAtMost(8f * d)
            val spread = (params.shadowSoft * d * 0.35f).coerceIn(1.5f * d, 8f * d)
            val baseA = (params.shadowOpacity * 0.45f).coerceAtMost(0.14f)
            for (ring in 2 downTo 0) {
                val expand = spread * (ring + 1) / 3f
                val alpha = baseA * ((3 - ring) / 6f)
                shadowRect.set(
                    fallbackRect.left - expand * 0.5f,
                    fallbackRect.top + offY - expand * 0.25f,
                    fallbackRect.right + expand * 0.5f,
                    fallbackRect.bottom + offY + expand * 0.75f
                )
                shadowPaint.color = withAlpha(Color.BLACK, alpha)
                canvas.drawRoundRect(shadowRect, r + expand * 0.4f, r + expand * 0.4f, shadowPaint)
            }
        }

        val baseFill = if (params.frostCover > 0.5f) {
            params.frostCenterColor ?: p.frostCenter
        } else if (params.material == GlassMaterial.TINTED && params.tintColor != Color.TRANSPARENT) {
            params.tintColor
        } else if (params.tintMix > 0.01f && params.tintColor != Color.TRANSPARENT) {
            blendColor(
                withAlpha(if (p.isDark) Color.rgb(34, 36, 42) else Color.WHITE, if (p.isDark) 0.76f else 0.78f),
                withAlpha(params.tintColor, 0.88f),
                params.tintMix
            )
        } else {
            val a = when (params.surface) {
                GlassSurface.CLEAR -> if (p.isDark) 0.28f else 0.46f
                GlassSurface.LIQUID -> if (p.isDark) 0.36f else 0.58f
                GlassSurface.HYBRID -> if (p.isDark) 0.68f else 0.78f
                GlassSurface.FROSTED -> if (p.isDark) 0.74f else 0.84f
            }
            withAlpha(if (p.isDark) Color.rgb(34, 36, 42) else Color.WHITE, a)
        }

        val fillTop = fallbackRect.top
        val fillBottom = fallbackRect.bottom
        var fillShader = cachedFillShader
        if (fillShader == null ||
            cachedFillTop != fillTop ||
            cachedFillBottom != fillBottom ||
            cachedFillColor != baseFill ||
            cachedFillDark != p.isDark
        ) {
            fillColors[0] = blendColor(baseFill, Color.WHITE, if (p.isDark) 0.08f else 0.20f)
            fillColors[1] = baseFill
            fillShader = LinearGradient(
                0f, fillTop, 0f, fillBottom,
                fillColors,
                fillStops,
                Shader.TileMode.CLAMP
            )
            cachedFillShader = fillShader
            cachedFillTop = fillTop
            cachedFillBottom = fillBottom
            cachedFillColor = baseFill
            cachedFillDark = p.isDark
        }
        fallbackPaint.shader = fillShader
        canvas.drawRoundRect(fallbackRect, r, r, fallbackPaint)

        if (params.pointerStrength > 0.01f) {
            val ptrX = params.centerX + params.pointerX
            val ptrY = params.centerY + params.pointerY
            val ptrR = params.pointerRadius.coerceAtLeast(24f)
            val ptrColor = withAlpha(Color.WHITE, (params.pointerStrength * 0.45f).coerceAtMost(0.35f))
            var ptrShader = cachedPointerShader
            if (ptrShader == null ||
                cachedPointerX != ptrX ||
                cachedPointerY != ptrY ||
                cachedPointerR != ptrR ||
                cachedPointerColor != ptrColor
            ) {
                ptrShader = RadialGradient(
                    ptrX, ptrY, ptrR, ptrColor, Color.TRANSPARENT, Shader.TileMode.CLAMP
                )
                cachedPointerShader = ptrShader
                cachedPointerX = ptrX
                cachedPointerY = ptrY
                cachedPointerR = ptrR
                cachedPointerColor = ptrColor
            }
            fallbackPaint.shader = ptrShader
            canvas.drawRoundRect(fallbackRect, r, r, fallbackPaint)
        }

        // 1) Crisp top-specular rim sheen (replaces flat uniform stroke)
        val strokeW = (1.0f * d).coerceAtLeast(1f)
        strokePaint.strokeWidth = strokeW
        rect.set(fallbackRect)
        val inset = strokeW * 0.5f
        rect.inset(inset, inset)
        val innerR = (r - inset).coerceAtLeast(0f)
        val rimTop = rect.top
        val rimBottom = rect.bottom
        var rimShader = cachedRimShader
        if (rimShader == null ||
            cachedRimTop != rimTop ||
            cachedRimBottom != rimBottom ||
            cachedRimDark != p.isDark
        ) {
            rimColors[0] = withAlpha(Color.WHITE, if (p.isDark) 0.28f else 0.55f)
            rimColors[1] = withAlpha(Color.WHITE, if (p.isDark) 0.05f else 0.08f)
            rimColors[2] = withAlpha(Color.WHITE, if (p.isDark) 0.14f else 0.24f)
            rimShader = LinearGradient(
                0f, rimTop, 0f, rimBottom,
                rimColors,
                rimStops,
                Shader.TileMode.CLAMP
            )
            cachedRimShader = rimShader
            cachedRimTop = rimTop
            cachedRimBottom = rimBottom
            cachedRimDark = p.isDark
        }
        strokePaint.shader = rimShader
        canvas.drawRoundRect(rect, innerR, innerR, strokePaint)

        // 2) Subtle outer dark hairline (matches faceHairline in light mode)
        if (!p.isDark && params.material != GlassMaterial.TINTED) {
            strokePaint.shader = null
            strokePaint.strokeWidth = (0.85f * d).coerceAtLeast(1f)
            strokePaint.color = withAlpha(Color.BLACK, 0.09f)
            canvas.drawRoundRect(fallbackRect, r, r, strokePaint)
        }
    }

    companion object {
        // Main-thread singleton RuntimeShaders: eliminates repeated ~5ms/view SkSL compiles on tab
        // switches. Skia snapshots uniforms at canvas.drawRect() time, so sharing 1 compiled shader
        // across UI-thread draws is 100% thread- and state-safe.
        private var sharedLensShader: RuntimeShader? = null
        private var sharedLensInitialized: Boolean = false
        private var sharedMetaballShader: RuntimeShader? = null
        private var sharedMetaballInitialized: Boolean = false

        private fun isMainThread(): Boolean = try {
            Looper.myLooper() === Looper.getMainLooper()
        } catch (_: Throwable) {
            false
        }

        private fun getSharedLensShader(): RuntimeShader? {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                if (!sharedLensInitialized) {
                    sharedLensInitialized = true
                    sharedLensShader = try { GlassShaders.createLensShader() } catch (_: Throwable) { null }
                }
                return sharedLensShader
            }
            return null
        }

        private fun getSharedMetaballShader(): RuntimeShader? {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                if (!sharedMetaballInitialized) {
                    sharedMetaballInitialized = true
                    sharedMetaballShader = try { GlassShaders.createMetaballShader() } catch (_: Throwable) { null }
                }
                return sharedMetaballShader
            }
            return null
        }
    }
}
