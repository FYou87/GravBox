package com.gravbox.mobile.data

import android.content.Context
import android.content.SharedPreferences
import android.os.Build
import com.gravbox.mobile.protocol.DevicePermissions
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.util.Locale

data class NodeConfig(
    val serverWsUrl: String = "",
    val deviceName: String = defaultDeviceName(),
    val deviceId: String = "",
    val deviceToken: String = "",
    val deviceLabel: String = "",
    val paused: Boolean = false,
    val permissions: DevicePermissions = DevicePermissions.DEFAULT,
    val language: String = defaultLanguage(),
    val darkMode: Boolean = false,
    val backdropStyle: String = BACKDROP_AURORA,
    val glassSurface: String = SURFACE_HYBRID,
    val lastUpdateCheckMs: Long = 0L,
) {
    val isPaired: Boolean
        get() = deviceId.isNotBlank() && deviceToken.isNotBlank() && serverWsUrl.isNotBlank()

    companion object {
        const val LANG_ZH = "zh"
        const val LANG_EN = "en"

        const val BACKDROP_AURORA = "aurora"
        const val BACKDROP_GRID = "grid"

        const val SURFACE_HYBRID = "hybrid"
        const val SURFACE_LIQUID = "liquid"
        const val SURFACE_CLEAR = "clear"
        const val SURFACE_FROSTED = "frosted"

        fun defaultLanguage(): String =
            if (Locale.getDefault().language.equals("zh", ignoreCase = true)) LANG_ZH else LANG_EN

        fun normalizeLanguage(raw: String?): String = when (raw?.trim()?.lowercase(Locale.ROOT)) {
            LANG_ZH -> LANG_ZH
            LANG_EN -> LANG_EN
            else -> defaultLanguage()
        }

        fun normalizeBackdrop(raw: String?): String = when (raw?.trim()?.lowercase(Locale.ROOT)) {
            BACKDROP_GRID -> BACKDROP_GRID
            BACKDROP_AURORA -> BACKDROP_AURORA
            else -> BACKDROP_AURORA
        }

        fun normalizeSurface(raw: String?): String = when (raw?.trim()?.lowercase(Locale.ROOT)) {
            SURFACE_LIQUID -> SURFACE_LIQUID
            SURFACE_CLEAR -> SURFACE_CLEAR
            SURFACE_FROSTED -> SURFACE_FROSTED
            else -> SURFACE_HYBRID
        }

        fun defaultDeviceName(): String {
            val brand = Build.BRAND?.trim().orEmpty()
            val model = Build.MODEL?.trim().orEmpty()
            val combined = when {
                model.isBlank() -> "Android Device"
                brand.isBlank() || model.startsWith(brand, ignoreCase = true) -> model
                else -> "$brand $model"
            }
            return combined.take(48)
        }
    }
}

class NodeConfigStore(context: Context) {
    private val prefs: SharedPreferences = context.applicationContext.getSharedPreferences(
        PREFS_NAME,
        Context.MODE_PRIVATE,
    )

    private val _config = MutableStateFlow(loadFromPrefs())
    val config: StateFlow<NodeConfig> = _config.asStateFlow()

    val current: NodeConfig
        get() = _config.value

    @Synchronized
    fun update(transform: (NodeConfig) -> NodeConfig): NodeConfig {
        val next = transform(_config.value)
        saveToPrefs(next)
        _config.value = next
        return next
    }

    @Synchronized
    fun setPaused(paused: Boolean): NodeConfig = update { it.copy(paused = paused) }

    @Synchronized
    fun setLanguage(language: String): NodeConfig =
        update { it.copy(language = NodeConfig.normalizeLanguage(language)) }

    @Synchronized
    fun setAppearance(
        darkMode: Boolean = current.darkMode,
        backdropStyle: String = current.backdropStyle,
        glassSurface: String = current.glassSurface,
    ): NodeConfig = update {
        it.copy(
            darkMode = darkMode,
            backdropStyle = NodeConfig.normalizeBackdrop(backdropStyle),
            glassSurface = NodeConfig.normalizeSurface(glassSurface),
        )
    }

    @Synchronized
    fun recordUpdateCheck(timestampMs: Long): NodeConfig =
        update { it.copy(lastUpdateCheckMs = timestampMs) }

    @Synchronized
    fun setPermission(key: String, enabled: Boolean): NodeConfig =
        update { it.copy(permissions = it.permissions.withToggle(key, enabled)) }

    @Synchronized
    fun savePairing(
        serverWsUrl: String,
        deviceName: String,
        deviceId: String,
        deviceToken: String,
        label: String,
    ): NodeConfig = update {
        it.copy(
            serverWsUrl = serverWsUrl,
            deviceName = deviceName,
            deviceId = deviceId,
            deviceToken = deviceToken,
            deviceLabel = label,
        )
    }

