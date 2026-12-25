package com.gravbox.mobile.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

/**
 * Refined Apple Pearl-Aurora Liquid Glass Palette.
 *
 * Serene, light-key translucent crystal glass over soft pearl-sky/mint/lavender silk curves:
 * unmistakable optical refraction with calm, eye-friendly contrast across all states.
 */
object GravBoxColors {
    // Serene luminous pearl-sky fallback tones
    val CanvasTop = Color(0xFFF0F6FB)
    val Canvas = Color(0xFFE9F2FA)
    val CanvasBottom = Color(0xFFF3EFF8)

    // Translucent Liquid Glass veils
    val Panel = Color(0x78FFFFFF)           // ~47% crisp luminous frosted glass over pre-blurred silk
    val PanelBorder = Color(0xCCFFFFFF)
    val Hairline = Color(0x160F172A)

    val GlassClearVeil = Color(0x52FFFFFF)  // ~32% crystal clear capsules & header pills
    val GlassDockVeil = Color(0x52FFFFFF)   // ~32% floating dock glass (clear refraction, zero mud)
    val GlassOrbVeil = Color(0xA8FFFFFF)    // ~66% milky crystal orb so stop icon never clashes with backdrop!

    // Translucent tinted glass CTAs & calm semantic accents
    val Primary = Color(0xFF0A7AFF)
    val PrimaryGlass = Color(0xB80A7AFF)    // ~72% luminous liquid sapphire glass
    val PrimaryPressed = Color(0xFF005EC4)
    val PrimaryTint = Color(0x1F0A7AFF)

    val Success = Color(0xFF16A34A)
    val SuccessGlass = Color(0xB816A34A)
    val SuccessTint = Color(0x1F16A34A)

    // Calm refined coral-vermilion (replaces harsh neon magenta-crimson on emergency stop!)
    val Danger = Color(0xFFD94A4A)
    val DangerGlass = Color(0xBCD94A4A)
    val DangerTint = Color(0x18D94A4A)
    val DangerSoft = Color(0x84FFF3F2)

    val Warning = Color(0xFFD97706)
    val WarningTint = Color(0x20D97706)
    val Neutral = Color(0xFF64748B)

    // Translucent recessed surfaces over glass panels
    val Track = Color(0x1F0F172A)
    val InputFill = Color(0x8CFFFFFF)
    val InputBorder = Color(0xC0FFFFFF)
    val SwitchOff = Color(0x2A0F172A)

    // Crisp slate-obsidian typography
    val TextPrimary = Color(0xFF0F172A)
    val TextSecondary = Color(0xFF334155)
    val TextTertiary = Color(0xFF64748B)

    // Luminous glass optics & soft shadows
    val RimLight = Color(0xFFFFFFFF)
    val RimShade = Color(0x2E0F172A)
    val GlassAmbient = Color(0x160F172A)
    val GlassSpot = Color(0x200F172A)

    // Smoked glass terminal inset
    val Terminal = Color(0xDE0F172A)
    val TerminalText = Color(0xFFF1F5F9)
    val TerminalDim = Color(0xFF94A3B8)

    // Material aliases
    val Background = Canvas
    val Surface = Panel
    val OnPrimary = Color.White
    val Outline = PanelBorder
}

private val GravBoxLightColorScheme = lightColorScheme(
    primary = GravBoxColors.Primary,
    onPrimary = GravBoxColors.OnPrimary,
    primaryContainer = GravBoxColors.PrimaryTint,
    onPrimaryContainer = GravBoxColors.Primary,
    secondary = GravBoxColors.Success,
    onSecondary = Color.White,
    background = GravBoxColors.Canvas,
    onBackground = GravBoxColors.TextPrimary,
    surface = GravBoxColors.Panel,
    onSurface = GravBoxColors.TextPrimary,
    surfaceVariant = GravBoxColors.InputFill,
    onSurfaceVariant = GravBoxColors.TextSecondary,
    error = GravBoxColors.Danger,
    onError = Color.White,
    outline = GravBoxColors.PanelBorder,
    outlineVariant = GravBoxColors.Hairline,
)

@Composable
fun GravBoxTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = GravBoxLightColorScheme,
        content = content,
    )
}
