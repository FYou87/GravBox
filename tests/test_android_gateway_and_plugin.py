import asyncio
import base64
import builtins
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock
import urllib.error
import urllib.request

try:
    import pwd
except ImportError:
    pwd = None  # type: ignore[assignment]

IS_POSIX = os.name == "posix" and pwd is not None

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "tools"))


def _ensure_lark_stub_if_missing() -> None:
    """Allow running tests on dev hosts without lark-oapi installed while using real SDK when present."""
    try:
        import lark_oapi  # noqa: F401
        return
    except ModuleNotFoundError:
        pass

    lark_mod = types.ModuleType("lark_oapi")
    lark_mod.JSON = types.SimpleNamespace(marshal=lambda x: json.dumps(x))
    lark_mod.LogLevel = types.SimpleNamespace(WARNING="WARNING", INFO="INFO")

    class _DummyBuilder:
        def __getattr__(self, _name):
            return lambda *a, **kw: self

        def build(self):
            return self

    class _DummyReq:
        @classmethod
        def builder(cls):
            return _DummyBuilder()

    lark_mod.Client = _DummyReq
    lark_mod.EventDispatcherHandler = _DummyReq
    lark_mod.ws = types.SimpleNamespace(Client=lambda *a, **kw: types.SimpleNamespace(start=lambda: None))

    api_mod = types.ModuleType("lark_oapi.api")
    contact_mod = types.ModuleType("lark_oapi.api.contact")
    contact_v3 = types.ModuleType("lark_oapi.api.contact.v3")
    contact_v3.GetUserRequest = _DummyReq

    im_mod = types.ModuleType("lark_oapi.api.im")
    im_v1 = types.ModuleType("lark_oapi.api.im.v1")
    for cls_name in (
        "CreateChatMembersRequest",
        "CreateChatMembersRequestBody",
        "CreateFileRequest",
        "CreateFileRequestBody",
        "CreateImageRequest",
        "CreateImageRequestBody",
        "CreateMessageRequest",
        "CreateMessageRequestBody",
        "CreateMessageReactionRequest",
        "CreateMessageReactionRequestBody",
        "DeleteMessageReactionRequest",
        "Emoji",
        "GetChatMembersRequest",
        "GetChatRequest",
        "GetMessageRequest",
        "GetMessageResourceRequest",
        "ListChatRequest",
        "ListMessageRequest",
        "P2ImMessageReceiveV1",
        "ReplyMessageRequest",
        "ReplyMessageRequestBody",
    ):
        setattr(im_v1, cls_name, _DummyReq)

    sys.modules["lark_oapi"] = lark_mod
    sys.modules["lark_oapi.api"] = api_mod
    sys.modules["lark_oapi.api.contact"] = contact_mod
    sys.modules["lark_oapi.api.contact.v3"] = contact_v3
    sys.modules["lark_oapi.api.im"] = im_mod
    sys.modules["lark_oapi.api.im.v1"] = im_v1


_ensure_lark_stub_if_missing()

from gravbox import app, commands, feishu_io, state, workspace  # noqa: E402
from gravbox.android_driver import LocalAndroidDriver, parse_uiautomator_xml  # noqa: E402
from gravbox.android_gateway import AndroidGateway, call_gateway_rpc  # noqa: E402
from gravbox.android_protocol import (  # noqa: E402
    ACTION_PERMISSION_MAP,
    DEFAULT_PERMISSIONS,
    PAIR_MAX_FAILURES,
    check_action_allowed,
    detect_sensitive_context,
    format_ui_tree,
    generate_pair_code,
    hash_token,
    normalize_pair_code,
    overlay_coordinate_grid,
    verify_token,
)
from gravbox.plugins import plugin_manager  # noqa: E402
import android_ctl  # noqa: E402


def _make_sample_png(width: int = 240, height: int = 320) -> bytes:
    """Create a minimal valid PNG image (uses Pillow if available, else raw 1x1 PNG)."""
    try:
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (width, height), (24, 48, 96)).save(buf, format="PNG")
        return buf.getvalue()
    except ImportError:
        # Minimal valid 1x1 PNG
        return base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )


