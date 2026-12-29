"""In-memory daemon state: active conversation, device telemetry, review queue & waiters."""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .protocol import DEFAULT_REVIEW_ACTIONS, VALID_EXPRESSIONS, VALID_THEMES


@dataclass(frozen=True)
class ReviewResult:
    """Resolution outcome for a review card."""

    review_id: str
    action: str  # "continue" | "dismiss" | "voice_reply" | "timeout"
    transcript: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "review_id": self.review_id,
            "action": self.action,
            "transcript": self.transcript,
        }


@dataclass
class ReviewCard:
    """Pending review card shown on CoreS3."""

    id: str
    conversation_id: str
    title: str
    summary: str
    actions: list[str] = field(default_factory=lambda: list(DEFAULT_REVIEW_ACTIONS))
    speak: bool = True
    blocking: bool = False
    awaiting_voice: bool = False
    created_at: float = field(default_factory=time.time)
    future: asyncio.Future[ReviewResult] | None = field(default=None, repr=False)

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "conversation_id": self.conversation_id,
            "title": self.title,
            "summary": self.summary,
            "actions": list(self.actions),
            "speak": self.speak,
            "blocking": self.blocking,
            "awaiting_voice": self.awaiting_voice,
            "created_at": self.created_at,
        }


@dataclass
class DeskTimer:
    """Active local desk timer managed by Marvin in Buddy mode."""

    label: str
    duration_s: float
    ends_at_monotonic: float
    task: asyncio.Task[Any] | None = field(default=None, repr=False)

    def remaining_seconds(self) -> float:
        return max(0.0, self.ends_at_monotonic - time.monotonic())

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "duration_s": self.duration_s,
            "remaining_s": round(self.remaining_seconds(), 1),
        }


@dataclass
class ConversationStatus:
    """Live per-conversation status tracked across all Antigravity workspaces."""

    conversation_id: str
    workspace_name: str = ""
    status: str = "idle"  # "idle" | "thinking" | "working" | "done" | "error"
    last_tool: str = ""
    last_summary: str = ""
    started_ts: float = field(default_factory=time.time)
    updated_ts: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "conversation_id": self.conversation_id,
            "workspace_name": self.workspace_name,
            "status": self.status,
            "last_tool": self.last_tool,
            "last_summary": self.last_summary,
            "started_ts": self.started_ts,
            "updated_ts": self.updated_ts,
        }


@dataclass
class DesktopBridgeState:
    """Strictly in-memory credentials for Antigravity Desktop App ConversationService.

    ``csrf_token`` is excluded from repr and MUST NEVER be persisted to disk, logged,
    or returned over HTTP IPC endpoints.
    """

    ls_address: str | None = None
    csrf_token: str | None = field(default=None, repr=False)
    project_id: str | None = None
    updated_at: float | None = None

    @property
    def connected(self) -> bool:
        return bool(self.ls_address and self.csrf_token)


@dataclass
class DeviceTelemetry:
    """Latest telemetry reported by Marvin CoreS3 over BLE STATUS."""

    battery_pct: float | None = None
    charging: bool | None = None
    screen_on: bool | None = None
    rssi: int | None = None
    mtu: int = 247
    last_seen_ts: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def update_from_dict(self, payload: dict[str, Any]) -> None:
        self.last_seen_ts = time.time()
        if "battery_pct" in payload and payload["battery_pct"] is not None:
            try:
                self.battery_pct = float(payload["battery_pct"])
            except (TypeError, ValueError):
                pass
        if "charging" in payload and payload["charging"] is not None:
            self.charging = bool(payload["charging"])
        if "screen_on" in payload and payload["screen_on"] is not None:
            self.screen_on = bool(payload["screen_on"])
        if "rssi" in payload and payload["rssi"] is not None:
            try:
                self.rssi = int(payload["rssi"])
            except (TypeError, ValueError):
                pass
        for key, value in payload.items():
            if key not in {"battery_pct", "charging", "screen_on", "rssi"}:
                self.extra[key] = value

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "battery_pct": self.battery_pct,
            "charging": self.charging,
            "screen_on": self.screen_on,
            "rssi": self.rssi,
            "mtu": self.mtu,
            "last_seen_ts": self.last_seen_ts,
        }
        if self.extra:
            data.update(self.extra)
        return data


