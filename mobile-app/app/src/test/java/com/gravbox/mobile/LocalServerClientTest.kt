package com.gravbox.mobile

import com.gravbox.mobile.data.LocalServerClient
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class LocalServerClientTest {

    @Test
    fun parseStateJsonParsesMultiBotSummariesAndKnownOwners() {
        val raw = """
            {
              "ok": true,
              "mode": "dual",
              "connection_status": "connected",
              "running_bots_count": 2,
              "known_owner_open_ids": ["ou_owner_a", "ou_owner_b"],
              "server": {"bot_id": "default", "running": true, "pid": 1001, "config_exists": true, "has_app_secret": true},
              "bots": [
                {
                  "bot_id": "default",
                  "is_default": true,
                  "name": "Primary Bot",
                  "backend": "agy",
                  "app_id": "cli_111",
                  "has_app_secret": true,
                  "running": true,
                  "pid": 1001,
                  "config_exists": true,
                  "plugins_enabled_count": 2,
                  "plugins_total_count": 6
                },
                {
                  "bot_id": "claude-dev",
                  "is_default": false,
                  "name": "Claude Dev",
                  "bot_handle": "claude-dev",
                  "backend": "claude",
                  "app_id": "cli_222",
                  "has_app_secret": true,
                  "has_api_key": true,
                  "running": true,
                  "pid": 1002,
                  "config_exists": true,
                  "needs_restart": true,
                  "plugins_enabled_count": 1,
                  "plugins_total_count": 6
                }
              ]
            }
        """.trimIndent()

        val state = LocalServerClient.parseStateJson(raw)
        assertTrue(state.reachable)
        assertEquals(2, state.runningBotsCount)
        assertEquals(listOf("ou_owner_a", "ou_owner_b"), state.knownOwnerOpenIds)
        assertEquals(2, state.bots.size)
        assertEquals("default", state.bots[0].botId)
        assertTrue(state.bots[0].isDefault)
        assertEquals("claude-dev", state.bots[1].botId)
        assertTrue(state.bots[1].hasApiKey)
        assertTrue(state.bots[1].needsRestart)
    }

    @Test
    fun parsePluginsJsonParsesCatalogScopeAndPrettyConfig() {
        val raw = """
            {
              "ok": true,
              "bot_id": "claude-dev",
              "bot_running": true,
              "needs_restart": true,
              "agent_discovery": false,
              "plugins": [
                {
                  "id": "android",
                  "name": "android",
                  "version": "1.0.0",
                  "scope": "owner",
                  "commands": ["/phone"],
                  "description": "Android phone control",
                  "has_agent_instructions": true,
                  "installed": true,
                  "has_template": true,
                  "enabled": true,
                  "source": "builtin",
                  "config": {"timeout_secs": 30}
                },
                {
                  "id": "autochat",
                  "name": "autochat",
                  "version": "1.1.0",
                  "scope": "all",
                  "commands": ["/autochat", "/discuss"],
                  "description": "Multi-bot meeting",
                  "installed": false,
                  "has_template": true,
                  "enabled": false,
                  "source": "builtin",
                  "config": {}
                }
              ]
            }
        """.trimIndent()

        val res = LocalServerClient.parsePluginsJson(raw)
        assertTrue(res.ok)
        assertEquals("claude-dev", res.botId)
        assertTrue(res.botRunning)
        assertTrue(res.needsRestart)
        assertFalse(res.agentDiscovery)
        assertEquals(2, res.plugins.size)
        assertEquals("owner", res.plugins[0].scope)
        assertTrue(res.plugins[0].hasAgentInstructions)
        assertTrue(res.plugins[0].configJson.contains("timeout_secs"))
        assertFalse(res.plugins[1].installed)
        assertEquals("{}", res.plugins[1].configJson)
        assertFalse(res.hotReloaded)
    }

    @Test
    fun parsePluginsJsonParsesHotReloadedTrueAndNeedsRestartFalse() {
        val raw = """
            {
              "ok": true,
              "bot_id": "default",
              "bot_running": true,
              "needs_restart": false,
              "hot_reloaded": true,
              "agent_discovery": true,
              "plugins": [
                {
                  "id": "sysinfo",
                  "name": "sysinfo",
                  "version": "1.0.0",
                  "scope": "owner",
                  "commands": ["/sysinfo"],
                  "installed": true,
                  "enabled": true,
                  "source": "builtin",
                  "config": {}
                }
              ]
            }
        """.trimIndent()

        val res = LocalServerClient.parsePluginsJson(raw)
        assertTrue(res.ok)
        assertTrue(res.botRunning)
        assertTrue(res.hotReloaded)
        assertFalse(res.needsRestart)
        assertTrue(res.agentDiscovery)
        assertEquals(1, res.plugins.size)
        assertTrue(res.plugins[0].enabled)
    }

    @Test
    fun parsePluginsJsonDefaultsHotReloadedFalseForLegacyServerPayloads() {
        val raw = """
            {
              "ok": true,
              "bot_id": "default",
              "bot_running": true,
              "needs_restart": true,
              "agent_discovery": true,
              "plugins": []
            }
        """.trimIndent()

        val res = LocalServerClient.parsePluginsJson(raw)
        assertTrue(res.ok)
        assertTrue(res.botRunning)
        assertFalse(res.hotReloaded)
        assertTrue(res.needsRestart)
    }

    @Test
    fun parseBackendsJsonParsesInstallAndAuthFields() {
        val raw = """
            {
              "ok": true,
              "bot_id": "default",
              "backends": [
                {
                  "id": "agy",
                  "display_name": "Antigravity (agy)",
                  "installed": true,
                  "bin_path": "/data/data/com.termux/files/home/.local/bin/agy",
                  "auth_ready": true,
                  "auth_status": "ready",
                  "auth_detail": "Logged in",
                  "oauth_cmd": "agy login --no-browser"
                },
                {
                  "id": "claude",
                  "display_name": "Claude Code (claude)",
                  "installed": true,
                  "auth_ready": true,
                  "auth_status": "api_key",
                  "has_api_key": true,
                  "api_key_env": "ANTHROPIC_API_KEY"
                }
              ]
            }
        """.trimIndent()

        val res = LocalServerClient.parseBackendsJson(raw)
        assertTrue(res.ok)
        assertEquals(2, res.backends.size)
        assertTrue(res.backends[0].installed)
        assertTrue(res.backends[0].authReady)
        assertEquals("agy login --no-browser", res.backends[0].oauthCmd)
        assertTrue(res.backends[1].hasApiKey)
        assertEquals("ANTHROPIC_API_KEY", res.backends[1].apiKeyEnv)
    }

    @Test
    fun buildSaveConfigPayloadIncludesBotFieldsAndOmitsBlankSecrets() {
        val payload = LocalServerClient.buildSaveConfigPayload(
            botId = "claude-dev",
            name = "Claude Dev",
            botHandle = "claude-dev",
            botAliases = listOf("克劳德", "claude"),
            appId = "cli_demo",
            appSecret = "   ",
            apiKey = "sk-ant-123",
            backend = "claude",
            ownerOpenIds = listOf("ou_1", "ou_1", "ou_2"),
        )
        assertEquals("claude-dev", payload.getString("bot_id"))
        assertEquals("Claude Dev", payload.getString("name"))
        assertEquals("claude-dev", payload.getString("bot_handle"))
        assertEquals(2, payload.getJSONArray("bot_aliases").length())
        assertFalse(payload.has("app_secret"))
        assertEquals("sk-ant-123", payload.getString("api_key"))
        assertEquals(2, payload.getJSONArray("owner_open_ids").length())
    }

    @Test
    fun parseAuthSessionJsonAndAliasesWork() {
        val raw = """
            {
              "ok": true,
              "session_id": "auth_abc123",
              "backend": "agy",
              "running": true,
              "auth_url": "https://accounts.example.com/oauth",
              "email": "user@example.com",
              "auth_ready": false,
              "lines": ["Open URL", "Waiting for code..."]
            }
        """.trimIndent()
        val res = LocalServerClient.parseAuthSessionJson(raw)
        assertTrue(res.ok)
        assertEquals("auth_abc123", res.sessionId)
        assertEquals("https://accounts.example.com/oauth", res.authUrl)
        assertEquals("user@example.com", res.email)
        assertEquals(2, res.lines.size)

        assertEquals(listOf("小助手", "反重力"), LocalServerClient.parseBotAliases("小助手，反重力, 小助手"))
    }

    @Test
    fun termuxOnboardingConstantsAreValidAndDoNotRequireTermuxApi() {
        assertEquals("com.termux", LocalServerClient.TERMUX_PACKAGE)
        assertEquals(
            "https://github.com/termux/termux-app/releases/latest",
            LocalServerClient.TERMUX_GITHUB_RELEASES_URL,
        )
        assertTrue(LocalServerClient.TERMUX_GITHUB_RELEASES_URL.startsWith("https://"))
        assertTrue(LocalServerClient.SETUP_INSTALL_CMD.contains("install_termux.sh"))
        assertFalse(LocalServerClient.SETUP_INSTALL_CMD.contains("termux-api", ignoreCase = true))
        assertTrue(LocalServerClient.TERMUX_LAUNCH_CMD.contains("start_termux.sh"))
    }

    @Test
    fun parseStateJsonHandlesMissingTermuxApiReadyForNewerServers() {
        val raw = """
            {
              "ok": true,
              "mode": "server",
              "environment": {
                "is_termux": true,
                "python_version": "3.12.8"
              },
              "server": {
                "running": true,
                "config_exists": true,
                "has_app_secret": true
              }
            }
        """.trimIndent()

        val state = LocalServerClient.parseStateJson(raw)
        assertTrue(state.reachable)
        assertTrue(state.environment.isTermux)
        assertFalse(state.environment.termuxApiReady)
        assertEquals("3.12.8", state.environment.pythonVersion)
    }
}
