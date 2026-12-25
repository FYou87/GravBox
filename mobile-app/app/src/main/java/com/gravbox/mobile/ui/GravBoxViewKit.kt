package com.gravbox.mobile.ui

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.TextView
import dev.liquidglass.components.GlassButton
import dev.liquidglass.components.GlassButtonSize
import dev.liquidglass.components.GlassCard
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassIconType
import dev.liquidglass.core.GlassMaterial
import dev.liquidglass.core.glassDp
import dev.liquidglass.core.glassDpPx
import dev.liquidglass.core.withAlpha

/** Shared native Android View builders styled with `dev.liquidglass` palette & tokens. */
internal object GravBoxViewKit {

    val TerminalBg: Int = Color.parseColor("#111318")
    val TerminalText: Int = Color.parseColor("#E6EDF3")
    val TerminalDim: Int = Color.parseColor("#8B949E")
    val TerminalError: Int = Color.parseColor("#FF6B6B")
    val TerminalWarn: Int = Color.parseColor("#FBBF24")
    val TerminalAccent: Int = Color.parseColor("#6EE7B7")

    fun cardParams(context: Context, topDp: Float = 10f): LinearLayout.LayoutParams =
        LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.WRAP_CONTENT,
        ).apply {
            topMargin = context.glassDpPx(topDp)
        }

    fun buildGlassCard(
        context: Context,
        padHDp: Float = 20f,
        padVDp: Float = 18f,
        tintColor: Int = Color.TRANSPARENT,
        tintMix: Float = 0f,
        builder: LinearLayout.() -> Unit,
    ): GlassCard {
        val card = GlassCard(context).apply {
            shadowInsetDp = 6f
            val ph = context.glassDpPx(padHDp)
            val pv = context.glassDpPx(padVDp)
            setPadding(ph, pv, ph, pv)
            if (tintColor != Color.TRANSPARENT && tintMix > 0f) {
                setTint(tintColor, tintMix)
            }
        }
        val inner = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            clipChildren = false
            clipToPadding = false
            builder()
        }
        card.addView(
            inner,
            ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
            ),
        )
        return card
    }

    fun buildCardHeader(
        context: Context,
        title: String,
        subtitle: String? = null,
        titleColor: Int? = null,
        trailing: View? = null,
    ): LinearLayout {
        val p = GlassConfig.palette
        return LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            val leftCol = LinearLayout(context).apply {
                orientation = LinearLayout.VERTICAL
                addView(
                    TextView(context).apply {
                        text = title
                        setTextSize(TypedValue.COMPLEX_UNIT_SP, 16.5f)
                        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                        setTextColor(titleColor ?: p.text)
                    },
                )
                if (!subtitle.isNullOrBlank()) {
                    addView(
                        TextView(context).apply {
                            text = subtitle
                            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
                            setTextColor(p.textMuted)
                            setPadding(0, context.glassDpPx(2f), 0, 0)
                        },
                    )
                }
            }
            addView(
                leftCol,
                LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f),
            )
            if (trailing != null) {
                addView(
                    trailing,
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply {
                        marginStart = context.glassDpPx(8f)
                    },
                )
            }
        }
    }

    fun buildStatusPill(
        context: Context,
        label: String,
        color: Int,
        withDot: Boolean = true,
    ): LinearLayout {
        val p = GlassConfig.palette
        return LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(
                context.glassDpPx(10f),
                context.glassDpPx(4.5f),
                context.glassDpPx(10f),
                context.glassDpPx(4.5f),
            )
            background = GradientDrawable().apply {
                cornerRadius = context.glassDp(999f)
                setColor(withAlpha(color, if (p.isDark) 0.22f else 0.14f))
                setStroke(context.glassDpPx(0.8f).coerceAtLeast(1), withAlpha(color, if (p.isDark) 0.42f else 0.28f))
            }
            if (withDot) {
                val dot = View(context).apply {
                    background = GradientDrawable().apply {
                        shape = GradientDrawable.OVAL
                        setColor(color)
                    }
                }
                addView(
                    dot,
                    LinearLayout.LayoutParams(context.glassDpPx(7f), context.glassDpPx(7f)).apply {
                        marginEnd = context.glassDpPx(6f)
                    },
                )
            }
            addView(
                TextView(context).apply {
                    text = label
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f)
                    typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                    setTextColor(color)
                    setSingleLine(true)
                },
            )
        }
    }

    fun buildHairline(context: Context, topDp: Float = 10f, bottomDp: Float = 10f): View {
        val p = GlassConfig.palette
        return View(context).apply {
            setBackgroundColor(withAlpha(if (p.isDark) Color.WHITE else Color.BLACK, if (p.isDark) 0.11f else 0.08f))
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                context.glassDpPx(0.8f).coerceAtLeast(1),
            ).apply {
                topMargin = context.glassDpPx(topDp)
                bottomMargin = context.glassDpPx(bottomDp)
            }
        }
    }

    fun buildKeyValueRow(
        context: Context,
        label: String,
        value: String,
        monospace: Boolean = false,
        valueColor: Int? = null,
    ): LinearLayout {
        val p = GlassConfig.palette
        return LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            addView(
                TextView(context).apply {
                    text = label
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
                    setTextColor(p.textMuted)
                },
                LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                ).apply {
                    marginEnd = context.glassDpPx(12f)
                },
            )
            addView(
                TextView(context).apply {
                    text = value
                    gravity = Gravity.END
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, if (monospace) 12.5f else 13.5f)
                    typeface = if (monospace) Typeface.MONOSPACE else Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                    setTextColor(valueColor ?: p.text)
                    maxLines = 2
                    ellipsize = TextUtils.TruncateAt.MIDDLE
                },
                LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f),
            )
        }
    }

    fun buildListRow(
        context: Context,
        title: String,
        subtitle: String? = null,
        badgeView: View? = null,
        trailing: View? = null,
    ): LinearLayout {
        val p = GlassConfig.palette
        return LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            val leftCol = LinearLayout(context).apply {
                orientation = LinearLayout.VERTICAL
                val titleRow = LinearLayout(context).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                    addView(
                        TextView(context).apply {
                            text = title
                            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14.5f)
                            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                            setTextColor(p.text)
                        },
                    )
                    if (badgeView != null) {
                        addView(
                            badgeView,
                            LinearLayout.LayoutParams(
                                ViewGroup.LayoutParams.WRAP_CONTENT,
                                ViewGroup.LayoutParams.WRAP_CONTENT,
                            ).apply {
                                marginStart = context.glassDpPx(6f)
                            },
                        )
                    }
                }
                addView(titleRow)
                if (!subtitle.isNullOrBlank()) {
                    addView(
                        TextView(context).apply {
                            text = subtitle
                            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
                            setTextColor(p.textMuted)
                            setPadding(0, context.glassDpPx(2f), 0, 0)
                        },
                    )
                }
            }
            addView(leftCol, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            if (trailing != null) {
                addView(
                    trailing,
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply {
                        marginStart = context.glassDpPx(8f)
                    },
                )
            }
        }
    }

    fun buildFieldLabel(context: Context, text: String, topDp: Float = 10f): TextView {
        val p = GlassConfig.palette
        return TextView(context).apply {
            this.text = text
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
            setTextColor(p.textMuted)
            setPadding(context.glassDpPx(6f), context.glassDpPx(topDp), context.glassDpPx(6f), context.glassDpPx(2f))
        }
    }

    fun buildSupportingText(context: Context, text: String, color: Int? = null): TextView {
        val p = GlassConfig.palette
        return TextView(context).apply {
            this.text = text
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            setTextColor(color ?: p.textMuted)
            setPadding(context.glassDpPx(8f), 0, context.glassDpPx(8f), context.glassDpPx(2f))
        }
    }

    fun buildBanner(
        context: Context,
        message: String,
        color: Int,
        actionButton: View? = null,
    ): LinearLayout {
        val p = GlassConfig.palette
        return LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(
                context.glassDpPx(12f),
                context.glassDpPx(10f),
                context.glassDpPx(12f),
                context.glassDpPx(10f),
            )
            background = GradientDrawable().apply {
                cornerRadius = context.glassDp(16f)
                setColor(withAlpha(color, if (p.isDark) 0.18f else 0.11f))
                setStroke(context.glassDpPx(0.9f).coerceAtLeast(1), withAlpha(color, if (p.isDark) 0.42f else 0.28f))
            }
            addView(
                TextView(context).apply {
                    text = message
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
                    setLineSpacing(context.glassDp(2f), 1f)
                    setTextColor(if (p.isDark) Color.WHITE else color)
                },
            )
            if (actionButton != null) {
                addView(
                    actionButton,
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply {
                        topMargin = context.glassDpPx(6f)
                    },
                )
            }
        }
    }

    fun buildCopyableCommandBox(
        context: Context,
        command: String,
        copyLabel: String,
        onCopy: () -> Unit,
    ): LinearLayout {
        return LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(
                context.glassDpPx(12f),
                context.glassDpPx(8f),
                context.glassDpPx(6f),
                context.glassDpPx(8f),
            )
            background = GradientDrawable().apply {
                cornerRadius = context.glassDp(14f)
                setColor(TerminalBg)
            }
            addView(
                TextView(context).apply {
                    text = command
                    typeface = Typeface.MONOSPACE
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
                    setLineSpacing(context.glassDp(2f), 1f)
                    setTextColor(TerminalText)
                    setTextIsSelectable(true)
                },
                LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                    marginEnd = context.glassDpPx(6f)
                },
            )
            addView(
                GlassButton(context).apply {
                    text = copyLabel
                    icon = GlassIconType.COPY
                    iconAtStart = true
                    buttonSize = GlassButtonSize.XS
                    shadowInsetDp = 3f
                    material = GlassMaterial.TINTED
                    tintColor = Color.parseColor("#2A2F3A")
                    tintMix = 0.85f
                    customTextColor = Color.WHITE
                    onClick = onCopy
                },
            )
        }
    }

    fun buildTintedButton(
        context: Context,
        label: String,
        tintColor: Int,
        size: GlassButtonSize = GlassButtonSize.MD,
        icon: GlassIconType? = null,
        enabled: Boolean = true,
        onClick: () -> Unit,
    ): GlassButton = GlassButton(context).apply {
        text = label
        buttonSize = size
        this.icon = icon
        iconAtStart = true
        shadowInsetDp = 4f
        material = GlassMaterial.TINTED
        this.tintColor = tintColor
        tintMix = 0.88f
        customTextColor = Color.WHITE
        isEnabled = enabled
        this.onClick = onClick
    }

    fun buildClearButton(
        context: Context,
        label: String,
        size: GlassButtonSize = GlassButtonSize.MD,
        icon: GlassIconType? = null,
        textColor: Int? = null,
        enabled: Boolean = true,
        onClick: () -> Unit,
    ): GlassButton = GlassButton(context).apply {
        text = label
        buttonSize = size
        this.icon = icon
        iconAtStart = true
        shadowInsetDp = 4f
        customTextColor = textColor
        isEnabled = enabled
        this.onClick = onClick
    }

    fun copyToClipboard(context: Context, label: String, text: String) {
        val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager ?: return
        cm.setPrimaryClip(ClipData.newPlainText(label, text))
    }
}
