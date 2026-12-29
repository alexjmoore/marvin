#!/usr/bin/env python3
"""Antigravity lifecycle hook bridge for the Marvin CoreS3 companion daemon.

Reads camelCase protojson from stdin, forwards a normalized event to
$MARVIN_DAEMON_URL/api/event (default http://127.0.0.1:7742) with a tight
0.4s timeout using stdlib urllib only, and ALWAYS prints strict valid
protojson `{}` on stdout and exits 0 (fail-open, non-blocking).
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_DAEMON_URL = "http://127.0.0.1:7742"
HTTP_TIMEOUT_S = 0.4


def _state_file_path(payload: dict[str, Any]) -> Path:
    artifact_dir = payload.get("artifactDirectoryPath")
    if isinstance(artifact_dir, str) and artifact_dir.strip():
        scratch = Path(artifact_dir) / "scratch"
        try:
            scratch.mkdir(parents=True, exist_ok=True)
            return scratch / ".marvin_hook_state.json"
        except Exception:
            pass
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return Path(tempfile.gettempdir()) / f"marvin_hook_state_{uid}.json"


def _load_state(path: Path) -> dict[str, str]:
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
    except Exception:
        pass
    return {}


def _save_state(path: Path, state: dict[str, str]) -> None:
    try:
        # Keep bounded so the tiny cache file never grows unbounded.
        if len(state) > 64:
            keys = list(state.keys())[-32:]
            state = {k: state[k] for k in keys}
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        pass


def _target_state_for_event(hook_event: str, error_text: str) -> str:
    if hook_event == "SessionStart":
        return "idle"
    if hook_event == "PreInvocation":
        return "thinking"
    if hook_event == "PreToolUse":
        return "working"
    if hook_event == "PostToolUse":
        return "error" if error_text else "thinking"
    if hook_event == "Stop":
        return "error" if error_text else "review_needed"
    return hook_event.lower() or "unknown"


def _should_send(payload: dict[str, Any], hook_event: str, error_text: str) -> bool:
    """Debounce repetitive PreInvocation hooks during multi-step tool loops.

    PreInvocation fires before every model call in a turn (invocationNum 0, 1, 2...).
    Always send when invocationNum == 0 (start of turn) or when the companion's
    last recorded state differs from 'thinking'.
    """
    conv_id = str(payload.get("conversationId") or "_default")
    state_path = _state_file_path(payload)
    state_map = _load_state(state_path)
    prev_state = state_map.get(conv_id)
    next_state = _target_state_for_event(hook_event, error_text)

    if hook_event == "PreInvocation":
        inv_num = payload.get("invocationNum")
        is_turn_start = inv_num is None or inv_num == 0
        if not is_turn_start and prev_state == "thinking":
            return False

    if prev_state != next_state:
        state_map[conv_id] = next_state
        _save_state(state_path, state_map)

    return True


def _detect_client_surface(payload: dict[str, Any]) -> str:
    transcript_path = str(payload.get("transcriptPath") or "")
    artifact_dir = str(payload.get("artifactDirectoryPath") or "")
    if "antigravity-cli" in transcript_path or "antigravity-cli" in artifact_dir:
        return "cli"
    return "desktop"


def _build_event_body(payload: dict[str, Any]) -> dict[str, Any]:
    hook_event = str(payload.get("hookEventName") or "")
    conversation_id = str(payload.get("conversationId") or "")

    workspace_paths = payload.get("workspacePaths")
    workspace = ""
    if isinstance(workspace_paths, list) and workspace_paths:
        workspace = str(workspace_paths[0] or "")
    if not workspace:
        workspace = str(payload.get("cwd") or "")

    tool_call = payload.get("toolCall")
    tool_name = ""
    if isinstance(tool_call, dict):
        tool_name = str(tool_call.get("name") or "")

    error_text = str(payload.get("error") or "")
    termination_reason = str(payload.get("terminationReason") or "")
    if hook_event == "Stop" and not error_text and termination_reason == "ERROR":
        error_text = "ERROR"

    body: dict[str, Any] = {
        "hook_event": hook_event,
        "conversation_id": conversation_id,
        "tool_name": tool_name,
        "error": error_text,
        "last_user_input": str(payload.get("lastUserInput") or ""),
        "transcript_path": str(payload.get("transcriptPath") or ""),
        "workspace": workspace,
        "summary": "",
        "termination_reason": termination_reason,
        "client_surface": _detect_client_surface(payload),
    }

    ls_address = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf_token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if ls_address and csrf_token:
        body["ls_address"] = ls_address
        body["csrf_token"] = csrf_token
        body["project_id"] = os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()

    return body


def _post_event(body: dict[str, Any]) -> None:
    base_url = os.environ.get("MARVIN_DAEMON_URL", DEFAULT_DAEMON_URL).rstrip("/")
    url = f"{base_url}/api/event"
    data = json.dumps(body, separators=(",", ":")).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
        resp.read(256)


def main() -> int:
    try:
        raw = sys.stdin.read()
        if raw and raw.strip():
            payload = json.loads(raw)
            if isinstance(payload, dict):
                body = _build_event_body(payload)
                hook_event = body["hook_event"]
                if hook_event and _should_send(payload, hook_event, body["error"]):
                    _post_event(body)
    except Exception:
        # Strictly fail-open: never slow down or block Antigravity if daemon is offline.
        pass

    sys.stdout.write("{}\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
