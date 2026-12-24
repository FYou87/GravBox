package com.gravbox.mobile.protocol

import java.util.Locale

/** A launchable app entry discovered via `ACTION_MAIN` + `CATEGORY_LAUNCHER`. */
data class LaunchableAppInfo(
    val packageName: String,
    val activityName: String,
    val label: String,
)

/**
 * Pure (Android-free, unit-testable) helpers that resolve a remote `open` target into a URL,
 * an exact package name, or a localized launcher label such as "抖音" / "微信" / "WeChat".
 */
object AppLauncherMatcher {
    private val PACKAGE_REGEX = Regex("^[A-Za-z][A-Za-z0-9_]*(\\.[A-Za-z0-9_]+)+$")

    fun isUrlTarget(target: String): Boolean {
        val low = target.trim().lowercase(Locale.ROOT)
        return low.contains("://") || low.startsWith("www.")
    }

    fun normalizeUrl(target: String): String {
        val trimmed = target.trim()
        return if (trimmed.contains("://")) trimmed else "https://$trimmed"
    }

    fun looksLikePackageName(target: String): Boolean = PACKAGE_REGEX.matches(target.trim())

    private fun normalizeLabel(raw: String): String =
        raw.trim().lowercase(Locale.ROOT).replace(Regex("\\s+"), "")

    /**
     * Picks the best launchable app for [query]:
     * 1. exact label match (case-insensitive, whitespace-insensitive);
     * 2. exact package name match;
     * 3. label substring match (shortest label wins, so "抖音" beats "抖音极速版" style variants);
     * Returns `null` when nothing matches.
     */
    fun pickBestMatch(query: String, apps: List<LaunchableAppInfo>): LaunchableAppInfo? {
        val q = normalizeLabel(query)
        if (q.isEmpty() || apps.isEmpty()) return null

        apps.firstOrNull { normalizeLabel(it.label) == q }?.let { return it }
        apps.firstOrNull { it.packageName.lowercase(Locale.ROOT) == q }?.let { return it }
        return apps
            .filter { normalizeLabel(it.label).let { label -> label.isNotEmpty() && label.contains(q) } }
            .minByOrNull { it.label.length }
    }
}
