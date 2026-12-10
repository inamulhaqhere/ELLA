"""A daily cost cap, and what happens when it is reached.

Nothing here is silent: the chat loop asks before it spends, the voice route
asks before it hires a paid synthesiser, and when the cap is gone ELLA keeps
talking on the free chain (browser voice, local core). A hard stop that turns
the assistant mute is not a budget, it is a surprise.
"""

from __future__ import annotations

import os
import time
from typing import Any

from . import ops

DEFAULT_CAP = 2.0          # USD per day; 0 disables the cap entirely
FREE_VOICE_AT = 0.10       # below 10 % left, only free voices
_WARN: dict[str, float] = {}


def cap() -> float:
    raw = os.environ.get("ELLA_DAILY_USD_CAP", "").strip()
    try:
        return float(raw) if raw else DEFAULT_CAP
    except ValueError:
        return DEFAULT_CAP


async def state(db) -> dict[str, Any]:
    today = await ops.spend_today(db)
    limit = cap()
    spent = float(today.get("total") or 0.0)
    left = max(0.0, limit - spent) if limit > 0 else float("inf")
    exceeded = limit > 0 and spent >= limit
    ratio = 0.0 if limit <= 0 else min(1.0, spent / limit)
    return {
        "cap_usd": limit, "spent_usd": round(spent, 6), "left_usd": round(left, 6) if limit > 0 else None,
        "ratio": round(ratio, 4), "exceeded": exceeded, "day": today.get("day"),
        "by_provider": today.get("by_provider", []),
        "tokens": int(today.get("tokens") or 0),
        "tokens_in": int(today.get("tokens_in") or 0),
        "tokens_out": int(today.get("tokens_out") or 0),
        "calls": int(today.get("calls") or 0),
        "free_voice": exceeded or (limit > 0 and left <= limit * FREE_VOICE_AT),
    }


async def allow(db, kind: str = "cloud") -> dict[str, Any]:
    """Ask before a paid call. Returns {ok, reason, state, free_voice}."""
    st = await state(db)
    if st["exceeded"]:
        return {"ok": False, "reason": f"daily cap ${st['cap_usd']:.2f} reached ({kind} is paused)",
                "state": st, "free_voice": True}
    if st["free_voice"]:
        return {"ok": True, "reason": "close to the cap: free chains only", "state": st, "free_voice": True}
    return {"ok": True, "reason": "under cap", "state": st, "free_voice": False}


def local_only() -> bool:
    """Env switch for a hard local day: ELLA_LOCAL_ONLY=1."""
    return os.environ.get("ELLA_LOCAL_ONLY", "").strip().lower() in ("1", "on", "true", "yes")


def warn_once(key: str, every: float = 3600) -> bool:
    now = time.time()
    last = _WARN.get(key, 0.0)
    if now - last < every:
        return False
    _WARN[key] = now
    return True
