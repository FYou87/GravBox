package com.gravbox.mobile.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

/**
 * Authentic Apple iOS 26 Liquid Glass Palette (aligned with Kyant0/AndroidLiquidGlass).
 *
 * Translucent luminous crystal panels & controls over a sculptural iridescent silk backdrop:
 * vivid sapphire/aqua/violet/coral light glows through real GPU-refracted glass while
 * dark slate-ink typography stays razor-sharp.
 */
object GravBoxColors {
    // Fallback canvas tones (wallpaper covers full viewport)
    val CanvasTop = Color(0xFFE3F5FA)
    val Canvas = Color(0xFFD6EEF8)
    val CanvasBottom = Color(0xFFE9E7FA)

    // True translucent Liquid Glass veils (lets the colorful silk backdrop glow & refract through!)
    val Panel = Color(0x73FFFFFF)           // ~45% luminous frosted crystal veil over pre-blurred silk
    val PanelBorder = Color(0xCCFFFFFF)
    val Hairline = Color(0x1C0F172A)

    val GlassClearVeil = Color(0x47FFFFFF)  // ~28% water-clear crystal buttons & tabs
    val GlassDockVeil = Color(0x4CFFFFFF)   // ~30% crystal floating dock (shows colors & cards clearly!)
    val GlassOrbVeil = Color(0x2EFFFFFF)    // ~18% ultra-clear spherical magnifying orb

    // Translucent tinted glass CTAs (light & wallpaper refract right through the colored glass!)
    val Primary = Color(0xFF007AFF)
    val PrimaryGlass = Color(0xB8007AFF)    // ~72% luminous liquid sapphire glass
    val PrimaryPressed = Color(0xFF005EC4)
    val PrimaryTint = Color(0x20007AFF)

    val Success = Color(0xFF16A34A)
    val SuccessGlass = Color(0xB816A34A)    // ~72% luminous liquid emerald glass
    val SuccessTint = Color(0x2016A34A)

    val Danger = Color(0xFFE11D48)
    val DangerGlass = Color(0xBCE11D48)     // ~74% luminous liquid ruby glass
    val DangerTint = Color(0x1FE11D48)
    val DangerSoft = Color(0x78FFE4E8)

    val Warning = Color(0xFFD97706)
    val WarningTint = Color(0x22D97706)
    val Neutral = Color(0xFF64748B)

    // Translucent recessed surfaces over glass cards
    val Track = Color(0x240F172A)
    val InputFill = Color(0x88FFFFFF)       // crisp bright frosty glass input box
    val InputBorder = Color(0xB8FFFFFF)
    val SwitchOff = Color(0x2E0F172A)

    // Crisp deep ink typography over luminous glass
    val TextPrimary = Color(0xFF0F172A)
    val TextSecondary = Color(0xFF334155)
    val TextTertiary = Color(0xFF64748B)

    // Luminous glass optics & soft shadows
    val RimLight = Color(0xFFFFFFFF)
    val RimShade = Color(0x330F172A)
    val GlassAmbient = Color(0x180F172A)
    val GlassSpot = Color(0x220F172A)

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
