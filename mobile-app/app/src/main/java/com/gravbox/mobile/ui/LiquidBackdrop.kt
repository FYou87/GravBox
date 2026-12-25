package com.gravbox.mobile.ui

import android.graphics.RenderEffect as AndroidRenderEffect
import android.graphics.RuntimeShader
import android.graphics.Shader
import android.os.Build
import androidx.annotation.RequiresApi
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.CornerBasedShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Stable
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.composed
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.addOutline
import androidx.compose.ui.graphics.asComposeRenderEffect
import androidx.compose.ui.graphics.drawOutline
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.clipPath
import androidx.compose.ui.graphics.drawscope.inset
import androidx.compose.ui.graphics.drawscope.translate
import androidx.compose.ui.graphics.layer.GraphicsLayer
import androidx.compose.ui.graphics.layer.drawLayer
import androidx.compose.ui.graphics.rememberGraphicsLayer
import androidx.compose.ui.layout.LayoutCoordinates
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInWindow
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import kotlin.math.roundToInt

// ---------------------------------------------------------------------------------------------
// Real-time GPU Liquid Glass Backdrop Engine (Android 13+ / API 33+ AGSL RuntimeShader)
//
// Captures underlying layers into offscreen GraphicsLayers, applies hardware Gaussian blur +
// SDF rounded-rect Snell's-law convex lens refraction + 7-spectrum chromatic dispersion +
// directional 45-degree Fresnel specular rim & inner meniscus depth.
// Falls back cleanly to crystal multi-layer translucent optics on API 26-32.
// ---------------------------------------------------------------------------------------------

@Stable
class LiquidBackdropState internal constructor(
    val graphicsLayer: GraphicsLayer,
) {
    var coordinates: LayoutCoordinates? by mutableStateOf(null)
}

@Stable
class ScrollInvalidationHub {
    var tick: Int by mutableIntStateOf(0)
        private set

    fun notifyScrolled(scrollPx: Int) {
        if (tick != scrollPx) {
            tick = scrollPx
        }
    }
}

val LocalBgBackdrop = compositionLocalOf<LiquidBackdropState?> { null }
val LocalContentBackdrop = compositionLocalOf<LiquidBackdropState?> { null }
val LocalScrollHub = compositionLocalOf<ScrollInvalidationHub?> { null }

@Composable
fun rememberLiquidBackdrop(): LiquidBackdropState {
    val layer = rememberGraphicsLayer()
    return remember(layer) { LiquidBackdropState(layer) }
}

/**
 * Records this composable subtree into [state] so sibling foreground Liquid Glass controls
 * can sample, blur, refract, and disperse it in real time on the GPU.
 *
 * IMPORTANT: Never place a consumer of [state] inside its own [liquidBackdropSource];
 * keep source and glass overlay as siblings inside a parent Box.
 */
fun Modifier.liquidBackdropSource(
    state: LiquidBackdropState,
    observeScroll: Boolean = false,
    invalidationKey: (() -> Int)? = null,
): Modifier = composed {
    val scrollHub = if (observeScroll) LocalScrollHub.current else null
    this
        .onGloballyPositioned { coords ->
            if (coords.isAttached) {
                state.coordinates = coords
            }
        }
        .drawWithContent {
            @Suppress("UNUSED_VARIABLE")
            val tick = scrollHub?.tick ?: 0
            @Suppress("UNUSED_VARIABLE")
            val customTick = invalidationKey?.invoke() ?: 0
            if (size.width >= 2f && size.height >= 2f) {
                state.graphicsLayer.record {
                    this@drawWithContent.drawContent()
                }
                drawLayer(state.graphicsLayer)
            } else {
                drawContent()
            }
        }
}

/**
 * AGSL GPU shader for physical Liquid Glass optics (Android 13+ / API 33+):
 * - Rounded-rectangle Signed Distance Field (SDF) + safe outward gradient (Adreno NaN-free)
 * - Convex curved-bezel lens refraction (circle-profile Snell displacement)
 * - 7-band spectral chromatic dispersion concentrated on high-curvature edges & corners
 * - Subtle vibrancy boost + translucent crystal tint wash
 * - Directional 45-degree Fresnel specular rim + subtle inner meniscus bevel shadow
 */
