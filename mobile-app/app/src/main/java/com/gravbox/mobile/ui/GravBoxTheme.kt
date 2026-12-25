package com.gravbox.mobile.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

/**
 * Liquid Glass Light Gallery palette (strictly aligned with liquidglass.onemorethink.dev/docs):
 * - Ultra-clean neutral gallery canvas (#F5F5F7)
 * - Plain crisp white panels (#FFFFFF) with 1px hairline borders (#E6E6EB)
 * - Pure achromatic crystal glass controls + crisp obsidian ink (#111114) — zero heavy blue!
 */
object GravBoxColors {
    // Pure gallery canvas
    val CanvasTop = Color(0xFFF7F7F9)
    val Canvas = Color(0xFFF4F4F7)
    val CanvasBottom = Color(0xFFF0F0F4)

    // Plain crisp white panels (zero muddy bevels)
    val Panel = Color(0xFFFFFFFF)
    val PanelBorder = Color(0xFFE5E5EA)
    val Hairline = Color(0xFFECECF0)

    // Crystal optical veils (for hero floating AGSL glass controls)
    val GlassDockVeil = Color(0xA6FFFFFF)       // ~65% bright Apple iOS 26 milky crystal frost
    val GlassOrbVeil = Color(0x40FFFFFF)        // ~25% ultra-clear convex magnifying orb

    // Recessed surfaces (high contrast against white panels!)
    val Track = Color(0xFFEBEBF0)
    val InputFill = Color(0xFFF2F2F7)
    val InputBorder = Color(0xFFE0E0E6)
    val SwitchOff = Color(0xFFDCDCE2)

    // Achromatic Obsidian primary + semantic accents ONLY
    val Primary = Color(0xFF141418)
    val PrimaryPressed = Color(0xFF09090B)
    val PrimaryTint = Color(0x12141418)

    val Success = Color(0xFF16A34A)
    val SuccessTint = Color(0x1816A34A)

    val Danger = Color(0xFFDC2626)
    val DangerTint = Color(0x16DC2626)
    val DangerSoft = Color(0xFFFFF5F5)

    val Warning = Color(0xFFD97706)
    val WarningTint = Color(0x1CD97706)
    val Neutral = Color(0xFF71717A)

    // Crisp obsidian typography
    val TextPrimary = Color(0xFF111114)
    val TextSecondary = Color(0xFF5C5C66)
    val TextTertiary = Color(0xFF8E8E98)

    // Glass rim optics & soft floating shadows
    val RimLight = Color(0xFFFFFFFF)
    val RimShade = Color(0x28000000)
    val GlassAmbient = Color(0x14000000)
    val GlassSpot = Color(0x1E000000)

    // Clean dark terminal inset
    val Terminal = Color(0xFF16161A)
    val TerminalText = Color(0xFFE4E4E7)
    val TerminalDim = Color(0xFF8E8E98)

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
