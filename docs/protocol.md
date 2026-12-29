# Marvin Protocol & Architecture Specification

This document describes the canonical wire protocols shared by all three layers of **Marvin** (the M5Stack CoreS3 personal desk companion for Antigravity):

1. **Firmware (`firmware/`)**: ESP-IDF v5.3+ C++ on M5Stack CoreS3 / CoreS3 SE (NimBLE GATT server, M5Unified half-duplex audio, animated faces, power management).
2. **Host Daemon (`daemon/`)**: Async Python 3 service (`marvin-daemon`) running on Linux/macOS/Windows via BlueZ/`bleak`, local `faster-whisper` STT, local `piper-tts`, `aiohttp` HTTP IPC server, and Antigravity bridge.
3. **Antigravity Global Plugin (`plugin/`)**: Native Antigravity plugin installed under `~/.gemini/config/plugins/marvin/` providing lifecycle hooks (`hooks.json`), MCP tools (`mcp_config.json`), a usage skill (`skills/marvin/SKILL.md`), and companion rules (`rules/AGENTS.md`).

Machine-readable schema: [protocol.json](../protocol/protocol.json).

---

## 1. End-to-End Architecture

```mermaid
flowchart LR
    subgraph AGY["Antigravity Agent"]
        HOOKS["hooks.json -> marvin_hook.py\n(stdlib, <30ms, fail-open)"]
        MCP["mcp_config.json -> mcp_server.py\n(5 MCP tools over stdio)"]
    end

    subgraph DAEMON["Host Daemon (marvin-daemon :7742)"]
        IPC["HTTP IPC Server\n127.0.0.1:7742"]
        STT["faster-whisper\n(local CPU int8 STT)"]
        TTS["piper-tts\n(local TTS -> 16kHz PCM)"]
        BRIDGE["Antigravity Bridge\n(agy CLI / ConversationService)"]
        BLEC["Bleak BLE Client\n(auto-reconnect + chunking)"]
    end

    subgraph CORES3["M5Stack CoreS3 (Marvin-CoreS3)"]
        BLES["NimBLE GATT Server"]
        AUDIO["Half-Duplex Audio Engine\nES7210 Mic <-> AW88298 Spk\n(IMA-ADPCM + VAD)"]
        UI["M5Canvas UI & 4 Face Themes\n+ Review Cards"]
        PWR["AXP2101 + Tickless Light Sleep"]
    end

    HOOKS -- "POST /api/event" --> IPC
    MCP -- "POST /api/{notify,review,face,speak}\nGET /api/status" --> IPC
    IPC <--> BLEC
    BLEC <--> STT
    BLEC <--> TTS
    STT --> BRIDGE
    BLEC <-- "BLE GATT\nCTRL_RX/TX + AUDIO_UP/DOWN + STATUS" --> BLES
    BLES <--> AUDIO
    BLES <--> UI
    PWR --- UI
```

---

## 2. BLE GATT Profile

- **Advertised Device Name**: `Marvin-CoreS3`
- **Preferred ATT MTU**: `512` bytes (minimum recommended: `247` bytes)
- **Primary Service UUID**: `7b5e0001-4d61-7276-696e-416779424c45` (`4d61-7276-696e-416779424c45` = ASCII `MarvinAgyBLE`)

| Characteristic | UUID | Direction | Properties | Payload Encoding |
| :--- | :--- | :--- | :--- | :--- |
| `CTRL_RX` | `7b5e0002-4d61-7276-696e-416779424c45` | Host -> CoreS3 | Write, WriteNoRsp | Chunked UTF-8 JSON |
| `CTRL_TX` | `7b5e0003-4d61-7276-696e-416779424c45` | CoreS3 -> Host | Notify | Chunked UTF-8 JSON |
| `AUDIO_UP` | `7b5e0004-4d61-7276-696e-416779424c45` | CoreS3 -> Host | Notify | IMA-ADPCM packet |
| `AUDIO_DOWN` | `7b5e0005-4d61-7276-696e-416779424c45` | Host -> CoreS3 | WriteNoRsp | IMA-ADPCM packet |
| `STATUS` | `7b5e0006-4d61-7276-696e-416779424c45` | CoreS3 -> Host | Read, Notify | Unchunked UTF-8 JSON |

