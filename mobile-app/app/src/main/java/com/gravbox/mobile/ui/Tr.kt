package com.gravbox.mobile.ui

import androidx.compose.runtime.staticCompositionLocalOf

/** Tiny runtime-switchable bilingual (Chinese / English) translator for the Compose UI. */
class Tr(val zh: Boolean) {
    fun t(en: String, zhText: String): String = if (zh) zhText else en
}

val LocalTr = staticCompositionLocalOf { Tr(zh = false) }
