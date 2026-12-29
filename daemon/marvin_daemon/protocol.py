"""BLE GATT UUIDs, chunked control framing, and CTRL_RX / CTRL_TX message schemas.

Shared contract with Marvin CoreS3 firmware (firmware/main/protocol.hpp) and
canonical spec (protocol/protocol.json).
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from typing import Any

# BLE Device Name & GATT UUIDs
BLE_DEVICE_NAME = "Marvin-CoreS3"
SERVICE_UUID = "7b5e0001-4d61-7276-696e-416779424c45"
CTRL_RX_UUID = "7b5e0002-4d61-7276-696e-416779424c45"  # Write / WriteNoRsp (PC -> CoreS3)
CTRL_TX_UUID = "7b5e0003-4d61-7276-696e-416779424c45"  # Notify (CoreS3 -> PC)
AUDIO_UP_UUID = "7b5e0004-4d61-7276-696e-416779424c45"  # Notify (CoreS3 -> PC)
AUDIO_DOWN_UUID = "7b5e0005-4d61-7276-696e-416779424c45"  # WriteNoRsp (PC -> CoreS3)
STATUS_UUID = "7b5e0006-4d61-7276-696e-416779424c45"  # Read / Notify

# Control chunk framing flags (byte 0 of CTRL_RX and CTRL_TX packets)
FLAG_CONT = 0x00
FLAG_START = 0x01
FLAG_END = 0x02
FLAG_SINGLE = 0x03  # FLAG_START | FLAG_END

# Valid face themes and expressions (shared with firmware/main/faces/face_types.hpp)
VALID_THEMES: frozenset[str] = frozenset({
    "cyber_bot",
    "marvin",
    "pixel_buddy",
    "orb_wave",
})

VALID_EXPRESSIONS: frozenset[str] = frozenset({
    "idle",
    "sleepy",
    "listening",
    "thinking",
    "working",
    "speaking",
    "review_needed",
    "happy",
    "error",
})

DEFAULT_REVIEW_ACTIONS: tuple[str, ...] = ("continue", "speak", "dismiss")

DEVICE_SETTING_KEYS: tuple[str, ...] = (
    "theme",
    "volume",
    "muted",
    "brightness",
    "dim_timeout_s",
    "sleep_timeout_s",
    "auto_rotate",
    "rotation",
    "vad_silence_ms",
)


# ---------------------------------------------------------------------------
# Chunked control framing (CTRL_RX & CTRL_TX)
# ---------------------------------------------------------------------------

def frame_control_message(payload: dict[str, Any] | bytes | str, max_packet_size: int = 244) -> list[bytes]:
    """Encode a JSON control message into one or more framed BLE packets.

    Each packet starts with a 1-byte flag header:
      - 0x03 (SINGLE): entire message fits in one packet
      - 0x01 (START):  first chunk of a multi-packet message
      - 0x00 (CONT):   middle chunk
      - 0x02 (END):    final chunk

    ``max_packet_size`` is the maximum BLE attribute value length (MTU - 3, minimum 20).
    """
    if isinstance(payload, dict):
        raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    elif isinstance(payload, str):
        raw = payload.encode("utf-8")
    else:
        raw = bytes(payload)

    effective_max = max(20, int(max_packet_size))
    max_chunk = effective_max - 1  # reserve 1 byte for flags

    if len(raw) <= max_chunk:
        return [bytes([FLAG_SINGLE]) + raw]

    chunks: list[bytes] = []
    total = len(raw)
    offset = 0
    while offset < total:
        end = min(offset + max_chunk, total)
        if offset == 0:
            flag = FLAG_START
        elif end >= total:
            flag = FLAG_END
        else:
            flag = FLAG_CONT
        chunks.append(bytes([flag]) + raw[offset:end])
        offset = end
    return chunks


class ControlFrameReassembler:
    """Reassembles chunked CTRL_TX / CTRL_RX BLE frames into complete JSON messages."""

    def __init__(self, max_message_bytes: int = 65536) -> None:
        self._buf = bytearray()
        self._active = False
        self._max_message_bytes = max_message_bytes

    def reset(self) -> None:
        self._buf.clear()
        self._active = False

    def feed(self, packet: bytes | bytearray | memoryview) -> bytes | None:
        """Feed one raw BLE packet. Returns complete UTF-8 payload bytes when END/SINGLE arrives."""
        raw = bytes(packet)
        if not raw:
            return None

        flags = raw[0] & 0x03
        body = raw[1:]

        if flags == FLAG_SINGLE:
            self._buf.clear()
            self._active = False
            return body

        if flags == FLAG_START:
            self._buf.clear()
            self._buf.extend(body)
            self._active = True
            if len(self._buf) > self._max_message_bytes:
                self.reset()
                raise ValueError("Control message exceeds maximum allowed size")
            return None

        if not self._active:
            # Orphan continuation or end frame; ignore safely.
            return None

        self._buf.extend(body)
        if len(self._buf) > self._max_message_bytes:
            self.reset()
            raise ValueError("Control message exceeds maximum allowed size")

        if flags == FLAG_END:
            result = bytes(self._buf)
            self.reset()
            return result

        # FLAG_CONT
        return None

    def feed_json(self, packet: bytes | bytearray | memoryview) -> dict[str, Any] | None:
        """Feed one raw BLE packet and decode JSON when a full message is reassembled."""
        completed = self.feed(packet)
        if completed is None:
            return None
        decoded = json.loads(completed.decode("utf-8"))
        if not isinstance(decoded, dict):
            raise ValueError(f"Expected JSON object in control frame, got {type(decoded).__name__}")
        return decoded


# ---------------------------------------------------------------------------
# CTRL_RX messages (PC -> CoreS3)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class StateMessage:
    expression: str = "idle"
    status: str = ""
    task: str = ""
    type: str = field(default="state", init=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "expression": self.expression,
            "status": self.status,
            "task": self.task,
        }


@dataclass(frozen=True)
class ReviewCardMessage:
    id: str
    conversation_id: str
    title: str
    summary: str
    actions: list[str] = field(default_factory=lambda: list(DEFAULT_REVIEW_ACTIONS))
    speak: bool = True
    type: str = field(default="review_card", init=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "id": self.id,
            "conversation_id": self.conversation_id,
            "title": self.title,
            "summary": self.summary,
            "actions": list(self.actions),
            "speak": bool(self.speak),
        }


@dataclass(frozen=True)
class ClearReviewMessage:
    id: str
    type: str = field(default="clear_review", init=False)

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "id": self.id}


@dataclass(frozen=True)
class SetThemeMessage:
    theme: str
    type: str = field(default="set_theme", init=False)

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "theme": self.theme}


@dataclass(frozen=True)
class SetSettingsMessage:
    theme: str | None = None
    volume: int | None = None
    muted: bool | None = None
    brightness: int | None = None
    dim_timeout_s: int | None = None
    sleep_timeout_s: int | None = None
    auto_rotate: bool | None = None
    rotation: int | None = None
    vad_silence_ms: int | None = None
    type: str = field(default="set_settings", init=False)

    def to_dict(self) -> dict[str, Any]:
        return make_set_settings(
            theme=self.theme,
            volume=self.volume,
            muted=self.muted,
            brightness=self.brightness,
            dim_timeout_s=self.dim_timeout_s,
            sleep_timeout_s=self.sleep_timeout_s,
            auto_rotate=self.auto_rotate,
            rotation=self.rotation,
            vad_silence_ms=self.vad_silence_ms,
        )


def make_set_settings(**kwargs: Any) -> dict[str, Any]:
    """Build a CTRL_RX ``set_settings`` payload containing only supplied device keys."""
    payload: dict[str, Any] = {"type": "set_settings"}
    for key in DEVICE_SETTING_KEYS:
        val = kwargs.get(key)
        if val is not None:
            payload[key] = val
    return payload


@dataclass(frozen=True)
class AudioStartMessage:
    stream_id: str
    sample_rate: int = 16000
    auto_record: bool = False
    conversation_id: str = ""
    type: str = field(default="audio_start", init=False)

    def to_dict(self) -> dict[str, Any]:
        return make_audio_start(
            self.stream_id,
            sample_rate=self.sample_rate,
            auto_record=self.auto_record,
            conversation_id=self.conversation_id,
        )


def make_audio_start(
    stream_id: str,
    *,
    sample_rate: int = 16000,
    auto_record: bool = False,
    conversation_id: str = "",
) -> dict[str, Any]:
    """Build a CTRL_RX ``audio_start`` payload with optional half-duplex auto_record cue flag."""
    payload: dict[str, Any] = {
        "type": "audio_start",
        "stream_id": stream_id,
        "sample_rate": int(sample_rate),
    }
    if auto_record:
        payload["auto_record"] = True
    if conversation_id:
        payload["conversation_id"] = conversation_id
    return payload


@dataclass(frozen=True)
class AudioEndMessage:
    stream_id: str
    type: str = field(default="audio_end", init=False)

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "stream_id": self.stream_id}


@dataclass(frozen=True)
class ToastMessage:
    text: str
    type: str = field(default="toast", init=False)

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "text": self.text}


@dataclass(frozen=True)
class PingMessage:
    ts: int = field(default_factory=lambda: int(time.time() * 1000))
    type: str = field(default="ping", init=False)

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "ts": int(self.ts)}


CtrlRxMessage = (
    StateMessage
    | ReviewCardMessage
    | ClearReviewMessage
    | SetThemeMessage
    | SetSettingsMessage
    | AudioStartMessage
    | AudioEndMessage
    | ToastMessage
    | PingMessage
)


# ---------------------------------------------------------------------------
# CTRL_TX messages (CoreS3 -> PC)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TalkRequestMessage:
    conversation_id: str = ""
    type: str = field(default="talk_request", init=False)


@dataclass(frozen=True)
class VoiceStartMessage:
    stream_id: str
    sample_rate: int = 16000
    conversation_id: str = ""
    type: str = field(default="voice_start", init=False)


@dataclass(frozen=True)
class VoiceEndMessage:
    stream_id: str
    reason: str = "silence"
    type: str = field(default="voice_end", init=False)


@dataclass(frozen=True)
class VoiceCancelMessage:
    stream_id: str
    type: str = field(default="voice_cancel", init=False)


@dataclass(frozen=True)
class ReviewActionMessage:
    id: str
    conversation_id: str = ""
    action: str = "dismiss"
    text: str = ""
    type: str = field(default="review_action", init=False)


@dataclass(frozen=True)
class ThemeChangedMessage:
    theme: str
    type: str = field(default="theme_changed", init=False)


@dataclass(frozen=True)
class MuteChangedMessage:
    muted: bool
    type: str = field(default="mute_changed", init=False)


@dataclass(frozen=True)
class WakeMessage:
    type: str = field(default="wake", init=False)


@dataclass(frozen=True)
class PongMessage:
    ts: int = 0
    type: str = field(default="pong", init=False)


@dataclass(frozen=True)
class UnknownCtrlTxMessage:
    type: str
    raw: dict[str, Any] = field(default_factory=dict)


CtrlTxMessage = (
    TalkRequestMessage
    | VoiceStartMessage
    | VoiceEndMessage
    | VoiceCancelMessage
    | ReviewActionMessage
    | ThemeChangedMessage
    | MuteChangedMessage
    | WakeMessage
    | PongMessage
    | UnknownCtrlTxMessage
)


def parse_ctrl_tx(data: dict[str, Any]) -> CtrlTxMessage:
    """Parse a decoded CTRL_TX JSON dictionary into a typed dataclass."""
    msg_type = str(data.get("type", "")).strip()

    if msg_type == "talk_request":
        return TalkRequestMessage(
            conversation_id=str(data.get("conversation_id", "") or ""),
        )

    if msg_type == "voice_start":
        return VoiceStartMessage(
            stream_id=str(data.get("stream_id", "")),
            sample_rate=int(data.get("sample_rate", 16000)),
            conversation_id=str(data.get("conversation_id", "") or ""),
        )
    if msg_type == "voice_end":
        return VoiceEndMessage(
            stream_id=str(data.get("stream_id", "")),
            reason=str(data.get("reason", "user") or "user"),
        )
    if msg_type == "voice_cancel":
        return VoiceCancelMessage(
            stream_id=str(data.get("stream_id", "")),
        )
    if msg_type == "review_action":
        return ReviewActionMessage(
            id=str(data.get("id", "")),
            conversation_id=str(data.get("conversation_id", "") or ""),
            action=str(data.get("action", "dismiss") or "dismiss"),
            text=str(data.get("text", "") or ""),
        )
    if msg_type == "theme_changed":
        return ThemeChangedMessage(
            theme=str(data.get("theme", "cyber_bot")),
        )
    if msg_type == "mute_changed":
        return MuteChangedMessage(
            muted=bool(data.get("muted", False)),
        )
    if msg_type == "wake":
        return WakeMessage()
    if msg_type == "pong":
        return PongMessage(ts=int(data.get("ts", 0)))

    return UnknownCtrlTxMessage(type=msg_type, raw=dict(data))


def serialize_ctrl_msg(msg: CtrlRxMessage | CtrlTxMessage | dict[str, Any]) -> dict[str, Any]:
    """Convert any control dataclass or dict to a plain JSON-serializable dict."""
    if isinstance(msg, dict):
        return msg
    if hasattr(msg, "to_dict"):
        return msg.to_dict()  # type: ignore[no-any-return]
    return asdict(msg)
