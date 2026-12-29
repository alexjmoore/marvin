"""Unit & integration tests for unified persistent Marvin settings, hot-reload, and BLE sync."""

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

from marvin_daemon.adpcm import samples_to_pcm_bytes
from marvin_daemon.ble_client import MockBleTransport
from marvin_daemon.config import (
    CANONICAL_SETTING_KEYS,
    RECOMMENDED_VOICES,
    DaemonConfig,
    list_available_voices,
    save_config,
    validate_settings_patch,
)
from marvin_daemon.main import MarvinDaemon
from marvin_daemon.protocol import DEVICE_SETTING_KEYS, make_set_settings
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


class TestSettingsValidationAndPersistence(unittest.TestCase):
    def test_validate_settings_patch_valid_and_errors(self) -> None:
        valid = validate_settings_patch(
            {
                "theme": "marvin",
                "volume": 180,
                "muted": True,
                "voice": "en_US-amy-medium",
                "tts_enabled": False,
                "speech_rate": 1.25,
                "whisper_model": "small.en",
                "brightness": 160,
                "dim_timeout_s": 30,
                "sleep_timeout_s": 0,
                "auto_rotate": False,
                "rotation": 3,
                "vad_silence_ms": 1500,
                "speak_on_stop": False,
                "auto_review_on_stop": False,
                "voice_cues": False,
                "mode": "buddy",
                "ble_device_name": "Marvin-Desk",
            }
        )
        self.assertEqual(set(valid.keys()), CANONICAL_SETTING_KEYS)
        self.assertEqual(valid["speech_rate"], 1.25)

        bad_cases = [
            {"unknown_key": 1},
            {"theme": "not_a_theme"},
            {"volume": 256},
            {"volume": -1},
            {"volume": True},  # bool must not be accepted as int
            {"muted": "yes"},
            {"voice": "   "},
            {"speech_rate": 0.25},
            {"speech_rate": 2.5},
            {"speech_rate": False},
            {"whisper_model": "large-v99"},
            {"brightness": 5},
            {"dim_timeout_s": 2},
            {"sleep_timeout_s": 2000},
            {"rotation": 4},
            {"vad_silence_ms": 200},
        ]
        for bad in bad_cases:
            with self.assertRaises(ValueError, msg=f"Expected ValueError for {bad!r}"):
                validate_settings_patch(bad)

    def test_atomic_save_and_load_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "nested" / "config.json"
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cfg_path.write_text(json.dumps({"custom_extra": "keep_me"}), encoding="utf-8")

            cfg = DaemonConfig(config_path=cfg_path)
            cfg.apply_settings_patch(
                validate_settings_patch(
                    {
                        "theme": "orb_wave",
                        "volume": 120,
                        "speech_rate": 1.4,
                        "sleep_timeout_s": 0,
                        "auto_rotate": False,
                        "rotation": 2,
                        "speak_on_stop": False,
                    }
                )
            )
            save_config(cfg)

            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(raw["custom_extra"], "keep_me")
            self.assertEqual(raw["theme"], "orb_wave")
            self.assertEqual(raw["volume"], 120)

            reloaded = DaemonConfig.load(config_path=cfg_path)
            self.assertEqual(reloaded.default_theme, "orb_wave")
            self.assertEqual(reloaded.volume, 120)
            self.assertEqual(reloaded.speech_rate, 1.4)
            self.assertEqual(reloaded.sleep_timeout_s, 0)
            self.assertFalse(reloaded.auto_rotate)
            self.assertEqual(reloaded.rotation, 2)
            self.assertFalse(reloaded.speak_on_stop)

    def test_list_available_voices_and_make_set_settings(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vdir = Path(td)
            (vdir / "en_US-lessac-medium.onnx").write_bytes(b"fake")
            (vdir / "nested").mkdir()
            (vdir / "nested" / "en_GB-alan-medium.onnx").write_bytes(b"fake")
            (vdir / "en_US-lessac-medium.onnx.json").write_text("{}", encoding="utf-8")

            voices = list_available_voices(vdir)
            self.assertEqual(voices, ["en_GB-alan-medium", "en_US-lessac-medium"])

        msg = make_set_settings(theme="marvin", volume=140, voice="ignored_host_key", muted=False)
        self.assertEqual(msg, {"type": "set_settings", "theme": "marvin", "volume": 140, "muted": False})


class TestSettingsApiAndDaemonSync(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmp_dir.name)
        self.cfg_path = self.tmp_root / "config.json"
        self.voices_dir = self.tmp_root / "voices"
        self.voices_dir.mkdir()
        (self.voices_dir / "en_US-lessac-medium.onnx").write_bytes(b"fake-onnx")
        (self.voices_dir / "en_US-amy-medium.onnx").write_bytes(b"fake-onnx")

        self.config = DaemonConfig(
            host="127.0.0.1",
            port=0,
            mock_ble=True,
            tts_enabled=True,
            ble_audio_pace_s=0.0,
            piper_voices_dir=self.voices_dir,
            config_path=self.cfg_path,
        )
        self.transport = MockBleTransport()
        self.spoken_texts: list[str] = []

        async def _fake_tts(text: str) -> bytes:
            self.spoken_texts.append(text)
            samples = [int(8000 * math.sin(2 * math.pi * 440 * i / 16000)) for i in range(400)]
            return samples_to_pcm_bytes(samples)

        self.speech = SpeechEngine(self.config, tts_override=_fake_tts)
        self.daemon = MarvinDaemon(self.config, transport=self.transport, speech=self.speech)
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

    async def test_ble_connect_pushes_persisted_device_settings(self) -> None:
        set_msgs = [m for m in self.transport.sent_ctrl_messages if m.get("type") == "set_settings"]
        self.assertGreaterEqual(len(set_msgs), 1)
        initial = set_msgs[0]
        for key in DEVICE_SETTING_KEYS:
            self.assertIn(key, initial)
        self.assertEqual(initial["volume"], 152)
        self.assertEqual(initial["brightness"], 200)
        self.assertTrue(initial["auto_rotate"])

    async def test_get_and_post_settings_persistence_and_hot_reload(self) -> None:
        code, got = await _http(f"{self.base_url}/api/settings")
        self.assertEqual(code, 200)
        self.assertTrue(got["ok"])
        self.assertTrue(got["ble_connected"])
        self.assertEqual(got["config_path"], str(self.cfg_path))
        self.assertEqual(got["installed_voices"], ["en_US-amy-medium", "en_US-lessac-medium"])
        self.assertEqual(got["recommended_voices"], list(RECOMMENDED_VOICES))
        self.assertEqual(set(got["settings"].keys()), CANONICAL_SETTING_KEYS)

        # Invalid value -> HTTP 400
        code, err = await _http(
            f"{self.base_url}/api/settings",
            method="POST",
            payload={"volume": 999},
        )
        self.assertEqual(code, 400)
        self.assertFalse(err["ok"])
        self.assertIn("volume", err["error"])

        # Simulate cached models to confirm hot-reload clears them on voice/whisper_model change
        self.speech._piper_voice = object()
        self.speech._whisper_model = object()

        # Partial update with both device and host settings
        self.transport.sent_ctrl_messages.clear()
        code, updated = await _http(
            f"{self.base_url}/api/settings",
            method="POST",
            payload={
                "theme": "pixel_buddy",
                "volume": 130,
                "voice": "en_US-amy-medium",
                "speech_rate": 1.3,
                "whisper_model": "small.en",
                "auto_rotate": False,
                "rotation": 0,
            },
        )
        self.assertEqual(code, 200)
        self.assertTrue(updated["ok"])
        self.assertTrue(updated["pushed_to_device"])
        self.assertEqual(updated["settings"]["theme"], "pixel_buddy")
        self.assertEqual(updated["settings"]["volume"], 130)
        self.assertEqual(updated["settings"]["voice"], "en_US-amy-medium")
        self.assertEqual(updated["settings"]["speech_rate"], 1.3)
        self.assertIsNone(self.speech._piper_voice)
        self.assertIsNone(self.speech._whisper_model)

        # Only device keys were sent in CTRL_RX set_settings
        set_msgs = [m for m in self.transport.sent_ctrl_messages if m.get("type") == "set_settings"]
        self.assertEqual(len(set_msgs), 1)
        self.assertEqual(
            set_msgs[0],
            {
                "type": "set_settings",
                "theme": "pixel_buddy",
                "volume": 130,
                "auto_rotate": False,
                "rotation": 0,
            },
        )

        # Persisted on disk
        disk = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(disk["theme"], "pixel_buddy")
        self.assertEqual(disk["volume"], 130)
        self.assertEqual(disk["voice"], "en_US-amy-medium")
        self.assertEqual(disk["speech_rate"], 1.3)

        # Host-only update should not push BLE set_settings
        self.transport.sent_ctrl_messages.clear()
        code, host_only = await _http(
            f"{self.base_url}/api/settings",
            method="POST",
            payload={"speak_on_stop": False},
        )
        self.assertEqual(code, 200)
        self.assertFalse(host_only["pushed_to_device"])
        self.assertEqual(self.transport.sent_ctrl_messages, [])

    async def test_device_theme_and_mute_changes_persist_to_disk(self) -> None:
        await self.transport.simulate_ctrl_tx({"type": "theme_changed", "theme": "marvin"})
        await self.transport.simulate_ctrl_tx({"type": "mute_changed", "muted": True})

        disk = json.loads(self.cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(disk["theme"], "marvin")
        self.assertTrue(disk["muted"])
        self.assertEqual(self.daemon.config.default_theme, "marvin")
        self.assertTrue(self.daemon.config.muted)

    async def test_stop_hook_respects_speak_on_stop_and_auto_review_on_stop(self) -> None:
        # Disable both speak_on_stop and auto_review_on_stop
        code, _ = await _http(
            f"{self.base_url}/api/settings",
            method="POST",
            payload={"speak_on_stop": False, "auto_review_on_stop": False},
        )
        self.assertEqual(code, 200)
        self.transport.sent_ctrl_messages.clear()
        self.spoken_texts.clear()

        code, _ = await _http(
            f"{self.base_url}/api/event",
            method="POST",
            payload={"hook_event": "Stop", "conversation_id": "conv-s1", "summary": "All done."},
        )
        self.assertEqual(code, 200)
        await self._wait_until(
            lambda: any(m.get("type") == "toast" for m in self.transport.sent_ctrl_messages)
        )
        self.assertFalse(any(m.get("type") == "review_card" for m in self.transport.sent_ctrl_messages))
        self.assertEqual(self.spoken_texts, [])
        self.assertEqual(len(self.daemon.state.pending_reviews), 0)

        # Re-enable auto_review_on_stop (keep speak_on_stop=False)
        code, _ = await _http(
            f"{self.base_url}/api/settings",
            method="POST",
            payload={"auto_review_on_stop": True, "speak_on_stop": False},
        )
        self.assertEqual(code, 200)
        self.transport.sent_ctrl_messages.clear()

        code, _ = await _http(
            f"{self.base_url}/api/event",
            method="POST",
            payload={"hook_event": "Stop", "conversation_id": "conv-s2", "summary": "Review me."},
        )
        self.assertEqual(code, 200)
        await self._wait_until(
            lambda: any(m.get("type") == "review_card" for m in self.transport.sent_ctrl_messages)
        )
        review_msg = [m for m in self.transport.sent_ctrl_messages if m.get("type") == "review_card"][-1]
        self.assertFalse(review_msg["speak"])
        self.assertEqual(self.spoken_texts, [])

    def test_speech_rate_passed_as_piper_length_scale(self) -> None:
        captured: dict[str, Any] = {}

        class _DummyChunk:
            def __init__(self) -> None:
                self.audio_int16_bytes = b"\x00\x00" * 160
                self.sample_rate = 22050

        class _DummyVoice:
            def synthesize_wav(self, *_args: Any, **_kwargs: Any) -> None:
                pass

            def synthesize(self, text: str, syn_config: Any = None) -> list[_DummyChunk]:
                captured["text"] = text
                captured["syn_config"] = syn_config
                return [_DummyChunk()]

        cfg = DaemonConfig(speech_rate=1.25)
        engine = SpeechEngine(cfg)
        pcm, sr = engine._synthesize_with_python_piper(_DummyVoice(), "Speed check")
        self.assertEqual(sr, 22050)
        self.assertGreater(len(pcm), 0)
        self.assertEqual(captured["text"], "Speed check")
        syn_cfg = captured["syn_config"]
        if syn_cfg is not None:
            self.assertAlmostEqual(syn_cfg.length_scale, 0.8, places=4)


if __name__ == "__main__":
    unittest.main()
