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
import androidx.compose.ui.draw.drawWithCache
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.drawOutline
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.lerp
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
// Authentic 120FPS Android 13 AGSL Liquid Glass Components
//
// - Frosted GlassPanels sample the PRE-BLURRED static silk wallpaper (0ms blur cost per card!)
//   with a cached 1-tap AGSL refraction rim so vibrant aqua/violet/coral silk glows & bends
//   through every card smoothly at 120fps.
// - Crystal controls (buttons, tabs, capsules, slide orb) sample the SHARP static silk wallpaper
//   with a cached 3-tap prismatic lens (0 blur passes!) so light refracts cleanly inside them.
// - Floating GlassTabBar samples live `contentBackdrop` with cached blur(6dp) + 3-tap lens.
// ---------------------------------------------------------------------------------------------

val CapsuleShape = RoundedCornerShape(percent = 50)
val PanelShape = RoundedCornerShape(24.dp)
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
    Lg(48.dp, 20.dp, 16.sp, 19.dp, 8.dp),
}

enum class GlassTone { Clear, Primary, Danger, Success }

fun GlassTone.glassTint(): Color? = when (this) {
    GlassTone.Clear -> null
    GlassTone.Primary -> GravBoxColors.PrimaryGlass
    GlassTone.Danger -> GravBoxColors.DangerGlass
    GlassTone.Success -> GravBoxColors.SuccessGlass
}

fun GlassTone.accentColor(): Color = when (this) {
    GlassTone.Clear -> GravBoxColors.TextPrimary
    GlassTone.Primary -> GravBoxColors.Primary
    GlassTone.Danger -> GravBoxColors.Danger
    GlassTone.Success -> GravBoxColors.Success
}

private val LiquidPressSpecX = spring<Float>(dampingRatio = 0.52f, stiffness = 420f)
private val LiquidPressSpecY = spring<Float>(dampingRatio = 0.46f, stiffness = 320f)

/**
 * 120FPS real AGSL refractive crystal control sampling [LocalSharpBackdrop].
 * Set [observeScroll] = false for fixed header controls (zero redraws during scroll!).
 */
@Composable
fun Modifier.crystalControl(
    shape: Shape = CapsuleShape,
    tint: Color? = null,
    elevation: Dp = 6.dp,
    refractionHeight: Dp = 14.dp,
    refractionAmount: Dp = 20.dp,
    chromaticAberration: Float = 0.85f,
    observeScroll: Boolean = true,
    backdrop: LiquidBackdropState? = LocalSharpBackdrop.current,
): Modifier {
    val isTinted = tint != null
    val effectiveTint = tint ?: GravBoxColors.GlassClearVeil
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
            blurRadius = 0.dp,
            refractionHeight = refractionHeight,
            refractionAmount = refractionAmount,
            depthEffect = if (shape === CircleShape) 1.0f else 0.65f,
            chromaticAberration = chromaticAberration,
            specularStrength = if (isTinted) 0.85f else 1.0f,
            samplePadding = 10.dp,
            darkGlass = isTinted,
            observeScroll = observeScroll,
        )
}

/**
 * Zero-allocation lightweight translucent crystal glass pill for secondary inline controls
 * inside scrolling cards (avoids spawning 6-8 redundant GraphicsLayer passes per scroll frame!).
 */
