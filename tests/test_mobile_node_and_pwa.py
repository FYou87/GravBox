import asyncio
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import threading
import time
import unittest
from urllib import error as urllib_error
from urllib import request as urllib_request

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gravbox import mobile_node  # noqa: E402


class _FakeDriver:
    """Deterministic local driver stub recording every dispatched call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def execute(self, action: str, params=None, permissions=None, paused: bool = False) -> dict:
        p = dict(params or {})
        self.calls.append((action, p))
        if action == "status":
            return {"ok": True, "data": {"battery": 88, "screen_size": [1080, 2400]}}
        if action == "shot":
            return {
                "ok": True,
                "data": {"width": 1080, "height": 2400},
                "image_b64": "iVBORw0KGgo=",
                "image_mime": "image/png",
                "sensitive_warning": "",
            }
        if action == "tap":
            return {"ok": True, "data": {"tapped": [p.get("x"), p.get("y")]}}
        if action == "sms":
            return {"ok": True, "data": {"messages": [{"body": "demo"}]}}
        return {"ok": True, "data": {"action": action, "params": p}}


class _MockGatewayServer:
    """In-process loopback WebSocket server mimicking gravbox.android_gateway."""

    def __init__(self, *, pair_code: str = "GB-1234-5678", revoke_auth: bool = False) -> None:
        self.expected_pair_code = pair_code
        self.revoke_auth = revoke_auth
        self.issued_device_id = "dev_a1b2c3d4"
        self.issued_token = "0123456789abcdef" * 4  # 64 hex chars
        self.received_pair_msgs: list[dict] = []
        self.received_auth_msgs: list[dict] = []
        self.received_status_updates: list[dict] = []
        self.cmd_results: dict[str, dict] = {}
        self.authed_event = threading.Event()
        self.status_update_event = threading.Event()
        self._cmd_waiters: dict[str, threading.Event] = {}
        self._active_ws = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._server = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self.port: int = 0
        self.start_error: Exception | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=5.0):
            raise RuntimeError("Mock WS gateway failed to start in time")
        if self.start_error is not None:
            raise self.start_error

    @property
    def ws_url(self) -> str:
        return f"ws://127.0.0.1:{self.port}/ws"

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._serve_forever())
        except Exception as exc:
            self.start_error = exc
            self._ready.set()
        finally:
            loop.close()

    async def _serve_forever(self) -> None:
        import websockets

        # Compatible with both websockets v12/13 (ws, path) and v14+ (ws)
        async def handler(ws, path: str = "") -> None:
            try:
                raw_first = await asyncio.wait_for(ws.recv(), timeout=5.0)
                if isinstance(raw_first, bytes):
                    raw_first = raw_first.decode("utf-8", errors="replace")
                msg = json.loads(raw_first)
            except Exception:
                return

            mtype = msg.get("type")
            if mtype == "pair":
                self.received_pair_msgs.append(msg)
                if msg.get("pair_code") == self.expected_pair_code:
                    await ws.send(
                        json.dumps(
                            {
                                "type": "paired",
                                "ok": True,
                                "device_id": self.issued_device_id,
                                "device_token": self.issued_token,
                                "label": msg.get("device_name") or "TestPhone",
                            }
                        )
                    )
                else:
                    await ws.send(
                        json.dumps(
                            {
                                "type": "paired",
                                "ok": False,
                                "error": "invalid_or_expired_code",
                            }
                        )
                    )
                return

            if mtype == "auth":
                self.received_auth_msgs.append(msg)
                if self.revoke_auth:
                    await ws.send(json.dumps({"type": "authed", "ok": False, "error": "revoked"}))
                    return
                if msg.get("device_id") == self.issued_device_id and msg.get("device_token") == self.issued_token:
                    self._active_ws = ws
                    await ws.send(
                        json.dumps({"type": "authed", "ok": True, "device_id": self.issued_device_id})
                    )
                    self.authed_event.set()
                    try:
                        async for raw in ws:
                            if isinstance(raw, bytes):
                                raw = raw.decode("utf-8", errors="replace")
                            item = json.loads(raw)
                            itype = item.get("type")
                            if itype == "status_update":
                                self.received_status_updates.append(item)
                                self.status_update_event.set()
                                await ws.send(json.dumps({"type": "pong", "ts": int(time.time())}))
                            elif itype == "cmd_result":
                                rid = str(item.get("req_id") or "")
                                self.cmd_results[rid] = item
                                ev = self._cmd_waiters.get(rid)
                                if ev is not None:
                                    ev.set()
                    finally:
                        if self._active_ws is ws:
                            self._active_ws = None
                else:
                    await ws.send(json.dumps({"type": "authed", "ok": False, "error": "unauthorized"}))

        self._stop_future = asyncio.get_running_loop().create_future()
        async with websockets.serve(handler, "127.0.0.1", 0) as server:
            self._server = server
            sock = next(iter(server.sockets))
            self.port = sock.getsockname()[1]
            self._ready.set()
            await self._stop_future

    def send_cmd(self, req_id: str, action: str, params: dict | None = None, timeout: float = 5.0) -> dict:
        if self._loop is None or self._active_ws is None:
            raise RuntimeError("No active authenticated WS connection")
        ev = threading.Event()
        self._cmd_waiters[req_id] = ev
        payload = json.dumps(
            {"type": "cmd", "req_id": req_id, "action": action, "params": params or {}}
        )
        fut = asyncio.run_coroutine_threadsafe(self._active_ws.send(payload), self._loop)
        fut.result(timeout=timeout)
        if not ev.wait(timeout=timeout):
            raise TimeoutError(f"Timed out waiting for cmd_result {req_id}")
        return self.cmd_results[req_id]

    def stop(self) -> None:
        if self._loop is not None and not self._loop.is_closed():
            def _cancel() -> None:
                if hasattr(self, "_stop_future") and not self._stop_future.done():
                    self._stop_future.set_result(None)

            try:
                self._loop.call_soon_threadsafe(_cancel)
            except RuntimeError:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)


class MobileNodeAndPWATests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gravbox_mobile_ut_")
        root = Path(self.tmp.name)
        self.data_dir = root / "node_data"
        self.base_dir = root / "base_dir"
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.driver = _FakeDriver()

        # Bind to loopback ephemeral port (0)
        self.httpd = mobile_node.create_server(
            host="127.0.0.1",
            port=0,
            data_dir=self.data_dir,
            base_dir=self.base_dir,
            driver=self.driver,
            heartbeat_interval=15.0,
            auto_connect=False,
        )
        self.port = self.httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.http_thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        self.http_thread.start()

    def tearDown(self) -> None:
        self.httpd.node.shutdown()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.http_thread.join(timeout=3.0)
        self.tmp.cleanup()

    def _http_get(self, path: str) -> tuple[int, dict[str, str], bytes]:
        req = urllib_request.Request(self.base_url + path, method="GET")
        try:
            with urllib_request.urlopen(req, timeout=5.0) as resp:
                return resp.status, dict(resp.headers.items()), resp.read()
        except urllib_error.HTTPError as exc:
            return exc.code, dict(exc.headers.items()), exc.read()

    def _http_post_json(
        self, path: str, payload: dict, extra_headers: dict[str, str] | None = None
    ) -> tuple[int, dict, str]:
        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if extra_headers:
            headers.update(extra_headers)
        req = urllib_request.Request(self.base_url + path, data=body, headers=headers, method="POST")
        try:
            with urllib_request.urlopen(req, timeout=10.0) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw), raw
        except urllib_error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = {"raw": raw}
            return exc.code, parsed, raw

    def test_pwa_assets_self_contained_and_served(self) -> None:
        # 1. index.html
        code, headers, body = self._http_get("/")
        self.assertEqual(code, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        html = body.decode("utf-8")
        self.assertIn("viewport-fit=cover", html)
        self.assertIn("一键急停", html)
        self.assertIn("仪表盘", html)
        self.assertIn("权限控制", html)
        self.assertIn("操作审计", html)
        self.assertIn("本机服务端", html)
        self.assertIn("默认关闭", html)
        # Ensure zero external CDN script/style links
        self.assertNotIn("https://cdn", html)
        self.assertNotIn("https://unpkg", html)
        self.assertNotIn("https://fonts.googleapis", html)
        self.assertNotIn('<script src="http', html)
        self.assertNotIn('<link rel="stylesheet" href="http', html)

        # 2. manifest.json
        code, headers, body = self._http_get("/manifest.json")
        self.assertEqual(code, 200)
        self.assertIn("manifest+json", headers.get("Content-Type", ""))
        manifest = json.loads(body.decode("utf-8"))
        self.assertEqual(manifest.get("display"), "standalone")
        self.assertEqual(manifest.get("start_url"), "/")
        self.assertTrue(manifest.get("icons"))

        # 3. sw.js
        code, headers, body = self._http_get("/sw.js")
        self.assertEqual(code, 200)
        self.assertIn("javascript", headers.get("Content-Type", ""))
        sw_src = body.decode("utf-8")
        self.assertIn("/api/", sw_src)
        self.assertIn("self.addEventListener", sw_src)

    def test_state_redacts_secrets_and_origin_csrf_guard(self) -> None:
        # Seed a real device_token and config.json app_secret on disk
        secret_token = "deadbeef" * 8
        secret_app = "feishu_super_secret_value_xyz"
        with self.httpd.node._lock:
            self.httpd.node._state["device_id"] = "dev_99887766"
            self.httpd.node._state["device_token"] = secret_token
            self.httpd.node._persist_state_locked()
        (self.base_dir / "config.json").write_text(
            json.dumps({"app_id": "cli_demo123", "app_secret": secret_app, "backend": "agy"}),
            encoding="utf-8",
        )

        code, _, raw = self._http_get("/api/state")
        self.assertEqual(code, 200)
        text = raw.decode("utf-8")
        data = json.loads(text)
        self.assertTrue(data["has_token"])
        self.assertTrue(data["has_app_secret"])
        self.assertTrue(data["paired"])
        self.assertNotIn("device_token", data)
        self.assertNotIn("app_secret", data)
        self.assertNotIn(secret_token, text)
        self.assertNotIn(secret_app, text)

        # Cross-origin POST from external website must be rejected
        status_403, err_body, _ = self._http_post_json(
            "/api/pause", {"paused": True}, extra_headers={"Origin": "https://evil.example"}
        )
        self.assertEqual(status_403, 403)
        self.assertEqual(err_body.get("error"), "forbidden_origin")

    def test_pause_permissions_mode_persist_to_disk(self) -> None:
        # Pause -> True
        code, res, _ = self._http_post_json("/api/pause", {"paused": True})
        self.assertEqual(code, 200)
        self.assertTrue(res["paused"])

        # Update permissions (enable sms, disable input)
        code, res, _ = self._http_post_json("/api/permissions", {"sms": True, "input": False})
        self.assertEqual(code, 200)
        self.assertTrue(res["permissions"]["sms"])
        self.assertFalse(res["permissions"]["input"])
        self.assertTrue(res["permissions"]["screen"])

        # Mode switch -> dual
        code, res, _ = self._http_post_json("/api/mode", {"mode": "dual"})
        self.assertEqual(code, 200)
        self.assertEqual(res["mode"], "dual")

        # Verify persisted mobile_node.json
        state_file = self.data_dir / "mobile_node.json"
        self.assertTrue(state_file.is_file())
        saved = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertTrue(saved["paused"])
        self.assertTrue(saved["permissions"]["sms"])
        self.assertFalse(saved["permissions"]["input"])
        self.assertEqual(saved["mode"], "dual")
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(state_file.stat().st_mode), 0o600)

        # Reload into fresh MobileNode to prove persistence across restarts
        reloaded = mobile_node.MobileNode(
            data_dir=self.data_dir, base_dir=self.base_dir, driver=self.driver, auto_connect=False
        )
        try:
            pub = reloaded.get_public_state()
            self.assertTrue(pub["paused"])
            self.assertTrue(pub["permissions"]["sms"])
            self.assertFalse(pub["permissions"]["input"])
            self.assertEqual(pub["mode"], "dual")
        finally:
            reloaded.shutdown()

    def test_command_gate_enforces_pause_permissions_and_audit_log(self) -> None:
        node = self.httpd.node

        # Default permissions: screen/input/notify=True, sms/camera/location=False
        # 1. sms blocked BEFORE calling driver
        res_sms = node.handle_command({"type": "cmd", "req_id": "req_001", "action": "sms", "params": {"limit": 5}})
        self.assertEqual(res_sms["type"], "cmd_result")
        self.assertEqual(res_sms["req_id"], "req_001")
        self.assertFalse(res_sms["ok"])
        self.assertEqual(res_sms["code"], 403)
        self.assertEqual(res_sms["error"], "permission_disabled_on_device:sms")
        self.assertEqual(len(self.driver.calls), 0)

        # 2. allowed tap dispatches to driver
        res_tap = node.handle_command({"type": "cmd", "req_id": "req_002", "action": "tap", "params": {"x": 120, "y": 340}})
        self.assertTrue(res_tap["ok"])
        self.assertEqual(res_tap["data"], {"tapped": [120, 340]})
        self.assertEqual(len(self.driver.calls), 1)

        # 3. shot passes through image_b64 & image_mime
        res_shot = node.handle_command({"type": "cmd", "req_id": "req_003", "action": "shot", "params": {}})
        self.assertTrue(res_shot["ok"])
        self.assertEqual(res_shot["image_b64"], "iVBORw0KGgo=")
        self.assertEqual(res_shot["image_mime"], "image/png")

        # 4. unknown action -> 501
        res_unk = node.handle_command({"type": "cmd", "req_id": "req_004", "action": "self_destruct", "params": {}})
        self.assertFalse(res_unk["ok"])
        self.assertEqual(res_unk["code"], 501)

        # 5. Pause device -> ALL commands return 403 paused_by_device without invoking driver
        calls_before = len(self.driver.calls)
        node.set_paused(True)
        res_paused = node.handle_command({"type": "cmd", "req_id": "req_005", "action": "tap", "params": {"x": 1, "y": 2}})
        self.assertFalse(res_paused["ok"])
        self.assertEqual(res_paused["code"], 403)
        self.assertEqual(res_paused["error"], "paused_by_device")
        self.assertEqual(len(self.driver.calls), calls_before)

        # 6. Verify audit_log.jsonl on disk & GET /api/audit
        audit_file = self.data_dir / "audit_log.jsonl"
        self.assertTrue(audit_file.is_file())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(audit_file.stat().st_mode), 0o600)

        code, _, raw = self._http_get("/api/audit?limit=50")
        self.assertEqual(code, 200)
        audit_data = json.loads(raw.decode("utf-8"))
        entries = audit_data["entries"]
        actions_seen = [e["action"] for e in entries]
        self.assertIn("sms", actions_seen)
        self.assertIn("tap", actions_seen)
        self.assertIn("shot", actions_seen)
        self.assertIn("pause", actions_seen)
        # Newest entry should be the paused tap block
        self.assertEqual(entries[0]["action"], "tap")
        self.assertTrue(entries[0]["blocked"])
        self.assertEqual(entries[0]["error"], "paused_by_device")

        # 7. Clear audit via POST /api/audit/clear
        code, cleared, _ = self._http_post_json("/api/audit/clear", {})
        self.assertEqual(code, 200)
        self.assertEqual(cleared["total"], 0)
        code, _, raw = self._http_get("/api/audit")
        self.assertEqual(json.loads(raw.decode("utf-8"))["entries"], [])

    def test_audit_log_ring_cap_500(self) -> None:
        audit = mobile_node.AuditLog(self.data_dir / "cap_test.jsonl", cap=500)
        for idx in range(525):
            audit.record(action="tap", params={"i": idx}, status="ok", duration_ms=1)
        self.assertEqual(audit.total(), 500)
        lines = [ln for ln in (self.data_dir / "cap_test.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(lines), 500)
        self.assertIn("i=524", audit.recent(limit=1)[0]["params"])

    def test_live_ws_pair_auth_dispatch_and_status_push(self) -> None:
        gw = _MockGatewayServer(pair_code="GB-ABCD-9876")
        gw.start()
        try:
            # 1. Invalid pair code rejected
            code, bad_res, _ = self._http_post_json(
                "/api/pair",
                {
                    "server_ws_url": gw.ws_url,
                    "pair_code": "GB-0000-0000",
                    "device_name": "Pixel-Test",
                },
            )
            self.assertEqual(code, 403)
            self.assertFalse(bad_res["ok"])
            self.assertEqual(bad_res["error"], "invalid_or_expired_code")

            # 2. Valid pair code succeeds, saves token (never returned in HTTP), connects via auth
            code, ok_res, raw_text = self._http_post_json(
                "/api/pair",
                {
                    "server_ws_url": gw.ws_url,
                    "pair_code": "abcd9876",  # tests canonical GB-ABCD-9876 formatting
                    "device_name": "Pixel-Test",
                },
            )
            self.assertEqual(code, 200, raw_text)
            self.assertTrue(ok_res["ok"])
            self.assertEqual(ok_res["device_id"], gw.issued_device_id)
            self.assertTrue(ok_res["has_token"])
            self.assertNotIn(gw.issued_token, raw_text)

            # Verify protocol payload sent during pairing
            last_pair = gw.received_pair_msgs[-1]
            self.assertEqual(last_pair["type"], "pair")
            self.assertEqual(last_pair["pair_code"], "GB-ABCD-9876")
            self.assertEqual(last_pair["platform"], "termux-node")
            self.assertEqual(last_pair["app_version"], "1.0.0")
            self.assertIn("permissions", last_pair)

            # Wait for automatic persistent reconnect + auth handshake
            self.assertTrue(gw.authed_event.wait(timeout=5.0), "Node did not authenticate over WS")
            auth_msg = gw.received_auth_msgs[-1]
            self.assertEqual(auth_msg["type"], "auth")
            self.assertEqual(auth_msg["device_id"], gw.issued_device_id)
            self.assertEqual(auth_msg["device_token"], gw.issued_token)
            self.assertEqual(auth_msg["platform"], "termux-node")

            # Wait briefly for state to flip to connected
            deadline = time.monotonic() + 3.0
            state_data = {}
            while time.monotonic() < deadline:
                _, _, raw_st = self._http_get("/api/state")
                state_data = json.loads(raw_st.decode("utf-8"))
                if state_data.get("connection_status") == "connected":
                    break
                time.sleep(0.05)
            self.assertEqual(state_data.get("connection_status"), "connected")
            self.assertNotIn(gw.issued_token, json.dumps(state_data))

            # 3. Live WS command dispatch: status (ok), tap (ok), sms (403 blocked)
            res_status = gw.send_cmd("req_live_1", "status", {})
            self.assertTrue(res_status["ok"])
            self.assertEqual(res_status["data"]["battery"], 88)

            res_tap = gw.send_cmd("req_live_2", "tap", {"x": 500, "y": 900})
            self.assertTrue(res_tap["ok"])
            self.assertEqual(res_tap["data"]["tapped"], [500, 900])

            res_sms = gw.send_cmd("req_live_3", "sms", {"limit": 3})
            self.assertFalse(res_sms["ok"])
            self.assertEqual(res_sms["code"], 403)
            self.assertEqual(res_sms["error"], "permission_disabled_on_device:sms")

            # 4. Emergency stop immediately pushes status_update and blocks live commands
            gw.status_update_event.clear()
            code, _, _ = self._http_post_json("/api/pause", {"paused": True})
            self.assertEqual(code, 200)
            self.assertTrue(gw.status_update_event.wait(timeout=4.0), "status_update not pushed on pause")
            self.assertTrue(gw.received_status_updates[-1]["paused"])

            res_blocked = gw.send_cmd("req_live_4", "tap", {"x": 10, "y": 20})
            self.assertFalse(res_blocked["ok"])
            self.assertEqual(res_blocked["code"], 403)
            self.assertEqual(res_blocked["error"], "paused_by_device")

            # 5. Resume + enable sms immediately pushes status_update and allows sms
            gw.status_update_event.clear()
            self._http_post_json("/api/pause", {"paused": False})
            self.assertTrue(gw.status_update_event.wait(timeout=4.0))

            gw.status_update_event.clear()
            self._http_post_json("/api/permissions", {"sms": True})
            self.assertTrue(gw.status_update_event.wait(timeout=4.0))
            self.assertTrue(gw.received_status_updates[-1]["permissions"]["sms"])

            res_sms_ok = gw.send_cmd("req_live_5", "sms", {"limit": 3})
            self.assertTrue(res_sms_ok["ok"])

            # 6. Unpair clears token and disconnects
            code, unpair_res, _ = self._http_post_json("/api/unpair", {})
            self.assertEqual(code, 200)
            self.assertFalse(unpair_res["state"]["paired"])
            self.assertFalse(unpair_res["state"]["has_token"])
        finally:
            self.httpd.node.stop_ws_loop()
            gw.stop()

    def test_revoked_device_sets_revoked_status_and_stops_retrying(self) -> None:
        gw = _MockGatewayServer(pair_code="GB-5555-6666", revoke_auth=True)
        gw.start()
        try:
            code, res, _ = self._http_post_json(
                "/api/pair",
                {"server_ws_url": gw.ws_url, "pair_code": "GB-5555-6666", "device_name": "RevokedPhone"},
            )
            self.assertEqual(code, 200)
            self.assertTrue(res["ok"])

            deadline = time.monotonic() + 4.0
            status = ""
            while time.monotonic() < deadline:
                _, _, raw_st = self._http_get("/api/state")
                status = json.loads(raw_st.decode("utf-8")).get("connection_status", "")
                if status == "revoked":
                    break
                time.sleep(0.05)
            self.assertEqual(status, "revoked")
        finally:
            self.httpd.node.stop_ws_loop()
            gw.stop()

    def test_mode_b_server_config_and_process_lifecycle(self) -> None:
        # Seed existing unrelated key to ensure save_config preserves it
        (self.base_dir / "config.json").write_text(
            json.dumps({"group_plain_text_max_chars": 280, "sandbox_mode": "systemd"}),
            encoding="utf-8",
        )

        # 1. Save config with app_secret -> forces sandbox_mode="local" & redacts secret on response
        code, res, raw_resp = self._http_post_json(
            "/api/server/config",
            {
                "app_id": "cli_test_app_id",
                "app_secret": "super_secret_mode_b_token",
                "backend": "claude",
                "unified_brain": True,
                "android_gateway": {"enabled": True, "port": 8799},
            },
        )
        self.assertEqual(code, 200)
        self.assertNotIn("super_secret_mode_b_token", raw_resp)
        self.assertEqual(res["config"]["sandbox_mode"], "local")
        self.assertEqual(res["config"]["backend"], "claude")
        self.assertTrue(res["config"]["has_app_secret"])
        self.assertTrue(res["config"]["unified_brain"])
        self.assertTrue(res["config"]["android_gateway"]["enabled"])
        self.assertEqual(res["config"]["android_gateway"]["port"], 8799)

        # Verify on disk
        on_disk = json.loads((self.base_dir / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk["sandbox_mode"], "local")
        self.assertEqual(on_disk["app_secret"], "super_secret_mode_b_token")
        self.assertEqual(on_disk["group_plain_text_max_chars"], 280)

        # 2. Update config with empty app_secret -> preserves previous secret on disk
        code, res2, _ = self._http_post_json(
            "/api/server/config",
            {
                "app_id": "cli_test_app_id",
                "app_secret": "",
                "backend": "agy",
                "unified_brain": False,
            },
        )
        self.assertEqual(code, 200)
        self.assertTrue(res2["config"]["has_app_secret"])
        on_disk2 = json.loads((self.base_dir / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk2["app_secret"], "super_secret_mode_b_token")
        self.assertEqual(on_disk2["sandbox_mode"], "local")
        self.assertEqual(on_disk2["backend"], "agy")

        # 3. GET /api/server/config never leaks app_secret
        code, _, raw_get = self._http_get("/api/server/config")
        self.assertEqual(code, 200)
        get_text = raw_get.decode("utf-8")
        self.assertNotIn("super_secret_mode_b_token", get_text)
        get_data = json.loads(get_text)
        self.assertNotIn("app_secret", get_data["config"])
        self.assertTrue(get_data["config"]["has_app_secret"])

        # 4. Mode B bot.py start / logs / stop lifecycle
        (self.base_dir / "bot.py").write_text(
            "import os, sys, time\n"
            "print('MOCK_BOT_BOOT sandbox=' + os.environ.get('GRAVBOX_SANDBOX_MODE', ''), flush=True)\n"
            "for i in range(60):\n"
            "    time.sleep(0.1)\n",
            encoding="utf-8",
        )
        code, start_res, _ = self._http_post_json("/api/server/start", {})
        self.assertEqual(code, 200)
        self.assertTrue(start_res["ok"])
        self.assertTrue(start_res["server"]["running"])
        self.assertIsNotNone(start_res["server"]["pid"])

        # Wait briefly for stdout line to appear in log ring
        deadline = time.monotonic() + 3.0
        logs: list[str] = []
        while time.monotonic() < deadline:
            _, _, raw_logs = self._http_get("/api/server/logs")
            logs = json.loads(raw_logs.decode("utf-8")).get("logs", [])
            if any("MOCK_BOT_BOOT sandbox=local" in ln for ln in logs):
                break
            time.sleep(0.05)
        self.assertTrue(
            any("MOCK_BOT_BOOT sandbox=local" in ln for ln in logs),
            f"Expected startup log line, got: {logs}",
        )

        # Stop subprocess cleanly
        code, stop_res, _ = self._http_post_json("/api/server/stop", {})
        self.assertEqual(code, 200)
        self.assertFalse(stop_res["server"]["running"])

    def test_multi_bot_crud_isolation_secrets_and_logs(self) -> None:
        # Seed primary bot with an owner in config + auto-bound owner in users_acl.json
        code, _, _ = self._http_post_json(
            "/api/server/config",
            {
                "name": "主助手",
                "app_id": "cli_primary_1",
                "app_secret": "primary_secret_abc",
                "backend": "agy",
                "owner_open_ids": ["ou_owner_primary"],
            },
        )
        self.assertEqual(code, 200)
        (self.base_dir / "users_acl.json").write_text(
            json.dumps({"users": {"ou_owner_auto": {"role": "owner", "label": "AutoOwner"}}}),
            encoding="utf-8",
        )

        # Create a second Claude bot with per-bot API Key
        code, created, raw_created = self._http_post_json(
            "/api/bots",
            {
                "name": "Claude 研发",
                "backend": "claude",
                "app_id": "cli_claude_2",
                "app_secret": "claude_feishu_secret_xyz",
                "api_key": "sk-ant-secret-key-999",
                "bot_handle": "claude-dev",
                "owner_open_ids": ["ou_owner_primary"],
            },
        )
        self.assertEqual(code, 200)
        self.assertTrue(created["ok"])
        self.assertNotIn("claude_feishu_secret_xyz", raw_created)
        self.assertNotIn("sk-ant-secret-key-999", raw_created)
        bot2_id = created["bot"]["bot_id"]
        self.assertNotEqual(bot2_id, "default")
        self.assertTrue(created["config"]["has_app_secret"])
        self.assertTrue(created["config"]["has_api_key"])
        self.assertEqual(created["config"]["bot_handle"], "claude-dev")

        # Verify isolated .env written for bot2 only
        bot2_env = self.base_dir / "bots" / bot2_id / ".env"
        self.assertTrue(bot2_env.is_file())
        self.assertIn("ANTHROPIC_API_KEY=sk-ant-secret-key-999", bot2_env.read_text(encoding="utf-8"))

        # GET /api/bots lists both bots + known_owner_open_ids without leaking secrets
        code, _, raw_bots = self._http_get("/api/bots?with_backends=1")
        self.assertEqual(code, 200)
        bots_text = raw_bots.decode("utf-8")
        self.assertNotIn("primary_secret_abc", bots_text)
        self.assertNotIn("claude_feishu_secret_xyz", bots_text)
        self.assertNotIn("sk-ant-secret-key-999", bots_text)
        bots_data = json.loads(bots_text)
        self.assertEqual([b["bot_id"] for b in bots_data["bots"]], ["default", bot2_id])
        self.assertIn("ou_owner_primary", bots_data["known_owner_open_ids"])
        self.assertIn("ou_owner_auto", bots_data["known_owner_open_ids"])

        # Backends probe for bot2 sees its .env API key
        code, _, raw_be = self._http_get(f"/api/backends?bot_id={bot2_id}&refresh=1")
        self.assertEqual(code, 200)
        be_map = {b["id"]: b for b in json.loads(raw_be.decode("utf-8"))["backends"]}
        self.assertTrue(be_map["claude"]["has_api_key"])
        self.assertTrue(be_map["claude"]["auth_ready"])

        # Start both bots independently with a mock bot.py printing its isolated env vars
        (self.base_dir / "bot.py").write_text(
            "import os, time\n"
            "print('BOOT base=' + os.environ.get('GRAVBOX_BASE_DIR', '') "
            "+ ' bus=' + os.environ.get('GRAVBOX_GROUP_BUS_DB', '') "
            "+ ' shared_plug=' + os.environ.get('GRAVBOX_SHARED_PLUGINS_DIR', '') "
            "+ ' has_ant=' + str(bool(os.environ.get('ANTHROPIC_API_KEY'))), flush=True)\n"
            "for _ in range(120):\n"
            "    time.sleep(0.1)\n",
            encoding="utf-8",
        )
        code1, res1, _ = self._http_post_json("/api/bots/start", {"bot_id": "default"})
        code2, res2, _ = self._http_post_json("/api/bots/start", {"bot_id": bot2_id})
        self.assertEqual(code1, 200)
        self.assertEqual(code2, 200)
        self.assertTrue(res1["server"]["running"])
        self.assertTrue(res2["server"]["running"])

        # Verify each bot gets its own log stream and shared group bus DB
        deadline = time.monotonic() + 3.0
        bot2_logs: list[str] = []
        while time.monotonic() < deadline:
            _, _, raw_l2 = self._http_get(f"/api/server/logs?bot_id={bot2_id}")
            bot2_logs = json.loads(raw_l2.decode("utf-8")).get("logs", [])
            if any("BOOT base=" in ln for ln in bot2_logs):
                break
            time.sleep(0.05)
        boot_line = next((ln for ln in bot2_logs if "BOOT base=" in ln), "")
        self.assertIn(bot2_id, boot_line)
        self.assertIn("shared_group_bus.db", boot_line)
        self.assertIn("has_ant=True", boot_line)

        # Updating a running bot sets needs_restart=True, restarting clears it
        code, _, _ = self._http_post_json(
            "/api/bots/update",
            {"bot_id": bot2_id, "unified_brain": True},
        )
        self.assertEqual(code, 200)
        _, _, raw_st = self._http_get("/api/state")
        st_bots = {b["bot_id"]: b for b in json.loads(raw_st.decode("utf-8"))["bots"]}
        self.assertTrue(st_bots[bot2_id]["needs_restart"])

        code, rst, _ = self._http_post_json("/api/bots/restart", {"bot_id": bot2_id})
        self.assertEqual(code, 200)
        self.assertTrue(rst["server"]["running"])
        self.assertFalse(rst["server"]["needs_restart"])

        # Path traversal & default deletion must be rejected
        code_bad, _, _ = self._http_post_json("/api/bots/delete", {"bot_id": "default"})
        self.assertEqual(code_bad, 400)
        code_trav, _, _ = self._http_post_json("/api/bots", {"bot_id": "../evil", "backend": "agy"})
        self.assertEqual(code_trav, 400)

        # Delete bot2 cleanly stops and removes it
        code_del, del_res, _ = self._http_post_json("/api/bots/delete", {"bot_id": bot2_id})
        self.assertEqual(code_del, 200)
        self.assertEqual([b["bot_id"] for b in del_res["bots"]], ["default"])
        self.assertFalse((self.base_dir / "bots" / bot2_id).exists())

        # Clean up default bot
        self._http_post_json("/api/bots/stop", {"bot_id": "default"})

    def test_plugin_catalog_per_bot_toggle_and_redacted_settings(self) -> None:
        # Prepare a built-in template plugin and a custom installed plugin
        plug_dir = self.base_dir / "plugins"
        plug_dir.mkdir(parents=True, exist_ok=True)
        (plug_dir / "sysinfo.example.py").write_text(
            "from gravbox.plugins import GravBoxPlugin\n"
            "class SysInfoPlugin(GravBoxPlugin):\n"
            "    name = 'sysinfo'\n"
            "    version = '1.0.0'\n"
            "    description = 'Host health check'\n"
            "    scope = 'owner'\n"
            "    commands = {'/ping', '/sysinfo'}\n"
            "    agent_instructions = 'Use /sysinfo for diagnostics'\n",
            encoding="utf-8",
        )
        (plug_dir / "custom_note.py").write_text(
            "from gravbox.plugins import GravBoxPlugin\n"
            "class CustomNotePlugin(GravBoxPlugin):\n"
            "    name = 'custom_note'\n"
            "    version = '0.2.0'\n"
            "    description = 'Public note tool'\n"
            "    scope = 'all'\n"
            "    commands = {'/note'}\n",
            encoding="utf-8",
        )

        # Seed default bot and a second bot
        self._http_post_json(
            "/api/server/config",
            {"app_id": "cli_p1", "app_secret": "sec_p1", "backend": "agy"},
        )
        _, c2, _ = self._http_post_json(
            "/api/bots",
            {"name": "Bot Two", "app_id": "cli_p2", "app_secret": "sec_p2", "backend": "codex"},
        )
        bot2_id = c2["bot"]["bot_id"]

        # Initially: sysinfo is uninstalled template (enabled=False), custom_note is installed (enabled=True)
        code, _, raw_p1 = self._http_get("/api/plugins?bot_id=default")
        self.assertEqual(code, 200)
        p1_map = {p["id"]: p for p in json.loads(raw_p1.decode("utf-8"))["plugins"]}
        self.assertFalse(p1_map["sysinfo"]["installed"])
        self.assertFalse(p1_map["sysinfo"]["enabled"])
        self.assertEqual(p1_map["sysinfo"]["commands"], ["/ping", "/sysinfo"])
        self.assertTrue(p1_map["sysinfo"]["has_agent_instructions"])
        self.assertTrue(p1_map["custom_note"]["installed"])
        self.assertTrue(p1_map["custom_note"]["enabled"])
        self.assertEqual(p1_map["custom_note"]["source"], "custom")

        # Enable sysinfo on bot2 ONLY -> copies template to sysinfo.py AND keeps default bot disabled!
        code, tog_b2, _ = self._http_post_json(
            "/api/plugins/toggle",
            {"bot_id": bot2_id, "plugin_id": "sysinfo", "enabled": True},
        )
        self.assertEqual(code, 200)
        self.assertTrue((plug_dir / "sysinfo.py").is_file())
        b2_map = {p["id"]: p for p in tog_b2["plugins"]}
        self.assertTrue(b2_map["sysinfo"]["enabled"])

        # Default bot must still have sysinfo disabled!
        _, _, raw_p1_after = self._http_get("/api/plugins?bot_id=default")
        p1_after = {p["id"]: p for p in json.loads(raw_p1_after.decode("utf-8"))["plugins"]}
        self.assertTrue(p1_after["sysinfo"]["installed"])
        self.assertFalse(p1_after["sysinfo"]["enabled"])

        # Disable custom_note on default bot -> non-destructive (file still exists)
        code, tog_off, _ = self._http_post_json(
            "/api/plugins/toggle",
            {"bot_id": "default", "plugin_id": "custom_note", "enabled": False},
        )
        self.assertEqual(code, 200)
        self.assertTrue((plug_dir / "custom_note.py").is_file())
        self.assertFalse({p["id"]: p for p in tog_off["plugins"]}["custom_note"]["enabled"])

        # Update agent_discovery & plugin config with a secret field -> redacted on read, preserved on re-save
        code, set_res, raw_set = self._http_post_json(
            "/api/plugins/settings",
            {
                "bot_id": bot2_id,
                "agent_discovery": False,
                "plugin_id": "custom_note",
                "config": {"prefix": "Memo", "webhook_token": "tok_secret_777"},
            },
        )
        self.assertEqual(code, 200)
        self.assertFalse(set_res["agent_discovery"])
        self.assertNotIn("tok_secret_777", raw_set)
        b2_note_cfg = {p["id"]: p for p in set_res["plugins"]}["custom_note"]["config"]
        self.assertEqual(b2_note_cfg["prefix"], "Memo")
        self.assertEqual(b2_note_cfg["webhook_token"], "[REDACTED]")

        # Re-saving with "[REDACTED]" preserves real secret on disk
        code, _, _ = self._http_post_json(
            "/api/plugins/settings",
            {
                "bot_id": bot2_id,
                "plugin_id": "custom_note",
                "config": {"prefix": "Memo2", "webhook_token": "[REDACTED]"},
            },
        )
        self.assertEqual(code, 200)
        disk_b2 = json.loads((self.base_dir / "bots" / bot2_id / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(disk_b2["plugins"]["config"]["custom_note"]["prefix"], "Memo2")
        self.assertEqual(disk_b2["plugins"]["config"]["custom_note"]["webhook_token"], "tok_secret_777")

        # Invalid plugin_id path traversal rejected
        code_bad, _, _ = self._http_post_json(
            "/api/plugins/toggle",
            {"bot_id": "default", "plugin_id": "../evil", "enabled": True},
        )
        self.assertEqual(code_bad, 400)

    def test_exclusive_gateway_binding_aliases_and_oauth_session_bridge(self) -> None:
        # 1. Default enables android_gateway on port 8766 + sets bot_aliases
        code, res1, _ = self._http_post_json(
            "/api/server/config",
            {
                "app_id": "cli_gw_1",
                "app_secret": "sec_gw_1",
                "backend": "agy",
                "bot_aliases": ["小助手", "反重力"],
                "android_gateway": {"enabled": True, "port": 8766},
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(res1["config"]["bot_aliases"], ["小助手", "反重力"])
        self.assertTrue(res1["config"]["android_gateway"]["enabled"])

        # 2. Creating Bot 2 with android_gateway enabled on 8766 exclusively transfers port 8766 away from default!
        code, res2, _ = self._http_post_json(
            "/api/bots",
            {
                "name": "主控 Bot2",
                "backend": "claude",
                "app_id": "cli_gw_2",
                "app_secret": "sec_gw_2",
                "bot_aliases": "克劳德, claude",
                "android_gateway": {"enabled": True, "port": 8766},
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(res2["config"]["bot_aliases"], ["克劳德", "claude"])
        bots_by_id = {b["bot_id"]: b for b in res2["bots"]}
        self.assertFalse(bots_by_id["default"]["android_gateway_enabled"])
        self.assertTrue(bots_by_id[res2["bot"]["bot_id"]]["android_gateway_enabled"])

        # 3. In-app OAuth session bridge: captures auth_url, accepts pasted code, captures email
        mock_auth = self.base_dir / "mock_oauth.py"
        mock_auth.write_text(
            "import sys\n"
            "print('Open this URL: https://accounts.example.com/oauth?state=abc123', flush=True)\n"
            "code = sys.stdin.readline().strip()\n"
            "if code == 'GOOD_CODE_42':\n"
            "    print('Signed in as tester@example.org', flush=True)\n"
            "    sys.exit(0)\n"
            "sys.exit(1)\n",
            encoding="utf-8",
        )
        sess_res = self.httpd.node.auth_mgr.start("agy", cmd_override=[sys.executable, str(mock_auth)])
        self.assertTrue(sess_res["ok"])
        self.assertEqual(sess_res["auth_url"], "https://accounts.example.com/oauth?state=abc123")
        sid = sess_res["session_id"]

        code, sub_res, _ = self._http_post_json("/api/auth/submit", {"session_id": sid, "code": "GOOD_CODE_42"})
        self.assertEqual(code, 200)
        self.assertTrue(sub_res["auth_ready"])
        self.assertFalse(sub_res["running"])
        self.assertEqual(sub_res["email"], "tester@example.org")

    def test_no_termux_api_required_in_pwa_and_sysfs_battery_preferred(self) -> None:
        from unittest import mock

        # 1. PWA HTML no longer renders Termux:API as a required/warning status badge
        code, _, body = self._http_get("/")
        self.assertEqual(code, 200)
        html = body.decode("utf-8")
        self.assertNotIn('label: "Termux:API"', html)
        self.assertIn("原生 App 接管", html)

        # 2. probe_environment keeps backwards-compatible termux_api_ready key
        env = mobile_node.probe_environment()
        self.assertIn("termux_api_ready", env)

        # 3. Native sysfs battery fallback is preferred before optional termux-battery-status
        fake_sysfs = Path(self.tmp.name) / "power_supply_battery"
        fake_sysfs.mkdir()
        (fake_sysfs / "capacity").write_text("73\n", encoding="utf-8")
        (fake_sysfs / "status").write_text("Charging\n", encoding="utf-8")
        bat, chg = mobile_node._read_sysfs_battery(fake_sysfs)
        self.assertEqual(bat, 73)
        self.assertTrue(chg)

        with mock.patch.object(mobile_node, "_read_sysfs_battery", return_value=(73, True)), mock.patch(
            "shutil.which", side_effect=AssertionError("should not invoke termux-battery-status when sysfs succeeded")
        ):
            telem = mobile_node.collect_device_telemetry()
        self.assertEqual(telem["battery"], 73)
        self.assertTrue(telem["charging"])


if __name__ == "__main__":
    unittest.main()
