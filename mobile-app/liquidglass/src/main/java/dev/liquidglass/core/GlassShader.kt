package dev.liquidglass.core

import android.graphics.Color
import android.graphics.RuntimeShader
import androidx.annotation.RequiresApi

/**
 * AGSL RuntimeShader suite (`API 33+`) faithfully ported **statement for statement** from
 * Liquid Glass UI's `engine.ts` (`faceGlass`, `faceFinish`, `faceLine`, `faceHairline`, `faceEdge`,
 * `tabProfile`, `squircle`, kit lighting `topDim`/`innerBand`/`deepBand`/`ring`/`rim`/`fresnel`/`caustic`)
 * and `controls/glass/runtime.ts`.
 *
 * Uses a **dual-texture pipeline**:
 * - `uBack`: sharp underlying backdrop (for optical rim refraction & chromatic split)
 * - `uFrostBack`: silky gamma-weighted Gaussian-blurred backdrop (zero stipple noise!)
 */
@RequiresApi(33)
object GlassShaders {

    const val LENS_AGSL = """
uniform shader uBack;
uniform shader uFrostBack;
uniform float2 uSize;
uniform float2 uCenter;
uniform float2 uHalf;        // already scaled by stretchX/stretchY in Kotlin
uniform float uRadius;
uniform float uUnit;         // CSS dp scale (density)
uniform float uBevel;        // bevel width in px (kit lighting / LIQUID height field)
uniform float uRefract;      // rim refraction push in px (LIQUID / control lens)
uniform float uMag;          // interior dome magnification
uniform float uDisp;         // chromatic split factor (0.22 = CLEAR, 0.12 = LIQUID)
uniform float3 uSurface;     // fallback rgb where uBack alpha == 0
uniform float uFrostMix;     // 0 = sharp clear glass, 1 = full frosted face
uniform float3 uFaceTone;    // lift, gain, curve (from FROSTED in glass-surface.tsx)
uniform float uSaturation;   // 1.2 light / 1.3 dark / 1.0 clear
uniform float2 uFaceLight;   // shine, sheen (from FROSTED / CLEAR)
uniform float2 uHairline;    // dark outer hairline alpha, cap (0.3 light, 0.0 dark)
uniform float uFollow;       // < -0.5 = kitLight (-1 - lightMix), >= 0 = faceFinish lean (0..1)
uniform float2 uLightDir;
uniform float3 uTint;
uniform float uTintMix;
uniform float uSolidTint;    // 1.0 = solid TINTED glass (engine.ts uTextured == 0)
uniform float4 uLight;       // pointer light: local x, y, radius, strength (linear falloff)
uniform float uShSoft;       // Gaussian shadow sigma in px
uniform float uShOff;        // shadow vertical offset in px
uniform float uShOp;         // shadow opacity
uniform float uIsDark;
uniform float4 uFaceBend;    // x = faceBezelPx, y = facePullShare, z = faceSplit, w = spillEnable
uniform float4 uKitOptics;   // x = rimIntensity, y = innerShade, z = topReflection, w = caustic
uniform float3 uFrostCenter; // resting flat frosted pill center (controls/glass/runtime.ts)
uniform float3 uFrostEdge;   // resting flat frosted pill edge
uniform float uFrostCover;   // 0..1 resting flat frosted cover
uniform float uSquircle;     // 0 = circular rounded box, 1 = Apple continuous squircle (0.8125)

float sdBox(float2 p, float2 b, float r) {
    float rr = clamp(r, 0.0, min(b.x, b.y));
    float2 q = abs(p) - b + float2(rr);
    return length(max(q, float2(0.0))) + min(max(q.x, q.y), 0.0) - rr;
}

// Apple continuous squircle corner turn (engine.ts:1427-1461, smoothing 0.8125)
float2 squircleTurn(float s, float psi) {
    float from = 1.5707963 - 0.7853982 * s;
    if (s < 0.001 || psi <= from) return float2(1.0, 0.0);
    float span = 1.5707963 + atan(s) - from;
    float root = sqrt(1.0 + s * s);
    float m1 = s * root * span;
    float s2 = s * s;
    float k1 = s2 * (-0.76417 + s * (0.00658 + s * (1.63745 - 0.77474 * s)));
    float k2 = s2 * (0.29963 + s * (-0.15395 + s * (0.60184 + 0.57503 * s)));
    float u = clamp((psi - from) / max(span, 0.0001), 0.0, 1.0);
    float v = 1.0 - u;
    float bump = u * u * v * v;
    float bumps = 2.0 * u * v * v - 2.0 * u * u * v;
    float at = 1.0 + u * u * ((3.0 - 2.0 * u) * (root - 1.0) + (u - 1.0) * m1) + k1 * bump + k2 * bump * u;
    float slope = u * (6.0 * v * (root - 1.0) + (3.0 * u - 2.0) * m1) + k1 * bumps + k2 * (bumps * u + bump);
    return float2(at, slope / max(span, 0.0001));
}

float sdSquircle(float2 p, float2 b, float r, float much) {
    float rr = clamp(r, 0.0, min(b.x, b.y));
    float2 q = abs(p) - b + float2(rr);
    float edge = max(q.x, q.y) - rr;
    if (rr < 0.001 || (q.x <= 0.0 && q.y <= 0.0)) return edge;
    float2 s = clamp(b / rr - float2(1.0), float2(0.0), float2(0.8125 * much));
    if (q.y < -s.y * q.x || q.x < -s.x * q.y) return edge;
    float span = length(q);
    if (span < 0.0001) return edge;
    float phi = atan(q.y, q.x);
    bool top = phi > 0.7853982;
    float2 turn = squircleTurn(top ? s.x : s.y, top ? phi : 1.5707963 - phi);
    float slope = turn.y / max(turn.x, 0.0001);
    return max((span - rr * turn.x) / sqrt(1.0 + slope * slope), edge);
}

float sdShape(float2 p, float2 b, float r) {
    if (uSquircle > 0.5) return sdSquircle(p, b, r, uSquircle);
    return sdBox(p, b, r);
}

// Analytical outward normal of sdBox (smoothly blended across interior miter over 1dp)
float2 boxNormal(float2 p, float2 b, float r, float unit) {
    float rr = clamp(r, 0.0, min(b.x, b.y));
    float2 q = abs(p) - b + float2(rr);
    float2 sg = float2(p.x < 0.0 ? -1.0 : 1.0, p.y < 0.0 ? -1.0 : 1.0);
    if (q.x > 0.0 && q.y > 0.0) {
        float len = length(q);
        return len > 0.0001 ? sg * (q / len) : sg * float2(0.70710678, 0.70710678);
    }
    if (q.x > 0.0) return float2(sg.x, 0.0);
    if (q.y > 0.0) return float2(0.0, sg.y);
    float t = clamp(0.5 + (q.x - q.y) / max(unit, 1.0), 0.0, 1.0);
    return normalize(float2(sg.x * t, sg.y * (1.0 - t)));
}

// Analytical normal on straight edges / non-squircle; 2-tap forward diff inside squircle corners only
float2 shapeNormal(float2 p, float2 b, float r, float distPx, float unit) {
    if (uSquircle <= 0.5) return boxNormal(p, b, r, unit);
    float rr = clamp(r, 0.0, min(b.x, b.y));
    if (rr < 0.001) return boxNormal(p, b, r, unit);
    float2 q = abs(p) - b + float2(rr);
    if (q.x <= 0.0 && q.y <= 0.0) return boxNormal(p, b, r, unit);
    float2 s = clamp(b / rr - float2(1.0), float2(0.0), float2(0.8125 * uSquircle));
    if ((s.x < 0.001 && s.y < 0.001) || q.y < -s.y * q.x || q.x < -s.x * q.y) {
        return boxNormal(p, b, r, unit);
    }
    float e = 0.25 * unit;
    float2 grad = float2(
        sdSquircle(p + float2(e, 0.0), b, r, uSquircle) - distPx,
        sdSquircle(p + float2(0.0, e), b, r, uSquircle) - distPx
    );
    return dot(grad, grad) > 0.000001 ? normalize(grad) : boxNormal(p, b, r, unit);
}

float faceCover(float d, float px) {
    return 1.0 - smoothstep(-0.8 * px, 0.8 * px, d);
}

// Original engine.ts anti-aliased thin edge line
float faceLine(float d, float width, float px) {
    float line = 7.0 * (faceCover(d - width * 0.173, px) + faceCover(d - width * 0.827, px))
               + 16.0 * faceCover(d - width * 0.5, px);
    return max(line / 30.0 - faceCover(d, px), 0.0);
}

// Original engine.ts Gaussian CDF edge (erfc approximation) for smooth natural drop shadows
float faceEdge(float x) {
    float a = abs(x) * 0.70710678;
    float t = 1.0 + a * (0.278393 + a * (0.230389 + a * (0.000972 + a * 0.078108)));
    float t2 = t * t;
    return 0.5 * (1.0 + sign(x) * (1.0 - 1.0 / (t2 * t2)));
}

// Original engine.ts quarter-circle bevel refraction profile (infinite slope at rim!)
float tabProfile(float within, float band) {
    float t = clamp(within / max(band, 0.0001), 0.0, 1.0);
    return 1.0 - sqrt(max(t * (2.0 - t), 0.0));
}

float faceLuma(float3 c) {
    return dot(c, float3(0.2126, 0.7152, 0.0722));
}

float dimF(float k) {
    return pow(clamp(k, 0.0001, 1.0), 0.45454545);
}

float3 dim3(float3 k) {
    return pow(clamp(k, float3(0.0001), float3(1.0)), float3(0.45454545));
}

// Rely on BitmapShader TileMode.CLAMP so full-screen backdrop pairs refract real outer pixels
float3 evalSharp(float2 xy) {
    half4 c = uBack.eval(xy);
    return float3(c.rgb) + (1.0 - float(c.a)) * uSurface;
}

float3 evalFrost(float2 xy) {
    half4 c = uFrostBack.eval(xy);
    return float3(c.rgb) + (1.0 - float(c.a)) * uSurface;
}

// Original engine.ts bevel height curve (centre flatness 1.4 => inverse 0.7142857)
float bevelHeight(float d, float bevel) {
    float b = max(bevel, 1.0);
    float t = clamp(-d / b, 0.0001, 1.0);
    float inner = 1.0 - pow(t, 0.7142857);
    return sqrt(max(1.0 - inner * inner, 0.0));
}

// Original engine.ts faceFinish: inner flank shade + facing sheen + 1.02dp rim line (2.8 : 0.6)
float3 faceFinish(float3 seen, float2 n, float dDp, float px, float2 light, float follow) {
    if (dDp <= -18.0 || follow < 0.0) return seen;
    float depth = max(-dDp, 0.0);
    float2 from = normalize(mix(float2(0.0, -1.0), uLightDir, follow) + float2(0.0001, 0.0));
    float facing = follow > 0.0 ? dot(n, from) : -n.y;
    float flank = 1.0 - abs(facing);
    float bump = depth < 7.0 ? smoothstep(0.0, 7.0, depth) : 1.0 - smoothstep(7.0, 18.0, depth);
    seen *= 1.0 - 0.019 * (max(facing, 0.0) * bump + flank * (1.0 - smoothstep(5.0, 17.0, depth)));
    float shine = abs(facing * facing * facing);
    shine *= mix(1.0, facing > 0.0 ? 2.8 : 0.6, follow);
    seen += (1.0 - seen) * light.y * shine * max(1.0 - depth / 6.0, 0.0);
    float edgeLine = faceLine(-dDp, 1.02, px) / max(faceCover(dDp, px), 0.0001);
    return min(seen + light.x * shine * edgeLine, float3(1.0));
}

// Original engine.ts subtle dark hairline just outside the rim (cap 0.9)
float faceHairline(float3 page, float2 n, float dDp, float px, float2 dark) {
    if (dark.x <= 0.001) return 0.0;
    return faceLine(dDp, 0.85, px) * min(dark.x * mix(dark.y, 1.0, 1.0 - abs(n.y)) / max(faceLuma(page), 0.35), 0.9);
}

// Fast Gaussian CDF drop shadow using sdBox (indistinguishable after blur, skips sdSquircle)
float evalShadow(float2 px, float2 local, float distPx) {
    if (uShOp <= 0.0001) return 0.0;
    float shSig = max(uShSoft, 1.0);
    if (distPx > shSig * 4.0 + abs(uShOff)) return 0.0;
    float shDist = sdBox(local - float2(0.0, uShOff), uHalf, uRadius);
    float border = min(min(px.x, px.y), min(uSize.x - px.x, uSize.y - px.y));
    float borderFade = smoothstep(0.0, 14.0, border);
    return uShOp * (1.0 - faceEdge(shDist / shSig)) * borderFade;
}

float3 applyFaceTone(float3 raw) {
    if (uFaceTone.x <= 0.0001) return raw;
    float luma = faceLuma(raw);
    float most = max(max(raw.r, raw.g), raw.b);
    float chroma = most - min(min(raw.r, raw.g), raw.b);
    float sat = uSaturation * (1.0 - 0.38 * smoothstep(0.12, 0.72, chroma));
    return clamp(
        float3(uFaceTone.x + luma * (uFaceTone.y - uFaceTone.z * luma)) + (raw - luma) * sat,
        float3(0.0), float3(1.0)
    );
}

float3 applyPointerLight(float3 seen, float2 local) {
    if (uLight.w <= 0.001) return seen;
    float distL = length(local - uLight.xy);
    float fall = max(1.0 - distL / max(uLight.z, 1.0), 0.0);
    return mix(seen, float3(1.0), clamp(uLight.w * fall, 0.0, 1.0));
}

half4 main(float2 px) {
    float unit = max(uUnit, 1.0);
    float pxDp = 1.0 / unit;
    float2 local = px - uCenter;
    float distPx = sdShape(local, uHalf, uRadius);
    float distDp = distPx / unit;

    float mask = faceCover(distDp, pxDp);
    if (mask <= 0.001) {
        float shAlpha = evalShadow(px, local, distPx);
        float hairA = 0.0;
        if (uHairline.x > 0.001 && distDp < 2.2) {
            float2 hn = boxNormal(local, uHalf, uRadius, unit);
            hairA = faceHairline(evalSharp(px), hn, distDp, pxDp, uHairline);
        }
        float outA = clamp(shAlpha + hairA * (1.0 - shAlpha), 0.0, 1.0);
        return half4(float3(0.0), outA);
    }

    float bvl = max(uBevel, 2.0);
    float withinPx = max(-distPx, 0.0);
    bool useKitLight = (uSolidTint > 0.5) || (uFollow < -0.5);
    bool needBevelH = useKitLight || (abs(uMag) > 0.0001) || (uFrostCover > 0.001);

    // Deep flat interior fast-path: skips normal gradient, bevel curve, faceFinish, spill & shadow!
    if (!useKitLight && uSolidTint < 0.5 && uFaceBend.x > 0.5) {
        float deepThresh = max(uFaceBend.x, 18.0 * unit);
        if (needBevelH) {
            deepThresh = max(deepThresh, bvl);
        }
        if (withinPx > deepThresh) {
            float2 at = abs(uMag) > 0.0001 ? (uCenter + local / (uMag + 1.0)) : px;
            float3 raw;
            if (uFrostMix >= 0.999) {
                raw = evalFrost(at);
            } else if (uFrostMix <= 0.001) {
                raw = evalSharp(at);
            } else {
                raw = mix(evalSharp(at), evalFrost(at), clamp(uFrostMix, 0.0, 1.0));
            }
            float3 seen = applyFaceTone(raw);
            if (uTintMix > 0.001) {
                seen = mix(seen, clamp(uTint * (0.75 + 0.5 * faceLuma(seen)), float3(0.0), float3(1.0)), clamp(uTintMix, 0.0, 1.0));
            }
            if (uFrostCover > 0.001) {
                seen = mix(seen, uFrostCenter, clamp(uFrostCover, 0.0, 1.0));
            }
            seen = applyPointerLight(seen, local);
            return half4(clamp(seen, float3(0.0), float3(1.0)), 1.0);
        }
    } else if (useKitLight) {
        float du = max(uHalf.y * 2.0 / 120.0, 0.1);
        float eh = max(1.25 * du, 0.75);
        float kitDeep = max(max(bvl * 1.35, bvl + eh), max(uFaceBend.x, 4.5 * unit));
        if (withinPx > kitDeep) {
            float3 seen;
            if (uSolidTint > 0.5) {
                seen = uTint;
            } else {
                float2 at = abs(uMag) > 0.0001 ? (uCenter + local / (uMag + 1.0)) : px;
                if (uFaceBend.x > 0.5) {
                    float3 raw;
                    if (uFrostMix >= 0.999) {
                        raw = evalFrost(at);
                    } else if (uFrostMix <= 0.001) {
                        raw = evalSharp(at);
                    } else {
                        raw = mix(evalSharp(at), evalFrost(at), clamp(uFrostMix, 0.0, 1.0));
                    }
                    seen = applyFaceTone(raw);
                } else {
                    seen = evalSharp(at);
                    if (uFrostMix > 0.001) {
                        seen = mix(seen, evalFrost(at), clamp(uFrostMix, 0.0, 1.0));
                    }
                }
                if (uTintMix > 0.001) {
                    seen = mix(seen, clamp(uTint * (0.75 + 0.5 * faceLuma(seen)), float3(0.0), float3(1.0)), clamp(uTintMix, 0.0, 1.0));
                }
                if (uFrostCover > 0.001) {
                    seen = mix(seen, uFrostCenter, clamp(uFrostCover, 0.0, 1.0));
                }
            }
            float clearF = clamp(1.0 - uFrostCover, 0.0, 1.0);
            if (clearF > 0.001) {
                float ny = local.y / max(uHalf.y, 1.0);
                float nx = local.x / max(uHalf.x, 1.0);
                float topAmt = ((1.0 - smoothstep(-0.05, 0.75, ny)) * (1.0 - nx * 0.12) * uKitOptics.z * 0.6
                              + (uKitOptics.z > 0.001 ? 0.02 : 0.0)) * clearF;
                seen *= dim3(float3(1.0) - float3(1.0, 1.0, 0.72) * topAmt);
            }
            seen = applyPointerLight(seen, local);
            return half4(clamp(seen, float3(0.0), float3(1.0)), 1.0);
        }
    }

    // Rim/bevel band only: analytical normal on straight edges, 2-tap forward diff on squircle corners
    float2 n = shapeNormal(local, uHalf, uRadius, distPx, unit);
    float h = needBevelH ? bevelHeight(distPx, bvl) : 1.0;
    float depth01 = clamp(1.0 - h, 0.0, 1.0);
    float halfMin = min(uHalf.x, uHalf.y);
    float halfMinDp = halfMin / unit;
    float withinDp = max(-distDp, 0.0);

    float3 seen;

    if (uSolidTint > 0.5) {
        // Solid tinted glass (engine.ts:1861, e.g. vivid accent buttons without white wash-out)
        float edgeT = 1.0 - smoothstep(0.0, bvl * 0.35, withinPx);
        seen = mix(uSurface, uTint, 1.0 - edgeT * 0.2);
    } else if (uFaceBend.x > 0.5) {
        // Frosted / Hybrid / Clear face optics with exact tabProfile rim bend (engine.ts:1733-1747)
        float pull = halfMin * uFaceBend.y * tabProfile(withinPx, clamp(uFaceBend.x, unit, halfMin));
        float2 at = abs(uMag) > 0.0001 ? (uCenter + local / (uMag * h + 1.0)) : px;
        float2 bentAt = at - n * pull;

        float3 raw;
        if (uFrostMix >= 0.999) {
            raw = evalFrost(bentAt);
        } else {
            float3 colSharp;
            float parted = uFaceBend.z * pull / max(halfMin * uFaceBend.y, 0.001);
            if (parted > 0.001) {
                float rC = evalSharp(at - n * pull * (1.0 - parted)).r;
                float gC = evalSharp(bentAt).g;
                float bC = evalSharp(at - n * pull * (1.0 + parted)).b;
                colSharp = float3(rC, gC, bC);
            } else {
                colSharp = evalSharp(bentAt);
            }
            if (uFrostMix <= 0.001) {
                raw = colSharp;
            } else {
                raw = mix(colSharp, evalFrost(bentAt), clamp(uFrostMix, 0.0, 1.0));
            }
        }

        // Exact faceGlass tone curve + saturation compensation (only when lift > 0)
        if (uFaceTone.x > 0.0001) {
            seen = applyFaceTone(raw);
            // Outermost-1dp edge wrap (engine.ts:1556-1559)
            if (withinDp < 1.0 && uFaceBend.w > 0.5) {
                float outerDp = max(16.0, halfMinDp * 0.5) * tabProfile(withinDp, max(16.0, halfMinDp * 0.4));
                seen = mix(seen, evalFrost(px + n * outerDp * unit), 0.6 * (1.0 - withinDp));
            }
        } else {
            seen = raw;
        }

        if (uTintMix > 0.001) {
            seen = mix(seen, clamp(uTint * (0.75 + 0.5 * faceLuma(seen)), float3(0.0), float3(1.0)), clamp(uTintMix, 0.0, 1.0));
        }

        if (uFrostCover > 0.001) {
            seen = mix(seen, mix(uFrostCenter, uFrostEdge, pow(max(depth01, 0.0001), 1.6)), clamp(uFrostCover, 0.0, 1.0));
        }

        // Frosted/Clear/Light-Hybrid lighting + trimmed neighbor color spill onto rim (engine.ts:1562-1589)
        if (!useKitLight) {
            seen = faceFinish(seen, n, distDp, pxDp, uFaceLight, uFollow);
            if (uFaceBend.w > 0.5) {
                bool crisp = uFrostMix <= 0.001;
                float reachDp = min(crisp ? 5.0 : 12.0, 0.6 * halfMinDp);
                if (withinDp < reachDp) {
                    float wash = 1.0 - withinDp / max(reachDp, 0.001);
                    float2 edgePx = px - n * distPx;
                    float2 rayPx = n * 60.0 * unit;
                    float3 nearby;
                    float3 edgeCol;
                    if (crisp) {
                        float2 sidePx = float2(-rayPx.y, rayPx.x) * 0.08;
                        nearby = 0.56 * evalSharp(edgePx + rayPx * 0.36 - sidePx)
                               + 0.44 * evalSharp(edgePx + rayPx * 0.80 + sidePx);
                        edgeCol = evalSharp(edgePx);
                    } else {
                        nearby = evalFrost(edgePx + rayPx * 0.62);
                        edgeCol = evalFrost(edgePx);
                    }
                    float hue = max(max(nearby.r, nearby.g), nearby.b) - min(min(nearby.r, nearby.g), nearby.b);
                    if (hue > 0.008) {
                        float3 delta = max(nearby - edgeCol, float3(0.0));
                        float peak = max(max(delta.r, delta.g), delta.b);
                        if (peak > 0.0001) {
                            float bevelLine = faceLine(-distDp, 1.2, pxDp) / max(mask, 0.0001);
                            float2 off = (local - n * distPx) / max(uHalf, float2(1.0));
                            float glint = 1.0 - smoothstep(0.0, 0.75, abs(dot(off, float2(-n.y, n.x))));
                            float gain = crisp ? 0.55 : (1.0 / sqrt(0.05 + peak));
                            seen += (1.0 - seen) * delta * gain * smoothstep(0.008, 0.075, hue)
                                  * (0.3 * wash * wash + (0.66 + 0.2 * glint) * bevelLine);
                        }
                    }
                }
            }
        }
    } else {
        // LIQUID glass & self-contained lens refraction (engine.ts:1833-1860 & runtime.ts)
        float edgeL = 1.0 - smoothstep(0.0, bvl * 0.35, withinPx);
        float2 magnified = local / (uMag * h + 1.0);
        float2 refr = -n * uRefract * pow(max(edgeL, 0.0001), 1.6);
        float disp = uDisp * 0.35;
        float2 baseAt = uCenter + magnified;
        if (disp > 0.005 && edgeL > 0.01) {
            float rC = evalSharp(baseAt + refr * (1.0 + disp)).r;
            float gC = evalSharp(baseAt + refr).g;
            float bC = evalSharp(baseAt + refr * (1.0 - disp)).b;
            seen = float3(rC, gC, bC);
        } else {
            seen = evalSharp(baseAt + refr);
        }
        if (uFrostMix > 0.001) {
            seen = mix(seen, evalFrost(baseAt + refr), clamp(uFrostMix, 0.0, 1.0));
        }
        if (uTintMix > 0.001) {
            seen = mix(seen, clamp(uTint * (0.75 + 0.5 * faceLuma(seen)), float3(0.0), float3(1.0)), clamp(uTintMix, 0.0, 1.0));
        }
        if (uFrostCover > 0.001) {
            seen = mix(seen, mix(uFrostCenter, uFrostEdge, pow(max(depth01, 0.0001), 1.6)), clamp(uFrostCover, 0.0, 1.0));
        }
    }

    // Classic Liquid Glass kit lighting (LIQUID, TINTED, and Dark HYBRID kitLight — engine.ts:1872-1934)
    if (useKitLight) {
        float du = max(uHalf.y * 2.0 / 120.0, 0.1);
        float clearF = clamp(1.0 - uFrostCover, 0.0, 1.0);
        float ny = local.y / max(uHalf.y, 1.0);
        float nx = local.x / max(uHalf.x, 1.0);

        // Top reflection
        float topAmt = ((1.0 - smoothstep(-0.05, 0.75, ny)) * (1.0 - nx * 0.12) * uKitOptics.z * 0.6
                      + (uKitOptics.z > 0.001 ? 0.02 : 0.0)) * clearF;
        seen *= dim3(float3(1.0) - float3(1.0, 1.0, 0.72) * topAmt);

        // Inner shading bands (algebraically fused dimF(a)*dimF(b)*dimF(c) == dimF(a*b*c), saves 2 pows)
        float up = clamp(-n.y, 0.0, 1.0);
        float right = clamp(n.x, 0.0, 1.0);
        float left = clamp(-n.x, 0.0, 1.0);
        float down = clamp(n.y, 0.0, 1.0);
        float inner = uKitOptics.y * clearF;
        float innerBand = smoothstep(bvl * -0.19, bvl * -0.024, distPx);
        float deepBand = smoothstep(bvl * -0.73, bvl * -0.13, distPx);
        float hxRing = (distPx + bvl * 0.45) / max(bvl * 0.26, 1.0);
        float ring = exp(-hxRing * hxRing);
        float kInner = clamp(1.0 - innerBand * (up + left * 0.6 + right * 0.3 + down * 0.15) * inner * 2.2, 0.0001, 1.0);
        float kDeep = clamp(1.0 - deepBand * left * inner * 2.0, 0.0001, 1.0);
        float kRing = clamp(1.0 - ring * (right * 0.9 + up * 0.5 + left * 0.4 + down * 0.3) * inner * 1.5, 0.0001, 1.0);
        seen *= dimF(kInner * kDeep * kRing);

        // Rim light + Fresnel (chain rule: |grad h| = |dh/dd| since |grad d| = 1 — zero extra SDF calls)
        float eh = max(1.25 * du, 0.75);
        float dh = (bevelHeight(distPx + eh, bvl) - h) / eh;
        float gScaled = dh * 42.0 * du;
        float surfNz = 1.0 / sqrt(1.0 + gScaled * gScaled);
        float fresnel = pow(clamp(1.0 - surfNz, 0.0001, 1.0), 6.0);
        float rimW = clamp(du, 1.1, 1.2 * unit);
        float rimLine = 1.0 - smoothstep(0.0, rimW * 1.6, abs(distPx + rimW * 1.8));
        float lyNorm = local.y / max(uHalf.y * 0.5, 1.0);
        float fallY = exp(-lyNorm * lyNorm);
        float studio = right * right * fallY * 0.9 + down * down * 0.2 + left * left * 0.55;
        float lightCos = dot(n, uLightDir);
        float facing = clamp(lightCos, 0.0, 1.0);
        float away = clamp(-lightCos, 0.0, 1.0);
        float aimed = facing * facing * 0.9 + away * away * 0.55;
        float kitLean = clamp(-(uFollow + 1.0), 0.0, 1.0) * 0.4;
        float rimDir = mix(studio, aimed, kitLean);
        float front = mix(right, facing, kitLean);
        float back = mix(left, away, kitLean);

        // Bounce color from surroundings on clear/dark-hybrid glass (gated to active rim pixels only)
        float rimWeight = rimLine * rimDir * uKitOptics.x * mix(0.04, 1.0, clearF) + fresnel * front * 0.02 * clearF;
        if (rimWeight > 0.0005) {
            float3 bounce = float3(1.0);
            if (uSolidTint < 0.5 && uFaceBend.w > 0.5 && (down > 0.001 || back > 0.001)) {
                float3 sOut = evalFrost((px - n * distPx) + n * 32.0 * unit);
                float sMax = max(max(sOut.r, sOut.g), sOut.b);
                bounce = mix(float3(1.0), sOut / max(sMax, 0.001), smoothstep(0.08, 0.5, sMax) * clearF);
            }
            float3 rimCol = mix(float3(1.0), bounce, down * 0.6);
            rimCol = mix(rimCol, bounce * 0.6, back * 0.85);
            seen += rimCol * rimWeight;
        }

        // Warm bottom caustic
        seen += float3(1.0, 0.92, 0.86) * smoothstep(0.72, 0.98, depth01) * down * uKitOptics.w * clearF;
    }

    // Interactive radial touch sheen (LIGHT in engine.ts — LINEAR falloff, pinned at press point)
    seen = clamp(applyPointerLight(seen, local), float3(0.0), float3(1.0));
    if (mask >= 0.999) {
        return half4(seen, 1.0);
    }
    float shAlpha = evalShadow(px, local, distPx);
    float hairA = uHairline.x > 0.001 ? faceHairline(evalSharp(px), n, distDp, pxDp, uHairline) : 0.0;
    float underA = clamp(shAlpha + hairA * (1.0 - shAlpha), 0.0, 1.0);
    float finalA = mask + underA * (1.0 - mask);
    return half4(seen * mask, clamp(finalA, 0.0, 1.0));
}
"""