private const val LIQUID_GLASS_LENS_AGSL = """
uniform shader content;
uniform float2 size;
uniform float2 offset;
uniform float4 cornerRadii;
uniform float refractionHeight;
uniform float refractionAmount;
uniform float depthEffect;
uniform float chromaticAberration;
uniform float specularStrength;
uniform float4 tintColor;

float radiusAt(float2 p, float4 radii) {
    if (p.x >= 0.0) {
        return (p.y <= 0.0) ? radii.y : radii.z;
    } else {
        return (p.y <= 0.0) ? radii.x : radii.w;
    }
}

float sdRoundedRect(float2 coord, float2 halfSize, float radius) {
    float2 cornerCoord = abs(coord) - (halfSize - float2(radius));
    float outside = length(max(cornerCoord, float2(0.0))) - radius;
    float inside = min(max(cornerCoord.x, cornerCoord.y), 0.0);
    return outside + inside;
}

float2 safeNormalize(float2 v) {
    float len = length(v);
    return (len > 0.0001) ? (v / len) : float2(0.0, 0.0);
}

float2 gradSdRoundedRect(float2 coord, float2 halfSize, float radius) {
    float2 cornerCoord = abs(coord) - (halfSize - float2(radius));
    if (cornerCoord.x >= 0.0 || cornerCoord.y >= 0.0) {
        return sign(coord) * safeNormalize(max(cornerCoord, float2(0.0)));
    } else {
        float gradX = step(cornerCoord.y, cornerCoord.x);
        return sign(coord) * float2(gradX, 1.0 - gradX);
    }
}

float circleMap(float x) {
    float cx = clamp(x, 0.0, 1.0);
    return 1.0 - sqrt(max(0.0, 1.0 - cx * cx));
}

half4 main(float2 coord) {
    float2 halfSize = max(size * 0.5, float2(1.0));
    float2 centeredCoord = (coord + offset) - halfSize;
    float minHalf = min(halfSize.x, halfSize.y);
    float radius = clamp(radiusAt(centeredCoord, cornerRadii), 0.5, max(0.5, minHalf - 0.5));
    float rHeight = clamp(refractionHeight, 1.0, max(1.0, minHalf));

    float sd = sdRoundedRect(centeredCoord, halfSize, radius);
    float insideDist = max(-sd, 0.0);
    float edgeT = clamp(1.0 - insideDist / rHeight, 0.0, 1.0);

    float gradRadius = min(radius * 1.5, minHalf);
    float2 rawGrad = gradSdRoundedRect(centeredCoord, halfSize, gradRadius);
    float2 grad = safeNormalize(rawGrad + depthEffect * safeNormalize(centeredCoord));

    half4 refracted;
    if (insideDist >= rHeight) {
        refracted = content.eval(coord);
    } else {
        float d = circleMap(edgeT) * refractionAmount;
        float2 refractedCoord = coord + d * grad;

        if (chromaticAberration > 0.001) {
            float cornerFactor = clamp(
                abs((centeredCoord.x * centeredCoord.y) / max(halfSize.x * halfSize.y, 1.0)) * 2.0 + 0.35,
                0.0,
                1.6
            );
            float2 disp = d * grad * (chromaticAberration * cornerFactor * 0.32);

            half4 cR = content.eval(refractedCoord + disp);
            half4 cO = content.eval(refractedCoord + disp * 0.666);
            half4 cY = content.eval(refractedCoord + disp * 0.333);
            half4 cG = content.eval(refractedCoord);
            half4 cC = content.eval(refractedCoord - disp * 0.333);
            half4 cB = content.eval(refractedCoord - disp * 0.666);
            half4 cP = content.eval(refractedCoord - disp);

            half4 col = half4(0.0);
            col.r = (cR.r + cO.r + cY.r) / 3.5 + cP.r / 7.0;
            col.g = cO.g / 7.0 + (cY.g + cG.g + cC.g) / 3.5;
            col.b = (cC.b + cB.b + cP.b) / 3.0;
            col.a = (cR.a + cO.a + cY.a + cG.a + cC.a + cB.a + cP.a) / 7.0;
            refracted = col;
        } else {
            refracted = content.eval(refractedCoord);
        }
    }

    // Subtle crystal clarity / vibrancy lift (pure float3 for strict AGSL compiler safety)
    float3 rgb = float3(refracted.rgb);
    float luma = dot(rgb, float3(0.299, 0.587, 0.114));
    rgb = mix(float3(luma), rgb, 1.18);

    // Translucent crystal tint veil
    rgb = mix(rgb, tintColor.rgb, tintColor.a);

    // Directional 45-deg optical rim caustics + curved inner meniscus shadow
    float rimBand = smoothstep(0.48, 1.0, edgeT);
    float fineRim = smoothstep(0.78, 1.0, edgeT);
    float meniscus = smoothstep(0.14, 0.52, edgeT) * (1.0 - smoothstep(0.52, 0.86, edgeT));

    float2 lightDir = float2(-0.7071, -0.7071);
    float ndl = dot(rawGrad, lightDir);
    float primarySpec = pow(max(ndl, 0.0), 1.5) * fineRim;
    float backSpec = pow(max(-ndl, 0.0), 2.1) * fineRim * 0.70;
    float topSheen = clamp(1.0 - ((coord.y + offset.y) / max(size.y, 1.0)) * 2.1, 0.0, 1.0) * 0.16;

    rgb -= float3(meniscus * 0.09 * specularStrength);
    rgb += float3((primarySpec * 0.92 + backSpec * 0.60 + rimBand * 0.12 + topSheen) * specularStrength);

    return half4(clamp(rgb, float3(0.0), float3(1.0)), 1.0);
}
"""

