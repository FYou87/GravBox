package com.gravbox.mobile.protocol

import org.json.JSONArray
import org.json.JSONObject
import java.net.URI
import java.util.Locale

data class DevicePermissions(
    val screen: Boolean = true,
    val input: Boolean = true,
    val notify: Boolean = true,
    val sms: Boolean = false,
    val camera: Boolean = false,
    val location: Boolean = false,
) {
    fun isEnabled(permissionKey: String): Boolean = when (permissionKey) {
        "screen" -> screen
        "input" -> input
        "notify" -> notify
        "sms" -> sms
        "camera" -> camera
        "location" -> location
        else -> false
    }

    fun withToggle(permissionKey: String, enabled: Boolean): DevicePermissions = when (permissionKey) {
        "screen" -> copy(screen = enabled)
        "input" -> copy(input = enabled)
        "notify" -> copy(notify = enabled)
        "sms" -> copy(sms = enabled)
        "camera" -> copy(camera = enabled)
        "location" -> copy(location = enabled)
        else -> this
    }

    fun toJson(): JSONObject = JSONObject().apply {
        put("screen", screen)
        put("input", input)
        put("notify", notify)
        put("sms", sms)
        put("camera", camera)
        put("location", location)
    }

    companion object {
        val DEFAULT = DevicePermissions()

        fun fromJson(obj: JSONObject?): DevicePermissions {
            if (obj == null) return DEFAULT
            return DevicePermissions(
                screen = obj.optBoolean("screen", true),
                input = obj.optBoolean("input", true),
                notify = obj.optBoolean("notify", true),
                sms = obj.optBoolean("sms", false),
                camera = obj.optBoolean("camera", false),
                location = obj.optBoolean("location", false),
            )
        }
    }
}

sealed class CommandGateResult {
    data object Allowed : CommandGateResult()
    data class Denied(val code: Int, val error: String) : CommandGateResult()
}

sealed class ServerMessage {
    data class Paired(
        val ok: Boolean,
        val deviceId: String,
        val deviceToken: String,
        val label: String,
        val error: String,
    ) : ServerMessage()

    data class Authed(
        val ok: Boolean,
        val deviceId: String,
        val error: String,
    ) : ServerMessage()

    data class Pong(val ts: Long) : ServerMessage()

    data class Command(
        val reqId: String,
        val action: String,
        val params: JSONObject,
    ) : ServerMessage()

    data class Unknown(val type: String, val raw: String) : ServerMessage()
}

object GravBoxProtocol {
    const val PLATFORM = "android-apk"
    const val APP_VERSION = "1.0.0"

    const val ERROR_PAUSED_BY_DEVICE = "paused_by_device"
    const val ERROR_PERMISSION_PREFIX = "permission_disabled_on_device:"

