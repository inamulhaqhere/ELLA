"""Voice output: ElevenLabs first, MiniMax second, browser speech as the floor.

Keys never reach the browser; the HUD asks this module for audio bytes.
Presets carry the character (night = low, slow, breathy; warm; studio; playful)
and are translated per provider, because each one exposes emotion differently.

Env:
  ELLA_ELEVEN_KEY     ElevenLabs API key (also read as ELEVEN_LABS_KEY)
  ELLA_ELEVEN_VOICE   voice id (default: a soft female premade voice)
  ELLA_MINIMAX_KEY    MiniMax API key
  ELLA_MINIMAX_GROUP  MiniMax group id (required by their endpoint)
  ELLA_MINIMAX_VOICE  voice id (default: a soft female premade voice)
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import struct
import time
from dataclasses import dataclass, field, replace
from typing import Any

import httpx


@dataclass(frozen=True)
class Preset:
    stability: float
    similarity: float
    style: float
    speed: float
    pitch: int
    volume: float
    emotion: list[str] = field(default_factory=list)
    voice: str = ""
    softening: float = 0.0   # 0..1, how close and gentle this line is said
    said: str = ""           # the client's own word for the feeling, before mapping
    clause_pitch: float = 0.0  # the clause's own lift, semitones, before the height
    clause_breath: float = 0.0  # the clause's own closeness, 0..1, as shaped
    base: str = ""  # the character's own feeling, for a line that carries none
    gemini_voice: str = ""  # Gemini prebuilt voice for this character, when no env override is set


@dataclass(frozen=True)
class Delivery:
    """How one clause is said, sent by the client beside the text.

    A preset is the mood for the whole reply; this is the per-clause layer on top
    of it — the browser shapes pace/pitch/breath clause by clause so a question
    lifts and a closing line softens, and without these fields the server voice
    ignores all of it and answers in one flat tone.
    """
    pace: float = 1.0        # 0.6..1.4 multiplier
    pitch: float = 0.0       # semitones, -6..6
    intensity: float | None = None  # 0..1, None keeps the preset's style
    breath: float = 0.0      # 0..1, lowers stability
    voice: str = ""          # explicit voice id; empty = provider env default
    emotion: str = ""        # per-clause feeling; empty keeps the preset's


@dataclass(frozen=True)
class Context:
    """The clauses on either side of this one.

    ElevenLabs conditions a request on the text around it; without that every
    clause starts from silence and a split answer sounds assembled from pieces.
    """
    previous: str = ""
    next: str = ""


# A bracketed tag is a direction for v3/v4 and four spoken syllables for every
# older model, so it is kept only where it is understood.
TAG_MODELS = ("eleven_v3", "eleven_v4")
SUPPORTED_TAGS = frozenset({
    "laughs", "laughs harder", "starts laughing", "wheezing", "whispers", "shouts",
    "sighs", "exhales", "exhales sharply", "gasps", "clears throat", "snorts",
    "sarcastic", "curious", "excited", "happy", "sad", "angry", "crying",
    "mischievously", "softly", "rushed", "drawn out", "thoughtful", "surprised",
    "chuckles", "pause", "short pause", "long pause",
})
_TAG = re.compile(r"\[([^\[\]]{1,40})\]")

# A number as written, commas included, and the two groupings a person means:
# English 1,000,000 and Indian 1,00,000. Anything else ("12,30") keeps its comma.
_NUMBER = re.compile(r"(?<![\d.])\d[\d,]*(?:\.\d+)?(?![\d])")
_GROUP_EN = re.compile(r"\d{1,3}(?:,\d{3})+")
_GROUP_IN = re.compile(r"\d{1,2}(?:,\d{2})*,\d{3}")


def _ungroup(m: "re.Match[str]") -> str:
    """Drop the commas that are grouping, and only those."""
    num = m.group(0)
    if "," not in num:
        return num
    whole = num.split(".")[0]
    if _GROUP_EN.fullmatch(whole) or _GROUP_IN.fullmatch(whole):
        return num.replace(",", "")
    return num


_MONTHS = ("January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December")

# A word that carries its feeling on its own: one hit is the whole story, not a
# lucky word inside a list. Anything else still needs the two-point floor.
SELF_SUFFICIENT = frozenset({"apologetic"})


def _month_name(value: str) -> str | None:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return _MONTHS[n - 1] if 1 <= n <= 12 else None


# The fractions a person writes in a recipe, and how they are said. Anything
# else with a slash ("5/12", "and/or") is left alone.
_FRACTIONS = {
    "1/2": "half", "1/4": "a quarter", "3/4": "three quarters",
    "1/3": "a third", "2/3": "two thirds", "1/8": "an eighth", "3/8": "three eighths",
}


def _fraction(m: "re.Match[str]") -> str:
    return _FRACTIONS.get(m.group(0), m.group(0))


def _date_dmy(m: "re.Match[str]") -> str:
    """15/12/2026 → 15 December 2026 (India writes the day first)."""
    day, month, year = m.group(1), m.group(2), m.group(3)
    name = _month_name(month)
    return f"{int(day)} {name} {year}" if name else m.group(0)


def _date_ymd(m: "re.Match[str]") -> str:
    """2026-12-15 → 15 December 2026."""
    year, month, day = m.group(1), m.group(2), m.group(3)
    name = _month_name(month)
    return f"{int(day)} {name} {year}" if name else m.group(0)


_FENCE = re.compile(r"```[\s\S]*?```")
_CODE = re.compile(r"`([^`]+)`")
_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_BOLD = re.compile(r"\*\*([^*]+)\*\*")
_STAR_EM = re.compile(r"(^|\s)[*_]{1,2}([^*_]+)[*_]{1,2}(?=\s|$)")
_HEADING = re.compile(r"^#{1,6}\s+", re.M)
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+", re.M)
# A markdown table read aloud is "pipe Naam pipe Kaam pipe": the separator row
# becomes silence and a data row becomes its cells, comma-separated.
_TABLE_RULE = re.compile(r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-*:?\s*$", re.M)
_TABLE_ROW = re.compile(r"^\s*\|(.+)\|\s*$", re.M)
_URL = re.compile(r"https?://\S+", re.I)
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F]")
_FILE = re.compile(
    r"\b([\w-]+)\.(js|ts|tsx|jsx|py|json|md|css|html|sh|yml|yaml|sql|toml|env|lock|txt|png|jpg|svg)\b",
    re.I)
_SNAKE = re.compile(r"([A-Za-z0-9])_+([A-Za-z0-9])")
_CAMEL = re.compile(r"([a-z])([A-Z])")
# A known acronym is said, not read as a word: the panel's ACRONYMS, verbatim
# and in its order of rules (camelCase, then this, then the plural `s`).
ACRONYMS = {
    "api": "A P I", "cli": "C L I", "url": "U R L", "http": "H T T P",
    "https": "H T T P S", "json": "json", "sql": "sequel", "yaml": "yaml",
    "ssh": "S S H", "sdk": "S D K", "cpu": "C P U", "gpu": "G P U", "ram": "ram",
    "ui": "U I", "ux": "U X", "db": "database", "llm": "L L M", "tts": "T T S",
    "stt": "speech to text", "jwt": "J W T", "dns": "D N S", "ci": "C I",
    "cd": "C D", "aws": "A W S", "npm": "N P M", "os": "O S", "id": "I D",
    "uuid": "U U I D", "grep": "grep", "regex": "regex", "env": "environment",
}
_ACRONYM = re.compile(r"\b([A-Za-z]{2,6})s?\b")


def _acronym(m: re.Match) -> str:
    word = m.group(1)
    hit = ACRONYMS.get(word.lower())
    if not hit:
        return m.group(0)
    plural = m.group(0).endswith("s") and not word.endswith("s")
    return f"{hit}s" if plural else hit
# A home path is a place, not symbols: the clients say "your project folder" and
# this layer alone read "~/ella/app.js" as "tilde slash ell a slash app dot js".
_HOME = re.compile(r"~/(?:[\w.-]+/)*[\w.-]*")
# A file path with folders keeps its separators spoken: both clients say
# "js slash voice dot js", this layer dropped the "slash" between the folders.
_DIR_FILE = re.compile(r"\b((?:[\w.-]+/)+)([\w-]+)\.(js|ts|tsx|jsx|py|json|md|css|html|sh|yml|yaml|sql|toml|env|lock|txt|png|jpg|svg)\b", re.I)


def speakable(text: str) -> str:
    """What a voice should say out loud, not what a screen should show.

    A panel turn is spoken through js/voice.js, which strips markdown before it
    asks for audio; the HUD and any other caller hand this server the raw text.
    Without the same cleaning a model reads "**Done**", `backticks` and emoji
    out loud. Mirrors spokenText() so both paths sound alike, and is idempotent.
    """
    s = str(text or "")
    s = _FENCE.sub(" ", s)
    s = _TABLE_RULE.sub(" ", s)
    s = _TABLE_ROW.sub(lambda m: ", ".join(c.strip() for c in m.group(1).split("|") if c.strip()), s)
    s = _CODE.sub(r"\1", s)
    s = _MD_LINK.sub(r"\1", s)
    s = _BOLD.sub(r"\1", s)
    s = _STAR_EM.sub(r"\1\2", s)
    s = _HEADING.sub("", s)
    s = _BULLET.sub("", s)
    s = _URL.sub("a link", s)
    s = _EMOJI.sub(" ", s)
    s = _HOME.sub("your project folder", s)
    s = _DIR_FILE.sub(lambda m: " slash ".join(m.group(1).rstrip("/").split("/")) + f" slash {m.group(2)} dot {m.group(3)}", s)
    s = _FILE.sub(r"\1 dot \2", s)
    s = _SNAKE.sub(r"\1 \2", s)
    s = _SNAKE.sub(r"\1 \2", s)
    # Two words written as one: the panel splits camelCase, then reads a known
    # acronym as letters ("use State", "A P I"). This side had the snake rule
    # alone, so "useState" stayed one run and "api" / "db" / "env" went to the
    # voice as words — "appy" for an API, "db" for a database.
    s = _CAMEL.sub(r"\1 \2", s)
    s = _ACRONYM.sub(_acronym, s)
    # "&&" became "and and": the single-ampersand rule matched one at a time, so a
    # shell command was said with a stutter. The pair is taken before it.
    s = s.replace("&&", " and ")
    s = re.sub(r"\s*&\s*", " and ", s)
    s = s.replace("→", " to ").replace("->", " to ")
    s = s.replace("≥", " at least ").replace("≤", " at most ").replace("≈", " about ")
    # A doubled sign ("100%%") left the second "%" behind: "100 percent%". The run
    # is one sign before the number is read.
    s = re.sub(r"%+", "%", s)
    s = re.sub(r"(\d)\s*%", r"\1 percent", s)
    # Money said as words: an engine reads "₹" and a trailing "$" as nothing or
    # as a stray symbol, so "₹500 bache hain" lost the unit and "5$" lost the
    # number's sense. The symbol goes after the amount, before any suffix.
    s = re.sub(r"₹\s*(\d[\d,]*(?:\.\d+)?)", r"\1 rupees", s)
    # A date written the way this house writes it ("15/12/2026", "2026-12-15")
    # was read as three numbers and two slashes. India writes day first.
    s = re.sub(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", _date_dmy, s)
    s = re.sub(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", _date_ymd, s)
    # And with dots ("05.12.2026"), the form this house writes by hand. Three
    # parts with a four-digit year is never a decimal; a plain "5.12" stays one.
    s = re.sub(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b", _date_dmy, s)
    # A clock time with a dot ("12.30 baje") is a time, not a decimal.
    s = re.sub(r"\b(\d{1,2})\.(\d{2})(?=\s*(?:baje|bje|am|pm)\b)", r"\1:\2 ", s, flags=re.I)
    # A range between small numbers ("2-3 din", "50-60 log") is spoken as a
    # range; a dash inside a longer number (a phone, an ISO date already above)
    # is left alone.
    s = re.sub(r"\b(\d{1,3})[-–](\d{1,3})\b", r"\1 se \2", s)
    # Arithmetic between digits is said as arithmetic: an engine reads "5*3 = 15"
    # as "five asterisk three equals fifteen" at best.
    s = re.sub(r"(?<=\d)\s*[x*×]\s*(?=\d)", " times ", s)
    s = re.sub(r"(?<=\d)\s*=\s*(?=\d)", " equals ", s)
    # A plus sign is speech too: both clients turned "50+ log" and "a+b" into
    # " plus " and the server left the mark for the engine to skip.
    s = re.sub(r"\s*\+\s*", " plus ", s)
    # "Suno!!" and "kya hua???" read as emphasis at best and as extra marks at
    # worst: one mark carries the same feeling.
    s = re.sub(r"([!?])\1+", r"\1", s)
    # The written abbreviations: "Rs 500", "Rs.500" and "INR 250" were left for
    # the engine, which spells out "Rs" or drops it. A person says the amount.
    s = re.sub(r"\b(?:Rs\.?|INR)\s*(\d[\d,]*(?:\.\d+)?)", r"\1 rupees", s, flags=re.I)
    s = re.sub(r"€\s*(\d[\d,]*(?:\.\d+)?)", r"\1 euros", s)
    s = re.sub(r"\$\s*(\d[\d,]*(?:\.\d+)?)", r"\1 dollars", s)
    s = re.sub(r"(\d[\d,]*(?:\.\d+)?)\s*\$", r"\1 dollars", s)
    # A run of dots ("aa......... phir") is one pause, not a longer silence or a
    # string of dots read as letters. "1.5" keeps its single dot.
    s = re.sub(r"\s*(?:\.{2,}|…)\s*(?:(?:\.{2,}|…)\s*)*", "… ", s)
    # An amount grouped the Indian way ("₹1,00,000", "2,50,000 log") was left to
    # the engine, which takes each comma as a pause: "one, zero zero, zero zero
    # zero". Only a real grouping is joined — English 1,000,000 or Indian
    # 1,00,000 — so an ambiguous "12,30" keeps its comma.
    s = _NUMBER.sub(_ungroup, s)
    # A unit written against the number ("3km", "4GB", "250ml") is spelled out
    # letter by letter by some engines; one space makes it a unit again.
    s = re.sub(r"(?<=\d)\s*(km|cm|mm|kg|mg|ml|GB|MB|KB|TB|GBps|mbps|ms|hrs?|mins?|secs?)\b",
               r" \1", s, flags=re.I)
    # A degree is a word, not a symbol: "25°C" would be read "25 C".
    s = re.sub(r"(?<=\d)\s*°\s*C\b", " degrees celsius", s, flags=re.I)
    s = re.sub(r"(?<=\d)\s*°\s*F\b", " degrees fahrenheit", s, flags=re.I)
    # A recipe amount ("1/2 cup chai") is read "one slash two". Only the common
    # fractions are words — "5/12" stays, because in this house that is a date
    # (day/month), not five twelfths.
    s = re.sub(r"(?<![\d/.])(1/2|1/4|3/4|1/3|2/3|1/8|3/8)(?![\d/.])", _fraction, s)
    s = re.sub(r"\s+([,.;:!?…])", r"\1", s)
    return re.sub(r"\s{2,}", " ", s).strip()


def strip_tags(text: str) -> str:
    """Drop bracketed tags and the space they leave behind."""
    out = _TAG.sub(" ", text or "")
    return re.sub(r"\s{2,}", " ", out).strip()


def known_tags(text: str) -> list[str]:
    return [t.strip().lower() for t in _TAG.findall(text or "")
            if t.strip().lower() in SUPPORTED_TAGS]


def is_tag_model(model: str) -> bool:
    return any((model or "").lower().startswith(m) for m in TAG_MODELS)


def for_model(text: str, model: str) -> str:
    """Keep audio tags only where the model reads them as direction."""
    return text if is_tag_model(model) else strip_tags(text)


def stability_for_model(value: float, model: str) -> float:
    """The stability this model actually acts on.

    v3/v4 are tuned around three points: 0.0 creative, 0.5 natural, 1.0 robust.
    A number in between is accepted and read as neither, so the expressive
    characters (night, playful, warm) landed near "natural" and lost the
    variation the preset was chosen for. Below half is expressive on v3, so it
    goes to creative.
    """
    v = float(value)
    if not is_tag_model(model):
        return v
    if v >= 0.8:
        return 1.0
    return 0.0 if v < 0.5 else 0.5


def eleven_settings(p: Preset, model: str) -> dict:
    """voice_settings for one model. v3/v4 take stability and similarity and
    ignore style and speed, so those are not sent: the expression there comes
    from the audio tags and the punctuation instead."""
    settings: dict[str, Any] = {
        "stability": stability_for_model(p.stability, model),
        "similarity_boost": p.similarity,
    }
    if is_tag_model(model):
        return settings
    settings["style"] = p.style
    settings["speed"] = clamp(p.speed, 0.7, 1.2)
    settings["use_speaker_boost"] = True
    return settings


# One character per preset. Numbers were chosen for a low, slow, close-mic feel:
# lower stability lets the model breathe and vary, higher style pushes expression.
PRESETS: dict[str, Preset] = {
    # Gemini is the provider that actually spoke while ElevenLabs was out of
    # credits and MiniMax unset, and all four characters answered in one voice
    # (Kore) — Night, Warm, Studio and Playful sounded like the same person
    # with different notes. Each character now has its own Gemini voice, named
    # by Google's own description of it: Kore (firm, the heard default for
    # Night, unchanged), Sulafat (warm), Erinome (clear), Zephyr (bright).
    # ELLA_GEMINI_VOICE or a per-request voice still overrides all of them.
    "night":   Preset(stability=0.32, similarity=0.82, style=0.62, speed=0.92, pitch=-2, volume=1.0,
                      emotion=["whisper", "calm"], softening=0.62, base="seductive",
                      gemini_voice="Kore"),
    "warm":    Preset(stability=0.45, similarity=0.80, style=0.45, speed=0.97, pitch=0,   volume=1.0,
                      emotion=["happy"], softening=0.35, base="warm",
                      gemini_voice="Sulafat"),
    "studio":  Preset(stability=0.60, similarity=0.85, style=0.25, speed=1.00, pitch=0,   volume=1.0,
                      emotion=["calm"], softening=0.10, base="focused",
                      gemini_voice="Erinome"),
    "playful": Preset(stability=0.38, similarity=0.78, style=0.72, speed=1.06, pitch=2,   volume=1.0,
                      emotion=["happy", "surprised"], softening=0.22, base="playful",
                      gemini_voice="Zephyr"),
}
DEFAULT_PRESET = "night"

# The persona names its delivery by hour (dawn/day/evening/night); those map onto
# the four characters the audio layer actually has, so both names work.
ALIASES = {"dawn": "studio", "day": "studio", "evening": "warm", "night": "night"}

# The feeling each character speaks in when a line carries none: the panel's
# `CHARACTERS[name].emotion`, which `shape()` falls back to
# (`EMOTIONS[emo] || EMOTIONS.warm`). The preset's own `emotion` list is
# MiniMax's direction word, not a feeling, so it must not stand in here —
# it made a neutral Night line take warm's tags and a warm one say "happy".
BASE_FEELING = {"night": "seductive", "warm": "warm",
                "studio": "focused", "playful": "playful"}


def clamp(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value


def _apply(p: Preset, d: Delivery | None) -> Preset:
    """Fold the client's per-clause delivery into the preset.

    Bounds are the providers' own: MiniMax speed is 0.5..2, ElevenLabs accepts
    0.7..1.2, so a wild number from a client must never reach an API and fail.
    """
    if d is None:
        return p
    pace = clamp(float(d.pace or 1.0), 0.6, 1.4)
    breath = clamp(float(d.breath or 0.0), 0.0, 1.0)
    intensity = clamp(float(d.intensity), 0.0, 1.0) if d.intensity is not None else p.style
    # A clause's own feeling leads the preset's list: a condolence inside a warm
    # reply should come out sad, not warm, and the provider takes the first name
    # it accepts (see minimax_emotion).
    said = (d.emotion or "").strip().lower().replace("_", " ")
    shift = EMOTION_MAP.get(said, {})
    first = shift.get("minimax", said)
    emotion = [first] + [e for e in p.emotion if e.lower() != first] if first else list(p.emotion)
    return replace(
        p,
        said=said,
        emotion=emotion[:6],
        stability=clamp(p.stability - breath * 0.12 + float(shift.get("stability", 0.0)), 0.05, 0.95),
        style=clamp(p.style * 0.6 + intensity * 0.4 + float(shift.get("style", 0.0)), 0.0, 1.0),
        speed=clamp(p.speed * pace, 0.5, 1.5),
        # A whole semitone: the provider cannot say a fraction (see EMOTION_STEP).
        # A client that shaped its own pitch already carries the height.
        pitch=max(-12, min(12, p.pitch + round(float(d.pitch or 0.0))
                           + (0 if (d.pitch or 0) else EMOTION_STEP.get(said, 0)))),
        voice=(d.voice or "").strip() or p.voice,
        # Kept unrounded and apart from the height: the Gemini steer asks whether
        # this clause lifts or settles, which is the client's own swing, never
        # the character's base pitch (Night sits at -2 and would always "settle").
        clause_pitch=clamp(float(d.pitch or 0.0), -6.0, 6.0),
        clause_breath=breath,
        softening=clamp(p.softening * 0.5 + (breath * 0.7 + (1.0 - intensity) * 0.3) * 0.5, 0.0, 1.0),
    )


def preset(name: str, delivery: Delivery | None = None, text: str = "") -> Preset:
    key = (name or "").lower()
    key = ALIASES.get(key, key)
    character = PRESETS.get(key, PRESETS[DEFAULT_PRESET])
    if delivery is not None and not (delivery.emotion or "").strip() and text:
        said = infer_emotion(text)
        # A caller that shaped nothing gets the feeling's own tempo, breath and
        # height, the numbers the panel and the phone send for it. With no
        # feeling in the line the character's own stands in — the panel's
        # `detectEmotion(text) || cfg.emotion` — so a neutral Night line runs at
        # seductive's pace rather than the preset's flat 1.0. A caller that
        # shaped its clause keeps every number it sent.
        feeling = said or character.base
        if feeling:
            shaped = {}
            if float(delivery.pace or 1.0) == 1.0:
                shaped["pace"] = EMOTION_PACE.get(feeling, 1.0)
            if not float(delivery.breath or 0.0):
                shaped["breath"] = EMOTION_BREATH.get(feeling, 0.0)
            if float(delivery.pitch or 0.0) == 0.0:
                shaped["pitch"] = EMOTION_PITCH.get(feeling, 0.0)
            if said:
                shaped["emotion"] = said
            delivery = replace(delivery, **shaped)
    return _apply(character, delivery)


# Google key arrives as GEMINI_API_KEY (the panel saves it there) or under the
# AI Studio name the Vault uses.
GOOGLE_KEY_ENVS = ("GEMINI_API_KEY", "GOOGLE_AI_STUDIO_KEY", "GOOGLE_API_KEY", "ELLA_GEMINI_KEY")

# A key the vendor already refused, remembered for the life of the process: a
# dead saved key otherwise costs one failed round-trip on every single line, and
# a reply is several clauses. Only a fingerprint is kept, never the key.
_DEAD_KEYS: set[str] = set()


def _key_fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def google_keys() -> list[str]:
    """Every Google AI Studio key that is set, the saved one first, no duplicates.

    `keys.load()` lets a key typed into the panel replace the one the server was
    started with, because typing it is the more recent act. The cost: a key saved
    once and later revoked answered "API key not valid" for every reply, while a
    working key sat in the environment untouched — her voice said 400 while the
    same machine could speak. The spare keys are tried in order, as ElevenLabs's.
    """
    out: list[str] = []
    for name in GOOGLE_KEY_ENVS:
        value = os.environ.get(name, "").strip()
        if value and value not in out:
            out.append(value)
    return out


def google_key() -> str:
    """Google AI Studio key under any of the names people actually paste it as."""
    keys = google_keys()
    return keys[0] if keys else ""


def providers() -> list[tuple[str, bool]]:
    """Every voice backend and whether its key is present, in chain order."""
    return [(name, _has(name)) for name in _chain_names()]


# The ElevenLabs key arrives under whichever name the environment uses: Ella's
# own file says ELLA_ELEVEN_KEY, the Vault keeps it as ELEVEN_LABS_KEY.
ELEVEN_KEY_ENVS = ("ELLA_ELEVEN_KEY", "ELEVEN_LABS_KEY", "ELEVENLABS_API_KEY", "ELEVEN_LAB_API_KEY")
# A spare key and a third one: a free plan's 10,000 characters are gone in a
# day, and the next key speaks the same voice instead of the chain falling to
# the browser voice for the rest of the month.
ELEVEN_SPARE_ENVS = ("ELLA_ELEVEN_KEY_2", "ELLA_ELEVEN_KEY_3")
# Which key speaks next, so a spent key is not retried on every clause.
_KEY_AT = [0]
# A key the vendor said is out of characters, remembered for a cooldown. With one
# key, every clause paid a doomed round trip (401 "exceeds your quota … 10
# credits are required", ~0.4 s) before the chain reached the provider that
# actually spoke, so a six-clause reply started two seconds late. After the
# cooldown the key is tried again: credits can be topped up mid-session. Only a
# fingerprint is kept, never the key. ELLA_ELEVEN_COOLDOWN overrides the wait.
_SPENT_KEYS: dict[str, float] = {}
SPENT_COOLDOWN = float(os.environ.get("ELLA_ELEVEN_COOLDOWN", "600") or 600)


def _key_spent(key: str) -> bool:
    at = _SPENT_KEYS.get(_key_fingerprint(key))
    if at is None:
        return False
    if time.monotonic() - at >= SPENT_COOLDOWN:
        _SPENT_KEYS.pop(_key_fingerprint(key), None)
        return False
    return True


def eleven_spent() -> bool:
    """Whether every ElevenLabs key is in its out-of-credits cooldown."""
    keys = [k for k in eleven_keys() if k]
    return bool(keys) and all(_key_spent(k) for k in keys)


def eleven_keys() -> list[str]:
    """Every ElevenLabs key that is set, the working one first, no duplicates."""
    keys: list[str] = []
    for env in ELEVEN_KEY_ENVS + ELEVEN_SPARE_ENVS:
        value = os.environ.get(env, "").strip()
        if value and value not in keys:
            keys.append(value)
    return keys


def eleven_key() -> str:
    keys = eleven_keys()
    if not keys:
        return ""
    return keys[_KEY_AT[0] % len(keys)]


def _has(name: str) -> bool:
    if name == "elevenlabs":
        return bool(eleven_key())
    if name == "minimax":
        return bool(os.environ.get("ELLA_MINIMAX_KEY")) and bool(os.environ.get("ELLA_MINIMAX_GROUP"))
    if name == "openai":
        return bool(os.environ.get("OPENAI_API_KEY"))
    if name == "gemini":
        return bool(google_key())
    if name == "cartesia":
        return bool(os.environ.get("CARTESIA_API_KEY"))
    if name == "deepgram":
        return bool(os.environ.get("DEEPGRAM_API_KEY"))
    if name == "playht":
        return bool(os.environ.get("PLAYHT_API_KEY")) and bool(os.environ.get("PLAYHT_USER_ID"))
    if name == "azure":
        return bool(os.environ.get("AZURE_SPEECH_KEY")) and bool(os.environ.get("AZURE_SPEECH_REGION"))
    if name == "custom":
        return bool(os.environ.get("ELLA_TTS_URL"))
    return False


# Voice providers in the order they are tried. ELLA_TTS_CHAIN overrides it,
# so a user can put a cheap provider first or pin one voice for a session.
_DEFAULT_TTS_CHAIN = ("elevenlabs", "minimax", "openai", "gemini", "cartesia",
                      "deepgram", "playht", "azure", "custom")


def _chain_names() -> list[str]:
    raw = os.environ.get("ELLA_TTS_CHAIN", "")
    names = [n.strip().lower() for n in raw.split(",") if n.strip()]
    return [n for n in (names or _DEFAULT_TTS_CHAIN) if n in _DEFAULT_TTS_CHAIN]


# Human catalogue for the HUD: which voices each backend offers, what to set.
VOICES: dict[str, dict[str, Any]] = {
    "elevenlabs": {"label": "ElevenLabs", "voices": ["21m00Tcm4TlvDq8ikWAM", "EXAVITQu4vr4xnSDxMaL"],
                   "env": "ELLA_ELEVEN_KEY", "note": "Most expressive; best emotion range."},
    "minimax": {"label": "MiniMax", "voices": ["English_Graceful_Lady", "English_Soft_Sister"],
                "env": "ELLA_MINIMAX_KEY", "note": "Warm, breathy; cheap for long answers."},
    "openai": {"label": "OpenAI", "voices": ["nova", "shimmer", "sage", "coral"],
               "env": "OPENAI_API_KEY", "note": "Steerable with a plain-English instruction."},
    "gemini": {"label": "Gemini", "voices": ["Kore", "Aoede", "Leda"],
               "env": "GEMINI_API_KEY", "note": "Natural prosody, multi-speaker capable."},
    "cartesia": {"label": "Cartesia", "voices": [], "env": "CARTESIA_API_KEY",
                 "note": "Lowest latency (Sonic); good for live back-and-forth."},
    "deepgram": {"label": "Deepgram Aura", "voices": ["aura-asteria-en", "aura-luna-en"],
                 "env": "DEEPGRAM_API_KEY", "note": "Fast and steady, conversation-tuned."},
    "playht": {"label": "PlayHT", "voices": [], "env": "PLAYHT_API_KEY",
               "note": "Cloned voices; needs PLAYHT_USER_ID too."},
    "azure": {"label": "Azure Speech", "voices": ["en-US-AvaMultilingualNeural", "en-GB-SoniaNeural"],
              "env": "AZURE_SPEECH_KEY", "note": "SSML: per-word emphasis and rate."},
    "custom": {"label": "Custom", "voices": [], "env": "ELLA_TTS_URL",
               "note": "Any OpenAI-compatible /audio/speech endpoint."},
}

# Voices offered by name in the KEYS tab, so the owner picks by the sound it
# has ("velvety", "British, playful") instead of hunting for an id. A voice id
# typed by hand is still accepted and sent as it is.
VOICE_OPTIONS: dict[str, list[tuple[str, str]]] = {
    "elevenlabs": [
        ("21m00Tcm4TlvDq8ikWAM", "Rachel · calm, warm"),
        ("EXAVITQu4vr4xnSDxMaL", "Sarah · soft, young"),
        ("XB0fDUnXU5powFXDhCwa", "Charlotte · seductive, slow"),
        ("ThT5KcBeYPX3keUQqHPh", "Dorothy · British, playful"),
        ("pFZP5JQG7iQjIQuC4Bku", "Lily · velvety"),
        ("XrExE9yKIg1WjnnlVkGX", "Matilda · expressive"),
        ("pNInz6obpgDQGcFmaJgB", "Adam · deep male"),
        ("ErXwobaYiN019PkySvjV", "Antoni · soft male"),
        ("yoZ06aMxZJJ28mfd3POQ", "Sam · young male"),
    ],
    "gemini": [
        ("Kore", "Kore · firm, female"),
        ("Aoede", "Aoede · breezy, female"),
        ("Leda", "Leda · youthful, female"),
        ("Zephyr", "Zephyr · bright, female"),
        ("Autonoe", "Autonoe · bright, female"),
        ("Callirrhoe", "Callirrhoe · easy-going, female"),
        ("Despina", "Despina · smooth, female"),
        ("Erinome", "Erinome · clear, female"),
        ("Laomedeia", "Laomedeia · upbeat, female"),
        ("Achernar", "Achernar · soft, female"),
        ("Gacrux", "Gacrux · mature, female"),
        ("Pulcherrima", "Pulcherrima · forward, female"),
        ("Vindemiatrix", "Vindemiatrix · gentle, female"),
        ("Sulafat", "Sulafat · warm, female"),
        ("Puck", "Puck · upbeat, male"),
        ("Charon", "Charon · informative, male"),
        ("Fenrir", "Fenrir · excitable, male"),
        ("Orus", "Orus · firm, male"),
        ("Enceladus", "Enceladus · breathy, male"),
        ("Iapetus", "Iapetus · clear, male"),
        ("Umbriel", "Umbriel · easy-going, male"),
        ("Algieba", "Algieba · smooth, male"),
        ("Algenib", "Algenib · gravelly, male"),
        ("Rasalgethi", "Rasalgethi · informative, male"),
        ("Alnilam", "Alnilam · firm, male"),
        ("Schedar", "Schedar · even, male"),
        ("Achird", "Achird · friendly, male"),
        ("Zubenelgenubi", "Zubenelgenubi · casual, male"),
        ("Sadachbia", "Sadachbia · lively, male"),
        ("Sadaltager", "Sadaltager · knowledgeable, male"),
    ],
    "minimax": [
        ("English_Graceful_Lady", "Graceful lady · warm"),
        ("English_Soft_Sister", "Soft sister · gentle"),
        ("English_Whispering_girl", "Whispering girl · close"),
        ("English_radiant_girl", "Radiant girl · bright"),
        ("English_ConfidentWoman", "Confident woman · steady"),
        ("English_Trustworth_Man", "Trustworthy man · calm"),
    ],
    "openai": [
        ("nova", "Nova · warm, female"),
        ("shimmer", "Shimmer · soft, female"),
        ("sage", "Sage · calm, female"),
        ("coral", "Coral · bright, female"),
        ("alloy", "Alloy · neutral"),
        ("fable", "Fable · British, storytelling"),
        ("onyx", "Onyx · deep male"),
        ("echo", "Echo · steady male"),
    ],
    "cartesia": [
        ("694f9389-aac1-45b6-b726-9d9369183238", "Sonic · her default"),
        ("a0e99841-438c-4a64-b679-ae501e7d6091", "Barbershop man · calm"),
        ("79a125e8-cd45-4c13-8a67-188112f4dd22", "British lady · precise"),
    ],
    "deepgram": [
        ("aura-asteria-en", "Asteria · female"),
        ("aura-luna-en", "Luna · female"),
        ("aura-orpheus-en", "Orpheus · male"),
    ],
    "azure": [
        ("en-US-AvaMultilingualNeural", "Ava · US, warm"),
        ("en-GB-SoniaNeural", "Sonia · UK, soft"),
        ("en-IN-NeerjaNeural", "Neerja · India, Hindi-friendly"),
    ],
}


def status() -> dict[str, Any]:
    return {
        "providers": [{"name": n, "configured": ok,
                       **({"credits": "spent"} if n == "elevenlabs" and eleven_spent() else {}),
                       **{k: v for k, v in VOICES.get(n, {}).items() if k != "env"}}
                      for n, ok in providers()],
        "presets": list(PRESETS),
        "default": DEFAULT_PRESET,
        "chain": _chain_names(),
        "eleven_voice": eleven_voice(preset(DEFAULT_PRESET)),
        "eleven_keys": len(eleven_keys()),
    }


def voice_choices() -> dict[str, Any]:
    """Every backend in her chain, the voice each one is set to, and the voices
    worth picking — what the KEYS tab turns into chips."""
    out = []
    for name in _chain_names():
        spec = VOICES.get(name) or {}
        var, default = _VOICE_VAR.get(name, ("", ""))
        out.append({
            "id": name,
            "label": spec.get("label", name),
            "key_env": spec.get("env", ""),
            "configured": _has(name),
            "env": var,
            "current": os.environ.get(var, default) if var else "",
            "voices": [{"id": i, "name": n} for i, n in VOICE_OPTIONS.get(name, [])],
        })
    chain = _chain_names()
    return {"providers": out, "chain": chain, "first": chain[0] if chain else ""}


def voice_env(provider: str) -> str:
    """The variable a chosen voice is stored in, so it survives a restart."""
    if provider not in _VOICE_VAR:
        raise ValueError(f"{provider or '(blank)'} has no voice to choose — pick one of: "
                         f"{', '.join(_VOICE_VAR)}")
    return _VOICE_VAR[provider][0]


def pick_voice(provider: str, voice: str) -> dict[str, str]:
    """Validate a chosen voice and name the variable it belongs in.

    The KEYS endpoint stores what comes back, so the choice is written with the
    other keys rather than living only in this process's environment.
    """
    name = voice_env(provider)
    clean = str(voice or "").strip()
    if not clean:
        raise ValueError("a voice id is needed")
    if len(clean) > 80 or re.search(r"\s", clean):
        raise ValueError(f"{clean[:40]} is not a voice id")
    return {"name": name, "value": clean}


# ── cache ───────────────────────────────────────────────────
# A line repeated inside one answer ("yes", "okay") costs nothing twice.
# Insertion order evicts the oldest *inserted* line, not the least *used* one,
# so the cold line that just came off disk pushed the warm line she says every
# night out of memory; a touched entry moves to the end instead.
_CACHE: dict[str, tuple[bytes, str]] = {}
_CACHE_MAX = 60
DISK_DIR = "var/tts"
DISK_KEEP = int(os.environ.get("ELLA_TTS_KEEP", "400") or 400)


def _disk_dir() -> str:
    """Read the env per call: a launcher or a test may point it elsewhere later."""
    return os.environ.get("ELLA_TTS_DIR") or DISK_DIR


def _disk_path(key: str):
    from pathlib import Path
    return Path(_disk_dir()) / f"{key}.mp3"


def _disk_get(key: str) -> tuple[bytes, str] | None:
    """Audio outlives a restart: the same line is never paid for twice."""
    path = _disk_path(key)
    try:
        if path.exists() and path.stat().st_size > 512:
            return path.read_bytes(), "disk"
    except OSError:
        pass
    return None


def _disk_put(key: str, audio: bytes, provider: str) -> None:
    from pathlib import Path
    directory = _disk_dir()
    try:
        Path(directory).mkdir(parents=True, exist_ok=True)
        path = _disk_path(key)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(audio)
        tmp.replace(path)
        files = sorted(Path(directory).glob("*.mp3"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[DISK_KEEP:]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


def disk_stats() -> dict[str, Any]:
    from pathlib import Path
    directory = _disk_dir()
    files = list(Path(directory).glob("*.mp3")) if Path(directory).exists() else []
    return {"dir": directory, "files": len(files),
            "mb": round(sum(f.stat().st_size for f in files) / 1e6, 2) if files else 0.0}


DEFAULT_ELEVEN_VOICE = "21m00Tcm4TlvDq8ikWAM"
_VOICE_ENV = {
    "elevenlabs": ("ELLA_ELEVEN_MODEL", "eleven_multilingual_v2"),
    "minimax": ("ELLA_MINIMAX_MODEL", "speech-02-hd"),
    "gemini": ("ELLA_GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts"),
    "openai": ("ELLA_OPENAI_TTS_MODEL", "gpt-4o-mini-tts"),
    "cartesia": ("ELLA_CARTESIA_MODEL", "sonic-2"),
}
_VOICE_VAR = {
    "elevenlabs": ("ELLA_ELEVEN_VOICE", DEFAULT_ELEVEN_VOICE),
    "minimax": ("ELLA_MINIMAX_VOICE", "English_Graceful_Lady"),
    "gemini": ("ELLA_GEMINI_VOICE", "Kore"),
    "openai": ("ELLA_OPENAI_VOICE", "nova"),
    "cartesia": ("ELLA_CARTESIA_VOICE", "694f9389-aac1-45b6-b726-9d9369183238"),
}


def voice_signature(name: str, delivery: Delivery | None = None) -> str:
    """What actually says the line: the model and the voice.

    The cache keyed on the provider name alone, so after switching model or
    voice — or being moved to a premade voice — the same words replayed an old
    recording in the old voice.
    """
    if name not in _VOICE_ENV:
        return name
    model_var, model_default = _VOICE_ENV[name]
    voice = (delivery.voice if delivery else "") or ""
    if name == "elevenlabs" and not voice:
        voice = eleven_voice(preset(DEFAULT_PRESET))
    elif not voice:
        var, default = _VOICE_VAR[name]
        voice = os.environ.get(var, default)
    return f"{os.environ.get(model_var, model_default)}|{voice}"


def _cache_key(provider: str, text: str, style: str, delivery: Delivery | None = None,
               context: Context | None = None, voice: str = "") -> str:
    """The same words said two ways are two recordings; a cache that ignored
    pace/pitch would replay a soft closing line at full intensity."""
    d = delivery or Delivery()
    # Quantised on purpose: the panel jitters pace by up to 3% on every line so
    # she is never mechanically identical, and a key to three decimals made
    # almost every repeat a miss — her most-said lines were re-synthesised every
    # time. A bucket keeps a deliberate difference and absorbs the jitter.
    def _bucket(value: float, step: float) -> float:
        return round(round(float(value) / step) * step, 2)

    shape = (f"{_bucket(d.pace, 0.2):.2f}|{_bucket(d.pitch, 0.1):.1f}"
             f"|{'x' if d.intensity is None else f'{_bucket(d.intensity, 0.1):.1f}'}"
             f"|{_bucket(d.breath, 0.1):.1f}|{d.voice}|{(d.emotion or '').lower()}")
    # A stitched line carries the prosody of its neighbours, so it is a
    # different recording from the same words said elsewhere.
    if context and (context.previous or context.next):
        shape += "|" + hashlib.sha256(f"{context.previous}\u0000{context.next}".encode()).hexdigest()[:12]
    return hashlib.sha256(f"{provider}|{style}|{shape}|{voice}|{text}".encode()).hexdigest()


def _cache_get(key: str) -> tuple[bytes, str] | None:
    hit = _CACHE.get(key)
    if hit:
        _CACHE[key] = _CACHE.pop(key)  # touch: move to the end, keep hot lines
    return hit


def _cache_put(key: str, value: tuple[bytes, str]) -> None:
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = value


# ── providers ───────────────────────────────────────────────
# A free plan may not call a "library" voice through the API (402
# paid_plan_required), and that long-standing default is one of them — so the
# whole provider was answered 402 on every turn and the voice fell through to
# MiniMax/Gemini. The premade set is allowed, so the same line is retried on
# the premade voice that fits the character. Verified against the live API.
PREMADE_VOICES = {
    "close": "EXAVITQu4vr4xnSDxMaL",    # Sarah — mature, reassuring
    "warm": "JBFqnCBsd6RMkjVDRZzb",     # George — warm storyteller
    "bright": "FGY2WhTYpPnrIDTdsKH5",   # Laura — bright, quirky
}
_BLOCKED_VOICE: dict[str, str] = {}


def premade_voice(p: Preset) -> str:
    """The premade voice that carries this character, for a free plan."""
    if p.softening >= 0.5:
        return PREMADE_VOICES["close"]
    if p.style <= 0.3:
        return PREMADE_VOICES["warm"]
    return PREMADE_VOICES["bright"]


def eleven_voice(p: Preset) -> str:
    """The voice to ask for: the configured one, unless this key already said
    that one is blocked and a premade took its place."""
    wanted = p.voice or os.environ.get("ELLA_ELEVEN_VOICE", DEFAULT_ELEVEN_VOICE)
    return _BLOCKED_VOICE.get(wanted, wanted)


def _retry_voice(r: httpx.Response, voice: str, p: Preset) -> str | None:
    """The premade voice to retry on when the plan blocks this one, else None."""
    if r.status_code != 402:
        return None
    try:
        detail = r.json().get("detail") or {}
    except ValueError:
        return None
    if detail.get("code") not in ("paid_plan_required", "payment_required"):
        return None
    alt = premade_voice(p)
    return None if alt == voice else alt


def _out_of_credits(r: httpx.Response) -> bool:
    """Whether this key itself is out of characters, whatever the status code.

    The older shape is 402 with a ``quota`` code; this machine's spent free tier
    answered 401 with "This request exceeds your quota of 10000. You have 3
    credits remaining, while 10 credits are required for this request." Either
    way the key is worth resting, and a spare account may still speak.
    """
    if _quota_spent(r):
        return True
    if r.status_code not in (401, 402, 403):
        return False
    why = _vendor_why(r).lower()
    return "quota" in why or "credit" in why


def _quota_spent(r: httpx.Response) -> bool:
    """Whether this key itself is out of characters, so a spare key is worth
    trying. The vendor says so in the body — 402 with a ``quota`` code — while a
    blocked voice says ``paid_plan_required``, which is a different question,
    handled by ``_retry_voice``."""
    if r.status_code != 402:
        return False
    try:
        detail = (r.json() or {}).get("detail") or {}
    except ValueError:
        return False
    code = str(detail.get("code") or "").lower() if isinstance(detail, dict) else ""
    return code.startswith("quota") or code == "credits_exceeded"


def elevenlabs_body(text: str, p: Preset, model: str,
                    ctx: Context | None = None) -> dict[str, Any]:
    """The request ElevenLabs is sent, without the network around it."""
    body = {
        "text": for_model(tagged_text(text, p, model), model),
        "model_id": model,
        "voice_settings": eleven_settings(p, model),
        "apply_text_normalization": os.environ.get("ELLA_ELEVEN_NORMALIZE", "auto"),
    }
    # Request stitching: the model keeps the pitch and pace of the line before it.
    # v3/v4 reject the pair, so they are only sent to the older models.
    if ctx and not is_tag_model(model):
        if ctx.previous:
            body["previous_text"] = for_model(ctx.previous, model)[-500:]
        if ctx.next:
            body["next_text"] = for_model(ctx.next, model)[:500]
    language = os.environ.get("ELLA_ELEVEN_LANGUAGE", "")
    if language:
        body["language_code"] = language
    return body


async def _elevenlabs(client: httpx.AsyncClient, text: str, p: Preset,
                     ctx: Context | None = None) -> bytes:
    voice = eleven_voice(p)
    model = os.environ.get("ELLA_ELEVEN_MODEL", "eleven_multilingual_v2")
    body = elevenlabs_body(text, p, model, ctx)

    async def speak(voice_id: str, key: str) -> httpx.Response:
        return await client.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}",
            params={"output_format": "mp3_44100_128"},
            headers={"xi-api-key": key, "accept": "audio/mpeg"},
            json=body,
            timeout=25.0,
        )

    # A spent key answers 402 quota_exceeded; the next key speaks the same voice
    # instead of the whole chain falling back to the browser voice.
    keys = eleven_keys() or [""]
    live = [k for k in keys if not k or not _key_spent(k)]
    if not live:
        # Every key is in its out-of-credits cooldown: say so without a request,
        # so the chain reaches MiniMax or Gemini in the same breath instead of
        # one refused round trip per clause.
        raise RuntimeError("elevenlabs: every key is out of credits")
    keys = live
    start = _KEY_AT[0] % len(keys)
    for step in range(len(keys)):
        at = (start + step) % len(keys)
        r = await speak(voice, keys[at])
        alt = _retry_voice(r, voice, p)
        if alt:
            _BLOCKED_VOICE[voice] = alt
            voice = alt
            r = await speak(voice, keys[at])
        if _out_of_credits(r):
            _SPENT_KEYS[_key_fingerprint(keys[at])] = time.monotonic()
            if step + 1 < len(keys):
                continue
            # The last key: remembered, so the next clause starts at the
            # provider that actually speaks instead of here.
        _KEY_AT[0] = at
        break
    try:
        r.raise_for_status()
    except httpx.HTTPStatusError as exc:
        why = _vendor_why(r)
        if not why:
            raise
        raise httpx.HTTPStatusError(f"{why} (HTTP {exc.response.status_code if exc.response is not None else '?'})",
                                    request=exc.request, response=exc.response) from exc
    if not r.content:
        raise RuntimeError("empty audio")
    return r.content


def _vendor_why(r: httpx.Response) -> str:
    """The vendor's own words for a refused call: "quota_exceeded — 3 credits
    remaining" tells the owner what to do, "HTTPStatusError" does not.

    Two shapes: MiniMax and the rest answer `{"detail": …}`; Google answers
    `{"error": {"message": …}}`. The panel's own Google branch reads exactly
    that (`json.error.message` in js/voice.js), so a spent free tier said
    "400 Bad Request" on the server and its real sentence on the panel.
    """
    try:
        body = r.json() or {}
    except ValueError:
        return ""
    detail = body.get("detail")
    if isinstance(detail, dict):
        return str(detail.get("message") or detail.get("code") or "")[:160]
    if isinstance(detail, str):
        return detail[:160]
    error = body.get("error")
    if isinstance(error, dict):
        return str(error.get("message") or error.get("status") or "")[:160]
    if isinstance(error, str):
        return error[:160]
    return ""


def _raise_vendor(r: httpx.Response) -> None:
    """Raise, with the vendor's own sentence when it refused the call."""
    try:
        r.raise_for_status()
    except httpx.HTTPStatusError as exc:
        why = _vendor_why(r)
        if not why:
            raise
        code = exc.response.status_code if exc.response is not None else "?"
        raise httpx.HTTPStatusError(f"{why} (HTTP {code})",
                                    request=exc.request, response=exc.response) from exc