class AndroidProtocolTests(unittest.TestCase):
    def test_pair_code_generation_and_normalization(self) -> None:
        code = generate_pair_code()
        self.assertRegex(code, r"^GB-[23456789ABCDEFGHJKLMNPQRSTUVWXYZ]{4}-[23456789ABCDEFGHJKLMNPQRSTUVWXYZ]{4}$")
        self.assertEqual(normalize_pair_code(code), code)
        self.assertEqual(normalize_pair_code(code.lower().replace("-", " ")), code)
        self.assertEqual(normalize_pair_code(code[3:].lower()), code)
        self.assertEqual(normalize_pair_code("gb ab23 cd45"), "GB-AB23-CD45")
        self.assertEqual(normalize_pair_code("AB23CD45"), "GB-AB23-CD45")
        self.assertEqual(normalize_pair_code("GB-SHORT"), "")
        self.assertEqual(normalize_pair_code("bad!code"), "")
        self.assertEqual(normalize_pair_code(""), "")

    def test_token_hash_and_constant_time_verify(self) -> None:
        tok = "a" * 64
        digest = hash_token(tok)
        self.assertEqual(len(digest), 64)
        self.assertNotEqual(digest, tok)
        self.assertTrue(verify_token(tok, digest))
        self.assertTrue(verify_token(tok, digest.upper()))
        self.assertFalse(verify_token("b" * 64, digest))
        self.assertFalse(verify_token("", digest))
        self.assertFalse(verify_token(tok, "short"))

    def test_action_permission_enforcement(self) -> None:
        self.assertEqual(ACTION_PERMISSION_MAP["status"], None)
        self.assertEqual(ACTION_PERMISSION_MAP["shot"], "screen")
        self.assertEqual(ACTION_PERMISSION_MAP["sms"], "sms")
        self.assertFalse(DEFAULT_PERMISSIONS["sms"])
        self.assertFalse(DEFAULT_PERMISSIONS["camera"])
        self.assertFalse(DEFAULT_PERMISSIONS["location"])

        ok, code, err = check_action_allowed("tap", permissions=DEFAULT_PERMISSIONS, paused=True)
        self.assertFalse(ok)
        self.assertEqual(code, 403)
        self.assertEqual(err, "paused_by_device")

        ok, code, err = check_action_allowed("sms", permissions=DEFAULT_PERMISSIONS, paused=False)
        self.assertFalse(ok)
        self.assertEqual(code, 403)
        self.assertEqual(err, "permission_disabled_on_device:sms")

        all_off = {k: False for k in DEFAULT_PERMISSIONS}
        ok, code, err = check_action_allowed("status", permissions=all_off, paused=False)
        self.assertTrue(ok)
        self.assertEqual(code, 200)
        self.assertEqual(err, "")

    def test_sensitive_context_detection_and_ui_formatting(self) -> None:
        self.assertEqual(detect_sensitive_context("com.example.weather/.MainActivity"), "")
        self.assertNotEqual(detect_sensitive_context("com.eg.android.AlipayGphone/.PayActivity"), "")
        self.assertNotEqual(detect_sensitive_context("请输入支付密码"), "")
        self.assertNotEqual(detect_sensitive_context("Please solve the CAPTCHA below"), "")

        nodes = [
            {
                "text": "提交",
                "desc": "",
                "resource_id": "com.demo:id/submit",
                "class": "android.widget.Button",
                "clickable": True,
                "editable": False,
                "password": False,
                "bounds": [100, 200, 300, 280],
                "cx": 200,
                "cy": 240,
            },
            {
                "text": "",
                "desc": "登录密码输入框",
                "resource_id": "com.demo:id/pwd",
                "class": "android.widget.EditText",
                "clickable": True,
                "editable": True,
                "password": True,
                "bounds": [100, 300, 900, 400],
                "cx": 500,
                "cy": 350,
            },
        ]
        warn = detect_sensitive_context("com.demo/.LoginActivity", nodes)
        self.assertIn("password_field", warn)

        formatted = format_ui_tree(nodes, max_items=1)
        self.assertIn("(200,240)", formatted)
        self.assertIn("提交", formatted)
        self.assertIn("其余 1 个节点已省略", formatted)

    def test_overlay_grid_and_pillow_fallback(self) -> None:
        png = _make_sample_png()
        gridded = overlay_coordinate_grid(png, step=100)
        self.assertTrue(gridded.startswith(b"\x89PNG\r\n\x1a\n"))

        real_import = builtins.__import__

        def _block_pil(name, *args, **kwargs):
            if name == "PIL" or name.startswith("PIL."):
                raise ImportError("mocked missing PIL")
            return real_import(name, *args, **kwargs)

        with mock.patch.object(builtins, "__import__", side_effect=_block_pil):
            fallback = overlay_coordinate_grid(png, step=100)
        self.assertEqual(fallback, png)


class AndroidGatewayIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gravbox_agw_ut_")
        self.root = Path(self.tmp.name)
        self.data_dir = self.root / "android_data"
        self.shot_dir = self.root / "shots"
        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "GRAVBOX_ANDROID_SHOT_DIR": str(self.shot_dir),
                "GRAVBOX_ANDROID_DATA_DIR": str(self.data_dir),
            },
            clear=False,
        )
        self._env_patch.start()
        self.gw = AndroidGateway()
        self.gw.start({"host": "127.0.0.1", "port": 0, "rpc_port": 0, "data_dir": str(self.data_dir)})
        self._rpc_env_patch = mock.patch.dict(
            os.environ,
            {
                "GRAVBOX_ANDROID_RPC_PORT": str(self.gw.rpc_port),
                "GRAVBOX_ANDROID_DATA_DIR": str(self.data_dir),
            },
            clear=False,
        )
        self._rpc_env_patch.start()

    def tearDown(self) -> None:
        self.gw.stop()
        self._rpc_env_patch.stop()
        self._env_patch.stop()
        self.tmp.cleanup()

    def test_rpc_requires_secret_and_pair_code_expiry_and_lockout(self) -> None:
        import websockets

        self.assertTrue(self.gw.rpc_secret_file.is_file())
        if IS_POSIX:
            self.assertEqual(self.gw.rpc_secret_file.stat().st_mode & 0o777, 0o600)

        # Missing/wrong RPC header MUST be rejected with HTTP 403
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.gw.rpc_port}/rpc/status",
            headers={"X-GravBox-RPC-Token": "wrong_token"},
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx_err:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(ctx_err.exception.code, 403)

        # Create an already-expired pair code and confirm rejection
        exp_info = self.gw.create_pair_code("ExpiredPhone")
        exp_norm = normalize_pair_code(exp_info["pair_code"])
        with self.gw._lock:
            self.gw._pair_codes[exp_norm]["expires_at"] = time.time() - 5.0

        # Create a second valid code to confirm 5 failures lock IP and burn active codes
        good_info = self.gw.create_pair_code("VictimPhone")
        ws_url = f"ws://127.0.0.1:{self.gw.ws_port}/ws"

        async def _run_failures() -> list[dict]:
            results: list[dict] = []
            async with websockets.connect(ws_url) as ws:
                # 1st attempt: expired code
                await ws.send(json.dumps({"type": "pair", "pair_code": exp_info["pair_code"], "device_name": "X"}))
                results.append(json.loads(await ws.recv()))
                # 2nd..5th attempts: wrong codes
                for idx in range(PAIR_MAX_FAILURES - 1):
                    await ws.send(
                        json.dumps({"type": "pair", "pair_code": f"GB-ZZZZ-ZZZ{idx}", "device_name": "X"})
                    )
                    results.append(json.loads(await ws.recv()))
                # 6th attempt: even valid code must be rate_limited!
                await ws.send(json.dumps({"type": "pair", "pair_code": good_info["pair_code"], "device_name": "X"}))
                results.append(json.loads(await ws.recv()))
            return results

        res_list = asyncio.run(_run_failures())
        self.assertFalse(res_list[0]["ok"])
        self.assertEqual(res_list[0]["error"], "invalid_or_expired_code")
        # 5th failed attempt hits PAIR_MAX_FAILURES -> rate_limited, and 6th attempt also rate_limited
        self.assertEqual(res_list[-2]["error"], "rate_limited")
        self.assertEqual(res_list[-1]["error"], "rate_limited")
        # Active code should also be burned after 5 failures
        with self.gw._lock:
            self.assertNotIn(normalize_pair_code(good_info["pair_code"]), self.gw._pair_codes)

    def test_live_websocket_pair_auth_exec_shot_permissions_and_revoke(self) -> None:
        import websockets

        pair_resp = call_gateway_rpc("/rpc/pair", payload={"label": "PixelLab"}, timeout=5.0)
        self.assertTrue(pair_resp["ok"])
        pair_code = pair_resp["pair_code"]
        ws_url = f"ws://127.0.0.1:{self.gw.ws_port}/ws"
        sample_png = _make_sample_png(220, 320)
        sample_b64 = base64.b64encode(sample_png).decode("ascii")

        # Step 1: Pair via live WebSocket using lowercase spaced code
        async def _do_pair() -> tuple[dict, dict]:
            async with websockets.connect(ws_url) as ws:
                await ws.send(
                    json.dumps(
                        {
                            "type": "pair",
                            "pair_code": pair_code.lower().replace("-", " "),
                            "device_name": "Pixel-Test",
                            "platform": "android-apk",
                            "app_version": "1.0.0",
                            "permissions": dict(DEFAULT_PERMISSIONS),
                        }
                    )
                )
                first = json.loads(await ws.recv())
                # Re-using the burned pair code MUST fail
                await ws.send(
                    json.dumps(
                        {
                            "type": "pair",
                            "pair_code": pair_code,
                            "device_name": "ReplayPhone",
                            "platform": "android-apk",
                        }
                    )
                )
                replay = json.loads(await ws.recv())
                return first, replay

        paired, replay = asyncio.run(_do_pair())
        self.assertTrue(paired["ok"])
        self.assertEqual(paired["type"], "paired")
        self.assertRegex(paired["device_id"], r"^dev_[0-9a-f]{8}$")
        self.assertEqual(len(paired["device_token"]), 64)
        self.assertEqual(paired["label"], "PixelLab")
        self.assertFalse(replay["ok"])
        self.assertEqual(replay["error"], "invalid_or_expired_code")

        dev_id = paired["device_id"]
        dev_token = paired["device_token"]

        # Verify ONLY SHA-256 hash is persisted on disk — NEVER raw token!
        raw_devices_txt = self.gw.devices_file.read_text(encoding="utf-8")
        self.assertNotIn(dev_token, raw_devices_txt)
        self.assertIn(hash_token(dev_token), raw_devices_txt)
        if IS_POSIX:
            self.assertEqual(self.gw.devices_file.stat().st_mode & 0o777, 0o600)

        # Verify wrong token fails auth
        async def _bad_auth() -> dict:
            async with websockets.connect(ws_url) as ws:
                await ws.send(
                    json.dumps(
                        {
                            "type": "auth",
                            "device_id": dev_id,
                            "device_token": "0" * 64,
                        }
                    )
                )
                return json.loads(await ws.recv())

        bad_auth_resp = asyncio.run(_bad_auth())
        self.assertFalse(bad_auth_resp["ok"])
        self.assertEqual(bad_auth_resp["error"], "unauthorized")

        # Step 2: Reconnect with valid auth, send status_update, serve commands in background loop
        device_state = {
            "paused": False,
            "permissions": dict(DEFAULT_PERMISSIONS),
            "authed": False,
            "pong_ts": None,
            "received_actions": [],
            "disconnected": False,
        }

        async def _full_session() -> dict:
            results: dict = {}
            async with websockets.connect(ws_url, max_size=16 * 1024 * 1024) as ws:
                await ws.send(
                    json.dumps(
                        {
                            "type": "auth",
                            "device_id": dev_id,
                            "device_token": dev_token,
                            "device_name": "Pixel-Test",
                            "platform": "android-apk",
                            "permissions": device_state["permissions"],
                            "battery": 85,
                            "paused": False,
                        }
                    )
                )
                auth_msg = json.loads(await ws.recv())
                results["auth"] = auth_msg
                device_state["authed"] = bool(auth_msg.get("ok"))

                await ws.send(
                    json.dumps(
                        {
                            "type": "status_update",
                            "permissions": device_state["permissions"],
                            "paused": False,
                            "battery": 88,
                            "charging": True,
                            "screen_size": [1080, 2400],
                            "foreground_app": "com.example.launcher/.Home",
                        }
                    )
                )
                pong_msg = json.loads(await ws.recv())
                results["pong"] = pong_msg
                device_state["pong_ts"] = pong_msg.get("ts")

                async def _device_loop() -> None:
                    try:
                        async for raw in ws:
                            msg = json.loads(raw)
                            if msg.get("type") != "cmd":
                                continue
                            req_id = msg["req_id"]
                            act = msg["action"]
                            params = msg.get("params") or {}
                            device_state["received_actions"].append(act)

                            allowed, code, err = check_action_allowed(
                                act, permissions=device_state["permissions"], paused=device_state["paused"]
                            )
                            if not allowed:
                                await ws.send(
                                    json.dumps(
                                        {
                                            "type": "cmd_result",
                                            "req_id": req_id,
                                            "ok": False,
                                            "code": code,
                                            "error": err,
                                        }
                                    )
                                )
                                continue

                            if act == "status":
                                resp = {
                                    "type": "cmd_result",
                                    "req_id": req_id,
                                    "ok": True,
                                    "data": {"battery": 88, "charging": True, "screen_size": [1080, 2400]},
                                    "sensitive_warning": "",
                                }
                            elif act == "shot":
                                resp = {
                                    "type": "cmd_result",
                                    "req_id": req_id,
                                    "ok": True,
                                    "data": {"foreground_app": "com.example.launcher/.Home"},
                                    "image_b64": sample_b64,
                                    "image_mime": "image/png",
                                    "sensitive_warning": "",
                                }
                            elif act == "ui":
                                resp = {
                                    "type": "cmd_result",
                                    "req_id": req_id,
                                    "ok": True,
                                    "data": {
                                        "foreground_app": "com.demo/.PayActivity",
                                        "nodes": [
                                            {
                                                "text": "支付密码",
                                                "password": True,
                                                "clickable": True,
                                                "bounds": [100, 500, 900, 600],
                                                "cx": 500,
                                                "cy": 550,
                                            }
                                        ],
                                    },
                                    "sensitive_warning": "",
                                }
                            elif act == "tap":
                                resp = {
                                    "type": "cmd_result",
                                    "req_id": req_id,
                                    "ok": True,
                                    "data": {"x": params.get("x"), "y": params.get("y")},
                                    "sensitive_warning": "",
                                }
                            else:
                                resp = {"type": "cmd_result", "req_id": req_id, "ok": False, "code": 501, "error": "unimpl"}
                            await ws.send(json.dumps(resp))
                    except Exception:
                        device_state["disconnected"] = True

                loop_task = asyncio.create_task(_device_loop())

                # Dispatch commands from thread executor (simulating sync RPC/plugin callers)
                def _run_sync_calls() -> dict:
                    out: dict = {}
                    out["devices"] = call_gateway_rpc("/rpc/devices", method="GET")
                    out["status"] = self.gw.dispatch_command("status", {})
                    out["shot"] = self.gw.dispatch_command("shot", {"grid": True})
                    out["ui"] = call_gateway_rpc("/rpc/exec", payload={"action": "ui", "params": {}})
                    out["tap"] = self.gw.dispatch_command("tap", {"x": 540, "y": 1200})
                    out["ctl_shot"] = android_ctl.run_cli(["--mode", "remote", "shot", "--grid"])

                    # Permission disabled on device (`sms` is False by default)
                    out["sms_denied"] = self.gw.dispatch_command("sms", {"limit": 5})

                    # Device emergency stop (`paused = True`)
                    device_state["paused"] = True
                    out["paused_denied"] = self.gw.dispatch_command("tap", {"x": 10, "y": 20})
                    device_state["paused"] = False

                    # Revoke device while connected
                    out["revoke"] = call_gateway_rpc("/rpc/revoke", payload={"device_id": dev_id})
                    return out

                results["calls"] = await asyncio.to_thread(_run_sync_calls)
                try:
                    await asyncio.wait_for(loop_task, timeout=3.0)
                except asyncio.TimeoutError:
                    loop_task.cancel()
            return results

        sess = asyncio.run(_full_session())
        self.assertTrue(sess["auth"]["ok"])
        self.assertEqual(sess["pong"]["type"], "pong")
        self.assertIsInstance(sess["pong"]["ts"], int)

        calls = sess["calls"]
        devs = calls["devices"]["devices"]
        self.assertEqual(len(devs), 1)
        self.assertTrue(devs[0]["online"])
        self.assertEqual(devs[0]["battery"], 88)
        self.assertEqual(devs[0]["screen_size"], [1080, 2400])
        self.assertNotIn("token_hash", devs[0])

        self.assertTrue(calls["status"]["ok"])
        self.assertTrue(calls["shot"]["ok"])
        saved_shot = Path(calls["shot"]["image_path"])
        self.assertTrue(saved_shot.is_file())
        self.assertTrue(saved_shot.resolve().is_relative_to(self.shot_dir.resolve()))
        self.assertIn("[[IMAGE:", calls["ctl_shot"])

        # Server-side defense-in-depth detects sensitive password UI node even when client left warning empty
        self.assertTrue(calls["ui"]["ok"])
        self.assertIn("password_field", calls["ui"]["sensitive_warning"])

        self.assertTrue(calls["tap"]["ok"])
        self.assertEqual(calls["tap"]["data"], {"x": 540, "y": 1200})

        self.assertFalse(calls["sms_denied"]["ok"])
        self.assertEqual(calls["sms_denied"]["code"], 403)
        self.assertEqual(calls["sms_denied"]["error"], "permission_disabled_on_device:sms")

        self.assertFalse(calls["paused_denied"]["ok"])
        self.assertEqual(calls["paused_denied"]["code"], 403)
        self.assertEqual(calls["paused_denied"]["error"], "paused_by_device")

        self.assertTrue(calls["revoke"]["ok"])

        # Step 3: Reconnect after revocation MUST be rejected with error="revoked"
        async def _revoked_auth() -> dict:
            async with websockets.connect(ws_url) as ws:
                await ws.send(
                    json.dumps(
                        {
                            "type": "auth",
                            "device_id": dev_id,
                            "device_token": dev_token,
                        }
                    )
                )
                return json.loads(await ws.recv())

        rev_resp = asyncio.run(_revoked_auth())
        self.assertFalse(rev_resp["ok"])
        self.assertEqual(rev_resp["error"], "revoked")


