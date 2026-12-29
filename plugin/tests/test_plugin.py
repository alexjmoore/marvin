#!/usr/bin/env python3
"""Unit tests for the Marvin Antigravity Global Plugin.

Verifies:
  1. protocol/protocol.json and plugin manifests (plugin.json, hooks.json, mcp_config.json)
     match Antigravity schema requirements and canonical Marvin contracts.
  2. hooks/marvin_hook.py outputs strictly valid protojson `{}` and exits 0 across
     all 5 lifecycle events both with a mock HTTP daemon and when the daemon is offline,
     including PreInvocation debouncing and fast fail-open behavior.
  3. mcp/mcp_server.py handles JSON-RPC 2.0 MCP stdio initialize, notifications/initialized,
     tools/list, and tools/call for all 5 tools against a local mock HTTP daemon AND
     graceful error reporting when the daemon is offline.
"""

from __future__ import annotations

import http.server
import json
import os
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
PLUGIN_ROOT = REPO_ROOT / "plugin"
PROTOCOL_PATH = REPO_ROOT / "protocol" / "protocol.json"
HOOK_SCRIPT = PLUGIN_ROOT / "hooks" / "marvin_hook.py"
MCP_SCRIPT = PLUGIN_ROOT / "mcp" / "mcp_server.py"


class _MockDaemonState:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict[str, Any] | None]] = []
        self.review_response: dict[str, Any] = {
            "ok": True,
            "review_id": "rev_test_1",
            "action": "voice_reply",
            "transcript": "Looks great, ship it",
        }
        self.status_response: dict[str, Any] = {
            "ok": True,
            "ble_connected": True,
            "theme": "marvin",
            "expression": "idle",
            "muted": False,
            "device_state": {"battery_pct": 88, "charging": False, "volume": 152, "brightness": 200},
            "active_conversation_id": "conv-123",
            "pending_reviews": [],
        }
        self.settings_state: dict[str, Any] = {
            "mode": "interactive",
            "theme": "cyber_bot",
            "volume": 152,
            "muted": False,
            "voice": "en_US-lessac-medium",
            "tts_enabled": True,
            "voice_cues": True,
            "speech_rate": 1.0,
            "whisper_model": "base.en",
            "brightness": 200,
            "dim_timeout_s": 20,
            "sleep_timeout_s": 60,
            "auto_rotate": True,
            "rotation": 1,
            "vad_silence_ms": 1200,
            "speak_on_stop": True,
            "auto_review_on_stop": True,
            "ble_device_name": "Marvin-CoreS3",
        }


def _start_mock_daemon() -> tuple[socketserver.TCPServer, str, _MockDaemonState]:
    state = _MockDaemonState()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            state.requests.append(("GET", self.path, None))
            if self.path == "/api/status":
                self._send_json(200, state.status_response)
            elif self.path == "/api/settings":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "settings": dict(state.settings_state),
                        "installed_voices": ["en_US-lessac-medium"],
                        "recommended_voices": ["en_US-lessac-medium", "en_US-amy-medium"],
                        "config_path": "/tmp/mock-marvin-config.json",
                        "ble_connected": True,
                    },
                )
            elif self.path == "/health":
                self._send_json(200, {"ok": True, "ble_connected": True})
            else:
                self._send_json(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            body = json.loads(raw.decode("utf-8"))
            state.requests.append(("POST", self.path, body))
            if self.path == "/api/review":
                self._send_json(200, state.review_response)
            elif self.path == "/api/settings":
                state.settings_state.update(body)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "updated": sorted(body.keys()),
                        "settings": dict(state.settings_state),
                        "pushed_to_device": True,
                    },
                )
            elif self.path in ("/api/event", "/api/notify", "/api/face", "/api/speak"):
                self._send_json(200, {"ok": True})
            else:
                self._send_json(404, {"ok": False, "error": "not found"})

    class ReusableTCPServer(socketserver.TCPServer):
        allow_reuse_address = True

    server = ReusableTCPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}", state


