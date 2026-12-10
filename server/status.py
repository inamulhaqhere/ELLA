"""What is left — usage we measured, and remaining only when a vendor said so.

Vendors mostly expose *usage*, not *remaining*: a spend figure times a price
list gives a guess, never a number. Only response headers carry a real
remaining figure, and only Anthropic and the OpenAI family send them. Google
sends none.

So this module has one rule: a remaining figure appears with its source
(`vendor response header`), or it does not appear at all and the reason is
said out loud. It is the same honesty the chat loop already uses when a turn
fails — moved one step earlier, to before the turn is spent.
"""
from __future__ import annotations

from typing import Any

from . import budget, keymodels, providers

REMAINING_NOTE = (
    "remaining is not something the vendors email us: it is only real when the "
    "last reply carried it in a response header, otherwise only usage is known"
)


def _k(n: float) -> str:
    return f"{n / 1000:.1f}k" if abs(n) >= 1000 else f"{int(n)}"


def _when(secs: int) -> str:
    if secs >= 3600:
        return f"{secs / 3600:.1f}h"
    if secs >= 60:
        return f"{secs // 60} min"
    return f"{max(1, secs)}s"


def _line(st: dict[str, Any], brains: list[dict[str, Any]], cool: dict[str, Any]) -> str:
    bits = [f"today {_k(st.get('tokens') or 0)} tokens"]
    spent = float(st.get("spent_usd") or 0.0)
    cap = float(st.get("cap_usd") or 0.0)
    if cap > 0:
        bits.append(f"${spent:.2f} of ${cap:.2f} ({int(round(float(st.get('ratio') or 0) * 100))}%)")
    else:
        bits.append(f"${spent:.2f} (no cap set)")
    bits.append(f"{len(brains)} brain{'s' if len(brains) != 1 else ''} ready")
    for pid, row in cool.items():
        label = next((b["label"] for b in brains if b["id"] == pid), pid)
        bits.append(f"{label} cooling {_when(row['secs'])} ({row['reason']})")
    return " · ".join(bits)


async def brief(db) -> dict[str, Any]:
    """The honest status of the day: usage, budget, ready brains, what is left."""
    st = await budget.state(db)
    cool = providers.cooling()
    lim = providers.limits()
    brains: list[dict[str, Any]] = []
    for p in providers.chain():
        row: dict[str, Any] = {
            "id": p.id, "label": p.label, "model": p.model(),
            "remaining": None, "remaining_source": None,
            "cooldown": cool.get(p.id),
            "live_models": None, "free_models": None,
        }
        seen = keymodels.cached(p.id)
        if seen:
            row["live_models"] = len(seen.get("models") or [])
            row["free_models"] = len(seen.get("free") or [])
        if p.id in lim:
            row["remaining"] = lim[p.id]
            row["remaining_source"] = lim[p.id].get("source")
        brains.append(row)

    with_remaining = [b for b in brains if b["remaining"]]
    return {
        **st,
        "brains": brains,
        "cooldowns": cool,
        "remaining_known": bool(with_remaining),
        "remaining_note": REMAINING_NOTE if not with_remaining else
        "remaining comes from the vendor's own response header on the last reply",
        "line": _line(st, brains, cool),
    }