private fun extractCornerRadiiPx(
    shape: Shape,
    size: Size,
    layoutDirection: LayoutDirection,
    density: Density,
): FloatArray {
    val maxR = (size.minDimension * 0.5f).coerceAtLeast(1f)
    if (shape === CircleShape) {
        return floatArrayOf(maxR, maxR, maxR, maxR)
    }
    if (shape is CornerBasedShape) {
        val ltr = layoutDirection == LayoutDirection.Ltr
        val tl = (if (ltr) shape.topStart else shape.topEnd).toPx(size, density).coerceIn(0.5f, maxR)
        val tr = (if (ltr) shape.topEnd else shape.topStart).toPx(size, density).coerceIn(0.5f, maxR)
        val br = (if (ltr) shape.bottomEnd else shape.bottomStart).toPx(size, density).coerceIn(0.5f, maxR)
        val bl = (if (ltr) shape.bottomStart else shape.bottomEnd).toPx(size, density).coerceIn(0.5f, maxR)
        return floatArrayOf(tl, tr, br, bl)
    }
    val fallback = (maxR * 0.4f).coerceIn(1f, maxR)
    return floatArrayOf(fallback, fallback, fallback, fallback)
}

@RequiresApi(Build.VERSION_CODES.TIRAMISU)
private fun buildLiquidRenderEffect(
    shader: RuntimeShader,
    widthPx: Float,
    heightPx: Float,
    padPx: Float,
    cornerRadii: FloatArray,
    refractionHeightPx: Float,
    refractionAmountPx: Float,
    depthEffect: Float,
    chromaticAberration: Float,
    specularStrength: Float,
    tintColor: Color,
    blurRadiusPx: Float,
): AndroidRenderEffect {
    shader.setFloatUniform("size", widthPx, heightPx)
    shader.setFloatUniform("offset", -padPx, -padPx)
    shader.setFloatUniform(
        "cornerRadii",
        cornerRadii[0],
        cornerRadii[1],
        cornerRadii[2],
        cornerRadii[3],
    )
    shader.setFloatUniform("refractionHeight", refractionHeightPx)
    // Negative displacement moves sample point inward toward center = convex magnifying lens
    shader.setFloatUniform("refractionAmount", -refractionAmountPx)
    shader.setFloatUniform("depthEffect", depthEffect)
    shader.setFloatUniform("chromaticAberration", chromaticAberration)
    shader.setFloatUniform("specularStrength", specularStrength)
    shader.setFloatUniform(
        "tintColor",
        tintColor.red,
        tintColor.green,
        tintColor.blue,
        tintColor.alpha,
    )
    val lensEffect = AndroidRenderEffect.createRuntimeShaderEffect(shader, "content")
    return if (blurRadiusPx > 0.6f) {
        val blurEffect = AndroidRenderEffect.createBlurEffect(
            blurRadiusPx,
            blurRadiusPx,
            Shader.TileMode.CLAMP,
        )
        AndroidRenderEffect.createChainEffect(lensEffect, blurEffect)
    } else {
        lensEffect
    }
}