class TestPluginManifests(unittest.TestCase):
    def test_protocol_json_canonical_constants(self) -> None:
        data = json.loads(PROTOCOL_PATH.read_text(encoding="utf-8"))
        ble = data["ble"]
        self.assertEqual(ble["device_name"], "Marvin-CoreS3")
        self.assertEqual(ble["service_uuid"], "7b5e0001-4d61-7276-696e-416779424c45")
        self.assertEqual(ble["characteristics"]["CTRL_RX"]["uuid"], "7b5e0002-4d61-7276-696e-416779424c45")
        self.assertEqual(ble["characteristics"]["CTRL_TX"]["uuid"], "7b5e0003-4d61-7276-696e-416779424c45")
        self.assertEqual(ble["characteristics"]["AUDIO_UP"]["uuid"], "7b5e0004-4d61-7276-696e-416779424c45")
        self.assertEqual(ble["characteristics"]["AUDIO_DOWN"]["uuid"], "7b5e0005-4d61-7276-696e-416779424c45")
        self.assertEqual(ble["characteristics"]["STATUS"]["uuid"], "7b5e0006-4d61-7276-696e-416779424c45")
        self.assertEqual(data["themes"], ["cyber_bot", "marvin", "pixel_buddy", "orb_wave"])
        self.assertEqual(
            data["expressions"],
            ["idle", "sleepy", "listening", "thinking", "working", "speaking", "review_needed", "happy", "error"],
        )
        self.assertEqual(len(data["audio_packet"]["step_table"]), 89)
        self.assertEqual(len(data["audio_packet"]["index_table"]), 16)
        self.assertIn("set_settings", data["ctrl_rx_messages"])
        self.assertIn("auto_record", data["ctrl_rx_messages"]["audio_start"]["fields"])
        self.assertIn("conversation_id", data["ctrl_rx_messages"]["audio_start"]["fields"])
        self.assertIn("talk_request", data["ctrl_tx_messages"])
        self.assertIn("GET /api/settings", data["daemon_http_ipc"]["endpoints"])
        self.assertIn("POST /api/settings", data["daemon_http_ipc"]["endpoints"])
        self.assertEqual(len(data["settings_schema"]["fields"]), 18)
        self.assertIn("voice_cues", data["settings_schema"]["fields"])
        self.assertEqual(data["settings_schema"]["fields"]["mode"]["enum"], ["interactive", "buddy"])

    def test_plugin_json_schema(self) -> None:
        manifest = json.loads((PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["name"], "marvin")
        self.assertTrue(manifest.get("description"))
        allowed_keys = {
            "name",
            "displayName",
            "version",
            "description",
            "logo",
            "suggestedPrompts",
            "author",
            "homepage",
            "repository",
            "disabled",
        }
        self.assertTrue(set(manifest.keys()).issubset(allowed_keys))

    def test_hooks_json_strict_antigravity_schema(self) -> None:
        hooks = json.loads((PLUGIN_ROOT / "hooks.json").read_text(encoding="utf-8"))
        self.assertIn("marvin", hooks)
        spec = hooks["marvin"]

        # Flat events: SessionStart, PreInvocation, Stop
        for flat_event in ("SessionStart", "PreInvocation", "Stop"):
            self.assertIn(flat_event, spec)
            handlers = spec[flat_event]
            self.assertIsInstance(handlers, list)
            self.assertGreaterEqual(len(handlers), 1)
            for h in handlers:
                self.assertNotIn("matcher", h)
                self.assertNotIn("hooks", h)
                self.assertEqual(h["type"], "command")
                self.assertEqual(h["command"], "python3 ./hooks/marvin_hook.py")
                self.assertLessEqual(h["timeout"], 10)

        # Grouped events: PreToolUse, PostToolUse
        for grouped_event in ("PreToolUse", "PostToolUse"):
            self.assertIn(grouped_event, spec)
            groups = spec[grouped_event]
            self.assertIsInstance(groups, list)
            self.assertGreaterEqual(len(groups), 1)
            for grp in groups:
                self.assertEqual(grp["matcher"], "*")
                self.assertIsInstance(grp["hooks"], list)
                self.assertGreaterEqual(len(grp["hooks"]), 1)
                for h in grp["hooks"]:
                    self.assertEqual(h["type"], "command")
                    self.assertEqual(h["command"], "python3 ./hooks/marvin_hook.py")
                    self.assertLessEqual(h["timeout"], 10)

    def test_mcp_config_and_bundle_files(self) -> None:
        mcp_cfg = json.loads((PLUGIN_ROOT / "mcp_config.json").read_text(encoding="utf-8"))
        self.assertIn("mcpServers", mcp_cfg)
        self.assertIn("marvin", mcp_cfg["mcpServers"])
        srv = mcp_cfg["mcpServers"]["marvin"]
        self.assertEqual(srv["command"], "python3")
        self.assertEqual(srv["args"], ["${PLUGIN_ROOT}/mcp/mcp_server.py"])

        self.assertTrue((PLUGIN_ROOT / "skills" / "marvin" / "SKILL.md").is_file())
        self.assertTrue((PLUGIN_ROOT / "rules" / "AGENTS.md").is_file())


class TestMarvinHook(unittest.TestCase):
    def _run_hook(
        self,
        stdin_text: str,
        daemon_url: str,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        for key in ("ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CSRF_TOKEN", "ANTIGRAVITY_PROJECT_ID"):
            env.pop(key, None)
        env["MARVIN_DAEMON_URL"] = daemon_url
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [sys.executable, str(HOOK_SCRIPT)],
            input=stdin_text,
            text=True,
            capture_output=True,
            cwd=str(PLUGIN_ROOT),
            env=env,
            timeout=5,
            check=False,
        )

    def test_all_hook_events_against_mock_daemon_and_debounce(self) -> None:
        server, url, state = _start_mock_daemon()
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                common = {
                    "conversationId": "conv-hook-test",
                    "workspacePaths": ["/tmp/workspace/marvin"],
                    "transcriptPath": f"{tmpdir}/transcript.jsonl",
                    "artifactDirectoryPath": tmpdir,
                    "lastUserInput": "Run unit tests",
                    "cwd": "/tmp/workspace/marvin",
                }
                events = [
                    {**common, "hookEventName": "SessionStart"},
                    {**common, "hookEventName": "PreInvocation", "invocationNum": 0, "initialNumSteps": 1},
                    # Repeat PreInvocation with invocationNum=1 while still thinking -> debounced!
                    {**common, "hookEventName": "PreInvocation", "invocationNum": 1, "initialNumSteps": 2},
                    {
                        **common,
                        "hookEventName": "PreToolUse",
                        "toolCall": {"id": "t1", "name": "run_command", "args": {"CommandLine": "pytest"}},
                    },
                    {
                        **common,
                        "hookEventName": "PostToolUse",
                        "toolCall": {"id": "t1", "name": "run_command", "args": {}},
                        "error": "exit status 1",
                    },
                    # After error, PreInvocation with invocationNum=2 represents state change -> sent!
                    {**common, "hookEventName": "PreInvocation", "invocationNum": 2, "initialNumSteps": 4},
                    {
                        **common,
                        "hookEventName": "Stop",
                        "terminationReason": "NO_TOOL_CALL",
                        "error": "",
                        "fullyIdle": True,
                    },
                ]

                for payload in events:
                    proc = self._run_hook(json.dumps(payload), url)
                    self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}")
                    self.assertEqual(proc.stdout.strip(), "{}")
                    self.assertEqual(json.loads(proc.stdout), {})

                # 7 events submitted, 1 PreInvocation debounced => 6 POST /api/event calls
                self.assertEqual(len(state.requests), 6)
                hook_names = [req[2]["hook_event"] for req in state.requests if req[2]]
                self.assertEqual(
                    hook_names,
                    ["SessionStart", "PreInvocation", "PreToolUse", "PostToolUse", "PreInvocation", "Stop"],
                )
                pre_tool = state.requests[2][2]
                assert pre_tool is not None
                self.assertEqual(pre_tool["tool_name"], "run_command")
                self.assertEqual(pre_tool["workspace"], "/tmp/workspace/marvin")

                post_tool = state.requests[3][2]
                assert post_tool is not None
                self.assertEqual(post_tool["error"], "exit status 1")
        finally:
            server.shutdown()
            server.server_close()

    def test_hook_fails_open_when_daemon_offline_or_bad_stdin(self) -> None:
        # Pick an unbound local port so connection is refused immediately.
        with socketserver.TCPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler) as s:
            closed_port = s.server_address[1]
        dead_url = f"http://127.0.0.1:{closed_port}"

        for raw_in in (
            json.dumps({"hookEventName": "SessionStart", "conversationId": "c1"}),
            json.dumps({"hookEventName": "Stop", "terminationReason": "ERROR"}),
            "{not valid json",
            "",
        ):
            t0 = time.monotonic()
            proc = self._run_hook(raw_in, dead_url)
            elapsed = time.monotonic() - t0
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout.strip(), "{}")
            self.assertLess(elapsed, 2.0)

    def test_hook_forwards_desktop_bridge_env_and_client_surface(self) -> None:
        server, url, state = _start_mock_daemon()
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                secret = "csrf-secret-never-log-or-persist"
                desktop_payload = {
                    "hookEventName": "SessionStart",
                    "conversationId": "conv-desktop-1",
                    "workspacePaths": ["/tmp/workspace/marvin"],
                    "transcriptPath": "/tmp/home/.gemini/antigravity/brain/conv-desktop-1/transcript.jsonl",
                    "artifactDirectoryPath": tmpdir,
                }
                proc = self._run_hook(
                    json.dumps(desktop_payload),
                    url,
                    extra_env={
                        "ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:5387",
                        "ANTIGRAVITY_CSRF_TOKEN": secret,
                        "ANTIGRAVITY_PROJECT_ID": "proj-marvin",
                    },
                )
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout.strip(), "{}")
                self.assertEqual(proc.stderr, "")
                self.assertNotIn(secret, proc.stdout)
                self.assertNotIn(secret, proc.stderr)

                # Confirm CSRF token was never written to the scratch state file.
                state_file = Path(tmpdir) / "scratch" / ".marvin_hook_state.json"
                if state_file.is_file():
                    self.assertNotIn(secret, state_file.read_text(encoding="utf-8"))

                cli_payload = {
                    "hookEventName": "SessionStart",
                    "conversationId": "conv-cli-1",
                    "workspacePaths": ["/tmp/workspace/marvin"],
                    "transcriptPath": "/tmp/home/.gemini/antigravity-cli/brain/conv-cli-1/transcript.jsonl",
                    "artifactDirectoryPath": tmpdir,
                }
                proc_cli = self._run_hook(
                    json.dumps(cli_payload),
                    url,
                    extra_env={
                        "ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:5399",
                        "ANTIGRAVITY_CSRF_TOKEN": secret,
                        "ANTIGRAVITY_PROJECT_ID": "",
                    },
                )
                self.assertEqual(proc_cli.returncode, 0)
                self.assertEqual(proc_cli.stdout.strip(), "{}")

                # Unset env vars: must succeed cleanly and omit ls_address/csrf_token.
                proc_unset = self._run_hook(json.dumps(desktop_payload), url)
                self.assertEqual(proc_unset.returncode, 0)
                self.assertEqual(proc_unset.stdout.strip(), "{}")

                self.assertEqual(len(state.requests), 3)
                req_desktop = state.requests[0][2]
                req_cli = state.requests[1][2]
                req_unset = state.requests[2][2]
                assert req_desktop is not None and req_cli is not None and req_unset is not None

                self.assertEqual(req_desktop["client_surface"], "desktop")
                self.assertEqual(req_desktop["ls_address"], "127.0.0.1:5387")
                self.assertEqual(req_desktop["csrf_token"], secret)
                self.assertEqual(req_desktop["project_id"], "proj-marvin")

                self.assertEqual(req_cli["client_surface"], "cli")
                self.assertEqual(req_cli["ls_address"], "127.0.0.1:5399")
                self.assertEqual(req_cli["csrf_token"], secret)
                self.assertEqual(req_cli["project_id"], "")

                self.assertEqual(req_unset["client_surface"], "desktop")
                self.assertNotIn("ls_address", req_unset)
                self.assertNotIn("csrf_token", req_unset)
                self.assertNotIn("project_id", req_unset)
        finally:
            server.shutdown()
            server.server_close()