    @Synchronized
    fun clearPairing(): NodeConfig = update {
        it.copy(
            deviceId = "",
            deviceToken = "",
            deviceLabel = "",
        )
    }

    private fun loadFromPrefs(): NodeConfig {
        val defaultName = NodeConfig.defaultDeviceName()
        return NodeConfig(
            serverWsUrl = prefs.getString(KEY_SERVER_WS_URL, "") ?: "",
            deviceName = prefs.getString(KEY_DEVICE_NAME, defaultName)?.ifBlank { defaultName }
                ?: defaultName,
            deviceId = prefs.getString(KEY_DEVICE_ID, "") ?: "",
            deviceToken = prefs.getString(KEY_DEVICE_TOKEN, "") ?: "",
            deviceLabel = prefs.getString(KEY_DEVICE_LABEL, "") ?: "",
            paused = prefs.getBoolean(KEY_PAUSED, false),
            permissions = DevicePermissions(
                screen = prefs.getBoolean(KEY_PERM_SCREEN, true),
                input = prefs.getBoolean(KEY_PERM_INPUT, true),
                notify = prefs.getBoolean(KEY_PERM_NOTIFY, true),
                sms = prefs.getBoolean(KEY_PERM_SMS, false),
                camera = prefs.getBoolean(KEY_PERM_CAMERA, false),
                location = prefs.getBoolean(KEY_PERM_LOCATION, false),
            ),
            language = NodeConfig.normalizeLanguage(prefs.getString(KEY_LANGUAGE, null)),
            darkMode = prefs.getBoolean(KEY_DARK_MODE, false),
            backdropStyle = NodeConfig.normalizeBackdrop(prefs.getString(KEY_BACKDROP_STYLE, null)),
            glassSurface = NodeConfig.normalizeSurface(prefs.getString(KEY_GLASS_SURFACE, null)),
            lastUpdateCheckMs = prefs.getLong(KEY_LAST_UPDATE_CHECK_MS, 0L),
        )
    }

    private fun saveToPrefs(cfg: NodeConfig) {
        prefs.edit()
            .putString(KEY_SERVER_WS_URL, cfg.serverWsUrl)
            .putString(KEY_DEVICE_NAME, cfg.deviceName)
            .putString(KEY_DEVICE_ID, cfg.deviceId)
            .putString(KEY_DEVICE_TOKEN, cfg.deviceToken)
            .putString(KEY_DEVICE_LABEL, cfg.deviceLabel)
            .putBoolean(KEY_PAUSED, cfg.paused)
            .putBoolean(KEY_PERM_SCREEN, cfg.permissions.screen)
            .putBoolean(KEY_PERM_INPUT, cfg.permissions.input)
            .putBoolean(KEY_PERM_NOTIFY, cfg.permissions.notify)
            .putBoolean(KEY_PERM_SMS, cfg.permissions.sms)
            .putBoolean(KEY_PERM_CAMERA, cfg.permissions.camera)
            .putBoolean(KEY_PERM_LOCATION, cfg.permissions.location)
            .putString(KEY_LANGUAGE, cfg.language)
            .putBoolean(KEY_DARK_MODE, cfg.darkMode)
            .putString(KEY_BACKDROP_STYLE, cfg.backdropStyle)
            .putString(KEY_GLASS_SURFACE, cfg.glassSurface)
            .putLong(KEY_LAST_UPDATE_CHECK_MS, cfg.lastUpdateCheckMs)
            .apply()
    }

    companion object {
        private const val PREFS_NAME = "gravbox_mobile_node_prefs"
        private const val KEY_SERVER_WS_URL = "server_ws_url"
        private const val KEY_DEVICE_NAME = "device_name"
        private const val KEY_DEVICE_ID = "device_id"
        private const val KEY_DEVICE_TOKEN = "device_token"
        private const val KEY_DEVICE_LABEL = "device_label"
        private const val KEY_PAUSED = "paused"
        private const val KEY_PERM_SCREEN = "perm_screen"
        private const val KEY_PERM_INPUT = "perm_input"
        private const val KEY_PERM_NOTIFY = "perm_notify"
        private const val KEY_PERM_SMS = "perm_sms"
        private const val KEY_PERM_CAMERA = "perm_camera"
        private const val KEY_PERM_LOCATION = "perm_location"
        private const val KEY_LANGUAGE = "ui_language"
        private const val KEY_DARK_MODE = "ui_dark_mode"
        private const val KEY_BACKDROP_STYLE = "ui_backdrop_style"
        private const val KEY_GLASS_SURFACE = "ui_glass_surface"
        private const val KEY_LAST_UPDATE_CHECK_MS = "last_update_check_ms"
    }
}