### Power-Aware Connection Intervals

To maximize battery life while keeping voice latency low:

- **Active mode** (voice streaming or active UI interaction): 15–30 ms connection interval, slave latency `0`.
- **Idle mode**: 100–200 ms connection interval, slave latency `4` (allows ESP32-S3 NimBLE light-sleep between polls).

---

## 3. Control Channel Framing (`CTRL_RX` & `CTRL_TX`)

Because control JSON messages (such as `review_card` summaries) may exceed a single BLE characteristic payload, all writes/notifications on `CTRL_RX` and `CTRL_TX` use a 1-byte framing header:

```text
Byte 0        Bytes 1..N
+-----------+-------------------------------+
| flags (1B)| UTF-8 JSON chunk payload      |
+-----------+-------------------------------+
```

| Flag Value | Name | Meaning |
| :--- | :--- | :--- |
| `0x01` | `START` | First chunk of a multi-chunk message (resets reassembly buffer) |
| `0x00` | `CONT` | Continuation chunk of an in-progress message |
| `0x02` | `END` | Final chunk of a multi-chunk message (dispatch complete JSON) |
| `0x03` | `SINGLE` | `START \| END` — complete JSON message fits in one chunk |

Maximum UTF-8 bytes per chunk = `ATT_MTU - 3 (ATT header) - 1 (flags byte)`.

---

## 4. Control JSON Message Schemas

### 4.1 `CTRL_RX` (Host -> CoreS3)

- **`state`**: Update companion expression and status bar.
  ```json
  {"type": "state", "expression": "working", "status": "Running pytest", "task": "marvin"}
  ```
- **`review_card`**: Display an interactive Review Card overlay.
  ```json
  {
    "type": "review_card",
    "id": "rev_01",
    "conversation_id": "conv-uuid",
    "title": "Unit tests passing",
    "summary": "All 24 tests passed. Ready to merge or review diff?",
    "actions": ["continue", "speak", "dismiss"],
    "speak": true
  }
  ```
- **`clear_review`**: Dismiss an active review card.
  ```json
  {"type": "clear_review", "id": "rev_01"}
  ```
- **`set_theme`**: Switch animated face theme (persisted in device NVS).
  ```json
  {"type": "set_theme", "theme": "marvin"}
  ```
- **`set_settings`**: Partial live hardware settings update (all fields besides `type` are optional; applied immediately and persisted in device NVS `"marvin_cfg"`). Setting `sleep_timeout_s: 0` disables automatic backlight sleep (always-on desk mode). Setting `auto_rotate: false` with `rotation` (`0..3`) locks screen orientation and pauses BMI270 IMU polling.
  ```json
  {
    "type": "set_settings",
    "theme": "marvin",
    "volume": 152,
    "muted": false,
    "brightness": 200,
    "dim_timeout_s": 20,
    "sleep_timeout_s": 60,
    "auto_rotate": true,
    "rotation": 1,
    "vad_silence_ms": 1200
  }
  ```
- **`audio_start` / `audio_end`**: Bracket a TTS audio stream on `AUDIO_DOWN`. When `auto_record` is `true` (used for short Tap-to-Talk voice cues), firmware immediately transitions from speaker playback to half-duplex microphone recording (`voice_start` carrying `conversation_id`) on `PlaybackFinished`.
  ```json
  {"type": "audio_start", "stream_id": 42, "sample_rate": 16000, "auto_record": false, "conversation_id": ""}
  {"type": "audio_end", "stream_id": 42}
  ```
- **`toast`**: Brief transient on-screen message.
  ```json
  {"type": "toast", "text": "Connected to Antigravity"}
  ```
- **`ping`**: Keepalive / latency check.
  ```json
  {"type": "ping", "ts": 1735489541000}
  ```