class TestMarvinMcpServer(unittest.TestCase):
    def _run_mcp_session(
        self,
        messages: list[dict[str, Any]],
        daemon_url: str,
        extra_env: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        env = os.environ.copy()
        env["MARVIN_DAEMON_URL"] = daemon_url
        if extra_env:
            env.update(extra_env)
        stdin_blob = "\n".join(json.dumps(m) for m in messages) + "\n"
        proc = subprocess.run(
            [sys.executable, str(MCP_SCRIPT)],
            input=stdin_blob,
            text=True,
            capture_output=True,
            env=env,
            timeout=10,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}")
        responses: list[dict[str, Any]] = []
        for line in proc.stdout.splitlines():
            if line.strip():
                responses.append(json.loads(line))
        return responses

    def test_initialize_list_and_call_all_tools(self) -> None:
        server, url, state = _start_mock_daemon()
        try:
            messages = [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "test-client", "version": "1.0"},
                    },
                },
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "marvin_notify",
                        "arguments": {
                            "title": "Build passed",
                            "summary": "All unit tests succeeded.",
                            "expression": "happy",
                            "speak": True,
                        },
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "marvin_ask_review",
                        "arguments": {
                            "title": "Ready to merge",
                            "summary": "Should I merge the PR?",
                            "speak": True,
                            "timeout_seconds": 60,
                        },
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "marvin_set_face",
                        "arguments": {
                            "expression": "thinking",
                            "theme": "orb_wave",
                            "status": "Reviewing PR",
                        },
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {
                        "name": "marvin_speak",
                        "arguments": {"text": "Hello from Antigravity."},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "tools/call",
                    "params": {
                        "name": "marvin_get_status",
                        "arguments": {},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 8,
                    "method": "tools/call",
                    "params": {
                        "name": "marvin_get_settings",
                        "arguments": {},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 9,
                    "method": "tools/call",
                    "params": {
                        "name": "marvin_update_settings",
                        "arguments": {
                            "mode": "buddy",
                            "theme": "marvin",
                            "volume": 180,
                            "voice_cues": False,
                            "speech_rate": 1.25,
                            "sleep_timeout_s": 0,
                            "auto_rotate": False,
                            "rotation": 3,
                        },
                    },
                },
            ]

            resps = self._run_mcp_session(messages, url)
            # Notification produces no response => 9 responses for ids 1..9
            self.assertEqual([r["id"] for r in resps], [1, 2, 3, 4, 5, 6, 7, 8, 9])

            # 1: initialize
            init_res = resps[0]["result"]
            self.assertEqual(init_res["serverInfo"]["name"], "marvin")
            self.assertIn("tools", init_res["capabilities"])

            # 2: tools/list
            tool_names = [t["name"] for t in resps[1]["result"]["tools"]]
            self.assertEqual(
                tool_names,
                [
                    "marvin_notify",
                    "marvin_ask_review",
                    "marvin_set_face",
                    "marvin_speak",
                    "marvin_get_status",
                    "marvin_get_settings",
                    "marvin_update_settings",
                ],
            )

            # 3..9: tools/call all succeed
            for r in resps[2:]:
                self.assertFalse(r["result"]["isError"], f"Unexpected tool error: {r}")

            # Verify marvin_ask_review forwarded wait=True and timeout_s=60 and surfaced transcript
            review_text = resps[3]["result"]["content"][0]["text"]
            self.assertIn("voice_reply", review_text)
            self.assertIn("Looks great, ship it", review_text)

            # Verify marvin_get_settings & marvin_update_settings results
            get_cfg = json.loads(resps[7]["result"]["content"][0]["text"])
            self.assertTrue(get_cfg["daemon_online"])
            self.assertEqual(get_cfg["settings"]["volume"], 152)

            upd_cfg = json.loads(resps[8]["result"]["content"][0]["text"])
            self.assertTrue(upd_cfg["daemon_online"])
            self.assertTrue(upd_cfg["pushed_to_device"])
            self.assertEqual(upd_cfg["settings"]["mode"], "buddy")
            self.assertEqual(upd_cfg["settings"]["theme"], "marvin")
            self.assertEqual(upd_cfg["settings"]["volume"], 180)
            self.assertFalse(upd_cfg["settings"]["voice_cues"])
            self.assertEqual(upd_cfg["settings"]["speech_rate"], 1.25)
            self.assertEqual(upd_cfg["settings"]["sleep_timeout_s"], 0)

            # Verify HTTP calls made to daemon
            paths = [(m, p) for m, p, _ in state.requests]
            self.assertEqual(
                paths,
                [
                    ("POST", "/api/notify"),
                    ("POST", "/api/review"),
                    ("POST", "/api/face"),
                    ("POST", "/api/speak"),
                    ("GET", "/api/status"),
                    ("GET", "/api/settings"),
                    ("POST", "/api/settings"),
                ],
            )
            review_req = state.requests[1][2]
            assert review_req is not None
            self.assertTrue(review_req["wait"])
            self.assertEqual(review_req["timeout_s"], 60)

            face_req = state.requests[2][2]
            assert face_req is not None
            self.assertEqual(face_req["theme"], "orb_wave")
            self.assertEqual(face_req["expression"], "thinking")
            self.assertEqual(face_req["status"], "Reviewing PR")
        finally:
            server.shutdown()
            server.server_close()

    def test_mcp_settings_offline_disk_fallback_and_validation(self) -> None:
        with socketserver.TCPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler) as s:
            closed_port = s.server_address[1]
        dead_url = f"http://127.0.0.1:{closed_port}"

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "marvin" / "config.json"
            voices_dir = Path(tmpdir) / "voices"
            voices_dir.mkdir(parents=True)
            (voices_dir / "en_US-lessac-medium.onnx").write_bytes(b"fake-onnx")
            (voices_dir / "en_GB-alan-medium.onnx").write_bytes(b"fake-onnx")

            extra_env = {
                "MARVIN_CONFIG_PATH": str(cfg_path),
                "MARVIN_VOICE_DIR": str(voices_dir),
            }

            resps = self._run_mcp_session(
                [
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": "marvin_get_settings", "arguments": {}},
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {
                            "name": "marvin_update_settings",
                            "arguments": {
                                "mode": "buddy",
                                "theme": "pixel_buddy",
                                "voice": "en_GB-alan-medium",
                                "volume": 190,
                                "voice_cues": False,
                                "speech_rate": 1.15,
                                "brightness": 160,
                                "sleep_timeout_s": 0,
                                "speak_on_stop": False,
                            },
                        },
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {"name": "marvin_get_settings", "arguments": {}},
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 4,
                        "method": "tools/call",
                        "params": {
                            "name": "marvin_update_settings",
                            "arguments": {"volume": 999},
                        },
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 5,
                        "method": "tools/call",
                        "params": {
                            "name": "marvin_update_settings",
                            "arguments": {"theme": "invalid_theme"},
                        },
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 6,
                        "method": "tools/call",
                        "params": {
                            "name": "marvin_update_settings",
                            "arguments": {"voice_cues": "yes"},
                        },
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 7,
                        "method": "tools/call",
                        "params": {
                            "name": "marvin_update_settings",
                            "arguments": {"mode": "turbo"},
                        },
                    },
                ],
                dead_url,
                extra_env=extra_env,
            )

            self.assertEqual([r["id"] for r in resps], [1, 2, 3, 4, 5, 6, 7])

            # 1: initial offline read returns defaults + scanned voices
            self.assertFalse(resps[0]["result"]["isError"])
            r1 = json.loads(resps[0]["result"]["content"][0]["text"])
            self.assertFalse(r1["daemon_online"])
            self.assertEqual(r1["settings"]["mode"], "interactive")
            self.assertEqual(r1["settings"]["theme"], "cyber_bot")
            self.assertTrue(r1["settings"]["voice_cues"])
            self.assertEqual(r1["installed_voices"], ["en_GB-alan-medium", "en_US-lessac-medium"])

            # 2: offline update persists validated settings to disk
            self.assertFalse(resps[1]["result"]["isError"])
            r2 = json.loads(resps[1]["result"]["content"][0]["text"])
            self.assertFalse(r2["daemon_online"])
            self.assertTrue(r2["saved_to_disk"])
            self.assertEqual(r2["settings"]["mode"], "buddy")
            self.assertEqual(r2["settings"]["theme"], "pixel_buddy")
            self.assertEqual(r2["settings"]["voice"], "en_GB-alan-medium")
            self.assertEqual(r2["settings"]["volume"], 190)
            self.assertFalse(r2["settings"]["voice_cues"])
            self.assertTrue(cfg_path.is_file())

            # 3: subsequent offline read sees persisted values
            self.assertFalse(resps[2]["result"]["isError"])
            r3 = json.loads(resps[2]["result"]["content"][0]["text"])
            self.assertEqual(r3["settings"]["mode"], "buddy")
            self.assertEqual(r3["settings"]["theme"], "pixel_buddy")
            self.assertEqual(r3["settings"]["sleep_timeout_s"], 0)
            self.assertFalse(r3["settings"]["speak_on_stop"])
            self.assertFalse(r3["settings"]["voice_cues"])

            # 4, 5, 6 & 7: invalid values rejected before writing disk
            self.assertTrue(resps[3]["result"]["isError"])
            self.assertIn("volume", resps[3]["result"]["content"][0]["text"])
            self.assertTrue(resps[4]["result"]["isError"])
            self.assertIn("theme", resps[4]["result"]["content"][0]["text"])
            self.assertTrue(resps[5]["result"]["isError"])
            self.assertIn("voice_cues", resps[5]["result"]["content"][0]["text"])
            self.assertTrue(resps[6]["result"]["isError"])
            self.assertIn("mode", resps[6]["result"]["content"][0]["text"])
            persisted = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(persisted["mode"], "buddy")
            self.assertEqual(persisted["volume"], 190)
            self.assertEqual(persisted["theme"], "pixel_buddy")

    def test_mcp_tool_call_reports_error_gracefully_when_daemon_offline(self) -> None:
        with socketserver.TCPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler) as s:
            closed_port = s.server_address[1]
        resps = self._run_mcp_session(
            [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "marvin_get_status", "arguments": {}},
                }
            ],
            f"http://127.0.0.1:{closed_port}",
        )
        self.assertEqual(len(resps), 1)
        self.assertTrue(resps[0]["result"]["isError"])
        self.assertIn("Cannot reach Marvin daemon", resps[0]["result"]["content"][0]["text"])

    def test_mcp_voice_session_review_timeout_600_and_env_conversation_id(self) -> None:
        server, url, state = _start_mock_daemon()
        try:
            resps = self._run_mcp_session(
                [
                    {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {
                            "name": "marvin_ask_review",
                            "arguments": {
                                "title": "Voice reply",
                                "summary": "All set. Anything else?",
                                "speak": True,
                                "timeout_seconds": 600,
                            },
                        },
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {
                            "name": "marvin_notify",
                            "arguments": {
                                "title": "Step done",
                                "summary": "Finished checking logs.",
                            },
                        },
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 4,
                        "method": "tools/call",
                        "params": {
                            "name": "marvin_ask_review",
                            "arguments": {
                                "title": "Explicit conv",
                                "summary": "Testing explicit override.",
                                "timeout_seconds": 900,
                                "conversation_id": "conv-explicit",
                            },
                        },
                    },
                ],
                url,
                extra_env={"ANTIGRAVITY_CONVERSATION_ID": "conv-desktop-voice-42"},
            )

            self.assertEqual([r["id"] for r in resps], [1, 2, 3, 4])
            tools_by_name = {t["name"]: t for t in resps[0]["result"]["tools"]}
            review_schema = tools_by_name["marvin_ask_review"]["inputSchema"]["properties"]["timeout_seconds"]
            self.assertEqual(review_schema["maximum"], 900)

            for r in resps[1:]:
                self.assertFalse(r["result"]["isError"], f"Unexpected error: {r}")

            self.assertEqual(len(state.requests), 3)
            rev_req = state.requests[0][2]
            notify_req = state.requests[1][2]
            explicit_req = state.requests[2][2]
            assert rev_req is not None and notify_req is not None and explicit_req is not None

            self.assertEqual(rev_req["timeout_s"], 600)
            self.assertTrue(rev_req["wait"])
            self.assertEqual(rev_req["conversation_id"], "conv-desktop-voice-42")

            self.assertEqual(notify_req["conversation_id"], "conv-desktop-voice-42")

            self.assertEqual(explicit_req["timeout_s"], 900)
            self.assertEqual(explicit_req["conversation_id"], "conv-explicit")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
