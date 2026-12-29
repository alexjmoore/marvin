"""Unit tests for BLE UUIDs, chunked control framing, and CTRL_RX/CTRL_TX messages."""

from __future__ import annotations

import unittest

from marvin_daemon.protocol import (
    AUDIO_DOWN_UUID,
    AUDIO_UP_UUID,
    BLE_DEVICE_NAME,
    CTRL_RX_UUID,
    CTRL_TX_UUID,
    FLAG_CONT,
    FLAG_END,
    FLAG_SINGLE,
    FLAG_START,
    SERVICE_UUID,
    STATUS_UUID,
    AudioEndMessage,
    AudioStartMessage,
    ClearReviewMessage,
    ControlFrameReassembler,
    MuteChangedMessage,
    PingMessage,
    PongMessage,
    ReviewActionMessage,
    ReviewCardMessage,
    SetThemeMessage,
    StateMessage,
    ThemeChangedMessage,
    ToastMessage,
    UnknownCtrlTxMessage,
    VoiceCancelMessage,
    VoiceEndMessage,
    VoiceStartMessage,
    WakeMessage,
    frame_control_message,
    parse_ctrl_tx,
)


class TestBleProtocol(unittest.TestCase):
    def test_exact_shared_uuids_and_device_name(self) -> None:
        self.assertEqual(BLE_DEVICE_NAME, "Marvin-CoreS3")
        self.assertEqual(SERVICE_UUID, "7b5e0001-4d61-7276-696e-416779424c45")
        self.assertEqual(CTRL_RX_UUID, "7b5e0002-4d61-7276-696e-416779424c45")
        self.assertEqual(CTRL_TX_UUID, "7b5e0003-4d61-7276-696e-416779424c45")
        self.assertEqual(AUDIO_UP_UUID, "7b5e0004-4d61-7276-696e-416779424c45")
        self.assertEqual(AUDIO_DOWN_UUID, "7b5e0005-4d61-7276-696e-416779424c45")
        self.assertEqual(STATUS_UUID, "7b5e0006-4d61-7276-696e-416779424c45")

    def test_single_chunk_framing(self) -> None:
        payload = {"type": "ping", "ts": 123456}
        chunks = frame_control_message(payload, max_packet_size=244)
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0][0], FLAG_SINGLE)

        reassembler = ControlFrameReassembler()
        decoded = reassembler.feed_json(chunks[0])
        self.assertEqual(decoded, payload)

    def test_multi_chunk_framing_with_utf8_and_min_mtu(self) -> None:
        payload = {
            "type": "review_card",
            "id": "rev-1",
            "conversation_id": "conv-abc",
            "title": "Refactor Complete 🚀",
            "summary": "Updated 12 files — all unit tests pass! Café résumé naïve." * 4,
            "actions": ["continue", "speak", "dismiss"],
            "speak": True,
        }
        chunks = frame_control_message(payload, max_packet_size=20)
        self.assertGreater(len(chunks), 5)
        self.assertEqual(chunks[0][0], FLAG_START)
        for middle in chunks[1:-1]:
            self.assertEqual(middle[0], FLAG_CONT)
            self.assertLessEqual(len(middle), 20)
        self.assertEqual(chunks[-1][0], FLAG_END)
        self.assertLessEqual(len(chunks[-1]), 20)

        reassembler = ControlFrameReassembler()
        result = None
        for idx, chunk in enumerate(chunks):
            out = reassembler.feed_json(chunk)
            if idx < len(chunks) - 1:
                self.assertIsNone(out)
            else:
                result = out
        self.assertEqual(result, payload)

    def test_orphan_and_oversized_frames(self) -> None:
        reassembler = ControlFrameReassembler(max_message_bytes=32)
        # Orphan CONT / END ignored
        self.assertIsNone(reassembler.feed(bytes([FLAG_CONT]) + b"abc"))
        self.assertIsNone(reassembler.feed(bytes([FLAG_END]) + b"def"))

        # Oversized frame raises and resets cleanly
        reassembler.feed(bytes([FLAG_START]) + b"x" * 20)
        with self.assertRaises(ValueError):
            reassembler.feed(bytes([FLAG_END]) + b"y" * 20)
        # Subsequent valid SINGLE still works
        self.assertEqual(
            reassembler.feed_json(bytes([FLAG_SINGLE]) + b'{"type":"wake"}'),
            {"type": "wake"},
        )

    def test_ctrl_rx_serializers(self) -> None:
        self.assertEqual(
            StateMessage(expression="working", status="Running pytest", task="Tests").to_dict(),
            {"type": "state", "expression": "working", "status": "Running pytest", "task": "Tests"},
        )
        self.assertEqual(
            ReviewCardMessage(
                id="r1",
                conversation_id="c1",
                title="Check diff",
                summary="Ready to merge",
                actions=["continue", "speak", "dismiss"],
                speak=True,
            ).to_dict(),
            {
                "type": "review_card",
                "id": "r1",
                "conversation_id": "c1",
                "title": "Check diff",
                "summary": "Ready to merge",
                "actions": ["continue", "speak", "dismiss"],
                "speak": True,
            },
        )
        self.assertEqual(ClearReviewMessage(id="r1").to_dict(), {"type": "clear_review", "id": "r1"})
        self.assertEqual(
            SetThemeMessage(theme="marvin").to_dict(), {"type": "set_theme", "theme": "marvin"}
        )
        self.assertEqual(
            AudioStartMessage(stream_id="s1", sample_rate=16000).to_dict(),
            {"type": "audio_start", "stream_id": "s1", "sample_rate": 16000},
        )
        self.assertEqual(
            AudioEndMessage(stream_id="s1").to_dict(), {"type": "audio_end", "stream_id": "s1"}
        )
        self.assertEqual(ToastMessage(text="Hi").to_dict(), {"type": "toast", "text": "Hi"})
        self.assertEqual(PingMessage(ts=999).to_dict(), {"type": "ping", "ts": 999})

    def test_ctrl_tx_parsers(self) -> None:
        self.assertEqual(
            parse_ctrl_tx(
                {"type": "voice_start", "stream_id": "v1", "sample_rate": 16000, "conversation_id": "c1"}
            ),
            VoiceStartMessage(stream_id="v1", sample_rate=16000, conversation_id="c1"),
        )
        self.assertEqual(
            parse_ctrl_tx({"type": "voice_end", "stream_id": "v1", "reason": "silence"}),
            VoiceEndMessage(stream_id="v1", reason="silence"),
        )
        self.assertEqual(
            parse_ctrl_tx({"type": "voice_cancel", "stream_id": "v1"}),
            VoiceCancelMessage(stream_id="v1"),
        )
        self.assertEqual(
            parse_ctrl_tx(
                {
                    "type": "review_action",
                    "id": "r1",
                    "conversation_id": "c1",
                    "action": "continue",
                    "text": "",
                }
            ),
            ReviewActionMessage(id="r1", conversation_id="c1", action="continue", text=""),
        )
        self.assertEqual(
            parse_ctrl_tx({"type": "theme_changed", "theme": "orb_wave"}),
            ThemeChangedMessage(theme="orb_wave"),
        )
        self.assertEqual(
            parse_ctrl_tx({"type": "mute_changed", "muted": True}),
            MuteChangedMessage(muted=True),
        )
        self.assertEqual(parse_ctrl_tx({"type": "wake"}), WakeMessage())
        self.assertEqual(parse_ctrl_tx({"type": "pong", "ts": 42}), PongMessage(ts=42))
        unk = parse_ctrl_tx({"type": "future_event", "x": 1})
        self.assertIsInstance(unk, UnknownCtrlTxMessage)
        self.assertEqual(unk.type, "future_event")


if __name__ == "__main__":
    unittest.main()