class LocalAndroidDriverTests(unittest.TestCase):
    def test_permissions_and_emergency_stop_enforced_before_subprocess(self) -> None:
        drv = LocalAndroidDriver(adb_serial="127.0.0.1:5555", adb_bin="/usr/bin/adb")
        with mock.patch.object(subprocess, "run") as m_run:
            r_pause = drv.execute("tap", {"x": 100, "y": 200}, permissions=DEFAULT_PERMISSIONS, paused=True)
            self.assertFalse(r_pause["ok"])
            self.assertEqual(r_pause["code"], 403)
            self.assertEqual(r_pause["error"], "paused_by_device")

            r_sms = drv.execute("sms", {"limit": 5}, permissions=DEFAULT_PERMISSIONS, paused=False)
            self.assertFalse(r_sms["ok"])
            self.assertEqual(r_sms["code"], 403)
            self.assertEqual(r_sms["error"], "permission_disabled_on_device:sms")

            r_screen = drv.execute("shot", {}, permissions={**DEFAULT_PERMISSIONS, "screen": False}, paused=False)
            self.assertFalse(r_screen["ok"])
            self.assertEqual(r_screen["code"], 403)
            self.assertEqual(r_screen["error"], "permission_disabled_on_device:screen")
            m_run.assert_not_called()

    def test_uiautomator_xml_parsing_and_sensitive_warning(self) -> None:
        sample_xml = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
        <hierarchy rotation="0">
          <node index="0" text="确认" resource-id="com.example:id/btn_ok" class="android.widget.Button"
                package="com.example.shop" content-desc="" checkable="false" clickable="true"
                password="false" scrollable="false" bounds="[100,200][300,300]" />
          <node index="1" text="" resource-id="com.example:id/et_pwd" class="android.widget.EditText"
                package="com.example.shop" content-desc="输入密码" checkable="false" clickable="true"
                password="true" scrollable="false" bounds="[100,400][900,500]" />
        </hierarchy>"""
        nodes = parse_uiautomator_xml(sample_xml)
        self.assertEqual(len(nodes), 2)
        self.assertEqual((nodes[0]["cx"], nodes[0]["cy"]), (200, 250))
        self.assertTrue(nodes[0]["clickable"])
        self.assertTrue(nodes[1]["password"])
        self.assertTrue(nodes[1]["editable"])
        self.assertEqual((nodes[1]["cx"], nodes[1]["cy"]), (500, 450))

        drv = LocalAndroidDriver(adb_serial="127.0.0.1:5555", adb_bin="/usr/bin/adb")

        def fake_run(cmd, **kwargs):
            if "uiautomator" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout=sample_xml, stderr="")
            if "dumpsys" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout="mCurrentFocus=Window{a com.example.shop/.Checkout}", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with mock.patch.object(subprocess, "run", side_effect=fake_run):
            res = drv.execute("ui", {})
        self.assertTrue(res["ok"])
        self.assertEqual(res["data"]["count"], 2)
        self.assertIn("password_field", res["sensitive_warning"])

    def test_chinese_type_uses_clipboard_paste_and_ascii_uses_input_text(self) -> None:
        drv = LocalAndroidDriver(adb_serial="127.0.0.1:5555", adb_bin="/usr/bin/adb")
        calls: list[tuple[list[str], str | None]] = []

        def fake_run(cmd, **kwargs):
            calls.append((list(cmd), kwargs.get("input")))
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        def fake_which(name: str):
            if name == "termux-clipboard-set":
                return "/data/data/com.termux/files/usr/bin/termux-clipboard-set"
            return None

        with mock.patch.object(subprocess, "run", side_effect=fake_run), mock.patch("shutil.which", side_effect=fake_which):
            r_cn = drv.execute("type", {"text": "你好，世界", "enter": True})
            r_en = drv.execute("type", {"text": "hello world", "enter": False})

        self.assertTrue(r_cn["ok"])
        self.assertEqual(r_cn["data"]["method"], "termux_clipboard_paste")
        # First call: termux-clipboard-set with UTF-8 stdin; second: keyevent 279 (PASTE); third: keyevent 66 (ENTER)
        self.assertEqual(calls[0][0], ["/data/data/com.termux/files/usr/bin/termux-clipboard-set"])
        self.assertEqual(calls[0][1], "你好，世界")
        self.assertEqual(calls[1][0][-3:], ["input", "keyevent", "279"])
        self.assertEqual(calls[2][0][-3:], ["input", "keyevent", "66"])

        self.assertTrue(r_en["ok"])
        self.assertEqual(r_en["data"]["method"], "adb_input_text")
        self.assertEqual(calls[3][0][-3:], ["input", "text", "hello%sworld"])

    def test_shot_and_open_safety(self) -> None:
        drv = LocalAndroidDriver(adb_serial="127.0.0.1:5555", adb_bin="/usr/bin/adb")
        sample_png = _make_sample_png(200, 200)

        def fake_run(cmd, **kwargs):
            if "screencap" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout=sample_png, stderr=b"")
            if "dumpsys" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout="mCurrentFocus=Window{1 com.demo/.Main}", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with mock.patch.object(subprocess, "run", side_effect=fake_run):
            res = drv.execute("shot", {"grid": True})
        self.assertTrue(res["ok"])
        self.assertTrue(res["data"]["grid"])
        self.assertTrue(base64.b64decode(res["image_b64"]).startswith(b"\x89PNG\r\n\x1a\n"))

        for bad in ("javascript:alert(1)", "file:///etc/passwd", "data:text/html,hi", "com.evil;rm -rf /"):
            bad_res = drv.execute("open", {"target": bad})
            self.assertFalse(bad_res["ok"])
            self.assertEqual(bad_res["code"], 400)


class AndroidControlPluginRBACTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gravbox_and_pl_ut_")
        root = Path(self.tmp.name)
        self.base_dir = root / "base"
        self.spaces_dir = root / "spaces"
        self.plugins_dir = self.base_dir / "plugins"
        self.plugins_dir.mkdir(parents=True)
        (self.base_dir / "media" / "inbox").mkdir(parents=True)
        (self.base_dir / "config.json").write_text(
            json.dumps(
                {
                    "app_id": "cli_test",
                    "app_secret": "sec_test",
                    "backend": "agy",
                    "owner_open_ids": ["ou_owner_111111"],
                }
            ),
            encoding="utf-8",
        )
        src_pl = (REPO_ROOT / "plugins" / "android.example.py").read_text(encoding="utf-8")
        (self.plugins_dir / "android.py").write_text(src_pl, encoding="utf-8")

        self.orig_attrs = {
            "BASE_DIR": state.BASE_DIR,
            "SPACES_DIR": state.SPACES_DIR,
            "USERS_SPACES_DIR": state.USERS_SPACES_DIR,
            "GROUPS_SPACES_DIR": state.GROUPS_SPACES_DIR,
            "CONFIG_PATH": state.CONFIG_PATH,
            "SESSIONS_PATH": state.SESSIONS_PATH,
            "ACL_PATH": state.ACL_PATH,
            "cfg": state.cfg,
            "bot_open_id": state.bot_open_id,
            "bot_name": state.bot_name,
            "contact_api_disabled": state.contact_api_disabled,
            "api_client": state.api_client,
            "guest_uid_gid": state.guest_uid_gid,
        }
        state.BASE_DIR = self.base_dir
        state.SPACES_DIR = self.spaces_dir
        state.USERS_SPACES_DIR = self.spaces_dir / "users"
        state.GROUPS_SPACES_DIR = self.spaces_dir / "groups"
        state.CONFIG_PATH = self.base_dir / "config.json"
        state.SESSIONS_PATH = self.base_dir / "sessions.json"
        state.ACL_PATH = self.base_dir / "users_acl.json"
        state.cfg = state.load_config()
        state.bot_open_id = "ou_bot_000000"
        state.bot_name = "GravBoxBot"
        state.contact_api_disabled = True
        state.api_client = None
        plugin_manager.reset()

        self._posix_patches: list = []
        if not IS_POSIX:
            state.guest_uid_gid = (988, 988)
            p_chown = mock.patch.object(os, "chown", create=True)
            p_chown.start()
            self._posix_patches.append(p_chown)

    def tearDown(self) -> None:
        plugin_manager.reset()
        for p in self._posix_patches:
            p.stop()
        for k, v in self.orig_attrs.items():
            setattr(state, k, v)
        self.tmp.cleanup()

    def test_phone_plugin_strictly_owner_only_and_zero_leakage(self) -> None:
        _, ctx_owner = workspace.build_request_context("oc_owner_p2p", "p2p", "ou_owner_111111")
        _, ctx_guest = workspace.build_request_context("oc_p2p_guest", "p2p", "ou_guest_222222")
        _, ctx_owner_group = workspace.build_request_context("oc_grp_111111", "group", "ou_owner_111111")
        assert ctx_owner and ctx_guest and ctx_owner_group

        tool_calls: list[tuple[str, list[str]]] = []

        def fake_tool(script_name, args=None, timeout=45):
            tool_calls.append((script_name, list(args or [])))
            return f"TOOL_OK:{script_name}:{args}"

        with mock.patch.object(state, "run_tool_script", side_effect=fake_tool):
            h1, r1, _ = commands.handle_builtin_command(ctx_owner, "/phone status")
            h2, _, _ = commands.handle_builtin_command(ctx_owner, "/phone pair My Work Phone")
            h3, _, _ = commands.handle_builtin_command(ctx_owner, "/phone shot grid --device dev_1234abcd")
            h4, _, _ = commands.handle_builtin_command(ctx_owner, "/phone tap 500 900")
            h5, _, _ = commands.handle_builtin_command(ctx_owner, "/phone type 你好 世界 --enter")
            h6, _, _ = commands.handle_builtin_command(ctx_owner, "/phone revoke dev_1234abcd")
            self.assertTrue(all((h1, h2, h3, h4, h5, h6)))
            self.assertIn("TOOL_OK:android_ctl.py", r1)
            self.assertEqual(tool_calls[0], ("android_ctl.py", ["status"]))
            self.assertEqual(tool_calls[1], ("android_ctl.py", ["pair", "My Work Phone"]))
            self.assertEqual(tool_calls[2], ("android_ctl.py", ["shot", "--grid", "--device", "dev_1234abcd"]))
            self.assertEqual(tool_calls[3], ("android_ctl.py", ["tap", "500", "900"]))
            self.assertEqual(tool_calls[4], ("android_ctl.py", ["type", "你好 世界", "--enter"]))
            self.assertEqual(tool_calls[5], ("android_ctl.py", ["revoke", "dev_1234abcd"]))

            # Owner /help displays /phone
            _, owner_help, _ = commands.handle_builtin_command(ctx_owner, "/help")
            self.assertIn("/phone", owner_help)

            # Guest p2p and Owner-in-Group MUST be rejected and NEVER see /phone
            before_count = len(tool_calls)
            for ctx in (ctx_guest, ctx_owner_group):
                for cmd_str in ("/phone status", "/phone pair", "/phone shot", "/phone tap 10 20", "/phone sms"):
                    hb, rb, _ = commands.handle_builtin_command(ctx, cmd_str)
                    self.assertTrue(hb)
                    self.assertIn("未知指令", rb)
                _, help_txt, _ = commands.handle_builtin_command(ctx, "/help")
                self.assertNotIn("/phone", help_txt)
            self.assertEqual(len(tool_calls), before_count)

        # Verify plugin metadata (scope="owner", agent_instructions with safety rules)
        loaded = plugin_manager._plugins
        android_pl = next(p for p in loaded if p.name == "android")
        self.assertEqual(android_pl.scope, "owner")
        self.assertIn("android_ctl.py", getattr(android_pl, "agent_instructions", ""))
        self.assertIn("支付", getattr(android_pl, "agent_instructions", ""))

        # Verify prompt hint injected ONLY for Owner p2p (never duplicated, never leaked to Guest/Group!)
        seen_prompts: list[str] = []

        def fake_run_agent(prompt, conv_id, req_ctx, *args, **kwargs):
            seen_prompts.append(prompt)
            return True, "ok", "cid_1"

        with mock.patch.object(app, "run_agent", side_effect=fake_run_agent), mock.patch.object(feishu_io, "send_reply"):
            app._process_message_locked(ctx_owner, "om_o", "帮我看下手机通知")
            app._process_message_locked(ctx_guest, "om_g", "帮我看下手机通知")
            app._process_message_locked(ctx_owner_group, "om_gr", "帮我看下手机通知")

        self.assertIn("android_ctl.py", seen_prompts[0])
        # Verify no duplicate injection of android_ctl.py hint
        self.assertEqual(seen_prompts[0].count("tools/android_ctl.py"), 1)
        self.assertNotIn("android_ctl.py", seen_prompts[1])
        self.assertNotIn("android_ctl.py", seen_prompts[2])
        self.assertNotIn("Android 手机操控能力", seen_prompts[1])
        self.assertNotIn("Android 手机操控能力", seen_prompts[2])


if __name__ == "__main__":
    unittest.main(verbosity=2)
