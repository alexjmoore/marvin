"""Configuration loading, validation, and atomic persistence for marvin-daemon."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .protocol import DEVICE_SETTING_KEYS, VALID_THEMES

DEFAULT_VOICES_DIR = Path.home() / ".local" / "share" / "marvin" / "voices"
DEFAULT_CONFIG_PATH = Path.home() / ".config" / "marvin" / "config.json"

VALID_WHISPER_MODELS: frozenset[str] = frozenset({
    "tiny.en",
    "base.en",
    "small.en",
    "medium.en",
    "tiny",
    "base",
    "small",
})

VALID_MODES: frozenset[str] = frozenset({"interactive", "buddy"})

RECOMMENDED_VOICES: tuple[str, ...] = (
    "en_GB-cori-medium",
    "en_GB-cori-high",
    "en_US-lessac-medium",
    "en_US-amy-medium",
    "en_US-ryan-high",
    "en_GB-alan-medium",
    "en_GB-alba-medium",
)

CANONICAL_SETTING_KEYS: frozenset[str] = frozenset({
    "theme",
    "volume",
    "muted",
    "voice",
    "tts_enabled",
    "speech_rate",
    "whisper_model",
    "brightness",
    "dim_timeout_s",
    "sleep_timeout_s",
    "auto_rotate",
    "rotation",
    "vad_silence_ms",
    "speak_on_stop",
    "auto_review_on_stop",
    "voice_cues",
    "mode",
    "ble_device_name",
})


def _env_bool(name: str, default: bool) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    val = os.environ.get(name)
    if val is None:
        return default
    try:
        return int(val.strip())
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    val = os.environ.get(name)
    if val is None:
        return default
    try:
        return float(val.strip())
    except ValueError:
        return default


def _require_bool(key: str, val: Any) -> bool:
    if not isinstance(val, bool):
        raise ValueError(f"Setting '{key}' must be a boolean, got {type(val).__name__}")
    return val


def _require_int_range(key: str, val: Any, lo: int, hi: int) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"Setting '{key}' must be an integer in [{lo}, {hi}], got {val!r}")
    if val < lo or val > hi:
        raise ValueError(f"Setting '{key}' must be in [{lo}, {hi}], got {val}")
    return int(val)


def _require_float_range(key: str, val: Any, lo: float, hi: float) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"Setting '{key}' must be a number in [{lo}, {hi}], got {val!r}")
    fval = float(val)
    if fval < lo or fval > hi:
        raise ValueError(f"Setting '{key}' must be in [{lo}, {hi}], got {fval}")
    return round(fval, 4)


def _require_nonempty_str(key: str, val: Any) -> str:
    if not isinstance(val, str) or not val.strip():
        raise ValueError(f"Setting '{key}' must be a non-empty string")
    return val.strip()


def validate_settings_patch(patch: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a partial settings update dict.

    Raises ``ValueError`` with a clear message on unknown keys, wrong types, or out-of-range values.
    """
    if not isinstance(patch, dict):
        raise ValueError("Settings payload must be a JSON object")

    unknown = sorted(k for k in patch.keys() if k not in CANONICAL_SETTING_KEYS)
    if unknown:
        raise ValueError(f"Unknown setting key(s): {', '.join(unknown)}")

    normalized: dict[str, Any] = {}
    for key, val in patch.items():
        if val is None:
            continue
        if key == "theme":
            s = _require_nonempty_str(key, val)
            if s not in VALID_THEMES:
                raise ValueError(
                    f"Invalid theme {s!r}; expected one of: {', '.join(sorted(VALID_THEMES))}"
                )
            normalized[key] = s
        elif key == "volume":
            normalized[key] = _require_int_range(key, val, 0, 255)
        elif key == "muted":
            normalized[key] = _require_bool(key, val)
        elif key == "voice":
            normalized[key] = _require_nonempty_str(key, val)
        elif key == "tts_enabled":
            normalized[key] = _require_bool(key, val)
        elif key == "speech_rate":
            normalized[key] = _require_float_range(key, val, 0.5, 2.0)
        elif key == "whisper_model":
            s = _require_nonempty_str(key, val)
            if s not in VALID_WHISPER_MODELS:
                raise ValueError(
                    f"Invalid whisper_model {s!r}; expected one of: {', '.join(sorted(VALID_WHISPER_MODELS))}"
                )
            normalized[key] = s
        elif key == "brightness":
            normalized[key] = _require_int_range(key, val, 10, 255)
        elif key == "dim_timeout_s":
            normalized[key] = _require_int_range(key, val, 5, 600)
        elif key == "sleep_timeout_s":
            normalized[key] = _require_int_range(key, val, 0, 1800)
        elif key == "auto_rotate":
            normalized[key] = _require_bool(key, val)
        elif key == "rotation":
            normalized[key] = _require_int_range(key, val, 0, 3)
        elif key == "vad_silence_ms":
            normalized[key] = _require_int_range(key, val, 500, 4000)
        elif key == "speak_on_stop":
            normalized[key] = _require_bool(key, val)
        elif key == "auto_review_on_stop":
            normalized[key] = _require_bool(key, val)
        elif key == "voice_cues":
            normalized[key] = _require_bool(key, val)
        elif key == "mode":
            s = _require_nonempty_str(key, val).lower()
            if s not in VALID_MODES:
                raise ValueError(
                    f"Invalid mode {s!r}; expected one of: {', '.join(sorted(VALID_MODES))}"
                )
            normalized[key] = s
        elif key == "ble_device_name":
            normalized[key] = _require_nonempty_str(key, val)

    return normalized


