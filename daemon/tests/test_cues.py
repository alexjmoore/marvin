"""Unit & integration tests for VoiceCueBank, talk_request auto_record, and button cues."""

from __future__ import annotations

import asyncio
import math
import random
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

from marvin_daemon.adpcm import samples_to_pcm_bytes
from marvin_daemon.agy_bridge import AgyBridge, AgyTurnResult
from marvin_daemon.ble_client import MockBleTransport
from marvin_daemon.config import DaemonConfig
from marvin_daemon.cues import DEFAULT_CUE_PHRASES, VoiceCueBank
from marvin_daemon.main import MarvinDaemon
from marvin_daemon.protocol import (
    AudioStartMessage,
    TalkRequestMessage,
    make_audio_start,
    parse_ctrl_tx,
)
from marvin_daemon.speech import SpeechEngine


def _short_pcm() -> bytes:
    samples = [int(9000 * math.sin(2 * math.pi * 520 * i / 16000)) for i in range(400)]
    return samples_to_pcm_bytes(samples)


class _StubAgy(AgyBridge):
    def __init__(self, config: DaemonConfig) -> None:
        super().__init__(config)
        self.prompts: list[str] = []

    async def send_prompt(
        self,
        prompt: str,
        *,
        conversation_id: str | None = None,
        workspace: str | None = None,
        on_state: Any = None,
    ) -> AgyTurnResult:
        self.prompts.append(prompt)
        return AgyTurnResult(ok=True, conversation_id=conversation_id or "c-1", summary="Done.")


class TestVoiceCueBank(unittest.IsolatedAsyncioTestCase):
    def test_non_repeating_shuffled_rotation(self) -> None:
        bank = VoiceCueBank(rng=random.Random(42))
        pool = DEFAULT_CUE_PHRASES["listen_prompt"]
        picks = [bank.next_phrase("listen_prompt") for _ in range(len(pool) * 4)]

        # Every full bag of len(pool) contains each phrase exactly once
        for bag_idx in range(4):
            chunk = picks[bag_idx * len(pool) : (bag_idx + 1) * len(pool)]
            self.assertEqual(set(chunk), set(pool))

        # No adjacent duplicates across the entire sequence (including across bag boundaries)
        for prev, curr in zip(picks, picks[1:]):
            self.assertNotEqual(prev, curr)

    async def test_warmup_cache_hits_and_invalidation(self) -> None:
        synth_calls: list[str] = []

        async def _fake_tts(text: str) -> bytes:
            synth_calls.append(text)
            return _short_pcm()

        cfg = DaemonConfig(tts_enabled=True)
        speech = SpeechEngine(cfg, tts_override=_fake_tts)
        bank = VoiceCueBank(
            phrases={"listen_prompt": ("Hmm?", "Yes?"), "submitted": ("Got it.",)},
            rng=random.Random(7),
        )

        warmed = await bank.warm_up(speech, adpcm_bytes=200)
        self.assertEqual(warmed, 3)
        self.assertEqual(len(synth_calls), 3)

        # Subsequent cue fetches must hit RAM cache with zero additional synthesize() calls
        phrase, pkts = await bank.get_next_cue("listen_prompt", speech, adpcm_bytes=200)
        self.assertIn(phrase, ("Hmm?", "Yes?"))
        self.assertEqual(len(pkts), 1)
        self.assertEqual(len(synth_calls), 3)

        # Invalidation forces fresh synthesis on next request
        bank.invalidate()
        self.assertEqual(bank.cached_phrase_count, 0)
        _phrase2, pkts2 = await bank.get_next_cue("submitted", speech, adpcm_bytes=200)
        self.assertEqual(len(pkts2), 1)
        self.assertEqual(len(synth_calls), 4)

    def test_protocol_talk_request_and_audio_start_auto_record(self) -> None:
        parsed = parse_ctrl_tx({"type": "talk_request", "conversation_id": "conv-99"})
        self.assertEqual(parsed, TalkRequestMessage(conversation_id="conv-99"))

        msg_plain = AudioStartMessage(stream_id="s1", sample_rate=16000).to_dict()
        self.assertEqual(msg_plain, {"type": "audio_start", "stream_id": "s1", "sample_rate": 16000})

        msg_auto = make_audio_start(
            "s2", sample_rate=16000, auto_record=True, conversation_id="conv-99"
        )
        self.assertEqual(
            msg_auto,
            {
                "type": "audio_start",
                "stream_id": "s2",
                "sample_rate": 16000,
                "auto_record": True,
                "conversation_id": "conv-99",
            },
        )