### 4.2 `CTRL_TX` (CoreS3 -> Host)

- **`talk_request`**: User clicked `BtnA` / tapped face / tapped `[Speak]` to initiate Tap-to-Talk. If `voice_cues` and TTS are enabled, host immediately streams a short pre-cached spoken cue (`audio_start` with `"auto_record": true`); otherwise firmware opens the microphone automatically after a brief fallback window.
  ```json
  {"type": "talk_request", "conversation_id": "conv-uuid"}
  ```
- **`voice_start`**: Microphone recording started (after Tap-to-Talk or cue `auto_record` handoff).
  ```json
  {"type": "voice_start", "stream_id": 7, "sample_rate": 16000, "conversation_id": "conv-uuid"}
  ```
- **`voice_end`**: Recording ended (`reason`: `"vad_silence"`, `"user_tap"`, `"timeout"`, or `"error"`).
  ```json
  {"type": "voice_end", "stream_id": 7, "reason": "vad_silence"}
  ```
- **`voice_cancel`**: User cancelled recording before completion.
  ```json
  {"type": "voice_cancel", "stream_id": 7}
  ```
- **`review_action`**: User tapped a Review Card button (`action`: `"continue"`, `"speak"`, `"dismiss"`).
  ```json
  {"type": "review_action", "id": "rev_01", "conversation_id": "conv-uuid", "action": "continue", "text": ""}
  ```
- **`theme_changed`**: User swiped/tapped to switch face themes on CoreS3.
  ```json
  {"type": "theme_changed", "theme": "pixel_buddy"}
  ```
- **`mute_changed`**: User toggled microphone/speaker mute.
  ```json
  {"type": "mute_changed", "muted": true}
  ```
- **`wake`**: Device woke from display sleep on touch.
  ```json
  {"type": "wake"}
  ```
- **`pong`**: Response to `ping`.
  ```json
  {"type": "pong", "ts": 1735489541000}
  ```

### 4.3 `STATUS` Telemetry Characteristic (Device -> Host)

Unchunked UTF-8 JSON snapshot readable anytime and notified on state or settings updates:

```json
{
  "battery_pct": 88.0,
  "charging": true,
  "muted": false,
  "theme": "cyber_bot",
  "expression": "idle",
  "screen_on": true,
  "volume": 152,
  "brightness": 200,
  "auto_rotate": true,
  "rotation": 1
}
```

---

## 5. Audio Streaming (`AUDIO_UP` & `AUDIO_DOWN`)

### CoreS3 Half-Duplex Hardware Constraint

On M5Stack CoreS3, the ES7210 microphone array and AW88298 speaker amplifier share the same I2S bus. Firmware **must** enforce strict half-duplex switching:
- Always call `M5.Speaker.end()` before `M5.Mic.begin()`.
- Always call `M5.Mic.end()` before `M5.Speaker.begin()`.
- Never activate mic and speaker simultaneously.

### IMA-ADPCM Packet Format

Both `AUDIO_UP` and `AUDIO_DOWN` carry standard **Intel/DVI IMA-ADPCM** encoded from 16 kHz, 16-bit signed mono PCM (64 kbps compressed, 4:1 compression vs 256 kbps raw PCM).

```text
Offset  Size  Type       Field
0       2     uint16_le  seq        Wrapping packet sequence number
2       2     int16_le   predictor  Decoder predictor state BEFORE nibble 0 of byte 0
4       1     uint8      index      Step table index (0..88) BEFORE nibble 0 of byte 0
5       1     uint8      reserved   0x00
6       N     uint8[N]   payload    IMA-ADPCM bytes (low nibble first, then high nibble)
```

