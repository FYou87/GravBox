package com.gravbox.mobile.service

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Rect
import android.os.Build
import android.os.Bundle
import android.util.Base64
import android.view.Display
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import androidx.annotation.RequiresApi
import com.gravbox.mobile.protocol.GravBoxProtocol
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.util.Locale
import kotlin.coroutines.resume

data class UiDumpResult(
    val ok: Boolean,
    val foregroundApp: String = "",
    val nodes: JSONArray = JSONArray(),
    val sensitiveWarning: String = "",
    val error: String = "",
)

data class ScreenshotResultData(
    val ok: Boolean,
    val code: Int = 200,
    val imageB64: String? = null,
    val width: Int = 0,
    val height: Int = 0,
    val foregroundApp: String = "",
    val sensitiveWarning: String = "",
    val error: String = "",
)

data class TypeTextResult(
    val ok: Boolean,
    val method: String = "",
    val error: String = "",
)

class GravBoxAccessibilityService : AccessibilityService() {

    override fun onServiceConnected() {
        super.onServiceConnected()
        instance = this
        _isConnected.value = true
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        if (event == null) return
        if (event.eventType == AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED) {
            val pkg = event.packageName?.toString()?.trim().orEmpty()
            if (pkg.isNotEmpty()) {
                _foregroundPackage.value = pkg
            }
        }
    }

    override fun onInterrupt() {
        // Required override; nothing to cancel actively.
    }

    override fun onUnbind(intent: android.content.Intent?): Boolean {
        instance = null
        _isConnected.value = false
        return super.onUnbind(intent)
    }

    override fun onDestroy() {
        if (instance === this) {
            instance = null
        }
        _isConnected.value = false
        super.onDestroy()
    }

    fun inspectSensitiveScreen(): Pair<String, String> {
        val root = rootInActiveWindow
        val fgPkg = root?.packageName?.toString()?.takeIf { it.isNotBlank() }
            ?: _foregroundPackage.value
        if (root == null) {
            val warn = GravBoxProtocol.detectSensitiveContext(fgPkg)
            return fgPkg to warn
        }

        val collectedTexts = mutableListOf<String>()
        var hasPassword = false

        fun walk(node: AccessibilityNodeInfo, depth: Int) {
            if (depth > MAX_TREE_DEPTH || collectedTexts.size >= 160) return
            if (node.isPassword) {
                hasPassword = true
            } else {
                node.text?.toString()?.trim()?.takeIf { it.isNotEmpty() }?.let {
                    collectedTexts.add(it.take(80))
                }
            }
            node.contentDescription?.toString()?.trim()?.takeIf { it.isNotEmpty() }?.let {
                collectedTexts.add(it.take(80))
            }
            for (i in 0 until node.childCount) {
                val child = node.getChild(i) ?: continue
                try {
                    walk(child, depth + 1)
                } finally {
                    recycleCompat(child)
                }
            }
        }

        try {
            walk(root, 0)
        } finally {
            recycleCompat(root)
        }

        val warning = GravBoxProtocol.detectSensitiveContext(
            foregroundPackage = fgPkg,
            uiTexts = collectedTexts,
            hasPasswordField = hasPassword,
        )
        return fgPkg to warning
    }

