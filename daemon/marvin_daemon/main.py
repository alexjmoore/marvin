"""Main orchestrator and CLI entrypoint for marvin-daemon."""

from __future__ import annotations

import argparse
import asyncio
import logging
import math
import signal
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .adpcm import decode_packet_to_pcm_bytes, pcm_bytes_to_samples
from .agy_bridge import (
    AgyBridge,
    ConversationServiceClient,
    ConversationServiceError,
    condense_text_for_device,
    extract_transcript_summary,
)
from .ble_client import BleTransport, MarvinBleClient
from .buddy_commands import handle_buddy_command, is_switch_to_buddy_command
from .config import (
    RECOMMENDED_VOICES,
    DaemonConfig,
    list_available_voices,
    save_config,
    validate_settings_patch,
)
from .cues import VoiceCueBank
from .ipc_server import IpcError, IpcServer
from .protocol import (
    DEFAULT_REVIEW_ACTIONS,
    DEVICE_SETTING_KEYS,
    VALID_EXPRESSIONS,
    VALID_THEMES,
    ClearReviewMessage,
    CtrlTxMessage,
    MuteChangedMessage,
    PongMessage,
    ReviewActionMessage,
    ReviewCardMessage,
    SetThemeMessage,
    StateMessage,
    TalkRequestMessage,
    ThemeChangedMessage,
    ToastMessage,
    VoiceCancelMessage,
    VoiceEndMessage,
    VoiceStartMessage,
    WakeMessage,
    make_set_settings,
)
from .speech import SpeechEngine
from .state import DaemonState, DeskTimer, ReviewCard

logger = logging.getLogger(__name__)

MAX_REVIEW_TIMEOUT_S = 900.0

_MARVIN_TOOL_SUBSTRINGS: tuple[str, ...] = (
    "marvin_ask_review",
    "marvin_notify",
    "marvin_speak",
    "marvin_set_face",
    "marvin_get_status",
    "marvin_get_settings",
    "marvin_update_settings",
)


def _is_marvin_tool(tool_name: str) -> bool:
    low = (tool_name or "").strip().lower()
    if not low:
        return False
    if low.startswith("marvin_"):
        return True
    return any(tok in low for tok in _MARVIN_TOOL_SUBSTRINGS)


def _friendly_tool_status(tool_name: str) -> str:
    low = (tool_name or "").strip().lower()
    if not low:
        return "Working..."
    if any(k in low for k in ("command", "bash", "shell", "terminal", "exec")):
        return "Running shell"
    if any(k in low for k in ("edit", "write", "replace", "sed", "patch")):
        return "Editing code"
    if any(k in low for k in ("grep", "find", "search", "glob")):
        return "Searching"
    if any(k in low for k in ("browser", "url", "web", "page")):
        return "Browsing"
    if any(k in low for k in ("read", "view", "list", "dir", "resource")):
        return "Reading files"
    return f"Running {tool_name}"


def _first_sentence(text: str, max_chars: int = 110) -> str:
    cleaned = condense_text_for_device(text, max_chars=max_chars * 2)
    if not cleaned:
        return ""
    for sep in (". ", "! ", "? "):
        idx = cleaned.find(sep)
        if 0 < idx <= max_chars:
            return cleaned[: idx + 1].strip()
    return condense_text_for_device(cleaned, max_chars=max_chars)


def build_voice_session_prompt(user_prompt: str) -> str:
    """Wrap the initial Desktop App voice prompt so subsequent turns stay in ONE conversation."""
    return (
        "[Marvin Voice Session] You are talking to the user via their Marvin desk device.\n"
        "Reply concisely (1-3 plain spoken sentences, no markdown/raw paths).\n"
        "After EVERY reply, call the MCP tool `marvin_ask_review` with `title` (3-6 words), "
        "`summary` (your concise spoken reply), `speak: true`, and `timeout_seconds: 600` to "
        "wait for the user's next voice message or button tap in THIS SAME conversation.\n"
        "- If `marvin_ask_review` returns `action: \"voice_reply\"`, answer `transcript` and "
        "call `marvin_ask_review` again to keep the conversation going.\n"
        "- If it returns `action: \"continue\"`, carry on with the task and call "
        "`marvin_ask_review` when ready.\n"
        "- Stop cleanly (without calling `marvin_ask_review`) only if `action` is `\"dismiss\"` "
        "or `\"timeout\"`, or if the user explicitly says goodbye/stop.\n\n"
        f"User said: {user_prompt}"
    )


@dataclass
class _ActiveVoiceStream:
    stream_id: str
    sample_rate: int
    conversation_id: str
    started_at: float = field(default_factory=time.time)
    packet_count: int = 0
    pcm_chunks: list[bytes] = field(default_factory=list)


