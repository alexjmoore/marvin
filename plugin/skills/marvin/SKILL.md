---
name: marvin
description: >-
  Use this skill to interact with and configure the user's Marvin M5Stack
  personal desk companion over MCP: push milestone updates, show interactive
  touch/voice review cards, speak concise summaries aloud, switch face
  themes/expressions, check device battery and BLE status, or view and update
  persistent settings (theme, voice, volume, speech rate, brightness, power
  timeouts, auto-rotation, VAD silence, Whisper model, and stop behavior).
---

# Marvin Companion Skill

Marvin is a physical M5Stack (CoreS3 / CoreS3 SE / M5StickS3) desk companion
connected over BLE via the local `marvin-daemon` service. Lifecycle hooks
automatically reflect your state (`thinking`, `working`, `error`,
`review_needed`) on Marvin's face, and the `marvin` MCP server gives you direct
tools for human interaction and live configuration.

## Available MCP Tools

| Tool | When to use |
| :--- | :--- |
| `marvin_notify(title, summary, expression="happy", speak=True)` | Non-blocking milestone update, progress alert, or quick spoken status. Does not pause execution. |
| `marvin_ask_review(title, summary, speak=True, timeout_seconds=180)` | Interactive Review Card on Marvin that blocks until the user taps **Continue**, taps **Dismiss**, or speaks a **voice reply**. Use at genuine decision points or milestone reviews where you want to act immediately on the user's answer. |
| `marvin_set_face(expression=None, theme=None, status=None)` | Manually adjust Marvin's expression (`idle`, `sleepy`, `listening`, `thinking`, `working`, `speaking`, `review_needed`, `happy`, `error`), face theme (`cyber_bot`, `marvin`, `pixel_buddy`, `orb_wave`), or top-bar status caption. |
| `marvin_speak(text)` | Speak a short conversational sentence aloud on Marvin's speaker without changing the card UI. |
| `marvin_get_status()` | Check BLE connection state, battery percentage, current theme/expression, mute state, active conversation, and pending reviews. |
| `marvin_get_settings()` | Inspect all 18 persistent settings plus installed and recommended Piper voice models (falls back to `~/.config/marvin/config.json` when the daemon is offline). |
| `marvin_update_settings(...)` | Persist any subset of settings to `~/.config/marvin/config.json`, hot-reload Whisper/Piper on the daemon, and push hardware settings live over BLE (or save directly to disk if the daemon is offline). |

## Configurable Settings (`~/.config/marvin/config.json`)

| Setting | Type / Range | Default | Effect |
| :--- | :--- | :--- | :--- |
| `mode` | `interactive \| buddy` | `interactive` | Operating mode: `interactive` (full Antigravity voice sessions & Review Cards) vs `buddy` (lively desktop buddy toy reporting multi-conversation status with fast local commands only) |
| `theme` | `cyber_bot \| marvin \| pixel_buddy \| orb_wave` | `cyber_bot` | Animated face theme (persisted in device NVS + config) |
| `volume` | int `0..255` | `152` | Speaker volume (pushed live over BLE & saved in NVS) |
| `muted` | bool | `false` | Mute/unmute device audio output |
| `voice` | string (stem or `.onnx` path) | `en_US-lessac-medium` | Local Piper TTS voice model (hot-reloaded) |
| `tts_enabled` | bool | `true` | Master toggle for host Piper TTS synthesis |
| `voice_cues` | bool | `true` | Rotating characterful spoken prompts/acknowledgments on button clicks ("Hm?", "Yes?", "Go ahead?", "On it.") |
| `speech_rate` | float `0.5..2.0` | `1.0` | Piper TTS speaking speed multiplier (`length_scale = 1 / speech_rate`) |
| `whisper_model` | `tiny.en \| base.en \| small.en \| medium.en \| tiny \| base \| small` | `base.en` | Local `faster-whisper` STT model (hot-reloaded) |
| `brightness` | int `10..255` | `200` | Active display backlight brightness |
| `dim_timeout_s` | int `5..600` | `20` | Idle seconds before dimming display |
| `sleep_timeout_s` | int `0..1800` | `60` | Idle seconds before backlight sleep (`0` = always-on desk mode) |
| `auto_rotate` | bool | `true` | Enable/disable BMI270 IMU 4-way auto-rotation |
| `rotation` | int `0..3` | `1` | Fixed screen rotation when `auto_rotate` is `false` |
| `vad_silence_ms` | int `500..4000` | `1200` | Post-speech silence before VAD ends Tap-to-Talk |
| `speak_on_stop` | bool | `true` | Read concise final summary aloud on `Stop` hook |
| `auto_review_on_stop` | bool | `true` | Show a Review Card automatically on `Stop` hook |
| `ble_device_name` | string | `Marvin-CoreS3` | BLE peripheral name scanned by `marvin-daemon` |

