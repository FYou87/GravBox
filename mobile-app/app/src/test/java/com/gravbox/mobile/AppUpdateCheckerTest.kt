package com.gravbox.mobile

import com.gravbox.mobile.data.AppUpdateChecker
import com.gravbox.mobile.data.UpdateCheckResult
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AppUpdateCheckerTest {

    @Test
    fun normalizeVersionStripsCommonTagPrefixes() {
        assertEquals("1.2.0", AppUpdateChecker.normalizeVersion("v1.2.0"))
        assertEquals("1.2.3", AppUpdateChecker.normalizeVersion("mobile-v1.2.3"))
        assertEquals("2.0.0-beta.1", AppUpdateChecker.normalizeVersion("gravbox-android-v2.0.0-beta.1"))
        assertEquals("1.0.0", AppUpdateChecker.normalizeVersion("  1.0.0  "))
        assertEquals("", AppUpdateChecker.normalizeVersion("   "))
    }

    @Test
    fun compareVersionsHandlesMultiDigitAndPrereleaseCorrectly() {
        assertTrue(AppUpdateChecker.isNewerVersion("v1.2.0", "1.1.0"))
        assertTrue(AppUpdateChecker.isNewerVersion("1.10.0", "1.2.0"))
        assertTrue(AppUpdateChecker.isNewerVersion("mobile-v1.1.1", "1.1.0"))
        assertTrue(AppUpdateChecker.isNewerVersion("1.2.0", "1.2.0-beta.1"))
        assertTrue(AppUpdateChecker.isNewerVersion("1.2.0-beta.2", "1.2.0-beta.1"))

        assertFalse(AppUpdateChecker.isNewerVersion("v1.1.0", "1.1.0"))
        assertFalse(AppUpdateChecker.isNewerVersion("1.0.9", "1.1.0"))
        assertFalse(AppUpdateChecker.isNewerVersion("1.2.0-rc.1", "1.2.0"))
        assertFalse(AppUpdateChecker.isNewerVersion("", "1.1.0"))
    }

    @Test
    fun allowedReleaseUrlStrictlyEnforcesHttpsAndGithubHosts() {
        assertTrue(AppUpdateChecker.isAllowedReleaseUrl("https://github.com/FYou87/GravBox/releases/tag/v1.2.0"))
        assertTrue(
            AppUpdateChecker.isAllowedReleaseUrl(
                "https://github.com/FYou87/GravBox/releases/download/v1.2.0/gravbox-mobile-v1.2.0.apk",
            ),
        )
        assertTrue(
            AppUpdateChecker.isAllowedReleaseUrl(
                "https://objects.githubusercontent.com/github-production-release-asset-123/app.apk",
            ),
        )

        assertFalse(AppUpdateChecker.isAllowedReleaseUrl("http://github.com/FYou87/GravBox/releases"))
        assertFalse(AppUpdateChecker.isAllowedReleaseUrl("https://evil.example/gravbox.apk"))
        assertFalse(AppUpdateChecker.isAllowedReleaseUrl("https://github.com@evil.example/app.apk"))
        assertFalse(AppUpdateChecker.isAllowedReleaseUrl("javascript:alert(1)"))
        assertFalse(AppUpdateChecker.isAllowedReleaseUrl(""))
    }

    @Test
    fun parseReleaseObjectPicksBestValidatedApkAssetAndSkipsDrafts() {
        val raw = JSONObject(
            """
            {
              "tag_name": "v1.2.0",
              "name": "GravBox Mobile v1.2.0",
              "body": "- Liquid Glass UI refresh\n- In-app updater",
              "draft": false,
              "prerelease": false,
              "html_url": "https://github.com/FYou87/GravBox/releases/tag/v1.2.0",
              "published_at": "2026-12-26T08:00:00Z",
              "assets": [
                {
                  "name": "checksums.txt",
                  "size": 128,
                  "browser_download_url": "https://github.com/FYou87/GravBox/releases/download/v1.2.0/checksums.txt"
                },
                {
                  "name": "evil.apk",
                  "size": 1000,
                  "browser_download_url": "https://evil.example/evil.apk"
                },
                {
                  "name": "gravbox-mobile-v1.2.0.apk",
                  "size": 5242880,
                  "browser_download_url": "https://github.com/FYou87/GravBox/releases/download/v1.2.0/gravbox-mobile-v1.2.0.apk"
                }
              ]
            }
            """.trimIndent(),
        )

        val rel = AppUpdateChecker.parseReleaseObject(raw)
        assertNotNull(rel)
        assertEquals("1.2.0", rel!!.versionName)
        assertEquals("gravbox-mobile-v1.2.0.apk", rel.apkAssetName)
        assertEquals(
            "https://github.com/FYou87/GravBox/releases/download/v1.2.0/gravbox-mobile-v1.2.0.apk",
            rel.apkDownloadUrl,
        )
        assertEquals("5.0 MB", AppUpdateChecker.formatBytes(rel.apkSizeBytes))

        val evalNewer = AppUpdateChecker.evaluateRelease("1.1.0", rel)
        assertTrue(evalNewer is UpdateCheckResult.UpdateAvailable)

        val evalSame = AppUpdateChecker.evaluateRelease("1.2.0", rel)
        assertTrue(evalSame is UpdateCheckResult.UpToDate)

        // Draft releases must be ignored
        raw.put("draft", true)
        assertNull(AppUpdateChecker.parseReleaseObject(raw))
    }

    @Test
    fun parseReleasesArraySkipsDraftsAndHandlesEmptyList() {
        val emptyEval = AppUpdateChecker.evaluateRelease("1.1.0", AppUpdateChecker.parseReleasesArray("[]"))
        assertTrue(emptyEval is UpdateCheckResult.NoReleasesYet)

        val arrJson = """
            [
              {"tag_name": "v9.9.9", "draft": true, "html_url": "https://github.com/FYou87/GravBox/releases/tag/v9.9.9"},
              {"tag_name": "mobile-v1.3.0", "draft": false, "prerelease": true, "html_url": "https://github.com/FYou87/GravBox/releases/tag/mobile-v1.3.0", "assets": []}
            ]
        """.trimIndent()
        val picked = AppUpdateChecker.parseReleasesArray(arrJson)
        assertNotNull(picked)
        assertEquals("1.3.0", picked!!.versionName)
        assertTrue(picked.prerelease)
        assertNull(picked.apkDownloadUrl)
    }
}