MINIMAX_EMOTIONS = frozenset({"happy", "sad", "angry", "fearful", "disgusted",
                              "surprised", "calm", "fluent", "whisper"})
WHISPER_MODELS = ("speech-2.6", "speech-2.8")
INTERJECTION_MODELS = ("speech-2.8",)
# Words that carry a feeling. The assistant speaks Hinglish, so the cues are too:
# "dil se" and "paas aao" matter as much as "close" and "love".
EMOTION_CUES: dict[str, tuple[str, ...]] = {
    "seductive": ("dil se", "jaan", "pyar", "paas aao", "raat ko", "miss kiya", "babe", "darling", "love",
                  # The sentences she actually says: "Main tumse pyar karti hoon",
                  # "Tumhe bahut miss kar rahi thi". The bare word scored only 1,
                  # so those lines were read in her neutral voice.
                  "pyar karti", "pyar karta", "tumse pyar", "miss kar rahi", "tumhare bina",
                  "dil karta", "close to me",
                  # Her own preview line: "Aa jao, raat ho gayi hai… main tumhara
                  # intezaar kar rahi hoon." The bare "jaan"/"pyar" never came up,
                  # so the line she offers as seductive was read neutral.
                  "intezaar", "raat ho gayi",
                  # "miss karti hoon" and "tumhari yaad aati hai" are how the same
                  # thing is said when it is not the preview line.
                  "miss karti", "miss karta", "tumhari yaad", "tumhe yaad",
                  # The panel's own list carried these and the server's did not, so
                  # "stay close" or "aaj raat" was tender on the panel and level here.
                  "alone", "bed", "close", "hold", "miss", "night", "stay",
                  # "Pasand ho", "mohabbat" and "baahon mein" are how a romantic
                  # line is said outside her preview sentence; each is long enough
                  # to clear the two-point floor alone.
                  "tum pasand ho", "mohabbat", "baahon mein", "kareeb aao",
                  "mujhe pasand ho", "tum bahut special",
                  # English affection was nearly absent from the tables: these
                  # are the sentences an English line actually uses.
                  "i really like you", "you look beautiful", "hold me", "i miss us",
                  "mean a lot to me", "i need you"),
    "caring": ("aram", "thak gaye", "thak lag", "thak rahe", "thak lage", "pani pi", "so jao", "khana kha", "bhookh", "take care", "tired",
               "rest well", "breathe", "ghabrao mat", "tension mat", "fikr mat", "main hoon na",
               "koi baat nahi", "ro mat", "honsla", "sambhal jaoge",
               # Her own warm preview line: "Chai bana li hai, baith jao — batao
               # kya chal raha hai?" None of those words were cues, so it was
               # said in the same flat voice as a status report.
               "baith jao", "chai bana", "kya chal raha",
               # The panel knew these words; the server did not, so "you should rest"
               # was caring on the panel and flat here. "sorry" is left out: it
               # belongs to the apology, and a second copy here split its score.
               "care", "eat", "hurt", "okay", "rest", "sleep", "water",
               # "Apna khayal rakho" and "main tumhare saath hoon" are the two
               # things said when someone is low; neither cleared the floor.
               "apna khayal", "khayal rakho", "saath hoon",
               "here for you", "get some rest", "worried about you", "need a hug"),
    "playful": ("haha", "mazaa", "mazedaar", "joke", "kya baat", "wah wah", "acha joke", "plot twist",
                "cool", "fun", "game", "guess", "nice"),
    "excited": ("zabardast", "shabash", "ho gaya", "finally", "great", "amazing", "perfect", "well done",
                "done", "passed", "shipped", "win", "yes"),
    "apologetic": ("sorry", "meri ghalti", "galti ho gayi", "maaf", "my fault", "mistake",
                   # "maaf kar do" and a bare "Sorry!" were one point short: a
                   # one-word apology is still an apology, said softer.
                   "maaf kar", "maaf kar do", "maaf karna", "sorry yaar",
                   "apolog", "failed", "wrong"),
    "urgent": ("abhi", "turant", "jaldi", "urgent", "crash", "broken", "alert", "right now",
               # "jaldi" alone is one short cue and never reached the floor, so an
               # urgent request was read at her ordinary pace.
               "jaldi batao", "jaldi karo", "jaldi se", "fatafat", "abhi batao",
               # "error" stays with focused alone: two feelings hearing it made a
               # build failure ask for one and get the other.
               "down", "immediately", "now", "stop"),
    "focused": ("code", "build", "test", "file", "deploy", "commit", "fix", "error", "log"),
    # A sad or glad line used to stay neutral: neither feeling had a single cue,
    # so a Hinglish condolence was read in the ordinary voice.
    "sad": ("udaas", "udaasi", "bura laga", "dil bhar", "afsoos", "rona", "rone", "akela", "miss karta",
            "feel sad", "so sad", "dhoka diya", "bahut dukhi", "rona aa",
            # One missing "o" turned "afsos" into a neutral word, and "bura hua"
            # is how the same thing is said without "laga".
            "afsos", "o", "dukh", "bura hua", "dil dukha", "laga", "miss you",
            # "Bahut akela feel ho raha hai": the bare "akela" was one point and
            # never reached the floor, so the line was read in her neutral voice.
            # "Kuch bura ho gaya" hit the generic happy "ho gaya" and came out
            # cheerful; the phrase beats it. "Udaas hoon" was one point short.
            "akela hoon", "akela feel", "kami mehsoos", "rula diya",
            "bura ho gaya", "udaas hoon", "udas hoon",
            "i feel so alone", "nobody cares", "feel invisible", "that really hurt",
            "it hurts so much", "i feel nothing", "done with this", "take it anymore"),
    "happy": ("khush", "khushi", "acha laga", "mubarak", "so happy", "bahut acha", "khushkhabri",
              "khushkhabri hai", "khush hoon", "khush hu", "bahut khush", "mazaa aa gaya", "accha laga",
              "good news", "kitna pyaara"),
    # The two things a tired user says most, and neither was heard at all: the
    # reply stayed at full pace and energy while they were asking for a softer,
    # slower voice.
    "tired": ("thak gaya", "thak gayi", "thaka hua", "thaki hui", "neend aa", "neend nahi",
              "soya nahi", "soyi nahi", "dimaag lag", "exhausted", "koi energy nahi",
              "sust", "kamzori", "pressure mein", "pressure hai"),
    # Frustration, not anger aimed at her: a flat, clipped edge rather than a shout.
    "annoyed": ("gussa", "gussa aa", "gussa hai", "gussa ho", "gusse", "irritate", "chidh",
                "chidhaya", "frustrat", "annoyed",
                "pareshan kar raha", "sir dard kar raha", "bas bas", "hadd ho gayi",
                # The whole fed-up phrase beats the generic "ho gaya" that made
                # "sab kuch bas bas ho gaya" come out cheerful.
                "bas bas ho gaya", "bas bas ho gaya hai", "ab bas", "sab kuch bas",
                # The words people actually type, beside the ones above.
                "naraz", "naaraz", "naraz kar", "naraz ho", "narazgi", "bakwas", "kya bakwas"),
}