## Voice & Screen UX Guidelines

1. **Write for ears and compact displays**:
   - Keep `title` under ~28 characters (3–6 words) so it fits cleanly on both CoreS3 (320×240) and M5StickS3 (240×135 / 135×240).
   - Keep `summary` to 1–2 crisp sentences (under ~25 words when `speak=True`). Avoid raw file paths, long stack traces, or Markdown syntax in spoken text.
2. **Choose `marvin_ask_review` vs `marvin_notify` deliberately**:
   - Use **`marvin_notify`** for progress milestones ("Tests passed", "Build complete") where no user decision is needed.
   - Use **`marvin_ask_review`** when you have reached a checkpoint requiring approval, direction, or confirmation (e.g., before risky edits/deploys, after completing a feature slice, or when choosing between two approaches).
   - Do not spam `marvin_notify` on every tool call—the lifecycle hooks already animate Marvin automatically while you work.
3. **Use `marvin_get_settings` / `marvin_update_settings` for configuration requests**:
   - When the user asks to change Marvin's `mode` (`interactive` vs `buddy`), theme, voice, speech speed, volume, brightness, sleep timeout ("keep screen awake"), rotation, Whisper model, or stop behavior, call `marvin_update_settings` directly (or `marvin_get_settings` first to list installed Piper voices).
   - **Buddy Mode vs. Interactive Mode**: Switch to Desktop Buddy mode anytime with `marvin_update_settings(mode="buddy")` (or by voice saying *"buddy mode"*); in Buddy mode, Marvin keeps the full-screen animated face visible, announces multi-conversation progress/completions, and answers natural 100% local voice interactions (mood-aware small talk, status & *"repeat that"* / *"another one"* recall, voice timers & Pomodoro, coin flip / dice / magic 8-ball, jokes & pep talks, battery/time/date, volume/theme/brightness controls) without spawning Antigravity conversations. Switch back anytime via `marvin_update_settings(mode="interactive")` or saying *"interactive mode"*.
   - Because `marvin_update_settings` falls back to `~/.config/marvin/config.json` even when `marvin-daemon` is offline, configuration edits always persist cleanly.
4. **Persistent Marvin Voice Sessions (`[Marvin Voice Session]`)**:
   - When a user prompt starts with `[Marvin Voice Session]`, keep the entire multi-turn voice exchange inside the **same** Antigravity conversation:
     - Answer concisely in 1–3 plain spoken sentences (no Markdown or raw file paths).
     - After every reply, call `marvin_ask_review` with a short `title` (3–6 words), `summary` (your concise spoken reply), `speak: true`, and `timeout_seconds: 600` to wait for the user's next voice turn or button tap.
     - On `action == "voice_reply"`, answer `transcript` and call `marvin_ask_review` again.
     - On `action == "continue"`, carry on with the task and call `marvin_ask_review` when ready.
     - Stop cleanly (without calling `marvin_ask_review`) only when `action` is `"dismiss"` or `"timeout"`, or when the user explicitly says goodbye/stop.
5. **Act on `marvin_ask_review` results**:
   - `action == "continue"`: User approved — proceed with the proposed next step.
   - `action == "voice_reply"`: Read `transcript` as the user's direct spoken instruction and follow it immediately.
   - `action == "dismiss"`: User dismissed the card — pause or wrap up cleanly without proceeding with the optional action.
   - `action == "timeout"`: User did not respond in time — fall back to summarizing in the normal chat response.
6. **Fail gracefully if offline**:
   - If a tool reports that `marvin-daemon` is unreachable or BLE is disconnected, continue assisting the user normally in chat without retrying in a loop.