    val ACTION_PERMISSION_MAP: Map<String, String?> = mapOf(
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

    private val SENSITIVE_PACKAGE_MARKERS: List<String> = listOf(
        "com.eg.android.alipaygphone",
        "com.tencent.mm.plugin.wallet",
        "com.tencent.mm.plugin.remittance",
        "com.unionpay",
        "com.chinamworld",
        "com.icbc",
        "com.cmbchina",
        "com.bankcomm",
        "com.abchina",
        "com.boc",
        "com.pingan",
        "com.paypal",
        "com.google.android.apps.walletnfcrel",
        "com.google.android.apps.authenticator2",
        "com.authy",
        "com.agilebits.onepassword",
        "com.x8bit.bitwarden",
        "keepass",
        ".wallet",
        ".banking",
        "mobilebank",
        "ebank",
    )

    private val SENSITIVE_TEXT_KEYWORDS: List<String> = listOf(
        // Chinese payment / password / 2FA / captcha keywords
        "支付密码",
        "确认支付",
        "立即支付",
        "输入密码",
        "交易密码",
        "免密支付",
        "付款码",
        "确认付款",
        "转账",
        "验证码",
        "短信验证",
        "安全验证",
        "指纹验证",
        "刷脸支付",
        "人脸验证",
        "银行卡",
        "实名认证",
        "人机验证",
        // English payment / password / 2FA / captcha keywords
        "enter password",
        "payment password",
        "confirm payment",
        "pay now",
        "bank transfer",
        "passcode",
        "enter pin",
        "pin code",
        "verification code",
        "one-time code",
        "2fa",
        "two-factor",
        "credit card",
        "cvv",
        "captcha",
        "verify you are human",
        "biometric",
    )

    fun requiredPermission(action: String): String? = ACTION_PERMISSION_MAP[action]

    fun isKnownAction(action: String): Boolean = ACTION_PERMISSION_MAP.containsKey(action)

    /**
     * Strictly enforces emergency stop (`paused`) and granular per-capability permissions
     * BEFORE any command is executed on the device.
     */
    fun checkCommandGate(
        action: String,
        paused: Boolean,
        permissions: DevicePermissions,
    ): CommandGateResult {
        if (paused) {
            return CommandGateResult.Denied(
                code = 403,
                error = ERROR_PAUSED_BY_DEVICE,
            )
        }
        if (!isKnownAction(action)) {
            return CommandGateResult.Denied(
                code = 501,
                error = "unsupported_action:$action",
            )
        }
        val required = requiredPermission(action)
        if (required != null && !permissions.isEnabled(required)) {
            return CommandGateResult.Denied(
                code = 403,
                error = "$ERROR_PERMISSION_PREFIX$required",
            )
        }
        return CommandGateResult.Allowed
    }

    fun normalizePairCode(raw: String): String {
        val cleaned = raw.trim().uppercase(Locale.US).replace(Regex("[^A-Z0-9]"), "")
        if (cleaned.isEmpty()) return ""
        val body = if (cleaned.startsWith("GB") && cleaned.length == 10) {
            cleaned.substring(2)
        } else {
            cleaned
        }
        return if (body.length == 8) {
            "GB-${body.substring(0, 4)}-${body.substring(4, 8)}"
        } else {
            raw.trim().uppercase(Locale.US)
        }
    }

    fun normalizeWebSocketUrl(raw: String): String {
        val trimmed = raw.trim()
        if (trimmed.isEmpty()) return ""
        val withScheme = when {
            trimmed.startsWith("wss://", ignoreCase = true) -> "wss://" + trimmed.substring(6)
            trimmed.startsWith("ws://", ignoreCase = true) -> "ws://" + trimmed.substring(5)
            trimmed.startsWith("https://", ignoreCase = true) -> "wss://" + trimmed.substring(8)
            trimmed.startsWith("http://", ignoreCase = true) -> "ws://" + trimmed.substring(7)
            else -> "wss://$trimmed"
        }
        return try {
            val uri = URI(withScheme)
            val path = uri.rawPath.orEmpty()
            if (path.isEmpty() || path == "/") {
                withScheme.trimEnd('/') + "/ws"
            } else {
                withScheme
            }
        } catch (_: Exception) {
            withScheme
        }
    }

    fun isCleartextNonLocal(url: String): Boolean {
        val normalized = normalizeWebSocketUrl(url)
        if (!normalized.startsWith("ws://", ignoreCase = true)) return false
        return try {
            val host = URI(normalized).host?.lowercase(Locale.US).orEmpty()
            host != "127.0.0.1" && host != "localhost" && host != "::1"
        } catch (_: Exception) {
            true
        }
    }

    fun buildPairMessage(
        pairCode: String,
        deviceName: String,
        permissions: DevicePermissions,
        appVersion: String = APP_VERSION,
    ): String {
        return JSONObject().apply {
            put("type", "pair")
            put("pair_code", normalizePairCode(pairCode))
            put("device_name", deviceName.ifBlank { "Android Device" })
            put("platform", PLATFORM)
            put("app_version", appVersion)
            put("permissions", permissions.toJson())
        }.toString()
    }

    fun buildAuthMessage(
        deviceId: String,
        deviceToken: String,
        deviceName: String,
        permissions: DevicePermissions,
        battery: Int?,
        paused: Boolean,
    ): String {
        return JSONObject().apply {
            put("type", "auth")
            put("device_id", deviceId)
            put("device_token", deviceToken)
            put("device_name", deviceName.ifBlank { "Android Device" })
            put("platform", PLATFORM)
            put("permissions", permissions.toJson())
            put("battery", battery ?: JSONObject.NULL)
            put("paused", paused)
        }.toString()
    }

    fun buildStatusUpdateMessage(
        permissions: DevicePermissions,
        paused: Boolean,
        battery: Int?,
        charging: Boolean?,
        screenSize: Pair<Int, Int>?,
        foregroundApp: String?,
    ): String {
        return JSONObject().apply {
            put("type", "status_update")
            put("permissions", permissions.toJson())
            put("paused", paused)
            put("battery", battery ?: JSONObject.NULL)
            put("charging", charging ?: JSONObject.NULL)
            if (screenSize != null && screenSize.first > 0 && screenSize.second > 0) {
                put(
                    "screen_size",
                    JSONArray().apply {
                        put(screenSize.first)
                        put(screenSize.second)
                    },
                )
            } else {
                put("screen_size", JSONArray())
            }
            put("foreground_app", foregroundApp.orEmpty())
        }.toString()
    }

    fun buildCmdSuccessResult(
        reqId: String,
        data: JSONObject = JSONObject(),
        imageB64: String? = null,
        imageMime: String? = null,
        sensitiveWarning: String = "",
    ): String {
        return JSONObject().apply {
            put("type", "cmd_result")
            put("req_id", reqId)
            put("ok", true)
            put("data", data)
            if (!imageB64.isNullOrEmpty()) {
                put("image_b64", imageB64)
                put("image_mime", imageMime ?: "image/png")
            }
            put("sensitive_warning", sensitiveWarning)
        }.toString()
    }

    fun buildCmdErrorResult(
        reqId: String,
        code: Int,
        error: String,
    ): String {
        return JSONObject().apply {
            put("type", "cmd_result")
            put("req_id", reqId)
            put("ok", false)
            put("code", code)
            put("error", error)
        }.toString()
    }

    fun parseServerMessage(rawJson: String): ServerMessage {
        val obj = try {
            JSONObject(rawJson)
        } catch (_: Exception) {
            return ServerMessage.Unknown(type = "invalid_json", raw = rawJson)
        }
        return when (val type = obj.optString("type", "")) {
            "paired" -> ServerMessage.Paired(
                ok = obj.optBoolean("ok", false),
                deviceId = obj.optString("device_id", ""),
                deviceToken = obj.optString("device_token", ""),
                label = obj.optString("label", ""),
                error = obj.optString("error", ""),
            )
            "authed" -> ServerMessage.Authed(
                ok = obj.optBoolean("ok", false),
                deviceId = obj.optString("device_id", ""),
                error = obj.optString("error", ""),
            )
            "pong" -> ServerMessage.Pong(
                ts = obj.optLong("ts", 0L),
            )
            "cmd" -> ServerMessage.Command(
                reqId = obj.optString("req_id", ""),
                action = obj.optString("action", ""),
                params = obj.optJSONObject("params") ?: JSONObject(),
            )
            else -> ServerMessage.Unknown(type = type, raw = rawJson)
        }
    }

    /**
     * Detects sensitive screens (password input fields, banking/payment/2FA packages, or
     * sensitive UI text keywords) and returns a warning banner for the gateway & AI agent.
     * Returns an empty string if no sensitive indicator is found.
     */
    fun detectSensitiveContext(
        foregroundPackage: String?,
        uiTexts: Collection<String> = emptyList(),
        hasPasswordField: Boolean = false,
    ): String {
        val reasons = mutableListOf<String>()

        if (hasPasswordField) {
            reasons.add("password_input_field")
        }

        val pkgLower = foregroundPackage?.lowercase(Locale.US).orEmpty()
        if (pkgLower.isNotEmpty()) {
            val matchedPkg = SENSITIVE_PACKAGE_MARKERS.firstOrNull { marker ->
                pkgLower.contains(marker)
            }
            if (matchedPkg != null) {
                reasons.add("sensitive_app:$foregroundPackage")
            }
        }

        if (uiTexts.isNotEmpty()) {
            val matchedKeyword = uiTexts.asSequence()
                .map { it.lowercase(Locale.US) }
                .firstNotNullOfOrNull { text ->
                    SENSITIVE_TEXT_KEYWORDS.firstOrNull { kw -> text.contains(kw) }
                }
            if (matchedKeyword != null) {
                reasons.add("sensitive_text:$matchedKeyword")
            }
        }

        if (reasons.isEmpty()) return ""
        return "Sensitive screen detected (${reasons.joinToString(", ")}). " +
            "Autonomous interaction should pause and request owner confirmation."
    }

    fun summarizeParams(action: String, params: JSONObject): String {
        return when (action) {
            "tap" -> "x=${params.optInt("x", 0)}, y=${params.optInt("y", 0)}"
            "swipe" -> "(${params.optInt("x1", 0)},${params.optInt("y1", 0)})->(${params.optInt("x2", 0)},${params.optInt("y2", 0)})"
            "type" -> {
                val len = params.optString("text", "").length
                "len=$len, enter=${params.optBoolean("enter", false)}"
            }
            "key" -> "key=${params.optString("key", params.optString("name", ""))}"
            "open" -> {
                val target = params.optString("target", params.optString("url", params.optString("package", "")))
                target.take(48)
            }
            "shot" -> "grid=${params.optBoolean("grid", false)}"
            "clip_set" -> "len=${params.optString("text", "").length}"
            "notify", "sms" -> "limit=${params.optInt("limit", 20)}"
            else -> ""
        }
    }
}
