"""Integration tests for MarvinDaemon, HTTP IPC endpoints, MockBLE, Speech, and Review flows."""

from __future__ import annotations

import asyncio
import json
import math
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from marvin_daemon.adpcm import (
    PACKET_HEADER_SIZE,
    AdpcmPacket,
    decode_pcm_stream,
    pcm_bytes_to_samples,
    samples_to_pcm_bytes,
)
from marvin_daemon.agy_bridge import AgyBridge, AgyTurnResult
from marvin_daemon.ble_client import BleakTransport, MarvinBleClient, MockBleTransport
from marvin_daemon.config import DaemonConfig
from marvin_daemon.main import MarvinDaemon
from marvin_daemon.speech import SpeechEngine, condition_tts_pcm16, resample_pcm16


def _http_request_sync(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout: float = 5.0,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        try:
            return err.code, json.loads(err.read().decode("utf-8"))
        finally:
            err.close()


async def _http_request(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout: float = 5.0,
) -> tuple[int, dict[str, Any]]:
    return await asyncio.to_thread(
        _http_request_sync, url, method=method, payload=payload, timeout=timeout
    )


def _tone_pcm16(duration_s: float = 0.05, sample_rate: int = 16000, freq_hz: float = 440.0) -> bytes:
    n = int(round(duration_s * sample_rate))
    samples = [int(round(12000 * math.sin(2 * math.pi * freq_hz * i / sample_rate))) for i in range(n)]
    return samples_to_pcm_bytes(samples)


class _FakeAgyBridge(AgyBridge):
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
        if on_state is not None:
            await on_state("thinking", "Thinking...", prompt[:32])
            await on_state("happy", "Done", prompt[:32])
        return AgyTurnResult(
            ok=True,
            conversation_id=conversation_id or "conv-new-1",
            summary=f"Completed: {prompt}",
        )


class TestDaemonAndIpc(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.config = DaemonConfig(
            host="127.0.0.1",
            port=0,
            mock_ble=True,
            tts_enabled=True,
            ble_audio_pace_s=0.0,
            default_review_timeout_s=5,
            config_path=Path(self._tmp_dir.name) / "config.json",
        )
        self.transport = MockBleTransport()
        self.stt_transcript = "Yes, merge the branch and run tests"
        self.stt_received_bytes: list[bytes] = []
        self.tts_spoken_texts: list[str] = []

        async def _fake_stt(pcm: bytes, _sr: int) -> str:
            self.stt_received_bytes.append(pcm)
            return self.stt_transcript

        async def _fake_tts(text: str) -> bytes:
            self.tts_spoken_texts.append(text)
            return _tone_pcm16(0.05, 16000)  # 800 samples -> 2 ADPCM packets

        self.speech = SpeechEngine(self.config, stt_override=_fake_stt, tts_override=_fake_tts)
        self.agy = _FakeAgyBridge(self.config)
        self.daemon = MarvinDaemon(
            self.config,
            transport=self.transport,
            speech=self.speech,
            agy_bridge=self.agy,
        )
        await self.daemon.start()
        self.base_url = self.daemon.ipc.base_url

    async def asyncTearDown(self) -> None:
        await self.daemon.stop()
        self._tmp_dir.cleanup()

    async def _wait_until(self, predicate: Any, timeout: float = 2.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            await asyncio.sleep(0.01)
        self.fail("Condition not met before timeout")

    async def test_health_and_status_endpoints(self) -> None:
        code, health = await _http_request(f"{self.base_url}/health")
        self.assertEqual(code, 200)
        self.assertTrue(health["ok"])
        self.assertTrue(health["ble_connected"])
        self.assertEqual(health["pending_reviews"], 0)
        self.assertEqual(health["device_state"]["battery_pct"], 92.0)

        code, status = await _http_request(f"{self.base_url}/api/status")
        self.assertEqual(code, 200)
        self.assertEqual(status["theme"], "cyber_bot")
        self.assertEqual(status["expression"], "idle")
        self.assertEqual(status["pending_reviews"], [])

    async def test_face_and_notify_and_speak(self) -> None:
        # Invalid theme rejected
        code, err = await _http_request(
            f"{self.base_url}/api/face",
            method="POST",
            payload={"theme": "nonexistent_theme"},
        )
        self.assertEqual(code, 400)
        self.assertFalse(err["ok"])

        # Valid face + theme update
        code, res = await _http_request(
            f"{self.base_url}/api/face",
            method="POST",
            payload={"expression": "working", "theme": "marvin", "status": "Building"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(res["theme"], "marvin")
        self.assertEqual(res["expression"], "working")
        self.assertTrue(
            any(m.get("type") == "set_theme" and m.get("theme") == "marvin" for m in self.transport.sent_ctrl_messages)
        )

        # Notify with TTS
        code, nres = await _http_request(
            f"{self.base_url}/api/notify",
            method="POST",
            payload={
                "title": "Build Green",
                "summary": "Firmware compiled cleanly.",
                "expression": "happy",
                "speak": True,
                "conversation_id": "conv-42",
            },
        )
        self.assertEqual(code, 200)
        self.assertTrue(nres["spoken"])
        await self._wait_until(lambda: len(self.transport.sent_audio_packets) >= 2)
        self.assertTrue(
            any(m.get("type") == "toast" and "Build Green" in m.get("text", "") for m in self.transport.sent_ctrl_messages)
        )
        self.assertTrue(any(m.get("type") == "audio_start" for m in self.transport.sent_ctrl_messages))
        self.assertTrue(any(m.get("type") == "audio_end" for m in self.transport.sent_ctrl_messages))

        # Decode streamed AUDIO_DOWN packets cleanly
        decoded = decode_pcm_stream(self.transport.sent_audio_packets)
        self.assertEqual(len(decoded), 800 * 2)

        # /api/speak validation
        code, _ = await _http_request(f"{self.base_url}/api/speak", method="POST", payload={"text": ""})
        self.assertEqual(code, 400)

    async def test_hook_events_fast_return_and_stop_transcript(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tp = Path(td) / "t.jsonl"
            tp.write_text(
                json.dumps({"role": "assistant", "content": "Implemented BLE reconnect loop."}) + "\n",
                encoding="utf-8",
            )

            events = [
                {"hook_event": "SessionStart", "conversation_id": "conv-h1", "workspace": td},
                {"hook_event": "PreInvocation", "conversation_id": "conv-h1", "last_user_input": "Add reconnect"},
                {"hook_event": "PreToolUse", "conversation_id": "conv-h1", "tool_name": "edit_file"},
                {"hook_event": "PostToolUse", "conversation_id": "conv-h1", "error": "lint error"},
                {"hook_event": "PostToolUse", "conversation_id": "conv-h1", "error": ""},
                {"hook_event": "Stop", "conversation_id": "conv-h1", "transcript_path": str(tp)},
            ]
            for ev in events:
                t0 = time.monotonic()
                code, body = await _http_request(
                    f"{self.base_url}/api/event", method="POST", payload=ev
                )
                elapsed_ms = (time.monotonic() - t0) * 1000.0
                self.assertEqual(code, 200)
                self.assertEqual(body, {"ok": True})
                self.assertLess(elapsed_ms, 200.0)

            await self._wait_until(
                lambda: any(m.get("type") == "review_card" for m in self.transport.sent_ctrl_messages)
            )
            review_msg = [m for m in self.transport.sent_ctrl_messages if m.get("type") == "review_card"][-1]
            self.assertEqual(review_msg["conversation_id"], "conv-h1")
            self.assertIn("Implemented BLE reconnect loop.", review_msg["summary"])
            self.assertEqual(review_msg["actions"], ["continue", "speak", "dismiss"])

    async def test_blocking_review_resolved_by_cores3_tap(self) -> None:
        review_task = asyncio.create_task(
            _http_request(
                f"{self.base_url}/api/review",
                method="POST",
                payload={
                    "title": "Deploy?",
                    "summary": "Ready to push firmware build.",
                    "conversation_id": "conv-tap",
                    "speak": False,
                    "wait": True,
                    "timeout_s": 5,
                },
            )
        )

        await self._wait_until(lambda: len(self.daemon.state.pending_reviews) == 1)
        review_id = self.daemon.state.pending_reviews[0].id

        await self.transport.simulate_ctrl_tx(
            {
                "type": "review_action",
                "id": review_id,
                "conversation_id": "conv-tap",
                "action": "continue",
                "text": "",
            }
        )

        code, body = await review_task
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["review_id"], review_id)
        self.assertEqual(body["action"], "continue")
        self.assertEqual(body["transcript"], "")
        self.assertEqual(len(self.daemon.state.pending_reviews), 0)
        self.assertTrue(
            any(m.get("type") == "clear_review" and m.get("id") == review_id for m in self.transport.sent_ctrl_messages)
        )

    async def test_blocking_review_resolved_by_simulated_voice_reply(self) -> None:
        review_task = asyncio.create_task(
            _http_request(
                f"{self.base_url}/api/review",
                method="POST",
                payload={
                    "title": "Review Plan",
                    "summary": "Should I merge the PR now?",
                    "conversation_id": "conv-voice",
                    "speak": False,
                    "wait": True,
                    "timeout_s": 5,
                },
            )
        )

        await self._wait_until(lambda: len(self.daemon.state.pending_reviews) == 1)
        review_id = self.daemon.state.pending_reviews[0].id

        # Simulate user tapping [Speak], then speaking over AUDIO_UP
        await self.transport.simulate_ctrl_tx(
            {
                "type": "review_action",
                "id": review_id,
                "conversation_id": "conv-voice",
                "action": "speak",
                "text": "",
            }
        )
        await self.transport.simulate_ctrl_tx(
            {
                "type": "voice_start",
                "stream_id": "vs-1",
                "sample_rate": 16000,
                "conversation_id": "conv-voice",
            }
        )
        await self.transport.simulate_audio_up_pcm(_tone_pcm16(0.05, 16000))
        await self.transport.simulate_ctrl_tx(
            {"type": "voice_end", "stream_id": "vs-1", "reason": "silence"}
        )

        code, body = await review_task
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["review_id"], review_id)
        self.assertEqual(body["action"], "voice_reply")
        self.assertEqual(body["transcript"], self.stt_transcript)
        self.assertEqual(len(self.stt_received_bytes), 1)
        self.assertEqual(len(self.stt_received_bytes[0]), 800 * 2)

    async def test_blocking_review_timeout(self) -> None:
        code, body = await _http_request(
            f"{self.base_url}/api/review",
            method="POST",
            payload={
                "title": "Quick check",
                "summary": "Will time out.",
                "conversation_id": "conv-to",
                "speak": False,
                "wait": True,
                "timeout_s": 0.1,
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(body["action"], "timeout")
        self.assertEqual(body["transcript"], "")
        self.assertEqual(len(self.daemon.state.pending_reviews), 0)

    async def test_standalone_tap_to_talk_dispatches_to_agy(self) -> None:
        self.daemon.state.set_active_conversation("conv-active")
        self.stt_transcript = "Run the firmware build"
        await self.transport.simulate_ctrl_tx(
            {"type": "voice_start", "stream_id": "vs-2", "sample_rate": 16000, "conversation_id": ""}
        )
        await self.transport.simulate_audio_up_pcm(_tone_pcm16(0.025, 16000))
        await self.transport.simulate_ctrl_tx(
            {"type": "voice_end", "stream_id": "vs-2", "reason": "user"}
        )

        await self._wait_until(lambda: len(self.agy.calls) == 1)
        self.assertEqual(self.agy.calls[0], ("Run the firmware build", "conv-active"))

    async def test_device_telemetry_and_mute(self) -> None:
        await self.transport.simulate_status({"battery_pct": 64, "charging": True, "theme": "pixel_buddy"})
        await self.transport.simulate_ctrl_tx({"type": "mute_changed", "muted": True})
        code, status = await _http_request(f"{self.base_url}/api/status")
        self.assertEqual(code, 200)
        self.assertEqual(status["device_state"]["battery_pct"], 64.0)
        self.assertTrue(status["device_state"]["charging"])
        self.assertEqual(status["theme"], "pixel_buddy")
        self.assertTrue(status["muted"])

    async def test_speech_resampling_and_missing_voice_graceful_fallback(self) -> None:
        pcm_22k = _tone_pcm16(0.1, sample_rate=22050)
        pcm_16k = resample_pcm16(pcm_22k, 22050, 16000)
        expected_samples = int(round((len(pcm_22k) // 2) * 16000 / 22050))
        self.assertAlmostEqual(len(pcm_16k) // 2, expected_samples, delta=32)

        # Anti-aliasing check (when av or numpy is available): 10kHz tone at 22050Hz is above
        # 16kHz Nyquist (8kHz) and must be heavily attenuated instead of aliasing into speech band.
        high_22k = _tone_pcm16(0.1, sample_rate=22050, freq_hz=10000.0)
        high_16k = resample_pcm16(high_22k, 22050, 16000)
        high_samples = pcm_bytes_to_samples(high_16k)
        # Skip brief filter startup/tail edges
        mid = high_samples[64:-64] if len(high_samples) > 128 else high_samples
        rms_alias = math.sqrt(sum(float(s) * float(s) for s in mid) / max(1, len(mid)))
        try:
            import numpy as _np  # noqa: F401
            self.assertLess(rms_alias, 400.0, f"Aliasing too high: RMS={rms_alias:.1f}")
        except ImportError:
            pass

        # Conditioning check: DC removal, headroom <= 0.78, edge fades, even sample count
        clipped_dc = samples_to_pcm_bytes(
            [min(32767, max(-32768, 2500 + int(32767 * math.sin(2 * math.pi * 440 * i / 16000)))) for i in range(1601)]
        )
        cond = condition_tts_pcm16(clipped_dc, sample_rate=16000, target_peak=0.78, fade_ms=5.0)
        cond_samples = pcm_bytes_to_samples(cond)
        self.assertEqual(len(cond_samples) % 2, 0)
        self.assertLessEqual(max(abs(s) for s in cond_samples), int(0.79 * 32767))
        self.assertLess(abs(sum(cond_samples) / len(cond_samples)), 50.0)
        self.assertEqual(cond_samples[0], 0)
        self.assertEqual(cond_samples[-1], 0)

        # Missing Piper voice model returns empty bytes without crashing
        with tempfile.TemporaryDirectory() as td:
            cfg = DaemonConfig(piper_voices_dir=Path(td), tts_enabled=True)
            engine = SpeechEngine(cfg)
            audio = await engine.synthesize("Hello Marvin")
            self.assertEqual(audio, b"")

    async def test_audio_down_prebuffer_burst_and_monotonic_pacing(self) -> None:
        # 12 packets (300ms @ 16kHz), prebuffer=4 @ 3ms burst, steady @ 12ms
        pcm = _tone_pcm16(0.30, sample_rate=16000)
        timestamps: list[float] = []

        class _TimedMockTransport(MockBleTransport):
            async def write_audio_down(self, packet: bytes) -> None:
                timestamps.append(asyncio.get_running_loop().time())
                await asyncio.sleep(0.002)  # simulate 2ms BLE write call latency
                await super().write_audio_down(packet)

        cfg = DaemonConfig(
            mock_ble=True,
            ble_audio_pace_s=0.012,
            ble_audio_prebuffer_packets=4,
            ble_audio_burst_pace_s=0.003,
        )
        transport = _TimedMockTransport()
        client = MarvinBleClient(cfg, transport=transport)
        await client.start()
        try:
            ok = await client.stream_pcm_audio(pcm, stream_id="paced-1")
            self.assertTrue(ok)
            self.assertEqual(len(timestamps), 12)
            # Burst of first 4 packets should complete much faster than 4 * steady_pace
            burst_span = timestamps[3] - timestamps[0]
            self.assertLess(burst_span, 0.030)
            # Total duration should be tightly bounded (monotonic, no +2ms/pkt drift stacking!)
            total_span = timestamps[-1] - timestamps[0]
            expected_span = 4 * 0.003 + 7 * (0.012 * 0.985)
            self.assertGreaterEqual(total_span, expected_span * 0.8)
            self.assertLess(total_span, expected_span + 0.060)
        finally:
            await client.stop()

    async def test_low_mtu_audio_down_streaming(self) -> None:
        pcm = _tone_pcm16(0.05, sample_rate=16000)  # 800 samples = 400 ADPCM bytes
        for mtu in (23, 185):
            max_att = max(20, mtu - 3)
            expected_adpcm = min(200, max(14, max_att - PACKET_HEADER_SIZE))
            cfg = DaemonConfig(mock_ble=True, ble_audio_pace_s=0.0)
            transport = MockBleTransport(mtu=mtu)
            client = MarvinBleClient(cfg, transport=transport)
            await client.start()
            try:
                ok = await client.stream_pcm_audio(pcm, stream_id=f"low-mtu-{mtu}")
                self.assertTrue(ok)
                self.assertGreater(len(transport.sent_audio_packets), 2)
                for idx, pkt in enumerate(transport.sent_audio_packets):
                    self.assertLessEqual(len(pkt), max_att)
                    parsed = AdpcmPacket.from_bytes(pkt)
                    self.assertEqual(parsed.seq, idx)
                    if idx < len(transport.sent_audio_packets) - 1:
                        self.assertEqual(len(parsed.payload), expected_adpcm)
                decoded = decode_pcm_stream(transport.sent_audio_packets)
                self.assertEqual(len(decoded), len(pcm))
            finally:
                await client.stop()

    def test_parse_connected_bluetoothctl_devices(self) -> None:
        sample = (
            "Device AA:BB:CC:DD:EE:FF Some Headphones\n"
            "Device 11:22:33:44:55:66 Marvin-CoreS3\n"
        )
        self.assertEqual(
            BleakTransport._parse_connected_bluetoothctl_devices(
                sample, device_name="Marvin-CoreS3"
            ),
            ["11:22:33:44:55:66"],
        )
        self.assertEqual(
            BleakTransport._parse_connected_bluetoothctl_devices(
                sample, device_name="Other", device_address="11:22:33:44:55:66"
            ),
            ["11:22:33:44:55:66"],
        )


if __name__ == "__main__":
    unittest.main()
