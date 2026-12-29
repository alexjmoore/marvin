"""Unit & integration tests for Marvin Desktop Buddy mode, multi-conv tracker, and local voice commands."""

from __future__ import annotations

import asyncio
import json
import math
import random
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from marvin_daemon.adpcm import samples_to_pcm_bytes
from marvin_daemon.agy_bridge import AgyBridge, AgyTurnResult
from marvin_daemon.ble_client import MockBleTransport
from marvin_daemon.buddy_commands import handle_buddy_command, is_switch_to_buddy_command
from marvin_daemon.config import DaemonConfig, validate_settings_patch
from marvin_daemon.main import MarvinDaemon, config_from_args
from marvin_daemon.speech import WHISPER_INITIAL_PROMPT, SpeechEngine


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


class _GuardAgyBridge(AgyBridge):
    """Records any CLI dispatch so tests can assert Buddy mode NEVER spawns Antigravity turns."""

    def __init__(self, config: DaemonConfig) -> None:
        super().__init__(config)
        self.calls: list[str] = []

    async def send_prompt(
        self,
        prompt: str,
        *,
        conversation_id: str | None = None,
        workspace: str | None = None,
        on_state: Any = None,
    ) -> AgyTurnResult:
        self.calls.append(prompt)
        return AgyTurnResult(ok=True, conversation_id="cli-1", summary="Done.")