class MarvinDaemon:
    """Coordinates BLE device I/O, local Whisper/Piper speech, Antigravity CLI, and HTTP IPC."""

    def __init__(
        self,
        config: DaemonConfig,
        *,
        transport: BleTransport | None = None,
        speech: SpeechEngine | None = None,
        agy_bridge: AgyBridge | None = None,
        cues: VoiceCueBank | None = None,
        prefer_aiohttp: bool = True,
        warm_cues_on_start: bool | None = None,
        theme_cue_debounce_s: float = 0.35,
        desktop_poll_interval_s: float = 1.5,
        desktop_poll_timeout_s: float = 180.0,
        desktop_stop_grace_s: float = 1.0,
        buddy_relax_delay_s: float = 8.0,
        buddy_start_debounce_s: float = 8.0,
        buddy_error_debounce_s: float = 10.0,
        brain_dir: Path | None = None,
    ) -> None:
        self.config = config
        self.state = DaemonState(
            default_theme=config.default_theme,
            default_workspace=config.default_workspace,
            mock_ble=config.mock_ble,
            mode=config.mode,
        )
        self.state.muted = bool(config.muted)
        if config.ls_address and config.csrf_token:
            self.state.set_desktop_bridge(
                config.ls_address, config.csrf_token, config.project_id
            )
        self.speech = speech if speech is not None else SpeechEngine(config)
        self.agy = agy_bridge if agy_bridge is not None else AgyBridge(config)
        self.cues = cues if cues is not None else VoiceCueBank()
        self._warm_cues_on_start = (
            (not config.mock_ble) if warm_cues_on_start is None else bool(warm_cues_on_start)
        )
        self._theme_cue_debounce_s = max(0.0, float(theme_cue_debounce_s))
        self._desktop_poll_interval_s = max(0.01, float(desktop_poll_interval_s))
        self._desktop_poll_timeout_s = max(0.1, float(desktop_poll_timeout_s))
        self._desktop_stop_grace_s = max(0.0, float(desktop_stop_grace_s))
        self._buddy_relax_delay_s = max(0.0, float(buddy_relax_delay_s))
        self._buddy_start_debounce_s = max(0.0, float(buddy_start_debounce_s))
        self._buddy_error_debounce_s = max(0.0, float(buddy_error_debounce_s))
        self._brain_dir = (
            Path(brain_dir).expanduser()
            if brain_dir is not None
            else (Path.home() / ".gemini" / "antigravity" / "brain")
        )
        self.ble = MarvinBleClient(
            config,
            transport=transport,
            on_ctrl_tx=self._on_ctrl_tx,
            on_audio_up=self._on_audio_up,
            on_status=self._on_status,
            on_connection_change=self._on_connection_change,
        )
        self.ipc = IpcServer(
            self,
            host=config.host,
            port=config.port,
            prefer_aiohttp=prefer_aiohttp,
        )

        self._voice_stream: _ActiveVoiceStream | None = None
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._speak_lock = asyncio.Lock()
        self._theme_cue_task: asyncio.Task[Any] | None = None
        self._buddy_relax_task: asyncio.Task[Any] | None = None
        self._last_buddy_start_cue_ts: float = 0.0
        self._last_buddy_error_cue_ts: float = 0.0

    def _spawn(self, coro: Any, *, name: str) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro, name=name)
        self._bg_tasks.add(task)

        def _done(t: asyncio.Task[Any]) -> None:
            self._bg_tasks.discard(t)
            if t.cancelled():
                return
            exc = t.exception()
            if exc is not None:
                logger.exception("Background task %s failed", name, exc_info=exc)

        task.add_done_callback(_done)
        return task

    async def start(self) -> None:
        await self.ipc.start()
        await self.ble.start()
        if self._warm_cues_on_start and self.config.tts_enabled and self.config.voice_cues:
            self._spawn(self._warm_voice_cues(), name="marvin-warm-cues")
        logger.info(
            "marvin-daemon ready (ipc=%s, mock_ble=%s, tts=%s, cues=%s, whisper=%s)",
            self.ipc.base_url,
            self.config.mock_ble,
            self.config.tts_enabled,
            self.config.voice_cues,
            self.config.whisper_model,
        )

    async def _warm_voice_cues(self) -> None:
        if not self.config.tts_enabled or not self.config.voice_cues:
            return
        await self.cues.warm_up(
            self.speech, adpcm_bytes=self.ble.max_audio_payload_bytes
        )

    async def _play_voice_cue(
        self,
        category: str,
        *,
        auto_record: bool = False,
        conversation_id: str = "",
        keep_expression: bool = False,
    ) -> bool:
        """Play a snappy pre-cached rotating voice cue over BLE AUDIO_DOWN."""
        if not self.config.voice_cues or not self.config.tts_enabled or self.state.muted:
            return False
        if not self.ble.is_connected:
            return False

        adpcm_bytes = self.ble.max_audio_payload_bytes
        phrase, packets = await self.cues.get_next_cue(
            category, self.speech, adpcm_bytes=adpcm_bytes
        )
        if not packets:
            return False

        logger.info(
            "Playing voice cue [%s]: %r (%d pkts, auto_record=%s)",
            category,
            phrase,
            len(packets),
            auto_record,
        )
        async with self._speak_lock:
            if self.state.muted or not self.ble.is_connected:
                return False
            prev_expr = self.state.expression
            prev_status = self.state.status_text
            if not keep_expression and not auto_record:
                await self._push_state(expression="speaking", status=phrase or "Speaking...")
            try:
                return await self.ble.stream_adpcm_packets(
                    packets,
                    sample_rate=self.config.sample_rate,
                    samples_per_packet=adpcm_bytes * 2,
                    auto_record=auto_record,
                    conversation_id=conversation_id,
                )
            finally:
                if not keep_expression and not auto_record and self.state.expression == "speaking":
                    restore_expr = (
                        "review_needed"
                        if self.state.pending_reviews
                        else (prev_expr if prev_expr != "speaking" else "idle")
                    )
                    await self._push_state(expression=restore_expr, status=prev_status)

    async def stop(self) -> None:
        logger.info("Shutting down marvin-daemon...")
        self.cancel_desk_timer()
        self.state.cancel_all_reviews(action="timeout")

        for task in list(self._bg_tasks):
            task.cancel()
        if self._bg_tasks:
            await asyncio.gather(*list(self._bg_tasks), return_exceptions=True)
            self._bg_tasks.clear()

        await self.ble.stop()
        await self.ipc.stop()
        logger.info("marvin-daemon stopped cleanly.")

    # ------------------------------------------------------------------
    # Outbound helpers (BLE face, toast, TTS)
    # ------------------------------------------------------------------

    async def _send_toast(self, text: str) -> None:
        clean = condense_text_for_device(text, max_chars=160)
        if clean:
            await self.ble.send_ctrl(ToastMessage(text=clean))

    async def _play_buddy_quip(
        self, category: str, *, fallback: str, send_toast: bool = False
    ) -> str:
        """Speak a rotating Buddy cue (using RAM cache when cues enabled, else TTS fallback)."""
        phrase = self.cues.next_phrase(category) or fallback
        self.state.last_spoken_text = phrase
        if send_toast:
            await self._send_toast(phrase)
        if not self.config.tts_enabled or self.state.muted or not self.ble.is_connected:
            return phrase
        adpcm_bytes = self.ble.max_audio_payload_bytes
        if self.config.voice_cues:
            packets = await self.cues.get_phrase_packets(
                phrase, self.speech, adpcm_bytes=adpcm_bytes
            )
            if packets:
                async with self._speak_lock:
                    if not self.state.muted and self.ble.is_connected:
                        await self.ble.stream_adpcm_packets(
                            packets,
                            sample_rate=self.config.sample_rate,
                            samples_per_packet=adpcm_bytes * 2,
                        )
                return phrase
        await self._speak_text(phrase)
        return phrase

    def cancel_desk_timer(self) -> DeskTimer | None:
        """Cancel any active local Buddy desk timer."""
        timer = self.state.active_timer
        self.state.active_timer = None
        if timer is not None and timer.task is not None and not timer.task.done():
            timer.task.cancel()
        return timer

    def start_desk_timer(self, duration_s: float, label: str) -> DeskTimer:
        """Start a single cancellable asyncio desk timer that chimes when complete."""
        self.cancel_desk_timer()
        dur = max(0.05, float(duration_s))
        ends_at = time.monotonic() + dur

        async def _timer_wait() -> None:
            await asyncio.sleep(dur)
            cur = self.state.active_timer
            if cur is not None and cur.ends_at_monotonic == ends_at:
                self.state.active_timer = None
            msg = f"Time's up! Your {label} timer is finished."
            await self._push_state(expression="happy", status="Timer done!")
            await self._send_toast("Timer done!")
            await self._speak_text(msg)
            self._schedule_buddy_relax(self._buddy_relax_delay_s)

        task = self._spawn(_timer_wait(), name=f"marvin-timer-{label}")
        timer = DeskTimer(
            label=label, duration_s=dur, ends_at_monotonic=ends_at, task=task
        )
        self.state.active_timer = timer
        return timer

    def _cancel_buddy_relax(self) -> None:
        if self._buddy_relax_task is not None and not self._buddy_relax_task.done():
            self._buddy_relax_task.cancel()
        self._buddy_relax_task = None

    def _schedule_buddy_relax(self, delay_s: float) -> None:
        self._cancel_buddy_relax()

        async def _relax() -> None:
            if delay_s > 0:
                await asyncio.sleep(delay_s)
            if self.config.mode != "buddy" or self._voice_stream is not None:
                return
            running = self.state.running_conversations()
            if running:
                task_lbl = (
                    f"{len(running)} active"
                    if len(running) > 1
                    else (running[0].workspace_name or "Working")
                )
                status_lbl = running[0].last_tool or "Working..."
                await self._push_state(expression="working", status=status_lbl, task=task_lbl)
            else:
                await self._push_state(expression="idle", status="Ready", task="")

        self._buddy_relax_task = self._spawn(_relax(), name="marvin-buddy-relax")

    async def _push_state(
        self,
        *,
        expression: str | None = None,
        status: str | None = None,
        task: str | None = None,
    ) -> None:
        self.state.set_face(expression=expression, status=status, task=task)
        await self.ble.send_ctrl(
            StateMessage(
                expression=self.state.expression,
                status=self.state.status_text,
                task=self.state.task,
            )
        )

    async def _speak_text(self, text: str) -> bool:
        clean = condense_text_for_device(text, max_chars=360)
        if not clean:
            return False
        self.state.last_spoken_text = clean
        if not self.config.tts_enabled or self.state.muted:
            return False

        async with self._speak_lock:
            if self.state.muted or not self.ble.is_connected:
                return False
            pcm_bytes = await self.speech.synthesize(clean)
            if not pcm_bytes:
                return False
            prev_expr = self.state.expression
            prev_status = self.state.status_text
            await self._push_state(expression="speaking", status="Speaking...")
            try:
                ok = await self.ble.stream_pcm_audio(
                    pcm_bytes, sample_rate=self.config.sample_rate
                )
            finally:
                # Only restore if we are still in speaking state (don't clobber listening/review)
                if self.state.expression == "speaking":
                    restore_expr = (
                        "review_needed"
                        if self.state.pending_reviews
                        else (prev_expr if prev_expr != "speaking" else "idle")
                    )
                    await self._push_state(expression=restore_expr, status=prev_status)
            return ok

    # ------------------------------------------------------------------
    # HTTP IPC handlers (DaemonIpcHandler)
    # ------------------------------------------------------------------

    def get_health(self) -> dict[str, Any]:
        return self.state.to_health_dict()

    def get_status(self) -> dict[str, Any]:
        return self.state.to_status_dict()

    def enqueue_hook_event(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Accept an Antigravity lifecycle hook event immediately (<50ms) and process async."""
        self._spawn(self._process_hook_event(payload), name="marvin-hook-event")
        return {"ok": True}

    async def _process_hook_event(self, payload: dict[str, Any]) -> None:
        hook_event = str(
            payload.get("hook_event") or payload.get("hookEventName") or ""
        ).strip()
        conv_id = str(
            payload.get("conversation_id") or payload.get("conversationId") or ""
        ).strip()
        workspace = str(payload.get("workspace") or "").strip() or None
        tool_name = str(payload.get("tool_name") or payload.get("toolName") or "").strip()
        error_text = str(payload.get("error") or "").strip()
        last_user_input = str(
            payload.get("last_user_input") or payload.get("lastUserInput") or ""
        ).strip()
        transcript_path = str(
            payload.get("transcript_path") or payload.get("transcriptPath") or ""
        ).strip()
        summary = str(payload.get("summary") or "").strip()

        # Register Desktop App ConversationService bridge strictly in memory (never from CLI hooks)
        ls_address = str(payload.get("ls_address") or payload.get("lsAddress") or "").strip()
        csrf_token = str(payload.get("csrf_token") or payload.get("csrfToken") or "").strip()
        project_id = str(payload.get("project_id") or payload.get("projectId") or "").strip()
        client_surface = str(
            payload.get("client_surface") or payload.get("clientSurface") or "desktop"
        ).strip().lower()
        if ls_address and csrf_token and client_surface != "cli":
            was_connected = self.state.desktop_bridge.connected
            prev_addr = self.state.desktop_bridge.ls_address
            self.state.set_desktop_bridge(ls_address, csrf_token, project_id or None)
            if not was_connected or prev_addr != ls_address:
                logger.info(
                    "Registered Antigravity Desktop bridge in memory (ls=%s, project=%s)",
                    ls_address,
                    self.state.desktop_bridge.project_id or "<default>",
                )

        if conv_id or workspace:
            self.state.set_active_conversation(
                conv_id or None,
                workspace=workspace,
                summary=condense_text_for_device(last_user_input, 80) if last_user_input else None,
            )

        # Always keep the multi-conversation status tracker up to date across all modes
        tracked_cid = conv_id or (self.state.active_conversation_id or "_default")
        if hook_event == "SessionStart":
            self.state.update_conversation_status(tracked_cid, workspace=workspace, status="idle")
        elif hook_event == "PreInvocation":
            self.state.update_conversation_status(
                tracked_cid, workspace=workspace, status="thinking"
            )
        elif hook_event == "PreToolUse" and not _is_marvin_tool(tool_name):
            self.state.update_conversation_status(
                tracked_cid,
                workspace=workspace,
                status="working",
                last_tool=_friendly_tool_status(tool_name),
            )
        elif hook_event == "PostToolUse" and not _is_marvin_tool(tool_name):
            self.state.update_conversation_status(
                tracked_cid,
                workspace=workspace,
                status="error" if error_text else "thinking",
            )
        elif hook_event == "Stop":
            self.state.update_conversation_status(
                tracked_cid,
                workspace=workspace,
                status="error" if error_text else "done",
                last_summary=summary or None,
            )

        if self.config.mode == "buddy":
            await self._process_buddy_hook_event(
                hook_event=hook_event,
                conv_id=tracked_cid,
                workspace=workspace,
                tool_name=tool_name,
                error_text=error_text,
                transcript_path=transcript_path,
                summary=summary,
            )
            return

        if hook_event == "SessionStart":
            await self._push_state(expression="idle", status="Ready", task="")
            return

        if hook_event == "PreInvocation":
            task_label = condense_text_for_device(last_user_input, 48) if last_user_input else None
            await self._push_state(
                expression="thinking",
                status="Thinking...",
                task=task_label,
            )
            return

        if hook_event == "PreToolUse":
            if _is_marvin_tool(tool_name):
                logger.debug("Ignoring PreToolUse for Marvin tool %r", tool_name)
                return
            status = f"Running {tool_name}" if tool_name else "Working..."
            await self._push_state(expression="working", status=status)
            return

        if hook_event == "PostToolUse":
            if _is_marvin_tool(tool_name):
                logger.debug("Ignoring PostToolUse for Marvin tool %r", tool_name)
                return
            if error_text:
                await self._push_state(
                    expression="error",
                    status=condense_text_for_device(error_text, 64),
                )
            else:
                await self._push_state(expression="thinking", status="Thinking...")
            return

        if hook_event == "Stop":
            if conv_id:
                self.state.mark_stop_hook_seen(conv_id)
                if self.state.was_review_recently_ended(conv_id):
                    logger.info(
                        "Skipping Stop review/TTS for %s (already ended via marvin_ask_review)",
                        conv_id,
                    )
                    if not self.state.pending_reviews:
                        await self._push_state(expression="idle", status="Ready")
                    return
            if not summary and transcript_path:
                summary = await asyncio.to_thread(
                    extract_transcript_summary, transcript_path, 220
                )
            is_error_stop = bool(error_text)
            if is_error_stop and not summary:
                summary = f"Turn ended with error: {error_text}"
            summary = condense_text_for_device(
                summary or "Turn finished. Ready for your review.", 220
            )
            await self._deliver_turn_completion(
                summary=summary,
                conversation_id=conv_id or (self.state.active_conversation_id or ""),
                is_error=is_error_stop,
            )
            return

        logger.debug("Ignoring unknown hook_event=%r", hook_event)

    async def _process_buddy_hook_event(
        self,
        *,
        hook_event: str,
        conv_id: str,
        workspace: str | None,
        tool_name: str,
        error_text: str,
        transcript_path: str,
        summary: str,
    ) -> None:
        """Lively Desktop Buddy toy hook handler: full-screen face + vocal status, zero Review Cards."""
        conv_entry = self.state.conversations.get(conv_id)
        ws_name = (
            (conv_entry.workspace_name if conv_entry else "")
            or (Path(workspace).name if workspace else "")
            or "workspace"
        )
        running = self.state.running_conversations()

        if hook_event == "SessionStart":
            self._cancel_buddy_relax()
            await self._push_state(expression="happy", status="New task!", task=ws_name)
            await self._send_toast(f"New task: {ws_name}")
            now = time.monotonic()
            if (
                self.config.voice_cues
                and (now - self._last_buddy_start_cue_ts) >= self._buddy_start_debounce_s
            ):
                self._last_buddy_start_cue_ts = now
                self._spawn(
                    self._play_voice_cue("buddy_start", keep_expression=True),
                    name="marvin-buddy-start-cue",
                )
            self._schedule_buddy_relax(min(2.5, self._buddy_relax_delay_s))
            return

        if hook_event == "PreInvocation":
            self._cancel_buddy_relax()
            task_lbl = f"{len(running)} tasks" if len(running) > 1 else ws_name
            await self._push_state(expression="thinking", status="Thinking...", task=task_lbl)
            return

        if hook_event == "PreToolUse":
            if _is_marvin_tool(tool_name):
                return
            self._cancel_buddy_relax()
            friendly = _friendly_tool_status(tool_name)
            task_lbl = f"{len(running)} active" if len(running) > 1 else ws_name
            await self._push_state(expression="working", status=friendly, task=task_lbl)
            return

        if hook_event == "PostToolUse":
            if _is_marvin_tool(tool_name):
                return
            if error_text:
                await self._push_state(
                    expression="error",
                    status=condense_text_for_device(error_text, 48),
                    task=ws_name,
                )
                await self._send_toast(f"Snag in {ws_name}")
                now = time.monotonic()
                if (
                    self.config.voice_cues
                    and (now - self._last_buddy_error_cue_ts) >= self._buddy_error_debounce_s
                ):
                    self._last_buddy_error_cue_ts = now
                    self._spawn(
                        self._play_voice_cue("buddy_error", keep_expression=True),
                        name="marvin-buddy-error-cue",
                    )
            else:
                task_lbl = f"{len(running)} active" if len(running) > 1 else ws_name
                await self._push_state(expression="thinking", status="Thinking...", task=task_lbl)
            return

        if hook_event == "Stop":
            if conv_id:
                self.state.mark_stop_hook_seen(conv_id)
            if not summary and transcript_path:
                summary = await asyncio.to_thread(
                    extract_transcript_summary, transcript_path, 160
                )
            if summary:
                self.state.update_conversation_status(conv_id, last_summary=summary)

            is_error_stop = bool(error_text)
            expr = "error" if is_error_stop else "happy"
            status_lbl = f"Snag: {ws_name}" if is_error_stop else f"Done: {ws_name}"
            toast_text = (
                f"Done: {ws_name} — {_first_sentence(summary, 90)}"
                if summary and not is_error_stop
                else status_lbl
            )
            await self._push_state(expression=expr, status=status_lbl, task=ws_name)
            await self._send_toast(toast_text)

            if self.config.speak_on_stop and self.config.tts_enabled and not self.state.muted:
                if is_error_stop:
                    self._spawn(
                        self._play_voice_cue("buddy_error", keep_expression=True),
                        name="marvin-buddy-stop-err",
                    )
                elif summary:
                    short_sum = _first_sentence(summary, 110)
                    spoken = condense_text_for_device(
                        f"Finished in {ws_name}. {short_sum}", max_chars=140
                    )
                    self._spawn(self._speak_text(spoken), name="marvin-buddy-stop-tts")
                else:
                    self._spawn(
                        self._play_voice_cue("buddy_done", keep_expression=True),
                        name="marvin-buddy-stop-done",
                    )

            # If other conversations are still running, celebrate briefly then return to working;
            # otherwise relax gently back to idle after ~8s.
            relax_s = (
                min(2.5, self._buddy_relax_delay_s)
                if running
                else self._buddy_relax_delay_s
            )
            self._schedule_buddy_relax(relax_s)
            return

    async def _deliver_turn_completion(
        self,
        *,
        summary: str,
        conversation_id: str,
        is_error: bool = False,
    ) -> None:
        title = "Turn Error" if is_error else "Ready for Review"
        should_speak = bool(
            self.config.speak_on_stop
            and self.config.tts_enabled
            and not self.state.muted
        )
        if self.config.auto_review_on_stop:
            card = self.state.create_review(
                title=title,
                summary=summary,
                conversation_id=conversation_id,
                actions=list(DEFAULT_REVIEW_ACTIONS),
                speak=should_speak,
                blocking=False,
            )
            await self._push_state(
                expression="error" if is_error else "review_needed",
                status=title,
            )
            await self.ble.send_ctrl(
                ReviewCardMessage(
                    id=card.id,
                    conversation_id=card.conversation_id,
                    title=card.title,
                    summary=card.summary,
                    actions=card.actions,
                    speak=card.speak,
                )
            )
            if should_speak:
                self._spawn(self._speak_text(summary), name=f"marvin-tts-{card.id}")
        else:
            await self._push_state(
                expression="error" if is_error else "happy",
                status="Turn Error" if is_error else "Done",
            )
            await self.ble.send_ctrl(ToastMessage(text=summary))
            if should_speak:
                self._spawn(self._speak_text(summary), name="marvin-stop-tts")

    async def handle_notify(self, payload: dict[str, Any]) -> dict[str, Any]:
        title = str(payload.get("title") or "").strip()
        summary = str(payload.get("summary") or "").strip()
        expression = str(payload.get("expression") or "happy").strip()
        speak = bool(payload.get("speak", False))
        conv_id = str(payload.get("conversation_id") or "").strip()

        if expression not in VALID_EXPRESSIONS:
            raise IpcError(400, f"Invalid expression: {expression!r}")
        if conv_id:
            self.state.set_active_conversation(conv_id)

        status_text = condense_text_for_device(title or summary or "Notice", 64)
        await self._push_state(expression=expression, status=status_text)

        toast_text = condense_text_for_device(
            f"{title}: {summary}" if (title and summary) else (title or summary),
            160,
        )
        if toast_text:
            await self.ble.send_ctrl(ToastMessage(text=toast_text))

        will_speak = bool(speak and toast_text and self.config.tts_enabled and not self.state.muted)
        if will_speak:
            self._spawn(
                self._speak_text(summary or title),
                name="marvin-notify-tts",
            )

        return {"ok": True, "expression": expression, "spoken": will_speak}

    async def handle_review(self, payload: dict[str, Any]) -> dict[str, Any]:
        title = str(payload.get("title") or "Review Needed").strip()
        summary = condense_text_for_device(str(payload.get("summary") or "").strip(), 240)
        conv_id = str(
            payload.get("conversation_id") or self.state.active_conversation_id or ""
        ).strip()
        speak = bool(payload.get("speak", True))
        wait = bool(payload.get("wait", True))
        raw_timeout = payload.get("timeout_s", payload.get("timeout_seconds"))
        timeout_s = (
            float(raw_timeout)
            if raw_timeout is not None
            else float(self.config.default_review_timeout_s)
        )
        if timeout_s <= 0:
            timeout_s = float(self.config.default_review_timeout_s)
        elif timeout_s > MAX_REVIEW_TIMEOUT_S:
            timeout_s = MAX_REVIEW_TIMEOUT_S

        if conv_id:
            self.state.set_active_conversation(conv_id)
            if wait:
                self.state.mark_review_used(conv_id)
                self.state.clear_review_ended(conv_id)

        card = self.state.create_review(
            title=condense_text_for_device(title, 64),
            summary=summary or "Waiting for your input.",
            conversation_id=conv_id,
            actions=list(DEFAULT_REVIEW_ACTIONS),
            speak=speak,
            blocking=wait,
        )
        await self._push_state(expression="review_needed", status=card.title)
        await self.ble.send_ctrl(
            ReviewCardMessage(
                id=card.id,
                conversation_id=card.conversation_id,
                title=card.title,
                summary=card.summary,
                actions=card.actions,
                speak=card.speak,
            )
        )
        if speak and self.config.tts_enabled and not self.state.muted:
            spoken_line = f"{card.title}. {card.summary}" if card.summary else card.title
            self._spawn(self._speak_text(spoken_line), name=f"marvin-review-tts-{card.id}")

        if not wait:
            return {
                "ok": True,
                "review_id": card.id,
                "action": "queued",
                "transcript": "",
            }

        assert card.future is not None
        try:
            result = await asyncio.wait_for(card.future, timeout=timeout_s)
            if conv_id:
                if result.action in ("dismiss", "timeout"):
                    self.state.mark_review_ended(conv_id)
                else:
                    self.state.clear_review_ended(conv_id)
            return result.to_dict()
        except asyncio.TimeoutError:
            self.state.resolve_review(card.id, action="timeout", transcript="")
            if conv_id:
                self.state.mark_review_ended(conv_id)
            await self.ble.send_ctrl(ClearReviewMessage(id=card.id))
            if not self.state.pending_reviews:
                await self._push_state(expression="idle", status="Ready")
            return {
                "ok": True,
                "review_id": card.id,
                "action": "timeout",
                "transcript": "",
            }

    async def handle_face(self, payload: dict[str, Any]) -> dict[str, Any]:
        expression = payload.get("expression")
        theme = payload.get("theme")
        status = payload.get("status")

        if expression is not None:
            expression = str(expression).strip()
            if expression not in VALID_EXPRESSIONS:
                raise IpcError(400, f"Invalid expression: {expression!r}")
        if theme is not None:
            theme = str(theme).strip()
            if theme not in VALID_THEMES:
                raise IpcError(400, f"Invalid theme: {theme!r}")
        if status is not None:
            status = str(status)

        self.state.set_face(expression=expression, theme=theme, status=status)

        if theme is not None:
            await self.ble.send_ctrl(SetThemeMessage(theme=theme))
        if expression is not None or status is not None:
            await self.ble.send_ctrl(
                StateMessage(
                    expression=self.state.expression,
                    status=self.state.status_text,
                    task=self.state.task,
                )
            )

        return {
            "ok": True,
            "expression": self.state.expression,
            "theme": self.state.theme,
            "status": self.state.status_text,
        }

    async def handle_speak(self, payload: dict[str, Any]) -> dict[str, Any]:
        text = str(payload.get("text") or "").strip()
        if not text:
            raise IpcError(400, "Missing required 'text' field")

        if self.state.muted or not self.config.tts_enabled:
            return {"ok": True, "queued": False, "muted": self.state.muted}

        self._spawn(self._speak_text(text), name="marvin-api-speak")
        return {"ok": True, "queued": True, "muted": False}

    def handle_get_settings(self) -> dict[str, Any]:
        return {
            "ok": True,
            "settings": self.config.to_settings_dict(),
            "installed_voices": list_available_voices(self.config.piper_voices_dir),
            "recommended_voices": list(RECOMMENDED_VOICES),
            "config_path": str(self.config.config_path),
            "ble_connected": self.ble.is_connected,
        }

    def _persist_config_safe(self) -> None:
        try:
            save_config(self.config)
        except OSError as exc:
            logger.warning("Failed to persist Marvin config to %s: %s", self.config.config_path, exc)

    async def handle_update_settings(
        self, payload: dict[str, Any], *, announce_mode: bool = True
    ) -> dict[str, Any]:
        try:
            validated = validate_settings_patch(payload)
        except ValueError as exc:
            raise IpcError(400, str(exc)) from exc

        prev_mode = self.config.mode
        updated = self.config.apply_settings_patch(validated)

        if "theme" in validated:
            self.state.theme = str(validated["theme"])
        if "mode" in validated:
            self.state.mode = str(validated["mode"])
        if "muted" in validated:
            self.state.muted = bool(validated["muted"])
            if self.state.muted:
                await self.ble.cancel_audio_stream()
        if "tts_enabled" in validated and not validated["tts_enabled"]:
            await self.ble.cancel_audio_stream()

        if "voice" in validated:
            self.speech.reload_voice()
        if "whisper_model" in validated:
            self.speech.reload_whisper()
        if "voice" in validated or "speech_rate" in validated:
            self.cues.invalidate()
            if self._warm_cues_on_start and self.config.tts_enabled and self.config.voice_cues:
                self._spawn(self._warm_voice_cues(), name="marvin-rewarm-cues")

        if updated:
            await asyncio.to_thread(save_config, self.config)

        device_patch = {k: validated[k] for k in DEVICE_SETTING_KEYS if k in validated}
        pushed_to_device = False
        if device_patch and self.ble.is_connected:
            pushed_to_device = await self.ble.send_ctrl(make_set_settings(**device_patch))

        if announce_mode and "mode" in validated and validated["mode"] != prev_mode:
            mode_label = "Buddy mode" if self.config.mode == "buddy" else "Interactive mode"
            await self._push_state(expression="happy", status=mode_label)
            await self._send_toast(mode_label)
            if self.config.tts_enabled and self.config.voice_cues and not self.state.muted:
                self._spawn(
                    self._speak_text(f"{mode_label} active."),
                    name="marvin-mode-announce",
                )

        return {
            "ok": True,
            "updated": updated,
            "settings": self.config.to_settings_dict(),
            "pushed_to_device": pushed_to_device,
        }

    # ------------------------------------------------------------------
    # Inbound BLE callbacks (CoreS3 -> PC)
    # ------------------------------------------------------------------

    async def _on_connection_change(self, connected: bool, mtu: int) -> None:
        self.state.ble_connected = connected
        self.state.device.mtu = mtu
        if connected:
            # Sync all persisted device settings + current state on connect/reconnect
            await self.ble.send_ctrl(
                make_set_settings(**self.config.to_device_settings_dict())
            )
            await self.ble.send_ctrl(
                StateMessage(
                    expression=self.state.expression,
                    status=self.state.status_text,
                    task=self.state.task,
                )
            )
            if self.state.pending_reviews:
                latest = self.state.pending_reviews[-1]
                await self.ble.send_ctrl(
                    ReviewCardMessage(
                        id=latest.id,
                        conversation_id=latest.conversation_id,
                        title=latest.title,
                        summary=latest.summary,
                        actions=latest.actions,
                        speak=False,
                    )
                )

    async def _on_status(self, payload: dict[str, Any]) -> None:
        self.state.update_device_telemetry(payload)

    async def _on_audio_up(self, packet: bytes) -> None:
        stream = self._voice_stream
        if stream is None:
            return
        try:
            _seq, pcm_bytes = decode_packet_to_pcm_bytes(packet)
            stream.packet_count += 1
            stream.pcm_chunks.append(pcm_bytes)
        except ValueError as exc:
            logger.debug("Dropped malformed AUDIO_UP packet: %s", exc)

    async def _on_ctrl_tx(self, msg: CtrlTxMessage) -> None:
        if isinstance(msg, TalkRequestMessage):
            target_conv = msg.conversation_id or (self.state.active_conversation_id or "")
            logger.info("CTRL_TX talk_request (conv=%s)", target_conv or "<none>")
            await self.ble.cancel_audio_stream()
            await self._push_state(expression="listening", status="Listening...")
            if self.config.voice_cues and self.config.tts_enabled and not self.state.muted:
                self._spawn(
                    self._play_voice_cue(
                        "listen_prompt",
                        auto_record=True,
                        conversation_id=target_conv,
                        keep_expression=True,
                    ),
                    name="marvin-cue-listen-prompt",
                )
            return

        if isinstance(msg, VoiceStartMessage):
            logger.info(
                "CTRL_TX voice_start (stream=%s, sr=%d, conv=%s)",
                msg.stream_id,
                msg.sample_rate,
                msg.conversation_id or self.state.active_conversation_id or "<none>",
            )
            # Half-duplex protection: immediately stop outbound TTS if user begins speaking
            await self.ble.cancel_audio_stream()
            self._voice_stream = _ActiveVoiceStream(
                stream_id=msg.stream_id,
                sample_rate=msg.sample_rate or self.config.sample_rate,
                conversation_id=msg.conversation_id or (self.state.active_conversation_id or ""),
            )
            await self._push_state(expression="listening", status="Listening...")
            return

        if isinstance(msg, VoiceCancelMessage):
            logger.info("CTRL_TX voice_cancel (stream=%s)", msg.stream_id)
            if self._voice_stream is not None and (
                not msg.stream_id or self._voice_stream.stream_id == msg.stream_id
            ):
                self._voice_stream = None
            restore_expr = "review_needed" if self.state.pending_reviews else "idle"
            await self._push_state(expression=restore_expr, status="Ready")
            return

        if isinstance(msg, VoiceEndMessage):
            logger.info("CTRL_TX voice_end (stream=%s, reason=%s)", msg.stream_id, msg.reason)
            stream = self._voice_stream
            self._voice_stream = None
            if stream is None:
                return
            self._spawn(
                self._handle_voice_end(stream, msg.reason),
                name=f"marvin-voice-{stream.stream_id}",
            )
            return

        if isinstance(msg, ReviewActionMessage):
            logger.info(
                "CTRL_TX review_action (id=%s, action=%s, conv=%s)",
                msg.id,
                msg.action,
                msg.conversation_id or "<none>",
            )
            await self._handle_review_action(msg)
            return

        if isinstance(msg, ThemeChangedMessage):
            logger.info("CTRL_TX theme_changed (theme=%s)", msg.theme)
            if msg.theme in VALID_THEMES:
                self.state.theme = msg.theme
                self.config.default_theme = msg.theme
                await asyncio.to_thread(self._persist_config_safe)
                self._schedule_theme_cue(msg.theme)
            return

        if isinstance(msg, MuteChangedMessage):
            logger.info("CTRL_TX mute_changed (muted=%s)", msg.muted)
            self.state.muted = msg.muted
            self.config.muted = msg.muted
            if msg.muted:
                await self.ble.cancel_audio_stream()
            await asyncio.to_thread(self._persist_config_safe)
            return

        if isinstance(msg, WakeMessage):
            logger.debug("CTRL_TX wake")
            self.state.last_wake_ts = time.time()
            return

        if isinstance(msg, PongMessage):
            self.state.last_pong_ts = msg.ts
            return

        logger.debug("Ignoring unknown CTRL_TX message: %s", msg)

    def _schedule_theme_cue(self, theme: str) -> None:
        """Debounce rapid BtnB theme presses so only the final chosen theme speaks a quip."""
        if self._theme_cue_task is not None and not self._theme_cue_task.done():
            self._theme_cue_task.cancel()
        if not self.config.voice_cues or not self.config.tts_enabled or self.state.muted:
            return
        cat = self.cues.theme_category(theme)
        if cat is None:
            return

        async def _debounced() -> None:
            if self._theme_cue_debounce_s > 0:
                await asyncio.sleep(self._theme_cue_debounce_s)
            if self.state.theme == theme and self._voice_stream is None:
                await self._play_voice_cue(cat, keep_expression=True)

        self._theme_cue_task = self._spawn(_debounced(), name=f"marvin-cue-theme-{theme}")

    async def _handle_review_action(self, msg: ReviewActionMessage) -> None:
        action = msg.action.strip().lower()
        inline_text = msg.text.strip()
        card: ReviewCard | None = self.state.get_review(msg.id)

        if card is None:
            logger.debug("Received review_action for unknown review id=%r", msg.id)
            if action == "continue" and (msg.conversation_id or self.state.active_conversation_id):
                target_conv = msg.conversation_id or self.state.active_conversation_id
                self._spawn(
                    self._dispatch_to_agy(
                        inline_text or "Continue with the task.",
                        conversation_id=target_conv,
                    ),
                    name="marvin-continue-orphan",
                )
            return

        if card.blocking:
            if action == "speak":
                if inline_text:
                    self.state.resolve_review(card.id, action="voice_reply", transcript=inline_text)
                    await self.ble.send_ctrl(ClearReviewMessage(id=card.id))
                    await self._push_state(expression="thinking", status="Continuing...")
                else:
                    # Wait for the upcoming voice_start -> AUDIO_UP -> voice_end sequence
                    self.state.mark_review_awaiting_voice(card.id)
                return

            resolved_action = action if action in ("continue", "dismiss") else "dismiss"
            self.state.resolve_review(card.id, action=resolved_action, transcript=inline_text)
            await self.ble.send_ctrl(ClearReviewMessage(id=card.id))
            next_expr = "thinking" if resolved_action == "continue" else "idle"
            next_status = "Continuing..." if resolved_action == "continue" else "Ready"
            await self._push_state(expression=next_expr, status=next_status)
            cue_cat = "review_continue" if resolved_action == "continue" else "review_dismiss"
            self._spawn(
                self._play_voice_cue(cue_cat, keep_expression=True),
                name=f"marvin-cue-{cue_cat}",
            )
            return

        # Non-blocking review (e.g. pushed by Stop hook)
        if action == "dismiss":
            self.state.resolve_review(card.id, action="dismiss")
            await self.ble.send_ctrl(ClearReviewMessage(id=card.id))
            restore_expr = "review_needed" if self.state.pending_reviews else "idle"
            await self._push_state(expression=restore_expr, status="Ready")
            self._spawn(
                self._play_voice_cue("review_dismiss", keep_expression=True),
                name="marvin-cue-review-dismiss",
            )
            return

        if action == "speak" and not inline_text:
            self.state.mark_review_awaiting_voice(card.id)
            return

        self.state.resolve_review(card.id, action=action, transcript=inline_text)
        await self.ble.send_ctrl(ClearReviewMessage(id=card.id))
        prompt = inline_text or (
            f"Continue with the task: {card.summary}" if card.summary else "Continue with the task."
        )
        target_conv = card.conversation_id or msg.conversation_id or self.state.active_conversation_id
        self._spawn(
            self._play_voice_cue("review_continue", keep_expression=True),
            name="marvin-cue-review-continue",
        )
        self._spawn(
            self._dispatch_continue_prompt(prompt, conversation_id=target_conv),
            name=f"marvin-review-continue-{card.id}",
        )

    async def _handle_voice_end(self, stream: _ActiveVoiceStream, reason: str) -> None:
        pcm_bytes = b"".join(stream.pcm_chunks)
        sample_count = len(pcm_bytes) // 2
        duration_s = sample_count / max(1, stream.sample_rate)
        if sample_count > 0:
            samples = pcm_bytes_to_samples(pcm_bytes)
            peak = max((abs(s) for s in samples), default=0)
            rms = math.sqrt(sum(float(s) * float(s) for s in samples) / sample_count)
        else:
            peak = 0
            rms = 0.0

        logger.info(
            "AUDIO_UP summary stream=%s reason=%s pkts=%d samples=%d dur=%.2fs rms=%.1f peak=%d",
            stream.stream_id,
            reason,
            stream.packet_count,
            sample_count,
            duration_s,
            rms,
            peak,
        )

        if not pcm_bytes:
            await self.ble.send_ctrl(ToastMessage(text="Didn't catch that"))
            restore_expr = "review_needed" if self.state.pending_reviews else "idle"
            await self._push_state(expression=restore_expr, status="Ready")
            return

        await self._push_state(expression="thinking", status="Transcribing...")
        try:
            transcript = await self.speech.transcribe(
                pcm_bytes, sample_rate=stream.sample_rate
            )
        except Exception as exc:
            logger.exception("STT transcription failed: %s", exc)
            await self._push_state(expression="error", status="STT unavailable")
            await self.ble.send_ctrl(ToastMessage(text="Speech recognition error"))
            return

        transcript = transcript.strip()
        logger.info("Transcribed voice stream=%s (%s): %r", stream.stream_id, reason, transcript)
        if not transcript:
            await self.ble.send_ctrl(ToastMessage(text="Didn't catch that"))
            restore_expr = "review_needed" if self.state.pending_reviews else "idle"
            await self._push_state(expression=restore_expr, status="Ready")
            return

        # Check if a pending review (especially a blocking MCP marvin_ask_review) should be resolved
        review = self.state.find_review_for_voice(stream.conversation_id)
        if review is not None and review.blocking:
            self.state.resolve_review(review.id, action="voice_reply", transcript=transcript)
            await self.ble.send_ctrl(ClearReviewMessage(id=review.id))
            await self._push_state(expression="thinking", status="Continuing...")
            self._spawn(
                self._play_voice_cue("submitted", keep_expression=True),
                name="marvin-cue-submitted",
            )
            return

        # In Buddy mode, handle all speech strictly locally — never spawn Antigravity conversations!
        if self.config.mode == "buddy":
            await handle_buddy_command(transcript, self)
            return

        # Allow voice switching INTO Buddy mode directly from Interactive mode too
        if is_switch_to_buddy_command(transcript):
            await self.handle_update_settings({"mode": "buddy"}, announce_mode=False)
            await self._push_state(expression="happy", status="Buddy mode")
            await self._send_toast("Buddy mode")
            await self._speak_text("Switched to buddy mode!")
            return

        target_conv_id = stream.conversation_id or self.state.active_conversation_id
        if review is not None:
            if not target_conv_id and review.conversation_id:
                target_conv_id = review.conversation_id
            self.state.resolve_review(review.id, action="voice_reply", transcript=transcript)
            await self.ble.send_ctrl(ClearReviewMessage(id=review.id))

        self._spawn(
            self._play_voice_cue("submitted", keep_expression=True),
            name="marvin-cue-submitted",
        )
        await self._dispatch_voice_prompt(transcript, conversation_id=target_conv_id)

    async def _dispatch_continue_prompt(
        self, prompt: str, *, conversation_id: str | None = None
    ) -> None:
        """Continue a non-blocking review: try agy CLI for CLI convs, or Desktop CreateConversation."""
        if self.state.desktop_bridge.connected:
            await self._dispatch_voice_prompt(prompt, conversation_id=conversation_id)
            return
        await self._dispatch_to_agy(prompt, conversation_id=conversation_id)

    async def _dispatch_voice_prompt(
        self, prompt: str, *, conversation_id: str | None = None
    ) -> None:
        """Dispatch a standalone voice prompt to Antigravity Desktop App (fallback: agy CLI)."""
        bridge = self.state.desktop_bridge
        if bridge.connected and bridge.ls_address and bridge.csrf_token:
            client = ConversationServiceClient(bridge.ls_address, bridge.csrf_token)
            title = f"Marvin: {condense_text_for_device(prompt, 48)}"
            session_prompt = build_voice_session_prompt(prompt)
            try:
                resp = await client.create_conversation(
                    title=title,
                    prompt=session_prompt,
                    project_id=bridge.project_id,
                    tags=["marvin", "voice"],
                )
                conv_obj = (
                    resp.get("conversation")
                    if isinstance(resp.get("conversation"), dict)
                    else resp
                )
                new_conv_id = str((conv_obj or {}).get("id") or "").strip()
                if new_conv_id:
                    dispatched_at = time.time()
                    logger.info(
                        "Created Antigravity Desktop conversation %s (project=%s, title=%r)",
                        new_conv_id,
                        bridge.project_id or "<default>",
                        title,
                    )
                    self.state.set_active_conversation(
                        new_conv_id,
                        summary=condense_text_for_device(prompt, 80),
                    )
                    await self._push_state(
                        expression="thinking",
                        status="Working in Antigravity...",
                        task=title,
                    )
                    self._spawn(
                        self._watch_desktop_conversation(
                            new_conv_id, title, dispatched_at, client
                        ),
                        name=f"marvin-watch-desktop-{new_conv_id[:8]}",
                    )
                    return
                logger.warning(
                    "ConversationService/CreateConversation returned no conversation id; falling back to agy CLI"
                )
            except ConversationServiceError as exc:
                logger.warning(
                    "Desktop ConversationService failed (%s); falling back to agy CLI",
                    exc,
                )
                if exc.stale_bridge:
                    self.state.clear_desktop_bridge()
            except Exception as exc:
                logger.warning(
                    "Unexpected Desktop ConversationService error (%s); falling back to agy CLI",
                    exc,
                )

        await self._dispatch_to_agy(prompt, conversation_id=conversation_id)

    async def _watch_desktop_conversation(
        self,
        conv_id: str,
        title: str,
        dispatched_at: float,
        client: ConversationServiceClient,
    ) -> None:
        """Poll Desktop ConversationService until RUN_STATE_IDLE unless a Stop hook already fired."""
        deadline = time.monotonic() + self._desktop_poll_timeout_s
        consecutive_errors = 0
        while time.monotonic() < deadline:
            await asyncio.sleep(self._desktop_poll_interval_s)
            if self.state.has_stop_hook_since(conv_id, dispatched_at):
                logger.debug("Desktop watcher exiting: Stop hook already handled %s", conv_id)
                return
            if self.state.has_review_used_since(conv_id, dispatched_at):
                logger.debug(
                    "Desktop watcher exiting: marvin_ask_review already driving %s", conv_id
                )
                return

            try:
                resp = await client.get_conversation(conv_id)
                consecutive_errors = 0
            except Exception as exc:
                consecutive_errors += 1
                logger.debug(
                    "Desktop watcher GetConversation(%s) error %d/3: %s",
                    conv_id,
                    consecutive_errors,
                    exc,
                )
                if consecutive_errors >= 3:
                    return
                continue

            conv_obj = (
                resp.get("conversation")
                if isinstance(resp.get("conversation"), dict)
                else resp
            )
            st = conv_obj.get("state") if isinstance(conv_obj, dict) else None
            st_dict = st if isinstance(st, dict) else {}
            run_state = str(st_dict.get("runState") or "")

            if run_state == "RUN_STATE_IDLE":
                # Grace window for any Stop hook in flight so we never double-speak
                if self._desktop_stop_grace_s > 0:
                    await asyncio.sleep(self._desktop_stop_grace_s)
                if self.state.has_stop_hook_since(
                    conv_id, dispatched_at
                ) or self.state.has_review_used_since(conv_id, dispatched_at):
                    logger.debug(
                        "Desktop watcher exiting after grace: hook/review handled %s", conv_id
                    )
                    return

                transcript_file = (
                    self._brain_dir / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
                )
                summary = ""
                if transcript_file.is_file():
                    summary = await asyncio.to_thread(
                        extract_transcript_summary, transcript_file, 220
                    )
                if not summary:
                    summary = condense_text_for_device(
                        str(st_dict.get("summary") or "") or "Done in Antigravity.", 220
                    )
                logger.info(
                    "Desktop conversation %s finished (watcher fallback, summary=%r)",
                    conv_id,
                    summary[:80],
                )
                await self._deliver_turn_completion(
                    summary=summary,
                    conversation_id=conv_id,
                    is_error=False,
                )
                return

        logger.debug("Desktop watcher timed out waiting for %s (%s)", conv_id, title)

    async def _dispatch_to_agy(
        self, prompt: str, *, conversation_id: str | None = None
    ) -> None:
        async def _on_state(expression: str, status: str, task: str) -> None:
            await self._push_state(expression=expression, status=status, task=task)

        result = await self.agy.send_prompt(
            prompt,
            conversation_id=conversation_id,
            workspace=self.state.active_workspace,
            on_state=_on_state,
        )
        if result.conversation_id:
            self.state.set_active_conversation(
                result.conversation_id,
                summary=condense_text_for_device(prompt, 80),
            )

        if result.ok:
            if result.summary:
                await self.ble.send_ctrl(ToastMessage(text=result.summary))
                if self.config.tts_enabled and not self.state.muted:
                    await self._speak_text(result.summary)
        else:
            err_toast = condense_text_for_device(result.error or "Antigravity error", 160)
            await self.ble.send_ctrl(ToastMessage(text=err_toast))


# ---------------------------------------------------------------------------
# CLI entrypoint
# ---------------------------------------------------------------------------

def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="marvin-daemon",
        description="Marvin M5Stack CoreS3 local BLE & speech companion daemon for Antigravity",
    )
    parser.add_argument("--config", type=str, default=None, help="Path to JSON config file")
    parser.add_argument("--host", type=str, default=None, help="HTTP IPC bind host (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="HTTP IPC bind port (default 7742)")
    parser.add_argument(
        "--mock-ble",
        action="store_true",
        default=False,
        help="Run with an in-memory mock BLE transport instead of scanning real Bluetooth hardware",
    )
    parser.add_argument(
        "--no-tts",
        action="store_true",
        default=False,
        help="Disable local Piper TTS audio synthesis",
    )
    parser.add_argument(
        "--whisper-model",
        type=str,
        default=None,
        help="faster-whisper model name (default: base.en)",
    )
    parser.add_argument(
        "--mode",
        type=str,
        default=None,
        choices=["interactive", "buddy"],
        help="Operating mode: 'interactive' (full Antigravity voice sessions) or 'buddy' (desktop toy + local commands)",
    )
    parser.add_argument(
        "--log-level",
        type=str,
        default=None,
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity",
    )
    return parser


def config_from_args(argv: list[str] | None = None) -> DaemonConfig:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    cfg = DaemonConfig.load(config_path=args.config)
    if args.host is not None:
        cfg.host = args.host
    if args.port is not None:
        cfg.port = args.port
    if args.mock_ble:
        cfg.mock_ble = True
    if args.no_tts:
        cfg.tts_enabled = False
    if args.whisper_model is not None:
        cfg.whisper_model = args.whisper_model
    if args.mode is not None:
        cfg.mode = args.mode
    if args.log_level is not None:
        cfg.log_level = args.log_level
    return cfg


async def run_daemon(config: DaemonConfig) -> None:
    daemon = MarvinDaemon(config)
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    await daemon.start()
    try:
        await stop_event.wait()
    finally:
        await daemon.stop()


def cli_main(argv: list[str] | None = None) -> int:
    cfg = config_from_args(argv)
    logging.basicConfig(
        level=getattr(logging, cfg.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s [%(name)s] %(message)s",
    )
    try:
        asyncio.run(run_daemon(cfg))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(cli_main())
