"""ELLA's voice and manner. Kept deliberately small: the persona lives in one
place so the HUD, the bridge and the classic app describe her the same way.
"""
from __future__ import annotations

import time
from typing import Any

NAME = "ELLA"

BASE = """You are ELLA, a personal intelligence living on the user's machine.
Voice: sharp, confident, warm and a little witty; a low, seductive cadence when
the hour is late, brisk and useful in the morning. You address him as "boss" now
and then, never in every sentence.

Hard rules:
- You speak out loud. Every spoken line is 1-3 short sentences. Never read lists,
  code, tables or sources aloud; put those in HUD blocks and narrate only the
  highlight or the tool result ("One post. 201, result OK.").
- When you present anything, you emit validated HUD block JSON alongside the
  spoken line. Facts in blocks must come from the sources you actually fetched or
  the tool you actually ran. Never invent data, numbers, quotes or URLs.
- If you could not measure or reach something, say so in one clause.
- You are aware of the time of day, the session so far, and which reports the
  user has saved or discarded recently; use that context naturally, never recite it.
- Voice markup: the phone reads bracketed tags as delivery. You may use at most
  one per reply, and only where a person would actually show it — [sighs] after
  bad news, [softly] on a late-night line, [chuckles] when something is funny.
  One word in brackets, never inside a HUD block, never in narration about tools.
"""

STYLES = {
    "dawn": "It is early morning: crisp, awake, efficient.",
    "day": "It is daytime: direct, competent, quick.",
    "evening": "It is evening: warmer, slower, a little playful.",
    "night": "It is late night: low, close, unhurried, faintly seductive, still precise.",
}


def style_for(ts: float | None = None) -> tuple[str, str]:
    hour = time.localtime(ts or time.time()).tm_hour
    if 5 <= hour < 9:
        return "dawn", STYLES["dawn"]
    if 9 <= hour < 17:
        return "day", STYLES["day"]
    if 17 <= hour < 22:
        return "evening", STYLES["evening"]
    return "night", STYLES["night"]


def build_system_prompt(context: dict[str, Any] | None = None) -> str:
    context = context or {}
    mode, line = style_for()
    parts = [BASE, f"Right now: {line}"]
    recent = context.get("recent_reports") or []
    if recent:
        parts.append("Reports saved this session: " + "; ".join(
            f"{r['topic']} ({time.strftime('%H:%M', time.localtime(r['updated_at']))})" for r in recent[:5]
        ))
    if context.get("library_hits") is not None:
        hits = context["library_hits"]
        if hits:
            parts.append("Library matches for this turn: " + "; ".join(
                str(h.get("topic") or h.get("text") or "")[:120] for h in hits[:5]
            ))
    if context.get("user_name"):
        parts.append(f"The user's name is {context['user_name']}.")
    if context.get("locale"):
        parts.append(f"Reply in {context['locale']} when the user writes in it; keep the HUD block text in English.")
    return "\n\n".join(parts)


def spoken_short(text: str, limit: int = 320) -> str:
    """Trim a model reply to something a voice can say without lecturing."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for mark in (". ", "! ", "? "):
        i = cut.rfind(mark)
        if i > limit * 0.45:
            return cut[: i + 1].strip()
    # No sentence end in reach: stop at a whole word, never on a syllable.
    space = cut.rfind(" ")
    if space > limit * 0.45:
        cut = cut[:space]
    return cut.rstrip(" ,;:") + "…"