    fun dumpUiTree(maxNodes: Int = 120): UiDumpResult {
        val root = rootInActiveWindow
            ?: return UiDumpResult(ok = false, error = "no_active_window_root")
        val limit = maxNodes.coerceIn(10, 300)
        val fgPkg = root.packageName?.toString()?.takeIf { it.isNotBlank() }
            ?: _foregroundPackage.value
        val resultNodes = JSONArray()
        val collectedTexts = mutableListOf<String>()
        var hasPassword = false

        fun walk(node: AccessibilityNodeInfo, depth: Int) {
            if (depth > MAX_TREE_DEPTH || resultNodes.length() >= limit) return
            val isPassword = node.isPassword
            if (isPassword) {
                hasPassword = true
            }
            val rawText = if (isPassword) "[PASSWORD]" else node.text?.toString()?.trim().orEmpty()
            val desc = node.contentDescription?.toString()?.trim().orEmpty()
            val viewId = node.viewIdResourceName?.trim().orEmpty()
            val clickable = node.isClickable
            val editable = node.isEditable
            val scrollable = node.isScrollable

            if (!isPassword && rawText.isNotEmpty() && collectedTexts.size < 160) {
                collectedTexts.add(rawText.take(80))
            }
            if (desc.isNotEmpty() && collectedTexts.size < 160) {
                collectedTexts.add(desc.take(80))
            }

            val interesting = rawText.isNotEmpty() || desc.isNotEmpty() || clickable || editable || scrollable || isPassword
            if (interesting && node.isVisibleToUser) {
                val rect = Rect()
                node.getBoundsInScreen(rect)
                if (rect.width() > 0 && rect.height() > 0) {
                    val cx = (rect.left + rect.right) / 2
                    val cy = (rect.top + rect.bottom) / 2
                    val item = JSONObject().apply {
                        put("index", resultNodes.length())
                        if (rawText.isNotEmpty()) put("text", rawText.take(120))
                        if (desc.isNotEmpty()) put("desc", desc.take(120))
                        if (viewId.isNotEmpty()) put("resource_id", viewId)
                        put("package", node.packageName?.toString().orEmpty())
                        put("class", node.className?.toString()?.substringAfterLast('.') ?: "")
                        put("clickable", clickable)
                        put("editable", editable)
                        put("scrollable", scrollable)
                        put("checked", node.isChecked)
                        put("password", isPassword)
                        put("cx", cx)
                        put("cy", cy)
                        put(
                            "bounds",
                            JSONArray().apply {
                                put(rect.left)
                                put(rect.top)
                                put(rect.right)
                                put(rect.bottom)
                            },
                        )
                    }
                    resultNodes.put(item)
                }
            }

            for (i in 0 until node.childCount) {
                if (resultNodes.length() >= limit) break
                val child = node.getChild(i) ?: continue
                try {
                    walk(child, depth + 1)
                } finally {
                    recycleCompat(child)
                }
            }
        }

        try {
            walk(root, 0)
        } finally {
            recycleCompat(root)
        }

        val warning = GravBoxProtocol.detectSensitiveContext(
            foregroundPackage = fgPkg,
            uiTexts = collectedTexts,
            hasPasswordField = hasPassword,
        )
        return UiDumpResult(
            ok = true,
            foregroundApp = fgPkg,
            nodes = resultNodes,
            sensitiveWarning = warning,
        )
    }

    suspend fun performTap(x: Float, y: Float, durationMs: Long = 80L): Boolean {
        if (x < 0f || y < 0f || x.isNaN() || y.isNaN()) return false
        val safeDuration = durationMs.coerceIn(20L, 1000L)
        val path = Path().apply { moveTo(x, y) }
        val stroke = GestureDescription.StrokeDescription(path, 0L, safeDuration)
        val gesture = GestureDescription.Builder().addStroke(stroke).build()
        return dispatchGestureSuspend(gesture)
    }

    suspend fun performSwipe(
        x1: Float,
        y1: Float,
        x2: Float,
        y2: Float,
        durationMs: Long = 300L,
    ): Boolean {
        if (x1 < 0f || y1 < 0f || x2 < 0f || y2 < 0f) return false
        if (x1.isNaN() || y1.isNaN() || x2.isNaN() || y2.isNaN()) return false
        val safeDuration = durationMs.coerceIn(50L, 5000L)
        val path = Path().apply {
            moveTo(x1, y1)
            lineTo(x2, y2)
        }
        val stroke = GestureDescription.StrokeDescription(path, 0L, safeDuration)
        val gesture = GestureDescription.Builder().addStroke(stroke).build()
        return dispatchGestureSuspend(gesture)
    }

    private suspend fun dispatchGestureSuspend(gesture: GestureDescription): Boolean {
        return withTimeoutOrNull(5_000L) {
            withContext(Dispatchers.Main) {
                suspendCancellableCoroutine { cont ->
                    val dispatched = dispatchGesture(
                        gesture,
                        object : GestureResultCallback() {
                            override fun onCompleted(gestureDescription: GestureDescription?) {
                                if (cont.isActive) cont.resume(true)
                            }

                            override fun onCancelled(gestureDescription: GestureDescription?) {
                                if (cont.isActive) cont.resume(false)
                            }
                        },
                        null,
                    )
                    if (!dispatched && cont.isActive) {
                        cont.resume(false)
                    }
                }
            }
        } ?: false
    }

    /**
     * Chinese/Unicode-safe text input:
     * 1) Primary: ACTION_SET_TEXT on focused (or first editable) AccessibilityNodeInfo.
     * 2) Fallback: ClipboardManager + ACTION_PASTE (for WebViews / custom input controls).
     */
    suspend fun performTypeText(text: String, pressEnter: Boolean = false): TypeTextResult {
        return withContext(Dispatchers.Main) {
            val root = rootInActiveWindow
                ?: return@withContext TypeTextResult(ok = false, error = "no_active_window_root")
            val target = findInputTarget(root)
            if (target == null) {
                recycleCompat(root)
                return@withContext TypeTextResult(ok = false, error = "no_editable_input_focused")
            }

            try {
                // Ensure the node is focused before typing/pasting
                if (!target.isFocused) {
                    target.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
                }

                val setTextArgs = Bundle().apply {
                    putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text)
                }
                var usedMethod = "action_set_text"
                var success = target.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, setTextArgs)

                if (!success) {
                    // Fallback: ClipboardManager + ACTION_PASTE (supports Chinese & emoji reliably)
                    val cm = getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
                    if (cm != null) {
                        cm.setPrimaryClip(ClipData.newPlainText("gravbox_input", text))
                        success = target.performAction(AccessibilityNodeInfo.ACTION_PASTE)
                        usedMethod = "clipboard_paste"
                    }
                }

                if (success && pressEnter && Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                    target.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.id)
                }