fun Modifier.lightCrystalPill(
    shape: Shape = CapsuleShape,
    tint: Color? = null,
    elevation: Dp = 4.dp,
): Modifier = this
    .shadow(
        elevation = elevation,
        shape = shape,
        clip = false,
        ambientColor = GravBoxColors.GlassAmbient,
        spotColor = GravBoxColors.GlassSpot,
    )
    .clip(shape)
    .drawWithCache {
        val w = size.width
        val h = size.height
        val rimPx = 1.dp.toPx()
        val outline = shape.createOutline(size, layoutDirection, this)
        val fill = if (tint == null) {
            Brush.verticalGradient(
                listOf(Color.White.copy(alpha = 0.72f), Color.White.copy(alpha = 0.44f)),
            )
        } else {
            Brush.verticalGradient(
                listOf(lerp(tint, Color.White, 0.16f).copy(alpha = 0.82f), tint.copy(alpha = 0.76f)),
            )
        }
        val rim = Brush.linearGradient(
            0.0f to Color.White.copy(alpha = if (tint == null) 0.96f else 0.65f),
            0.45f to Color.White.copy(alpha = 0.24f),
            1.0f to Color.White.copy(alpha = if (tint == null) 0.80f else 0.42f),
            start = Offset.Zero,
            end = Offset(w, h),
        )
        onDrawWithContent {
            drawOutline(outline = outline, brush = fill)
            drawContent()
            drawOutline(outline = outline, brush = rim, style = Stroke(width = rimPx * 1.6f))
        }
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

/** Crisp Apple-native cross-fade + subtle optical scale (zero horizontal edge-shift artifacts!). */
fun glassContentTransform(@Suppress("UNUSED_PARAMETER") forward: Boolean): ContentTransform {
    val enter = fadeIn(tween(190)) + scaleIn(
        initialScale = 0.985f,
        animationSpec = spring(dampingRatio = 0.86f, stiffness = 420f),
    )
    val exit = fadeOut(tween(120))
    return enter togetherWith exit
}

// ---------------------------------------------------------------------------------------------
// Real Frosted Liquid Glass Panels (samples PRE-BLURRED static silk backdrop -> 120FPS!)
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
    val bg by animateColorAsState(containerColor, tween(240), label = "panelBg")
    val accentBorder by animateColorAsState(borderColor, tween(240), label = "panelBorder")
    val frostedBackdrop = LocalFrostedBackdrop.current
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
                backdrop = frostedBackdrop,
                shape = PanelShape,
                tintColor = bg,
                blurRadius = 0.dp, // ALREADY pre-blurred 22dp in frostedBackdrop -> 0ms blur cost!
                refractionHeight = 16.dp,
                refractionAmount = 22.dp,
                depthEffect = 0.40f,
                chromaticAberration = 0f, // Ultra-fast 1-tap shader for big cards!
                specularStrength = 0.92f,
                samplePadding = 12.dp,
                darkGlass = false,
                observeScroll = true,
            )
            .then(
                if (accentBorder != GravBoxColors.PanelBorder) {
                    Modifier.border(1.2.dp, accentBorder, PanelShape)
                } else {
                    Modifier
                },
            )
            .animateContentSize(spring(dampingRatio = 0.80f, stiffness = 380f))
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
        modifier = modifier.padding(start = 6.dp, top = 4.dp),
        fontSize = 13.sp,
        fontWeight = FontWeight.SemiBold,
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
                    fontWeight = FontWeight.Bold,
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
    iconTint: Color = GravBoxColors.Primary,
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
                    .background(Color.White.copy(alpha = 0.60f))
                    .border(0.8.dp, Color.White.copy(alpha = 0.90f), RoundedCornerShape(10.dp)),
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

/** Spring-expanding frosted crystal disclosure panel. */
@Composable
fun GlassDisclosure(
    title: String,
    modifier: Modifier = Modifier,
    subtitle: String? = null,
    icon: ImageVector? = null,
    iconTint: Color = GravBoxColors.Primary,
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
                        .background(Color.White.copy(alpha = 0.60f))
                        .border(0.8.dp, Color.White.copy(alpha = 0.90f), RoundedCornerShape(10.dp)),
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
                tint = GravBoxColors.TextSecondary,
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

/** Soft luminous inline notice banner. */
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
            .background(color.copy(alpha = 0.14f))
            .border(0.9.dp, Color.White.copy(alpha = 0.70f), RoundedCornerShape(14.dp))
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
// Real Refractive Liquid Glass Interactive Controls (120FPS!)
// ---------------------------------------------------------------------------------------------

/** verb: press — lightweight translucent crystal pill (keeps inline card scroll at 120fps). */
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
    heroRefraction: Boolean = false,
) {
    val interaction = remember { MutableInteractionSource() }
    val tint = tone.glassTint()
    val fg = contentColor ?: if (tint != null) Color.White else GravBoxColors.TextPrimary
    val surfaceMod = if (heroRefraction) {
        Modifier.crystalControl(
            shape = CapsuleShape,
            tint = tint,
            elevation = if (enabled) size.elevation else 0.dp,
        )
    } else {
        Modifier.lightCrystalPill(
            shape = CapsuleShape,
            tint = tint,
            elevation = if (enabled) size.elevation else 0.dp,
        )
    }
    Box(
        modifier = modifier
            .height(size.height)
            .liquidPress(interaction, enabled && !loading)
            .graphicsLayer { alpha = if (enabled) 1f else 0.45f }
            .then(surfaceMod)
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

/** verb: merge — hero luminous tinted liquid-glass CTA with real AGSL refraction! */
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
        heroRefraction = true,
    )
}

