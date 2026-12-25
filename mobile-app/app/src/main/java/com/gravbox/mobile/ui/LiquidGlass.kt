package com.gravbox.mobile.ui

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.ContentTransform
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.animateContentSize
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animate
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.keyframes
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.scaleIn
import androidx.compose.animation.scaleOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.Orientation
import androidx.compose.foundation.gestures.draggable
import androidx.compose.foundation.gestures.rememberDraggableState
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsDraggedAsState
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.coerceAtLeast
import androidx.compose.ui.unit.coerceAtMost
import androidx.compose.ui.unit.coerceIn
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.roundToInt
import kotlin.math.sin

// ---------------------------------------------------------------------------------------------
// Pure Crystal Liquid Glass Components (AGSL GPU refraction + chromatic dispersion + spring)
// ---------------------------------------------------------------------------------------------

val CapsuleShape = RoundedCornerShape(percent = 50)
val PanelShape = RoundedCornerShape(22.dp)
val InputShape = RoundedCornerShape(14.dp)

val ScreenHPad = 16.dp
val PanelGap = 12.dp
val GlassDockClearance = 104.dp

enum class GlassSize(
    val height: Dp,
    val hPad: Dp,
    val fontSize: TextUnit,
    val iconSize: Dp,
    val elevation: Dp,
) {
    Sm(34.dp, 13.dp, 13.sp, 15.dp, 4.dp),
    Md(42.dp, 16.dp, 15.sp, 17.dp, 6.dp),
    Lg(50.dp, 20.dp, 16.sp, 19.dp, 9.dp),
}

enum class GlassTone { Clear, Primary, Danger, Success }

fun GlassTone.tint(): Color? = when (this) {
    GlassTone.Clear -> null
    GlassTone.Primary -> GravBoxColors.GlassSmokePrimary
    GlassTone.Danger -> GravBoxColors.DangerGlass
    GlassTone.Success -> GravBoxColors.SuccessGlass
}

fun GlassTone.accentColor(): Color = when (this) {
    GlassTone.Clear -> GravBoxColors.TextPrimary
    GlassTone.Primary -> GravBoxColors.Primary
    GlassTone.Danger -> GravBoxColors.Danger
    GlassTone.Success -> GravBoxColors.Success
}

private val LiquidPressSpecX = spring<Float>(dampingRatio = 0.52f, stiffness = 400f)
private val LiquidPressSpecY = spring<Float>(dampingRatio = 0.46f, stiffness = 310f)

/**
 * Real GPU-accelerated Liquid Glass surface modifier (AGSL RuntimeShader on Android 13+).
 * Samples [backdrop] (defaulting to [LocalBgBackdrop]), applies real Gaussian blur +
 * SDF Snell lens refraction + 7-spectrum chromatic dispersion + 45° Fresnel specular rim.
 */
@Composable
fun Modifier.liquidGlass(
    shape: Shape = CapsuleShape,
    tint: Color? = null,
    elevation: Dp = 8.dp,
    clearAlpha: Float = 0.24f,
    blurRadius: Dp = 6.dp,
    refractionHeight: Dp = 14.dp,
    refractionAmount: Dp = 22.dp,
    chromaticAberration: Float = 1.05f,
    specularStrength: Float = 1.0f,
    samplePadding: Dp = 14.dp,
    backdrop: LiquidBackdropState? = LocalBgBackdrop.current,
    observeScroll: Boolean = true,
): Modifier {
    val isDarkTint = tint != null
    val effectiveTint = tint ?: Color.White.copy(alpha = clearAlpha.coerceIn(0.08f, 0.72f))
    return this
        .shadow(
            elevation = elevation,
            shape = shape,
            clip = false,
            ambientColor = GravBoxColors.GlassAmbient,
            spotColor = GravBoxColors.GlassSpot,
        )
        .liquidGlassLens(
            backdrop = backdrop,
            shape = shape,
            tintColor = effectiveTint,
            blurRadius = blurRadius,
            refractionHeight = refractionHeight,
            refractionAmount = refractionAmount,
            depthEffect = if (shape === CircleShape) 1.0f else 0.65f,
            chromaticAberration = chromaticAberration,
            specularStrength = if (isDarkTint) specularStrength * 0.72f else specularStrength,
            samplePadding = samplePadding,
            darkGlass = isDarkTint,
            observeScroll = observeScroll,
        )
}

/** Asymmetric organic squash-and-rebound liquid press feedback. */
@Composable
fun Modifier.liquidPress(
    interactionSource: MutableInteractionSource,
    enabled: Boolean = true,
): Modifier {
    val pressed by interactionSource.collectIsPressedAsState()
    val active = pressed && enabled
    val sx by animateFloatAsState(if (active) 1.045f else 1f, LiquidPressSpecX, label = "liquidPressX")
    val sy by animateFloatAsState(if (active) 0.935f else 1f, LiquidPressSpecY, label = "liquidPressY")
    return this.graphicsLayer {
        scaleX = sx
        scaleY = sy
    }
}

/** Subtle spring slide + fade used for mode and sub-tab switches. */
fun glassContentTransform(forward: Boolean): ContentTransform {
    val dir = if (forward) 1 else -1
    val enter = slideInHorizontally(
        animationSpec = spring(dampingRatio = 0.86f, stiffness = 380f),
        initialOffsetX = { width -> dir * width / 5 },
    ) + fadeIn(tween(220))
    val exit = slideOutHorizontally(
        animationSpec = spring(dampingRatio = 0.86f, stiffness = 380f),
        targetOffsetX = { width -> -dir * width / 5 },
    ) + fadeOut(tween(160))
    return enter togetherWith exit
}

// ---------------------------------------------------------------------------------------------
// Frosted Crystal Liquid Glass Panels & Rows
// ---------------------------------------------------------------------------------------------