# A feeling word that is negated says the opposite of what it looks like: "aaj
# bahut khushi nahi hai" was read as a happy line, and "mujhe pyar nahi chahiye"
# as a close one. Hinglish puts the negation straight after the feeling word,
# English puts "not" straight before it, so the words on both sides are checked.
NEGATIONS = frozenset({"nahi", "nahin", "nah", "nhi", "mat", "not", "no",
                       "never", "isn't", "aren't", "don't", "dont", "without"})
# Only a negation that carries the meaning of the sentence (not, no, never) is
# read from the word before the cue: "mat" belongs to the clause beside it —
# "aaj mat jao, main khush hoon" is a happy line.
BEFORE_NEGATIONS = frozenset({"not", "no", "never", "isn't", "arent", "aren't"})
_WORD = re.compile(r"[a-z0-9']+")


def _hit(s: str, cue: str) -> bool:
    """Whether the cue is in the line as that cue, not as part of a longer word.

    A short cue was matched anywhere, so "profile" scored as "file" and "login"
    as "log" — a sentence about an account was delivered as a focused, clipped
    line. A trailing plural "s" stays the same word ("errors" is "error"). Longer
    and multi-word cues are specific enough to match as they are.
    """
    if len(cue) > 5 or not cue.isalpha():
        return cue in s
    return re.search(r"(?<![a-z])" + re.escape(cue) + r"s?(?![a-z])", s) is not None


