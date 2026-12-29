# Marvin — M5Stack Personal Desk Companion for Antigravity

**Marvin** turns an **M5StickS3** or **M5Stack CoreS3 / CoreS3 SE** into a vibrant, ultra power-efficient, wireless desk companion for **Google Antigravity**. It connects directly to your workstation over **Bluetooth Low Energy (BLE)** (no Wi-Fi or tethered USB required at runtime), animates your agent's live state with four neon-bloom face themes, speaks aloud using **100% local TTS** (`piper-tts`), transcribes Tap-to-Talk voice commands with **100% local STT** (`faster-whisper`), and runs in either **Interactive Mode** (full multi-turn voice sessions & Review Cards) or **Desktop Buddy Mode** (a lively desk toy that tracks all active conversations and answers fast local voice commands).

---

## Animated Face Themes

Switch themes anytime via `BtnB` (M5StickS3), horizontal swipe / top-bar tap (CoreS3), voice (*"switch to marvin face"*), or `marvin_update_settings(theme=...)` (persisted in device NVS):

| Landscape (`240×135` / `320×240`) | Portrait (`135×240` BMI270 Auto-Rotate) |
| :---: | :---: |
| ![Marvin Vibrant Face Themes — Landscape](docs/images/faces_landscape.png) | ![Marvin Vibrant Face Themes — Portrait](docs/images/faces_portrait.png) |

| Theme | Aesthetic |
| :--- | :--- |
| `cyber_bot` | Glowing cyan neon rounded eyes, rosy cheeks, animated mouth, equalizer bars, and floating mood particles on pure black |
| `marvin` | Retro sci-fi brushed-slate/chrome android visor silhouette with glowing emerald-cyan angled eyes and chin equalizer slit |
| `pixel_buddy` | Chunky crisp 16-bit pixel-art companion on dark indigo-black with catchlight eyes, pixel equalizer, and pixel badges |
| `orb_wave` | Minimalist volumetric glowing AI orb with concentric harmonic soundwave rings and radar telemetry arcs |

**Supported expressions**: `idle`, `sleepy`, `listening`, `thinking`, `working`, `speaking`, `review_needed`, `happy`, `error`.

---

## Operating Modes: Interactive vs. Desktop Buddy

Switch modes anytime via `marvin_update_settings(mode="buddy"|"interactive")`, CLI (`marvin-daemon --mode buddy`), or by voice (*"buddy mode"* / *"interactive mode"*):

- **Interactive Mode (`mode: "interactive"`, default)**:
  - Full two-way Antigravity voice companion.
  - Standalone voice prompts open a real conversation directly in the **Antigravity Desktop App sidebar** (falling back cleanly to the `agy` CLI when the Desktop App is closed) and stay inside that **same conversation** across follow-up turns via `marvin_ask_review`.
  - Finished turns and agent checkpoints display interactive **Review Cards** with `[Continue]`, `[Speak]`, and `[Dismiss]` actions.
- **Desktop Buddy Mode (`mode: "buddy"`)**:
  - Lively desktop buddy toy that keeps the full-screen vibrant animated face visible (no intrusive Review Cards on `Stop` hooks) and tracks status across **all** concurrent Antigravity conversations (celebrating finished tasks while seamlessly returning to `working` if other tasks are still running).
  - Handles fast, **100% local voice interactions** with short-term buddy memory and mood awareness — never spawning new Antigravity conversations:
    - **Multi-conversation status & recall**: *"status"*, *"what's happening"*, *"progress"*, *"what finished"*, *"last update"*, *"repeat that"*
    - **Voice timers & Pomodoro**: *"set a timer for 5 minutes"*, *"30 second timer"*, *"pomodoro"* (25 min focus timer), *"how much time left"*, *"cancel timer"*
    - **Natural small talk & mood-aware check-ins**: *"how are you?"* (adapts to low battery or running tasks), *"good morning / afternoon / evening"*, *"who are you?"*, *"I'm tired / stuck / stressed"* (warm encouragement), *"can you hear me?"*, *"you're awesome"*, *"goodbye"*
    - **Desk-toy fun & decisions**: *"tell me a joke"* (plus *"another one"* follow-up!), *"give me a pep talk"*, *"flip a coin"*, *"roll a dice / d20 / d100"*, *"yes or no / should I ...?"* (magic 8-ball)
    - **Device controls & info**: *"cyber / marvin / pixel / orb"* or *"switch face"*, *"louder / quieter / max volume"*, *"mute / unmute"*, *"brighter / dimmer"*, *"auto rotate on/off"*, *"battery"*, *"what time is it?"*, *"what's the date?"*
    - **Mode switch**: *"interactive mode"* to resume full Antigravity voice sessions