@Composable
fun GlassPanel(
    modifier: Modifier = Modifier,
    containerColor: Color = GravBoxColors.Panel,
    borderColor: Color = GravBoxColors.PanelBorder,
    contentPadding: PaddingValues = PaddingValues(16.dp),
    verticalSpacing: Dp = 12.dp,
    content: @Composable ColumnScope.() -> Unit,
) {
    val bg by animateColorAsState(containerColor, tween(260), label = "panelBg")
    val accentRing by animateColorAsState(borderColor, tween(260), label = "panelBorder")
    val backdrop = LocalBgBackdrop.current
    Column(
        modifier = modifier
            .fillMaxWidth()
            .shadow(
                elevation = 10.dp,
                shape = PanelShape,
                clip = false,
                ambientColor = GravBoxColors.GlassAmbient,
                spotColor = GravBoxColors.GlassSpot,
            )
            .liquidGlassLens(
                backdrop = backdrop,
                shape = PanelShape,
                tintColor = bg,
                blurRadius = 14.dp,
                refractionHeight = 16.dp,
                refractionAmount = 18.dp,
                depthEffect = 0.45f,
                chromaticAberration = 0.70f,
                specularStrength = 0.92f,
                samplePadding = 16.dp,
                darkGlass = false,
            )
            .then(
                if (accentRing != GravBoxColors.PanelBorder) {
                    Modifier.border(1.dp, accentRing, PanelShape)
                } else {
                    Modifier
                },
            )
            .animateContentSize(spring(dampingRatio = 0.78f, stiffness = 360f))
            .padding(contentPadding),
        verticalArrangement = Arrangement.spacedBy(verticalSpacing),
        content = content,
    )
}

@Composable
fun GlassHairline(modifier: Modifier = Modifier, startIndent: Dp = 0.dp) {
    Box(
        modifier = modifier
            .padding(start = startIndent)
            .fillMaxWidth()
            .height(0.6.dp)
            .background(GravBoxColors.Hairline),
    )
}

@Composable
fun GlassSectionCaption(text: String, modifier: Modifier = Modifier) {
    Text(
        text = text,
        modifier = modifier.padding(start = 4.dp, top = 4.dp),
        fontSize = 13.sp,
        fontWeight = FontWeight.Medium,
        color = GravBoxColors.TextSecondary,
        maxLines = 1,
        overflow = TextOverflow.Ellipsis,
    )
}

@Composable
fun GlassPanelHeader(
    title: String,
    modifier: Modifier = Modifier,
    subtitle: String? = null,
    titleColor: Color = GravBoxColors.TextPrimary,
    badge: (@Composable () -> Unit)? = null,
    trailing: (@Composable RowScope.() -> Unit)? = null,
) {
    Row(
        modifier = modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Text(
                    text = title,
                    fontSize = 17.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = titleColor,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f, fill = false),
                )
                badge?.invoke()
            }
            if (subtitle != null) {
                Text(
                    text = subtitle,
                    fontSize = 13.sp,
                    color = GravBoxColors.TextSecondary,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
        if (trailing != null) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                content = trailing,
            )
        }
    }
}

/** Leading-edge label, trailing-edge value/control. */
@Composable
fun GlassListRow(
    title: String,
    modifier: Modifier = Modifier,
    subtitle: String? = null,
    icon: ImageVector? = null,
    iconTint: Color = GravBoxColors.TextPrimary,
    titleBadge: (@Composable () -> Unit)? = null,
    trailing: (@Composable RowScope.() -> Unit)? = null,
) {
    Row(
        modifier = modifier
            .fillMaxWidth()
            .heightIn(min = 44.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        if (icon != null) {
            Box(
                modifier = Modifier
                    .size(32.dp)
                    .clip(RoundedCornerShape(10.dp))
                    .background(iconTint.copy(alpha = 0.09f))
                    .border(0.75.dp, Color.White.copy(alpha = 0.75f), RoundedCornerShape(10.dp)),
                contentAlignment = Alignment.Center,
            ) {
                Icon(icon, contentDescription = null, tint = iconTint, modifier = Modifier.size(18.dp))
            }
        }
        Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Text(
                    text = title,
                    fontSize = 15.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = GravBoxColors.TextPrimary,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f, fill = false),
                )
                titleBadge?.invoke()
            }
            if (subtitle != null) {
                Text(
                    text = subtitle,
                    fontSize = 13.sp,
                    color = GravBoxColors.TextSecondary,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
        if (trailing != null) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                content = trailing,
            )
        }
    }
}

@Composable
fun GlassKeyValueRow(
    label: String,
    value: String,
    modifier: Modifier = Modifier,
    monospace: Boolean = false,
    valueColor: Color = GravBoxColors.TextPrimary,
) {
    Row(
        modifier = modifier
            .fillMaxWidth()
            .heightIn(min = 32.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        Text(
            text = label,
            fontSize = 14.sp,
            color = GravBoxColors.TextSecondary,
            maxLines = 1,
        )
        Spacer(modifier = Modifier.width(16.dp))
        Text(
            text = value,
            fontSize = 14.sp,
            fontFamily = if (monospace) FontFamily.Monospace else FontFamily.Default,
            color = valueColor,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            textAlign = TextAlign.End,
            modifier = Modifier.weight(1f, fill = false),
        )
    }
}

/** Spring-expanding crystal disclosure panel for diagnostics & helper commands. */
@Composable
fun GlassDisclosure(
    title: String,
    modifier: Modifier = Modifier,
    subtitle: String? = null,
    icon: ImageVector? = null,
    iconTint: Color = GravBoxColors.TextPrimary,
    initiallyExpanded: Boolean = false,
    content: @Composable ColumnScope.() -> Unit,
) {
    var expanded by rememberSaveable { mutableStateOf(initiallyExpanded) }
    val rotation by animateFloatAsState(
        targetValue = if (expanded) 180f else 0f,
        animationSpec = spring(dampingRatio = 0.7f, stiffness = 380f),
        label = "disclosureChevron",
    )
    GlassPanel(modifier = modifier, verticalSpacing = 0.dp) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(10.dp))
                .clickable(role = Role.Button) { expanded = !expanded },
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            if (icon != null) {
                Box(
                    modifier = Modifier
                        .size(32.dp)
                        .clip(RoundedCornerShape(10.dp))
                        .background(iconTint.copy(alpha = 0.09f))
                        .border(0.75.dp, Color.White.copy(alpha = 0.75f), RoundedCornerShape(10.dp)),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(icon, contentDescription = null, tint = iconTint, modifier = Modifier.size(18.dp))
                }
            }
            Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(
                    text = title,
                    fontSize = 15.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = GravBoxColors.TextPrimary,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                if (subtitle != null) {
                    Text(
                        text = subtitle,
                        fontSize = 13.sp,
                        color = GravBoxColors.TextSecondary,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
            Icon(
                imageVector = Icons.Rounded.ExpandMore,
                contentDescription = null,
                tint = GravBoxColors.TextTertiary,
                modifier = Modifier
                    .size(22.dp)
                    .graphicsLayer { rotationZ = rotation },
            )
        }
        AnimatedVisibility(
            visible = expanded,
            enter = expandVertically(spring(dampingRatio = 0.78f, stiffness = 360f)) + fadeIn(tween(220)),
            exit = shrinkVertically(spring(dampingRatio = 0.9f, stiffness = 420f)) + fadeOut(tween(140)),
        ) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(top = 14.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
                content = content,
            )
        }
    }
}