/** Circular lightweight crystal icon button (0 extra GraphicsLayer passes during scroll!). */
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
    val tint = tone.glassTint()
    val fg = iconTint ?: if (tint != null) Color.White else GravBoxColors.TextPrimary
    Box(
        modifier = modifier
            .size(size.height)
            .liquidPress(interaction, enabled && !loading)
            .graphicsLayer { alpha = if (enabled) 1f else 0.45f }
            .lightCrystalPill(
                shape = CircleShape,
                tint = tint,
                elevation = if (enabled) size.elevation else 0.dp,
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

/** Grouped liquid-glass capsule holding utility icon actions. */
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
            .lightCrystalPill(CapsuleShape, tint = null, elevation = size.elevation),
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
                        color = GravBoxColors.Primary,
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

/** Selectable 34dp crystal choice chip. */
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
        targetValue = if (selected) GravBoxColors.Primary else GravBoxColors.TextSecondary,
        animationSpec = tween(180),
        label = "chipFg",
    )
    val base = modifier
        .height(GlassSize.Sm.height)
        .liquidPress(interaction)
    val surface = if (selected) {
        base.lightCrystalPill(CapsuleShape, tint = Color(0xCCFFFFFF), elevation = 4.dp)
    } else {
        base
            .clip(CapsuleShape)
            .background(Color.White.copy(alpha = 0.42f))
            .border(0.8.dp, Color.White.copy(alpha = 0.72f), CapsuleShape)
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
                tint = GravBoxColors.Primary,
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

/** verb: flow — crisp translucent pill badge (one short word). */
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
            .background(color.copy(alpha = 0.16f))
            .border(0.75.dp, Color.White.copy(alpha = 0.65f), CapsuleShape)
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

/** 34dp crystal refracting capsule with breathing status dot. */
@Composable
fun GlassStatusCapsule(
    label: String,
    color: Color,
    modifier: Modifier = Modifier,
    breathing: Boolean = true,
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
            .crystalControl(CapsuleShape, tint = null, elevation = 5.dp, observeScroll = false)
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

/** verb: travel — translucent Liquid Glass mode switcher with spring-gliding crystal lens. */
@Composable
fun GlassTabs(
    items: List<String>,
    selectedIndex: Int,
    onSelect: (Int) -> Unit,
    modifier: Modifier = Modifier,
    icons: List<ImageVector?> = emptyList(),
    dotColors: List<Color?> = emptyList(),
) {
    val count = items.size.coerceAtLeast(1)
    val safeIndex = selectedIndex.coerceIn(0, count - 1)
    BoxWithConstraints(
        modifier = modifier
            .fillMaxWidth()
            .height(46.dp)
            .crystalControl(
                shape = CapsuleShape,
                tint = Color(0x4CFFFFFF),
                elevation = 8.dp,
                refractionHeight = 14.dp,
                refractionAmount = 18.dp,
                chromaticAberration = 0.85f,
                observeScroll = false,
            )
            .padding(4.dp),
    ) {
        val segment = maxWidth / count
        val target = segment * safeIndex
        val lensX by animateDpAsState(
            targetValue = target,
            animationSpec = spring(dampingRatio = 0.70f, stiffness = 400f),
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

        // Luminous crystal selection lens
        Box(
            modifier = Modifier
                .offset(x = clampedX)
                .width(lensWidth)
                .fillMaxHeight()
                .shadow(
                    elevation = 4.dp,
                    shape = CapsuleShape,
                    ambientColor = GravBoxColors.GlassAmbient,
                    spotColor = GravBoxColors.GlassSpot,
                )
                .clip(CapsuleShape)
                .background(
                    Brush.verticalGradient(
                        listOf(
                            Color.White.copy(alpha = 0.86f),
                            Color.White.copy(alpha = 0.62f),
                        ),
                    ),
                )
                .border(1.dp, Color.White, CapsuleShape),
        )

        Row(modifier = Modifier.fillMaxSize()) {
            items.forEachIndexed { index, label ->
                val selected = index == safeIndex
                val fg by animateColorAsState(
                    targetValue = if (selected) GravBoxColors.TextPrimary else GravBoxColors.TextSecondary,
                    animationSpec = tween(180),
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
                        fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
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
 * verb: navigate — Water-clear iOS 26 floating Liquid Glass dock (`banner.jpg` bottom-left!).
 * Uses low 30% crystal tint + 6dp smooth blur + live 3-tap AGSL refraction over `contentBackdrop`
 * so the vibrant wallpaper & scrolled cards visibly shine and curve right behind the tabs!
 */
@Composable
fun GlassTabBar(
    items: List<GlassTabItem>,
    selectedIndex: Int,
    onSelect: (Int) -> Unit,
    modifier: Modifier = Modifier,
    backdrop: LiquidBackdropState? = LocalContentBackdrop.current,
) {
    val count = items.size.coerceAtLeast(1)
    val safeIndex = selectedIndex.coerceIn(0, count - 1)
    val itemWidth = 94.dp
    val dockWidth by animateDpAsState(
        targetValue = itemWidth * count + 12.dp,
        animationSpec = spring(dampingRatio = 0.78f, stiffness = 380f),
        label = "dockWidth",
    )
    Box(
        modifier = modifier
            .width(dockWidth)
            .height(64.dp)
            .shadow(
                elevation = 16.dp,
                shape = CapsuleShape,
                clip = false,
                ambientColor = GravBoxColors.GlassAmbient,
                spotColor = GravBoxColors.GlassSpot,
            )
            .liquidGlassLens(
                backdrop = backdrop,
                shape = CapsuleShape,
                tintColor = GravBoxColors.GlassDockVeil,
                blurRadius = 6.dp,
                refractionHeight = 16.dp,
                refractionAmount = 22.dp,
                depthEffect = 0.65f,
                chromaticAberration = 0.95f,
                specularStrength = 1.10f,
                samplePadding = 12.dp,
                darkGlass = false,
                observeScroll = true,
            )
            .padding(5.dp),
    ) {
        val target = itemWidth * safeIndex
        val lensX by animateDpAsState(
            targetValue = target,
            animationSpec = spring(dampingRatio = 0.68f, stiffness = 400f),
            label = "dockLens",
        )
        val travel = (abs((lensX - target).value) / itemWidth.value).coerceIn(0f, 1f)
        val stretch = 14.dp * travel
        val innerMaxWidth = itemWidth * count
        val lensWidth = (itemWidth + stretch).coerceAtMost(innerMaxWidth)
        val clampedX = (lensX - stretch / 2).coerceIn(0.dp, (innerMaxWidth - lensWidth).coerceAtLeast(0.dp))

        // Luminous floating glass selection droplet (exact Kyant0 LiquidBottomTabs aesthetic!)
        Box(
            modifier = Modifier
                .offset(x = clampedX)
                .width(lensWidth)
                .fillMaxHeight()
                .clip(CapsuleShape)
                .background(
                    Brush.verticalGradient(
                        listOf(
                            Color.White.copy(alpha = 0.66f),
                            Color.White.copy(alpha = 0.34f),
                        ),
                    ),
                )
                .border(
                    width = 1.dp,
                    brush = Brush.linearGradient(
                        listOf(Color.White, Color.White.copy(alpha = 0.30f), Color.White.copy(alpha = 0.72f)),
                    ),
                    shape = CapsuleShape,
                ),
        )

        Row(modifier = Modifier.fillMaxSize()) {
            items.forEachIndexed { index, item ->
                val selected = index == safeIndex
                val interaction = remember { MutableInteractionSource() }
                val fg by animateColorAsState(
                    targetValue = if (selected) GravBoxColors.Primary else GravBoxColors.TextPrimary.copy(alpha = 0.72f),
                    animationSpec = tween(180),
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
 * verb: drag — Real AGSL crystal-orb Slide-to-Confirm.
 * At rest, the crystal orb refracts the vibrant silk wallpaper underneath; the instant you grab
 * and drag it across the track, it refracts & magnifies the track and `"滑动急停"` label live!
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
        animationSpec = spring(dampingRatio = 0.50f, stiffness = 380f),
        label = "slideThumbScale",
    )
    val trackHeight = 56.dp
    val thumbSize = 50.dp
    val pad = 3.dp
    val sharpBackdrop = LocalSharpBackdrop.current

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

        Box(
            modifier = Modifier
                .fillMaxSize()
                .clip(CapsuleShape)
                .background(Color.White.copy(alpha = 0.46f))
                .border(1.dp, Color.White.copy(alpha = 0.85f), CapsuleShape),
        ) {
            if (progress > 0.01f) {
                Box(
                    modifier = Modifier
                        .padding(pad)
                        .width(fillWidth)
                        .fillMaxHeight()
                        .clip(CapsuleShape)
                        .background(accent.copy(alpha = 0.16f + 0.42f * progress)),
                )
            }

            Row(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(start = thumbSize + 10.dp, end = 16.dp)
                    .graphicsLayer { alpha = (1f - progress * 1.15f).coerceIn(0.18f, 1f) },
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.Center,
            ) {
                Text(
                    text = text,
                    fontSize = 15.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = GravBoxColors.TextPrimary.copy(alpha = 0.78f),
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                Spacer(modifier = Modifier.width(4.dp))
                Icon(
                    imageVector = Icons.Rounded.ChevronRight,
                    contentDescription = null,
                    tint = accent.copy(alpha = 0.75f),
                    modifier = Modifier.size(18.dp),
                )
            }
        }

        // Pure water-clear spherical crystal orb thumb refracting the vivid silk wallpaper live
        Box(
            modifier = Modifier
                .padding(pad)
                .offset { IntOffset(dragX.roundToInt(), 0) }
                .size(thumbSize)
                .graphicsLayer {
                    val swell = sin(progress * PI).toFloat()
                    scaleX = thumbScale * (1f + 0.07f * swell)
                    scaleY = thumbScale * (1f - 0.03f * swell)
                }
                .shadow(
                    elevation = 10.dp,
                    shape = CircleShape,
                    clip = false,
                    ambientColor = GravBoxColors.GlassAmbient,
                    spotColor = GravBoxColors.GlassSpot,
                )
                .liquidGlassLens(
                    backdrop = sharpBackdrop,
                    shape = CircleShape,
                    tintColor = GravBoxColors.GlassOrbVeil,
                    blurRadius = 0.dp,
                    refractionHeight = 18.dp,
                    refractionAmount = 22.dp,
                    depthEffect = 0.90f,
                    chromaticAberration = 0.85f,
                    specularStrength = 1.15f,
                    samplePadding = 10.dp,
                    darkGlass = false,
                    observeScroll = true,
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

/** verb: flip — 52x32 liquid switch whose thumb swells into a clear water droplet mid-travel. */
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
        animationSpec = tween(200),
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
            .border(0.9.dp, Color.White.copy(alpha = 0.65f), CapsuleShape)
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
                            Color.White.copy(alpha = if (dropletActive) 0.56f else 0.96f),
                            Color.White.copy(alpha = if (dropletActive) 0.30f else 0.88f),
                        ),
                    ),
                )
                .border(1.dp, Color.White, CapsuleShape),
        )
    }
}

/**
 * verb: type — bright frosty translucent 48dp glass input field with crisp specular border,
 * pinch-out clear droplet, optional secret visibility toggle and validation shake.
 */
@Composable
fun GlassInput(
    value: String,
    onValueChange: (String) -> Unit,
    modifier: Modifier = Modifier,
    label: String? = null,
    placeholder: String = "",
    supportingText: String? = null,
    supportingColor: Color = GravBoxColors.TextSecondary,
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
            focused -> GravBoxColors.Primary
            else -> GravBoxColors.InputBorder
        },
        animationSpec = tween(160),
        label = "inputRing",
    )
    val ringWidth by animateDpAsState(
        targetValue = if (focused || isError) 1.5.dp else 1.dp,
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
                fontWeight = FontWeight.SemiBold,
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
                                .background(Color.White.copy(alpha = 0.85f))
                                .border(0.8.dp, Color.White, CircleShape)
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
