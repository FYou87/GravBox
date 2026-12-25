package dev.liquidglass

/**
 * Liquid Glass Android — complete native Kotlin View port of all 22 Liquid Glass UI components
 * + rolling counter & text swap helpers, powered by AGSL `RuntimeShader` (API 33+) with
 * automatic fallback to translucent Canvas specular glass (API 26–32).
 *
 * Zero Compose dependency. Zero third-party graphics libraries.
 *
 * Component index (matches https://liquidglass.onemorethink.dev/docs):
 * 01. Press    — [dev.liquidglass.components.GlassButton]
 * 02. Merge    — [dev.liquidglass.components.GlassActionButton]
 * 03. Travel   — [dev.liquidglass.components.GlassTabs]
 * 04. Navigate — [dev.liquidglass.components.GlassTabBar]
 * 05. Flow     — [dev.liquidglass.components.GlassBadge]
 * 06. Drag     — [dev.liquidglass.components.GlassSlideToConfirm]
 * 07. Hold     — [dev.liquidglass.components.GlassCard]
 * 08. Slide    — [dev.liquidglass.components.GlassSlider]
 * 09. Flip     — [dev.liquidglass.components.GlassSwitch]
 * 10. Tick     — [dev.liquidglass.components.GlassCheckbox]
 * 11. Stretch  — [dev.liquidglass.components.GlassSelect]
 * 12. Share    — [dev.liquidglass.components.GlassButtonGroup]
 * 13. Open     — [dev.liquidglass.components.GlassDropdownMenu]
 * 14. Unfold   — [dev.liquidglass.components.GlassPopover]
 * 15. Grow     — [dev.liquidglass.components.GlassMenu]
 * 16. Find     — [dev.liquidglass.components.GlassSearch]
 * 17. Type     — [dev.liquidglass.components.GlassInput]
 * 18. Rise     — [dev.liquidglass.components.GlassDialog]
 * 19. Expand   — [dev.liquidglass.components.GlassAccordion]
 * 20. Arrive   — [dev.liquidglass.components.GlassToaster]
 * 21. Spin     — [dev.liquidglass.components.GlassDateReel]
 * 22. Turn     — [dev.liquidglass.components.GlassSweep]
 *
 * Utilities:
 * - [dev.liquidglass.core.GlassBackdropLayout]
 * - [dev.liquidglass.core.GlassSurfaceView]
 * - [dev.liquidglass.core.GlassCounter]
 * - [dev.liquidglass.core.GlassSwapText]
 * - [dev.liquidglass.core.GlassConfig]
 */
object LiquidGlass {
    const val VERSION = "1.0.0"
}