def _negated(s: str, cue: str) -> bool:
    """True when every place the cue appears has a negation beside it."""
    at = s.find(cue)
    if at == -1:
        return True
    while at != -1:
        before = _WORD.findall(s[max(0, at - 14):at])
        after = _WORD.findall(s[at + len(cue):at + len(cue) + 14])
        # A cue that ends inside a longer word ("bahut khush" in "bahut khushi
        # nahi hai") leaves the rest of that word in front of the negation, so
        # the partial word is skipped before the negation is looked for.
        if at and s[at - 1].isalnum() and before:
            before = before[:-1]
        if at + len(cue) < len(s) and s[at + len(cue)].isalnum() and after:
            after = after[1:]
        if not (after and after[0] in NEGATIONS) and \
                not (before and before[-1] in BEFORE_NEGATIONS):
            return False
        at = s.find(cue, at + 1)
    return True


EMOJI_WORDS: dict[str, tuple[str, ...]] = {
    "seductive": ("❤", "💕", "💖", "💘", "💋", "😍"),
    "caring":    ("🤗", "🫂"),
    "playful":   ("😂", "🤣", "😜", "😝"),
    "happy":     ("😊", "😄", "😁"),
    "excited":   ("🎉", "🤩", "🔥"),
    "sad":       ("😢", "😞", "😔", "💔", "🥺"),
    "annoyed":   ("😡", "😠", "🤬"),
    "tired":     ("😴", "🥱", "😪"),
}