class DaemonState:
    """Centralized state shared between BLE client, IPC server, and orchestrator."""

    def __init__(
        self,
        *,
        default_theme: str = "cyber_bot",
        default_workspace: str | None = None,
        mock_ble: bool = False,
        mode: str = "interactive",
    ) -> None:
        self.ble_connected: bool = False
        self.mock_ble: bool = mock_ble
        self.mode: str = mode if mode in ("interactive", "buddy") else "interactive"
        self.device: DeviceTelemetry = DeviceTelemetry()

        self.theme: str = default_theme if default_theme in VALID_THEMES else "cyber_bot"
        self.expression: str = "idle"
        self.status_text: str = "Ready"
        self.task: str = ""
        self.muted: bool = False

        self.active_conversation_id: str | None = None
        self.active_workspace: str | None = default_workspace
        self.recent_conversations: list[dict[str, Any]] = []
        self.last_pong_ts: int | None = None
        self.last_wake_ts: float | None = None

        self.desktop_bridge: DesktopBridgeState = DesktopBridgeState()
        self.conversations: dict[str, ConversationStatus] = {}
        self.last_spoken_text: str = ""
        self.last_buddy_topic: str = ""
        self.active_timer: DeskTimer | None = None
        self._stop_hook_seen: dict[str, float] = {}
        self._review_used_in_conv: dict[str, float] = {}
        self._review_ended_in_conv: dict[str, float] = {}
        self._reviews: dict[str, ReviewCard] = {}

    # ------------------------------------------------------------------
    # Multi-conversation live status tracker (for Buddy mode & /api/status)
    # ------------------------------------------------------------------

    def update_conversation_status(
        self,
        conversation_id: str,
        *,
        workspace: str | None = None,
        status: str | None = None,
        last_tool: str | None = None,
        last_summary: str | None = None,
    ) -> ConversationStatus:
        cid = (conversation_id or "_default").strip()
        now = time.time()
        ws_name = Path(workspace).name if workspace else ""
        existing = self.conversations.get(cid)
        if existing is None:
            existing = ConversationStatus(
                conversation_id=cid,
                workspace_name=ws_name,
                status=status or "idle",
                last_tool=last_tool or "",
                last_summary=last_summary or "",
                started_ts=now,
                updated_ts=now,
            )
            self.conversations[cid] = existing
            if len(self.conversations) > 32:
                inactive = sorted(
                    (c for c in self.conversations.values() if c.status not in ("thinking", "working")),
                    key=lambda c: c.updated_ts,
                )
                for victim in inactive[:8]:
                    self.conversations.pop(victim.conversation_id, None)
        else:
            existing.updated_ts = now
            if ws_name:
                existing.workspace_name = ws_name
            if status is not None:
                existing.status = status
            if last_tool is not None:
                existing.last_tool = last_tool
            if last_summary is not None:
                existing.last_summary = last_summary
        return existing

    def running_conversations(self, *, stale_after_s: float = 900.0) -> list[ConversationStatus]:
        cutoff = time.time() - stale_after_s
        return [
            c
            for c in self.conversations.values()
            if c.status in ("thinking", "working") and c.updated_ts >= cutoff
        ]

    def latest_finished_conversation(self) -> ConversationStatus | None:
        finished = [
            c for c in self.conversations.values() if c.status in ("done", "error")
        ]
        if not finished:
            return None
        return max(finished, key=lambda c: c.updated_ts)

    def summarize_all_conversations(
        self, *, extra_running: int | None = None
    ) -> dict[str, Any]:
        convs = list(self.conversations.values())
        running_list = self.running_conversations()
        running_count = len(running_list)
        if extra_running is not None and extra_running > running_count:
            running_count = int(extra_running)
        error_count = sum(1 for c in convs if c.status == "error")
        idle_count = sum(1 for c in convs if c.status in ("idle", "done"))
        total_count = max(len(convs), running_count)
        active_workspaces = sorted(
            {c.workspace_name for c in running_list if c.workspace_name}
        )

        if running_count == 0:
            if total_count == 0:
                summary_text = "All quiet right now. No active tasks."
            elif error_count > 0:
                summary_text = (
                    f"No tasks running, though {error_count} "
                    f"{'task' if error_count == 1 else 'tasks'} hit a recent snag."
                )
            else:
                summary_text = "All quiet. Everything is finished."
        elif running_count == 1:
            if running_list:
                c = running_list[0]
                where = f" in {c.workspace_name}" if c.workspace_name else ""
                what = f", {c.last_tool.lower()}" if c.last_tool else f", {c.status}"
                summary_text = f"One task is active{where}{what}."
            else:
                summary_text = "One task is currently running in Antigravity."
        else:
            if active_workspaces:
                ws_join = " and ".join(active_workspaces[:3])
                summary_text = f"{running_count} tasks are running across {ws_join}."
            else:
                summary_text = f"{running_count} tasks are currently running."

        return {
            "running_count": running_count,
            "idle_count": idle_count,
            "error_count": error_count,
            "total_count": total_count,
            "active_workspaces": active_workspaces,
            "summary_text": summary_text,
            "conversations": [c.to_dict() for c in sorted(convs, key=lambda x: x.updated_ts, reverse=True)[:10]],
        }

    # ------------------------------------------------------------------
    # In-memory Desktop App bridge & Stop-hook deduplication
    # ------------------------------------------------------------------

    def set_desktop_bridge(
        self,
        ls_address: str,
        csrf_token: str,
        project_id: str | None = None,
    ) -> None:
        addr = ls_address.strip()
        tok = csrf_token.strip()
        if not addr or not tok:
            return
        self.desktop_bridge.ls_address = addr
        self.desktop_bridge.csrf_token = tok
        if project_id is not None:
            cleaned_pid = project_id.strip()
            if cleaned_pid:
                self.desktop_bridge.project_id = cleaned_pid
        self.desktop_bridge.updated_at = time.time()

    def clear_desktop_bridge(self) -> None:
        self.desktop_bridge.ls_address = None
        self.desktop_bridge.csrf_token = None
        self.desktop_bridge.updated_at = None

    def mark_stop_hook_seen(self, conversation_id: str, ts: float | None = None) -> None:
        if not conversation_id:
            return
        self._stop_hook_seen[conversation_id] = ts if ts is not None else time.time()
        if len(self._stop_hook_seen) > 64:
            oldest = sorted(self._stop_hook_seen.items(), key=lambda kv: kv[1])[:16]
            for k, _ in oldest:
                self._stop_hook_seen.pop(k, None)

    def has_stop_hook_since(self, conversation_id: str, since_ts: float) -> bool:
        seen_at = self._stop_hook_seen.get(conversation_id)
        return seen_at is not None and seen_at >= since_ts

    def mark_review_used(self, conversation_id: str, ts: float | None = None) -> None:
        if not conversation_id:
            return
        self._review_used_in_conv[conversation_id] = ts if ts is not None else time.time()
        if len(self._review_used_in_conv) > 64:
            oldest = sorted(self._review_used_in_conv.items(), key=lambda kv: kv[1])[:16]
            for k, _ in oldest:
                self._review_used_in_conv.pop(k, None)

    def has_review_used_since(self, conversation_id: str, since_ts: float) -> bool:
        used_at = self._review_used_in_conv.get(conversation_id)
        return used_at is not None and used_at >= since_ts

    def mark_review_ended(self, conversation_id: str, ts: float | None = None) -> None:
        if not conversation_id:
            return
        self._review_ended_in_conv[conversation_id] = ts if ts is not None else time.time()
        if len(self._review_ended_in_conv) > 64:
            oldest = sorted(self._review_ended_in_conv.items(), key=lambda kv: kv[1])[:16]
            for k, _ in oldest:
                self._review_ended_in_conv.pop(k, None)

    def clear_review_ended(self, conversation_id: str) -> None:
        if conversation_id:
            self._review_ended_in_conv.pop(conversation_id, None)

    def was_review_recently_ended(
        self, conversation_id: str, *, max_age_s: float = 30.0
    ) -> bool:
        if not conversation_id:
            return False
        ended_at = self._review_ended_in_conv.get(conversation_id)
        if ended_at is None:
            return False
        return (time.time() - ended_at) <= max_age_s

    # ------------------------------------------------------------------
    # Face / theme / conversation state
    # ------------------------------------------------------------------

    def set_face(
        self,
        *,
        expression: str | None = None,
        status: str | None = None,
        task: str | None = None,
        theme: str | None = None,
    ) -> None:
        if expression is not None:
            if expression not in VALID_EXPRESSIONS:
                raise ValueError(f"Invalid expression: {expression!r}")
            self.expression = expression
        if theme is not None:
            if theme not in VALID_THEMES:
                raise ValueError(f"Invalid theme: {theme!r}")
            self.theme = theme
        if status is not None:
            self.status_text = status
        if task is not None:
            self.task = task

    def set_active_conversation(
        self,
        conversation_id: str | None,
        *,
        workspace: str | None = None,
        summary: str | None = None,
    ) -> None:
        if workspace:
            self.active_workspace = workspace
        if not conversation_id:
            return
        self.active_conversation_id = conversation_id
        now = time.time()
        existing = next(
            (c for c in self.recent_conversations if c["conversation_id"] == conversation_id),
            None,
        )
        if existing is not None:
            existing["updated_at"] = now
            if workspace:
                existing["workspace"] = workspace
            if summary:
                existing["summary"] = summary
            self.recent_conversations.remove(existing)
            self.recent_conversations.insert(0, existing)
        else:
            self.recent_conversations.insert(
                0,
                {
                    "conversation_id": conversation_id,
                    "workspace": workspace or self.active_workspace,
                    "summary": summary or "",
                    "updated_at": now,
                },
            )
            del self.recent_conversations[20:]

    def update_device_telemetry(self, payload: dict[str, Any]) -> None:
        self.device.update_from_dict(payload)
        theme = payload.get("theme")
        if isinstance(theme, str) and theme in VALID_THEMES:
            self.theme = theme
        if "muted" in payload and payload["muted"] is not None:
            self.muted = bool(payload["muted"])

    # ------------------------------------------------------------------
    # Review card queue & blocking MCP waiters
    # ------------------------------------------------------------------

    @property
    def pending_reviews(self) -> list[ReviewCard]:
        return list(self._reviews.values())

    def create_review(
        self,
        *,
        title: str,
        summary: str,
        conversation_id: str = "",
        actions: list[str] | None = None,
        speak: bool = True,
        blocking: bool = False,
        review_id: str | None = None,
    ) -> ReviewCard:
        rid = review_id or f"rev-{uuid.uuid4().hex[:10]}"
        fut: asyncio.Future[ReviewResult] | None = None
        if blocking:
            loop = asyncio.get_running_loop()
            fut = loop.create_future()
        card = ReviewCard(
            id=rid,
            conversation_id=conversation_id or (self.active_conversation_id or ""),
            title=title,
            summary=summary,
            actions=list(actions) if actions else list(DEFAULT_REVIEW_ACTIONS),
            speak=bool(speak),
            blocking=blocking,
            future=fut,
        )
        self._reviews[rid] = card
        return card

    def get_review(self, review_id: str) -> ReviewCard | None:
        return self._reviews.get(review_id)

    def mark_review_awaiting_voice(self, review_id: str) -> ReviewCard | None:
        card = self._reviews.get(review_id)
        if card is not None:
            card.awaiting_voice = True
        return card

    def find_review_for_voice(self, conversation_id: str = "") -> ReviewCard | None:
        """Select the best pending review to resolve when a voice reply arrives.

        Priority:
          1. A review explicitly awaiting voice (user tapped [Speak])
          2. Latest blocking review matching conversation_id
          3. Latest blocking review (any conversation)
          4. Latest review matching conversation_id
        """
        cards = list(self._reviews.values())
        if not cards:
            return None

        # 1. Explicitly awaiting voice (prefer newest)
        for card in reversed(cards):
            if card.awaiting_voice:
                return card

        # 2. Blocking review matching conversation_id
        if conversation_id:
            for card in reversed(cards):
                if card.blocking and card.conversation_id == conversation_id:
                    return card

        # 3. Any blocking review (most recent)
        for card in reversed(cards):
            if card.blocking:
                return card

        # 4. Non-blocking review matching conversation_id
        if conversation_id:
            for card in reversed(cards):
                if card.conversation_id == conversation_id:
                    return card

        return None

    def resolve_review(
        self,
        review_id: str,
        action: str,
        transcript: str = "",
    ) -> ReviewCard | None:
        """Remove a review card and resolve its blocking future if present."""
        card = self._reviews.pop(review_id, None)
        if card is None:
            return None
        if card.future is not None and not card.future.done():
            card.future.set_result(
                ReviewResult(review_id=review_id, action=action, transcript=transcript)
            )
        return card

    def cancel_all_reviews(self, action: str = "timeout") -> None:
        for rid in list(self._reviews.keys()):
            self.resolve_review(rid, action=action, transcript="")

    # ------------------------------------------------------------------
    # HTTP API snapshots
    # ------------------------------------------------------------------

    def to_health_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "mode": self.mode,
            "ble_connected": self.ble_connected,
            "desktop_bridge_connected": self.desktop_bridge.connected,
            "desktop_project_id": self.desktop_bridge.project_id,
            "device_state": self.device.to_dict(),
            "active_conversation_id": self.active_conversation_id,
            "pending_reviews": len(self._reviews),
        }

    def to_status_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "mode": self.mode,
            "ble_connected": self.ble_connected,
            "mock_ble": self.mock_ble,
            "desktop_bridge_connected": self.desktop_bridge.connected,
            "desktop_project_id": self.desktop_bridge.project_id,
            "device_state": self.device.to_dict(),
            "theme": self.theme,
            "expression": self.expression,
            "status": self.status_text,
            "task": self.task,
            "muted": self.muted,
            "active_conversation_id": self.active_conversation_id,
            "active_workspace": self.active_workspace,
            "recent_conversations": list(self.recent_conversations),
            "conversations_summary": self.summarize_all_conversations(),
            "active_timer": self.active_timer.to_dict() if self.active_timer else None,
            "pending_reviews": [card.to_public_dict() for card in self._reviews.values()],
        }
