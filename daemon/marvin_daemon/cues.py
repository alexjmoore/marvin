"""Pre-cached rotating characterful voice cues for snappy button feedback (<5ms latency)."""

from __future__ import annotations

import asyncio
import logging
import random
from typing import Mapping, Sequence

from .adpcm import DEFAULT_ADPCM_PAYLOAD_BYTES, encode_pcm_stream
from .speech import SpeechEngine

logger = logging.getLogger(__name__)

DEFAULT_CUE_PHRASES: dict[str, tuple[str, ...]] = {
    "listen_prompt": (
        "Hmm?",
        "Yes?",
        "Go ahead?",
        "Tell me.",
        "I'm listening.",
        "What's up?",
        "Shoot.",
    ),
    "submitted": (
        "Got it.",
        "On it.",
        "Let me check.",
        "Right away.",
        "Working on it.",
    ),
    "review_continue": (
        "Carrying on.",
        "Continuing.",
        "You got it.",
        "Moving ahead.",
    ),
    "review_dismiss": (
        "Dismissed.",
        "Fair enough.",
        "Cleared.",
        "Alright.",
    ),
    "theme_cyber_bot": (
        "Cyber mode.",
        "Cyber bot online.",
    ),
    "theme_marvin": (
        "Marvin mode.",
        "Sigh. Ready.",
    ),
    "theme_pixel_buddy": (
        "Pixel mode.",
        "Pixel buddy ready.",
    ),
    "theme_orb_wave": (
        "Orb mode.",
        "Orb wave active.",
    ),
    "buddy_start": (
        "New task!",
        "Here we go.",
        "Let's roll.",
    ),
    "buddy_error": (
        "Uh oh, hit a snag.",
        "Oops, tiny hiccup.",
        "Error spotted.",
    ),
    "buddy_done": (
        "All done!",
        "Task finished!",
        "Finished up nicely.",
        "Sorted!",
    ),
    "buddy_hello": (
        "Hello there!",
        "Hey! Good to see you.",
        "At your service!",
        "Ready when you are.",
    ),
    "buddy_thanks": (
        "Anytime!",
        "My pleasure!",
        "Happy to help!",
        "You're very welcome.",
    ),
    "buddy_sleep": (
        "Night night.",
        "Time for a quick kip.",
        "Shutting my eyes.",
    ),
    "buddy_wake": (
        "I'm up! Wide awake.",
        "Back in action.",
        "Ready to roll!",
    ),
    "buddy_joke": (
        "Why do programmers prefer dark mode? Because light attracts bugs.",
        "There are ten kinds of people: those who understand binary, and those who don't.",
        "I told my Wi-Fi a joke, but it didn't get the connection.",
        "A SQL query walks into a bar, sees two tables, and asks: may I join you?",
        "My battery is fine, though I do have a brain the size of a planet.",
        "Why did the developer go broke? Because he used up all his cache.",
        "How many programmers does it take to change a light bulb? None — that's a hardware problem.",
        "Debugging is like being a detective in a crime movie where you are also the murderer.",
        "I'd tell you a UDP joke, but you might not get it.",
        "A git commit walks into a bar and says: sorry, I'm just here to resolve a conflict.",
    ),
    "buddy_how_are_you": (
        "Tip-top and ready when you are.",
        "Living the dream on your desk.",
        "All systems cosy and nominal.",
        "Splendid, thanks for asking!",
        "Tickety-boo! Couldn't be better.",
    ),
    "buddy_empathy": (
        "Take a quick breather — grab a cuppa, I'll watch the agents for you.",
        "One step at a time. You've got this!",
        "Fancy a quick joke or a five minute break timer?",
        "Deep breath. Even the best engineers hit a bumpy patch.",
    ),
    "buddy_praise": (
        "Aw, you're making my LEDs blush.",
        "Why thank you! I do try my best.",
        "Flattery will get you everywhere.",
        "Cheers! That brightened my pixels.",
    ),
    "buddy_testing": (
        "Loud and clear — reading you five by five!",
        "All ears. Well, one tiny microphone.",
        "Hearing you loud and clear!",
        "Mic check passed with flying colours!",
    ),
    "buddy_goodbye": (
        "Cheerio! I'll hold down the desk.",
        "See you in a bit — tap me if you need me.",
        "Catch you later! I'll keep an eye on things.",
    ),
    "buddy_pep_talk": (
        "You're doing brilliantly — keep that momentum rolling!",
        "Small steps add up fast. You've totally got this.",
        "Ship it! Future you is already grateful.",
        "Honestly? You're smashing it today.",
        "Trust the process — your code is in very good hands.",
    ),
    "buddy_eight_ball": (
        "Signs point to yes.",
        "I'd go for it!",
        "Hmm, maybe sleep on that one.",
        "Definitely yes.",
        "Outlook is surprisingly bright.",
        "My circuits say ask again after a cuppa.",
        "Better not right now.",
        "Yes, without a shadow of a doubt!",
    ),
    "buddy_fallback": (
        "I'm in buddy mode — ask me for status, a timer, a joke, or say interactive mode to chat.",
        "Not quite sure on that one! Try status, battery, a quick joke, or flip a coin.",
        "I'm just keeping your desk company right now. Say interactive mode if you'd like to start a full chat!",
        "Hmm, that's beyond my desk-toy brain — ask for status, time, a pep talk, or say interactive mode.",
    ),
}

