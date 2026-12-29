"""Unit & integration tests for Antigravity Desktop App ConversationService bridge."""

from __future__ import annotations

import asyncio
import json
import math
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

from marvin_daemon.adpcm import samples_to_pcm_bytes
from marvin_daemon.agy_bridge import AgyBridge, AgyTurnResult
from marvin_daemon.ble_client import MockBleTransport
from marvin_daemon.config import DaemonConfig
from marvin_daemon.main import MarvinDaemon
from marvin_daemon.speech import SpeechEngine


def _http_sync(
    url: str, *, method: str = "GET", payload: dict[str, Any] | None = None
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        try:
            return err.code, json.loads(err.read().decode("utf-8"))
        finally:
            err.close()


async def _http(
    url: str, *, method: str = "GET", payload: dict[str, Any] | None = None
) -> tuple[int, dict[str, Any]]:
    return await asyncio.to_thread(_http_sync, url, method=method, payload=payload)


def _tone_pcm() -> bytes:
    samples = [int(8000 * math.sin(2 * math.pi * 440 * i / 16000)) for i in range(400)]
    return samples_to_pcm_bytes(samples)


class _MockConversationServer:
    """In-process mock Connect HTTP+JSON server for product.v1.ConversationService."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.create_status: int = 200
        self.next_conv_id: str = "desktop-conv-42"
        self.run_state: str = "RUN_STATE_RUNNING"
        self.conv_summary: str = "Fallback summary from GetConversation"

        outer = self

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                outer.calls.append(
                    {
                        "path": self.path,
                        "csrf": self.headers.get("x-antigravity-csrf-token"),
                        "proto": self.headers.get("Connect-Protocol-Version"),
                        "body": body,
                    }
                )
                if self.path.endswith("/CreateConversation"):
                    if outer.create_status != 200:
                        self.send_response(outer.create_status)
                        self.send_header("Content-Type", "application/json")
                        err = json.dumps({"error": "unauthorized"}).encode("utf-8")
                        self.send_header("Content-Length", str(len(err)))
                        self.end_headers()
                        self.wfile.write(err)
                        return
                    resp = {
                        "conversation": {
                            "id": outer.next_conv_id,
                            "state": {"runState": outer.run_state, "summary": outer.conv_summary},
                        }
                    }
                elif self.path.endswith("/GetConversation"):
                    resp = {
                        "id": body.get("conversationId", outer.next_conv_id),
                        "state": {
                            "runState": outer.run_state,
                            "summary": outer.conv_summary,
                        },
                    }
                else:
                    resp = {}

                raw = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, format: str, *args: object) -> None:
                pass

        self._server = HTTPServer(("127.0.0.1", 0), _Handler)
        self.address = f"127.0.0.1:{self._server.server_address[1]}"
        self._thread = Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


class _RecordingCliAgy(AgyBridge):
    def __init__(self, config: DaemonConfig) -> None:
        super().__init__(config)
        self.calls: list[tuple[str, str | None]] = []

    async def send_prompt(
        self,
        prompt: str,
        *,
        conversation_id: str | None = None,
        workspace: str | None = None,
        on_state: Any = None,
    ) -> AgyTurnResult:
        self.calls.append((prompt, conversation_id))
        return AgyTurnResult(ok=True, conversation_id="cli-fallback-1", summary=f"CLI: {prompt}")


class TestDesktopBridge(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmp_dir.name)
        self.cfg_path = self.tmp_root / "config.json"
        self.brain_dir = self.tmp_root / "brain"
        self.brain_dir.mkdir()

        self.conv_server = _MockConversationServer()
        self.config = DaemonConfig(
            host="127.0.0.1",
            port=0,
            mock_ble=True,
            tts_enabled=True,
            voice_cues=False,
            ble_audio_pace_s=0.0,
            config_path=self.cfg_path,
        )
        self.transport = MockBleTransport()
        self.spoken_texts: list[str] = []
        self.transcript = "Check the deployment status"

        async def _fake_stt(_pcm: bytes, _sr: int) -> str:
            return self.transcript

        async def _fake_tts(text: str) -> bytes:
            self.spoken_texts.append(text)
            return _tone_pcm()

        self.speech = SpeechEngine(self.config, stt_override=_fake_stt, tts_override=_fake_tts)
        self.cli_agy = _RecordingCliAgy(self.config)
        self.daemon = MarvinDaemon(
            self.config,
            transport=self.transport,
            speech=self.speech,
            agy_bridge=self.cli_agy,
            warm_cues_on_start=False,
            desktop_poll_interval_s=0.02,
            desktop_poll_timeout_s=3.0,
            desktop_stop_grace_s=0.03,
            brain_dir=self.brain_dir,
        )
        await self.daemon.start()
        self.base_url = self.daemon.ipc.base_url

    async def asyncTearDown(self) -> None:
        await self.daemon.stop()
        self.conv_server.close()
        self._tmp_dir.cleanup()

    async def _wait_until(self, predicate: Any, timeout: float = 2.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            await asyncio.sleep(0.01)
        self.fail("Condition not met before timeout")

    async def _register_desktop_via_hook(self, project_id: str = "proj-xyz") -> None:
        code, _ = await _http(
            f"{self.base_url}/api/event",
            method="POST",
            payload={
                "hook_event": "SessionStart",
                "conversation_id": "desk-0",
                "ls_address": self.conv_server.address,
                "csrf_token": "top-secret-csrf-token",
                "project_id": project_id,
                "client_surface": "desktop",
            },
        )
        self.assertEqual(code, 200)
        await self._wait_until(lambda: self.daemon.state.desktop_bridge.connected)

    async def _simulate_voice(self, stream_id: str = "mic-1") -> None:
        await self.transport.simulate_ctrl_tx(
            {"type": "voice_start", "stream_id": stream_id, "sample_rate": 16000, "conversation_id": ""}
        )
        await self.transport.simulate_audio_up_pcm(_tone_pcm())
        await self.transport.simulate_ctrl_tx(
            {"type": "voice_end", "stream_id": stream_id, "reason": "vad_silence"}
        )

    async def test_hook_registration_ignores_cli_and_never_leaks_csrf(self) -> None:
        await self._register_desktop_via_hook(project_id="proj-main")

        # CLI hook with different ls_address/csrf_token must NOT overwrite Desktop bridge!
        code, _ = await _http(
            f"{self.base_url}/api/event",
            method="POST",
            payload={
                "hook_event": "PreInvocation",
                "conversation_id": "cli-conv-1",
                "ls_address": "127.0.0.1:9999",
                "csrf_token": "cli-token-should-ignore",
                "project_id": "proj-cli",
                "client_surface": "cli",
            },
        )
        self.assertEqual(code, 200)
        await asyncio.sleep(0.05)

        self.assertEqual(self.daemon.state.desktop_bridge.ls_address, self.conv_server.address)
        self.assertEqual(self.daemon.state.desktop_bridge.csrf_token, "top-secret-csrf-token")
        self.assertEqual(self.daemon.state.desktop_bridge.project_id, "proj-main")

        # Health & Status expose safe metadata only — NEVER csrf_token
        code, health = await _http(f"{self.base_url}/health")
        self.assertEqual(code, 200)
        self.assertTrue(health["desktop_bridge_connected"])
        self.assertEqual(health["desktop_project_id"], "proj-main")
        self.assertNotIn("top-secret-csrf-token", json.dumps(health))

        code, status = await _http(f"{self.base_url}/api/status")
        self.assertEqual(code, 200)
        self.assertTrue(status["desktop_bridge_connected"])
        self.assertEqual(status["desktop_project_id"], "proj-main")
        self.assertNotIn("top-secret-csrf-token", json.dumps(status))

        # Saving settings to disk must NEVER persist csrf_token
        code, _ = await _http(
            f"{self.base_url}/api/settings", method="POST", payload={"volume": 180}
        )
        self.assertEqual(code, 200)
        disk_text = self.cfg_path.read_text(encoding="utf-8")
        self.assertNotIn("top-secret-csrf-token", disk_text)
        self.assertNotIn("csrf_token", disk_text)

    async def test_voice_creates_desktop_conversation_and_watcher_reads_transcript(self) -> None:
        await self._register_desktop_via_hook(project_id="proj-alpha")

        # Pre-create brain transcript for the new Desktop conversation
        tdir = self.brain_dir / "desktop-conv-42" / ".system_generated" / "logs"
        tdir.mkdir(parents=True)
        (tdir / "transcript.jsonl").write_text(
            json.dumps(
                {
                    "type": "PLANNER_RESPONSE",
                    "response": "Production deployment is green across all 4 pods.",
                }
            )
            + "\n",
            encoding="utf-8",
        )

        self.conv_server.run_state = "RUN_STATE_RUNNING"
        await self._simulate_voice("mic-desk-1")

        # Verify CreateConversation RPC payload & headers
        await self._wait_until(
            lambda: any(c["path"].endswith("/CreateConversation") for c in self.conv_server.calls)
        )
        create_call = next(c for c in self.conv_server.calls if c["path"].endswith("/CreateConversation"))
        self.assertEqual(create_call["csrf"], "top-secret-csrf-token")
        self.assertEqual(create_call["proto"], "1")
        self.assertEqual(create_call["body"]["projectId"], "proj-alpha")
        self.assertEqual(create_call["body"]["tags"], ["marvin", "voice"])
        prompt_text = create_call["body"]["prompt"][0]["text"]
        self.assertIn("[Marvin Voice Session]", prompt_text)
        self.assertIn("marvin_ask_review", prompt_text)
        self.assertIn("timeout_seconds: 600", prompt_text)
        self.assertIn(f"User said: {self.transcript}", prompt_text)
        self.assertTrue(create_call["body"]["title"].startswith("Marvin: "))
        self.assertEqual(self.cli_agy.calls, [])

        # Transition Desktop conversation to IDLE (without Stop hook) -> watcher pushes Review Card + TTS
        self.conv_server.run_state = "RUN_STATE_IDLE"
        await self._wait_until(
            lambda: any(m.get("type") == "review_card" for m in self.transport.sent_ctrl_messages)
        )
        await self._wait_until(lambda: len(self.spoken_texts) >= 1)
        review_msg = [m for m in self.transport.sent_ctrl_messages if m.get("type") == "review_card"][-1]
        self.assertEqual(review_msg["conversation_id"], "desktop-conv-42")
        self.assertIn("Production deployment is green", review_msg["summary"])
        self.assertEqual(len(self.spoken_texts), 1)
        self.assertIn("Production deployment is green", self.spoken_texts[0])

    async def test_watcher_deduplicates_when_stop_hook_fires(self) -> None:
        await self._register_desktop_via_hook(project_id="proj-dedup")
        self.conv_server.next_conv_id = "desktop-conv-dedup"
        self.conv_server.run_state = "RUN_STATE_RUNNING"

        await self._simulate_voice("mic-dedup")
        await self._wait_until(
            lambda: any(c["path"].endswith("/CreateConversation") for c in self.conv_server.calls)
        )

        # Fire Stop hook for desktop-conv-dedup, then flip Desktop runState to IDLE
        code, _ = await _http(
            f"{self.base_url}/api/event",
            method="POST",
            payload={
                "hook_event": "Stop",
                "conversation_id": "desktop-conv-dedup",
                "summary": "Hook summary delivered once.",
            },
        )
        self.assertEqual(code, 200)
        await self._wait_until(lambda: len(self.spoken_texts) == 1)

        self.conv_server.run_state = "RUN_STATE_IDLE"
        await asyncio.sleep(0.15)

        # Strictly ONE review card and ONE TTS call (zero double-speaking!)
        cards = [m for m in self.transport.sent_ctrl_messages if m.get("type") == "review_card"]
        self.assertEqual(len(cards), 1)
        self.assertEqual(self.spoken_texts, ["Hook summary delivered once."])

    async def test_stale_desktop_bridge_clears_and_falls_back_to_cli(self) -> None:
        await self._register_desktop_via_hook(project_id="proj-stale")
        self.conv_server.create_status = 401

        await self._simulate_voice("mic-fallback")
        await self._wait_until(lambda: len(self.cli_agy.calls) == 1)

        self.assertEqual(self.cli_agy.calls[0][0], self.transcript)
        self.assertFalse(self.daemon.state.desktop_bridge.connected)

    async def test_subsequent_voice_turns_stay_in_same_conversation_via_review(self) -> None:
        await self._register_desktop_via_hook(project_id="proj-session")
        self.conv_server.next_conv_id = "desktop-session-1"
        self.conv_server.run_state = "RUN_STATE_RUNNING"

        # Turn 1: initial BtnA voice creates ONE Desktop conversation
        self.transcript = "Check the build status"
        await self._simulate_voice("mic-turn-1")
        await self._wait_until(
            lambda: any(c["path"].endswith("/CreateConversation") for c in self.conv_server.calls)
        )
        create_calls = [c for c in self.conv_server.calls if c["path"].endswith("/CreateConversation")]
        self.assertEqual(len(create_calls), 1)

        # Desktop conversation replies by calling marvin_ask_review (timeout_s=600)
        review1_task = asyncio.create_task(
            _http(
                f"{self.base_url}/api/review",
                method="POST",
                payload={
                    "title": "Build Green",
                    "summary": "All targets compiled cleanly. Want me to run tests?",
                    "conversation_id": "desktop-session-1",
                    "speak": True,
                    "wait": True,
                    "timeout_s": 600,
                },
            )
        )
        await self._wait_until(lambda: len(self.daemon.state.pending_reviews) == 1)
        await self._wait_until(lambda: len(self.spoken_texts) == 1)

        # Turn 2: follow-up BtnA voice resolves the SAME pending review — NEVER creates a 2nd conv!
        self.transcript = "Yes, run the unit tests"
        await self._simulate_voice("mic-turn-2")
        code, r1_body = await review1_task
        self.assertEqual(code, 200)
        self.assertEqual(r1_body["action"], "voice_reply")
        self.assertEqual(r1_body["transcript"], "Yes, run the unit tests")
        create_calls_after = [
            c for c in self.conv_server.calls if c["path"].endswith("/CreateConversation")
        ]
        self.assertEqual(len(create_calls_after), 1)

        # Turn 3: Desktop calls marvin_ask_review again, user dismisses it
        review2_task = asyncio.create_task(
            _http(
                f"{self.base_url}/api/review",
                method="POST",
                payload={
                    "title": "Tests Passed",
                    "summary": "All 50 tests passed.",
                    "conversation_id": "desktop-session-1",
                    "speak": True,
                    "wait": True,
                    "timeout_s": 600,
                },
            )
        )
        await self._wait_until(lambda: len(self.daemon.state.pending_reviews) == 1)
        rid2 = self.daemon.state.pending_reviews[0].id
        await self._wait_until(lambda: len(self.spoken_texts) == 2)

        await self.transport.simulate_ctrl_tx(
            {
                "type": "review_action",
                "id": rid2,
                "conversation_id": "desktop-session-1",
                "action": "dismiss",
                "text": "",
            }
        )
        code, r2_body = await review2_task
        self.assertEqual(code, 200)
        self.assertEqual(r2_body["action"], "dismiss")

        # Stop hook + Desktop RUN_STATE_IDLE must NOT re-pop a review card or double-speak!
        cards_before_stop = len(
            [m for m in self.transport.sent_ctrl_messages if m.get("type") == "review_card"]
        )
        code, _ = await _http(
            f"{self.base_url}/api/event",
            method="POST",
            payload={
                "hook_event": "Stop",
                "conversation_id": "desktop-session-1",
                "summary": "Session ended.",
            },
        )
        self.assertEqual(code, 200)
        self.conv_server.run_state = "RUN_STATE_IDLE"
        await asyncio.sleep(0.15)

        cards_after_stop = len(
            [m for m in self.transport.sent_ctrl_messages if m.get("type") == "review_card"]
        )
        self.assertEqual(cards_after_stop, cards_before_stop)
        self.assertEqual(len(self.spoken_texts), 2)
        self.assertEqual(self.daemon.state.expression, "idle")

    async def test_marvin_tool_hooks_do_not_clobber_review_needed(self) -> None:
        review_task = asyncio.create_task(
            _http(
                f"{self.base_url}/api/review",
                method="POST",
                payload={
                    "title": "Waiting",
                    "summary": "Hold steady.",
                    "conversation_id": "conv-m1",
                    "speak": False,
                    "wait": True,
                    "timeout_s": 5,
                },
            )
        )
        await self._wait_until(lambda: self.daemon.state.expression == "review_needed")

        for ev in (
            {"hook_event": "PreToolUse", "conversation_id": "conv-m1", "tool_name": "marvin_ask_review"},
            {"hook_event": "PreToolUse", "conversation_id": "conv-m1", "tool_name": "mcp_marvin_marvin_ask_review"},
            {"hook_event": "PostToolUse", "conversation_id": "conv-m1", "tool_name": "marvin_notify", "error": ""},
        ):
            code, _ = await _http(f"{self.base_url}/api/event", method="POST", payload=ev)
            self.assertEqual(code, 200)
        await asyncio.sleep(0.05)

        self.assertEqual(self.daemon.state.expression, "review_needed")

        rid = self.daemon.state.pending_reviews[0].id
        await self.transport.simulate_ctrl_tx(
            {"type": "review_action", "id": rid, "conversation_id": "conv-m1", "action": "dismiss", "text": ""}
        )
        await review_task


if __name__ == "__main__":
    unittest.main()
