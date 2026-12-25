package com.gravbox.mobile.data

import android.app.DownloadManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Environment
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONArray
import org.json.JSONObject
import java.net.URI
import java.util.Locale
import java.util.concurrent.TimeUnit

data class ReleaseInfo(
    val tagName: String,
    val versionName: String,
    val releaseName: String,
    val notes: String,
    val htmlUrl: String,
    val apkDownloadUrl: String?,
    val apkAssetName: String?,
    val apkSizeBytes: Long,
    val publishedAt: String,
    val prerelease: Boolean,
)

sealed class UpdateCheckResult {
    data class UpdateAvailable(
        val currentVersion: String,
        val release: ReleaseInfo,
    ) : UpdateCheckResult()

    data class UpToDate(
        val currentVersion: String,
        val latestVersion: String?,
    ) : UpdateCheckResult()

    data class NoReleasesYet(
        val currentVersion: String,
        val releasesPageUrl: String,
    ) : UpdateCheckResult()

    data class Error(
        val currentVersion: String,
        val reason: String,
    ) : UpdateCheckResult()
}

sealed class UpdateDownloadResult {
    data class EnqueuedDownload(val downloadId: Long, val fileName: String) : UpdateDownloadResult()
    data class OpenedInBrowser(val url: String) : UpdateDownloadResult()
    data class Failed(val reason: String) : UpdateDownloadResult()
}

/**
 * Checks GitHub Releases for newer GravBox Mobile APK versions using strict semver comparison,
 * HTTPS-only GitHub host allowlisting, and DownloadManager / browser handoff.
 */
object AppUpdateChecker {

    const val DEFAULT_REPO = "FYou87/GravBox"
    const val RELEASES_PAGE_URL = "https://github.com/$DEFAULT_REPO/releases"
    const val LATEST_RELEASE_API = "https://api.github.com/repos/$DEFAULT_REPO/releases/latest"
    const val LIST_RELEASES_API = "https://api.github.com/repos/$DEFAULT_REPO/releases?per_page=5"
    const val AUTO_CHECK_INTERVAL_MS = 6L * 60L * 60L * 1000L