/** Soft translucent inline notice banner. */
@Composable
fun GlassBanner(
    message: String,
    color: Color,
    icon: ImageVector,
    modifier: Modifier = Modifier,
    action: (@Composable () -> Unit)? = null,
) {
    Column(
        modifier = modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(14.dp))
            .background(color.copy(alpha = 0.09f))
            .border(0.75.dp, color.copy(alpha = 0.22f), RoundedCornerShape(14.dp))
            .padding(horizontal = 14.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Row(verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Icon(
                imageVector = icon,
                contentDescription = null,
                tint = color,
                modifier = Modifier
                    .padding(top = 1.dp)
                    .size(18.dp),
            )
            Text(
                text = message,
                fontSize = 14.sp,
                lineHeight = 19.sp,
                color = GravBoxColors.TextPrimary,
                modifier = Modifier.weight(1f),
            )
        }
        action?.invoke()
    }
}

// ---------------------------------------------------------------------------------------------
// Real Refractive Liquid Glass Controls
// ---------------------------------------------------------------------------------------------

/** verb: press — real GPU-refracting crystal capsule button. */
@Composable
fun GlassButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
    tone: GlassTone = GlassTone.Clear,
    size: GlassSize = GlassSize.Md,
    enabled: Boolean = true,
    loading: Boolean = false,
    contentColor: Color? = null,
) {
    val interaction = remember { MutableInteractionSource() }
    val tint = tone.tint()
    val fg = contentColor ?: if (tint != null) Color.White else GravBoxColors.TextPrimary
    Box(
        modifier = modifier
            .height(size.height)
            .liquidPress(interaction, enabled && !loading)
            .graphicsLayer { alpha = if (enabled) 1f else 0.42f }
            .liquidGlass(
                shape = CapsuleShape,
                tint = tint,
                elevation = if (enabled) size.elevation else 0.dp,
                clearAlpha = 0.22f,
                blurRadius = 4.dp,
                refractionHeight = 13.dp,
                refractionAmount = 22.dp,
                chromaticAberration = 1.15f,
            )
            .clickable(
                interactionSource = interaction,
                indication = null,
                enabled = enabled && !loading,
                role = Role.Button,
                onClick = onClick,
            )
            .padding(horizontal = size.hPad),
        contentAlignment = Alignment.Center,
    ) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            if (loading) {
                CircularProgressIndicator(
                    modifier = Modifier.size(size.iconSize),
                    strokeWidth = 2.dp,
                    color = fg,
                )
            } else if (icon != null) {
                Icon(icon, contentDescription = null, tint = fg, modifier = Modifier.size(size.iconSize))
            }
            Text(
                text = text,
                fontSize = size.fontSize,
                fontWeight = FontWeight.SemiBold,
                color = fg,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}

/** verb: merge — primary smoked-obsidian crystal glass CTA (zero blue chrome). */
@Composable
fun GlassActionButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
    tone: GlassTone = GlassTone.Primary,
    enabled: Boolean = true,
    loading: Boolean = false,
) {
    GlassButton(
        text = text,
        onClick = onClick,
        modifier = modifier,
        icon = icon,
        tone = tone,
        size = GlassSize.Lg,
        enabled = enabled,
        loading = loading,
    )
}

/** Circular crystal-lens icon button. */
@Composable
fun GlassIconButton(
    icon: ImageVector,
    contentDescription: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    size: GlassSize = GlassSize.Md,
    tone: GlassTone = GlassTone.Clear,
    enabled: Boolean = true,
    loading: Boolean = false,
    iconTint: Color? = null,
) {
    val interaction = remember { MutableInteractionSource() }
    val tint = tone.tint()
    val fg = iconTint ?: if (tint != null) Color.White else GravBoxColors.TextPrimary
    Box(
        modifier = modifier
            .size(size.height)
            .liquidPress(interaction, enabled && !loading)
            .graphicsLayer { alpha = if (enabled) 1f else 0.42f }
            .liquidGlass(
                shape = CircleShape,
                tint = tint,
                elevation = if (enabled) size.elevation else 0.dp,
                clearAlpha = 0.22f,
                blurRadius = 3.dp,
                refractionHeight = 14.dp,
                refractionAmount = 24.dp,
                chromaticAberration = 1.2f,
            )
            .clickable(
                interactionSource = interaction,
                indication = null,
                enabled = enabled && !loading,
                role = Role.Button,
                onClick = onClick,
            ),
        contentAlignment = Alignment.Center,
    ) {
        if (loading) {
            CircularProgressIndicator(
                modifier = Modifier.size(size.iconSize),
                strokeWidth = 2.dp,
                color = fg,
            )
        } else {
            Icon(
                imageVector = icon,
                contentDescription = contentDescription,
                tint = fg,
                modifier = Modifier.size(size.iconSize + 1.dp),
            )
        }
    }
}