---

## Architecture

```mermaid
flowchart LR
    subgraph AGY["Antigravity (Global Plugin)"]
        H["Lifecycle Hooks\n(hooks.json -> marvin_hook.py)"]
        M["MCP Tools Server\n(mcp_config.json -> mcp_server.py)"]
        SR["Skill + Rules\n(SKILL.md & AGENTS.md)"]
    end

    subgraph HOST["Host Companion Daemon (marvin-daemon)"]
        IPC["HTTP IPC Server\n127.0.0.1:7742"]
        STT["faster-whisper STT\n(local CPU int8)"]
        TTS["piper-tts + VoiceCueBank\n(local 16kHz PCM + RAM cues)"]
        BR["Antigravity Bridge\n(Desktop ConversationService / agy CLI)"]
        BLE["bleak BLE Client\n(auto-reconnect + chunking)"]
    end

    subgraph HW["M5StickS3 / M5Stack CoreS3 (Marvin-CoreS3)"]
        GATT["NimBLE GATT Server\n(MTU 512, power-aware intervals)"]
        AUD["Half-Duplex Audio Engine\nES8311 or ES7210/AW88298\nIMA-ADPCM + VAD + 150ms Jitter Buf"]
        FACE["Double-Buffered M5Canvas UI\n4 Vibrant Face Themes\n+ Review Cards + BMI270 Rotate"]
        PM["PMIC Telemetry +\nTickless Light Sleep"]
    end

    H -- "POST /api/event (<30ms)" --> IPC
    M -- "7 MCP tools (notify/review/settings/...)" --> IPC
    IPC <--> BLE
    BLE <--> STT
    BLE <--> TTS
    STT --> BR
    BLE <-- "BLE GATT\nCTRL_RX/TX, AUDIO_UP/DOWN, STATUS" --> GATT
    GATT <--> AUD
    GATT <--> FACE
    PM --- FACE
```

Full wire protocol, BLE UUIDs, IMA-ADPCM packet layout, and HTTP IPC schemas: [docs/protocol.md](docs/protocol.md) and [protocol/protocol.json](protocol/protocol.json).

---

## Hardware Support (M5StickS3 & M5Stack CoreS3 / CoreS3 SE)

Marvin auto-detects the M5Stack board at boot via `M5Unified` and adapts its display layout, inputs, audio codec, and power management automatically:

- **M5StickS3**: Compact **240×135** landscape / **135×240** portrait IPS display with **BMI270 IMU 4-way automatic screen rotation** (polled at 8 Hz only while awake, with gravity hysteresis + 450 ms debounce; lockable via `auto_rotate: false` + `rotation: 0..3`), **ES8311** half-duplex audio codec, and physical buttons:
  - **`BtnA` (front button)**: Tap-to-Talk on Face View (with instant rotating spoken prompt like *"Hm?"* / *"Yes?"* / *"Go ahead?"* before opening the mic); confirms the focused action on Review Cards.
  - **`BtnB` (side button)**: Short press cycles face themes (Face View) or moves Review Card selection; long press toggles mute / dismisses a Review Card.