def infer_emotion(text: str) -> str:
    """The feeling a line is said with, from its words.

    Only used when the client did not say; a score of two is the floor, so one
    lucky word ("love" in a shopping list) does not turn the whole clause soft.
    A negated word scores nothing at all, so a line about the absence of a
    feeling is not said with that feeling. A cue said twice ("bas bas") counts
    twice: repetition is insistence, and it is how "sab kuch bas bas ho gaya"
    beat the generic "ho gaya" and came out cheerful instead of fed up.
    """
    s = (text or "").lower()
    # A mark is the feeling itself, not a word for it: "❤" in a line of plain
    # words said it flat on every layer, and the emoji never reached the words
    # at all because cleaning removes them before the voice sees the text, so
    # only a caller holding the raw line can score them (see EMOJI_WORDS). One
    # mark counts two, the floor on its own, "❤❤" counts four.
    marks: dict[str, int] = {}
    for feeling, emoji in EMOJI_WORDS.items():
        said = sum(s.count(mark) for mark in emoji)
        if said:
            marks[feeling] = 2 * said
    best, best_score = "", 0
    for name, cues in EMOTION_CUES.items():
        score = marks.get(name, 0)
        for cue in cues:
            if not _hit(s, cue) or _negated(s, cue):
                continue
            said = s.count(cue)
            score += (1 if len(cue) <= 5 else min(4, 1 + len(cue) // 6)) * max(1, said)
        if score > best_score:
            best, best_score = name, score
    if best_score >= 2:
        return best
    # A word that means the feeling by itself — "sorry" is never small talk —
    # reaches the floor on its own; a bare "Sorry!" used to be said flat.
    return best if best_score >= 1 and best in SELF_SUFFICIENT else ""


EMOTION_ALIASES = {"neutral": "calm", "warm": "happy", "sorrow": "sad", "serious": "calm"}

# The assistant's own emotion names (js/voice.js calls them seductive, caring,
# apologetic...) mean nothing to either vendor. Each one becomes a MiniMax emotion
# plus a nudge to the take's stability (how much it varies) and style (how much it
# pushes): closer to the microphone is lower stability, a warmer read is more style.
EMOTION_MAP: dict[str, dict[str, Any]] = {
    "seductive":  {"minimax": "whisper", "style": 0.15, "stability": -0.10},
    "warm":       {"minimax": "happy",   "style": 0.05, "stability": 0.0},
    "caring":     {"minimax": "calm",    "style": -0.05, "stability": 0.06},
    "playful":    {"minimax": "happy",   "style": 0.12, "stability": -0.05},
    "excited":    {"minimax": "happy",   "style": 0.15, "stability": -0.08},
    "apologetic": {"minimax": "sad",     "style": -0.05, "stability": 0.05},
    "urgent":     {"minimax": "calm",    "style": 0.08, "stability": -0.04},
    "focused":    {"minimax": "calm",    "style": -0.10, "stability": 0.08},
    "sad":        {"minimax": "sad",     "style": -0.10, "stability": 0.10},
    "happy":      {"minimax": "happy",   "style": 0.10, "stability": -0.04},
    "tired":      {"minimax": "sad",     "style": -0.08, "stability": 0.09},
    "annoyed":    {"minimax": "angry",   "style": 0.06, "stability": -0.03},
}

# Which feelings are said closer to the microphone and which are pushed out.
# clause_delivery reads these to set a clause's breath, and `_apply` turns that
# into lower stability (more variation) and more softening on the provider.
SOFT_EMOTIONS = frozenset({"seductive", "caring", "sad", "apologetic", "tired"})
PUSHED_EMOTIONS = frozenset({"excited", "happy", "playful", "angry", "urgent", "annoyed"})

# A clipped feeling is pushed but does not climb: irritation is said flat and
# close, so an annoyed question lifts a third of a question's rise and is not
# pushed back from the microphone. Before this, `annoyed` rode the PUSHED path
# and "Tumne aisa kyun kiya?" rose 1.45 semitones like a delighted one, the
# opposite of its own direction, "clipped but not raised".
CLIPPED_EMOTIONS = frozenset({"annoyed", "angry"})

# Each feeling also sits at its own baseline height, the same numbers as
# EMOTIONS[feeling].pitch in js/voice.js and EMOTION_PITCH in web/src/voice.ts:
# tired and sad lower, excited lifts. The server never applied it, so a tired
# clause on the ElevenLabs/MiniMax path came out at a neutral height while the
# panel and the phone dropped it.
# Each feeling sits at its own baseline height on the paths that can say a
# fraction (the panel's own providers and the phone). MiniMax takes whole
# semitones and ElevenLabs takes no pitch at all, so the server's own height
# lives in EMOTION_STEP below rather than here.
EMOTION_PITCH: dict[str, float] = {
    "warm": -0.03, "seductive": -0.08, "playful": 0.06, "caring": -0.04,
    "focused": -0.02, "excited": 0.10, "apologetic": -0.07, "urgent": 0.04,
    "sad": -0.09, "happy": 0.07, "tired": -0.11, "annoyed": -0.04,
}

# MiniMax takes `voice_setting.pitch` in whole semitones and ElevenLabs takes no
# pitch at all, so a height of -0.11 semitones was rounded to zero by _apply():
# the feeling never reached the provider. This is the same intent at the
# smallest step a provider can say — one semitone, and only where it reads as
# that feeling (an annoyed line is flat by character, so it gets none).
EMOTION_STEP: dict[str, int] = {
    "seductive": -1, "apologetic": -1, "sad": -1, "tired": -1,
    "excited": 1, "happy": 1, "playful": 1,
}

# How loud a feeling sits, the same table as `EMOTION_GAIN` in js/voice.js and
# web/src/voice.ts. The clients mix it into their own gain stage, so the server
# only carries it as the shared vocabulary; it is not baked into a provider body.
EMOTION_GAIN: dict[str, float] = {
    "seductive": 0.72, "caring": 0.82, "apologetic": 0.8, "warm": 1.0,
    "playful": 1.0, "focused": 1.0, "excited": 1.05, "urgent": 1.08,
    "tired": 0.78, "annoyed": 1.02, "sad": 0.8, "happy": 1.02,
}

# A feeling's own tempo and breath, the same numbers as `EMOTIONS[*].pace` and
# `EMOTIONS[*].breath` in js/voice.js and web/src/voice.ts. The clients fold
# them into the delivery they send; a caller that shapes nothing (a bare
# /api/tts, a script) got the character's flat tempo and no breath at all, so
# the feeling the server inferred was then thrown away.
EMOTION_PACE: dict[str, float] = {
    "warm": 0.97, "seductive": 0.9, "playful": 1.04, "caring": 0.93,
    "focused": 1.02, "excited": 1.08, "apologetic": 0.92, "urgent": 1.14,
    "sad": 0.9, "happy": 1.04, "tired": 0.86, "annoyed": 1.02,
}
EMOTION_BREATH: dict[str, float] = {
    "warm": 0.4, "seductive": 0.72, "playful": 0.3, "caring": 0.55,
    "focused": 0.2, "excited": 0.25, "apologetic": 0.5, "urgent": 0.15,
    "sad": 0.6, "happy": 0.3, "tired": 0.75, "annoyed": 0.25,
}
# How close each character is said: `CHARACTERS[*].breath` in js/voice.js and
# `CHARACTER_DELIVERY[*].breath` in web/src/voice.ts. The panel mixes it with the
# feeling's breath (`cfg.breath * 0.6 + profile.breath * 0.6`) and sends the sum
# with the clause; the streamed caller sends text and style only, so the
# character's half reached nobody and a Night answer was said from across the
# room.
CHARACTER_BREATH: dict[str, float] = {
    "night": 0.78, "warm": 0.45, "studio": 0.22, "playful": 0.30,
}

# Each character's own height, the fraction the phone sends with every clause
# (`CHARACTER_DELIVERY[*].pitch` in web/src/voice.ts, halved in `contour()` the
# way the panel halves `cfg.pitch`): Night -0.06, Warm -0.03, Studio 0, Playful
# +0.06. The phone sends `delivery.pitch` minus this half and the feeling's
# own fraction to `/api/tts`, so the number the server rounds is the same one
# its own path rounds — the base and the feeling never decide the semitone twice.
CHARACTER_PITCH: dict[str, float] = {
    "night": -0.06, "warm": -0.03, "studio": 0.0, "playful": 0.06,
}

# How expressive each character is: `CHARACTERS[*].intensity` in js/voice.js and
# `CHARACTER_DELIVERY[*].intensity` in web/src/voice.ts. A caller that sends no
# intensity of its own inherits it (`preset()`), because `_apply` had the
# preset's *style* standing in that slot — Warm's 0.45 against her 0.62.
CHARACTER_INTENSITY: dict[str, float] = {
    "night": 0.70, "warm": 0.62, "studio": 0.40, "playful": 0.66,
}
# The feeling's own height in semitones, `profile.pitch` in js/voice.js. The
# panel adds it to a clause's marks before sending; a caller that shaped nothing
# never sent it, so a sad line sat at the character's height instead of sinking
# the ninth of a semitone the panel gives it.
EMOTION_PITCH: dict[str, float] = {
    "warm": -0.03, "seductive": -0.08, "playful": 0.06, "caring": -0.04,
    "focused": -0.02, "excited": 0.1, "apologetic": -0.07, "urgent": 0.04,
    "sad": -0.09, "happy": 0.07, "tired": -0.11, "annoyed": -0.04,
}

# A bracket is a direction for ElevenLabs and a parenthesis is one for MiniMax;
# these are the only breaths and laughs its model actually performs.
MINIMAX_INTERJECTIONS = {
    "laughs": "laughs", "laughs harder": "laughs", "chuckles": "chuckle",
    "sighs": "sighs", "exhales": "exhale", "exhales sharply": "exhale",
    "gasps": "gasps", "snorts": "snorts", "clears throat": "clear-throat",
}


def minimax_text(text: str, model: str) -> str:
    """Turn our bracketed tags into MiniMax interjections, or drop them.

    Interjections are 2.8-only; on every other model a parenthesis is read as
    pronunciation, so the tag has to go rather than be guessed at.
    """
    spoken = strip_tags(text)
    if not (model or "").startswith(INTERJECTION_MODELS):
        return spoken
    heard = [MINIMAX_INTERJECTIONS[t] for t in known_tags(text) if t in MINIMAX_INTERJECTIONS]
    if not heard:
        return spoken
    # MiniMax support one interjection per clause comfortably; more reads as noise.
    seen: list[str] = []
    for name in heard:
        if name not in seen:
            seen.append(name)
    return " ".join(f"({name})" for name in seen[:2]) + " " + spoken


def minimax_emotion(p: Preset, model: str) -> str:
    """Pick an emotion MiniMax actually accepts for this model.

    Its enum has no "neutral": sending it is ignored at best and rejected at
    worst, which is how a whole reply could come back flat.
    """
    whisper_ok = (model or "").startswith(WHISPER_MODELS)
    for name in p.emotion or []:
        key = EMOTION_ALIASES.get(name.strip().lower(), name.strip().lower())
        if key == "whisper" and not whisper_ok:
            continue
        if key in MINIMAX_EMOTIONS:
            return key
    if whisper_ok and p.softening >= 0.7:
        return "whisper"
    return "calm"


# The panel stamps one of the feeling's own tags ahead of a clause for models
# that read brackets as direction (`providerText` in js/voice.js), and one
# " [exhales]" into the middle of a long one. The server kept a tag a client
# sent but never added one, so through the default path — the one the phone and
# every bare caller use — a tag model never sighed, chuckled or whispered: the
# reply was read, not said.
FEELING_TAGS: dict[str, tuple[str, ...]] = {
    "warm": ("[softly]", "[chuckles]"),
    "seductive": ("[softly]", "[whispers]", "[sighs]"),
    "playful": ("[chuckles]", "[laughs]"),
    "caring": ("[softly]", "[sighs]"),
    "focused": (),
    "excited": ("[excited]", "[laughs]"),
    "apologetic": ("[sighs]", "[softly]"),
    "urgent": ("[rushed]",),
    "sad": ("[sighs]", "[softly]"),
    "happy": ("[happy]", "[laughs]"),
    "tired": ("[sighs]", "[exhales]"),
    "annoyed": ("[sighs]",),
}


def _fnv36(text: str) -> str:
    """A string's FNV-1a hash in base 36, the panel's `hash()` in js/voice.js.

    JavaScript hashes UTF-16 code units, so an emoji or any astral character
    counts as its two surrogates. Hashing code points instead would pick a
    different tag for the same line than the panel picks.
    """
    h = 2166136261
    units = text.encode("utf-16-le", "surrogatepass")
    for i in range(0, len(units), 2):
        h ^= units[i] | (units[i + 1] << 8)
        h = (h * 16777619) & 0xFFFFFFFF
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    out = ""
    while h:
        out = digits[h % 36] + out
        h //= 36
    return out or "0"


def wobble(text: str, salt: str) -> float:
    """Deterministic -0.5..0.5 from a string, the panel's `wobble()`."""
    n = 0
    for ch in _fnv36(f"{salt}|{text}"):
        n = (n * 36 + int(ch, 36)) % 10007
    return n / 10007 - 0.5


def tagged_text(text: str, p: Preset, model: str) -> str:
    """The clause with one of the feeling's tags, where the model reads them."""
    m = (model or "").lower()
    taggable = bool(re.search(r"v[34]", m)) or m.startswith(INTERJECTION_MODELS)
    if not taggable or known_tags(text):
        return text
    tags = [t for t in FEELING_TAGS.get(_feeling_key(p), ())
            if t.replace("[", "").replace("]", "") in SUPPORTED_TAGS]
    if not tags:
        return text
    tag = tags[int((wobble(text, "tag") + 0.5) * len(tags))]
    # The panel measures `.length`, which is UTF-16 code units, so the cut-off
    # for a mid-line sigh lands on the same line here as there.
    width = len(text.encode("utf-16-le", "surrogatepass")) // 2
    mid = " [exhales]" if width > 60 and wobble(text, "breath") < -0.1 else ""
    return f"{tag} {text}{mid}"


def minimax_body(text: str, p: Preset, model: str) -> dict[str, Any]:
    """The request MiniMax is sent, without the network around it.

    Split out so a test can check the levels it carries: the feeling's loudness
    belongs to the client's gain stage, not to this body (see `vol`).
    """
    voice = p.voice or os.environ.get("ELLA_MINIMAX_VOICE", "English_Graceful_Lady")
    return {
        "model": model,
        "text": minimax_text(tagged_text(text, p, model), model),
        "stream": False,
        "voice_setting": {
            "voice_id": voice,
            "speed": p.speed,
            # The feeling's level is applied by the client's own gain stage (both
            # clients mix clauseGain × EMOTION_GAIN into the buffer), and the
            # panel's direct MiniMax call sends vol 1 for the same reason. Baking
            # it here as well made a sad line 0.8 × 0.8 through the server while
            # ElevenLabs played it at 0.8.
            "vol": round(p.volume, 3),
            "pitch": p.pitch,
            "emotion": minimax_emotion(p, model),
        },
        "audio_setting": {"sample_rate": 32000, "bitrate": 128000, "format": "mp3", "channel": 1},
    }


async def _minimax(client: httpx.AsyncClient, text: str, p: Preset,
                   ctx: Context | None = None) -> bytes:
    group = os.environ.get("ELLA_MINIMAX_GROUP")
    if not group:
        raise RuntimeError("ELLA_MINIMAX_GROUP not set")
    model = os.environ.get("ELLA_MINIMAX_MODEL", "speech-02-hd")
    body = minimax_body(text, p, model)
    # "12:02" read out as characters is the difference between a person and a
    # screen reader. basic is rule-based and cheap; quality adds an LLM pass on
    # 2.6/2.8 and is opt-in because it costs latency before the first sound.
    norm = (os.environ.get("ELLA_MINIMAX_NORMALIZE", "basic") or "").strip().lower()
    if norm in ("basic", "quality"):
        if norm == "quality" and not (model or "").startswith(("speech-2.6", "speech-2.8")):
            norm = "basic"
        body["text_normalization_mode"] = norm
    # voice_modify is the closest-mic knob: +intensity is softer, -timbre fuller.
    # It is what turns a correct reading of a line into one said close to the ear.
    if p.softening > 0.02:
        soft = clamp(p.softening, 0.0, 1.0)
        body["voice_modify"] = {
            "intensity": int(round(soft * 70)),
            "timbre": -int(round(soft * 40)),
        }
    # MiniMax moved hosts: api.minimax.io is current, api.minimax.chat the older
    # one some keys still live on. Try the current host, fall back once.
    headers = {"Authorization": f"Bearer {os.environ['ELLA_MINIMAX_KEY']}", "Content-Type": "application/json"}
    last: Exception | None = None
    r = None
    for host in ("https://api.minimax.io", "https://api.minimax.chat"):
        try:
            r = await client.post(
                f"{host}/v1/t2a_v2",
                params={"GroupId": group},
                headers=headers,
                json=body,
                timeout=25.0,
            )
            r.raise_for_status()
            break
        except Exception as exc:
            last = exc
            r = None
    if r is None:
        raise last or RuntimeError("minimax unreachable")
    data = r.json()
    hexed = (data.get("data") or {}).get("audio") or ""
    if not hexed:
        raise RuntimeError(data.get("base_resp", {}).get("status_msg") or "no audio in response")
    return bytes.fromhex(hexed)


def _pcm_to_wav(pcm: bytes, rate: int = 24000, channels: int = 1) -> bytes:
    """Gemini returns raw PCM; wrap it so a browser can play it."""
    header = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt "
    header += struct.pack("<IHHIIHH", 16, 1, channels, rate, rate * channels * 2, channels * 2, 16)
    return header + b"data" + struct.pack("<I", len(pcm)) + pcm


# The panel's own OpenAI steer (`js/voice.js`, EMOTIONS[*].instructions): one
# full direction per feeling, in the same words the panel's direct call sends.
# A server clause used to get only the short "Delivery: in a low, breathy,
# intimate voice." phrase, so the default path steered the steerable model far
# more thinly than the panel did — the same feeling, two different actors.
FEELING_INSTRUCTIONS = {
    "warm": "Warm, low and unhurried. Speak like someone who is glad you walked in — close, easy, a little smiling.",
    "seductive": "Intimate and slow, close to the microphone. Breathy consonants, long vowels, small pauses that let the room breathe. Never theatrical — restrained is what makes it land.",
    "playful": "Light, quick, amused — a smile you can hear. Little upward lifts at the end of phrases.",
    "caring": "Gentle and steady, the way you talk to someone tired. Slow the last two words of every sentence.",
    "focused": "Crisp, low, efficient. No filler, no lift at the end. Confident and level.",
    "excited": "Bright and quick with real energy behind it — the voice of someone who found something good.",
    "apologetic": "Quiet and sincere, slightly slower, trailing off at the end. Say it plainly — no performance.",
    "urgent": "Fast, tight, front-loaded. Hit the important word first and keep the rest short.",
    "sad": "Quiet, slow and low, with a little space around the words. Nothing bright in it.",
    "happy": "Warm and bright, a real smile behind it, quickening slightly towards the end.",
    "tired": "Slow and heavy, the words arriving a little late, air going out of the line.",
    "annoyed": "Flat and clipped, an irritated edge held back, no brightness at all.",
}


def openai_instructions(p: Preset, feeling: str = "") -> str:
    """The steerable model's direction, with the panel's numbers in words.

    The panel (`js/voice.js`) appends "Pace 0.92x, pitch -2.00" and, when
    humanise is on, asks for breaths at the commas. Without them a server
    clause was told the feeling but not the pace the client shaped, so a
    quickened or drawn-out line arrived at the model's default pace. The
    humanise toggle feeds the preset's softening, so that is what gates it here.
    """
    # The panel writes the clause's own swing here (`shaped.pitch.toFixed(2)`,
    # a "+" only when it lifts). The combined pitch carried the character's
    # height, so this line told the model "-1" where the panel said "+1.20".
    lift = p.clause_pitch
    pace = (f" Pace {p.speed:.2f}x, pitch "
            f"{'+' if lift > 0 else ''}{lift:.2f}.")
    humanise = (" Take small audible breaths at commas; "
                "let the last words of a sentence soften.")
    # The panel steers the same model with the feeling's whole sentence; with no
    # feeling at all it uses warm's (`EMOTIONS[emo] || EMOTIONS.warm`). Only a
    # feeling the panel has no entry for (curious, thoughtful) keeps the short
    # Delivery phrase. `_feeling_key` here, not `_spoken_feeling`: with no
    # feeling in the line it reaches the character's own base, which is what
    # `preset()` already shaped the pace, breath and height from — a plain Night
    # line read "whisper, breathy" (its provider word) where the panel said
    # seductive's whole sentence.
    key = _feeling_key(p)
    said = FEELING_INSTRUCTIONS.get(key) or (FEELING_INSTRUCTIONS["warm"] if not key else "")
    if said:
        return said + pace + (humanise if p.softening > 0.02 else "")
    return (
        "Speak as a close, warm female assistant. Low and unhurried, soft breath "
        "between phrases, expressive but never theatrical. "
        + (f"Delivery: {feeling}." if feeling
           else f"Delivery: {'breathy, intimate' if p.style > 0.55 else 'calm, clear'}.")
        + pace + (humanise if p.softening > 0.02 else "")
    )


async def _openai(client: httpx.AsyncClient, text: str, p: Preset) -> bytes:
    body: dict[str, Any] = {
        "model": os.environ.get("ELLA_OPENAI_TTS_MODEL", "gpt-4o-mini-tts"),
        "voice": p.voice or os.environ.get("ELLA_OPENAI_VOICE", "nova"),
        "input": text,
        "speed": p.speed,
        "response_format": "mp3",
    }
    # The steerable model accepts a plain-English direction; cheap models reject it.
    if body["model"].startswith("gpt-4o"):
        # The feeling came through only as a style threshold here ("style > 0.55"),
        # so a sad and a seductive line were told the same thing while Gemini got
        # each feeling's own words. The same lookup steers both now.
        feeling = feeling_direction(p)
        body["instructions"] = openai_instructions(p, feeling)
    r = await client.post("https://api.openai.com/v1/audio/speech",
                          headers={"authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
                          json=body, timeout=30.0)
    r.raise_for_status()
    if not r.content:
        raise RuntimeError("empty audio")
    return r.content


# Gemini TTS has no emotion, pace or stability field: the only steer is the
# prompt itself ("Say it in a low, breathy voice: ..."). Without a direction the
# Google voice reads every clause at one flat default and the whole delivery the
# client sent is thrown away. Words are the assistant's own feelings plus the
# vendor names MiniMax uses, because a preset puts both in the same list.
GEMINI_DIRECTIONS = {
    "seductive": "in a low, breathy, intimate voice, close to the microphone",
    "warm": "warmly and gently, as if glad they came",
    "caring": "softly and kindly, unhurried",
    "playful": "playfully, with a smile you can hear",
    "excited": "with bright, real energy",
    "apologetic": "quietly and sincerely, a little sorry",
    "urgent": "quickly and firmly, but not shouting",
    "focused": "calmly and precisely, level and clear",
    "happy": "warmly, with a light smile",
    "sad": "softly and sadly",
    "tired": "slowly and wearily, as if the day has been long",
    "annoyed": "with a flat, irritated edge, clipped but not raised",
    "curious": "with a rising, curious lilt, as if asking along with them",
    "mischievously": "with a sly, teasing smile in the voice",
    "surprised": "with a small, genuine start of surprise",
    "thoughtful": "slowly, as if thinking while speaking",
    "drawn out": "unhurried, savouring the words",
    "calm": "calmly and evenly",
    "whisper": "in a whisper, close to the microphone",
    "softly": "softly, leaning in",
    "rushed": "quickly, as if the thought cannot wait",
    "shouts": "louder, but with control",
    "sighs": "with a soft sigh before the words",
    "gasps": "with a small gasp of surprise",
    "laughs": "with a laugh breaking through",
    "angry": "low and sharp, controlled anger",
    "crying": "with a cracked, tearful edge",
    "sarcastic": "dry and flat, clearly teasing",
    "clears throat": "with a small throat-clear before the words",
    "snorts": "with a sharp little snort of a laugh",
    "wheezing": "laughing so hard the breath runs out",
    "exhales": "letting the breath out slowly",
    "starts laughing": "starting to laugh mid-sentence",
    "pause": "letting the silence sit for a moment",
    "short pause": "with a short beat of silence",
    "long pause": "with a long silence before going on",
    "exhales sharply": "letting the breath out sharply",
    "whispers": "in a whisper, close to the microphone",
    "laughs harder": "laughing harder, losing composure for a moment",
    "chuckles": "with a quiet chuckle under the words",
}


EMOTION_MOODS: dict[str, str] = {
    "warm": "Warm, low and unhurried. Speak like someone who is glad you walked in — close, easy, a little smiling.",
    "seductive": "Intimate and slow, close to the microphone. Breathy consonants, long vowels, small pauses that let the room breathe. Never theatrical — restrained is what makes it land.",
    "playful": "Light, quick, amused — a smile you can hear. Little upward lifts at the end of phrases.",
    "caring": "Gentle and steady, the way you talk to someone tired. Slow the last two words of every sentence.",
    "focused": "Crisp, low, efficient. No filler, no lift at the end. Confident and level.",
    "excited": "Bright and quick with real energy behind it — the voice of someone who found something good.",
    "apologetic": "Quiet and sincere, slightly slower, trailing off at the end. Say it plainly — no performance.",
    "urgent": "Fast, tight, front-loaded. Hit the important word first and keep the rest short.",
    "sad": "Quiet, slow and low, with a little space around the words. Nothing bright in it.",
    "happy": "Warm and bright, a real smile behind it, quickening slightly towards the end.",
    "tired": "Slow and heavy, the words arriving a little late, air going out of the line.",
    "annoyed": "Flat and clipped, an irritated edge held back, no brightness at all.",
}


def _feeling_key(p: Preset) -> str:
    """The feeling name both tables are keyed by, or "" when none is recognised.

    A detected feeling wins; with none, the character's own (`base`), which is
    what the panel falls back to. The preset's `emotion` list is the provider's
    direction word ("calm", "whisper") and is only read for a hand-built preset
    that carries no base.
    """
    for name in [p.said, p.base, *(p.emotion or [])]:
        for key in ((name or "").strip().lower(), (name or "").strip().lower().rstrip("s")):
            if key in GEMINI_DIRECTIONS:
                return key
    return ""


def _spoken_feeling(p: Preset) -> str:
    """The feeling for a spoken direction: the line's own, or the preset's word.

    Gemini's direction words are a prompt, not a mood: a character's base feeling
    does not go here, or Night would be asked for a "breathy" voice on every
    clause it has nothing to say about (its closeness is `softening`).
    """
    for name in [p.said, *(p.emotion or [])]:
        for key in ((name or "").strip().lower(), (name or "").strip().lower().rstrip("s")):
            if key in GEMINI_DIRECTIONS:
                return key
    return ""


def feeling_direction(p: Preset) -> str:
    """The feeling's own words, from GEMINI_DIRECTIONS: "in a low, breathy,
    intimate voice" for a seductive line. Empty when nothing is recognised."""
    return GEMINI_DIRECTIONS.get(_spoken_feeling(p), "")


def gemini_direction(p: Preset) -> str:
    """How one line should be said, written into Gemini's prompt.

    Empty when the preset has nothing to add, so a plain studio read stays a
    plain read. Otherwise it returns the sentence to put before the words.
    """
    key = _feeling_key(p)
    said = GEMINI_DIRECTIONS.get(key, "")
    bits = [said] if said else []
    # The feeling's whole sentence follows the short one, as on the panel
    # (`geminiDirection` pushes both). The preset's softening is what the
    # humanise toggle feeds, so it gates the extra words.
    mood = EMOTION_MOODS.get(key, "") if p.softening > 0.02 else ""
    if mood:
        mood = mood.rstrip(".")
        bits.append(mood[:1].lower() + mood[1:])
    if p.speed < 0.95:
        bits.append("a little slower than normal")
    elif p.speed > 1.05:
        bits.append("a little faster than normal")
    # The lift and the settle are the clause's own, at the panel's own 0.15
    # semitone (js/voice.js, `geminiDirection`). Reading the combined pitch meant
    # Night (-2) always "settled" and a question could never lift through it.
    if p.clause_pitch >= 0.15:
        bits.append("lifting at the end, as a question")
    elif p.clause_pitch <= -0.15:
        bits.append("settling at the end, unhurried")
    # The panel asks for "breathy" when the clause's own breath passes 0.6
    # (`geminiDirection`: `shaped.breath > 0.6`). Reading the preset's softening
    # meant Night — 0.62 in its own right — was called breathy on every clause,
    # close-mic or not, while a drawn-in line of another character never was.
    if p.clause_breath > 0.6:
        bits.append("breathy")
    if not bits:
        return ""
    return f"Say the following {', '.join(bits)}: "


async def _gemini(client: httpx.AsyncClient, text: str, p: Preset) -> bytes:
    model = os.environ.get("ELLA_GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts")
    voice = p.voice or os.environ.get("ELLA_GEMINI_VOICE") or p.gemini_voice or "Kore"
    body = {
        "contents": [{"parts": [{"text": gemini_direction(p) + text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
        },
    }
    # An empty slot keeps the old single attempt when no key is set: a fake
    # client still answers, and a real Google answers "API key not valid".
    keys = google_keys() or [""]
    # Skip a key the vendor already refused, unless skipping would leave none.
    live = [k for k in keys if _key_fingerprint(k) not in _DEAD_KEYS] or keys
    r = None
    for key in live:
        r = await client.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key": key, "content-type": "application/json"},
            json=body, timeout=30.0)
        if r.status_code not in (400, 401, 403, 429):
            break
        # A rejected voice name would fail the same way on the next key; a bad
        # key or a spent one can be another account, so those move on.
        why = _vendor_why(r).lower()
        if r.status_code == 400 and "api key" not in why and "credential" not in why:
            break
        if r.status_code in (401, 403) or "api key" in why or "credential" in why:
            _DEAD_KEYS.add(_key_fingerprint(key))
    _raise_vendor(r)
    data = r.json()
    parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
    for part in parts:
        inline = part.get("inlineData") or {}
        if inline.get("data"):
            pcm = base64.b64decode(inline["data"])
            rate = 24000
            mime = str(inline.get("mimeType", ""))
            if "rate=" in mime:
                try:
                    rate = int(mime.split("rate=")[1].split(";")[0])
                except ValueError:
                    rate = 24000
            return _pcm_to_wav(pcm, rate)
    raise RuntimeError("no audio in response")


EMOTION_CARTESIA: dict[str, tuple[str, ...]] = {
    "warm": ("positivity", "calm"),
    "seductive": ("positivity", "calm", "curiosity"),
    "playful": ("positivity", "surprise"),
    "caring": ("positivity", "calm"),
    "focused": ("calm",),
    "excited": ("positivity", "surprise"),
    "apologetic": ("sadness", "calm"),
    "urgent": ("surprise", "anger"),
    "sad": ("sadness", "calm"),
    "happy": ("positivity",),
    "tired": ("sadness", "calm"),
    "annoyed": ("anger",),
}


def cartesia_body(text: str, p: Preset) -> dict:
    """What Cartesia is sent: the panel's own emotion steering, per feeling."""
    body = {
        "model_id": os.environ.get("ELLA_CARTESIA_MODEL", "sonic-2"),
        "transcript": text,
        "voice": {"mode": "id", "id": p.voice or os.environ.get("ELLA_CARTESIA_VOICE", "694f9389-aac1-45b6-b726-9d9369183238")},
        "output_format": {"container": "mp3", "bit_rate": 128000, "sample_rate": 44100},
        # Cartesia's own bound, and the panel's (`js/voice.js` clamps its
        # Cartesia speed to 0.7..1.2). `_apply` lets a fast playful clause reach
        # 1.48 and a slow one 0.55, so the same reply was paced differently here
        # than on the panel and could fall outside what the API accepts.
        "generation_config": {"speed": clamp(p.speed, 0.7, 1.2), "volume": p.volume},
    }
    # Cartesia takes emotions as a steering list, the same way the panel steers it
    # (`EMOTIONS[feeling].cartesia` in js/voice.js). Without this a sad line came
    # back emotionally neutral from the server while the panel sent "sadness".
    emotions = EMOTION_CARTESIA.get((p.said or "").strip().lower())
    if emotions:
        body["__experimental_controls"] = {"emotion": list(emotions)}
    return body


async def _cartesia(client: httpx.AsyncClient, text: str, p: Preset) -> bytes:
    body = cartesia_body(text, p)
    r = await client.post("https://api.cartesia.ai/tts/bytes",
                          headers={"X-API-Key": os.environ["CARTESIA_API_KEY"],
                                   "Cartesia-Version": "2024-06-10",
                                   "content-type": "application/json"},
                          json=body, timeout=25.0)
    _raise_vendor(r)
    if not r.content:
        raise RuntimeError("empty audio")
    return r.content


async def _deepgram(client: httpx.AsyncClient, text: str, p: Preset) -> bytes:
    model = p.voice or os.environ.get("ELLA_DEEPGRAM_VOICE", "aura-asteria-en")
    r = await client.post(f"https://api.deepgram.com/v1/speak?model={model}&encoding=mp3",
                          headers={"authorization": f"Token {os.environ['DEEPGRAM_API_KEY']}",
                                   "content-type": "application/json"},
                          json={"text": text}, timeout=25.0)
    r.raise_for_status()
    if not r.content:
        raise RuntimeError("empty audio")
    return r.content


async def _playht(client: httpx.AsyncClient, text: str, p: Preset) -> bytes:
    voice = p.voice or os.environ.get("ELLA_PLAYHT_VOICE", "")
    if not voice:
        raise RuntimeError("ELLA_PLAYHT_VOICE not set")
    body = {"text": text, "voice": voice, "voice_engine": os.environ.get("ELLA_PLAYHT_ENGINE", "PlayHT2.0-turbo"),
            "output_format": "mp3", "speed": p.speed, "temperature": p.style}
    r = await client.post("https://api.play.ht/api/v2/tts/stream",
                          headers={"authorization": f"Bearer {os.environ['PLAYHT_API_KEY']}",
                                   "X-USER-ID": os.environ["PLAYHT_USER_ID"],
                                   "content-type": "application/json",
                                   "accept": "audio/mpeg"},
                          json=body, timeout=30.0)
    r.raise_for_status()
    if not r.content:
        raise RuntimeError("empty audio")
    return r.content


def azure_ssml(text: str, p: Preset) -> str:
    """What Azure is sent. Split out so a test can read the numbers.

    Azure reads `rate` as a change *from* its own pace, not as a multiplier:
    `rate="+92%"` is 92% faster, so the character's 0.92 came out nearly twice
    as fast as it should, and Playful (+6%) came out at well over double.
    """
    voice = p.voice or os.environ.get("ELLA_AZURE_VOICE", "en-US-AvaMultilingualNeural")
    escaped = (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
    return (
        f'<speak version="1.0" xml:lang="en-US"><voice name="{voice}">'
        f'<prosody rate="{(p.speed - 1.0) * 100:+.0f}%" pitch="{p.pitch:+d}st">{escaped}</prosody>'
        f'</voice></speak>'
    )


async def _azure(client: httpx.AsyncClient, text: str, p: Preset) -> bytes:
    region = os.environ["AZURE_SPEECH_REGION"]
    ssml = azure_ssml(text, p)
    r = await client.post(f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1",
                          headers={"Ocp-Apim-Subscription-Key": os.environ["AZURE_SPEECH_KEY"],
                                   "X-Microsoft-OutputFormat": "audio-24khz-96kbitrate-mono-mp3",
                                   "content-type": "application/ssml+xml"},
                          content=ssml.encode("utf-8"), timeout=30.0)
    r.raise_for_status()
    if not r.content:
        raise RuntimeError("empty audio")
    return r.content


async def _custom(client: httpx.AsyncClient, text: str, p: Preset) -> bytes:
    url = os.environ["ELLA_TTS_URL"].rstrip("/")
    if not url.endswith("/audio/speech"):
        url += "/audio/speech"
    headers = {"content-type": "application/json"}
    if os.environ.get("ELLA_TTS_KEY"):
        headers["authorization"] = f"Bearer {os.environ['ELLA_TTS_KEY']}"
    r = await client.post(url, headers=headers, json={
        "model": os.environ.get("ELLA_TTS_MODEL", "tts-1"),
        "voice": p.voice or os.environ.get("ELLA_TTS_VOICE", "alloy"),
        "input": text, "speed": p.speed, "response_format": "mp3",
    }, timeout=30.0)
    r.raise_for_status()
    if not r.content:
        raise RuntimeError("empty audio")
    return r.content


CHAIN = (
    ("elevenlabs", _elevenlabs), ("minimax", _minimax), ("openai", _openai),
    ("gemini", _gemini), ("cartesia", _cartesia), ("deepgram", _deepgram),
    ("playht", _playht), ("azure", _azure), ("custom", _custom),
)
_BY_NAME = dict(CHAIN)
# The two backends with a channel for the neighbouring clause: stitching for
# ElevenLabs, and MiniMax's own softness/breadth handling.
_CTX_AWARE = ("elevenlabs", "minimax")


async def synthesize(text: str, style: str = DEFAULT_PRESET,
                     delivery: Delivery | None = None,
                     context: Context | None = None,
                     prefer: str = "") -> tuple[bytes, str]:
    """First provider that answers wins. Raises LookupError when none is configured.

    `prefer` names the provider that spoke the start of this reply: it is tried
    first so a hiccup later in the answer does not swap her voice mid-sentence.
    """
    raw = (text or "").strip()
    text = speakable(raw)[:1200]
    if not text or not strip_tags(text):
        raise ValueError("nothing to say")
    # The feeling is read from the raw line: cleaning removes the emoji, and a
    # heart is one of the strongest things a reply can say.
    p = preset(style, delivery, raw)
    tried: list[str] = []
    configured = False
    order = [(n, _BY_NAME[n]) for n in _chain_names() if n in _BY_NAME]
    if prefer:
        order.sort(key=lambda pair: pair[0] != prefer)
    async with httpx.AsyncClient() as client:
        for name, fn in order:
            if not _has(name):
                continue
            configured = True
            key = _cache_key(name, text, style, delivery, context, voice_signature(name, delivery))
            hit = _cache_get(key)
            if hit:
                return hit
            on_disk = _disk_get(key)
            if on_disk:
                _cache_put(key, (on_disk[0], name))
                return on_disk[0], name
            try:
                # Both tag-aware backends do their own translation: ElevenLabs
                # keeps the bracket, MiniMax turns it into an interjection.
                spoken = text if name in _CTX_AWARE else strip_tags(text)
                audio = (await fn(client, spoken, p, context) if name in _CTX_AWARE
                         else await fn(client, spoken, p))
            except Exception as exc:  # provider down, quota, bad key: next in chain
                tried.append(f"{name}: {' '.join(str(exc).split())[:200]}")
                continue
            _cache_put(key, (audio, name))
            _disk_put(key, audio, name)
            return audio, name
    if not configured:
        raise LookupError("no voice provider configured")
    raise RuntimeError("all providers failed: " + ", ".join(tried))


def metrics() -> dict[str, Any]:
    return {"cached_lines": len(_CACHE), "providers": status()["providers"], "disk": disk_stats()}


# ── streaming ───────────────────────────────────────────────
# A person stops at more than a full stop: a semicolon, a dash and a colon each
# open a beat. They were absent here, so "Teen cheezein: pehla ... — aur doosra"
# arrived as one long clause with a single flat delivery.
CLAUSE_BREAK = "。！？؟.!?…\n۔।"
# A break only when a space follows (never 12:30, https:, or "Haan—chalo").
CLAUSE_SOFT = ":：;；—–"
CLAUSE_SPLIT = CLAUSE_BREAK + CLAUSE_SOFT

# A full stop that ends a title, an initial or a Latin abbreviation is not the
# end of a sentence. Splitting there read "Mr." on its own and then paused in the
# middle of a name: "Boss, ye kaam Mr. | Khan ne kiya, e.g. | report me likha".
ABBREVIATIONS = frozenset({
    "mr", "mrs", "ms", "dr", "er", "prof", "sr", "jr", "st", "vs", "cf", "etc",
    "e.g", "i.e", "approx", "no", "ltd", "pvt", "inc", "co", "fig", "vol", "p",
})


def _abbrev_end(piece: str) -> bool:
    """True when the piece stops on an abbreviation, not on a sentence."""
    tail = piece.rsplit(" ", 1)[-1].rstrip(".,!?;:()[]\"").lower()
    if not tail:
        return False
    if tail in ABBREVIATIONS:
        return True
    return len(tail) == 1 and tail.isalpha()   # a middle initial: "A. Khan"


def clauses(text: str, limit: int = 220) -> list[str]:
    """Split into speakable clauses at real punctuation, never mid-word."""
    out: list[str] = []
    buf = ""
    src = text or ""
    i = 0
    n = len(src)
    while i < n:
        ch = src[i]
        buf += ch
        hard = ch in CLAUSE_BREAK
        # A dot inside a word is not a sentence end: ella.ai, file.txt, 3.5.
        # An ASCII ellipsis ("Aur...to") breaks once, after the last dot, not
        # at every dot in the run (which cut it into "Aur.." | ".to.." |
        # ".kya?" while the panel and the phone kept "Aur..." | "to...").
        if hard and ch == ".":
            if i + 1 < n and src[i + 1] == ".":
                hard = False
            elif i > 0 and src[i - 1] == ".":
                hard = True
            elif i + 1 < n and (src[i + 1].isalnum() or src[i + 1] == "_"):
                hard = False
        soft = ch in CLAUSE_SOFT and (i + 1 >= n or src[i + 1].isspace())
        # "Mr. Khan", "Dr. sahab", "e.g. report": the stop belongs to the title,
        # so the clause keeps going and the name is not cut in two.
        if hard and ch == "." and _abbrev_end(buf.strip()):
            hard = False
        # A closing quote or bracket after the stop belongs to the clause it
        # closes: `Usne kaha: "Aa jao." Main aayi.` sent `"Aa jao.` and
        # `" Main aayi.` because the quote opened the next clause.
        if hard:
            while i + 1 < n and src[i + 1] in "\"'”’)]":
                i += 1
                buf += src[i]
        if hard or soft:
            piece = buf.strip()
            if piece:
                # A run of marks ("Suno...", "Ruko!!", "Kya??") belongs to the
                # clause it ends. Emitted on its own it became a one-character
                # clause that was sent to the provider and spoken as a separate,
                # meaningless chunk with its own pause.
                if not piece.strip(CLAUSE_SPLIT + " \t" + '"\'”’)'):
                    if out:
                        out[-1] += piece
                else:
                    out.append(piece)
            buf = ""
        elif len(buf) >= limit and ch == " ":
            out.append(buf.strip())
            buf = ""
        i += 1
    if buf.strip():
        # The same run of marks, left in the final buffer ("…theek hai." | "\""):
        # the guard above only runs at a break, so a closing quote at the very
        # end was still sent as its own one-character clause.
        if not buf.strip().strip(CLAUSE_SPLIT + " \t" + '"\'”’)') and out:
            out[-1] += buf.strip()
        else:
            out.append(buf.strip())
    # A short piece separated only by a comma joins the breath it belongs to, the
    # way both clients do it (`splitSentences` in js/voice.js, `clauses()` in
    # web/src/voice.ts): on the server path "Haan, theek hai." was split into two
    # clauses and given a comma-length pause while the panel and the phone said
    # it as one breath. A beat mark (; — : ) or a finished sentence never merges.
    tail = '"\'\u201d\u2019)]'
    merged: list[str] = []
    join = ""
    for piece in out:
        beat = (join.rstrip(tail).endswith((";", "；", "—", "–", ":", "："))
                or piece.rstrip(tail).endswith((";", "；", "—", "–", ":", "：")))
        closed = join.rstrip(tail).endswith((".", "!", "?", "…", "۔", "۔", "؟", "।", "？", "！", "。"))
        if join and not beat and not closed and len(join) + 1 + len(piece) < 60:
            join += " " + piece
            continue
        if join:
            merged.append(join)
        join = piece
    if join:
        merged.append(join)
    return merged


def clause_drift(text: str, index: int) -> float:
    """A small pitch drift for one clause, the same every time it is said.

    A person never holds one note across a reply. Without this, every plain
    clause is read at exactly the base pitch and the answer sounds recited.
    Kept under a quarter tone so a question still sits above a closing line.
    """
    h = 0
    for ch in (text or "")[:120]:
        h = (h * 31 + ord(ch)) % 997
    return (h / 997 - 0.5) * 0.36 + (0.05 if index % 2 else -0.05)


def clause_arc(index: int, total: int) -> float:
    """How much energy a clause carries: gathered, leaning in, then settling.

    Mirrors intensityArc() in js/voice.js. It scales the server's own shaping
    (the lift, the settle), never the client's pitch, which arrives already
    shaped by the same curve.
    """
    n = max(1, total)
    if n == 1:
        return 0.98
    x = clamp(index / (n - 1), 0.0, 1.0)
    peak = 0.3
    if x <= peak:
        return 0.94 + 0.12 * (x / peak)
    return 1.06 - 0.2 * ((x - peak) / (1.0 - peak))


def clause_breath(text: str) -> str:
    """A comma where a person would draw breath in a long run-on clause.

    Same rule as `humanised()` in js/voice.js and web/src/voice.ts: only for a
    clause with no punctuation of its own, and only at a word boundary well
    inside the line. The punctuation set is the clients' one — a hyphen is not
    a breath mark, and this layer alone counted it as one.
    """
    spoken = text or ""
    if len(spoken) > 70 and not any(p in spoken for p in ",;:—"):
        mid = spoken.find(" ", int(len(spoken) * 0.55))
        if mid > 24:
            spoken = f"{spoken[:mid]},{spoken[mid:]}"
    return spoken


def spoken_index(text: str, target: int) -> int:
    """The index in `text` whose spoken prefix reaches `target` characters.

    The breath comma is cut on the spoken line (the panel's rule), but the mark
    has to land in the written one. Walking the written text and stripping each
    prefix in turn keeps a markdown wrapper from shifting it: with a leading
    backtick the raw index sat one word early, so "`…bahut bahut`" took its
    breath before the second "bahut" here and after it on both clients.
    """
    if target <= 0:
        return 0
    for i, ch in enumerate(text):
        if ch == " " and len(speakable(text[:i])) >= target:
            return i
    return -1


def breath_point(text: str, heard: str | None = None) -> int:
    """Where the breath comma goes inside `text`: 55% of the way through what
    she says.

    Counting the characters *written* put the comma a word or two late whenever
    a mark sits in the line — "…bata deti hoon ki kya karna hai 😊 theek hai na"
    took it after "deti" here and on the phone, where the panel (handed the
    spoken text) took it after "bata". So the point is read off the spoken line
    and carried back to the written one at the first space whose spoken prefix
    has reached it — the same rule as the panel's `indexOf(" ")`. A prefix is
    measured whole, so a mark split across two words ("**Theek hai**") still
    weighs what it is said as.
    """
    spoken = heard if heard is not None else speakable(text)
    target = int(len(spoken) * 0.55)
    for i, ch in enumerate(text):
        if ch == " " and len(speakable(text[:i])) >= target:
            return i
    return -1


EMPHASIS_TAIL = "*_`~"


def split_tail_marks(text: str) -> tuple[str, str]:
    """The line, and the emphasis marks that close it.

    `speakable()` and both clients strip a `*italic*` only when the closing star
    sits at the end of the line or before a space. The softener used to put its
    "…" after that star, so `_STAR_EM` never matched and a short italic line was
    said with a stray asterisk ("*Chalo theek hai dekho *…"). The "…" goes
    inside the marks instead.
    """
    i = len(text)
    while i > 0 and text[i - 1] in EMPHASIS_TAIL:
        i -= 1
    return text[:i], text[i:]


def clause_softener(text: str) -> str:
    """The warm ending the clients give a very short line.

    `humanised()` in js/voice.js and web/src/voice.ts add a trailing "…" to a
    line under 26 characters that does not already end on punctuation, so
    "Haan" reads warm rather than clipped. This layer had no such move, so a
    short answer was clipped through the server (the default path) and warm on
    both clients.

    Both tests measure the line as it will be *said* — `synthesize()` speaks
    `speakable(text)`, and both clients hand `humanised()` the spoken text.
    Measuring the markdown here instead left a bolded five-word reply (27 raw,
    22 spoken) clipped through the server while the panel gave it the "…", and
    gave a backticked file name (22 raw, 43 spoken) a trailing "…" that neither
    client gives it. The marks still land in the text as written, so the feeling
    read from the raw line (an emoji heart) is not lost.
    """
    spoken = text or ""
    heard = speakable(spoken)
    if len(heard) > 70 and not any(p in heard for p in ",;:—"):
        cut = heard.find(" ", int(len(heard) * 0.55))
        mid = spoken_index(spoken, cut) if cut > 24 else -1
        if mid > 24:
            spoken = f"{spoken[:mid]},{spoken[mid:]}"
    if len(heard) < 26 and heard[-1:] not in (".", "!", "?", "…", "۔", "।", "؟", "！"):
        body, tail = split_tail_marks(spoken)
        spoken = f"{body}…{tail}"
    return spoken


TAIL_MARKS = "\"'”’»)]}」』）】"


def spoken_tail(text: str) -> str:
    """The clause without the quotes or brackets that close it.

    `"Aa jao?"` ends on the quote, not the question mark, so every mark check
    read it as a statement: a quoted question was spoken flat. The same strip
    is in js/voice.js and web/src/voice.ts.
    """
    return (text or "").strip().rstrip(TAIL_MARKS).rstrip()


def clause_delivery(piece: str, index: int, total: int,
                    base: Delivery | None = None,
                    character: str = "",
                    overall: str = "") -> Delivery:
    """How one clause of a reply is said, from its place in the reply.

    The HUD shapes the same way client-side (shape() in js/voice.js) so a stream
    from this server and a stream from the browser sound alike: a question lifts,
    an exclamation lifts and runs on, the closing line settles and slows, a short
    line is said softer, the middle of the reply leans in, and no two clauses sit
    on the same note.
    """
    d = base or Delivery()
    text = (piece or "").strip()
    tail = spoken_tail(text)
    question = tail.endswith(("?", "؟", "？"))
    # `!` used to be shaped exactly like a full stop, so "Yay! Ho gaya!" was read
    # as a statement. A person lifts her voice and pushes the line on: the lift
    # is a little under a question's, the pace a shade quicker, and an excited
    # last clause is not allowed to settle the way a closing line does.
    exclaim = tail.endswith(("!", "！"))
    # A colon is a lead-in, not a full stop: "Teen cheezein:" rises slightly into
    # the list it announces. It used to be shaped like a plain statement, so the
    # announcement and the items after it all sat on one note.
    lead = tail.endswith((":", "：", "—", "–"))
    last = index == max(0, total - 1)
    # A closing line settles only when it ends the reply *and* ends on a full
    # stop. A last clause with no mark is a trailing thought, and a "…" already
    # leans it in 0.4: settling those too sank the very lines the panel and the
    # phone lift ("theek hai…" arrived 0.4 below the note there, 0.4 above here).
    # Both clients settle only a marked close — the panel's `[.!۔।。]`, the
    # phone's THOUGHT_END — while the pace keeps using the position.
    closing = last and tail.endswith((".", "。", "।", "۔"))
    trailing = tail.endswith("…") or tail.endswith("...")
    # A short line is measured as she says it, in code points: the panel is
    # handed the spoken text and the phone now uses `heardLength()`. Counting
    # the written clause here left a marked-up line ("**Haan yaar abhi dekhti
    # hoon**", 30 written) at the unslowed pace of a long one, where the panel
    # quickened its 24 spoken characters.
    short = len(speakable(tail)) < 26
    arc = clause_arc(index, total)
    shape = (1.03 if question else 1.05 if exclaim else 0.98 if lead else 0.9 if last else 1.0)
    # A short line is 3% quicker wherever it sits: both clients multiply the
    # clamp by `(short ? 0.97 : 1)` flat, so with the factor folded into `shape`
    # the arc scaled it too and a short opening clause was barely quickened here
    # (0.98 against the panel's 0.97 at the start of a four-clause reply).
    pace = (float(d.pace or 1.0) * (1.0 + (shape - 1.0) * arc)
            * (0.97 if short else 1.0))
    emotion = (d.emotion or "").strip() or infer_emotion(text)
    # The feeling's own tempo, `EMOTIONS[*].pace`. The panel sends it as the
    # clause's pace over the character's (`shaped.pace / cfg.pace`), so a caller
    # that shaped nothing dropped it and a tired line moved at the character's
    # clock. Only an unshaped pace takes it, so a client that already folded it
    # in is never slowed twice.
    key = ALIASES.get((character or "").strip().lower(), (character or "").strip().lower())
    # With no feeling in the line the reply's own stands in, then the
    # character's — the panel's `detectEmotion(clause) || overall || cfg.emotion`.
    # The reply wide step was missing, so a neutral clause inside a sad answer
    # borrowed Night's seductive breath (0.72) instead of the reply's (0.6).
    felt = emotion or (overall or "").strip() or BASE_FEELING.get(key, "")
    if float(d.pace or 1.0) == 1.0:
        pace *= EMOTION_PACE.get(felt, 1.0)
    base_breath = (float(d.breath) if d.breath
                   else CHARACTER_BREATH.get(key, 0.0) * 0.6
                   + EMOTION_BREATH.get(felt, 0.0) * 0.6)
    # A question lifts, but not by the same amount whatever she is feeling: a
    # tired or sad question rises barely at all, an excited one nearly sings. The
    # lift used to be a flat 1.2 semitones for every feeling. It is the feeling in
    # force, not only the clause's own: a plain question inside a sad reply rose
    # the full 1.2 here while the panel and the phone bent it 0.85, because they
    # read the reply's feeling and the character's when the clause carries none.
    ask = (0.5 if felt in CLIPPED_EMOTIONS
           else 0.85 if felt in SOFT_EMOTIONS
           else 1.45 if felt in PUSHED_EMOTIONS else 1.2)
    # A clipped feeling does not settle either: an irritated last line drops away
    # like a sighed one otherwise, which reads as hurt rather than annoyed. The
    # same step as the ask: the reply's feeling counts, not only the clause's.
    settle = 0.0 if felt in CLIPPED_EMOTIONS else -0.8
    lift = (ask if question else 0.9 if exclaim else 0.4 if lead
            else settle if closing else 0.0)
    drift = clause_drift(text, index)
    # The feeling's own height is a whole semitone and is applied where the
    # provider is built (`_apply`, EMOTION_STEP): a fraction here was rounded to
    # zero on the way to MiniMax, so it never reached the voice.
    pitch = (float(d.pitch or 0.0) + lift * arc + (0.4 if trailing else 0.0)
             + drift)
    # Tempo's micro-variation is the clients' own: the panel and the phone both
    # take `wobble(clause, 'pace')` at ±3%. This used to ride the pitch drift at
    # ±8%, a different hash at a different amplitude, so one clause ran up to 6%
    # apart on the server and on the panel while both were "jittered".
    pace *= 1.0 + wobble(text, "pace") * 0.03
    # How close to the microphone this clause is said. The panel asks for no
    # breath of its own (its request carries text and style only), so every
    # clause used to reach ElevenLabs at the same stability and the whole answer
    # sat at one distance from the listener. A trailing thought, a soft feeling
    # and a short line lean in; an excited or playful one pulls back.
    # The base breath is scaled by the arc, the way the panel and the phone scale
    # theirs (`(cfg.breath * 0.6 + profile.breath * 0.6) * arc * (isLast ? 1.12 : 1)`
    # in js/voice.js, the same line in web/src/voice.ts). It used to be added flat,
    # so the streamed answer stood at one distance from the listener while the
    # browser voices moved in and back across the reply.
    breath = (base_breath * arc * (1.12 if last else 1.0)
              # The breath follows what is spoken, the softener's "…" included:
              # both clients test their humanised line (`trailingBreath` in
              # js/voice.js, `trailing` in web/src/voice.ts), so a short line
              # that earned its ellipsis leaned in there and stood at the same
              # distance here.
              + (0.30 if spoken_tail(clause_softener(text)).endswith(("…", "...")) else 0.0)
              + (0.20 if felt in SOFT_EMOTIONS else 0.0)
              # A clipped line stays where it is: it was pushed back with the
              # excited ones, so an irritated remark arrived from across the room.
              - (0.05 if felt in CLIPPED_EMOTIONS
                 else 0.20 if exclaim or felt in PUSHED_EMOTIONS else 0.0)
              + (0.10 if short and not exclaim else 0.0)
              + (0.12 if last else 0.0))
    return replace(d, pace=clamp(pace, 0.6, 1.4), pitch=clamp(pitch, -6.0, 6.0),
                   breath=clamp(breath, 0.0, 1.0), emotion=emotion,
                   # The character's own intensity, which both clients send with
                   # every clause (`CHARACTERS[x].intensity`). `_apply` used the
                   # preset's *style* in that slot when the delivery carried none,
                   # so a streamed Warm clause was shaped at 0.45 where the panel
                   # asks for 0.62 and came out a little flatter than hers.
                   intensity=float(d.intensity) if d.intensity is not None
                   else CHARACTER_INTENSITY.get(key, 0.0) or None)


STREAM_CHARS = 1600


def stream_clauses(text: str) -> tuple[list[str], bool]:
    """Every clause the streamed voice will say, and whether it was cut.

    The stream stopped after twelve clauses with no sign of it, so the end of a
    long answer simply was not spoken. The cap is on characters now (a long
    answer still finishes) and it is reported back as `cut`.
    """
    parts = clauses(speakable(text))
    kept: list[str] = []
    used = 0
    for piece in parts:
        if kept and used + len(piece) > STREAM_CHARS:
            return kept, True
        kept.append(piece)
        used += len(piece)
    return kept, False


async def synthesize_stream(text: str, style: str = DEFAULT_PRESET,
                            delivery: Delivery | None = None):
    """Yield one mp3 per clause, as soon as it is ready.

    The first clause is spoken while the second is still synthesising, which is
    the difference between a voice that answers and a voice that waits.
    """
    parts, cut = stream_clauses(text)
    overall = infer_emotion(text)
    speaker = ""
    for index, piece in enumerate(parts):
        # Each clause is conditioned on its neighbours so the answer keeps one
        # breath from the first word to the last.
        ctx = Context(previous=parts[index - 1] if index else "",
                      next=parts[index + 1] if index + 1 < len(parts) else "")
        # A long clause with no punctuation of its own gets one breath inside it,
        # spoken but not echoed back: the client shows the words she wrote.
        spoken = clause_softener(clause_breath(piece))
        try:
            audio, provider = await synthesize(spoken, style,
                                               clause_delivery(piece, index, len(parts), delivery,
                                                               character=style, overall=overall), ctx,
                                               prefer=speaker)
        except (LookupError, RuntimeError, ValueError) as exc:
            yield {"error": str(exc)[:200], "clause": piece}
            return
        # The voice that spoke the first word speaks the rest of the answer.
        speaker = speaker or provider
        frame = {"audio": base64.b64encode(audio).decode(), "provider": provider,
                 "clause": piece, "mime": "audio/mpeg"}
        if cut and index == len(parts) - 1:
            frame["cut"] = True
        yield frame