    /**
     * Refined metaball shader using the exact same `tabProfile` / `faceGlass` / `faceFinish` /
     * `faceEdge` / kit-lighting / `faceHairline` math so `GlassActionButton`, `GlassInput`,
     * `GlassSearch`, and `GlassSelect` visually match `GlassButton` seamlessly in every mode!
     */
    const val METABALL_AGSL = """
uniform shader uBack;
uniform shader uFrostBack;
uniform float2 uSize;
uniform float uUnit;
uniform float4 uBody;
uniform float uBodyR;
uniform float4 uDrop1;
uniform float4 uDrop2;
uniform float4 uDrop3;
uniform float uSmooth;
uniform float uBevel;
uniform float uRefract;
uniform float uDisp;
uniform float3 uSurface;
uniform float uFrostMix;
uniform float3 uFaceTone;
uniform float uSaturation;
uniform float2 uFaceLight;
uniform float2 uHairline;
uniform float uFollow;
uniform float3 uTint;
uniform float uTintMix;
uniform float uSolidTint;
uniform float2 uLightDir;
uniform float4 uLight;
uniform float uIsDark;
uniform float uShOff;
uniform float uShSoft;
uniform float uShOp;
uniform float4 uFaceBend;
uniform float4 uKitOptics;

float smin(float a, float b, float k) {
    if (k <= 0.01) return min(a, b);
    float h = clamp(0.5 + 0.5 * (b - a) / k, 0.0, 1.0);
    return mix(b, a, h) - k * h * (1.0 - h);
}

float sdRound(float2 p, float2 b, float r) {
    float rr = clamp(r, 0.0, min(b.x, b.y));
    float2 q = abs(p) - b + float2(rr);
    return length(max(q, float2(0.0))) + min(max(q.x, q.y), 0.0) - rr;
}

float sceneDist(float2 p) {
    float d = sdRound(p - uBody.xy, uBody.zw, uBodyR);
    if (uDrop1.z > 0.5 && uDrop1.w > 0.5) {
        d = smin(d, sdRound(p - uDrop1.xy, uDrop1.zw, min(uDrop1.z, uDrop1.w)), uSmooth);
    }
    if (uDrop2.z > 0.5 && uDrop2.w > 0.5) {
        d = smin(d, sdRound(p - uDrop2.xy, uDrop2.zw, min(uDrop2.z, uDrop2.w)), uSmooth);
    }
    if (uDrop3.z > 0.5 && uDrop3.w > 0.5) {
        d = smin(d, sdRound(p - uDrop3.xy, uDrop3.zw, min(uDrop3.z, uDrop3.w)), uSmooth);
    }
    return d;
}

float faceCover(float d, float px) {
    return 1.0 - smoothstep(-0.8 * px, 0.8 * px, d);
}

float faceLine(float d, float width, float px) {
    float line = 7.0 * (faceCover(d - width * 0.173, px) + faceCover(d - width * 0.827, px))
               + 16.0 * faceCover(d - width * 0.5, px);
    return max(line / 30.0 - faceCover(d, px), 0.0);
}

float faceEdge(float x) {
    float a = abs(x) * 0.70710678;
    float t = 1.0 + a * (0.278393 + a * (0.230389 + a * (0.000972 + a * 0.078108)));
    float t2 = t * t;
    return 0.5 * (1.0 + sign(x) * (1.0 - 1.0 / (t2 * t2)));
}

float tabProfile(float within, float band) {
    float t = clamp(within / max(band, 0.0001), 0.0, 1.0);
    return 1.0 - sqrt(max(t * (2.0 - t), 0.0));
}

float faceLuma(float3 c) { return dot(c, float3(0.2126, 0.7152, 0.0722)); }

float dimF(float k) { return pow(clamp(k, 0.0001, 1.0), 0.45454545); }
float3 dim3(float3 k) { return pow(clamp(k, float3(0.0001), float3(1.0)), float3(0.45454545)); }

float bevelHeight(float d, float bevel) {
    float b = max(bevel, 1.0);
    float t = clamp(-d / b, 0.0001, 1.0);
    float inner = 1.0 - pow(t, 0.7142857);
    return sqrt(max(1.0 - inner * inner, 0.0));
}

float3 evalSharp(float2 xy) {
    half4 c = uBack.eval(xy);
    return float3(c.rgb) + (1.0 - float(c.a)) * uSurface;
}

float3 evalFrost(float2 xy) {
    half4 c = uFrostBack.eval(xy);
    return float3(c.rgb) + (1.0 - float(c.a)) * uSurface;
}

float3 faceFinish(float3 seen, float2 n, float dDp, float px, float2 light, float follow) {
    if (dDp <= -18.0 || follow < 0.0) return seen;
    float depth = max(-dDp, 0.0);
    float2 from = normalize(mix(float2(0.0, -1.0), uLightDir, follow) + float2(0.0001, 0.0));
    float facing = follow > 0.0 ? dot(n, from) : -n.y;
    float flank = 1.0 - abs(facing);
    float bump = depth < 7.0 ? smoothstep(0.0, 7.0, depth) : 1.0 - smoothstep(7.0, 18.0, depth);
    seen *= 1.0 - 0.019 * (max(facing, 0.0) * bump + flank * (1.0 - smoothstep(5.0, 17.0, depth)));
    float shine = abs(facing * facing * facing);
    shine *= mix(1.0, facing > 0.0 ? 2.8 : 0.6, follow);
    seen += (1.0 - seen) * light.y * shine * max(1.0 - depth / 6.0, 0.0);
    float edgeLine = faceLine(-dDp, 1.02, px) / max(faceCover(dDp, px), 0.0001);
    return min(seen + light.x * shine * edgeLine, float3(1.0));
}

float2 boxNormal(float2 p, float2 b, float r, float unit) {
    float rr = clamp(r, 0.0, min(b.x, b.y));
    float2 q = abs(p) - b + float2(rr);
    float2 sg = float2(p.x < 0.0 ? -1.0 : 1.0, p.y < 0.0 ? -1.0 : 1.0);
    if (q.x > 0.0 && q.y > 0.0) {
        float len = length(q);
        return len > 0.0001 ? sg * (q / len) : sg * float2(0.70710678, 0.70710678);
    }
    if (q.x > 0.0) return float2(sg.x, 0.0);
    if (q.y > 0.0) return float2(0.0, sg.y);
    float t = clamp(0.5 + (q.x - q.y) / max(unit, 1.0), 0.0, 1.0);
    return normalize(float2(sg.x * t, sg.y * (1.0 - t)));
}

float2 sceneNormal(float2 px, float distPx, float unit, bool hasDrops) {
    if (!hasDrops) {
        return boxNormal(px - uBody.xy, uBody.zw, uBodyR, unit);
    }
    float e = 0.25 * unit;
    float2 grad = float2(
        sceneDist(px + float2(e, 0.0)) - distPx,
        sceneDist(px + float2(0.0, e)) - distPx
    );
    return dot(grad, grad) > 0.000001 ? normalize(grad) : float2(0.0, -1.0);
}

float evalShadow(float2 px, float distPx) {
    if (uShOp <= 0.0001) return 0.0;
    float shSig = max(uShSoft, 1.0);
    if (distPx > shSig * 4.0 + abs(uShOff)) return 0.0;
    float shDist = sceneDist(px - float2(0.0, uShOff));
    float border = min(min(px.x, px.y), min(uSize.x - px.x, uSize.y - px.y));
    float borderFade = smoothstep(0.0, 14.0, border);
    return uShOp * (1.0 - faceEdge(shDist / shSig)) * borderFade;
}

float3 applyFaceTone(float3 raw) {
    if (uFaceTone.x <= 0.0001) return raw;
    float luma = faceLuma(raw);
    float most = max(max(raw.r, raw.g), raw.b);
    float chroma = most - min(min(raw.r, raw.g), raw.b);
    float sat = uSaturation * (1.0 - 0.38 * smoothstep(0.12, 0.72, chroma));
    return clamp(
        float3(uFaceTone.x + luma * (uFaceTone.y - uFaceTone.z * luma)) + (raw - luma) * sat,
        float3(0.0), float3(1.0)
    );
}

float3 applyPointerLight(float3 col, float2 px) {
    if (uLight.w <= 0.001) return col;
    float lf = max(1.0 - length(px - uLight.xy) / max(uLight.z, 1.0), 0.0);
    return mix(col, float3(1.0), clamp(uLight.w * lf, 0.0, 1.0));
}

half4 main(float2 px) {
    float unit = max(uUnit, 1.0);
    float pxDp = 1.0 / unit;
    float distPx = sceneDist(px);
    float distDp = distPx / unit;
    bool hasDrops = (uDrop1.z > 0.5 && uDrop1.w > 0.5)
                 || (uDrop2.z > 0.5 && uDrop2.w > 0.5)
                 || (uDrop3.z > 0.5 && uDrop3.w > 0.5);

    float mask = faceCover(distDp, pxDp);
    if (mask <= 0.001) {
        float shA = evalShadow(px, distPx);
        float hairA = 0.0;
        if (uHairline.x > 0.001 && distDp < 2.2) {
            float2 hn = sceneNormal(px, distPx, unit, hasDrops);
            hairA = faceLine(distDp, 0.85, pxDp)
                  * min(uHairline.x * mix(uHairline.y, 1.0, 1.0 - abs(hn.y)) / max(faceLuma(evalSharp(px)), 0.35), 0.9);
        }
        return half4(float3(0.0), clamp(shA + hairA * (1.0 - shA), 0.0, 1.0));
    }

    float bvl = max(uBevel, 2.0);
    float withinPx = max(-distPx, 0.0);
    bool useKitLight = (uSolidTint > 0.5) || (uFollow < -0.5);

    // Deep flat interior fast-path: skips normal gradient, bevel, faceFinish, spill & shadow!
    if (!useKitLight && uSolidTint < 0.5 && uFaceBend.x > 0.5) {
        float deepThresh = max(uFaceBend.x, 18.0 * unit);
        if (withinPx > deepThresh) {
            float3 raw;
            if (uFrostMix >= 0.999) {
                raw = evalFrost(px);
            } else if (uFrostMix <= 0.001) {
                raw = evalSharp(px);
            } else {
                raw = mix(evalSharp(px), evalFrost(px), clamp(uFrostMix, 0.0, 1.0));
            }
            float3 col = applyFaceTone(raw);
            if (uTintMix > 0.001) {
                col = mix(col, clamp(uTint * (0.75 + 0.5 * faceLuma(col)), float3(0.0), float3(1.0)), clamp(uTintMix, 0.0, 1.0));
            }
            col = applyPointerLight(col, px);
            return half4(clamp(col, float3(0.0), float3(1.0)), 1.0);
        }
    } else if (useKitLight) {
        float du = max(uBody.w * 2.0 / 120.0, 0.1);
        float eh = max(1.25 * du, 0.75);
        float kitDeep = max(max(bvl * 1.35, bvl + eh), max(uFaceBend.x, 4.5 * unit));
        if (withinPx > kitDeep) {
            float3 col;
            if (uSolidTint > 0.5) {
                col = uTint;
            } else {
                if (uFaceBend.x > 0.5) {
                    float3 raw;
                    if (uFrostMix >= 0.999) {
                        raw = evalFrost(px);
                    } else if (uFrostMix <= 0.001) {
                        raw = evalSharp(px);
                    } else {
                        raw = mix(evalSharp(px), evalFrost(px), clamp(uFrostMix, 0.0, 1.0));
                    }
                    col = applyFaceTone(raw);
                } else {
                    col = evalSharp(px);
                    if (uFrostMix > 0.001) {
                        col = mix(col, evalFrost(px), clamp(uFrostMix, 0.0, 1.0));
                    }
                }
                if (uTintMix > 0.001) {
                    col = mix(col, clamp(uTint * (0.75 + 0.5 * faceLuma(col)), float3(0.0), float3(1.0)), clamp(uTintMix, 0.0, 1.0));
                }
            }
            float2 localBody = px - uBody.xy;
            float ny = localBody.y / max(uBody.w, 1.0);
            float nx = localBody.x / max(uBody.z, 1.0);
            float topAmt = (1.0 - smoothstep(-0.05, 0.75, ny)) * (1.0 - nx * 0.12) * uKitOptics.z * 0.6
                         + (uKitOptics.z > 0.001 ? 0.02 : 0.0);
            col *= dim3(float3(1.0) - float3(1.0, 1.0, 0.72) * topAmt);
            col = applyPointerLight(col, px);
            return half4(clamp(col, float3(0.0), float3(1.0)), 1.0);
        }
    }

    // Rim/bevel band only: analytical body normal at rest, 2-tap forward diff when droplets active
    float2 n = sceneNormal(px, distPx, unit, hasDrops);
    float h = useKitLight ? bevelHeight(distPx, bvl) : 1.0;
    float depth01 = clamp(1.0 - h, 0.0, 1.0);
    float halfMin = max(min(uBody.z, uBody.w), 1.0);
    float halfMinDp = halfMin / unit;
    float withinDp = max(-distDp, 0.0);

    float3 col;
    if (uSolidTint > 0.5) {
        float edgeT = 1.0 - smoothstep(0.0, bvl * 0.35, withinPx);
        col = mix(uSurface, uTint, 1.0 - edgeT * 0.2);
    } else if (uFaceBend.x > 0.5) {
        float pull = halfMin * uFaceBend.y * tabProfile(withinPx, clamp(uFaceBend.x, unit, halfMin));
        float2 bentAt = px - n * pull;
        float3 raw;
        if (uFrostMix >= 0.999) {
            raw = evalFrost(bentAt);
        } else {
            float3 sharpCol;
            float parted = uFaceBend.z * pull / max(halfMin * uFaceBend.y, 0.001);
            if (parted > 0.001) {
                sharpCol = float3(
                    evalSharp(px - n * pull * (1.0 - parted)).r,
                    evalSharp(bentAt).g,
                    evalSharp(px - n * pull * (1.0 + parted)).b
                );
            } else {
                sharpCol = evalSharp(bentAt);
            }
            raw = uFrostMix <= 0.001 ? sharpCol : mix(sharpCol, evalFrost(bentAt), clamp(uFrostMix, 0.0, 1.0));
        }

        if (uFaceTone.x > 0.0001) {
            col = applyFaceTone(raw);
            if (withinDp < 1.0 && uFaceBend.w > 0.5) {
                float outerDp = max(16.0, halfMinDp * 0.5) * tabProfile(withinDp, max(16.0, halfMinDp * 0.4));
                col = mix(col, evalFrost(px + n * outerDp * unit), 0.6 * (1.0 - withinDp));
            }
        } else {
            col = raw;
        }

        if (uTintMix > 0.001) {
            col = mix(col, clamp(uTint * (0.75 + 0.5 * faceLuma(col)), float3(0.0), float3(1.0)), clamp(uTintMix, 0.0, 1.0));
        }

        if (!useKitLight) {
            col = faceFinish(col, n, distDp, pxDp, uFaceLight, uFollow);
            if (uFaceBend.w > 0.5) {
                bool crisp = uFrostMix <= 0.001;
                float reachDp = min(crisp ? 5.0 : 12.0, 0.6 * halfMinDp);
                if (withinDp < reachDp) {
                    float wash = 1.0 - withinDp / max(reachDp, 0.001);
                    float2 edgePx = px - n * distPx;
                    float2 rayPx = n * 60.0 * unit;
                    float3 nearby = crisp ? evalSharp(edgePx + rayPx * 0.60) : evalFrost(edgePx + rayPx * 0.62);
                    float3 edgeCol = crisp ? evalSharp(edgePx) : evalFrost(edgePx);
                    float hue = max(max(nearby.r, nearby.g), nearby.b) - min(min(nearby.r, nearby.g), nearby.b);
                    if (hue > 0.008) {
                        float3 delta = max(nearby - edgeCol, float3(0.0));
                        float peak = max(max(delta.r, delta.g), delta.b);
                        if (peak > 0.0001) {
                            float bevelLine = faceLine(-distDp, 1.2, pxDp) / max(mask, 0.0001);
                            float gain = crisp ? 0.55 : (1.0 / sqrt(0.05 + peak));
                            col += (1.0 - col) * delta * gain * smoothstep(0.008, 0.075, hue)
                                 * (0.3 * wash * wash + 0.76 * bevelLine);
                        }
                    }
                }
            }
        }
    } else {
        float edgeL = 1.0 - smoothstep(0.0, bvl * 0.35, withinPx);
        float2 refr = -n * uRefract * pow(max(edgeL, 0.0001), 1.6);
        float disp = uDisp * 0.35;
        if (disp > 0.005 && edgeL > 0.01) {
            col = float3(
                evalSharp(px + refr * (1.0 + disp)).r,
                evalSharp(px + refr).g,
                evalSharp(px + refr * (1.0 - disp)).b
            );
        } else {
            col = evalSharp(px + refr);
        }
        if (uFrostMix > 0.001) {
            col = mix(col, evalFrost(px + refr), clamp(uFrostMix, 0.0, 1.0));
        }
        if (uTintMix > 0.001) {
            col = mix(col, clamp(uTint * (0.75 + 0.5 * faceLuma(col)), float3(0.0), float3(1.0)), clamp(uTintMix, 0.0, 1.0));
        }
    }

    if (useKitLight) {
        float du = max(uBody.w * 2.0 / 120.0, 0.1);
        float2 localBody = px - uBody.xy;
        float ny = localBody.y / max(uBody.w, 1.0);
        float nx = localBody.x / max(uBody.z, 1.0);
        float topAmt = (1.0 - smoothstep(-0.05, 0.75, ny)) * (1.0 - nx * 0.12) * uKitOptics.z * 0.6
                     + (uKitOptics.z > 0.001 ? 0.02 : 0.0);
        col *= dim3(float3(1.0) - float3(1.0, 1.0, 0.72) * topAmt);

        float up = clamp(-n.y, 0.0, 1.0);
        float right = clamp(n.x, 0.0, 1.0);
        float left = clamp(-n.x, 0.0, 1.0);
        float down = clamp(n.y, 0.0, 1.0);
        float inner = uKitOptics.y;
        float innerBand = smoothstep(bvl * -0.19, bvl * -0.024, distPx);
        float deepBand = smoothstep(bvl * -0.73, bvl * -0.13, distPx);
        float hxRing = (distPx + bvl * 0.45) / max(bvl * 0.26, 1.0);
        float ring = exp(-hxRing * hxRing);
        float kInner = clamp(1.0 - innerBand * (up + left * 0.6 + right * 0.3 + down * 0.15) * inner * 2.2, 0.0001, 1.0);
        float kDeep = clamp(1.0 - deepBand * left * inner * 2.0, 0.0001, 1.0);
        float kRing = clamp(1.0 - ring * (right * 0.9 + up * 0.5 + left * 0.4 + down * 0.3) * inner * 1.5, 0.0001, 1.0);
        col *= dimF(kInner * kDeep * kRing);

        // Chain-rule Fresnel (zero extra sceneDist calls)
        float eh = max(1.25 * du, 0.75);
        float dh = (bevelHeight(distPx + eh, bvl) - h) / eh;
        float gScaled = dh * 42.0 * du;
        float surfNz = 1.0 / sqrt(1.0 + gScaled * gScaled);
        float fresnel = pow(clamp(1.0 - surfNz, 0.0001, 1.0), 6.0);
        float rimW = clamp(du, 1.1, 1.2 * unit);
        float rimLine = 1.0 - smoothstep(0.0, rimW * 1.6, abs(distPx + rimW * 1.8));
        float lyNorm = localBody.y / max(uBody.w * 0.5, 1.0);
        float fallY = exp(-lyNorm * lyNorm);
        float studio = right * right * fallY * 0.9 + down * down * 0.2 + left * left * 0.55;
        float lightCos = dot(n, uLightDir);
        float facing = clamp(lightCos, 0.0, 1.0);
        float away = clamp(-lightCos, 0.0, 1.0);
        float aimed = facing * facing * 0.9 + away * away * 0.55;
        float kitLean = clamp(-(uFollow + 1.0), 0.0, 1.0) * 0.4;
        float rimDir = mix(studio, aimed, kitLean);
        float front = mix(right, facing, kitLean);
        float back = mix(left, away, kitLean);

        float rimWeight = rimLine * rimDir * uKitOptics.x + fresnel * front * 0.02;
        if (rimWeight > 0.0005) {
            float3 bounce = float3(1.0);
            if (uSolidTint < 0.5 && uFaceBend.w > 0.5 && (down > 0.001 || back > 0.001)) {
                float3 sOut = evalFrost((px - n * distPx) + n * 32.0 * unit);
                float sMax = max(max(sOut.r, sOut.g), sOut.b);
                bounce = mix(float3(1.0), sOut / max(sMax, 0.001), smoothstep(0.08, 0.5, sMax));
            }
            float3 rimCol = mix(float3(1.0), bounce, down * 0.6);
            rimCol = mix(rimCol, bounce * 0.6, back * 0.85);
            col += rimCol * rimWeight;
        }
        col += float3(1.0, 0.92, 0.86) * smoothstep(0.72, 0.98, depth01) * down * uKitOptics.w;
    }

    // Linear pointer light falloff (LIGHT in engine.ts)
    col = clamp(applyPointerLight(col, px), float3(0.0), float3(1.0));
    if (mask >= 0.999) {
        return half4(col, 1.0);
    }
    float shA = evalShadow(px, distPx);
    float hairA = 0.0;
    if (uHairline.x > 0.001) {
        hairA = faceLine(distDp, 0.85, pxDp)
              * min(uHairline.x * mix(uHairline.y, 1.0, 1.0 - abs(n.y)) / max(faceLuma(evalSharp(px)), 0.35), 0.9);
    }
    float underA = clamp(shA + hairA * (1.0 - shA), 0.0, 1.0);
    return half4(col * mask, clamp(mask + underA * (1.0 - mask), 0.0, 1.0));
}
"""