/**
 * Draws a real GPU-accelerated Liquid Glass lens sampling [backdrop] on Android 13+ (API 33+),
 * with an automatic crystal frosted fallback on API 26-32 or when [backdrop] is unavailable.
 */
fun Modifier.liquidGlassLens(
    backdrop: LiquidBackdropState?,
    shape: Shape = CapsuleShape,
    tintColor: Color = GravBoxColors.GlassCrystalVeil,
    blurRadius: Dp = 8.dp,
    refractionHeight: Dp = 14.dp,
    refractionAmount: Dp = 22.dp,
    depthEffect: Float = 0.65f,
    chromaticAberration: Float = 1.0f,
    specularStrength: Float = 1.0f,
    samplePadding: Dp = 14.dp,
    darkGlass: Boolean = false,
    observeScroll: Boolean = true,
): Modifier = composed {
    val localLayer = rememberGraphicsLayer()
    val scrollHub = if (observeScroll) LocalScrollHub.current else null
    var nodeCoords by remember { mutableStateOf<LayoutCoordinates?>(null) }
    val runtimeShader = remember {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            runCatching { RuntimeShader(LIQUID_GLASS_LENS_AGSL) }.getOrNull()
        } else {
            null
        }
    }

    this
        .onGloballyPositioned { coords ->
            if (coords.isAttached) {
                nodeCoords = coords
            }
        }
        .drawWithContent {
            // Read scroll tick strictly inside draw phase -> 0 recomposition, live 120Hz glass updates
            @Suppress("UNUSED_VARIABLE")
            val liveScrollTick = scrollHub?.tick ?: 0

            val w = size.width
            val h = size.height
            if (w < 2f || h < 2f) {
                drawContent()
                return@drawWithContent
            }

            val outline = shape.createOutline(size, layoutDirection, this)
            val clipOutlinePath = Path().apply { addOutline(outline) }

            val src = backdrop
            val srcCoords = src?.coordinates
            val myCoords = nodeCoords
            val canSampleGpu = Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
                runtimeShader != null &&
                src != null &&
                srcCoords != null &&
                srcCoords.isAttached &&
                myCoords != null &&
                myCoords.isAttached &&
                src.graphicsLayer.size.width > 0 &&
                src.graphicsLayer.size.height > 0

            var renderedGpu = false
            if (canSampleGpu && Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                renderedGpu = runCatching {
                    val relOffset = runCatching {
                        srcCoords!!.localPositionOf(myCoords!!, Offset.Zero)
                    }.getOrElse {
                        myCoords!!.positionInWindow() - srcCoords!!.positionInWindow()
                    }

                    val padPx = samplePadding.toPx().coerceIn(4f, 48f)
                    val recW = (w + padPx * 2f).roundToInt().coerceAtLeast(2)
                    val recH = (h + padPx * 2f).roundToInt().coerceAtLeast(2)
                    val radii = extractCornerRadiiPx(shape, size, layoutDirection, this)

                    val effect = buildLiquidRenderEffect(
                        shader = runtimeShader!!,
                        widthPx = w,
                        heightPx = h,
                        padPx = padPx,
                        cornerRadii = radii,
                        refractionHeightPx = refractionHeight.toPx(),
                        refractionAmountPx = refractionAmount.toPx(),
                        depthEffect = depthEffect,
                        chromaticAberration = chromaticAberration,
                        specularStrength = specularStrength,
                        tintColor = tintColor,
                        blurRadiusPx = blurRadius.toPx(),
                    )

                    localLayer.renderEffect = effect.asComposeRenderEffect()
                    localLayer.record(size = IntSize(recW, recH)) {
                        translate(left = padPx - relOffset.x, top = padPx - relOffset.y) {
                            drawLayer(src!!.graphicsLayer)
                        }
                    }

                    clipPath(clipOutlinePath) {
                        translate(left = -padPx, top = -padPx) {
                            drawLayer(localLayer)
                        }
                    }
                    true
                }.getOrDefault(false)
            }

            if (!renderedGpu) {
                // Graceful crystal fallback (API 26-32 or first pre-attach layout frame)
                clipPath(clipOutlinePath) {
                    val topFill = if (darkGlass) {
                        tintColor.copy(alpha = (tintColor.alpha + 0.14f).coerceAtMost(0.92f))
                    } else {
                        Color.White.copy(alpha = (tintColor.alpha + 0.36f).coerceIn(0.62f, 0.88f))
                    }
                    val bottomFill = if (darkGlass) {
                        tintColor.copy(alpha = (tintColor.alpha + 0.22f).coerceAtMost(0.95f))
                    } else {
                        Color(0xFFECEFF6).copy(alpha = (tintColor.alpha + 0.30f).coerceIn(0.56f, 0.84f))
                    }
                    drawRect(Brush.verticalGradient(listOf(topFill, bottomFill)))
                }
            }

            // Crisp foreground content (text / icons)
            drawContent()

            // Crisp micro-specular outer hairline & inner refracted rim to lock optical definition
            val rimPx = 1.dp.toPx()
            val outerBrush = Brush.linearGradient(
                0.0f to Color.White.copy(alpha = if (darkGlass) 0.55f else 0.96f),
                0.38f to Color.White.copy(alpha = if (darkGlass) 0.12f else 0.28f),
                0.68f to Color.Black.copy(alpha = if (darkGlass) 0.28f else 0.08f),
                1.0f to Color.White.copy(alpha = if (darkGlass) 0.34f else 0.72f),
                start = Offset.Zero,
                end = Offset(w, h),
            )
            clipPath(clipOutlinePath) {
                drawOutline(outline = outline, brush = outerBrush, style = Stroke(width = rimPx * 1.8f))
                val innerInset = rimPx * 1.35f
                if (w > innerInset * 4f && h > innerInset * 4f) {
                    inset(innerInset) {
                        val innerOutline = shape.createOutline(size, layoutDirection, this)
                        val innerBrush = Brush.linearGradient(
                            0.0f to Color.White.copy(alpha = if (darkGlass) 0.22f else 0.65f),
                            0.5f to Color.Transparent,
                            1.0f to Color.Black.copy(alpha = if (darkGlass) 0.18f else 0.07f),
                            start = Offset.Zero,
                            end = Offset(size.width, size.height),
                        )
                        drawOutline(
                            outline = innerOutline,
                            brush = innerBrush,
                            style = Stroke(width = rimPx * 0.75f),
                        )
                    }
                }
            }
        }
}