def list_available_voices(voices_dir: Path | str | None = None) -> list[str]:
    """Scan ``voices_dir`` for installed Piper ``*.onnx`` models and return sorted voice stems."""
    root = Path(voices_dir).expanduser() if voices_dir is not None else DEFAULT_VOICES_DIR
    if not root.is_dir():
        return []
    stems = {p.stem for p in root.rglob("*.onnx") if p.is_file()}
    return sorted(stems)


def resolve_default_config_path() -> Path:
    env_path = os.environ.get("MARVIN_CONFIG_PATH") or os.environ.get("MARVIN_CONFIG")
    if env_path and env_path.strip():
        return Path(env_path.strip()).expanduser()
    return DEFAULT_CONFIG_PATH


@dataclass
class DaemonConfig:
    """Runtime configuration for the Marvin host daemon."""

    # BLE settings
    ble_device_name: str = "Marvin-CoreS3"
    ble_device_address: str | None = None
    ble_scan_timeout_s: float = 8.0
    ble_reconnect_delay_s: float = 2.0
    ble_max_reconnect_delay_s: float = 20.0
    ble_audio_pace_s: float = 0.025  # nominal 25ms per 400-sample @ 16kHz ADPCM packet
    ble_audio_prebuffer_packets: int = 7  # ~175ms initial jitter cushion burst
    ble_audio_burst_pace_s: float = 0.007  # 7ms spacing during initial pre-buffer burst
    mock_ble: bool = False

    # HTTP IPC server settings
    host: str = "127.0.0.1"
    port: int = 7742

    # Local STT (faster-whisper)
    whisper_model: str = "base.en"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"
    whisper_language: str = "en"
    whisper_beam_size: int = 1

    # Local TTS (piper-tts)
    tts_enabled: bool = True
    speech_rate: float = 1.0
    tts_target_peak: float = 0.78  # ~-2.15 dBFS headroom to prevent micro-speaker clipping
    piper_voices_dir: Path = field(default_factory=lambda: DEFAULT_VOICES_DIR)
    piper_voice: str = "en_US-lessac-medium"
    piper_model_path: Path | None = None
    piper_cli_bin: str = "piper"

    # Device settings (synced over BLE set_settings & persisted to config.json)
    volume: int = 152
    muted: bool = False
    brightness: int = 200
    dim_timeout_s: int = 20
    sleep_timeout_s: int = 60
    auto_rotate: bool = True
    rotation: int = 1
    vad_silence_ms: int = 1200

    # Stop-hook & interaction preferences
    speak_on_stop: bool = True
    auto_review_on_stop: bool = True
    voice_cues: bool = True
    mode: str = "interactive"

    # Audio & timeouts
    sample_rate: int = 16000
    silence_timeout_s: float = 1.2
    max_voice_duration_s: float = 30.0
    default_review_timeout_s: int = 180

    # Antigravity integration
    agy_bin: str = "agy"
    default_workspace: str = field(default_factory=os.getcwd)
    agy_timeout_s: float = 300.0
    ls_address: str | None = None
    csrf_token: str | None = None
    project_id: str | None = None

    # UI & persistence
    default_theme: str = "cyber_bot"
    log_level: str = "INFO"
    config_path: Path = field(default_factory=resolve_default_config_path)

    def to_settings_dict(self) -> dict[str, Any]:
        """Return the canonical 16 user-configurable Marvin settings."""
        return {
            "theme": self.default_theme,
            "volume": int(self.volume),
            "muted": bool(self.muted),
            "voice": str(self.piper_voice),
            "tts_enabled": bool(self.tts_enabled),
            "speech_rate": float(self.speech_rate),
            "whisper_model": str(self.whisper_model),
            "brightness": int(self.brightness),
            "dim_timeout_s": int(self.dim_timeout_s),
            "sleep_timeout_s": int(self.sleep_timeout_s),
            "auto_rotate": bool(self.auto_rotate),
            "rotation": int(self.rotation),
            "vad_silence_ms": int(self.vad_silence_ms),
            "speak_on_stop": bool(self.speak_on_stop),
            "auto_review_on_stop": bool(self.auto_review_on_stop),
            "voice_cues": bool(self.voice_cues),
            "mode": str(self.mode),
            "ble_device_name": str(self.ble_device_name),
        }

    def to_device_settings_dict(self) -> dict[str, Any]:
        """Return only the 9 device settings synced over BLE CTRL_RX set_settings."""
        full = self.to_settings_dict()
        return {k: full[k] for k in DEVICE_SETTING_KEYS}

    def apply_settings_patch(self, validated_patch: dict[str, Any]) -> list[str]:
        """Apply an already-validated partial settings dict to this config in-place."""
        updated: list[str] = []
        for key, val in validated_patch.items():
            if key == "theme":
                self.default_theme = str(val)
            elif key == "volume":
                self.volume = int(val)
            elif key == "muted":
                self.muted = bool(val)
            elif key == "voice":
                self.piper_voice = str(val)
                # Clear explicit piper_model_path override when switching voice via settings
                self.piper_model_path = None
            elif key == "tts_enabled":
                self.tts_enabled = bool(val)
            elif key == "speech_rate":
                self.speech_rate = float(val)
            elif key == "whisper_model":
                self.whisper_model = str(val)
            elif key == "brightness":
                self.brightness = int(val)
            elif key == "dim_timeout_s":
                self.dim_timeout_s = int(val)
            elif key == "sleep_timeout_s":
                self.sleep_timeout_s = int(val)
            elif key == "auto_rotate":
                self.auto_rotate = bool(val)
            elif key == "rotation":
                self.rotation = int(val)
            elif key == "vad_silence_ms":
                self.vad_silence_ms = int(val)
                self.silence_timeout_s = self.vad_silence_ms / 1000.0
            elif key == "speak_on_stop":
                self.speak_on_stop = bool(val)
            elif key == "auto_review_on_stop":
                self.auto_review_on_stop = bool(val)
            elif key == "voice_cues":
                self.voice_cues = bool(val)
            elif key == "mode":
                self.mode = str(val)
            elif key == "ble_device_name":
                self.ble_device_name = str(val)
            updated.append(key)
        return updated

    def resolve_piper_model_path(self) -> Path | None:
        """Locate the configured Piper .onnx voice model if present."""
        if self.piper_model_path is not None:
            p = Path(self.piper_model_path).expanduser()
            return p if p.is_file() else None

        voice_str = (self.piper_voice or "").strip()
        if voice_str:
            candidate_path = Path(voice_str).expanduser()
            if candidate_path.suffix == ".onnx" and candidate_path.is_file():
                return candidate_path

        voices_dir = Path(self.piper_voices_dir).expanduser()
        if not voices_dir.is_dir():
            return None

        # Exact match: <voice>.onnx
        stem = Path(voice_str).stem if voice_str.endswith(".onnx") else voice_str
        direct = voices_dir / f"{stem}.onnx"
        if direct.is_file():
            return direct

        # Nested match or any .onnx voice in voices_dir
        for candidate in sorted(voices_dir.rglob("*.onnx")):
            if stem and stem in candidate.name:
                return candidate
        for candidate in sorted(voices_dir.rglob("*.onnx")):
            return candidate
        return None

    @classmethod
    def load(cls, config_path: Path | str | None = None) -> "DaemonConfig":
        """Load configuration from JSON config file + environment variables."""
        file_data: dict[str, Any] = {}
        path = (
            Path(config_path).expanduser()
            if config_path is not None
            else resolve_default_config_path()
        )
        if path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    file_data = loaded
            except (OSError, json.JSONDecodeError):
                pass

        def pick(key: str, default: Any) -> Any:
            return file_data.get(key, default)

        piper_model_raw = os.environ.get("MARVIN_PIPER_MODEL") or pick("piper_model_path", None)
        piper_voices_raw = (
            os.environ.get("MARVIN_VOICES_DIR")
            or os.environ.get("MARVIN_VOICE_DIR")
            or pick("piper_voices_dir", str(DEFAULT_VOICES_DIR))
        )

        # Support both canonical `theme`/`voice` keys and legacy `default_theme`/`piper_voice`
        raw_theme = os.environ.get(
            "MARVIN_THEME", str(pick("theme", pick("default_theme", "cyber_bot")))
        )
        if raw_theme not in VALID_THEMES:
            raw_theme = "cyber_bot"

        raw_voice = os.environ.get(
            "MARVIN_PIPER_VOICE",
            str(pick("voice", pick("piper_voice", "en_US-lessac-medium"))),
        )

        raw_mode = os.environ.get("MARVIN_MODE", str(pick("mode", "interactive"))).strip().lower()
        if raw_mode not in VALID_MODES:
            raw_mode = "interactive"

        vad_ms = _env_int("MARVIN_VAD_SILENCE_MS", int(pick("vad_silence_ms", 1200)))
        vad_ms = max(500, min(4000, vad_ms))

        cfg = cls(
            ble_device_name=os.environ.get(
                "MARVIN_BLE_DEVICE", str(pick("ble_device_name", "Marvin-CoreS3"))
            ),
            ble_device_address=os.environ.get("MARVIN_BLE_ADDRESS")
            or pick("ble_device_address", None),
            ble_scan_timeout_s=_env_float(
                "MARVIN_BLE_SCAN_TIMEOUT", float(pick("ble_scan_timeout_s", 8.0))
            ),
            ble_reconnect_delay_s=_env_float(
                "MARVIN_BLE_RECONNECT_DELAY", float(pick("ble_reconnect_delay_s", 2.0))
            ),
            ble_max_reconnect_delay_s=_env_float(
                "MARVIN_BLE_MAX_RECONNECT_DELAY", float(pick("ble_max_reconnect_delay_s", 20.0))
            ),
            ble_audio_pace_s=_env_float(
                "MARVIN_BLE_AUDIO_PACE", float(pick("ble_audio_pace_s", 0.025))
            ),
            ble_audio_prebuffer_packets=_env_int(
                "MARVIN_BLE_AUDIO_PREBUFFER", int(pick("ble_audio_prebuffer_packets", 7))
            ),
            ble_audio_burst_pace_s=_env_float(
                "MARVIN_BLE_AUDIO_BURST_PACE", float(pick("ble_audio_burst_pace_s", 0.007))
            ),
            mock_ble=_env_bool("MARVIN_MOCK_BLE", bool(pick("mock_ble", False))),
            host=os.environ.get("MARVIN_HOST", str(pick("host", "127.0.0.1"))),
            port=_env_int("MARVIN_PORT", int(pick("port", 7742))),
            whisper_model=os.environ.get(
                "MARVIN_WHISPER_MODEL", str(pick("whisper_model", "base.en"))
            ),
            whisper_device=os.environ.get(
                "MARVIN_WHISPER_DEVICE", str(pick("whisper_device", "cpu"))
            ),
            whisper_compute_type=os.environ.get(
                "MARVIN_WHISPER_COMPUTE_TYPE", str(pick("whisper_compute_type", "int8"))
            ),
            whisper_language=os.environ.get(
                "MARVIN_WHISPER_LANGUAGE", str(pick("whisper_language", "en"))
            ),
            whisper_beam_size=_env_int(
                "MARVIN_WHISPER_BEAM_SIZE", int(pick("whisper_beam_size", 1))
            ),
            tts_enabled=_env_bool("MARVIN_TTS_ENABLED", bool(pick("tts_enabled", True))),
            speech_rate=max(
                0.5,
                min(2.0, _env_float("MARVIN_SPEECH_RATE", float(pick("speech_rate", 1.0)))),
            ),
            piper_voices_dir=Path(str(piper_voices_raw)).expanduser(),
            piper_voice=raw_voice,
            piper_model_path=Path(str(piper_model_raw)).expanduser() if piper_model_raw else None,
            piper_cli_bin=os.environ.get("MARVIN_PIPER_BIN", str(pick("piper_cli_bin", "piper"))),
            volume=max(0, min(255, _env_int("MARVIN_VOLUME", int(pick("volume", 152))))),
            muted=_env_bool("MARVIN_MUTED", bool(pick("muted", False))),
            brightness=max(
                10, min(255, _env_int("MARVIN_BRIGHTNESS", int(pick("brightness", 200))))
            ),
            dim_timeout_s=max(
                5, min(600, _env_int("MARVIN_DIM_TIMEOUT_S", int(pick("dim_timeout_s", 20))))
            ),
            sleep_timeout_s=max(
                0, min(1800, _env_int("MARVIN_SLEEP_TIMEOUT_S", int(pick("sleep_timeout_s", 60))))
            ),
            auto_rotate=_env_bool("MARVIN_AUTO_ROTATE", bool(pick("auto_rotate", True))),
            rotation=max(0, min(3, _env_int("MARVIN_ROTATION", int(pick("rotation", 1))))),
            vad_silence_ms=vad_ms,
            speak_on_stop=_env_bool("MARVIN_SPEAK_ON_STOP", bool(pick("speak_on_stop", True))),
            auto_review_on_stop=_env_bool(
                "MARVIN_AUTO_REVIEW_ON_STOP", bool(pick("auto_review_on_stop", True))
            ),
            voice_cues=_env_bool("MARVIN_VOICE_CUES", bool(pick("voice_cues", True))),
            mode=raw_mode,
            sample_rate=_env_int("MARVIN_SAMPLE_RATE", int(pick("sample_rate", 16000))),
            silence_timeout_s=_env_float(
                "MARVIN_SILENCE_TIMEOUT", float(pick("silence_timeout_s", vad_ms / 1000.0))
            ),
            max_voice_duration_s=_env_float(
                "MARVIN_MAX_VOICE_DURATION", float(pick("max_voice_duration_s", 30.0))
            ),
            default_review_timeout_s=_env_int(
                "MARVIN_REVIEW_TIMEOUT", int(pick("default_review_timeout_s", 180))
            ),
            agy_bin=os.environ.get("MARVIN_AGY_BIN", str(pick("agy_bin", "agy"))),
            default_workspace=os.environ.get(
                "MARVIN_WORKSPACE", str(pick("default_workspace", os.getcwd()))
            ),
            agy_timeout_s=_env_float("MARVIN_AGY_TIMEOUT", float(pick("agy_timeout_s", 300.0))),
            ls_address=os.environ.get("ANTIGRAVITY_LS_ADDRESS") or pick("ls_address", None),
            csrf_token=os.environ.get("ANTIGRAVITY_CSRF_TOKEN") or pick("csrf_token", None),
            project_id=os.environ.get("ANTIGRAVITY_PROJECT_ID") or pick("project_id", None),
            default_theme=raw_theme,
            log_level=os.environ.get("MARVIN_LOG_LEVEL", str(pick("log_level", "INFO"))),
            config_path=path,
        )
        return cfg


def save_config(
    config: DaemonConfig, config_path: Path | str | None = None
) -> Path:
    """Atomically persist canonical Marvin settings to ``config.json`` (temp file + os.replace)."""
    target = Path(config_path).expanduser() if config_path is not None else config.config_path
    target.parent.mkdir(parents=True, exist_ok=True)

    # Preserve any extra non-canonical fields already present in the config file
    merged: dict[str, Any] = {}
    if target.is_file():
        try:
            existing = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(existing, dict):
                merged.update(existing)
        except (OSError, json.JSONDecodeError):
            pass

    merged.update(config.to_settings_dict())
    serialized = json.dumps(merged, indent=2, sort_keys=True) + "\n"

    fd, tmp_name = tempfile.mkstemp(prefix=".marvin_cfg_", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(serialized)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target