class TestBuddyMode(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.cfg_path = Path(self._tmp_dir.name) / "config.json"
        self.config = DaemonConfig(
            host="127.0.0.1",
            port=0,
            mock_ble=True,
            tts_enabled=True,
            voice_cues=True,
            mode="buddy",
            volume=152,
            brightness=180,
            ble_audio_pace_s=0.0,
            config_path=self.cfg_path,
        )
        self.transport = MockBleTransport()
        self.spoken_texts: list[str] = []
        self.stt_text = "status"

        async def _fake_stt(_pcm: bytes, _sr: int) -> str:
            return self.stt_text

        async def _fake_tts(text: str) -> bytes:
            self.spoken_texts.append(text)
            return _tone_pcm()

        self.speech = SpeechEngine(self.config, stt_override=_fake_stt, tts_override=_fake_tts)
        self.agy = _GuardAgyBridge(self.config)
        self.daemon = MarvinDaemon(
            self.config,
            transport=self.transport,
            speech=self.speech,
            agy_bridge=self.agy,
            warm_cues_on_start=False,
            buddy_relax_delay_s=0.06,
            buddy_start_debounce_s=10.0,
            buddy_error_debounce_s=10.0,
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

    async def _speak_to_marvin(self, transcript: str, stream_id: str) -> None:
        self.stt_text = transcript
        await self.transport.simulate_ctrl_tx(
            {"type": "voice_start", "stream_id": stream_id, "sample_rate": 16000, "conversation_id": ""}
        )
        await self.transport.simulate_audio_up_pcm(_tone_pcm())
        await self.transport.simulate_ctrl_tx(
            {"type": "voice_end", "stream_id": stream_id, "reason": "vad_silence"}
        )

    def test_mode_validation_and_cli_flag(self) -> None:
        self.assertEqual(validate_settings_patch({"mode": "buddy"}), {"mode": "buddy"})
        self.assertEqual(validate_settings_patch({"mode": "interactive"}), {"mode": "interactive"})
        with self.assertRaises(ValueError):
            validate_settings_patch({"mode": "autonomous"})

        cfg = config_from_args(["--mode", "buddy", "--mock-ble"])
        self.assertEqual(cfg.mode, "buddy")
        for phrase in (
            "Switch to buddy mode",
            "buddy mode",
            "Study mode.",
            "body mode",
            "bobby mode",
            "desktop buddy",
            "Buddy!",
            "enter study mode",
        ):
            self.assertTrue(
                is_switch_to_buddy_command(phrase), f"Expected buddy match for {phrase!r}"
            )
        for non_cmd in (
            "Tell me how buddy mode is implemented",
            "help me build a study mode feature",
            "let's review the study mode tests tomorrow morning",
        ):
            self.assertFalse(
                is_switch_to_buddy_command(non_cmd), f"Did not expect buddy match for {non_cmd!r}"
            )

    def test_whisper_transcribe_passes_initial_prompt(self) -> None:
        calls: list[dict[str, Any]] = []

        class _FakeSegment:
            def __init__(self, text: str) -> None:
                self.text = text

        class _FakeWhisperModel:
            def transcribe(self, _audio: Any, **kwargs: Any) -> tuple[list[Any], object]:
                calls.append(kwargs)
                if kwargs.get("vad_filter"):
                    return [], object()  # trigger vad_filter=False retry
                return [_FakeSegment("Buddy mode.")], object()

        engine = SpeechEngine(DaemonConfig())
        engine._whisper_model = _FakeWhisperModel()
        text = engine._transcribe_sync(_tone_pcm(), 16000)
        self.assertEqual(text, "Buddy mode.")
        self.assertEqual(len(calls), 2)
        for call_kwargs in calls:
            self.assertEqual(call_kwargs.get("initial_prompt"), WHISPER_INITIAL_PROMPT)
            self.assertIn("buddy mode", call_kwargs["initial_prompt"])
            self.assertIs(call_kwargs.get("condition_on_previous_text"), False)

    async def test_mode_setting_api_health_status_and_persistence(self) -> None:
        code, health = await _http(f"{self.base_url}/health")
        self.assertEqual(code, 200)
        self.assertEqual(health["mode"], "buddy")

        code, status = await _http(f"{self.base_url}/api/status")
        self.assertEqual(code, 200)
        self.assertEqual(status["mode"], "buddy")
        self.assertIn("conversations_summary", status)

        # Switch to interactive via POST /api/settings and verify toast + persistence
        code, res = await _http(
            f"{self.base_url}/api/settings", method="POST", payload={"mode": "interactive"}
        )
        self.assertEqual(code, 200)
        self.assertEqual(res["settings"]["mode"], "interactive")
        self.assertEqual(json.loads(self.cfg_path.read_text(encoding="utf-8"))["mode"], "interactive")
        self.assertTrue(
            any(m.get("type") == "toast" and "Interactive mode" in m.get("text", "") for m in self.transport.sent_ctrl_messages)
        )

    async def test_buddy_multi_conversation_hooks_no_review_cards_and_debouncing(self) -> None:
        # Two rapid SessionStarts -> second cue debounced
        for cid, ws in (("conv-a", "/work/marvin"), ("conv-b", "/work/backend")):
            code, _ = await _http(
                f"{self.base_url}/api/event",
                method="POST",
                payload={"hook_event": "SessionStart", "conversation_id": cid, "workspace": ws},
            )
            self.assertEqual(code, 200)
        await self._wait_until(lambda: len(self.daemon.state.conversations) == 2)
        await asyncio.sleep(0.03)
        start_cues = [t for t in self.spoken_texts if t in ("New task!", "Here we go.", "Let's roll.")]
        self.assertEqual(len(start_cues), 1)

        # Both convs running tools -> friendly tool labels
        await _http(
            f"{self.base_url}/api/event",
            method="POST",
            payload={"hook_event": "PreToolUse", "conversation_id": "conv-a", "workspace": "/work/marvin", "tool_name": "run_command"},
        )
        await _http(
            f"{self.base_url}/api/event",
            method="POST",
            payload={"hook_event": "PreToolUse", "conversation_id": "conv-b", "workspace": "/work/backend", "tool_name": "edit_file"},
        )
        await self._wait_until(
            lambda: self.daemon.state.conversations["conv-b"].last_tool == "Editing code"
        )
        self.assertEqual(self.daemon.state.conversations["conv-a"].last_tool, "Running shell")
        self.assertEqual(self.daemon.state.status_text, "Editing code")
        self.assertEqual(self.daemon.state.task, "2 active")

        # Two rapid PostToolUse errors -> error cue debounced (only 1 spoken)
        self.spoken_texts.clear()
        for _ in range(2):
            await _http(
                f"{self.base_url}/api/event",
                method="POST",
                payload={"hook_event": "PostToolUse", "conversation_id": "conv-a", "workspace": "/work/marvin", "tool_name": "run_command", "error": "exit 1"},
            )
        await asyncio.sleep(0.04)
        self.assertEqual(len(self.spoken_texts), 1)

        # conv-a finishes (Stop) while conv-b is STILL working:
        # Must NOT push a Review Card, speaks concise summary, then relaxes back to 'working' (for conv-b)!
        self.spoken_texts.clear()
        await _http(
            f"{self.base_url}/api/event",
            method="POST",
            payload={
                "hook_event": "Stop",
                "conversation_id": "conv-a",
                "workspace": "/work/marvin",
                "summary": "Fixed the BLE audio buffer. Ready for testing.",
            },
        )
        await self._wait_until(lambda: len(self.spoken_texts) >= 1)
        self.assertIn("Finished in marvin.", self.spoken_texts[0])
        self.assertEqual(self.daemon.state.pending_reviews, [])
        self.assertFalse(
            any(m.get("type") == "review_card" for m in self.transport.sent_ctrl_messages)
        )

        # After relax delay, face returns to 'working' because conv-b is still running!
        await self._wait_until(lambda: self.daemon.state.expression == "working")
        self.assertEqual(self.daemon.state.task, "backend")

        # Now conv-b finishes -> after relax delay, face relaxes to 'idle'
        await _http(
            f"{self.base_url}/api/event",
            method="POST",
            payload={"hook_event": "Stop", "conversation_id": "conv-b", "workspace": "/work/backend", "summary": ""},
        )
        await self._wait_until(lambda: self.daemon.state.expression == "idle")
        self.assertEqual(self.agy.calls, [])

    async def test_all_local_buddy_voice_commands_never_spawn_agy(self) -> None:
        # Seed one running conversation & battery telemetry
        self.daemon.state.update_conversation_status(
            "conv-1", workspace="/work/marvin", status="working", last_tool="Editing code"
        )
        self.daemon.state.update_device_telemetry({"battery_pct": 38, "charging": False})

        # 1. Status report
        res = await handle_buddy_command("What's happening?", self.daemon)
        self.assertEqual(res.intent, "status")
        self.assertIn("marvin", res.reply.lower())

        # 2. Themes (plus verify 'hey marvin' is a greeting, NOT a theme switch!)
        res_hi = await handle_buddy_command("Hey Marvin", self.daemon)
        self.assertEqual(res_hi.intent, "hello")
        self.assertEqual(self.daemon.state.theme, "cyber_bot")

        res_pix = await handle_buddy_command("switch to pixel", self.daemon)
        self.assertEqual(res_pix.intent, "theme_switch")
        self.assertEqual(self.daemon.state.theme, "pixel_buddy")

        res_next = await handle_buddy_command("next face", self.daemon)
        self.assertEqual(res_next.intent, "theme_switch")
        self.assertEqual(self.daemon.state.theme, "orb_wave")

        res_marv = await handle_buddy_command("marvin face", self.daemon)
        self.assertEqual(res_marv.intent, "theme_switch")
        self.assertEqual(self.daemon.state.theme, "marvin")

        # 3. Volume & Mute
        res_up = await handle_buddy_command("louder", self.daemon)
        self.assertEqual(res_up.intent, "volume_up")
        self.assertEqual(self.daemon.config.volume, 192)

        res_down = await handle_buddy_command("volume down", self.daemon)
        self.assertEqual(res_down.intent, "volume_down")
        self.assertEqual(self.daemon.config.volume, 152)

        res_max = await handle_buddy_command("max volume", self.daemon)
        self.assertEqual(res_max.intent, "volume_max")
        self.assertEqual(self.daemon.config.volume, 255)

        res_mute = await handle_buddy_command("be quiet", self.daemon)
        self.assertEqual(res_mute.intent, "mute")
        self.assertTrue(self.daemon.state.muted)

        res_unmute = await handle_buddy_command("unmute", self.daemon)
        self.assertEqual(res_unmute.intent, "unmute")
        self.assertFalse(self.daemon.state.muted)

        # 4. Brightness & Auto-rotate
        res_br = await handle_buddy_command("brighter", self.daemon)
        self.assertEqual(res_br.intent, "brightness_up")
        self.assertEqual(self.daemon.config.brightness, 225)

        res_dm = await handle_buddy_command("dimmer", self.daemon)
        self.assertEqual(res_dm.intent, "brightness_down")
        self.assertEqual(self.daemon.config.brightness, 180)

        res_ar_off = await handle_buddy_command("auto rotate off", self.daemon)
        self.assertEqual(res_ar_off.intent, "auto_rotate_off")
        self.assertFalse(self.daemon.config.auto_rotate)

        res_ar_on = await handle_buddy_command("auto rotate on", self.daemon)
        self.assertEqual(res_ar_on.intent, "auto_rotate_on")
        self.assertTrue(self.daemon.config.auto_rotate)

        # 5. Battery & Time
        res_bat = await handle_buddy_command("how's the battery", self.daemon)
        self.assertEqual(res_bat.intent, "battery")
        self.assertIn("38 percent", res_bat.reply)

        res_time = await handle_buddy_command(
            "what time is it", self.daemon, now=datetime(2026, 12, 29, 18, 8)
        )
        self.assertEqual(res_time.intent, "time")
        self.assertIn("6:08 PM", res_time.reply)

        # 6. Toy personality
        self.assertEqual((await handle_buddy_command("thank you", self.daemon)).intent, "thanks")
        self.assertEqual((await handle_buddy_command("goodnight", self.daemon)).intent, "sleep")
        self.assertEqual(self.daemon.state.expression, "sleepy")
        self.assertEqual((await handle_buddy_command("wake up", self.daemon)).intent, "wake")
        self.assertEqual((await handle_buddy_command("tell me a joke", self.daemon)).intent, "joke")

        # 7. Unrecognized command stays strictly local (NEVER spawns Antigravity!)
        res_unk = await handle_buddy_command("refactor the entire database schema", self.daemon)
        self.assertEqual(res_unk.intent, "unknown")
        self.assertEqual(res_unk.toast, "Buddy mode")
        self.assertTrue(len(res_unk.reply) > 10)

        # 8. Mode switch buddy -> interactive -> voice switch back to buddy via BLE voice_end
        res_int = await handle_buddy_command("switch to interactive mode", self.daemon)
        self.assertEqual(res_int.intent, "mode_interactive")
        self.assertEqual(self.daemon.config.mode, "interactive")

        await self._speak_to_marvin("switch to buddy mode", "mic-to-buddy")
        await self._wait_until(lambda: self.daemon.config.mode == "buddy")

        # And voice command inside Buddy mode via BLE voice_end also stays local
        self.spoken_texts.clear()
        await self._speak_to_marvin("battery", "mic-bat")
        await self._wait_until(lambda: any("38 percent" in t for t in self.spoken_texts))

        # ZERO Antigravity CLI dispatches across all commands!
        self.assertEqual(self.agy.calls, [])

    async def test_mood_aware_small_talk_mini_games_memory_and_varied_fallback(self) -> None:
        rng = random.Random(42)

        # Mood-aware "how are you?": 1) low battery (not charging)
        self.daemon.state.update_device_telemetry({"battery_pct": 15, "charging": False})
        r_low = await handle_buddy_command("How are you?", self.daemon)
        self.assertEqual(r_low.intent, "how_are_you")
        self.assertEqual(r_low.expression, "sleepy")
        self.assertIn("15 percent", r_low.reply)

        # 2) healthy battery + running tasks
        self.daemon.state.update_device_telemetry({"battery_pct": 85, "charging": True})
        self.daemon.state.update_conversation_status(
            "conv-busy", workspace="/work/marvin", status="working", last_tool="Editing code"
        )
        r_busy = await handle_buddy_command("How's it going?", self.daemon)
        self.assertEqual(r_busy.intent, "how_are_you")
        self.assertEqual(r_busy.expression, "working")
        self.assertIn("1 active task", r_busy.reply)

        # 3) healthy battery + idle
        self.daemon.state.update_conversation_status(
            "conv-busy", workspace="/work/marvin", status="done", last_summary="Deployed cleanly."
        )
        r_idle = await handle_buddy_command("Doing alright?", self.daemon)
        self.assertEqual(r_idle.intent, "how_are_you")
        self.assertEqual(r_idle.expression, "happy")

        # "what finished" / "last update"
        r_last = await handle_buddy_command("What finished?", self.daemon)
        self.assertEqual(r_last.intent, "last_update")
        self.assertIn("Deployed cleanly.", r_last.reply)

        # Time-of-day greetings, self-intro, empathy, praise, testing, goodbye
        self.assertEqual((await handle_buddy_command("Good morning", self.daemon)).intent, "greeting_morning")
        self.assertEqual((await handle_buddy_command("Good afternoon", self.daemon)).intent, "greeting_afternoon")
        self.assertEqual((await handle_buddy_command("Good evening", self.daemon)).intent, "greeting_evening")
        self.assertEqual((await handle_buddy_command("Who are you?", self.daemon)).intent, "who_are_you")
        self.assertEqual((await handle_buddy_command("I'm tired", self.daemon)).intent, "empathy")
        self.assertEqual((await handle_buddy_command("You're cute", self.daemon)).intent, "praise")
        self.assertEqual((await handle_buddy_command("Can you hear me?", self.daemon)).intent, "testing")
        self.assertEqual((await handle_buddy_command("See you later", self.daemon)).intent, "goodbye")

        # Date & day
        r_date = await handle_buddy_command(
            "What's the date?", self.daemon, now=datetime(2026, 12, 29, 18, 25)
        )
        self.assertEqual(r_date.intent, "date")
        self.assertIn("Tuesday, December 29", r_date.reply)

        # Coin flip, d6/d20 dice, magic 8-ball, pep talk
        r_coin = await handle_buddy_command("Flip a coin", self.daemon, rng=rng)
        self.assertEqual(r_coin.intent, "coin_flip")
        self.assertIn(r_coin.reply, ("Heads!", "Tails!"))

        r_d6 = await handle_buddy_command("Roll a die", self.daemon, rng=rng)
        self.assertEqual(r_d6.intent, "dice_roll")
        self.assertIn("d6", r_d6.toast)

        r_d20 = await handle_buddy_command("Roll a d20", self.daemon, rng=rng)
        self.assertEqual(r_d20.intent, "dice_roll")
        self.assertIn("d20", r_d20.reply)

        r_8 = await handle_buddy_command("Should I deploy right now?", self.daemon)
        self.assertEqual(r_8.intent, "eight_ball")

        r_pep1 = await handle_buddy_command("Give me a pep talk", self.daemon)
        self.assertEqual(r_pep1.intent, "pep_talk")
        r_pep2 = await handle_buddy_command("Another one", self.daemon)
        self.assertEqual(r_pep2.intent, "pep_talk")
        self.assertNotEqual(r_pep1.reply, r_pep2.reply)

        # "another one" after a joke gives a different joke, and "repeat that" repeats it!
        r_j1 = await handle_buddy_command("Tell me a joke", self.daemon)
        self.assertEqual(r_j1.intent, "joke")
        r_j2 = await handle_buddy_command("Another one", self.daemon)
        self.assertEqual(r_j2.intent, "joke")
        self.assertNotEqual(r_j1.reply, r_j2.reply)

        r_rep = await handle_buddy_command("Repeat that", self.daemon)
        self.assertEqual(r_rep.intent, "repeat")
        self.assertEqual(r_rep.reply, r_j2.reply)

        # Varied natural fallback never repeats back-to-back and never calls AgyBridge
        fb1 = await handle_buddy_command("obscure quantum query one", self.daemon)
        fb2 = await handle_buddy_command("obscure quantum query two", self.daemon)
        fb3 = await handle_buddy_command("obscure quantum query three", self.daemon)
        self.assertEqual({fb1.intent, fb2.intent, fb3.intent}, {"unknown"})
        self.assertEqual(len({fb1.reply, fb2.reply, fb3.reply}), 3)
        self.assertEqual(self.agy.calls, [])

    async def test_buddy_desk_timers_set_status_cancel_and_fire(self) -> None:
        # Set 5 minute timer via voice words
        r_set = await handle_buddy_command("Set a timer for five minutes", self.daemon)
        self.assertEqual(r_set.intent, "timer_set")
        self.assertIsNotNone(self.daemon.state.active_timer)
        assert self.daemon.state.active_timer is not None
        self.assertAlmostEqual(self.daemon.state.active_timer.duration_s, 300.0)

        # Check remaining time
        r_st = await handle_buddy_command("How much time left?", self.daemon)
        self.assertEqual(r_st.intent, "timer_status")
        self.assertIn("minute", r_st.reply)

        # Cancel timer
        r_can = await handle_buddy_command("Cancel timer", self.daemon)
        self.assertEqual(r_can.intent, "timer_cancel")
        self.assertIsNone(self.daemon.state.active_timer)

        # Pomodoro shortcut
        r_pom = await handle_buddy_command("Start a pomodoro", self.daemon)
        self.assertEqual(r_pom.intent, "timer_set")
        assert self.daemon.state.active_timer is not None
        self.assertEqual(self.daemon.state.active_timer.label, "Pomodoro")
        self.assertAlmostEqual(self.daemon.state.active_timer.duration_s, 1500.0)
        self.daemon.cancel_desk_timer()

        # Verify actual timer firing wakes happy + toast + spoken completion
        self.spoken_texts.clear()
        self.transport.sent_ctrl_messages.clear()
        self.daemon.start_desk_timer(0.05, "quick")
        await self._wait_until(
            lambda: any("Time's up!" in t for t in self.spoken_texts), timeout=2.0
        )
        self.assertIsNone(self.daemon.state.active_timer)
        self.assertTrue(
            any(m.get("type") == "toast" and "Timer done!" in m.get("text", "") for m in self.transport.sent_ctrl_messages)
        )
        self.assertEqual(self.agy.calls, [])


if __name__ == "__main__":
    unittest.main()
