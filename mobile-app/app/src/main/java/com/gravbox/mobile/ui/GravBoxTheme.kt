package com.gravbox.mobile.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

object GravBoxColors {
    val Background = Color(0xFF0B1020)
    val Surface = Color(0xFF131B2E)
    val SurfaceVariant = Color(0xFF1B263F)
    val Primary = Color(0xFF00D6B9)
    val OnPrimary = Color(0xFF05201B)
    val Danger = Color(0xFFEF4444)
    val DangerDark = Color(0xFF7F1D1D)
    val Success = Color(0xFF10B981)
    val Warning = Color(0xFFF59E0B)
    val TextPrimary = Color(0xFFF1F5F9)
    val TextSecondary = Color(0xFF94A3B8)
    val Outline = Color(0xFF2B3A5A)
}

private val GravBoxDarkColorScheme = darkColorScheme(
    primary = GravBoxColors.Primary,
    onPrimary = GravBoxColors.OnPrimary,
    secondary = Color(0xFF38BDF8),
    onSecondary = Color(0xFF082032),
    background = GravBoxColors.Background,
    onBackground = GravBoxColors.TextPrimary,
    surface = GravBoxColors.Surface,
    onSurface = GravBoxColors.TextPrimary,
    surfaceVariant = GravBoxColors.SurfaceVariant,
    onSurfaceVariant = GravBoxColors.TextSecondary,
    error = GravBoxColors.Danger,
    onError = Color.White,
    outline = GravBoxColors.Outline,
)

@Composable
fun GravBoxTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = GravBoxDarkColorScheme,
        content = content,
    )
}