    const val WAVE_SWEEP_AGSL = """
uniform shader uBack;
uniform float2 uSize;
uniform float uProgress;
uniform float2 uOrigin;
uniform float uDir;
uniform float3 uCol1;
uniform float3 uCol2;
uniform float3 uCol3;
uniform float3 uCol4;
uniform float uBandW;

float3 paletteBand(float t) {
    float x = clamp(t, 0.0, 1.0);
    if (x < 0.33) return mix(uCol1, uCol2, x / 0.33);
    if (x < 0.66) return mix(uCol2, uCol3, (x - 0.33) / 0.33);
    return mix(uCol3, uCol4, (x - 0.66) / 0.34);
}

half4 main(float2 px) {
    float2 safeSize = max(uSize, float2(1.0));
    float2 maxCl = max(safeSize - float2(0.5), float2(0.5));
    float2 uv = px / safeSize;

    float delta;
    float2 bendDir;
    if (uDir > 3.5) {
        float2 raw = px - uOrigin;
        float distNorm = length(raw) / max(safeSize.y, 1.0);
        float ang = atan(raw.y, raw.x);
        float swell = 0.025 * (0.62 * sin(2.0 * ang + uProgress * 6.0) + 0.38 * sin(3.0 * ang - uProgress * 8.0 + 1.7));
        float center = mix(-0.15, 1.35, uProgress) + swell;
        delta = distNorm - center;
        bendDir = length(raw) > 0.5 ? normalize(raw) : float2(0.0, -1.0);
    } else {
        float along = (uDir < 0.5) ? uv.y : (uDir < 1.5) ? (1.0 - uv.y) : (uDir < 2.5) ? uv.x : (1.0 - uv.x);
        float across = (uDir < 1.5) ? uv.x : uv.y;
        float c = (across - 0.5) * 2.0;
        float curve = 0.22 * c * c;
        float wobble = sin(across * 6.28318 + uProgress * 7.2) * 0.032
                     + cos(across * 11.4 - uProgress * 5.0) * 0.015;
        float center = mix(-0.22, 1.38, uProgress) + wobble;
        delta = along - center + curve;
        bendDir = (uDir < 0.5) ? float2(0.0, -1.0)
                : (uDir < 1.5) ? float2(0.0, 1.0)
                : (uDir < 2.5) ? float2(-1.0, 0.0)
                : float2(1.0, 0.0);
    }

    float w = max(uBandW, 0.08);
    float band = exp(-(delta * delta) / (w * w));
    float leading = exp(-pow(max(abs(delta - w * 0.45), 0.0001) / (w * 0.35), 2.0));
    float oldAlpha = smoothstep(-w * 0.28, w * 0.28, delta);
    if (band < 0.002 && leading < 0.002) {
        if (oldAlpha <= 0.001) return half4(0.0);
        float3 oldCol = float3(uBack.eval(clamp(px, float2(0.5), maxCl)).rgb);
        return half4(oldCol * oldAlpha, oldAlpha);
    }

    float entry = smoothstep(0.0, 0.08, uProgress) * smoothstep(1.0, 0.90, uProgress);
    float dispAmt = band * 32.0 * entry * sin(clamp(delta / w, -1.0, 1.0) * 1.5707);
    float2 split = bendDir * dispAmt * 0.32;
    float2 baseP = px + bendDir * dispAmt;
    float3 s0 = float3(uBack.eval(clamp(baseP - split, float2(0.5), maxCl)).rgb);
    float3 s1 = float3(uBack.eval(clamp(baseP - split * 0.5, float2(0.5), maxCl)).rgb);
    float3 s2 = float3(uBack.eval(clamp(baseP, float2(0.5), maxCl)).rgb);
    float3 s3 = float3(uBack.eval(clamp(baseP + split * 0.5, float2(0.5), maxCl)).rgb);
    float3 s4 = float3(uBack.eval(clamp(baseP + split, float2(0.5), maxCl)).rgb);
    float3 scene = s0 * float3(0.571, 0.0, 0.0)
                 + s1 * float3(0.343, 0.206, 0.0)
                 + s2 * float3(0.086, 0.588, 0.086)
                 + s3 * float3(0.0, 0.206, 0.343)
                 + s4 * float3(0.0, 0.0, 0.571);

    float3 tint = paletteBand(clamp(0.5 - delta / (w * 1.9), 0.0, 1.0));
    float3 lit = mix(scene, tint, clamp(band * 0.74 * entry, 0.0, 0.86)) + float3(1.0) * leading * 0.22 * entry;
    float waveAlpha = clamp((band * 0.94 + leading * 0.28) * entry, 0.0, 1.0);
    float outA = waveAlpha + oldAlpha * (1.0 - waveAlpha);
    float3 outRgb = lit * waveAlpha + scene * oldAlpha * (1.0 - waveAlpha);
    return half4(outRgb, clamp(outA, 0.0, 1.0));
}
"""

    fun createLensShader(): RuntimeShader = RuntimeShader(LENS_AGSL)
    fun createMetaballShader(): RuntimeShader = RuntimeShader(METABALL_AGSL)
    fun createWaveSweepShader(): RuntimeShader = RuntimeShader(WAVE_SWEEP_AGSL)

    fun colorToRgb(color: Int): Triple<Float, Float, Float> = Triple(
        Color.red(color) / 255f,
        Color.green(color) / 255f,
        Color.blue(color) / 255f
    )
}