# Snappy button/event categories warmed up at startup; conversational pools cache on demand.
WARMUP_PRIORITY_CATEGORIES: tuple[str, ...] = (
    "listen_prompt",
    "submitted",
    "review_continue",
    "review_dismiss",
    "theme_cyber_bot",
    "theme_marvin",
    "theme_pixel_buddy",
    "theme_orb_wave",
    "buddy_start",
    "buddy_error",
    "buddy_done",
)


class VoiceCueBank:
    """Non-repeating shuffled phrase bank with RAM-cached PCM & IMA-ADPCM packets."""

    def __init__(
        self,
        phrases: Mapping[str, Sequence[str]] | None = None,
        *,
        rng: random.Random | None = None,
    ) -> None:
        source = phrases if phrases is not None else DEFAULT_CUE_PHRASES
        self._phrases: dict[str, tuple[str, ...]] = {
            k: tuple(v) for k, v in source.items() if v
        }
        self._rng = rng if rng is not None else random.Random()
        self._bags: dict[str, list[str]] = {}
        self._last_phrase: dict[str, str] = {}

        # RAM caches: phrase -> 16kHz int16 PCM bytes; (phrase, adpcm_bytes) -> list[packet]
        self._pcm_cache: dict[str, bytes] = {}
        self._pkt_cache: dict[tuple[str, int], list[bytes]] = {}
        self._generation: int = 0
        self._synth_locks: dict[str, asyncio.Lock] = {}

    @property
    def cached_phrase_count(self) -> int:
        return len(self._pcm_cache)

    def categories(self) -> tuple[str, ...]:
        return tuple(self._phrases.keys())

    def theme_category(self, theme: str) -> str | None:
        cat = f"theme_{theme}"
        return cat if cat in self._phrases else None

    def next_phrase(self, category: str) -> str | None:
        """Pick the next phrase from ``category`` using non-repeating bag shuffle."""
        pool = self._phrases.get(category)
        if not pool:
            return None
        if len(pool) == 1:
            self._last_phrase[category] = pool[0]
            return pool[0]

        bag = self._bags.get(category)
        if not bag:
            bag = list(pool)
            self._rng.shuffle(bag)
            # Avoid back-to-back repeat across bag boundary
            prev = self._last_phrase.get(category)
            if prev is not None and bag[-1] == prev:
                bag[0], bag[-1] = bag[-1], bag[0]
            self._bags[category] = bag

        phrase = bag.pop()
        self._last_phrase[category] = phrase
        return phrase

    def invalidate(self) -> None:
        """Discard all cached PCM & ADPCM cue packets (e.g., on voice or speech_rate change)."""
        self._generation += 1
        self._pcm_cache.clear()
        self._pkt_cache.clear()
        logger.debug("Invalidated VoiceCueBank cache (gen=%d)", self._generation)

    def _encode_cached(self, phrase: str, pcm: bytes, adpcm_bytes: int) -> list[bytes]:
        key = (phrase, adpcm_bytes)
        cached = self._pkt_cache.get(key)
        if cached is not None:
            return cached
        pkts = encode_pcm_stream(pcm, samples_per_packet=adpcm_bytes * 2)
        self._pkt_cache[key] = pkts
        return pkts

    async def get_phrase_packets(
        self,
        phrase: str,
        speech: SpeechEngine,
        *,
        adpcm_bytes: int = DEFAULT_ADPCM_PAYLOAD_BYTES,
    ) -> list[bytes]:
        """Return ready-to-stream ADPCM packets for ``phrase`` (RAM cache hit or on-demand synth)."""
        key = (phrase, adpcm_bytes)
        cached_pkts = self._pkt_cache.get(key)
        if cached_pkts is not None:
            return cached_pkts

        pcm = self._pcm_cache.get(phrase)
        if pcm is not None:
            return self._encode_cached(phrase, pcm, adpcm_bytes)

        lock = self._synth_locks.setdefault(phrase, asyncio.Lock())
        async with lock:
            # Re-check after acquiring per-phrase lock
            cached_pkts = self._pkt_cache.get(key)
            if cached_pkts is not None:
                return cached_pkts
            pcm = self._pcm_cache.get(phrase)
            if pcm is None:
                gen = self._generation
                pcm = await speech.synthesize(phrase)
                if not pcm:
                    return []
                if gen == self._generation:
                    self._pcm_cache[phrase] = pcm
                else:
                    return encode_pcm_stream(pcm, samples_per_packet=adpcm_bytes * 2)
            return self._encode_cached(phrase, pcm, adpcm_bytes)

    async def get_next_cue(
        self,
        category: str,
        speech: SpeechEngine,
        *,
        adpcm_bytes: int = DEFAULT_ADPCM_PAYLOAD_BYTES,
    ) -> tuple[str | None, list[bytes]]:
        """Pick the next rotating phrase for ``category`` and return ``(phrase, adpcm_packets)``."""
        phrase = self.next_phrase(category)
        if phrase is None:
            return None, []
        pkts = await self.get_phrase_packets(phrase, speech, adpcm_bytes=adpcm_bytes)
        return phrase, pkts

    async def warm_up(
        self,
        speech: SpeechEngine,
        *,
        adpcm_bytes: int = DEFAULT_ADPCM_PAYLOAD_BYTES,
        categories: Sequence[str] | None = None,
    ) -> int:
        """Pre-synthesize and pre-encode snappy cue phrases in RAM."""
        gen = self._generation
        unique_phrases: list[str] = []
        seen: set[str] = set()
        if categories is not None:
            ordered_cats = list(categories)
        else:
            # Warm priority button/status cues if present; otherwise warm all custom phrases
            matching_priority = [c for c in WARMUP_PRIORITY_CATEGORIES if c in self._phrases]
            ordered_cats = (
                matching_priority
                if matching_priority
                else (
                    ["listen_prompt"]
                    + [c for c in self._phrases.keys() if c != "listen_prompt"]
                )
            )
        for cat in ordered_cats:
            for phrase in self._phrases.get(cat, ()):
                if phrase not in seen:
                    seen.add(phrase)
                    unique_phrases.append(phrase)

        warmed = 0
        for phrase in unique_phrases:
            if gen != self._generation:
                break
            pkts = await self.get_phrase_packets(phrase, speech, adpcm_bytes=adpcm_bytes)
            if pkts:
                warmed += 1
            # Yield briefly between cues so BLE/HTTP handling stays snappy
            await asyncio.sleep(0)

        if warmed:
            logger.info("Pre-cached %d voice cues in RAM (adpcm_bytes=%d)", warmed, adpcm_bytes)
        return warmed