- Struct format: `<HhBB` (6-byte header).
- Target packet size: `N = 200` ADPCM bytes = `400` PCM samples = `25 ms` at `16 kHz` (`206` total bytes per BLE packet).
- Because each packet carries its own `(predictor, index)` header, a dropped BLE packet only affects 25 ms of audio and immediately resynchronizes on the next packet.
- Nibble order: **low nibble (`byte & 0x0F`) is sample `2k`**, **high nibble (`(byte >> 4) & 0x0F`) is sample `2k+1`**.
- Step table (89 entries) and index table (`[-1,-1,-1,-1,2,4,6,8,-1,-1,-1,-1,2,4,6,8]`) are specified verbatim in [protocol.json](../protocol/protocol.json).

---

## 6. Face Themes & Expressions

### Themes (`FaceTheme`)

| Canonical Name | Description |
| :--- | :--- |
| `cyber_bot` | Expressive glowing cyan rounded eyes & animated mouth on pure black |
| `marvin` | Retro sci-fi brushed-slate visor & wry glowing emerald-cyan eyes |
| `pixel_buddy` | Chunky 16-bit pixel-art companion on dark indigo-black |
| `orb_wave` | Minimalist futuristic glowing AI orb with reactive soundwave rings |

### Expressions (`Expression`)

`idle`, `sleepy`, `listening`, `thinking`, `working`, `speaking`, `review_needed`, `happy`, `error`.

---

## 7. Host Daemon HTTP IPC API

Default base URL: `http://127.0.0.1:7742` (overridable via `MARVIN_DAEMON_URL`).

| Method & Path | Purpose | Key Request Fields | Key Response Fields |
| :--- | :--- | :--- | :--- |
| `GET /health` | Liveness & quick BLE status | — | `ok`, `ble_connected`, `device_state`, `active_conversation_id`, `pending_reviews` |
| `GET /api/status` | Full companion state & pending reviews | — | `ok`, `ble_connected`, `theme`, `expression`, `muted`, `device_state`, `active_conversation_id`, `pending_reviews` |
| `POST /api/event` | Antigravity lifecycle hook intake (returns in `<50ms`) | `hook_event`, `conversation_id`, `tool_name`, `error`, `last_user_input`, `transcript_path`, `workspace`, `summary` | `ok` |
| `POST /api/notify` | Non-blocking face/toast/TTS update | `title`, `summary`, `expression`, `speak`, `conversation_id` | `ok` |
| `POST /api/review` | Interactive Review Card (optionally blocking for user tap or voice reply) | `title`, `summary`, `conversation_id`, `speak`, `wait`, `timeout_s` | `ok`, `review_id`, `action` (`continue\|dismiss\|voice_reply\|timeout`), `transcript` |
| `POST /api/face` | Set expression, face theme, and/or status caption | `expression`, `theme`, `status` | `ok` |
| `POST /api/speak` | Synthesize and stream TTS to device | `text` | `ok` |
| `GET /api/settings` | Read persisted companion settings & available Piper voices | — | `ok`, `settings`, `installed_voices`, `recommended_voices`, `config_path`, `ble_connected` |
| `POST /api/settings` | Validate, persist (`~/.config/marvin/config.json`), hot-reload speech, and push hardware settings via `CTRL_RX` `set_settings` | Partial patch of the 18 canonical settings keys | `ok`, `updated`, `settings`, `pushed_to_device` |

### Canonical Settings (`~/.config/marvin/config.json`)

- **Device-synced (pushed over BLE via `set_settings` on update & reconnect, saved in NVS)**: `theme`, `volume` (`0..255`), `muted`, `brightness` (`10..255`), `dim_timeout_s` (`5..600`), `sleep_timeout_s` (`0..1800`, `0` = never sleep), `auto_rotate`, `rotation` (`0..3`), `vad_silence_ms` (`500..4000`).
- **Host-only (hot-reloaded in `marvin-daemon`)**: `mode` (`interactive|buddy`), `voice` (Piper stem or `.onnx` path), `tts_enabled`, `voice_cues` (rotating spoken button prompts/acknowledgments), `speech_rate` (`0.5..2.0`, maps to Piper `length_scale = 1 / speech_rate`), `whisper_model` (`tiny.en|base.en|small.en|medium.en|tiny|base|small`), `speak_on_stop`, `auto_review_on_stop`, `ble_device_name`.