- **M5Stack CoreS3 / CoreS3 SE**: 2.0" **320×240** capacitive touchscreen (`M5Canvas` double-buffered in 8 MB Octal PSRAM), AXP2101 PMIC, strict half-duplex **ES7210 mic ↔ AW88298 speaker** I2S sharing. Tap face to talk, swipe horizontally or tap the top bar to switch face themes, and tap Review Card buttons (`[Continue]`, `[Speak]`, `[Dismiss]`).
- **Ultra Power-Efficient**: ESP-IDF `CONFIG_PM_ENABLE` + FreeRTOS tickless idle + NimBLE modem/light sleep + dynamic BLE connection intervals (15–30 ms active, 100–200 ms latency 4 idle). Display auto-dims (`dim_timeout_s`, default 20 s) and sleeps (`sleep_timeout_s`, default 60 s; set `0` for always-on desk mode), waking instantly on touch, button press, or BLE event.
- **Crystal-Clear Audio**: Host daemon resamples Piper TTS via anti-aliased `libswresample` (`22050 → 16000 Hz`) with headroom conditioning and monotonic BLE pre-buffer bursts; firmware uses a 6-packet (150 ms) jitter pre-buffer + 100 ms DMA coalescing + ES8311 ADC startup-pop suppression.
- **Wireless Transport**: BLE-only at runtime (advertises as **`Marvin-CoreS3`**). USB-C is used only for flashing firmware, serial debug monitoring, and charging.

---

## Quickstart

### 1. Setup ESP-IDF & Flash Firmware

```bash
./scripts/setup_esp_idf.sh
```

Connect your M5StickS3 or M5Stack CoreS3 over USB-C and flash:

```bash
source ~/esp/esp-idf/export.sh
cd firmware
idf.py -p /dev/ttyACM0 flash monitor
```

Press `Ctrl+]` to exit the serial monitor. Once booted, the device advertises over BLE as **`Marvin-CoreS3`**.

*(Linux tip: if `/dev/ttyACM0` reports permission denied, add your user to `dialout` or `uucp`, or install a udev rule for Espressif USB-JTAG `idVendor=="303a", idProduct=="1001"`.)*

### 2. Setup Host Daemon & Connect over BLE

```bash
./scripts/setup_daemon.sh
```

This creates `daemon/.venv`, installs `marvin-daemon` (`bleak`, `aiohttp`, `faster-whisper`, `piper-tts`, `numpy`), and downloads a default local Piper English voice model into `~/.local/share/marvin/voices/`.

Start the daemon:

```bash
./daemon/.venv/bin/marvin-daemon
```

Or launch directly in Desktop Buddy mode:

```bash
./daemon/.venv/bin/marvin-daemon --mode buddy
```

The daemon automatically scans for **`Marvin-CoreS3`** via BlueZ/`bleak`, negotiates `MTU=512`, syncs persisted settings, pre-warms rotating spoken voice cues in RAM, and reconnects automatically if the device sleeps or moves out of range.

> **Testing without hardware**: Run `./daemon/.venv/bin/marvin-daemon --mock-ble` to exercise the HTTP IPC API, Antigravity hooks, and MCP tools without physical hardware connected.

### 3. Install the Global Antigravity Plugin

```bash
./scripts/install_plugin.sh
```

This symlinks `plugin/` to `~/.gemini/config/plugins/marvin` (pass `--copy` to copy instead of symlinking). Antigravity automatically discovers:

- **Lifecycle Hooks** (`hooks.json` → `hooks/marvin_hook.py`): pure Python stdlib, `<30 ms`, `0.4 s` timeout, strictly fail-open (`{}` stdout even if the daemon is offline).
- **MCP Server** (`mcp_config.json` → `mcp/mcp_server.py`): zero-dependency JSON-RPC 2.0 stdio server exposing 7 tools.
- **Skill & Rules** (`skills/marvin/SKILL.md` & `rules/AGENTS.md`): teaches Antigravity when to notify, ask for review, run persistent voice sessions, and update settings.

---

## MCP Tools & Live Configuration (`~/.config/marvin/config.json`)

### MCP Tools Exposed to Antigravity

- `marvin_notify(title, summary, expression="happy", speak=True)`
- `marvin_ask_review(title, summary, speak=True, timeout_seconds=180)` (up to `900`s for persistent voice sessions)
- `marvin_set_face(expression=None, theme=None, status=None)`
- `marvin_speak(text)`
- `marvin_get_status()`
- `marvin_get_settings()` — returns all 18 persistent settings plus installed & recommended Piper voices (falls back to `~/.config/marvin/config.json` when the daemon is offline)
- `marvin_update_settings(...)` — updates any subset of settings live, persists to `~/.config/marvin/config.json`, hot-reloads Whisper/Piper, and pushes hardware settings over BLE (or saves directly to disk when offline)