/** Grouped liquid-glass capsule holding utility icon actions separated by crisp hairlines. */
data class GlassGroupAction(
    val icon: ImageVector,
    val contentDescription: String,
    val onClick: () -> Unit,
    val enabled: Boolean = true,
    val loading: Boolean = false,
    val tint: Color? = null,
)

@Composable
fun GlassButtonGroup(
    actions: List<GlassGroupAction>,
    modifier: Modifier = Modifier,
    size: GlassSize = GlassSize.Md,
) {
    Row(
        modifier = modifier
            .height(size.height)
            .liquidGlass(
                shape = CapsuleShape,
                tint = null,
                elevation = size.elevation,
                clearAlpha = 0.24f,
                blurRadius = 5.dp,
                refractionHeight = 14.dp,
                refractionAmount = 22.dp,
                chromaticAberration = 1.15f,
            ),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        actions.forEachIndexed { index, action ->
            if (index > 0) {
                Box(
                    modifier = Modifier
                        .width(0.6.dp)
                        .height(size.height * 0.48f)
                        .background(GravBoxColors.Hairline),
                )
            }
            val interaction = remember { MutableInteractionSource() }
            val fg = action.tint ?: GravBoxColors.TextPrimary
            Box(
                modifier = Modifier
                    .width(size.height + 4.dp)
                    .fillMaxHeight()
                    .liquidPress(interaction, action.enabled && !action.loading)
                    .graphicsLayer { alpha = if (action.enabled) 1f else 0.36f }
                    .clickable(
                        interactionSource = interaction,
                        indication = null,
                        enabled = action.enabled && !action.loading,
                        role = Role.Button,
                        onClick = action.onClick,
                    ),
                contentAlignment = Alignment.Center,
            ) {
                if (action.loading) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(size.iconSize),
                        strokeWidth = 2.dp,
                        color = GravBoxColors.TextPrimary,
                    )
                } else {
                    Icon(
                        imageVector = action.icon,
                        contentDescription = action.contentDescription,
                        tint = fg,
                        modifier = Modifier.size(size.iconSize + 1.dp),
                    )
                }
            }
        }
    }
}

