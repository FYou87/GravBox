# GravBox Mobile (Native Android APK — Mode A Peripheral Node)

`GravBox Mobile` (`com.gravbox.mobile`) is a native Kotlin + Jetpack Compose Android peripheral node app for **GravBox Mode A** — allowing your paired GravBox server to inspect UI trees, take screenshots, perform touch gestures, input Chinese/Unicode text, and read opt-in notifications **without requiring Termux or ADB**, using official Android system APIs:

- **`AccessibilityService`** (`GravBoxAccessibilityService`): UI tree dump (`rootInActiveWindow`), `tap` / `swipe` (`dispatchGesture`), Chinese-safe text input (`ACTION_SET_TEXT` with `ClipboardManager` + `ACTION_PASTE` fallback), global navigation (`BACK` / `HOME` / `RECENTS`), screenshots via `takeScreenshot(Display.DEFAULT_DISPLAY, ...)` on Android 11+ (API 30+; returns clean `501` on Android 8–10), and automatic sensitive-screen warnings (`isPassword`, banking/payment apps, Chinese & English payment/2FA/CAPTCHA keywords).
- **`NotificationListenerService`** (`GravBoxNotificationService`): in-memory ring buffer of up to 50 recent notifications, readable only when `permissions.notify == true` and not paused.
- **Foreground Service** (`GravBoxNodeService`): persistent status notification with one-tap **Quick Pause / Resume**, OkHttp WebSocket client with exponential backoff reconnect, battery/charging telemetry, strict on-device **Emergency Stop** (`403 paused_by_device`) and granular permission gates (`403 permission_disabled_on_device:<perm>`), plus a 500-entry local audit log ring buffer (`AuditStore`).

---

## 1. Download Prebuilt APK from GitHub Actions

Every push to `mobile-app/` (or manual **Run workflow**) runs [`.github/workflows/build-android-apk.yml`](../.github/workflows/build-android-apk.yml):

1. Open your GitHub repository -> **Actions** -> **Build Android APK**.
2. Select the latest green workflow run.
3. Under **Artifacts**, download **`gravbox-mobile-debug-apk`** and unzip `app-debug.apk`.
4. Transfer `app-debug.apk` to your Android device (Android 8.0 / API 26 or newer; Android 11+ / API 30+ recommended for screenshots) and install it.

---

## 2. Build Locally

Requirements:
- **JDK 17** (Temurin 17 recommended)
- **Android SDK** with **Platform 35** (`compileSdk 35`) and **Build-Tools 35**
- **Gradle 8.10.2** (or Android Studio Ladybug / newer)

```bash
cd mobile-app

# Run JVM unit tests (protocol, command gate, sensitive detection, audit serialization)
gradle :app:testDebugUnitTest

# Build debug APK
gradle :app:assembleDebug
```

Output APK path:
`mobile-app/app/build/outputs/apk/debug/app-debug.apk`

---

## 3. Enable Android Permissions on Your Phone

1. Open **GravBox Mobile** -> **Dashboard**.
2. Tap **Open Settings** next to **Accessibility Service** and enable **GravBox Control Bridge**.
3. Tap **Open Settings** next to **Notification Listener** and enable **GravBox Notification Bridge** (optional; needed only for `/phone notify`).
4. On Android 13+, tap **Grant** for **Status Notification Permission** so the persistent Quick Pause notification stays visible.

> **Android 13–15 Sideload Note ("Restricted Settings")**:
> If Android grays out the Accessibility or Notification Listener toggle for a sideloaded APK:
> 1. Open **Settings** tab in GravBox Mobile -> tap **Open App Info Settings**.
> 2. Tap the top-right overflow menu (`⋮`) -> **Allow restricted settings** (verify PIN/biometrics).
> 3. Return to Accessibility / Notification Listener settings and toggle it on.

---

## 4. Pair with Your GravBox Gateway (`/phone pair`)

1. Ensure your GravBox server has `android_gateway` enabled (and exposed via TLS `wss://your-domain/ws` through a reverse proxy, or over WireGuard/Tailscale, or `ws://127.0.0.1:8766/ws` for local testing).
2. In your **Owner Feishu DM**, send:
   ```text
   /phone pair MyPhone
   ```
   GravBox generates a single-use 5-minute pair code (`GB-XXXX-XXXX`).
3. In **GravBox Mobile -> Dashboard**:
   - Enter the **Gateway WebSocket URL** (e.g. `wss://your-gateway.example/ws`).
   - Enter the **Pair Code** (`GB-XXXX-XXXX`).
   - Enter a **Device Name** and tap **Pair & Connect**.
4. Once paired, the app stores only your private `device_token` in non-backed-up local preferences (never logged or displayed in plaintext) and maintains an auto-reconnecting WebSocket connection.

---

## 5. Safety & Granular Permissions

- **Emergency Stop**: Tap the red **EMERGENCY STOP** button on the Dashboard (or **Quick Pause** right from the Android notification shade) to immediately reject ALL remote commands with `403 paused_by_device`.
- **Granular Capabilities (`Permissions` tab)**:
  - `screen` (ON by default): `shot`, `ui`
  - `input` (ON by default): `tap`, `swipe`, `type`, `key`, `open`, `clip_set`
  - `notify` (ON by default): `notify`, `clip_get`
  - `sms` (**OFF by default**, high sensitivity): `sms` (also requires Android runtime `READ_SMS` permission)
  - `camera` (**OFF by default**): returns graceful `501` in background service
  - `location` (**OFF by default**): `location` (also requires Android runtime location permission)
- **Live Audit Log (`Audit Log` tab)**: Inspect every command, block decision, latency, and sensitive-screen warning locally on-device.
- **Revocation**: Run `/phone revoke <device_id>` from Feishu at any time to permanently revoke the phone's token on the gateway.

---

## License

MIT License — see [`LICENSE`](../LICENSE).
