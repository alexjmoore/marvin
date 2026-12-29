#!/usr/bin/env python3
"""Lightweight MCP stdio server for the Marvin M5Stack Antigravity Companion.

Implemented with Python standard library only (zero third-party dependencies)
speaking JSON-RPC 2.0 over stdio per the Model Context Protocol specification,
so it starts instantaneously and works in any Python 3.10+ environment.

Tools exposed:
  - marvin_notify(title, summary, expression="happy", speak=True, conversation_id="")
  - marvin_ask_review(title, summary, speak=True, timeout_seconds=180, conversation_id="")
  - marvin_set_face(expression=None, theme=None, status=None)
  - marvin_speak(text)
  - marvin_get_status()
  - marvin_get_settings()
  - marvin_update_settings(...)
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

SERVER_NAME = "marvin"
SERVER_VERSION = "0.2.0"
DEFAULT_PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_PROTOCOL_VERSIONS = {
    "2024-11-05",
    "2025-03-26",
    "2025-06-18",
}

DEFAULT_DAEMON_URL = "http://127.0.0.1:7742"
DEFAULT_HTTP_TIMEOUT_S = 10.0

VALID_MODES = ["interactive", "buddy"]
VALID_THEMES = ["cyber_bot", "marvin", "pixel_buddy", "orb_wave"]
VALID_EXPRESSIONS = [
    "idle",
    "sleepy",
    "listening",
    "thinking",
    "working",
    "speaking",
    "review_needed",
    "happy",
    "error",
]
VALID_WHISPER_MODELS = [
    "tiny.en",
    "base.en",
    "small.en",
    "medium.en",
    "tiny",
    "base",
    "small",
]
RECOMMENDED_VOICES = [
    "en_GB-cori-medium",
    "en_GB-cori-high",
    "en_US-lessac-medium",
    "en_US-amy-medium",
    "en_US-ryan-high",
    "en_GB-alan-medium",
    "en_GB-alba-medium",
]

DEFAULT_SETTINGS: dict[str, Any] = {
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

TOOLS: list[dict[str, Any]] = [
    {
        "name": "marvin_notify",
        "description": (
            "Send a non-blocking status notification to the Marvin desk companion, "
            "updating its animated face expression and optionally speaking a concise summary aloud."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "Short headline (3-8 words) shown on the Marvin screen.",
                },
                "summary": {
                    "type": "string",
                    "description": "Concise 1-2 sentence update for display and optional speech.",
                },
                "expression": {
                    "type": "string",
                    "enum": VALID_EXPRESSIONS,
                    "default": "happy",
                    "description": "Animated face expression to show on the device.",
                },
                "speak": {
                    "type": "boolean",
                    "default": True,
                    "description": "Whether Marvin should speak the summary via local Piper TTS.",
                },
                "conversation_id": {
                    "type": "string",
                    "default": "",
                    "description": "Optional Antigravity conversation ID for context tracking.",
                },
            },
            "required": ["title", "summary"],
        },
    },
    {
        "name": "marvin_ask_review",
        "description": (
            "Present an interactive Review Card on the Marvin screen (with optional spoken "
            "summary) and wait for the user to tap Continue, tap Dismiss, or speak a voice reply "
            "so you can immediately act on their decision."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "Short review headline (e.g. 'Tests passed — deploy?').",
                },
                "summary": {
                    "type": "string",
                    "description": "Concise summary of what is ready for review and what choice is needed.",
                },
                "speak": {
                    "type": "boolean",
                    "default": True,
                    "description": "Whether Marvin should read the review prompt aloud.",
                },
                "timeout_seconds": {
                    "type": "integer",
                    "default": 180,
                    "minimum": 5,
                    "maximum": 900,
                    "description": "How many seconds to wait for a tap or voice response before timing out (up to 900s for ongoing voice sessions).",
                },
                "conversation_id": {
                    "type": "string",
                    "default": "",
                    "description": "Optional Antigravity conversation ID associated with this review.",
                },
            },
            "required": ["title", "summary"],
        },
    },
    {
        "name": "marvin_set_face",
        "description": (
            "Change the Marvin companion's animated expression, face theme "
            "(cyber_bot, marvin, pixel_buddy, orb_wave), and/or status bar caption."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "expression": {
                    "type": ["string", "null"],
                    "enum": [*VALID_EXPRESSIONS, None],
                    "description": "Face expression to display, or null to keep current.",
                },
                "theme": {
                    "type": ["string", "null"],
                    "enum": [*VALID_THEMES, None],
                    "description": "Face theme to switch to (persisted in device NVS), or null to keep current.",
                },
                "status": {
                    "type": ["string", "null"],
                    "description": "Short status text for the top bar, or null to keep current.",
                },
            },
        },
    },
    {
        "name": "marvin_speak",
        "description": (
            "Speak a short message aloud on the Marvin speaker using local Piper TTS. "
            "Keep text concise and conversational (1-2 sentences)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Spoken text to synthesize and stream to the device.",
                },
            },
            "required": ["text"],
        },
    },
    {
        "name": "marvin_get_status",
        "description": (
            "Fetch current Marvin companion status: BLE connection state, battery level, "
            "active face theme, current expression, mute state, active conversation, and pending reviews."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "marvin_get_settings",
        "description": (
            "Read all current Marvin settings (mode, theme, volume, muted, voice, tts_enabled, voice_cues, "
            "speech_rate, whisper_model, brightness, dim_timeout_s, sleep_timeout_s, auto_rotate, "
            "rotation, vad_silence_ms, speak_on_stop, auto_review_on_stop, ble_device_name) plus "
            "installed and recommended Piper voices. Falls back to ~/.config/marvin/config.json if "
            "the daemon is offline."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "marvin_update_settings",
        "description": (
            "Update any subset of Marvin companion settings, persisting them to ~/.config/marvin/config.json, "
            "hot-reloading local Whisper/Piper speech engines, and pushing hardware settings (theme, volume, "
            "muted, brightness, dim/sleep timeouts, auto_rotate, rotation, vad_silence_ms) live over BLE. "
            "If marvin-daemon is offline, saves validated settings directly to disk so they apply on next start."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": VALID_MODES,
                    "description": (
                        "Operating mode: 'interactive' (full Antigravity voice sessions & Review Cards) "
                        "or 'buddy' (lively desktop buddy toy reporting multi-conversation status with "
                        "fast local voice commands only, no Review Cards on Stop, never spawns conversations)."
                    ),
                },
                "theme": {
                    "type": "string",
                    "enum": VALID_THEMES,
                    "description": "Animated face theme persisted in device NVS and config.json.",
                },
                "volume": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 255,
                    "description": "Speaker volume (0-255, default 152).",
                },
                "muted": {
                    "type": "boolean",
                    "description": "Mute/unmute device audio output.",
                },
                "voice": {
                    "type": "string",
                    "description": "Piper TTS voice model stem (e.g. 'en_US-lessac-medium') or path to an .onnx file.",
                },
                "tts_enabled": {
                    "type": "boolean",
                    "description": "Master switch for host Piper TTS synthesis.",
                },
                "voice_cues": {
                    "type": "boolean",
                    "description": (
                        "Play short rotating characterful spoken prompts/acknowledgments on button clicks "
                        "(e.g. 'Hm?', 'Yes?', 'Go ahead?', 'Tell me.', 'On it.', 'Carrying on.')."
                    ),
                },
                "speech_rate": {
                    "type": "number",
                    "minimum": 0.5,
                    "maximum": 2.0,
                    "description": "TTS speaking speed multiplier (0.5=slow, 1.0=normal, 2.0=fast).",
                },
                "whisper_model": {
                    "type": "string",
                    "enum": VALID_WHISPER_MODELS,
                    "description": "Local faster-whisper STT model name (default 'base.en').",
                },
                "brightness": {
                    "type": "integer",
                    "minimum": 10,
                    "maximum": 255,
                    "description": "Active display backlight brightness (10-255, default 200).",
                },
                "dim_timeout_s": {
                    "type": "integer",
                    "minimum": 5,
                    "maximum": 600,
                    "description": "Seconds of inactivity before dimming display (5-600, default 20).",
                },
                "sleep_timeout_s": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 1800,
                    "description": "Seconds of inactivity before backlight sleep (0-1800; 0 disables auto-sleep for desk mode).",
                },
                "auto_rotate": {
                    "type": "boolean",
                    "description": "Enable/disable BMI270 IMU 4-way automatic screen rotation.",
                },
                "rotation": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 3,
                    "description": "Manual display rotation (0..3) used when auto_rotate is false.",
                },
                "vad_silence_ms": {
                    "type": "integer",
                    "minimum": 500,
                    "maximum": 4000,
                    "description": "Milliseconds of post-speech silence before VAD stops Tap-to-Talk (500-4000, default 1200).",
                },
                "speak_on_stop": {
                    "type": "boolean",
                    "description": "Speak concise final summary aloud when an Antigravity turn stops.",
                },
                "auto_review_on_stop": {
                    "type": "boolean",
                    "description": "Automatically show a Review Card on the device when an Antigravity turn stops.",
                },
                "ble_device_name": {
                    "type": "string",
                    "description": "Advertised BLE peripheral name to scan for (default 'Marvin-CoreS3').",
                },
            },
            "additionalProperties": False,
        },
    },
]


class _DaemonOfflineError(RuntimeError):
    """Raised when the local marvin-daemon HTTP server cannot be reached."""


def _daemon_base_url() -> str:
    return os.environ.get("MARVIN_DAEMON_URL", DEFAULT_DAEMON_URL).rstrip("/")


def _config_file_path() -> Path:
    override = os.environ.get("MARVIN_CONFIG_PATH")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "marvin" / "config.json"


def _voices_dir_path() -> Path:
    override = os.environ.get("MARVIN_VOICE_DIR") or os.environ.get("MARVIN_VOICES_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".local" / "share" / "marvin" / "voices"


def _list_installed_voices(voices_dir: Path | None = None) -> list[str]:
    vdir = voices_dir or _voices_dir_path()
    if not vdir.is_dir():
        return []
    return sorted(p.stem for p in vdir.glob("*.onnx") if p.is_file())


def _read_disk_config(path: Path | None = None) -> dict[str, Any]:
    cfg_path = path or _config_file_path()
    if not cfg_path.is_file():
        return {}
    raw = cfg_path.read_text(encoding="utf-8")
    if not raw.strip():
        return {}
    parsed = json.loads(raw)
    return parsed if isinstance(parsed, dict) else {}


def _merged_disk_settings(path: Path | None = None) -> dict[str, Any]:
    merged = dict(DEFAULT_SETTINGS)
    disk = _read_disk_config(path)
    for key in DEFAULT_SETTINGS:
        if key in disk:
            merged[key] = disk[key]
    return merged


def _save_disk_config(patch: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    cfg_path = path or _config_file_path()
    existing: dict[str, Any] = {}
    try:
        existing = _read_disk_config(cfg_path)
    except Exception:
        existing = {}
    merged_raw = dict(DEFAULT_SETTINGS)
    merged_raw.update(existing)
    merged_raw.update(patch)

    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".config.", suffix=".tmp", dir=str(cfg_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(merged_raw, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.replace(tmp_name, cfg_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise

    return {key: merged_raw[key] for key in DEFAULT_SETTINGS}


def _validate_int(name: str, value: Any, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"'{name}' must be an integer between {low} and {high}.")
    if value < low or value > high:
        raise ValueError(f"'{name}' must be between {low} and {high} (got {value}).")
    return value


def _validate_bool(name: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"'{name}' must be a boolean.")
    return value


def _validate_settings_patch(args: dict[str, Any]) -> dict[str, Any]:
    patch: dict[str, Any] = {}
    for key, value in args.items():
        if value is None:
            continue
        if key not in DEFAULT_SETTINGS:
            raise ValueError(
                f"Unknown setting '{key}'. Supported settings: {', '.join(DEFAULT_SETTINGS.keys())}."
            )
        if key == "mode":
            if not isinstance(value, str) or value not in VALID_MODES:
                raise ValueError(f"'mode' must be one of: {', '.join(VALID_MODES)}.")
            patch[key] = value
        elif key == "theme":
            if not isinstance(value, str) or value not in VALID_THEMES:
                raise ValueError(f"'theme' must be one of: {', '.join(VALID_THEMES)}.")
            patch[key] = value
        elif key == "volume":
            patch[key] = _validate_int(key, value, 0, 255)
        elif key in (
            "muted",
            "tts_enabled",
            "voice_cues",
            "auto_rotate",
            "speak_on_stop",
            "auto_review_on_stop",
        ):
            patch[key] = _validate_bool(key, value)
        elif key == "voice":
            if not isinstance(value, str) or not value.strip():
                raise ValueError("'voice' must be a non-empty Piper voice stem or .onnx path.")
            patch[key] = value.strip()
        elif key == "speech_rate":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("'speech_rate' must be a number between 0.5 and 2.0.")
            rate = float(value)
            if rate < 0.5 or rate > 2.0:
                raise ValueError(f"'speech_rate' must be between 0.5 and 2.0 (got {rate}).")
            patch[key] = round(rate, 3)
        elif key == "whisper_model":
            if not isinstance(value, str) or value not in VALID_WHISPER_MODELS:
                raise ValueError(f"'whisper_model' must be one of: {', '.join(VALID_WHISPER_MODELS)}.")
            patch[key] = value
        elif key == "brightness":
            patch[key] = _validate_int(key, value, 10, 255)
        elif key == "dim_timeout_s":
            patch[key] = _validate_int(key, value, 5, 600)
        elif key == "sleep_timeout_s":
            patch[key] = _validate_int(key, value, 0, 1800)
        elif key == "rotation":
            patch[key] = _validate_int(key, value, 0, 3)
        elif key == "vad_silence_ms":
            patch[key] = _validate_int(key, value, 500, 4000)
        elif key == "ble_device_name":
            if not isinstance(value, str) or not value.strip():
                raise ValueError("'ble_device_name' must be a non-empty string.")
            patch[key] = value.strip()
    return patch


def _http_request(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    timeout_s: float = DEFAULT_HTTP_TIMEOUT_S,
) -> dict[str, Any]:
    url = f"{_daemon_base_url()}{path}"
    data = None
    headers: dict[str, str] = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            if not raw.strip():
                return {"ok": True}
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {"ok": True, "result": parsed}
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace").strip()
        except Exception:
            pass
        raise RuntimeError(f"Marvin daemon HTTP {exc.code} on {method} {path}: {detail or exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise _DaemonOfflineError(
            f"Cannot reach Marvin daemon at {_daemon_base_url()} ({exc.reason}). "
            "Ensure `marvin-daemon` is running."
        ) from exc
    except TimeoutError as exc:
        raise RuntimeError(f"Timed out waiting for Marvin daemon on {method} {path}.") from exc


def _call_tool(name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
    args = arguments if isinstance(arguments, dict) else {}

    if name == "marvin_notify":
        title = str(args.get("title") or "").strip()
        summary = str(args.get("summary") or "").strip()
        if not title or not summary:
            return "marvin_notify requires non-empty 'title' and 'summary'.", True
        expression = str(args.get("expression") or "happy")
        if expression not in VALID_EXPRESSIONS:
            return f"Invalid expression '{expression}'. Valid expressions: {', '.join(VALID_EXPRESSIONS)}.", True
        speak = bool(args.get("speak", True))
        conversation_id = str(args.get("conversation_id") or os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "") or "")
        resp = _http_request(
            "POST",
            "/api/notify",
            {
                "title": title,
                "summary": summary,
                "expression": expression,
                "speak": speak,
                "conversation_id": conversation_id,
            },
        )
        return json.dumps(resp, indent=2), False

    if name == "marvin_ask_review":
        title = str(args.get("title") or "").strip()
        summary = str(args.get("summary") or "").strip()
        if not title or not summary:
            return "marvin_ask_review requires non-empty 'title' and 'summary'.", True
        speak = bool(args.get("speak", True))
        timeout_seconds = int(args.get("timeout_seconds", 180))
        timeout_seconds = max(5, min(900, timeout_seconds))
        conversation_id = str(args.get("conversation_id") or os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "") or "")
        resp = _http_request(
            "POST",
            "/api/review",
            {
                "title": title,
                "summary": summary,
                "conversation_id": conversation_id,
                "speak": speak,
                "wait": True,
                "timeout_s": timeout_seconds,
            },
            timeout_s=float(timeout_seconds) + 20.0,
        )
        action = resp.get("action", "unknown")
        transcript = resp.get("transcript", "")
        summary_lines = [f"Review result: action={action}"]
        if transcript:
            summary_lines.append(f"User voice reply: {transcript}")
        summary_lines.append(json.dumps(resp, indent=2))
        return "\n".join(summary_lines), False

    if name == "marvin_set_face":
        expression = args.get("expression")
        theme = args.get("theme")
        status = args.get("status")
        if expression is not None and expression not in VALID_EXPRESSIONS:
            return f"Invalid expression '{expression}'. Valid expressions: {', '.join(VALID_EXPRESSIONS)}.", True
        if theme is not None and theme not in VALID_THEMES:
            return f"Invalid theme '{theme}'. Valid themes: {', '.join(VALID_THEMES)}.", True
        resp = _http_request(
            "POST",
            "/api/face",
            {
                "expression": expression,
                "theme": theme,
                "status": status,
            },
        )
        return json.dumps(resp, indent=2), False

    if name == "marvin_speak":
        text = str(args.get("text") or "").strip()
        if not text:
            return "marvin_speak requires non-empty 'text'.", True
        resp = _http_request("POST", "/api/speak", {"text": text})
        return json.dumps(resp, indent=2), False

    if name == "marvin_get_status":
        resp = _http_request("GET", "/api/status")
        return json.dumps(resp, indent=2), False

    if name == "marvin_get_settings":
        try:
            resp = _http_request("GET", "/api/settings")
            resp.setdefault("daemon_online", True)
            return json.dumps(resp, indent=2), False
        except _DaemonOfflineError:
            cfg_path = _config_file_path()
            settings = _merged_disk_settings(cfg_path)
            fallback = {
                "ok": True,
                "daemon_online": False,
                "ble_connected": False,
                "settings": settings,
                "installed_voices": _list_installed_voices(),
                "recommended_voices": RECOMMENDED_VOICES,
                "config_path": str(cfg_path),
                "note": "Marvin daemon is currently offline; showing persisted settings from disk.",
            }
            return json.dumps(fallback, indent=2), False

    if name == "marvin_update_settings":
        try:
            patch = _validate_settings_patch(args)
        except ValueError as exc:
            return str(exc), True
        if not patch:
            return "Provide at least one setting to update.", True

        try:
            resp = _http_request("POST", "/api/settings", patch)
            resp.setdefault("daemon_online", True)
            return json.dumps(resp, indent=2), False
        except _DaemonOfflineError:
            cfg_path = _config_file_path()
            saved = _save_disk_config(patch, cfg_path)
            fallback = {
                "ok": True,
                "daemon_online": False,
                "pushed_to_device": False,
                "saved_to_disk": True,
                "updated": sorted(patch.keys()),
                "settings": saved,
                "config_path": str(cfg_path),
                "note": (
                    "Marvin daemon is offline; validated settings were saved to disk "
                    "and will apply automatically when marvin-daemon starts and connects."
                ),
            }
            return json.dumps(fallback, indent=2), False

    return f"Unknown tool: {name}", True


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def handle_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    """Handle one JSON-RPC 2.0 request or notification. Returns None for notifications."""
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}
    is_notification = "id" not in msg or req_id is None

    if method == "initialize":
        requested = params.get("protocolVersion") if isinstance(params, dict) else None
        protocol_version = (
            requested if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS
            else DEFAULT_PROTOCOL_VERSION
        )
        return _jsonrpc_result(
            req_id,
            {
                "protocolVersion": protocol_version,
                "capabilities": {
                    "tools": {"listChanged": False},
                },
                "serverInfo": {
                    "name": SERVER_NAME,
                    "version": SERVER_VERSION,
                },
            },
        )

    if method in ("notifications/initialized", "notifications/cancelled", "initialized"):
        return None

    if method == "ping":
        return None if is_notification else _jsonrpc_result(req_id, {})

    if method == "tools/list":
        return _jsonrpc_result(req_id, {"tools": TOOLS})

    if method == "resources/list":
        return _jsonrpc_result(req_id, {"resources": []})

    if method == "prompts/list":
        return _jsonrpc_result(req_id, {"prompts": []})

    if method == "tools/call":
        if not isinstance(params, dict):
            return _jsonrpc_error(req_id, -32602, "Invalid params: expected object")
        tool_name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(tool_name, str) or not tool_name:
            return _jsonrpc_error(req_id, -32602, "Invalid params: missing tool name")
        try:
            text, is_error = _call_tool(tool_name, arguments)
        except Exception as exc:
            text, is_error = str(exc), True
        return _jsonrpc_result(
            req_id,
            {
                "content": [{"type": "text", "text": text}],
                "isError": is_error,
            },
        )

    if is_notification:
        return None
    return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")


def _write_message(payload: dict[str, Any], use_content_length: bool) -> None:
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    out = sys.stdout.buffer
    if use_content_length:
        header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
        out.write(header + encoded)
    else:
        out.write(encoded + b"\n")
    out.flush()


def _read_messages():
    """Yield (raw_json_bytes, use_content_length) from stdin.

    Supports both standard MCP newline-delimited JSON and LSP Content-Length framing.
    """
    inp = sys.stdin.buffer
    while True:
        line = inp.readline()
        if not line:
            return
        stripped = line.strip()
        if not stripped:
            continue

        if stripped.lower().startswith(b"content-length:"):
            try:
                content_length = int(stripped.split(b":", 1)[1].strip())
            except ValueError:
                continue
            while True:
                hdr = inp.readline()
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break
            body = inp.read(content_length)
            if not body:
                return
            yield body, True
        else:
            yield stripped, False


def serve_stdio() -> int:
    for raw_bytes, use_content_length in _read_messages():
        try:
            msg = json.loads(raw_bytes.decode("utf-8"))
        except Exception as exc:
            _write_message(_jsonrpc_error(None, -32700, f"Parse error: {exc}"), use_content_length)
            continue

        if not isinstance(msg, dict):
            _write_message(_jsonrpc_error(None, -32600, "Invalid Request"), use_content_length)
            continue

        response = handle_message(msg)
        if response is not None:
            _write_message(response, use_content_length)
    return 0


if __name__ == "__main__":
    raise SystemExit(serve_stdio())
