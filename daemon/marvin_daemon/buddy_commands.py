"""100% local, instant, charming voice commands for Marvin's Desktop Buddy mode.

Never spawns Antigravity conversations or invokes the `agy` CLI.
"""

from __future__ import annotations

import logging
import random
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

_NUMBER_WORDS: dict[str, int] = {
    "a": 1,
    "an": 1,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "fifteen": 15,
    "twenty": 20,
    "twenty-five": 25,
    "thirty": 30,
    "forty": 40,
    "forty-five": 45,
    "fifty": 50,
    "sixty": 60,
}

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

_REPEAT_RE = re.compile(
    r"\b(?:repeat\s+that|say\s+that\s+again|what\s+did\s+you\s+say|come\s+again|pardon)\b",
    re.IGNORECASE,
)
_ANOTHER_RE = re.compile(
    r"^\s*(?:tell\s+me\s+)?(?:another(?:\s+one)?|one\s+more|again)\s*[.!?]*\s*$",
    re.IGNORECASE,
)

_TIMER_CANCEL_RE = re.compile(
    r"\b(?:cancel|stop|clear|delete|kill)\s+(?:the\s+|my\s+)?timer\b",
    re.IGNORECASE,
)
_TIMER_STATUS_RE = re.compile(
    r"\b(?:how\s+much\s+time\s+left|time\s+left|timer\s+status|check\s+(?:the\s+)?timer)\b",
    re.IGNORECASE,
)
_POMODORO_RE = re.compile(r"\b(?:pomodoro|focus\s+timer)\b", re.IGNORECASE)
_TIMER_WORD_RE = re.compile(r"\btimer\b", re.IGNORECASE)
_DURATION_RE = re.compile(
    r"\b(\d+(?:\.\d+)?|a|an|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|fifteen|twenty-five|twenty|thirty|forty-five|forty|fifty|sixty)\s*"
    r"(seconds?|secs?|minutes?|mins?|hours?|hrs?)\b",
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
_THEME_CONTEXT_RE = re.compile(
    r"\b(?:theme|face|mode|character|style|switch|change|use)\b", re.IGNORECASE
)

_LAST_UPDATE_RE = re.compile(
    r"\b(?:what\s+finished|last\s+update|anything\s+new|what\s+completed|latest\s+update)\b",
    re.IGNORECASE,
)
_HOW_ARE_YOU_RE = re.compile(
    r"\b(?:how\s+are\s+you|how'?s\s+it\s+going|hows\s+it\s+going|you\s+okay|"
    r"are\s+you\s+okay|doing\s+alright|how\s+do\s+you\s+feel)\b",
    re.IGNORECASE,
)
_STATUS_RE = re.compile(
    r"\b(?:status|update|report|what'?s\s+happening|what\s+are\s+you\s+doing|"
    r"tasks?|progress|anything\s+running)\b",
    re.IGNORECASE,
)
_BATTERY_RE = re.compile(r"\b(?:battery|power|charge|charging)\b", re.IGNORECASE)
_DATE_RE = re.compile(
    r"\b(?:what\s+day|what'?s\s+the\s+date|today'?s\s+date|what\s+date)\b",
    re.IGNORECASE,
)
_TIME_RE = re.compile(r"\b(?:what\s+time|the\s+time|time\s+is\s+it|clock)\b", re.IGNORECASE)

_COIN_RE = re.compile(r"\b(?:flip\s+a\s+coin|toss\s+a\s+coin|heads\s+or\s+tails)\b", re.IGNORECASE)
_DICE_RE = re.compile(
    r"\b(?:roll\s+(?:a\s+)?(?:dice|die|d\s*(\d+))|d(\d+)\s+roll)\b",
    re.IGNORECASE,
)
_EIGHT_BALL_RE = re.compile(
    r"\b(?:yes\s+or\s+no|should\s+i\b|magic\s+(?:eight|8)\s*ball|(?:eight|8)\s*ball)\b",
    re.IGNORECASE,
)
_PEP_TALK_RE = re.compile(
    r"\b(?:pep\s+talk|compliment\s+me|motivate\s+me|encourage\s+me|hype\s+me\s+up)\b",
    re.IGNORECASE,
)
_WHO_ARE_YOU_RE = re.compile(
    r"\b(?:who\s+are\s+you|what'?s\s+your\s+name|what\s+can\s+you\s+do|^help$|\bhelp\s+me\b)\b",
    re.IGNORECASE,
)
_EMPATHY_RE = re.compile(
    r"\b(?:i'?m\s+(?:so\s+)?(?:tired|stressed|stuck|bored|exhausted|overwhelmed|frustrated)|"
    r"i\s+am\s+(?:so\s+)?(?:tired|stressed|stuck|bored|exhausted|frustrated)|"
    r"rough\s+day|long\s+day|feeling\s+(?:tired|stressed|stuck|down))\b",
    re.IGNORECASE,
)
_TESTING_RE = re.compile(
    r"\b(?:can\s+you\s+hear\s+me|are\s+you\s+listening|mic\s+check|testing|test\s+test)\b",
    re.IGNORECASE,
)
_PRAISE_RE = re.compile(
    r"\b(?:you'?re\s+(?:so\s+)?(?:cute|adorable|awesome|great|the\s+best|brilliant|lovely)|"
    r"love\s+(?:it|you)|so\s+cute|good\s+bot|good\s+buddy)\b",
    re.IGNORECASE,
)
_GOODBYE_RE = re.compile(
    r"\b(?:good\s*bye|bye\b|see\s+(?:you|ya)(?:\s+later)?|catch\s+you\s+later|cheerio)\b",
    re.IGNORECASE,
)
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
_GOOD_MORNING_RE = re.compile(r"\bgood\s+morning\b", re.IGNORECASE)
_GOOD_AFTERNOON_RE = re.compile(r"\bgood\s+afternoon\b", re.IGNORECASE)
_GOOD_EVENING_RE = re.compile(r"\bgood\s+evening\b", re.IGNORECASE)
_HELLO_RE = re.compile(r"\b(?:hello|hi|hey|howdy)\b", re.IGNORECASE)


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


def _format_local_date(now: datetime | None = None) -> str:
    dt = now if now is not None else datetime.now()
    return f"{dt.strftime('%A')}, {dt.strftime('%B')} {dt.day}"


def _format_duration_human(seconds: float) -> str:
    total = max(1, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    parts: list[str] = []
    if hours:
        parts.append(f"{hours} {'hour' if hours == 1 else 'hours'}")
    if minutes:
        parts.append(f"{minutes} {'minute' if minutes == 1 else 'minutes'}")
    if secs and not hours:
        parts.append(f"{secs} {'second' if secs == 1 else 'seconds'}")
    return " and ".join(parts) if parts else "1 second"


def _parse_timer_duration(text: str) -> tuple[float, str] | None:
    if re.search(r"\bhalf\s+a\s+minute\b", text, re.IGNORECASE):
        return 30.0, "30 second"
    match = _DURATION_RE.search(text)
    if not match:
        if re.search(r"\bbreak\s+timer\b", text, re.IGNORECASE):
            return 300.0, "5 minute break"
        return None
    raw_num = match.group(1).lower()
    raw_unit = match.group(2).lower()
    if raw_num in _NUMBER_WORDS:
        amount = float(_NUMBER_WORDS[raw_num])
    else:
        amount = float(raw_num)
    if amount <= 0:
        return None

    if raw_unit.startswith("h"):
        dur_s = amount * 3600.0
        unit_label = "hour"
    elif raw_unit.startswith("m"):
        dur_s = amount * 60.0
        unit_label = "minute"
    else:
        dur_s = amount
        unit_label = "second"

    # Clamp to sensible desk timer range (1s .. 4 hours)
    dur_s = max(1.0, min(4.0 * 3600.0, dur_s))
    num_str = str(int(amount)) if amount.is_integer() else f"{amount:g}"
    return dur_s, f"{num_str} {unit_label}"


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


async def _run_joke(daemon: "MarvinDaemon") -> BuddyCommandResult:
    daemon.state.last_buddy_topic = "joke"
    await daemon._push_state(expression="happy", status="Joke time!")
    phrase = await daemon._play_buddy_quip(
        "buddy_joke",
        fallback="Why do programmers prefer dark mode? Because light attracts bugs.",
        send_toast=True,
    )
    return BuddyCommandResult(intent="joke", reply=phrase, expression="happy", toast=phrase)


async def _run_pep_talk(daemon: "MarvinDaemon") -> BuddyCommandResult:
    daemon.state.last_buddy_topic = "pep_talk"
    await daemon._push_state(expression="happy", status="You've got this!")
    phrase = await daemon._play_buddy_quip(
        "buddy_pep_talk",
        fallback="You're doing brilliantly — keep that momentum rolling!",
        send_toast=True,
    )
    return BuddyCommandResult(intent="pep_talk", reply=phrase, expression="happy", toast=phrase)


async def _run_eight_ball(daemon: "MarvinDaemon") -> BuddyCommandResult:
    daemon.state.last_buddy_topic = "eight_ball"
    await daemon._push_state(expression="happy", status="Magic 8-ball")
    phrase = await daemon._play_buddy_quip(
        "buddy_eight_ball",
        fallback="Signs point to yes.",
        send_toast=True,
    )
    return BuddyCommandResult(
        intent="eight_ball", reply=phrase, expression="happy", toast=phrase
    )


async def _run_coin_flip(
    daemon: "MarvinDaemon", *, rng: random.Random | None = None
) -> BuddyCommandResult:
    daemon.state.last_buddy_topic = "coin"
    picker = rng if rng is not None else random
    side = picker.choice(["Heads", "Tails"])
    reply = f"{side}!"
    await daemon._push_state(expression="happy", status=reply)
    await daemon._send_toast(reply)
    await daemon._speak_text(reply)
    return BuddyCommandResult(intent="coin_flip", reply=reply, expression="happy", toast=reply)


async def _run_dice_roll(
    daemon: "MarvinDaemon", sides: int = 6, *, rng: random.Random | None = None
) -> BuddyCommandResult:
    daemon.state.last_buddy_topic = "dice"
    clamped = max(2, min(1000, int(sides)))
    picker = rng if rng is not None else random
    roll = picker.randint(1, clamped)
    reply = f"You rolled a {roll}!" if clamped == 6 else f"You rolled a {roll} on a d{clamped}!"
    toast = f"Rolled {roll} (d{clamped})"
    await daemon._push_state(expression="happy", status=toast)
    await daemon._send_toast(toast)
    await daemon._speak_text(reply)
    return BuddyCommandResult(intent="dice_roll", reply=reply, expression="happy", toast=toast)


async def handle_buddy_command(
    transcript: str,
    daemon: "MarvinDaemon",
    *,
    now: datetime | None = None,
    rng: random.Random | None = None,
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

    # 2. Short-term memory follow-ups: "repeat that" / "another one"
    if _REPEAT_RE.search(text):
        prev = daemon.state.last_spoken_text.strip()
        reply = prev if prev else "I haven't said anything yet!"
        await daemon._push_state(expression="happy", status="Repeating")
        await daemon._send_toast(reply)
        await daemon._speak_text(reply)
        return BuddyCommandResult(intent="repeat", reply=reply, expression="happy", toast=reply)

    if _ANOTHER_RE.match(text):
        topic = daemon.state.last_buddy_topic
        if topic == "joke":
            return await _run_joke(daemon)
        if topic == "pep_talk":
            return await _run_pep_talk(daemon)
        if topic == "eight_ball":
            return await _run_eight_ball(daemon)
        if topic == "coin":
            return await _run_coin_flip(daemon, rng=rng)
        if topic == "dice":
            return await _run_dice_roll(daemon, sides=6, rng=rng)
        return await _run_joke(daemon)

    # 3. Local Desk Timers (cancel -> status -> pomodoro -> set timer)
    if _TIMER_CANCEL_RE.search(text):
        cancelled = daemon.cancel_desk_timer()
        daemon.state.last_buddy_topic = "timer"
        if cancelled is not None:
            reply = f"Cancelled your {cancelled.label} timer."
            toast = "Timer cancelled"
        else:
            reply = "No timer is running right now."
            toast = "No timer"
        await daemon._push_state(expression="idle", status=toast)
        await daemon._send_toast(toast)
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="timer_cancel", reply=reply, expression="idle", toast=toast
        )

    if _TIMER_STATUS_RE.search(text):
        timer = daemon.state.active_timer
        daemon.state.last_buddy_topic = "timer"
        if timer is not None and timer.remaining_seconds() > 0:
            rem = _format_duration_human(timer.remaining_seconds())
            reply = f"{rem} left on your {timer.label} timer."
            toast = f"{rem} left"
            expr = "happy"
        else:
            reply = "No timer is running right now."
            toast = "No timer"
            expr = "idle"
        await daemon._push_state(expression=expr, status=toast)
        await daemon._send_toast(toast)
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="timer_status", reply=reply, expression=expr, toast=toast
        )

    if _POMODORO_RE.search(text):
        daemon.start_desk_timer(25 * 60.0, "Pomodoro")
        daemon.state.last_buddy_topic = "timer"
        reply = "Pomodoro started! 25 minutes on the clock."
        toast = "Pomodoro: 25m"
        await daemon._push_state(expression="happy", status=toast)
        await daemon._send_toast(toast)
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="timer_set", reply=reply, expression="happy", toast=toast
        )

    if _TIMER_WORD_RE.search(text):
        parsed_dur = _parse_timer_duration(text)
        if parsed_dur is not None:
            dur_s, label = parsed_dur
            daemon.start_desk_timer(dur_s, label)
            daemon.state.last_buddy_topic = "timer"
            reply = f"Timer set for {_format_duration_human(dur_s)}."
            toast = f"Timer: {label}"
            await daemon._push_state(expression="happy", status=toast)
            await daemon._send_toast(toast)
            await daemon._speak_text(reply)
            return BuddyCommandResult(
                intent="timer_set", reply=reply, expression="happy", toast=toast
            )

    # 4. Mute / Unmute (check unmute first!)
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

    # 5. Volume controls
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

    # 6. Brightness & auto-rotate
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

    # 7. Face themes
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

    # 8. Last update / What finished
    if _LAST_UPDATE_RE.search(text):
        daemon.state.last_buddy_topic = "status"
        latest = daemon.state.latest_finished_conversation()
        if latest is None:
            reply = "Nothing has finished recently."
            expr = "idle"
        else:
            ws = latest.workspace_name or "your workspace"
            if latest.last_summary:
                reply = f"Most recently in {ws}: {latest.last_summary}"
            elif latest.status == "error":
                reply = f"The last task in {ws} hit a snag."
            else:
                reply = f"The last task in {ws} finished cleanly."
            expr = "error" if latest.status == "error" else "happy"
        await daemon._push_state(expression=expr, status="Last update")
        await daemon._send_toast(reply)
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="last_update", reply=reply, expression=expr, toast=reply
        )

    # 9. Mood-aware "How are you?" check-in
    if _HOW_ARE_YOU_RE.search(text):
        daemon.state.last_buddy_topic = "how_are_you"
        pct = daemon.state.device.battery_pct
        charging = daemon.state.device.charging
        running = daemon.state.running_conversations()
        if pct is not None and pct <= 20.0 and not charging:
            reply = (
                f"Feeling a bit peckish — my battery is down to {int(round(pct))} percent! "
                "A quick plug-in would be lovely."
            )
            expr = "sleepy"
            await daemon._push_state(expression=expr, status=f"Battery {int(round(pct))}%")
            await daemon._send_toast(reply)
            await daemon._speak_text(reply)
        elif running:
            n = len(running)
            ws = running[0].workspace_name
            where = f" in {ws}" if (n == 1 and ws) else ""
            reply = (
                f"Busy keeping an eye on {n} active {'task' if n == 1 else 'tasks'}{where}! "
                "Everything's ticking along nicely."
            )
            expr = "working"
            await daemon._push_state(expression=expr, status=f"{n} active")
            await daemon._send_toast(reply)
            await daemon._speak_text(reply)
        else:
            expr = "happy"
            await daemon._push_state(expression=expr, status="Splendid!")
            reply = await daemon._play_buddy_quip(
                "buddy_how_are_you",
                fallback="Tip-top and ready when you are.",
                send_toast=True,
            )
        return BuddyCommandResult(
            intent="how_are_you", reply=reply, expression=expr, toast=reply
        )

    # 10. Multi-conversation status report
    if _STATUS_RE.search(text):
        daemon.state.last_buddy_topic = "status"
        desktop_running = await _fetch_desktop_running_count(daemon)
        summary_info = daemon.state.summarize_all_conversations(extra_running=desktop_running)
        reply = summary_info["summary_text"]
        running_n = int(summary_info["running_count"])
        expr = (
            "working"
            if running_n > 0
            else ("error" if summary_info["error_count"] > 0 else "happy")
        )
        status_label = f"{running_n} active" if running_n > 0 else "All quiet"
        await daemon._push_state(expression=expr, status=status_label)
        await daemon._send_toast(reply)
        await daemon._speak_text(reply)
        return BuddyCommandResult(intent="status", reply=reply, expression=expr, toast=reply)

    # 11. Battery telemetry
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

    # 12. Date & Day / Local Time
    if _DATE_RE.search(text):
        date_str = _format_local_date(now)
        reply = f"It's {date_str}."
        await daemon._push_state(expression="happy", status=date_str)
        await daemon._send_toast(date_str)
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="date", reply=reply, expression="happy", toast=date_str
        )

    if _TIME_RE.search(text):
        clock_str = _format_local_time(now)
        reply = f"It's {clock_str}."
        await daemon._push_state(expression="happy", status=clock_str)
        await daemon._send_toast(clock_str)
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="time", reply=reply, expression="happy", toast=clock_str
        )

    # 13. Desk-toy mini-games & decisions
    if _COIN_RE.search(text):
        return await _run_coin_flip(daemon, rng=rng)

    dice_match = _DICE_RE.search(text)
    if dice_match:
        sides_str = dice_match.group(1) or dice_match.group(2)
        sides = int(sides_str) if sides_str else 6
        return await _run_dice_roll(daemon, sides=sides, rng=rng)

    if _EIGHT_BALL_RE.search(text):
        return await _run_eight_ball(daemon)

    if _PEP_TALK_RE.search(text):
        return await _run_pep_talk(daemon)

    # 14. Who are you / Help
    if _WHO_ARE_YOU_RE.search(text):
        reply = (
            "I'm Marvin, your desk buddy! Ask me for status, a timer, the time, a joke, "
            "a coin flip, or say interactive mode to chat."
        )
        await daemon._push_state(expression="happy", status="I'm Marvin!")
        await daemon._send_toast("I'm Marvin!")
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="who_are_you", reply=reply, expression="happy", toast="I'm Marvin!"
        )

    # 15. Empathy, mic check, praise, goodbye, sleep/wake, joke, thanks, greetings
    if _EMPATHY_RE.search(text):
        daemon.state.last_buddy_topic = "empathy"
        await daemon._push_state(expression="happy", status="You've got this!")
        phrase = await daemon._play_buddy_quip(
            "buddy_empathy",
            fallback="Take a quick breather — grab a cuppa, I'll watch the agents for you.",
            send_toast=True,
        )
        return BuddyCommandResult(intent="empathy", reply=phrase, expression="happy", toast=phrase)

    if _TESTING_RE.search(text):
        await daemon._push_state(expression="happy", status="Loud & clear!")
        phrase = await daemon._play_buddy_quip(
            "buddy_testing",
            fallback="Loud and clear — reading you five by five!",
            send_toast=True,
        )
        return BuddyCommandResult(intent="testing", reply=phrase, expression="happy", toast=phrase)

    if _PRAISE_RE.search(text):
        await daemon._push_state(expression="happy", status="Aww, thanks!")
        phrase = await daemon._play_buddy_quip(
            "buddy_praise",
            fallback="Aw, you're making my LEDs blush.",
            send_toast=True,
        )
        return BuddyCommandResult(intent="praise", reply=phrase, expression="happy", toast=phrase)

    if _GOODBYE_RE.search(text):
        await daemon._push_state(expression="idle", status="Cheerio!")
        phrase = await daemon._play_buddy_quip(
            "buddy_goodbye",
            fallback="Cheerio! I'll hold down the desk.",
            send_toast=True,
        )
        return BuddyCommandResult(intent="goodbye", reply=phrase, expression="idle", toast=phrase)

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
        return await _run_joke(daemon)

    if _THANKS_RE.search(text):
        await daemon._push_state(expression="happy", status="Happy to help!")
        phrase = await daemon._play_buddy_quip("buddy_thanks", fallback="My pleasure!")
        return BuddyCommandResult(
            intent="thanks", reply=phrase, expression="happy", toast=phrase
        )

    if _GOOD_MORNING_RE.search(text):
        reply = "Good morning! Ready to tackle the day?"
        await daemon._push_state(expression="happy", status="Good morning!")
        await daemon._send_toast("Good morning!")
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="greeting_morning", reply=reply, expression="happy", toast="Good morning!"
        )

    if _GOOD_AFTERNOON_RE.search(text):
        reply = "Good afternoon! Hope the day's treating you well."
        await daemon._push_state(expression="happy", status="Good afternoon!")
        await daemon._send_toast("Good afternoon!")
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="greeting_afternoon", reply=reply, expression="happy", toast="Good afternoon!"
        )

    if _GOOD_EVENING_RE.search(text):
        reply = "Good evening! Keeping the desk cosy for you."
        await daemon._push_state(expression="happy", status="Good evening!")
        await daemon._send_toast("Good evening!")
        await daemon._speak_text(reply)
        return BuddyCommandResult(
            intent="greeting_evening", reply=reply, expression="happy", toast="Good evening!"
        )

    if _HELLO_RE.search(text):
        await daemon._push_state(expression="happy", status="Hello!")
        phrase = await daemon._play_buddy_quip("buddy_hello", fallback="Hello there!")
        return BuddyCommandResult(
            intent="hello", reply=phrase, expression="happy", toast=phrase
        )

    # 16. Warm, varied fallback in Buddy mode (strictly local, NEVER spawns a conversation!)
    await daemon._push_state(expression="idle", status="Buddy mode")
    await daemon._send_toast("Buddy mode")
    fallback_reply = await daemon._play_buddy_quip(
        "buddy_fallback",
        fallback=(
            "I'm in buddy mode — ask me for status, a timer, a joke, "
            "or say interactive mode to chat."
        ),
    )
    return BuddyCommandResult(
        intent="unknown", reply=fallback_reply, expression="idle", toast="Buddy mode"
    )