/** Selectable 34dp crystal choice chip (achromatic obsidian check, zero blue). */
@Composable
fun GlassChip(
    text: String,
    selected: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    monospace: Boolean = true,
) {
    val interaction = remember { MutableInteractionSource() }
    val fg by animateColorAsState(
        targetValue = if (selected) GravBoxColors.TextPrimary else GravBoxColors.TextSecondary,
        animationSpec = tween(200),
        label = "chipFg",
    )
    val base = modifier
        .height(GlassSize.Sm.height)
        .liquidPress(interaction)
    val surface = if (selected) {
        base.liquidGlass(
            shape = CapsuleShape,
            tint = null,
            elevation = 5.dp,
            clearAlpha = 0.42f,
            blurRadius = 3.dp,
            refractionHeight = 10.dp,
            refractionAmount = 16.dp,
            chromaticAberration = 0.9f,
        )
    } else {
        base
            .clip(CapsuleShape)
            .background(GravBoxColors.Track)
            .border(0.6.dp, Color.White.copy(alpha = 0.45f), CapsuleShape)
    }
    Row(
        modifier = surface
            .clickable(
                interactionSource = interaction,
                indication = null,
                role = Role.RadioButton,
                onClick = onClick,
            )
            .padding(horizontal = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.Center,
    ) {
        AnimatedVisibility(
            visible = selected,
            enter = scaleIn(spring(dampingRatio = 0.5f, stiffness = 420f)) + fadeIn(tween(140)),
            exit = scaleOut(spring(dampingRatio = 0.9f, stiffness = 500f)) + fadeOut(tween(100)),
        ) {
            Icon(
                imageVector = Icons.Rounded.Check,
                contentDescription = null,
                tint = GravBoxColors.TextPrimary,
                modifier = Modifier
                    .padding(end = 4.dp)
                    .size(14.dp),
            )
        }
        Text(
            text = text,
            fontSize = 13.sp,
            fontFamily = if (monospace) FontFamily.Monospace else FontFamily.Default,
            fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Medium,
            color = fg,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

/** verb: flow — strictly one short word badge with subtle glass rim. */
@Composable
fun GlassBadge(
    text: String,
    color: Color,
    modifier: Modifier = Modifier,
) {
    Row(
        modifier = modifier
            .height(24.dp)
            .clip(CapsuleShape)
            .background(color.copy(alpha = 0.12f))
            .border(0.75.dp, color.copy(alpha = 0.25f), CapsuleShape)
            .padding(horizontal = 9.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(5.dp),
    ) {
        Box(
            modifier = Modifier
                .size(6.dp)
                .clip(CircleShape)
                .background(color),
        )
        Text(
            text = text,
            fontSize = 12.sp,
            fontWeight = FontWeight.SemiBold,
            color = color,
            maxLines = 1,
        )
    }
}

/** 34dp crystal capsule with a breathing status dot (samples content backdrop in floating top bar). */
@Composable
fun GlassStatusCapsule(
    label: String,
    color: Color,
    modifier: Modifier = Modifier,
    breathing: Boolean = true,
    backdrop: LiquidBackdropState? = LocalContentBackdrop.current ?: LocalBgBackdrop.current,
) {
    val transition = rememberInfiniteTransition(label = "statusBreath")
    val pulse by transition.animateFloat(
        initialValue = 0f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(tween(1100), RepeatMode.Reverse),
        label = "statusPulse",
    )
    val p = if (breathing) pulse else 1f
    Row(
        modifier = modifier
            .height(GlassSize.Sm.height)
            .liquidGlass(
                shape = CapsuleShape,
                tint = null,
                elevation = 6.dp,
                clearAlpha = 0.26f,
                blurRadius = 6.dp,
                refractionHeight = 12.dp,
                refractionAmount = 18.dp,
                chromaticAberration = 1.0f,
                backdrop = backdrop,
            )
            .padding(horizontal = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(7.dp),
    ) {
        Box(modifier = Modifier.size(14.dp), contentAlignment = Alignment.Center) {
            Box(
                modifier = Modifier
                    .size(14.dp)
                    .graphicsLayer {
                        scaleX = 0.6f + 0.4f * p
                        scaleY = 0.6f + 0.4f * p
                        alpha = 0.35f * (1f - p) + 0.05f
                    }
                    .clip(CircleShape)
                    .background(color),
            )
            Box(
                modifier = Modifier
                    .size(8.dp)
                    .graphicsLayer { alpha = 0.7f + 0.3f * p }
                    .clip(CircleShape)
                    .background(color),
            )
        }
        Text(
            text = label,
            fontSize = 13.sp,
            fontWeight = FontWeight.SemiBold,
            color = GravBoxColors.TextPrimary,
            maxLines = 1,
        )
    }
}

/**
 * verb: travel — floating crystal-glass segmented switcher whose clear optical lens glides
 * smoothly with elastic velocity stretch and real GPU backdrop refraction.
 */
@Composable
fun GlassTabs(
    items: List<String>,
    selectedIndex: Int,
    onSelect: (Int) -> Unit,
    modifier: Modifier = Modifier,
    icons: List<ImageVector?> = emptyList(),
    dotColors: List<Color?> = emptyList(),
    backdrop: LiquidBackdropState? = LocalContentBackdrop.current ?: LocalBgBackdrop.current,
) {
    val count = items.size.coerceAtLeast(1)
    val safeIndex = selectedIndex.coerceIn(0, count - 1)
    BoxWithConstraints(
        modifier = modifier
            .fillMaxWidth()
            .height(44.dp)
            .liquidGlass(
                shape = CapsuleShape,
                tint = Color(0x28E8EBF2),
                elevation = 8.dp,
                blurRadius = 10.dp,
                refractionHeight = 14.dp,
                refractionAmount = 20.dp,
                chromaticAberration = 1.0f,
                backdrop = backdrop,
            )
            .padding(3.dp),
    ) {
        val segment = maxWidth / count
        val target = segment * safeIndex
        val lensX by animateDpAsState(
            targetValue = target,
            animationSpec = spring(dampingRatio = 0.70f, stiffness = 380f),
            label = "tabsLens",
        )
        val travel = if (segment.value > 0f) {
            (abs((lensX - target).value) / segment.value).coerceIn(0f, 1f)
        } else {
            0f
        }
        val stretch = 12.dp * travel
        val lensWidth = (segment + stretch).coerceAtMost(maxWidth)
        val clampedX = (lensX - stretch / 2).coerceIn(0.dp, (maxWidth - lensWidth).coerceAtLeast(0.dp))

        // Gliding optical crystal pill
        Box(
            modifier = Modifier
                .offset(x = clampedX)
                .width(lensWidth)
                .fillMaxHeight()
                .liquidGlass(
                    shape = CapsuleShape,
                    tint = null,
                    elevation = 5.dp,
                    clearAlpha = 0.52f,
                    blurRadius = 2.dp,
                    refractionHeight = 14.dp,
                    refractionAmount = 24.dp,
                    chromaticAberration = 1.25f,
                    backdrop = backdrop,
                ),
        )
        Row(modifier = Modifier.fillMaxSize()) {
            items.forEachIndexed { index, label ->
                val selected = index == safeIndex
                val fg by animateColorAsState(
                    targetValue = if (selected) GravBoxColors.TextPrimary else GravBoxColors.TextSecondary,
                    animationSpec = tween(200),
                    label = "tabFg",
                )
                Row(
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxHeight()
                        .clip(CapsuleShape)
                        .clickable(
                            interactionSource = remember { MutableInteractionSource() },
                            indication = null,
                            role = Role.Tab,
                        ) { onSelect(index) },
                    horizontalArrangement = Arrangement.Center,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    val icon = icons.getOrNull(index)
                    if (icon != null) {
                        Icon(icon, contentDescription = null, tint = fg, modifier = Modifier.size(16.dp))
                        Spacer(modifier = Modifier.width(6.dp))
                    }
                    Text(
                        text = label,
                        fontSize = 14.sp,
                        fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Medium,
                        color = fg,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    val dot = dotColors.getOrNull(index)
                    if (dot != null) {
                        Spacer(modifier = Modifier.width(6.dp))
                        Box(
                            modifier = Modifier
                                .size(6.dp)
                                .clip(CircleShape)
                                .background(dot),
                        )
                    }
                }
            }
        }
    }
}

data class GlassTabItem(val icon: ImageVector, val label: String)

/**
 * verb: navigate — floating real-refraction Liquid Glass bottom dock.
 * Samples [LocalContentBackdrop] so scrolling cards & text visibly blur, bend, and
 * disperse with prismatic edge caustics right behind the crystal capsule (zero blue tint!).
 */
@Composable
fun GlassTabBar(
    items: List<GlassTabItem>,
    selectedIndex: Int,
    onSelect: (Int) -> Unit,
    modifier: Modifier = Modifier,
    backdrop: LiquidBackdropState? = LocalContentBackdrop.current ?: LocalBgBackdrop.current,
) {
    val count = items.size.coerceAtLeast(1)
    val safeIndex = selectedIndex.coerceIn(0, count - 1)
    val itemWidth = 94.dp
    val dockWidth by animateDpAsState(
        targetValue = itemWidth * count + 12.dp,
        animationSpec = spring(dampingRatio = 0.76f, stiffness = 360f),
        label = "dockWidth",
    )
    Box(
        modifier = modifier
            .width(dockWidth)
            .height(64.dp)
            .liquidGlass(
                shape = CapsuleShape,
                tint = null,
                elevation = 18.dp,
                clearAlpha = 0.24f,
                blurRadius = 8.dp,
                refractionHeight = 18.dp,
                refractionAmount = 28.dp,
                chromaticAberration = 1.30f,
                specularStrength = 1.15f,
                samplePadding = 18.dp,
                backdrop = backdrop,
            )
            .padding(6.dp),
    ) {
        val target = itemWidth * safeIndex
        val lensX by animateDpAsState(
            targetValue = target,
            animationSpec = spring(dampingRatio = 0.68f, stiffness = 380f),
            label = "dockLens",
        )
        val travel = (abs((lensX - target).value) / itemWidth.value).coerceIn(0f, 1f)
        val stretch = 14.dp * travel
        val innerMaxWidth = itemWidth * count
        val lensWidth = (itemWidth + stretch).coerceAtMost(innerMaxWidth)
        val clampedX = (lensX - stretch / 2).coerceIn(0.dp, (innerMaxWidth - lensWidth).coerceAtLeast(0.dp))

        // Pure crystal inner selection lens (zero blue wash!)
        Box(
            modifier = Modifier
                .offset(x = clampedX)
                .width(lensWidth)
                .fillMaxHeight()
                .clip(CapsuleShape)
                .background(
                    Brush.verticalGradient(
                        listOf(
                            Color.White.copy(alpha = 0.72f),
                            Color(0xFFE8EBF2).copy(alpha = 0.42f),
                        ),
                    ),
                )
                .border(
                    width = 1.dp,
                    brush = Brush.linearGradient(
                        listOf(
                            Color.White.copy(alpha = 0.96f),
                            Color.White.copy(alpha = 0.22f),
                            Color.Black.copy(alpha = 0.08f),
                        ),
                    ),
                    shape = CapsuleShape,
                ),
        )

        Row(modifier = Modifier.fillMaxSize()) {
            items.forEachIndexed { index, item ->
                val selected = index == safeIndex
                val interaction = remember { MutableInteractionSource() }
                val fg by animateColorAsState(
                    targetValue = if (selected) GravBoxColors.TextPrimary else GravBoxColors.TextSecondary,
                    animationSpec = tween(200),
                    label = "dockFg",
                )
                Column(
                    modifier = Modifier
                        .width(itemWidth)
                        .fillMaxHeight()
                        .liquidPress(interaction)
                        .clip(CapsuleShape)
                        .clickable(
                            interactionSource = interaction,
                            indication = null,
                            role = Role.Tab,
                        ) { onSelect(index) },
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.Center,
                ) {
                    Icon(item.icon, contentDescription = null, tint = fg, modifier = Modifier.size(22.dp))
                    Spacer(modifier = Modifier.height(2.dp))
                    Text(
                        text = item.label,
                        fontSize = 11.sp,
                        fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
                        color = fg,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
        }
    }
}

/**
 * verb: drag — signature liquidglass.onemorethink.dev Slide-to-Confirm control!
 * The 52dp crystal orb thumb runs our GPU AGSL spherical refraction + 7-spectrum chromatic
 * dispersion shader over the live track backdrop so dragging visibly bends & magnifies the
 * text underneath the crystal glass lens.
 */
@Composable
fun GlassSlideToConfirm(
    text: String,
    onConfirmed: () -> Unit,
    modifier: Modifier = Modifier,
    tone: GlassTone = GlassTone.Danger,
    thumbIcon: ImageVector = Icons.Rounded.ChevronRight,
    enabled: Boolean = true,
    tapToConfirm: Boolean = false,
) {
    val accent = tone.accentColor()
    val haptic = LocalHapticFeedback.current
    val density = LocalDensity.current
    val currentOnConfirmed by rememberUpdatedState(onConfirmed)
    var dragX by remember { mutableFloatStateOf(0f) }
    var confirming by remember { mutableStateOf(false) }
    val dragInteraction = remember { MutableInteractionSource() }
    val tapInteraction = remember { MutableInteractionSource() }
    val dragging by dragInteraction.collectIsDraggedAsState()
    val thumbScale by animateFloatAsState(
        targetValue = if (dragging) 1.09f else 1f,
        animationSpec = spring(dampingRatio = 0.48f, stiffness = 360f),
        label = "slideThumbScale",
    )
    val trackHeight = 58.dp
    val thumbSize = 52.dp
    val pad = 3.dp
    val trackBackdrop = rememberLiquidBackdrop()

    BoxWithConstraints(
        modifier = modifier
            .fillMaxWidth()
            .height(trackHeight)
            .graphicsLayer { alpha = if (enabled) 1f else 0.45f }
            .semantics(mergeDescendants = true) {
                contentDescription = text
                role = Role.Button
                onClick(label = text, action = {
                    if (enabled) currentOnConfirmed()
                    enabled
                })
            },
    ) {
        val maxPx = with(density) { (maxWidth - thumbSize - pad * 2).toPx() }.coerceAtLeast(1f)
        val progress = (dragX / maxPx).coerceIn(0f, 1f)
        val fillWidth = with(density) { dragX.toDp() } + thumbSize

        // Sibling Layer 1: Track + progress glow + label recorded as live backdrop for the crystal orb
        Box(
            modifier = Modifier
                .fillMaxSize()
                .clip(CapsuleShape)
                .liquidBackdropSource(
                    state = trackBackdrop,
                    observeScroll = false,
                    invalidationKey = { dragX.roundToInt() },
                )
                .background(
                    Brush.verticalGradient(
                        listOf(Color(0xFFE3E6EE), Color(0xFFECEFF5)),
                    ),
                )
                .border(
                    width = 1.dp,
                    brush = Brush.verticalGradient(
                        listOf(Color.Black.copy(alpha = 0.08f), Color.White.copy(alpha = 0.85f)),
                    ),
                    shape = CapsuleShape,
                ),
        ) {
            Box(
                modifier = Modifier
                    .padding(pad)
                    .width(fillWidth)
                    .fillMaxHeight()
                    .clip(CapsuleShape)
                    .background(accent.copy(alpha = 0.14f + 0.48f * progress)),
            )

            Row(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(start = thumbSize + 10.dp, end = 18.dp)
                    .graphicsLayer { alpha = (1f - progress * 1.1f).coerceIn(0.15f, 1f) },
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.Center,
            ) {
                Text(
                    text = text,
                    fontSize = 15.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = GravBoxColors.TextPrimary.copy(alpha = 0.72f),
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                Spacer(modifier = Modifier.width(4.dp))
                Icon(
                    imageVector = Icons.Rounded.ChevronRight,
                    contentDescription = null,
                    tint = accent.copy(alpha = 0.72f),
                    modifier = Modifier.size(18.dp),
                )
            }
        }

        // Sibling Layer 2: Crystal-clear convex AGSL refractive lens orb dragging over trackBackdrop!
        Box(
            modifier = Modifier
                .padding(pad)
                .offset { IntOffset(dragX.roundToInt(), 0) }
                .size(thumbSize)
                .graphicsLayer {
                    val swell = sin(progress * PI).toFloat()
                    scaleX = thumbScale * (1f + 0.08f * swell)
                    scaleY = thumbScale * (1f - 0.03f * swell)
                }
                .liquidGlass(
                    shape = CircleShape,
                    tint = null,
                    elevation = 10.dp,
                    clearAlpha = 0.16f,
                    blurRadius = 1.dp,
                    refractionHeight = 22.dp,
                    refractionAmount = 32.dp,
                    chromaticAberration = 1.45f,
                    specularStrength = 1.25f,
                    samplePadding = 16.dp,
                    backdrop = trackBackdrop,
                    observeScroll = false,
                )
                .draggable(
                    state = rememberDraggableState { delta ->
                        if (!confirming) {
                            dragX = (dragX + delta).coerceIn(0f, maxPx)
                        }
                    },
                    orientation = Orientation.Horizontal,
                    enabled = enabled && !confirming,
                    interactionSource = dragInteraction,
                    onDragStopped = { _ ->
                        if (dragX >= maxPx * 0.80f) {
                            confirming = true
                            animate(
                                initialValue = dragX,
                                targetValue = maxPx,
                                animationSpec = spring(dampingRatio = 0.8f, stiffness = 500f),
                            ) { value, _ -> dragX = value }
                            haptic.performHapticFeedback(HapticFeedbackType.LongPress)
                            currentOnConfirmed()
                            delay(220L)
                            animate(
                                initialValue = dragX,
                                targetValue = 0f,
                                animationSpec = spring(dampingRatio = 0.62f, stiffness = 260f),
                            ) { value, _ -> dragX = value }
                            confirming = false
                        } else {
                            animate(
                                initialValue = dragX,
                                targetValue = 0f,
                                animationSpec = spring(dampingRatio = 0.45f, stiffness = 380f),
                            ) { value, _ -> dragX = value }
                        }
                    },
                )
                .then(
                    if (tapToConfirm) {
                        Modifier.clickable(
                            interactionSource = tapInteraction,
                            indication = null,
                            enabled = enabled && !confirming,
                        ) {
                            haptic.performHapticFeedback(HapticFeedbackType.LongPress)
                            currentOnConfirmed()
                        }
                    } else {
                        Modifier
                    },
                ),
            contentAlignment = Alignment.Center,
        ) {
            Icon(
                imageVector = thumbIcon,
                contentDescription = null,
                tint = accent,
                modifier = Modifier.size(22.dp),
            )
        }
    }
}

/** verb: flip — 54x32 crystal switch whose thumb swells into a refractive clear water droplet mid-travel. */
@Composable
fun GlassSwitch(
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
) {
    val trackW = 54.dp
    val trackH = 32.dp
    val thumb = 28.dp
    val pad = 2.dp
    val travel = trackW - thumb - pad * 2
    val x by animateDpAsState(
        targetValue = if (checked) travel else 0.dp,
        animationSpec = spring(dampingRatio = 0.60f, stiffness = 420f),
        label = "switchThumb",
    )
    val f = (x / travel).coerceIn(0f, 1f)
    val swell = sin(f * PI).toFloat()
    val trackColor by animateColorAsState(
        targetValue = if (checked) GravBoxColors.Success else GravBoxColors.SwitchOff,
        animationSpec = tween(220),
        label = "switchTrack",
    )
    val interaction = remember { MutableInteractionSource() }
    val pressed by interaction.collectIsPressedAsState()
    val pressWiden by animateDpAsState(
        targetValue = if (pressed && enabled) 7.dp else 0.dp,
        animationSpec = spring(dampingRatio = 0.52f, stiffness = 420f),
        label = "switchPress",
    )
    val widen = 11.dp * swell + pressWiden
    val left = (x - widen * f).coerceAtLeast(0.dp)
    val dropletActive = swell > 0.05f || pressed

    Box(
        modifier = modifier
            .size(trackW, trackH)
            .graphicsLayer { alpha = if (enabled) 1f else 0.45f }
            .clip(CapsuleShape)
            .background(trackColor)
            .border(
                width = 0.75.dp,
                color = Color.White.copy(alpha = if (checked) 0.45f else 0.65f),
                shape = CapsuleShape,
            )
            .toggleable(
                value = checked,
                interactionSource = interaction,
                indication = null,
                enabled = enabled,
                role = Role.Switch,
                onValueChange = onCheckedChange,
            )
            .padding(pad),
    ) {
        Box(
            modifier = Modifier
                .offset(x = left)
                .width(thumb + widen)
                .height(thumb)
                .shadow(
                    elevation = if (dropletActive) 6.dp else 3.dp,
                    shape = CapsuleShape,
                    ambientColor = GravBoxColors.GlassAmbient,
                    spotColor = GravBoxColors.GlassSpot,
                )
                .clip(CapsuleShape)
                .background(
                    Brush.verticalGradient(
                        listOf(
                            Color.White.copy(alpha = if (dropletActive) 0.62f else 0.96f),
                            Color(0xFFEAEDF5).copy(alpha = if (dropletActive) 0.36f else 0.92f),
                        ),
                    ),
                )
                .border(
                    width = 1.dp,
                    brush = Brush.linearGradient(
                        listOf(Color.White, Color.White.copy(alpha = 0.35f), GravBoxColors.RimShade),
                    ),
                    shape = CapsuleShape,
                ),
        )
    }
}

/**
 * verb: type — frosted translucent 48dp input field with graphite focus ring,
 * pinch-out crystal clear button, optional secret toggle and validation shake.
 */
@Composable
fun GlassInput(
    value: String,
    onValueChange: (String) -> Unit,
    modifier: Modifier = Modifier,
    label: String? = null,
    placeholder: String = "",
    supportingText: String? = null,
    supportingColor: Color = GravBoxColors.TextTertiary,
    errorText: String? = null,
    shakeKey: Int = 0,
    secret: Boolean = false,
    secretVisible: Boolean = false,
    onToggleSecretVisible: (() -> Unit)? = null,
    secretToggleDescription: String = "",
    keyboardType: KeyboardType = KeyboardType.Text,
    monospace: Boolean = false,
    enabled: Boolean = true,
) {
    var focused by remember { mutableStateOf(false) }
    val shake = remember { Animatable(0f) }
    LaunchedEffect(shakeKey) {
        if (shakeKey > 0) {
            shake.snapTo(0f)
            shake.animateTo(
                targetValue = 0f,
                animationSpec = keyframes {
                    durationMillis = 380
                    -14f at 40
                    12f at 100
                    -9f at 160
                    6f at 220
                    -3f at 290
                },
            )
        }
    }
    val isError = errorText != null
    val ringColor by animateColorAsState(
        targetValue = when {
            isError -> GravBoxColors.Danger
            focused -> GravBoxColors.Primary.copy(alpha = 0.55f)
            else -> Color.White.copy(alpha = 0.72f)
        },
        animationSpec = tween(180),
        label = "inputRing",
    )
    val ringWidth by animateDpAsState(
        targetValue = if (focused || isError) 1.4.dp else 1.dp,
        animationSpec = spring(dampingRatio = 0.7f, stiffness = 420f),
        label = "inputRingWidth",
    )
    val clearInteraction = remember { MutableInteractionSource() }

    Column(
        modifier = modifier
            .fillMaxWidth()
            .graphicsLayer { translationX = shake.value.dp.toPx() },
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        if (label != null) {
            Text(
                text = label,
                fontSize = 13.sp,
                fontWeight = FontWeight.Medium,
                color = GravBoxColors.TextSecondary,
                modifier = Modifier.padding(start = 4.dp),
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
        BasicTextField(
            value = value,
            onValueChange = onValueChange,
            enabled = enabled,
            singleLine = true,
            textStyle = TextStyle(
                fontSize = 16.sp,
                color = GravBoxColors.TextPrimary,
                fontFamily = if (monospace) FontFamily.Monospace else FontFamily.Default,
            ),
            cursorBrush = SolidColor(GravBoxColors.Primary),
            visualTransformation = if (secret && !secretVisible) {
                PasswordVisualTransformation()
            } else {
                VisualTransformation.None
            },
            keyboardOptions = KeyboardOptions(
                keyboardType = if (secret) KeyboardType.Password else keyboardType,
            ),
            modifier = Modifier
                .fillMaxWidth()
                .onFocusChanged { focused = it.isFocused },
            decorationBox = { innerTextField ->
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(min = GlassSize.Lg.height)
                        .clip(InputShape)
                        .background(GravBoxColors.InputFill)
                        .border(ringWidth, ringColor, InputShape)
                        .padding(start = 14.dp, end = 6.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Box(
                        modifier = Modifier
                            .weight(1f)
                            .padding(vertical = 12.dp),
                        contentAlignment = Alignment.CenterStart,
                    ) {
                        if (value.isEmpty()) {
                            Text(
                                text = placeholder,
                                fontSize = 16.sp,
                                color = GravBoxColors.TextTertiary,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }
                        innerTextField()
                    }
                    AnimatedVisibility(
                        visible = value.isNotEmpty() && enabled,
                        enter = scaleIn(spring(dampingRatio = 0.5f, stiffness = 420f)) + fadeIn(tween(140)),
                        exit = scaleOut(spring(dampingRatio = 0.9f, stiffness = 500f)) + fadeOut(tween(100)),
                    ) {
                        Box(
                            modifier = Modifier
                                .padding(start = 6.dp)
                                .size(24.dp)
                                .liquidPress(clearInteraction)
                                .clip(CircleShape)
                                .background(Color.White.copy(alpha = 0.72f))
                                .border(0.75.dp, Color.White, CircleShape)
                                .clickable(
                                    interactionSource = clearInteraction,
                                    indication = null,
                                    role = Role.Button,
                                ) { onValueChange("") },
                            contentAlignment = Alignment.Center,
                        ) {
                            Icon(
                                imageVector = Icons.Rounded.Close,
                                contentDescription = "Clear",
                                tint = GravBoxColors.TextSecondary,
                                modifier = Modifier.size(14.dp),
                            )
                        }
                    }
                    if (secret && onToggleSecretVisible != null) {
                        Box(
                            modifier = Modifier
                                .size(36.dp)
                                .clip(CircleShape)
                                .clickable(role = Role.Button) { onToggleSecretVisible() },
                            contentAlignment = Alignment.Center,
                        ) {
                            Icon(
                                imageVector = if (secretVisible) Icons.Rounded.VisibilityOff else Icons.Rounded.Visibility,
                                contentDescription = secretToggleDescription,
                                tint = GravBoxColors.TextSecondary,
                                modifier = Modifier.size(18.dp),
                            )
                        }
                    } else {
                        Spacer(modifier = Modifier.width(8.dp))
                    }
                }
            },
        )
        AnimatedVisibility(
            visible = isError,
            enter = expandVertically(spring(dampingRatio = 0.8f, stiffness = 420f)) + fadeIn(tween(160)),
            exit = shrinkVertically(spring(dampingRatio = 0.9f, stiffness = 500f)) + fadeOut(tween(120)),
        ) {
            Text(
                text = errorText.orEmpty(),
                fontSize = 12.sp,
                color = GravBoxColors.Danger,
                modifier = Modifier.padding(start = 4.dp),
            )
        }
        if (!isError && supportingText != null) {
            Text(
                text = supportingText,
                fontSize = 12.sp,
                color = supportingColor,
                modifier = Modifier.padding(start = 4.dp),
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}
