package com.gravbox.mobile.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

/**
 * Pure Crystal Liquid Glass (light gallery) palette.
 *
 * Achromatic obsidian ink + crystal-clear refractive glass + restrained semantic status dots
 * (zero heavy blue chrome, matching liquidglass.onemorethink.dev).
 */
object GravBoxColors {
    // Luminous pearl-porcelain gallery canvas
    val CanvasTop = Color(0xFFF6F7FB)
    val Canvas = Color(0xFFF0F2F7)
    val CanvasBottom = Color(0xFFE7EBF3)

    // Translucent crystal glass panel & control veils
    val Panel = Color(0x88FFFFFF)           // ~53% milky crystal glass over GPU blur + refraction
    val PanelBorder = Color(0x99FFFFFF)
    val Hairline = Color(0x18141418)        // crisp 9% graphite hairline over glass

    // Crystal optical veils
    val GlassCrystalVeil = Color(0x38FFFFFF)    // ~22% pure clear glass
    val GlassDockVeil = Color(0x3DFFFFFF)       // ~24% floating dock glass
    val GlassOrbVeil = Color(0x26FFFFFF)        // ~15% ultra-clear convex lens orb
    val GlassSmokePrimary = Color(0xBE16161C)   // ~75% smoked obsidian crystal glass for primary CTA

    // Recessed frosted surfaces
    val Track = Color(0x17141418)
    val InputFill = Color(0x70FFFFFF)
    val SwitchOff = Color(0x26141418)

    // Achromatic Obsidian primary + semantic accents ONLY
    val Primary = Color(0xFF141418)
    val PrimaryPressed = Color(0xFF09090B)
    val PrimaryTint = Color(0x14141418)

    val Success = Color(0xFF16A34A)
    val SuccessGlass = Color(0xB815803D)
    val SuccessTint = Color(0x1C16A34A)

    val Danger = Color(0xFFDC2626)
    val DangerGlass = Color(0xBDDC2626)
    val DangerTint = Color(0x1ADC2626)
    val DangerSoft = Color(0x88FFF0F0)

    val Warning = Color(0xFFD97706)
    val WarningTint = Color(0x1FD97706)
    val Neutral = Color(0xFF71717A)

    // Crisp obsidian gallery typography
    val TextPrimary = Color(0xFF111114)
    val TextSecondary = Color(0xFF52525B)
    val TextTertiary = Color(0xFF8A8A94)

    // Glass rim optics & soft floating shadows
    val RimLight = Color(0xFFFFFFFF)
    val RimShade = Color(0x40141418)
    val GlassAmbient = Color(0x1A0F172A)
    val GlassSpot = Color(0x220F172A)

    // Dark smoked glass terminal
    val Terminal = Color(0xE816161B)
    val TerminalText = Color(0xFFE4E4E7)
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
