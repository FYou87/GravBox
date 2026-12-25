package com.gravbox.mobile.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

/**
 * Apple Liquid Glass (light) palette.
 *
 * Rule of thumb (liquidglass.onemorethink.dev/docs/layout): glass lives on the controls,
 * panels stay plain crisp white on a soft gallery canvas.
 */
object GravBoxColors {
    // Canvas
    val Canvas = Color(0xFFF7F7F8)
    val CanvasTop = Color(0xFFFAFAFB)
    val CanvasBottom = Color(0xFFF3F3F5)

    // Plain panels
    val Panel = Color(0xFFFFFFFF)
    val PanelBorder = Color(0xFFE5E5E7)
    val Hairline = Color(0xFFECECEF)

    // Recessed surfaces
    val Track = Color(0xFFEFEFF4)
    val InputFill = Color(0xFFF5F5F7)
    val SwitchOff = Color(0xFFE2E2E7)

    // Apple system accents
    val Primary = Color(0xFF007AFF)
    val PrimaryPressed = Color(0xFF0062CC)
    val PrimaryTint = Color(0x1F007AFF)
    val Success = Color(0xFF34C759)
    val SuccessTint = Color(0x1A34C759)
    val Danger = Color(0xFFFF3B30)
    val DangerTint = Color(0x18FF3B30)
    val DangerSoft = Color(0xFFFFF2F1)
    val Warning = Color(0xFFFF9500)
    val WarningTint = Color(0x1FFF9500)
    val Neutral = Color(0xFF8E8E93)

    // Text
    val TextPrimary = Color(0xFF1D1D1F)
    val TextSecondary = Color(0xFF6E6E73)
    val TextTertiary = Color(0xFF8E8E93)

    // Glass optics
    val RimLight = Color(0xFFFFFFFF)
    val RimShade = Color(0xFFD1D1D6)
    val GlassAmbient = Color(0x16000000)
    val GlassSpot = Color(0x1A000000)

    // Apple dark terminal
    val Terminal = Color(0xFF1C1C1E)
    val TerminalText = Color(0xFFE5E5EA)
    val TerminalDim = Color(0xFF8E8E93)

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