### Canonical Settings Schema (18 Settings)

Ask Antigravity naturally — e.g., *"Switch Marvin to buddy mode with the marvin theme, raise volume to 180, and disable screen auto-sleep"* — or edit `~/.config/marvin/config.json` / `POST http://127.0.0.1:7742/api/settings`:

| Key | Type / Range | Default | Synced to Device | Description |
| :--- | :--- | :--- | :---: | :--- |
| `mode` | `interactive \| buddy` | `interactive` | Host | Operating mode (`interactive` voice sessions vs `buddy` desktop toy + status reporter) |
| `theme` | `cyber_bot \| marvin \| pixel_buddy \| orb_wave` | `cyber_bot` | Yes (NVS) | Animated face theme |
| `volume` | int `0..255` | `152` | Yes (NVS) | Speaker volume |
| `muted` | bool | `false` | Yes (NVS) | Mute audio output |
| `brightness` | int `10..255` | `200` | Yes (NVS) | Active screen brightness |
| `dim_timeout_s` | int `5..600` | `20` | Yes (NVS) | Idle seconds before dimming |
| `sleep_timeout_s` | int `0..1800` | `60` | Yes (NVS) | Idle seconds before sleep (`0` = always on) |
| `auto_rotate` | bool | `true` | Yes (NVS) | BMI270 IMU 4-way auto-rotation |
| `rotation` | int `0..3` | `1` | Yes (NVS) | Fixed rotation when `auto_rotate` is `false` |
| `vad_silence_ms` | int `500..4000` | `1200` | Yes (NVS) | Post-speech silence to stop Tap-to-Talk |
| `voice` | string (stem or `.onnx` path) | `en_US-lessac-medium` | Host | Local Piper TTS voice (hot-reloaded) |
| `tts_enabled` | bool | `true` | Host | Enable/disable local Piper TTS |
| `voice_cues` | bool | `true` | Host | Rotating characterful spoken prompts/acknowledgments on button clicks |
| `speech_rate` | float `0.5..2.0` | `1.0` | Host | TTS speaking speed multiplier |
| `whisper_model` | `tiny.en \| base.en \| small.en \| medium.en \| tiny \| base \| small` | `base.en` | Host | Local `faster-whisper` STT model (hot-reloaded) |
| `speak_on_stop` | bool | `true` | Host | Speak final summary when a turn finishes |
| `auto_review_on_stop` | bool | `true` | Host | Show Review Card when a turn finishes (Interactive mode) |
| `ble_device_name` | string | `Marvin-CoreS3` | Host | BLE device name scanned by `marvin-daemon` |

---

## Repository Structure

```text
marvin/
├── LICENSE                    # GNU General Public License v3.0
├── protocol/protocol.json     # Canonical machine-readable BLE, ADPCM & HTTP IPC spec
├── docs/
│   ├── protocol.md            # Human-readable architecture & protocol guide
│   └── images/                # Rendered vibrant face theme contact sheets
├── firmware/                  # ESP-IDF v5.3+ C++ firmware for M5StickS3 & M5Stack CoreS3
│   ├── main/                  # NimBLE GATT, half-duplex audio, power mgr, UI controller
│   ├── main/faces/            # 4 modular vibrant animated face themes
│   └── tools/preview_faces.py # Offline contact-sheet renderer for all 4 themes
├── daemon/                    # Async Python host daemon (BLE + Whisper + Piper + Buddy + IPC)
├── plugin/                    # Antigravity global plugin (hooks, MCP server, skill, rules)
└── scripts/                   # setup_esp_idf.sh, setup_daemon.sh, install_plugin.sh
```

## Running Tests

```bash
# Plugin unit tests (pure stdlib, no virtualenv required)
python3 -m unittest discover -s plugin/tests -v

# Host daemon unit tests
./daemon/.venv/bin/python -m unittest discover -s daemon/tests -v
```

---

## License

This project is licensed under the **GNU General Public License v3.0 (GPL-3.0)** — see the [LICENSE](LICENSE) file for details.
