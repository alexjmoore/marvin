"""100% local, instant basic voice commands for Marvin's Desktop Buddy mode.

Never spawns Antigravity conversations or invokes the `agy` CLI.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from .agy_bridge import ConversationServiceClient

if TYPE_CHECKING:
    from .main import MarvinDaemon

logger = logging.getLogger(__name__)

_THEME_CYCLE_ORDER: tuple[str, ...] = (
    "cyber_bot",
    "marvin",
    "pixel_buddy",
    "orb_wave",
)

_SWITCH_TO_BUDDY_RE = re.compile(
    r"^\s*(?:please\s+)?(?:switch\s+to|enable|enter|turn\s+on|go\s+to|activate|start)?\s*"
    r"(?:desktop\s+)?(?:buddy|toy)\s+mode\s*[.!?]*\s*$",
    re.IGNORECASE,
)

# Short standalone phonetic/natural variants (strictly <= 4 words so real sentences are never hijacked)
_SHORT_BUDDY_VARIANT_RE = re.compile(
    r"^\s*(?:(?:switch\s+to|enter|enable|go\s+to)\s+)?"
    r"(?:desktop\s+buddy|buddy|(?:body|bobby|study)\s+mode)\s*[.!?]*\s*$",
    re.IGNORECASE,
)

_SWITCH_TO_INTERACTIVE_RE = re.compile(
    r"\b(?:interactive|full|chat|normal)\s+mode\b",
    re.IGNORECASE,
)

_UNMUTE_RE = re.compile(
    r"\b(?:unmute|un-mute|sound\s+on|voice\s+on|speak\s+up|stop\s+muting)\b",
    re.IGNORECASE,
)
_MUTE_RE = re.compile(
    r"\b(?:mute|be\s+quiet|quiet\s+please|quiet\s+down|shh+|shush|silence)\b",
    re.IGNORECASE,
)
_MAX_VOLUME_RE = re.compile(
    r"\b(?:max(?:imum)?\s+volume|full\s+volume|volume\s+(?:max|100|full))\b",
    re.IGNORECASE,
)
_LOUDER_RE = re.compile(
    r"\b(?:louder|volume\s+up|turn\s+(?:it\s+)?up|increase\s+volume)\b",
    re.IGNORECASE,
)
_QUIETER_RE = re.compile(
    r"\b(?:quieter|softer|volume\s+down|turn\s+(?:it\s+)?down|lower\s+volume|decrease\s+volume)\b",
    re.IGNORECASE,
)
_AUTO_ROTATE_OFF_RE = re.compile(
    r"\b(?:auto\s*rotate\s+off|disable\s+auto\s*rotate|lock\s+rotation|stop\s+rotating)\b",
    re.IGNORECASE,
)
_AUTO_ROTATE_ON_RE = re.compile(
    r"\b(?:auto\s*rotate\s+on|enable\s+auto\s*rotate|unlock\s+rotation|auto\s*rotate)\b",
    re.IGNORECASE,
)
_BRIGHTER_RE = re.compile(
    r"\b(?:brighter|brightness\s+up|increase\s+brightness|screen\s+brighter)\b",
    re.IGNORECASE,
)
_DIMMER_RE = re.compile(
    r"\b(?:dimmer|darker|brightness\s+down|decrease\s+brightness|dim\s+(?:the\s+)?screen)\b",
    re.IGNORECASE,
)
_CYCLE_THEME_RE = re.compile(
    r"\b(?:next\s+(?:face|theme)|change\s+(?:the\s+)?(?:face|theme)|switch\s+(?:the\s+)?(?:face|theme))\b",
    re.IGNORECASE,
)
_THEME_CONTEXT_RE = re.compile(r"\b(?:theme|face|mode|character|style|switch|change|use)\b", re.IGNORECASE)
_STATUS_RE = re.compile(
    r"\b(?:status|update|report|what'?s\s+happening|what\s+are\s+you\s+doing|"
    r"how'?s\s+it\s+going|tasks?|progress|anything\s+running)\b",
    re.IGNORECASE,
)
_BATTERY_RE = re.compile(r"\b(?:battery|power|charge|charging)\b", re.IGNORECASE)
_TIME_RE = re.compile(r"\b(?:what\s+time|the\s+time|time\s+is\s+it|clock)\b", re.IGNORECASE)
_SLEEP_RE = re.compile(r"\b(?:sleep|good\s*night|nap|snooze|bedtime)\b", re.IGNORECASE)
_WAKE_RE = re.compile(r"\b(?:wake\s+up|rise\s+and\s+shine)\b", re.IGNORECASE)
_JOKE_RE = re.compile(
    r"\b(?:joke|entertain\s+me|cheer\s+me\s+up|make\s+me\s+laugh|something\s+funny)\b",
    re.IGNORECASE,
)
_THANKS_RE = re.compile(
    r"\b(?:thank\s+you|thanks|good\s+job|well\s+done|nice\s+work|awesome|brilliant|cheers)\b",
    re.IGNORECASE,
)
_HELLO_RE = re.compile(
    r"\b(?:hello|hi|hey|howdy|good\s+morning|good\s+afternoon|good\s+evening)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class BuddyCommandResult:
    """Structured result of handling a local Buddy mode voice command."""

    intent: str
    reply: str
    expression: str | None = None
    toast: str = ""


def is_switch_to_buddy_command(transcript: str) -> bool:
    """Return True if the user explicitly asked to enter Buddy mode by voice."""
    text = (transcript or "").strip()
    if not text:
        return False
    if _SWITCH_TO_BUDDY_RE.match(text):
        return True
    words = re.findall(r"[A-Za-z0-9']+", text)
    if len(words) <= 4 and _SHORT_BUDDY_VARIANT_RE.match(text):
        return True
    return False


def _match_specific_theme(text: str) -> str | None:
    low = text.lower()
    if re.search(r"\b(?:cyber\s*bot|cyberbot|cyber)\b", low):
        return "cyber_bot"
    if re.search(r"\b(?:pixel\s*buddy|pixel)\b", low):
        return "pixel_buddy"
    if re.search(r"\b(?:orb\s*wave|orb)\b", low):
        return "orb_wave"
    # Require theme/face/switch context for "marvin" so "hey marvin" stays a greeting!
    if re.search(r"\bmarvin\b", low) and _THEME_CONTEXT_RE.search(low):
        return "marvin"
    return None


def _format_local_time(now: datetime | None = None) -> str:
    dt = now if now is not None else datetime.now()
    hour12 = dt.hour % 12 or 12
    ampm = "AM" if dt.hour < 12 else "PM"
    return f"{hour12}:{dt.minute:02d} {ampm}"


async def _fetch_desktop_running_count(daemon: "MarvinDaemon") -> int | None:
    bridge = daemon.state.desktop_bridge
    if not (bridge.connected and bridge.ls_address and bridge.csrf_token):
        return None
    try:
        client = ConversationServiceClient(bridge.ls_address, bridge.csrf_token)
        convs = await client.list_conversations(page_size=25)
        running = sum(
            1
            for c in convs
            if isinstance(c, dict)
            and str((c.get("state") or {}).get("runState") or "") == "RUN_STATE_RUNNING"
        )
        return running
    except Exception as exc:
        logger.debug("Buddy status ListConversations skipped: %s", exc)
        return None


async def handle_buddy_command(
    transcript: str, daemon: "MarvinDaemon", *, now: datetime | None = None
) -> BuddyCommandResult:
    """Execute a 100% local Buddy mode command and respond via face, toast, and voice."""
    text = (transcript or "").strip()
    logger.info("Handling local buddy command: %r", text)

    # 1. Mode switches
    if _SWITCH_TO_INTERACTIVE_RE.search(text):
        await daemon.handle_update_settings({"mode": "interactive"}, announce_mode=False)
        reply = "Switched to interactive mode. Ready to chat."
        await daemon._push_state(expression="happy", status="Interactive mode")
        await daemon._send_toast("Interactive mode")
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="mode_interactive", reply=reply, expression="happy", toast="Interactive mode"
        )

    if is_switch_to_buddy_command(text):
        reply = "Already in buddy mode!"
        await daemon._push_state(expression="happy", status="Buddy mode")
        await daemon._send_toast("Buddy mode")
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="mode_buddy", reply=reply, expression="happy", toast="Buddy mode"
        )

    # 2. Mute / Unmute (check unmute first!)
    if _UNMUTE_RE.search(text):
        await daemon.handle_update_settings({"muted": False})
        reply = "Unmuted. I can speak again!"
        await daemon._push_state(expression="happy", status="Unmuted")
        await daemon._send_toast("Unmuted")
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="unmute", reply=reply, expression="happy", toast="Unmuted"
        )

    if _MUTE_RE.search(text):
        await daemon.handle_update_settings({"muted": True})
        await daemon._push_state(expression="idle", status="Muted")
        await daemon._send_toast("Muted")
        return BuddyCommandResult(intent="mute", reply="", expression="idle", toast="Muted")

    # 3. Volume controls
    if _MAX_VOLUME_RE.search(text):
        await daemon.handle_update_settings({"volume": 255, "muted": False})
        reply = "Volume at maximum."
        await daemon._push_state(expression="happy", status="Volume 100%")
        await daemon._send_toast("Volume 100%")
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="volume_max", reply=reply, expression="happy", toast="Volume 100%"
        )

    if _LOUDER_RE.search(text):
        new_vol = min(255, daemon.config.volume + 40)
        pct = round(new_vol * 100 / 255)
        await daemon.handle_update_settings({"volume": new_vol, "muted": False})
        reply = f"Volume up to {pct} percent."
        toast = f"Volume {pct}%"
        await daemon._push_state(expression="happy", status=toast)
        await daemon._send_toast(toast)
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="volume_up", reply=reply, expression="happy", toast=toast
        )

    if _QUIETER_RE.search(text):
        new_vol = max(20, daemon.config.volume - 40)
        pct = round(new_vol * 100 / 255)
        await daemon.handle_update_settings({"volume": new_vol})
        reply = f"Volume down to {pct} percent."
        toast = f"Volume {pct}%"
        await daemon._push_state(expression="idle", status=toast)
        await daemon._send_toast(toast)
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="volume_down", reply=reply, expression="idle", toast=toast
        )

    # 4. Brightness & auto-rotate
    if _AUTO_ROTATE_OFF_RE.search(text):
        await daemon.handle_update_settings({"auto_rotate": False})
        reply = "Auto rotate off."
        await daemon._push_state(expression="idle", status=reply)
        await daemon._send_toast(reply)
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="auto_rotate_off", reply=reply, expression="idle", toast=reply
        )

    if _AUTO_ROTATE_ON_RE.search(text):
        await daemon.handle_update_settings({"auto_rotate": True})
        reply = "Auto rotate on."
        await daemon._push_state(expression="happy", status=reply)
        await daemon._send_toast(reply)
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="auto_rotate_on", reply=reply, expression="happy", toast=reply
        )

    if _BRIGHTER_RE.search(text):
        new_b = min(255, daemon.config.brightness + 45)
        await daemon.handle_update_settings({"brightness": new_b})
        reply = "Screen brighter."
        await daemon._push_state(expression="happy", status=reply)
        await daemon._send_toast(reply)
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="brightness_up", reply=reply, expression="happy", toast=reply
        )

    if _DIMMER_RE.search(text):
        new_b = max(20, daemon.config.brightness - 45)
        await daemon.handle_update_settings({"brightness": new_b})
        reply = "Screen dimmer."
        await daemon._push_state(expression="idle", status=reply)
        await daemon._send_toast(reply)
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="brightness_down", reply=reply, expression="idle", toast=reply
        )

    # 5. Face themes
    target_theme = _match_specific_theme(text)
    if target_theme is None and _CYCLE_THEME_RE.search(text):
        try:
            cur_idx = _THEME_CYCLE_ORDER.index(daemon.state.theme)
        except ValueError:
            cur_idx = 0
        target_theme = _THEME_CYCLE_ORDER[(cur_idx + 1) % len(_THEME_CYCLE_ORDER)]

    if target_theme is not None:
        await daemon.handle_update_settings({"theme": target_theme})
        cat = daemon.cues.theme_category(target_theme)
        toast = f"Theme: {target_theme.replace('_', ' ')}"
        await daemon._push_state(expression="happy", status=toast)
        await daemon._send_toast(toast)
        spoken = toast
        if cat:
            played = await daemon._play_voice_cue(cat, keep_expression=True)
            if not played:
                await daemon._speak_text(toast)
        else:
            await daemon._speak_text(toast)
        return BuddyCommandResult(
            intent="theme_switch", reply=spoken, expression="happy", toast=toast
        )

    # 6. Multi-conversation status report
    if _STATUS_RE.search(text):
        desktop_running = await _fetch_desktop_running_count(daemon)
        summary_info = daemon.state.summarize_all_conversations(extra_running=desktop_running)
        reply = summary_info["summary_text"]
        running_n = int(summary_info["running_count"])
        expr = "working" if running_n > 0 else ("error" if summary_info["error_count"] > 0 else "happy")
        status_label = f"{running_n} active" if running_n > 0 else "All quiet"
        await daemon._push_state(expression=expr, status=status_label)
        await daemon._send_toast(reply)
        await daemon._speak_text(reply)
        return BuddyCommandResult(intent="status", reply=reply, expression=expr, toast=reply)

    # 7. Battery telemetry
    if _BATTERY_RE.search(text):
        pct = daemon.state.device.battery_pct
        charging = daemon.state.device.charging
        if pct is None:
            reply = "I don't have a battery reading yet."
            toast = "Battery unknown"
        else:
            pct_i = int(round(pct))
            if charging:
                reply = f"Battery is at {pct_i} percent and charging."
            else:
                reply = f"Battery is at {pct_i} percent, running on battery."
            toast = f"Battery {pct_i}%"
        await daemon._push_state(expression="happy", status=toast)
        await daemon._send_toast(toast)
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="battery", reply=reply, expression="happy", toast=toast
        )

    # 8. Local time
    if _TIME_RE.search(text):
        clock_str = _format_local_time(now)
        reply = f"It's {clock_str}."
        await daemon._push_state(expression="happy", status=clock_str)
        await daemon._send_toast(clock_str)
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="time", reply=reply, expression="happy", toast=clock_str
        )

    # 9. Buddy toy personality
    if _SLEEP_RE.search(text):
        await daemon._push_state(expression="sleepy", status="Snoozing...")
        await daemon._send_toast("Night night")
        phrase = await daemon._play_buddy_quip("buddy_sleep", fallback="Night night.")
        return BuddyCommandResult(
            intent="sleep", reply=phrase, expression="sleepy", toast="Night night"
        )

    if _WAKE_RE.search(text):
        await daemon._push_state(expression="happy", status="Awake!")
        await daemon._send_toast("Awake!")
        phrase = await daemon._play_buddy_quip("buddy_wake", fallback="I'm up! Wide awake.")
        return BuddyCommandResult(
            intent="wake", reply=phrase, expression="happy", toast="Awake!"
        )

    if _JOKE_RE.search(text):
        await daemon._push_state(expression="happy", status="Joke time!")
        phrase = await daemon._play_buddy_quip(
            "buddy_joke",
            fallback="Why do programmers prefer dark mode? Because light attracts bugs.",
            send_toast=True,
        )
        return BuddyCommandResult(intent="joke", reply=phrase, expression="happy", toast=phrase)

    if _THANKS_RE.search(text):
        await daemon._push_state(expression="happy", status="Happy to help!")
        phrase = await daemon._play_buddy_quip("buddy_thanks", fallback="My pleasure!")
        return BuddyCommandResult(
            intent="thanks", reply=phrase, expression="happy", toast=phrase
        )

    if _HELLO_RE.search(text):
        await daemon._push_state(expression="happy", status="Hello!")
        phrase = await daemon._play_buddy_quip("buddy_hello", fallback="Hello there!")
        return BuddyCommandResult(
            intent="hello", reply=phrase, expression="happy", toast=phrase
        )

    # 10. Unrecognized command in Buddy mode (strictly local, NEVER spawns a conversation!)
    fallback_reply = (
        "I'm in buddy mode. Ask for status, battery, volume, or face — "
        "or say interactive mode to chat."
    )
    await daemon._push_state(expression="idle", status="Buddy mode")
    await daemon._send_toast("Buddy mode")
    await daemon._speak_text(fallback_reply)
    return BuddyCommandResult(
        intent="unknown", reply=fallback_reply, expression="idle", toast="Buddy mode"
    )