class TestDaemonVoiceCueFlows(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.config = DaemonConfig(
            host="127.0.0.1",
            port=0,
            mock_ble=True,
            tts_enabled=True,
            voice_cues=True,
            ble_audio_pace_s=0.0,
            config_path=Path(self._tmp_dir.name) / "config.json",
        )
        self.transport = MockBleTransport()
        self.synthesized: list[str] = []

        async def _fake_tts(text: str) -> bytes:
            self.synthesized.append(text)
            return _short_pcm()

        async def _fake_stt(_pcm: bytes, _sr: int) -> str:
            return "Check the tests"

        self.speech = SpeechEngine(self.config, stt_override=_fake_stt, tts_override=_fake_tts)
        self.agy = _StubAgy(self.config)
        self.cues = VoiceCueBank(rng=random.Random(123))
        self.daemon = MarvinDaemon(
            self.config,
            transport=self.transport,
            speech=self.speech,
            agy_bridge=self.agy,
            cues=self.cues,
            warm_cues_on_start=False,
            theme_cue_debounce_s=0.03,
        )
        await self.daemon.start()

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

    async def test_talk_request_streams_listen_prompt_with_auto_record(self) -> None:
        self.transport.sent_ctrl_messages.clear()
        self.transport.sent_audio_packets.clear()

        await self.transport.simulate_ctrl_tx(
            {"type": "talk_request", "conversation_id": "conv-btn-a"}
        )

        await self._wait_until(
            lambda: any(m.get("type") == "audio_end" for m in self.transport.sent_ctrl_messages)
        )
        starts = [m for m in self.transport.sent_ctrl_messages if m.get("type") == "audio_start"]
        self.assertEqual(len(starts), 1)
        self.assertTrue(starts[0].get("auto_record"))
        self.assertEqual(starts[0].get("conversation_id"), "conv-btn-a")
        self.assertGreaterEqual(len(self.transport.sent_audio_packets), 1)
        self.assertIn(self.synthesized[-1], DEFAULT_CUE_PHRASES["listen_prompt"])

    async def test_voice_cues_disabled_skips_cue_audio(self) -> None:
        self.config.voice_cues = False
        self.transport.sent_ctrl_messages.clear()
        self.transport.sent_audio_packets.clear()

        await self.transport.simulate_ctrl_tx({"type": "talk_request", "conversation_id": "c-off"})
        await self.transport.simulate_ctrl_tx({"type": "theme_changed", "theme": "marvin"})
        await asyncio.sleep(0.06)

        self.assertFalse(any(m.get("type") == "audio_start" for m in self.transport.sent_ctrl_messages))
        self.assertEqual(self.transport.sent_audio_packets, [])
        self.assertEqual(self.synthesized, [])

    async def test_rapid_theme_clicks_debounce_to_final_theme(self) -> None:
        self.synthesized.clear()
        await self.transport.simulate_ctrl_tx({"type": "theme_changed", "theme": "marvin"})
        await self.transport.simulate_ctrl_tx({"type": "theme_changed", "theme": "pixel_buddy"})
        await self.transport.simulate_ctrl_tx({"type": "theme_changed", "theme": "orb_wave"})

        await self._wait_until(lambda: len(self.synthesized) == 1)
        self.assertIn(self.synthesized[0], DEFAULT_CUE_PHRASES["theme_orb_wave"])

    async def test_voice_end_and_review_actions_play_cues(self) -> None:
        # Review dismiss cue
        card = self.daemon.state.create_review(
            title="Done", summary="Summary", conversation_id="c-1", blocking=False
        )
        self.synthesized.clear()
        await self.transport.simulate_ctrl_tx(
            {"type": "review_action", "id": card.id, "conversation_id": "c-1", "action": "dismiss", "text": ""}
        )
        await self._wait_until(lambda: len(self.synthesized) == 1)
        self.assertIn(self.synthesized[0], DEFAULT_CUE_PHRASES["review_dismiss"])

        # Voice end submitted cue
        self.synthesized.clear()
        await self.transport.simulate_ctrl_tx(
            {"type": "voice_start", "stream_id": "vs-cue", "sample_rate": 16000, "conversation_id": "c-1"}
        )
        await self.transport.simulate_audio_up_pcm(_short_pcm())
        await self.transport.simulate_ctrl_tx(
            {"type": "voice_end", "stream_id": "vs-cue", "reason": "vad_silence"}
        )
        await self._wait_until(lambda: len(self.agy.prompts) == 1)
        self.assertTrue(any(p in DEFAULT_CUE_PHRASES["submitted"] for p in self.synthesized))


if __name__ == "__main__":
    unittest.main()