    private val ALLOWED_HOSTS = setOf(
        "github.com",
        "www.github.com",
        "api.github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    )

    private val PREFIX_REGEX = Regex("^(?:gravbox[-_]?|mobile[-_]?|android[-_]?)*v", RegexOption.IGNORE_CASE)

    private val httpClient: OkHttpClient by lazy {
        OkHttpClient.Builder()
            .connectTimeout(6, TimeUnit.SECONDS)
            .readTimeout(8, TimeUnit.SECONDS)
            .callTimeout(12, TimeUnit.SECONDS)
            .build()
    }

    /** Strips tag prefixes like `v`, `mobile-v`, `android-v` to extract the canonical version string. */
    fun normalizeVersion(raw: String?): String {
        val trimmed = raw?.trim().orEmpty()
        if (trimmed.isEmpty()) return ""
        return PREFIX_REGEX.replaceFirst(trimmed, "").trim()
    }

    /**
     * Compares two semantic version strings (`a` vs `b`).
     * Returns positive if `a > b`, negative if `a < b`, `0` if equal.
     * Supports arbitrary numeric segments (`1.10.0 > 1.2.0`) and pre-release suffixes (`1.2.0 > 1.2.0-beta.1`).
     */
    fun compareVersions(a: String, b: String): Int {
        val parsedA = parseSemver(normalizeVersion(a))
        val parsedB = parseSemver(normalizeVersion(b))
        val maxLen = maxOf(parsedA.numbers.size, parsedB.numbers.size)
        for (i in 0 until maxLen) {
            val va = parsedA.numbers.getOrElse(i) { 0 }
            val vb = parsedB.numbers.getOrElse(i) { 0 }
            if (va != vb) return va.compareTo(vb)
        }
        val preA = parsedA.prerelease
        val preB = parsedB.prerelease
        if (preA == null && preB == null) return 0
        if (preA == null) return 1
        if (preB == null) return -1
        val tokensA = preA.split('.', '-', '_')
        val tokensB = preB.split('.', '-', '_')
        val maxPre = maxOf(tokensA.size, tokensB.size)
        for (i in 0 until maxPre) {
            val ta = tokensA.getOrNull(i) ?: return -1
            val tb = tokensB.getOrNull(i) ?: return 1
            val na = ta.toIntOrNull()
            val nb = tb.toIntOrNull()
            val cmp = when {
                na != null && nb != null -> na.compareTo(nb)
                else -> ta.lowercase(Locale.US).compareTo(tb.lowercase(Locale.US))
            }
            if (cmp != 0) return cmp
        }
        return 0
    }

    fun isNewerVersion(candidate: String, current: String): Boolean {
        val normCand = normalizeVersion(candidate)
        val normCur = normalizeVersion(current)
        if (normCand.isEmpty() || normCur.isEmpty()) return false
        return compareVersions(normCand, normCur) > 0
    }

    /** Strictly permits only HTTPS URLs hosted on GitHub release domains. */
    fun isAllowedReleaseUrl(rawUrl: String?): Boolean {
        val trimmed = rawUrl?.trim().orEmpty()
        if (trimmed.isEmpty()) return false
        if (trimmed.any { it.isWhitespace() || it.code < 0x20 }) return false
        return try {
            val uri = URI(trimmed)
            val scheme = uri.scheme?.lowercase(Locale.US)
            val host = uri.host?.lowercase(Locale.US)
            scheme == "https" &&
                host != null &&
                host in ALLOWED_HOSTS &&
                uri.rawUserInfo == null
        } catch (_: Exception) {
            false
        }
    }

    fun parseReleaseObject(obj: JSONObject): ReleaseInfo? {
        if (obj.optBoolean("draft", false)) return null
        val tagName = obj.optString("tag_name", "").trim()
        val versionName = normalizeVersion(tagName)
        if (versionName.isEmpty()) return null

        val rawHtmlUrl = obj.optString("html_url", "").trim()
        val htmlUrl = if (isAllowedReleaseUrl(rawHtmlUrl)) rawHtmlUrl else RELEASES_PAGE_URL

        val releaseName = obj.optString("name", "").trim().ifBlank { tagName }
        val notes = obj.optString("body", "").trim().take(1800)
        val publishedAt = obj.optString("published_at", "").trim()
        val prerelease = obj.optBoolean("prerelease", false)

        var bestApkUrl: String? = null
        var bestApkName: String? = null
        var bestApkSize = 0L
        var bestScore = -1

        val assets = obj.optJSONArray("assets")
        if (assets != null) {
            for (i in 0 until assets.length()) {
                val asset = assets.optJSONObject(i) ?: continue
                val name = asset.optString("name", "").trim()
                val dlUrl = asset.optString("browser_download_url", "").trim()
                if (!name.lowercase(Locale.US).endsWith(".apk")) continue
                if (!isAllowedReleaseUrl(dlUrl)) continue

                val lower = name.lowercase(Locale.US)
                val score = when {
                    lower.contains("gravbox") && lower.contains("release") -> 40
                    lower.contains("gravbox") -> 30
                    lower.contains("release") -> 20
                    else -> 10
                }
                if (score > bestScore) {
                    bestScore = score
                    bestApkUrl = dlUrl
                    bestApkName = name
                    bestApkSize = asset.optLong("size", 0L).coerceAtLeast(0L)
                }
            }
        }

        return ReleaseInfo(
            tagName = tagName,
            versionName = versionName,
            releaseName = releaseName,
            notes = notes,
            htmlUrl = htmlUrl,
            apkDownloadUrl = bestApkUrl,
            apkAssetName = bestApkName,
            apkSizeBytes = bestApkSize,
            publishedAt = publishedAt,
            prerelease = prerelease,
        )
    }

    fun parseReleasesArray(rawJson: String): ReleaseInfo? {
        val arr = try {
            JSONArray(rawJson)
        } catch (_: Exception) {
            return null
        }
        for (i in 0 until arr.length()) {
            val obj = arr.optJSONObject(i) ?: continue
            val parsed = parseReleaseObject(obj)
            if (parsed != null) return parsed
        }
        return null
    }

    fun evaluateRelease(currentVersion: String, release: ReleaseInfo?): UpdateCheckResult {
        if (release == null) {
            return UpdateCheckResult.NoReleasesYet(
                currentVersion = currentVersion,
                releasesPageUrl = RELEASES_PAGE_URL,
            )
        }
        return if (isNewerVersion(release.versionName, currentVersion)) {
            UpdateCheckResult.UpdateAvailable(
                currentVersion = currentVersion,
                release = release,
            )
        } else {
            UpdateCheckResult.UpToDate(
                currentVersion = currentVersion,
                latestVersion = release.versionName,
            )
        }
    }

    suspend fun checkForUpdate(
        currentVersion: String,
        latestApiUrl: String = LATEST_RELEASE_API,
        listApiUrl: String = LIST_RELEASES_API,
    ): UpdateCheckResult = withContext(Dispatchers.IO) {
        try {
            val latestReq = buildGithubRequest(latestApiUrl)
            httpClient.newCall(latestReq).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                when {
                    resp.isSuccessful -> {
                        val obj = try {
                            JSONObject(body)
                        } catch (_: Exception) {
                            return@withContext UpdateCheckResult.Error(currentVersion, "invalid_json")
                        }
                        return@withContext evaluateRelease(currentVersion, parseReleaseObject(obj))
                    }
                    resp.code == 404 -> {
                        // Fall through to list endpoint in case only pre-releases exist.
                    }
                    resp.code == 403 -> {
                        return@withContext UpdateCheckResult.Error(currentVersion, "rate_limited")
                    }
                    else -> {
                        return@withContext UpdateCheckResult.Error(currentVersion, "http_${resp.code}")
                    }
                }
            }

            val listReq = buildGithubRequest(listApiUrl)
            httpClient.newCall(listReq).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                when {
                    resp.isSuccessful -> {
                        val parsed = parseReleasesArray(body)
                        evaluateRelease(currentVersion, parsed)
                    }
                    resp.code == 404 -> UpdateCheckResult.NoReleasesYet(currentVersion, RELEASES_PAGE_URL)
                    resp.code == 403 -> UpdateCheckResult.Error(currentVersion, "rate_limited")
                    else -> UpdateCheckResult.Error(currentVersion, "http_${resp.code}")
                }
            }
        } catch (e: Exception) {
            UpdateCheckResult.Error(
                currentVersion = currentVersion,
                reason = e.message?.take(120) ?: e.javaClass.simpleName,
            )
        }
    }

    /**
     * Downloads the release APK via Android's [DownloadManager] when a validated `.apk` asset
     * URL is present; otherwise opens the validated GitHub Release page in the system browser.
     */
    fun downloadOrOpenRelease(context: Context, release: ReleaseInfo): UpdateDownloadResult {
        val apkUrl = release.apkDownloadUrl
        if (apkUrl != null && isAllowedReleaseUrl(apkUrl)) {
            val dm = context.getSystemService(Context.DOWNLOAD_SERVICE) as? DownloadManager
            if (dm != null) {
                val safeTag = release.versionName.replace(Regex("[^A-Za-z0-9._-]"), "_")
                val fileName = (release.apkAssetName?.takeIf { it.endsWith(".apk", ignoreCase = true) }
                    ?: "gravbox-mobile-v$safeTag.apk")
                    .replace(Regex("[^A-Za-z0-9._-]"), "_")
                val result = runCatching {
                    val req = DownloadManager.Request(Uri.parse(apkUrl))
                        .setTitle("GravBox Mobile v${release.versionName}")
                        .setDescription(fileName)
                        .setMimeType("application/vnd.android.package-archive")
                        .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
                        .setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, fileName)
                    dm.enqueue(req)
                }
                if (result.isSuccess) {
                    return UpdateDownloadResult.EnqueuedDownload(result.getOrThrow(), fileName)
                }
            }
        }

        val targetUrl = when {
            apkUrl != null && isAllowedReleaseUrl(apkUrl) -> apkUrl
            isAllowedReleaseUrl(release.htmlUrl) -> release.htmlUrl
            else -> RELEASES_PAGE_URL
        }
        return openUrlInBrowser(context, targetUrl)
    }

    fun openUrlInBrowser(context: Context, url: String): UpdateDownloadResult {
        val safeUrl = if (isAllowedReleaseUrl(url)) url else RELEASES_PAGE_URL
        val opened = runCatching {
            val intent = Intent(Intent.ACTION_VIEW, Uri.parse(safeUrl)).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            context.startActivity(intent)
        }.isSuccess
        return if (opened) {
            UpdateDownloadResult.OpenedInBrowser(safeUrl)
        } else {
            UpdateDownloadResult.Failed("no_browser_available")
        }
    }

    fun formatBytes(bytes: Long): String {
        if (bytes <= 0L) return ""
        val mb = bytes / (1024.0 * 1024.0)
        return if (mb >= 1.0) {
            String.format(Locale.US, "%.1f MB", mb)
        } else {
            String.format(Locale.US, "%.0f KB", bytes / 1024.0)
        }
    }

    private fun buildGithubRequest(url: String): Request = Request.Builder()
        .url(url)
        .header("Accept", "application/vnd.github+json")
        .header("User-Agent", "GravBox-Mobile-Android")
        .get()
        .build()

    private data class ParsedSemver(
        val numbers: List<Int>,
        val prerelease: String?,
    )

    private fun parseSemver(version: String): ParsedSemver {
        val clean = version.substringBefore('+').trim()
        val dashIdx = clean.indexOf('-')
        val core = if (dashIdx >= 0) clean.substring(0, dashIdx) else clean
        val pre = if (dashIdx >= 0) clean.substring(dashIdx + 1).trim().ifEmpty { null } else null
        val nums = core.split('.')
            .mapNotNull { seg ->
                val digits = seg.takeWhile { it.isDigit() }
                digits.toIntOrNull()
            }
            .ifEmpty { listOf(0) }
        return ParsedSemver(nums, pre)
    }
}
