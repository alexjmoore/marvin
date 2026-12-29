"""Bridge between Marvin host daemon and Antigravity (`agy` CLI + ConversationService)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

from .config import DaemonConfig

logger = logging.getLogger(__name__)

StateCallback = Callable[[str, str, str], Awaitable[None]]

_CODE_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
_MARKDOWN_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_WHITESPACE_RE = re.compile(r"\s+")


def condense_text_for_device(text: str, max_chars: int = 240) -> str:
    """Strip markdown clutter and condense text for CoreS3 review cards & Piper TTS."""
    if not text:
        return ""
    cleaned = _CODE_FENCE_RE.sub(" [code] ", text)
    cleaned = _MARKDOWN_LINK_RE.sub(r"\1", cleaned)
    cleaned = cleaned.replace("`", "").replace("**", "").replace("__", "")
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    truncated = cleaned[: max_chars - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
    if not truncated:
        truncated = cleaned[: max_chars - 1]
    return f"{truncated}…"


def _extract_text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str) and item.strip():
                parts.append(item.strip())
            elif isinstance(item, dict):
                item_type = item.get("type", "")
                if item_type in ("text", "output_text", "") and isinstance(item.get("text"), str):
                    txt = item["text"].strip()
                    if txt:
                        parts.append(txt)
        return " ".join(parts).strip()
    if isinstance(content, dict):
        if isinstance(content.get("text"), str):
            return content["text"].strip()
        if "content" in content:
            return _extract_text_from_content(content["content"])
    return ""


def _extract_tool_names(content: Any) -> list[str]:
    names: list[str] = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") in ("tool_use", "tool_call"):
                name = item.get("name") or item.get("tool_name")
                if isinstance(name, str) and name:
                    names.append(name)
    return names


def extract_transcript_summary(transcript_path: str | Path, max_chars: int = 240) -> str:
    """Read an Antigravity JSONL transcript and extract a concise final assistant summary."""
    path = Path(transcript_path).expanduser()
    if not path.is_file():
        return ""

    last_assistant_text = ""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for raw_line in fh:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(entry, dict):
                    continue

                # Support common JSONL transcript entry shapes:
                # 1. {"type": "assistant", "message": {"role": "assistant", "content": ...}}
                # 2. {"role": "assistant", "content": ...}
                # 3. {"type": "result", "result": "..."}
                # 4. {"speaker": "assistant", "text": "..."}
                entry_type = str(entry.get("type", "")).lower()
                role = str(entry.get("role", "")).lower()
                msg = entry.get("message")
                if isinstance(msg, dict):
                    msg_role = str(msg.get("role", "")).lower()
                    if msg_role == "assistant" or entry_type == "assistant":
                        txt = _extract_text_from_content(msg.get("content"))
                        if txt:
                            last_assistant_text = txt
                            continue

                if role == "assistant" or entry_type in (
                    "assistant",
                    "assistant_message",
                    "model",
                    "planner_response",
                    "agent_response",
                ):
                    txt = _extract_text_from_content(
                        entry.get("response")
                        or entry.get("content")
                        or entry.get("text")
                        or entry.get("output")
                    )
                    if txt:
                        last_assistant_text = txt
                        continue

                if entry_type == "result":
                    txt = _extract_text_from_content(entry.get("result") or entry.get("text"))
                    if txt:
                        last_assistant_text = txt
    except OSError as exc:
        logger.debug("Unable to read transcript %s: %s", path, exc)
        return ""

    return condense_text_for_device(last_assistant_text, max_chars=max_chars)


@dataclass(frozen=True)
class StreamEvent:
    """Normalized event parsed from one `agy --output-format stream-json` NDJSON line."""

    kind: str  # "init" | "thinking" | "working" | "assistant" | "error" | "result" | "other"
    expression: str | None = None
    status: str = ""
    text: str = ""
    tool_name: str = ""
    conversation_id: str | None = None
    is_error: bool = False


def parse_stream_json_line(line: str) -> StreamEvent | None:
    """Parse one NDJSON line emitted by `agy -p --output-format stream-json`."""
    stripped = line.strip()
    if not stripped:
        return None
    try:
        obj = json.loads(stripped)
    except json.JSONDecodeError:
        return StreamEvent(kind="assistant", text=stripped)

    if not isinstance(obj, dict):
        return None

    # 1. Real Antigravity `agy --output-format stream-json` event schema (`"event": ...`)
    ev_name = str(obj.get("event", "")).lower()
    if ev_name:
        if ev_name == "init":
            init_obj = obj.get("init") if isinstance(obj.get("init"), dict) else {}
            conv = obj.get("conversation_id") or init_obj.get("conversation_id")
            return StreamEvent(
                kind="init",
                expression="thinking",
                status="Thinking...",
                conversation_id=str(conv) if conv else None,
            )

        if ev_name == "step_update":
            su = obj.get("step_update") if isinstance(obj.get("step_update"), dict) else {}
            conv = su.get("conversation_id") or obj.get("conversation_id")
            conv_str = str(conv) if conv else None
            step_type = str(su.get("step_type") or "").lower()
            state = str(su.get("state") or "").upper()
            text_delta = str(su.get("text_delta") or "")
            tool_name = str(su.get("tool_name") or su.get("tool") or su.get("name") or "")
            err_msg = str(su.get("error") or "")

            if state == "ERROR" or err_msg:
                return StreamEvent(
                    kind="error",
                    expression="error",
                    status=condense_text_for_device(err_msg or "Step error", 64),
                    text=err_msg,
                    conversation_id=conv_str,
                    is_error=True,
                )
            if step_type == "agent_response":
                return StreamEvent(
                    kind="assistant_delta",
                    expression="thinking",
                    status="Responding...",
                    text=text_delta,
                    conversation_id=conv_str,
                )
            if step_type in ("", "user_input", "thinking", "thought"):
                return StreamEvent(
                    kind="thinking",
                    expression="thinking",
                    status="Thinking...",
                    conversation_id=conv_str,
                )
            label = tool_name or step_type
            if state == "DONE":
                return StreamEvent(
                    kind="thinking",
                    expression="thinking",
                    status="Thinking...",
                    tool_name=label,
                    conversation_id=conv_str,
                )
            return StreamEvent(
                kind="working",
                expression="working",
                status=f"Running {label}",
                tool_name=label,
                conversation_id=conv_str,
            )

        if ev_name == "result":
            res_obj = obj.get("result") if isinstance(obj.get("result"), dict) else obj
            conv = res_obj.get("conversation_id") or obj.get("conversation_id")
            status_str = str(res_obj.get("status") or "").upper()
            is_err = bool(
                res_obj.get("is_error")
                or res_obj.get("error")
                or (status_str and status_str not in ("SUCCESS", "OK", "DONE"))
            )
            text = _extract_text_from_content(
                res_obj.get("response")
                or res_obj.get("result")
                or res_obj.get("text")
                or res_obj.get("error")
                or ""
            )
            return StreamEvent(
                kind="result",
                expression="error" if is_err else "happy",
                status="Error" if is_err else "Done",
                text=text,
                conversation_id=str(conv) if conv else None,
                is_error=is_err,
            )

        if ev_name == "error":
            err_val = obj.get("error")
            if isinstance(err_val, dict):
                err_msg = str(err_val.get("message") or err_val.get("error") or "Unknown error")
            else:
                err_msg = str(err_val or obj.get("message") or "Unknown error")
            conv = obj.get("conversation_id")
            return StreamEvent(
                kind="error",
                expression="error",
                status=condense_text_for_device(err_msg, 64),
                text=err_msg,
                conversation_id=str(conv) if conv else None,
                is_error=True,
            )

        conv = obj.get("conversation_id")
        return StreamEvent(kind="other", conversation_id=str(conv) if conv else None)

    # 2. Legacy / generic `"type": ...` NDJSON stream schema
    conv_id = (
        obj.get("conversation_id")
        or obj.get("conversationId")
        or obj.get("session_id")
        or obj.get("sessionId")
    )
    conv_id_str = str(conv_id) if conv_id else None
    ev_type = str(obj.get("type", "")).lower()

    if ev_type in ("system", "init", "session_start"):
        return StreamEvent(
            kind="init",
            expression="thinking",
            status="Thinking...",
            conversation_id=conv_id_str,
        )

    if ev_type in ("tool_use", "tool_call", "pre_tool_use"):
        tool_name = str(
            obj.get("name")
            or obj.get("tool_name")
            or (obj.get("toolCall") or {}).get("name")
            or ""
        )
        status = f"Running {tool_name}" if tool_name else "Working..."
        return StreamEvent(
            kind="working",
            expression="working",
            status=status,
            tool_name=tool_name,
            conversation_id=conv_id_str,
        )

    if ev_type in ("tool_result", "post_tool_use"):
        is_err = bool(obj.get("is_error") or obj.get("error"))
        err_text = str(obj.get("error") or "")
        return StreamEvent(
            kind="error" if is_err else "thinking",
            expression="error" if is_err else "thinking",
            status=condense_text_for_device(err_text, 64) if is_err and err_text else "Thinking...",
            text=err_text if is_err else "",
            conversation_id=conv_id_str,
            is_error=is_err,
        )

    if ev_type == "assistant":
        msg = obj.get("message") if isinstance(obj.get("message"), dict) else obj
        content = msg.get("content") if isinstance(msg, dict) else None
        tool_names = _extract_tool_names(content)
        text = _extract_text_from_content(content or obj.get("text"))
        if tool_names:
            tool_name = tool_names[-1]
            return StreamEvent(
                kind="working",
                expression="working",
                status=f"Running {tool_name}",
                text=text,
                tool_name=tool_name,
                conversation_id=conv_id_str,
            )
        return StreamEvent(
            kind="assistant",
            expression="thinking",
            status="Responding...",
            text=text,
            conversation_id=conv_id_str,
        )

    if ev_type == "result":
        is_err = bool(obj.get("is_error") or str(obj.get("subtype", "")).lower() == "error")
        text = _extract_text_from_content(
            obj.get("result") or obj.get("text") or obj.get("error") or ""
        )
        return StreamEvent(
            kind="result",
            expression="error" if is_err else "happy",
            status="Error" if is_err else "Done",
            text=text,
            conversation_id=conv_id_str,
            is_error=is_err,
        )

    if ev_type == "error":
        err_msg = str(obj.get("error") or obj.get("message") or "Unknown error")
        return StreamEvent(
            kind="error",
            expression="error",
            status=condense_text_for_device(err_msg, 64),
            text=err_msg,
            conversation_id=conv_id_str,
            is_error=True,
        )

    return StreamEvent(kind="other", conversation_id=conv_id_str)


@dataclass(frozen=True)
class AgyTurnResult:
    """Outcome of a dispatched Antigravity CLI turn."""

    ok: bool
    conversation_id: str | None
    summary: str
    error: str = ""
    exit_code: int = 0


class ConversationServiceError(RuntimeError):
    """Structured error from Antigravity's local ConversationService HTTP+JSON RPC."""

    def __init__(
        self, message: str, *, status_code: int | None = None, stale_bridge: bool = False
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.stale_bridge = stale_bridge


class ConversationServiceClient:
    """Connect HTTP+JSON client for Antigravity Desktop App's local ConversationService."""

    def __init__(self, ls_address: str | None, csrf_token: str | None) -> None:
        self._ls_address = ls_address.strip() if ls_address else None
        self._csrf_token = csrf_token.strip() if csrf_token else None

    @property
    def available(self) -> bool:
        return bool(self._ls_address and self._csrf_token)

    def _post_sync(self, method: str, body: dict[str, Any], timeout_s: float = 10.0) -> dict[str, Any]:
        if not self.available:
            raise ConversationServiceError(
                "ConversationService not configured (missing LS address or CSRF token)",
                stale_bridge=True,
            )
        url = f"http://{self._ls_address}/product.v1.ConversationService/{method}"
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": self._csrf_token or "",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                raw = resp.read().decode("utf-8")
                parsed = json.loads(raw) if raw else {}
                return parsed if isinstance(parsed, dict) else {}
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace").strip()
            finally:
                exc.close()
            raise ConversationServiceError(
                f"ConversationService/{method} HTTP {exc.code}: {detail or exc.reason}",
                status_code=exc.code,
                stale_bridge=exc.code in (401, 403),
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ConversationServiceError(
                f"ConversationService/{method} unreachable at {self._ls_address}: {exc}",
                stale_bridge=True,
            ) from exc

    async def list_conversations(self, page_size: int = 20) -> list[dict[str, Any]]:
        res = await asyncio.to_thread(
            self._post_sync,
            "ListConversations",
            {"pageSize": page_size, "includeArchived": False},
        )
        convs = res.get("conversations")
        return list(convs) if isinstance(convs, list) else []

    async def get_conversation(self, conversation_id: str) -> dict[str, Any]:
        return await asyncio.to_thread(
            self._post_sync, "GetConversation", {"conversationId": conversation_id}
        )

    async def create_conversation(
        self,
        *,
        title: str | None = None,
        prompt: str | None = None,
        project_id: str | None = None,
        tags: list[str] | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if title:
            payload["title"] = title
        if project_id:
            payload["projectId"] = project_id
        if tags:
            payload["tags"] = list(tags)
        if model:
            payload["model"] = model
        if prompt:
            payload["prompt"] = [{"text": prompt}]
        return await asyncio.to_thread(self._post_sync, "CreateConversation", payload)


class AgyBridge:
    """Drives Antigravity turns via `agy -p --output-format stream-json` + ConversationService."""

    def __init__(self, config: DaemonConfig) -> None:
        self._config = config
        self.conversation_service = ConversationServiceClient(
            ls_address=config.ls_address,
            csrf_token=config.csrf_token,
        )

    def resolve_agy_bin(self) -> str:
        """Locate the `agy` CLI binary, checking PATH plus standard user install locations."""
        configured = (self._config.agy_bin or "agy").strip()
        if Path(configured).is_file():
            return configured
        found = shutil.which(configured)
        if found:
            return found
        for fallback in (
            Path.home() / ".local" / "bin" / configured,
            Path("/usr/local/bin") / configured,
        ):
            if fallback.is_file():
                return str(fallback)
        return configured

    def build_command(self, prompt: str, conversation_id: str | None = None) -> list[str]:
        cmd = [self.resolve_agy_bin(), "--output-format", "stream-json"]
        if conversation_id:
            cmd.extend(["--conversation", conversation_id])
        cmd.append(f"-p={prompt}")
        return cmd

    @staticmethod
    def _is_unresumable_conversation_error(err_msg: str) -> bool:
        low = (err_msg or "").lower()
        return any(
            needle in low
            for needle in (
                "not_found",
                "trajectory not found",
                "conversation not found",
                "not found",
                "already running",
                "busy",
                "locked",
                "failed to send message",
            )
        )

    async def send_prompt(
        self,
        prompt: str,
        *,
        conversation_id: str | None = None,
        workspace: str | None = None,
        on_state: StateCallback | None = None,
    ) -> AgyTurnResult:
        """Invoke `agy` non-interactively and stream live face state updates.

        If resuming ``conversation_id`` fails because that ID belongs to a Desktop IDE
        session not present in `agy` CLI's local trajectory store (or is busy/locked),
        automatically retries once in a fresh CLI conversation.
        """
        clean_prompt = prompt.strip()
        if not clean_prompt:
            return AgyTurnResult(
                ok=False,
                conversation_id=conversation_id,
                summary="",
                error="Empty prompt",
                exit_code=1,
            )

        result = await self._run_once(
            clean_prompt,
            conversation_id=conversation_id,
            workspace=workspace,
            on_state=on_state,
            emit_error_state=not bool(conversation_id),
        )
        if (
            not result.ok
            and conversation_id
            and self._is_unresumable_conversation_error(result.error)
        ):
            logger.warning(
                "Conversation %s not resumable via agy CLI (%s); retrying in a new CLI conversation",
                conversation_id,
                result.error,
            )
            return await self._run_once(
                clean_prompt,
                conversation_id=None,
                workspace=workspace,
                on_state=on_state,
                emit_error_state=True,
            )
        if not result.ok and on_state is not None:
            task_label = condense_text_for_device(clean_prompt, max_chars=48)
            await on_state("error", condense_text_for_device(result.error, 48), task_label)
        return result

    async def _run_once(
        self,
        clean_prompt: str,
        *,
        conversation_id: str | None,
        workspace: str | None,
        on_state: StateCallback | None,
        emit_error_state: bool = True,
    ) -> AgyTurnResult:
        cmd = self.build_command(clean_prompt, conversation_id=conversation_id)
        cwd = workspace or self._config.default_workspace
        task_label = condense_text_for_device(clean_prompt, max_chars=48)
        logger.info(
            "Dispatching agy turn (conv=%s, cwd=%s, prompt=%r)",
            conversation_id or "<new>",
            cwd,
            task_label,
        )

        if on_state is not None:
            await on_state("thinking", "Thinking...", task_label)

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=cwd if cwd and Path(cwd).is_dir() else None,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError:
            err = f"Antigravity CLI ({cmd[0]!r}) not found in PATH or ~/.local/bin"
            logger.error(err)
            if emit_error_state and on_state is not None:
                await on_state("error", "agy not found", task_label)
            return AgyTurnResult(
                ok=False,
                conversation_id=conversation_id,
                summary="",
                error=err,
                exit_code=127,
            )

        resolved_conv_id = conversation_id
        assistant_texts: list[str] = []
        delta_chunks: list[str] = []
        result_text = ""
        error_text = ""

        async def _read_stdout() -> None:
            nonlocal resolved_conv_id, result_text, error_text
            assert proc.stdout is not None
            while True:
                raw_line = await proc.stdout.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace")
                event = parse_stream_json_line(line)
                if event is None:
                    continue
                if event.conversation_id:
                    resolved_conv_id = event.conversation_id
                if event.kind == "assistant" and event.text:
                    assistant_texts.append(event.text)
                elif event.kind == "assistant_delta" and event.text:
                    delta_chunks.append(event.text)
                elif event.kind == "result":
                    if event.is_error:
                        error_text = event.text or error_text
                    elif event.text:
                        result_text = event.text
                elif event.kind == "error" and event.text:
                    error_text = event.text

                if on_state is not None and event.expression:
                    if event.expression == "error" and not emit_error_state:
                        continue
                    await on_state(event.expression, event.status, task_label)

        try:
            await asyncio.wait_for(_read_stdout(), timeout=self._config.agy_timeout_s)
            stderr_bytes = await proc.stderr.read() if proc.stderr is not None else b""
            exit_code = await proc.wait()
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            err = f"Antigravity timed out after {int(self._config.agy_timeout_s)}s"
            if emit_error_state and on_state is not None:
                await on_state("error", "Timed out", task_label)
            return AgyTurnResult(
                ok=False,
                conversation_id=resolved_conv_id,
                summary="",
                error=err,
                exit_code=124,
            )

        stderr_str = stderr_bytes.decode("utf-8", errors="replace").strip()
        final_raw = (
            result_text
            or ("".join(delta_chunks).strip())
            or (assistant_texts[-1] if assistant_texts else "")
        )

        summary = condense_text_for_device(final_raw, max_chars=240)

        if exit_code != 0 or (error_text and not summary):
            err_msg = error_text or stderr_str or f"agy exited with code {exit_code}"
            logger.error(
                "agy turn failed (exit_code=%d, conv=%s): %s",
                exit_code,
                resolved_conv_id,
                err_msg,
            )
            if emit_error_state and on_state is not None:
                await on_state("error", condense_text_for_device(err_msg, 48), task_label)
            return AgyTurnResult(
                ok=False,
                conversation_id=resolved_conv_id,
                summary=summary,
                error=err_msg,
                exit_code=exit_code,
            )

        logger.info(
            "agy turn succeeded (conv=%s, summary=%r)",
            resolved_conv_id,
            summary[:80],
        )

        if on_state is not None:
            await on_state("happy", "Done", task_label)

        return AgyTurnResult(
            ok=True,
            conversation_id=resolved_conv_id,
            summary=summary or "Done.",
            error="",
            exit_code=0,
        )
