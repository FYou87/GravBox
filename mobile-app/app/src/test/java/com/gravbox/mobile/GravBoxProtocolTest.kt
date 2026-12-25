package com.gravbox.mobile

import com.gravbox.mobile.data.AuditEntry
import com.gravbox.mobile.data.AuditStatus
import com.gravbox.mobile.data.LocalServerClient
import com.gravbox.mobile.protocol.AppLauncherMatcher
import com.gravbox.mobile.protocol.CommandGateResult
import com.gravbox.mobile.protocol.DevicePermissions
import com.gravbox.mobile.protocol.GravBoxProtocol
import com.gravbox.mobile.protocol.LaunchableAppInfo
import com.gravbox.mobile.protocol.ServerMessage
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class GravBoxProtocolTest {

    @Test
    fun defaultPermissionsKeepSmsCameraLocationDisabled() {
        val perms = DevicePermissions.DEFAULT
        assertTrue(perms.screen)
        assertTrue(perms.input)
        assertTrue(perms.notify)
        assertFalse(perms.sms)
        assertFalse(perms.camera)
        assertFalse(perms.location)

        val json = perms.toJson()
        assertEquals(true, json.getBoolean("screen"))
        assertEquals(true, json.getBoolean("input"))
        assertEquals(true, json.getBoolean("notify"))
        assertEquals(false, json.getBoolean("sms"))
        assertEquals(false, json.getBoolean("camera"))
        assertEquals(false, json.getBoolean("location"))
    }

    @Test
    fun actionPermissionMapMatchesGatewayContractExactly() {
        val expected = mapOf(
            "status" to null,
            "shot" to "screen",
            "ui" to "screen",
            "tap" to "input",
            "swipe" to "input",
            "type" to "input",
            "key" to "input",
            "open" to "input",
            "clip_set" to "input",
            "notify" to "notify",
            "clip_get" to "notify",
            "sms" to "sms",
            "photo" to "camera",
            "location" to "location",
        )
        assertEquals(expected, GravBoxProtocol.ACTION_PERMISSION_MAP)
    }

    @Test
    fun commandGateBlocksEverythingWhenPaused() {
        val allEnabled = DevicePermissions(
            screen = true,
            input = true,
            notify = true,
            sms = true,
            camera = true,
            location = true,
        )
        for (action in GravBoxProtocol.ACTION_PERMISSION_MAP.keys) {
            val res = GravBoxProtocol.checkCommandGate(action, paused = true, permissions = allEnabled)
            assertTrue("Expected Denied for $action when paused", res is CommandGateResult.Denied)
            val denied = res as CommandGateResult.Denied
            assertEquals(403, denied.code)
            assertEquals("paused_by_device", denied.error)
        }
    }

    @Test
    fun commandGateEnforcesGranularPermissionsAndAllowsStatus() {
        val defaultPerms = DevicePermissions.DEFAULT

        assertEquals(
            CommandGateResult.Allowed,
            GravBoxProtocol.checkCommandGate("shot", paused = false, permissions = defaultPerms),
        )
        assertEquals(
            CommandGateResult.Allowed,
            GravBoxProtocol.checkCommandGate("tap", paused = false, permissions = defaultPerms),
        )
        assertEquals(
            CommandGateResult.Allowed,
            GravBoxProtocol.checkCommandGate("notify", paused = false, permissions = defaultPerms),
        )

        val smsRes = GravBoxProtocol.checkCommandGate("sms", paused = false, permissions = defaultPerms)
        assertEquals(
            CommandGateResult.Denied(403, "permission_disabled_on_device:sms"),
            smsRes,
        )

        val camRes = GravBoxProtocol.checkCommandGate("photo", paused = false, permissions = defaultPerms)
        assertEquals(
            CommandGateResult.Denied(403, "permission_disabled_on_device:camera"),
            camRes,
        )

        val locRes = GravBoxProtocol.checkCommandGate("location", paused = false, permissions = defaultPerms)
        assertEquals(
            CommandGateResult.Denied(403, "permission_disabled_on_device:location"),
            locRes,
        )

        // Status remains allowed even when all 6 capability toggles are disabled (as long as not paused)
        val nonePerms = DevicePermissions(
            screen = false,
            input = false,
            notify = false,
            sms = false,
            camera = false,
            location = false,
        )
        assertEquals(
            CommandGateResult.Allowed,
            GravBoxProtocol.checkCommandGate("status", paused = false, permissions = nonePerms),
        )

        // Unknown action returns 501 cleanly
        val unknownRes = GravBoxProtocol.checkCommandGate("reboot", paused = false, permissions = defaultPerms)
        assertEquals(
            CommandGateResult.Denied(501, "unsupported_action:reboot"),
            unknownRes,
        )
    }

    @Test
    fun buildsExactPairAuthStatusAndCmdResultMessages() {
        val pairJson = JSONObject(
            GravBoxProtocol.buildPairMessage(
                pairCode = "ab12 cd34",
                deviceName = "Pixel Test",
                permissions = DevicePermissions.DEFAULT,
            ),
        )
        assertEquals("pair", pairJson.getString("type"))
        assertEquals("GB-AB12-CD34", pairJson.getString("pair_code"))
        assertEquals("Pixel Test", pairJson.getString("device_name"))
        assertEquals("android-apk", pairJson.getString("platform"))
        assertEquals(GravBoxProtocol.APP_VERSION, pairJson.getString("app_version"))
        assertFalse(pairJson.getJSONObject("permissions").getBoolean("sms"))

        val authJson = JSONObject(
            GravBoxProtocol.buildAuthMessage(
                deviceId = "dev_a1b2c3d4",
                deviceToken = "0".repeat(64),
                deviceName = "Pixel Test",
                permissions = DevicePermissions.DEFAULT,
                battery = 85,
                paused = false,
            ),
        )
        assertEquals("auth", authJson.getString("type"))
        assertEquals("dev_a1b2c3d4", authJson.getString("device_id"))
        assertEquals("0".repeat(64), authJson.getString("device_token"))
        assertEquals("android-apk", authJson.getString("platform"))
        assertEquals(85, authJson.getInt("battery"))
        assertFalse(authJson.getBoolean("paused"))

        val statusJson = JSONObject(
            GravBoxProtocol.buildStatusUpdateMessage(
                permissions = DevicePermissions.DEFAULT,
                paused = true,
                battery = 72,
                charging = true,
                screenSize = 1080 to 2400,
                foregroundApp = "com.example.demo",
            ),
        )
        assertEquals("status_update", statusJson.getString("type"))
        assertTrue(statusJson.getBoolean("paused"))
        assertEquals(72, statusJson.getInt("battery"))
        assertTrue(statusJson.getBoolean("charging"))
        assertEquals(1080, statusJson.getJSONArray("screen_size").getInt(0))
        assertEquals(2400, statusJson.getJSONArray("screen_size").getInt(1))
        assertEquals("com.example.demo", statusJson.getString("foreground_app"))

        val okResult = JSONObject(
            GravBoxProtocol.buildCmdSuccessResult(
                reqId = "req_123456abcdef",
                data = JSONObject().put("width", 1080),
                imageB64 = "iVBORw0KGgo=",
                imageMime = "image/png",
                sensitiveWarning = "Sensitive screen detected",
            ),
        )
        assertEquals("cmd_result", okResult.getString("type"))
        assertEquals("req_123456abcdef", okResult.getString("req_id"))
        assertTrue(okResult.getBoolean("ok"))
        assertEquals("iVBORw0KGgo=", okResult.getString("image_b64"))
        assertEquals("image/png", okResult.getString("image_mime"))
        assertEquals("Sensitive screen detected", okResult.getString("sensitive_warning"))

        val errResult = JSONObject(
            GravBoxProtocol.buildCmdErrorResult(
                reqId = "req_123456abcdef",
                code = 403,
                error = "paused_by_device",
            ),
        )
        assertEquals("cmd_result", errResult.getString("type"))
        assertEquals("req_123456abcdef", errResult.getString("req_id"))
        assertFalse(errResult.getBoolean("ok"))
        assertEquals(403, errResult.getInt("code"))
        assertEquals("paused_by_device", errResult.getString("error"))
    }

    @Test
    fun parsesAllServerMessageTypesSafely() {
        val paired = GravBoxProtocol.parseServerMessage(
            """{"type":"paired","ok":true,"device_id":"dev_11223344","device_token":"deadbeef","label":"Test Phone"}""",
        ) as ServerMessage.Paired
        assertTrue(paired.ok)
        assertEquals("dev_11223344", paired.deviceId)
        assertEquals("deadbeef", paired.deviceToken)
        assertEquals("Test Phone", paired.label)

        val authed = GravBoxProtocol.parseServerMessage(
            """{"type":"authed","ok":false,"error":"revoked"}""",
        ) as ServerMessage.Authed
        assertFalse(authed.ok)
        assertEquals("revoked", authed.error)

        val pong = GravBoxProtocol.parseServerMessage(
            """{"type":"pong","ts":1735000000}""",
        ) as ServerMessage.Pong
        assertEquals(1735000000L, pong.ts)

        val cmd = GravBoxProtocol.parseServerMessage(
            """{"type":"cmd","req_id":"req_abcdef123456","action":"tap","params":{"x":540,"y":1200}}""",
        ) as ServerMessage.Command
        assertEquals("req_abcdef123456", cmd.reqId)
        assertEquals("tap", cmd.action)
        assertEquals(540, cmd.params.getInt("x"))
        assertEquals(1200, cmd.params.getInt("y"))

        val invalid = GravBoxProtocol.parseServerMessage("not valid json")
        assertTrue(invalid is ServerMessage.Unknown)
    }

    @Test
    fun normalizesPairCodesAndWebSocketUrls() {
        assertEquals("GB-2345-ABCD", GravBoxProtocol.normalizePairCode("2345abcd"))
        assertEquals("GB-2345-ABCD", GravBoxProtocol.normalizePairCode("gb-2345-abcd"))
        assertEquals("GB-2345-ABCD", GravBoxProtocol.normalizePairCode("GB2345ABCD"))

        assertEquals("wss://gateway.example.com/ws", GravBoxProtocol.normalizeWebSocketUrl("wss://gateway.example.com"))
        assertEquals(
            "wss://gateway.example.com/gravbox/ws",
            GravBoxProtocol.normalizeWebSocketUrl("https://gateway.example.com/gravbox/ws"),
        )
        assertEquals("ws://127.0.0.1:8766/ws", GravBoxProtocol.normalizeWebSocketUrl("ws://127.0.0.1:8766"))

        assertFalse(GravBoxProtocol.isCleartextNonLocal("ws://127.0.0.1:8766/ws"))
        assertFalse(GravBoxProtocol.isCleartextNonLocal("wss://gateway.example.com/ws"))
        assertTrue(GravBoxProtocol.isCleartextNonLocal("ws://gateway.example.com/ws"))
    }

    @Test
    fun detectsSensitiveScreensAcrossPasswordPackageAndKeywords() {
        val pwdWarn = GravBoxProtocol.detectSensitiveContext(
            foregroundPackage = "com.example.login",
            uiTexts = listOf("Sign in"),
            hasPasswordField = true,
        )
        assertTrue(pwdWarn.contains("password_input_field"))

        val alipayWarn = GravBoxProtocol.detectSensitiveContext(
            foregroundPackage = "com.eg.android.AlipayGphone",
            uiTexts = listOf("Home"),
            hasPasswordField = false,
        )
        assertTrue(alipayWarn.contains("sensitive_app:"))

        val zhWarn = GravBoxProtocol.detectSensitiveContext(
            foregroundPackage = "com.example.shop",
            uiTexts = listOf("订单总计", "请输入支付密码"),
            hasPasswordField = false,
        )
        assertTrue(zhWarn.contains("sensitive_text:"))

        val safe = GravBoxProtocol.detectSensitiveContext(
            foregroundPackage = "com.example.notes",
            uiTexts = listOf("Meeting Notes", "Grocery list"),
            hasPasswordField = false,
        )
        assertEquals("", safe)
    }

    @Test
    fun auditEntryJsonRoundTripWorks() {
        val original = AuditEntry(
            id = 42L,
            timestampMs = 1735000123456L,
            action = "tap",
            summary = "x=300, y=600",
            status = AuditStatus.ALLOWED,
            code = 200,
            durationMs = 18L,
            detail = "",
        )
        val line = original.toJsonLine()
        val restored = AuditEntry.fromJsonLine(line)
        assertEquals(original, restored)
    }

    @Test
    fun appLauncherMatcherResolvesUrlsPackagesAndLocalizedLabels() {
        assertTrue(AppLauncherMatcher.isUrlTarget("https://example.com"))
        assertTrue(AppLauncherMatcher.isUrlTarget("www.example.com"))
        assertEquals("https://www.example.com", AppLauncherMatcher.normalizeUrl("www.example.com"))
        assertTrue(AppLauncherMatcher.looksLikePackageName("com.ss.android.ugc.aweme"))
        assertFalse(AppLauncherMatcher.looksLikePackageName("抖音"))

        val apps = listOf(
            LaunchableAppInfo("com.ss.android.ugc.aweme.lite", ".Main", "抖音极速版"),
            LaunchableAppInfo("com.ss.android.ugc.aweme", ".Splash", "抖音"),
            LaunchableAppInfo("com.tencent.mm", ".LauncherUI", "微信"),
            LaunchableAppInfo("com.example.chat", ".Main", "WeChat Helper"),
        )
        assertEquals("com.ss.android.ugc.aweme", AppLauncherMatcher.pickBestMatch("抖音", apps)?.packageName)
        assertEquals("com.tencent.mm", AppLauncherMatcher.pickBestMatch("微信", apps)?.packageName)
        assertEquals("com.ss.android.ugc.aweme", AppLauncherMatcher.pickBestMatch("com.ss.android.ugc.aweme", apps)?.packageName)
        assertEquals("com.ss.android.ugc.aweme.lite", AppLauncherMatcher.pickBestMatch("极速版", apps)?.packageName)
        assertEquals("com.example.chat", AppLauncherMatcher.pickBestMatch("wechat", apps)?.packageName)
        assertEquals(null, AppLauncherMatcher.pickBestMatch("nonexistent", apps))
    }

    @Test
    fun parsesLocalServerStateLogsAndActionJsonSafely() {
        val runningJson = """
            {
              "ok": true,
              "mode": "server",
              "connection_status": "disconnected",
              "device_name": "Android-Termux",
              "paired": false,
              "paused": false,
              "app_version": "1.0.0",
              "platform": "termux-node",
              "environment": {
                "is_termux": true,
                "termux_api_ready": true,
                "adb_installed": true,
                "adb_connected": false,
                "python_version": "3.12.7"
              },
              "server": {
                "running": true,
                "pid": 24680,
                "exit_code": null,
                "uptime_secs": 315,
                "config_exists": true,
                "bot_py_exists": true,
                "has_app_secret": true
              },
              "recent_logs": [
                "[mobile_node] started bot.py (pid=24680)",
                "Feishu WS ready"
              ]
            }
        """.trimIndent()

        val state = LocalServerClient.parseStateJson(runningJson)
        assertTrue(state.reachable)
        assertEquals("server", state.mode)
        assertEquals("disconnected", state.connectionStatus)
        assertEquals("Android-Termux", state.deviceName)
        assertEquals("termux-node", state.platform)
        assertTrue(state.server.running)
        assertEquals(24680, state.server.pid)
        assertEquals(null, state.server.exitCode)
        assertEquals(315L, state.server.uptimeSecs)
        assertTrue(state.server.configExists)
        assertTrue(state.server.botPyExists)
        assertTrue(state.server.hasAppSecret)
        assertTrue(state.environment.isTermux)
        assertTrue(state.environment.termuxApiReady)
        assertEquals("3.12.7", state.environment.pythonVersion)
        assertEquals(listOf("[mobile_node] started bot.py (pid=24680)", "Feishu WS ready"), state.recentLogs)

        val stoppedJson = """
            {
              "ok": true,
              "mode": "dual",
              "server": {
                "running": false,
                "pid": null,
                "exit_code": 0,
                "uptime_secs": null,
                "config_exists": false,
                "bot_py_exists": true,
                "has_app_secret": false
              }
            }
        """.trimIndent()
        val stopped = LocalServerClient.parseStateJson(stoppedJson)
        assertTrue(stopped.reachable)
        assertEquals("dual", stopped.mode)
        assertFalse(stopped.server.running)
        assertEquals(null, stopped.server.pid)
        assertEquals(0, stopped.server.exitCode)
        assertEquals(null, stopped.server.uptimeSecs)
        assertFalse(stopped.server.configExists)

        val errState = LocalServerClient.parseStateJson("""{"ok":false,"error":"node_busy"}""")
        assertFalse(errState.reachable)
        assertEquals("node_busy", errState.error)

        val invalidState = LocalServerClient.parseStateJson("not valid json")
        assertFalse(invalidState.reachable)
        assertEquals("invalid_json", invalidState.error)

        val logsRes = LocalServerClient.parseLogsJson(
            """{"ok":true,"running":true,"pid":4321,"logs":["line-1","line-2"]}""",
        )
        assertTrue(logsRes.ok)
        assertTrue(logsRes.running)
        assertEquals(4321, logsRes.pid)
        assertEquals(listOf("line-1", "line-2"), logsRes.logs)

        val startRes = LocalServerClient.parseActionJson(
            """{"ok":true,"message":"started","server":{"running":true,"pid":9999}}""",
            httpOk = true,
        )
        assertTrue(startRes.ok)
        assertEquals("started", startRes.message)
        assertEquals(9999, startRes.server?.pid)

        val failRes = LocalServerClient.parseActionJson(
            """{"ok":false,"message":"config_json_not_found","server":{"running":false,"pid":null}}""",
            httpOk = false,
        )
        assertFalse(failRes.ok)
        assertEquals("config_json_not_found", failRes.message)
        assertFalse(failRes.server?.running ?: true)
    }

    @Test
    fun localConsoleUrlGuardAllowsOnlyLoopback8765() {
        // Allowed exact loopback 127.0.0.1:8765 URLs
        assertTrue(LocalServerClient.isAllowedLocalConsoleUrl("http://127.0.0.1:8765"))
        assertTrue(LocalServerClient.isAllowedLocalConsoleUrl("http://127.0.0.1:8765/"))
        assertTrue(LocalServerClient.isAllowedLocalConsoleUrl("http://127.0.0.1:8765/index.html"))
        assertTrue(LocalServerClient.isAllowedLocalConsoleUrl("http://127.0.0.1:8765/api/state?refresh=1"))
        assertTrue(LocalServerClient.isAllowedLocalConsoleUrl("http://127.0.0.1:8765/#server"))

        // Rejected external, wrong-port, wrong-scheme, spoofed-userinfo, and dangerous URLs
        assertFalse(LocalServerClient.isAllowedLocalConsoleUrl(null))
        assertFalse(LocalServerClient.isAllowedLocalConsoleUrl(""))
        assertFalse(LocalServerClient.isAllowedLocalConsoleUrl("   "))
        assertFalse(LocalServerClient.isAllowedLocalConsoleUrl("https://127.0.0.1:8765/"))
        assertFalse(LocalServerClient.isAllowedLocalConsoleUrl("http://127.0.0.1:8766/"))
        assertFalse(LocalServerClient.isAllowedLocalConsoleUrl("http://127.0.0.1/"))
        assertFalse(LocalServerClient.isAllowedLocalConsoleUrl("http://localhost:8765/"))
        assertFalse(LocalServerClient.isAllowedLocalConsoleUrl("http://example.com/"))
        assertFalse(LocalServerClient.isAllowedLocalConsoleUrl("https://evil.example.com/127.0.0.1:8765"))
        assertFalse(LocalServerClient.isAllowedLocalConsoleUrl("http://127.0.0.1:8765@evil.example.com/"))
        assertFalse(LocalServerClient.isAllowedLocalConsoleUrl("http://user@127.0.0.1:8765/"))
        assertFalse(LocalServerClient.isAllowedLocalConsoleUrl("http://127.0.0.1.evil.example.com:8765/"))
        assertFalse(LocalServerClient.isAllowedLocalConsoleUrl("javascript:alert(1)"))
        assertFalse(LocalServerClient.isAllowedLocalConsoleUrl("file:///etc/passwd"))
        assertFalse(LocalServerClient.isAllowedLocalConsoleUrl("data:text/html,<h1>x</h1>"))
        assertFalse(LocalServerClient.isAllowedLocalConsoleUrl("http://127.0.0.1:8765/path with spaces"))
    }

    @Test
    fun parsesLocalServerConfigJsonAndBuildsSavePayloadSafely() {
        // 1. Standard wrapped response from GET/POST /api/server/config in gravbox/mobile_node.py
        val wrappedJson = """
            {
              "ok": true,
              "config": {
                "sandbox_mode": "local",
                "backend": "agy",
                "app_id": "cli_test_app_123",
                "has_app_secret": true,
                "unified_brain": true,
                "owner_open_ids": ["ou_owner_1", "ou_owner_2"],
                "android_gateway": {
                  "enabled": true,
                  "host": "127.0.0.1",
                  "port": 8766,
                  "rpc_port": 8767,
                  "public_ws_url": "wss://gw.example.com/ws",
                  "data_dir": ""
                }
              }
            }
        """.trimIndent()

        val wrappedRes = LocalServerClient.parseConfigJson(wrappedJson)
        assertTrue(wrappedRes.ok)
        assertEquals("", wrappedRes.error)
        assertEquals("local", wrappedRes.config.sandboxMode)
        assertEquals("agy", wrappedRes.config.backend)
        assertEquals("cli_test_app_123", wrappedRes.config.appId)
        assertTrue(wrappedRes.config.hasAppSecret)
        assertTrue(wrappedRes.config.unifiedBrain)
        assertEquals(listOf("ou_owner_1", "ou_owner_2"), wrappedRes.config.ownerOpenIds)
        assertTrue(wrappedRes.config.androidGatewayEnabled)
        assertEquals(8766, wrappedRes.config.androidGatewayPort)
        assertEquals("wss://gw.example.com/ws", wrappedRes.config.androidGatewayPublicWsUrl)

        // 2. Direct unwrapped config keys + string owner_open_ids
        val directJson = """
            {
              "sandbox_mode": "local",
              "backend": "CLAUDE",
              "app_id": "cli_direct_999",
              "has_app_secret": false,
              "unified_brain": false,
              "owner_open_ids": "ou_a, ou_b; ou_a",
              "android_gateway": {
                "enabled": false,
                "port": 9001,
                "public_ws_url": ""
              }
            }
        """.trimIndent()

        val directRes = LocalServerClient.parseConfigJson(directJson)
        assertTrue(directRes.ok)
        assertEquals("claude", directRes.config.backend)
        assertEquals("cli_direct_999", directRes.config.appId)
        assertFalse(directRes.config.hasAppSecret)
        assertFalse(directRes.config.unifiedBrain)
        assertEquals(listOf("ou_a", "ou_b"), directRes.config.ownerOpenIds)
        assertFalse(directRes.config.androidGatewayEnabled)
        assertEquals(9001, directRes.config.androidGatewayPort)

        // 3. Empty config object yields clean defaults
        val emptyRes = LocalServerClient.parseConfigJson("""{"ok":true,"config":{}}""")
        assertTrue(emptyRes.ok)
        assertEquals("local", emptyRes.config.sandboxMode)
        assertEquals("agy", emptyRes.config.backend)
        assertEquals("", emptyRes.config.appId)
        assertFalse(emptyRes.config.hasAppSecret)
        assertFalse(emptyRes.config.unifiedBrain)
        assertEquals(emptyList<String>(), emptyRes.config.ownerOpenIds)
        assertFalse(emptyRes.config.androidGatewayEnabled)
        assertEquals(8766, emptyRes.config.androidGatewayPort)
        assertEquals("", emptyRes.config.androidGatewayPublicWsUrl)

        // 4. Error responses & invalid JSON
        val errRes = LocalServerClient.parseConfigJson("""{"ok":false,"error":"invalid_backend:unknown"}""")
        assertFalse(errRes.ok)
        assertEquals("invalid_backend:unknown", errRes.error)

        val badJson = LocalServerClient.parseConfigJson("not valid json")
        assertFalse(badJson.ok)
        assertEquals("invalid_json", badJson.error)

        // 5. Owner Open ID parser handles English/Chinese delimiters & deduplicates
        assertEquals(
            listOf("ou_1", "ou_2", "ou_3"),
            LocalServerClient.parseOwnerOpenIds(" ou_1, ou_2，ou_3; ou_1 \n ou_2 "),
        )

        // 6. Save payload omits blank secret to preserve existing secret, includes non-blank secret
        val keepSecretPayload = LocalServerClient.buildSaveConfigPayload(
            appId = " cli_keep ",
            appSecret = "   ",
            backend = "opencode",
            unifiedBrain = true,
            ownerOpenIds = listOf("ou_x", "ou_y"),
            androidGatewayEnabled = true,
            androidGatewayPort = 8766,
            androidGatewayPublicWsUrl = "wss://gw.example.com/ws",
        )
        assertEquals("local", keepSecretPayload.getString("sandbox_mode"))
        assertEquals("opencode", keepSecretPayload.getString("backend"))
        assertEquals("cli_keep", keepSecretPayload.getString("app_id"))
        assertFalse(keepSecretPayload.has("app_secret"))
        assertTrue(keepSecretPayload.getBoolean("unified_brain"))
        assertEquals(2, keepSecretPayload.getJSONArray("owner_open_ids").length())
        assertTrue(keepSecretPayload.getJSONObject("android_gateway").getBoolean("enabled"))
        assertEquals(8766, keepSecretPayload.getJSONObject("android_gateway").getInt("port"))

        val updateSecretPayload = LocalServerClient.buildSaveConfigPayload(
            appId = "cli_new",
            appSecret = " secret_placeholder_val ",
            backend = "codex",
        )
        assertEquals("secret_placeholder_val", updateSecretPayload.getString("app_secret"))
        assertEquals("codex", updateSecretPayload.getString("backend"))
    }
}