                if (success) {
                    TypeTextResult(ok = true, method = usedMethod)
                } else {
                    TypeTextResult(ok = false, error = "input_action_rejected_by_target")
                }
            } finally {
                if (target !== root) {
                    recycleCompat(target)
                }
                recycleCompat(root)
            }
        }
    }

    fun performKeyAction(rawKey: String): Pair<Boolean, String> {
        val key = rawKey.trim().lowercase(Locale.US)
        val ok = when (key) {
            "back", "esc", "escape" -> performGlobalAction(GLOBAL_ACTION_BACK)
            "home" -> performGlobalAction(GLOBAL_ACTION_HOME)
            "recents", "recent", "overview", "app_switch", "appswitch" -> performGlobalAction(GLOBAL_ACTION_RECENTS)
            "notifications", "notification_shade" -> performGlobalAction(GLOBAL_ACTION_NOTIFICATIONS)
            "quick_settings" -> performGlobalAction(GLOBAL_ACTION_QUICK_SETTINGS)
            "power" -> performGlobalAction(GLOBAL_ACTION_POWER_DIALOG)
            "lock" -> {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                    performGlobalAction(GLOBAL_ACTION_LOCK_SCREEN)
                } else {
                    return false to "lock_action_requires_android_9"
                }
            }
            "enter", "return" -> {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                    val root = rootInActiveWindow ?: return false to "no_active_window_root"
                    val target = findInputTarget(root)
                    val entered = try {
                        target?.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.id)
                            ?: false
                    } finally {
                        if (target != null && target !== root) recycleCompat(target)
                        recycleCompat(root)
                    }
                    entered
                } else {
                    return false to "ime_enter_requires_android_11"
                }
            }
            else -> return false to "unsupported_key:$key"
        }
        return if (ok) (true to key) else (false to "global_action_failed:$key")
    }

    suspend fun captureScreenshot(withGrid: Boolean = false): ScreenshotResultData {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) {
            return ScreenshotResultData(
                ok = false,
                code = 501,
                error = "screenshot_requires_android_11_api_30",
            )
        }
        return captureScreenshotApi30(withGrid)
    }

    private sealed class RawScreenshotOutcome {
        data class Ok(val bitmap: Bitmap) : RawScreenshotOutcome()
        data class Err(val reason: String) : RawScreenshotOutcome()
    }

    @RequiresApi(Build.VERSION_CODES.R)
    private suspend fun captureScreenshotApi30(withGrid: Boolean): ScreenshotResultData {
        val (fgPkg, sensitiveWarning) = inspectSensitiveScreen()

        val captureOutcome = withTimeoutOrNull(10_000L) {
            suspendCancellableCoroutine<RawScreenshotOutcome> { cont ->
                takeScreenshot(
                    Display.DEFAULT_DISPLAY,
                    mainExecutor,
                    object : TakeScreenshotCallback {
                        override fun onSuccess(screenshotResult: ScreenshotResult) {
                            val hwBuffer = screenshotResult.hardwareBuffer
                            val colorSpace = screenshotResult.colorSpace
                            var hwBitmap: Bitmap? = null
                            try {
                                hwBitmap = Bitmap.wrapHardwareBuffer(hwBuffer, colorSpace)
                                val soft = hwBitmap?.copy(Bitmap.Config.ARGB_8888, withGrid)
                                if (soft != null) {
                                    if (cont.isActive) cont.resume(RawScreenshotOutcome.Ok(soft))
                                } else {
                                    if (cont.isActive) {
                                        cont.resume(RawScreenshotOutcome.Err("bitmap_wrap_failed"))
                                    }
                                }
                            } catch (t: Throwable) {
                                if (cont.isActive) {
                                    cont.resume(RawScreenshotOutcome.Err(t.message ?: "screenshot_error"))
                                }
                            } finally {
                                hwBitmap?.recycle()
                                hwBuffer.close()
                            }
                        }

                        override fun onFailure(errorCode: Int) {
                            val reason = when (errorCode) {
                                ERROR_TAKE_SCREENSHOT_INTERNAL_ERROR -> "screenshot_internal_error"
                                ERROR_TAKE_SCREENSHOT_NO_ACCESSIBILITY_ACCESS -> "screenshot_no_accessibility_access"
                                ERROR_TAKE_SCREENSHOT_INTERVAL_TIME_SHORT -> "screenshot_rate_limited"
                                ERROR_TAKE_SCREENSHOT_INVALID_DISPLAY -> "screenshot_invalid_display"
                                else -> "screenshot_failed_code_$errorCode"
                            }
                            if (cont.isActive) {
                                cont.resume(RawScreenshotOutcome.Err(reason))
                            }
                        }
                    },
                )
            }
        } ?: return ScreenshotResultData(
            ok = false,
            code = 500,
            error = "screenshot_timeout",
        )

        val bitmap = when (captureOutcome) {
            is RawScreenshotOutcome.Ok -> captureOutcome.bitmap
            is RawScreenshotOutcome.Err -> {
                return ScreenshotResultData(
                    ok = false,
                    code = 500,
                    error = captureOutcome.reason,
                )
            }
        }

        return withContext(Dispatchers.Default) {
            try {
                if (withGrid) {
                    drawCoordinateGrid(bitmap, step = 100)
                }
                val width = bitmap.width
                val height = bitmap.height
                val out = ByteArrayOutputStream()
                bitmap.compress(Bitmap.CompressFormat.PNG, 100, out)
                val b64 = Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP)
                ScreenshotResultData(
                    ok = true,
                    code = 200,
                    imageB64 = b64,
                    width = width,
                    height = height,
                    foregroundApp = fgPkg,
                    sensitiveWarning = sensitiveWarning,
                )
            } finally {
                bitmap.recycle()
            }
        }
    }

    private fun drawCoordinateGrid(bitmap: Bitmap, step: Int = 100) {
        val canvas = Canvas(bitmap)
        val linePaint = Paint().apply {
            color = Color.argb(120, 0, 230, 180)
            strokeWidth = 1.5f
            style = Paint.Style.STROKE
        }
        val textBgPaint = Paint().apply {
            color = Color.argb(170, 0, 0, 0)
            style = Paint.Style.FILL
        }
        val textPaint = Paint().apply {
            color = Color.rgb(0, 255, 200)
            textSize = 22f
            isAntiAlias = true
        }
        val w = bitmap.width
        val h = bitmap.height
        var x = step
        while (x < w) {
            canvas.drawLine(x.toFloat(), 0f, x.toFloat(), h.toFloat(), linePaint)
            val label = x.toString()
            canvas.drawRect(x.toFloat() + 2f, 4f, x.toFloat() + 56f, 30f, textBgPaint)
            canvas.drawText(label, x.toFloat() + 4f, 24f, textPaint)
            x += step
        }
        var y = step
        while (y < h) {
            canvas.drawLine(0f, y.toFloat(), w.toFloat(), y.toFloat(), linePaint)
            val label = y.toString()
            canvas.drawRect(4f, y.toFloat() + 2f, 64f, y.toFloat() + 28f, textBgPaint)
            canvas.drawText(label, 6f, y.toFloat() + 22f, textPaint)
            y += step
        }
    }

    private fun findInputTarget(root: AccessibilityNodeInfo): AccessibilityNodeInfo? {
        root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)?.let { return it }

        var fallbackEditable: AccessibilityNodeInfo? = null
        fun search(node: AccessibilityNodeInfo, depth: Int): AccessibilityNodeInfo? {
            if (depth > MAX_TREE_DEPTH) return null
            if (node.isEditable && node.isFocused) return node
            if (node.isEditable && fallbackEditable == null && node.isVisibleToUser) {
                fallbackEditable = node
            }
            for (i in 0 until node.childCount) {
                val child = node.getChild(i) ?: continue
                val found = search(child, depth + 1)
                if (found != null) {
                    if (found !== child && child !== fallbackEditable) {
                        recycleCompat(child)
                    }
                    return found
                }
                if (child !== fallbackEditable) {
                    recycleCompat(child)
                }
            }
            return null
        }

        val focusedEditable = search(root, 0)
        val capturedFallback = fallbackEditable
        if (focusedEditable != null) {
            if (capturedFallback != null && capturedFallback !== focusedEditable && capturedFallback !== root) {
                recycleCompat(capturedFallback)
            }
            return focusedEditable
        }
        return capturedFallback
    }

    private fun recycleCompat(node: AccessibilityNodeInfo) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) {
            @Suppress("DEPRECATION")
            runCatching { node.recycle() }
        }
    }

    companion object {
        private const val MAX_TREE_DEPTH = 24

        @Volatile
        var instance: GravBoxAccessibilityService? = null
            private set

        private val _isConnected = MutableStateFlow(false)
        val isConnectedFlow: StateFlow<Boolean> = _isConnected.asStateFlow()

        private val _foregroundPackage = MutableStateFlow("")
        val foregroundPackageFlow: StateFlow<String> = _foregroundPackage.asStateFlow()
    }
}