/**
 * Luminous Liquid Glass light-gallery studio backdrop:
 * bright pearl-porcelain base + refined studio caustic light blooms (champagne, quartz-lilac,
 * silver-mint — zero heavy blue) + crisp architectural micro-grid (echoing
 * liquidglass.onemorethink.dev/docs). Parallax-reactive on scroll with zero idle GPU drain.
 */
@Composable
fun LiquidGalleryWallpaper(modifier: Modifier = Modifier) {
    val scrollHub = LocalScrollHub.current

    Canvas(modifier = modifier.fillMaxSize()) {
        val w = size.width
        val h = size.height
        val scrollOffset = ((scrollHub?.tick ?: 0) * 0.18f).coerceIn(0f, h * 0.55f)

        // 1. Clean pearl-porcelain gallery gradient (bright, neutral, zero heavy blue)
        drawRect(
            brush = Brush.verticalGradient(
                0f to GravBoxColors.CanvasTop,
                0.5f to GravBoxColors.Canvas,
                1f to GravBoxColors.CanvasBottom,
            ),
        )

        // 2. Refined studio caustic light blooms for unmistakable glass refraction & dispersion
        drawCircle(
            brush = Brush.radialGradient(
                colors = listOf(Color(0x78D8CEF5), Color(0x2AE6E0F8), Color.Transparent),
                center = Offset(w * 0.16f, h * 0.13f - scrollOffset * 0.35f),
                radius = w * 0.72f,
            ),
            radius = w * 0.72f,
            center = Offset(w * 0.16f, h * 0.13f - scrollOffset * 0.35f),
        )

        drawCircle(
            brush = Brush.radialGradient(
                colors = listOf(Color(0x78F5DEC9), Color(0x2DF9ECE0), Color.Transparent),
                center = Offset(w * 0.88f, h * 0.27f - scrollOffset * 0.45f),
                radius = w * 0.68f,
            ),
            radius = w * 0.68f,
            center = Offset(w * 0.88f, h * 0.27f - scrollOffset * 0.45f),
        )

        drawCircle(
            brush = Brush.radialGradient(
                colors = listOf(Color(0x74C8EAE5), Color(0x28DCF3F0), Color.Transparent),
                center = Offset(w * 0.20f, h * 0.64f - scrollOffset * 0.40f),
                radius = w * 0.76f,
            ),
            radius = w * 0.76f,
            center = Offset(w * 0.20f, h * 0.64f - scrollOffset * 0.40f),
        )

        drawCircle(
            brush = Brush.radialGradient(
                colors = listOf(Color(0x70EBD4E8), Color(0x24F3E5F1), Color.Transparent),
                center = Offset(w * 0.84f, h * 0.86f - scrollOffset * 0.25f),
                radius = w * 0.68f,
            ),
            radius = w * 0.68f,
            center = Offset(w * 0.84f, h * 0.86f - scrollOffset * 0.25f),
        )

        // Luminous white gallery highlight core
        drawCircle(
            brush = Brush.radialGradient(
                colors = listOf(Color(0x99FFFFFF), Color.Transparent),
                center = Offset(w * 0.50f, h * 0.42f - scrollOffset * 0.28f),
                radius = w * 0.56f,
            ),
            radius = w * 0.56f,
            center = Offset(w * 0.50f, h * 0.42f - scrollOffset * 0.28f),
        )

        // 3. Crisp architectural gallery micro-grid (visibly curves inside every glass bezel!)
        val stepPx = 26.dp.toPx()
        val lineColor = Color(0xFF52525B).copy(alpha = 0.135f)
        val crossColor = Color(0xFF27272A).copy(alpha = 0.22f)
        val strokePx = 0.8.dp.toPx()
        val yShift = (scrollOffset % stepPx)

        var x = stepPx * 0.5f
        while (x < w) {
            drawLine(
                color = lineColor,
                start = Offset(x, 0f),
                end = Offset(x, h),
                strokeWidth = strokePx,
            )
            x += stepPx
        }

        var y = stepPx * 0.5f - yShift
        while (y < h + stepPx) {
            if (y >= 0f && y <= h) {
                drawLine(
                    color = lineColor,
                    start = Offset(0f, y),
                    end = Offset(w, y),
                    strokeWidth = strokePx,
                )
            }
            y += stepPx
        }

        // Delicate architectural '+' registration marks at 3x3 intersections
        val crossArm = 2.8.dp.toPx()
        var gx = stepPx * 0.5f
        var ci = 0
        while (gx < w) {
            if (ci % 3 == 1) {
                var gy = stepPx * 0.5f - yShift
                var ri = 0
                while (gy < h) {
                    if (ri % 3 == 1 && gy >= 0f) {
                        drawLine(
                            color = crossColor,
                            start = Offset(gx - crossArm, gy),
                            end = Offset(gx + crossArm, gy),
                            strokeWidth = strokePx * 1.25f,
                        )
                        drawLine(
                            color = crossColor,
                            start = Offset(gx, gy - crossArm),
                            end = Offset(gx, gy + crossArm),
                            strokeWidth = strokePx * 1.25f,
                        )
                    }
                    gy += stepPx
                    ri++
                }
            }
            gx += stepPx
            ci++
        }
    }
}
