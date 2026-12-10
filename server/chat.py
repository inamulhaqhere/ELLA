"""The server-side chat loop: persona, recall, facts, cache, spend, health.

One turn goes through the same ops layer the rest of the server uses, so the
static UI gets what the HUD gets: cached answers cost nothing, recalled context
is injected, every reply is written to the spend ledger and the health board.
"""

from __future__ import annotations

import os
import time
from typing import Any, AsyncIterator

from . import budget, critic, ops, persona, providers, toolcall

MAX_HISTORY = 12
MAX_TEXT = 8000
REVISE = os.environ.get("ELLA_CRITIC_REVISE", "on").strip().lower() not in ("0", "off", "no", "false")


class ChatError(Exception):
    """A turn that cannot run. `status` is the HTTP code the route should send."""

    def __init__(self, status: int, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.extra = extra


def clean_history(history: list[dict[str, str]] | None) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for m in (history or [])[-MAX_HISTORY:]:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role"))
        if role == "system":
            continue
        role = "assistant" if role in ("assistant", "ella", "model") else "user"
        content = str(m.get("content") or m.get("text") or "").strip()[:MAX_TEXT]
        if content:
            out.append({"role": role, "content": content})
    return out


async def recall(db, text: str, limit: int = 5) -> dict[str, Any]:
    """What ELLA should already know for this turn: library chunks and live facts."""
    hits: list[dict[str, Any]] = []
    try:
        hits = await ops.hybrid(db, text, limit)
    except Exception:
        hits = []
    facts: list[dict[str, Any]] = []
    try:
        facts = await ops.facts_top(db, 6)
        await ops.fact_touch(db, [f["id"] for f in facts if f.get("id")])
    except Exception:
        facts = []
    return {"hits": hits, "facts": facts}


def build_messages(text: str, history: list[dict[str, str]], ctx: dict[str, Any]) -> list[dict[str, str]]:
    hits = [{"topic": (h.get("text") or "")[:120]} for h in ctx.get("hits") or []]
    system = persona.build_system_prompt({"library_hits": hits})
    facts = [f["text"] for f in ctx.get("facts") or [] if f.get("text")]
    if facts:
        system += "\n\nWhat you remember about them, in your own words:\n" + "\n".join(
            f"- {f[:300]}" for f in facts
        )
    msgs = [{"role": "system", "content": system}]
    msgs.extend(history)
    msgs.append({"role": "user", "content": text})
    return msgs


async def answer(
    db,
    text: str,
    history: list[dict[str, str]] | None = None,
    *,
    provider: str | None = None,
    temperature: float = 0.6,
    use_cache: bool = True,
    use_recall: bool = True,
) -> dict[str, Any]:
    text = (text or "").strip()
    if not text:
        raise ChatError(400, "nothing to say")
    text = text[:MAX_TEXT]
    if not ops.rate_ok(provider or "chat"):
        raise ChatError(429, "slow down a moment", retry_after=ops.rate_wait(provider or "chat"))

    gate = await budget.allow(db, "chat")
    if not gate["ok"]:
        raise ChatError(402, gate["reason"], budget=gate["state"], free_voice=True)

    key = ops.cache_key(text, provider or "", "")
    if use_cache:
        hit = await ops.cache_get(db, key)
        if hit:
            await ops.turn_seen(db, text, provider=hit.get("provider") or "cache", cached=True)
            return {
                "text": hit["answer"], "provider": hit.get("provider") or "cache",
                "model": "", "cached": True, "usd": 0.0, "ms": 0, "recall": [],
            }

    ctx = await recall(db, text) if use_recall else {"hits": [], "facts": []}
    msgs = build_messages(ops.redact_secrets(text), clean_history(history), ctx)
    await ops.turn_seen(db, text, provider=provider or "chain")
    leader = (providers.fastest_first(providers.chain()) or [None])[0]
    notice = providers.standby_note(leader.id) if leader and not provider else ""
    reply = await providers.chat(msgs, temperature=temperature, only=provider)
    if reply is None:
        raise ChatError(503, "no brain provider configured")
    if not reply.text:
        await ops.health_note(db, provider or "chain", False, 0, "; ".join(reply.attempts)[:300])
        raise ChatError(502, "every provider failed", attempts=reply.attempts)

    await ops.health_note(db, reply.provider, True, reply.ms)
    await ops.spend_add(db, reply.provider, reply.model, reply.usd,
                        tokens_in=reply.tokens_in, tokens_out=reply.tokens_out)
    answer_text = reply.text

    review = await critic.review(db, text, answer_text, provider=provider)
    if review.get("poor") and REVISE and review.get("fix"):
        revised = await providers.chat(
            [{"role": "system", "content": "Rewrite the reply. Keep every true fact, cut filler, fix the noted issue."},
             {"role": "user", "content": f"QUESTION:\n{text[:1500]}\n\nREPLY:\n{answer_text[:3000]}\n\nISSUE:\n{review['fix']}"}],
            temperature=0.3, max_tokens=700, only=provider,
        )
        if revised is not None and revised.text.strip():
            await ops.spend_add(db, revised.provider, revised.model, revised.usd, kind="revise",
                                tokens_in=revised.tokens_in, tokens_out=revised.tokens_out)
            answer_text = revised.text.strip()
            review = {**review, "revised": True, "score_before": review.get("score")}

    await ops.cache_put(db, key, text, answer_text, provider=reply.provider, usd=reply.usd)
    try:
        await ops.entities_scan(db, text)
    except Exception:
        pass

    return {
        **reply.as_dict(),
        "text": answer_text,
        "cached": False,
        "recall": [{"text": h.get("text", "")[:160], "score": h.get("score", 0)} for h in ctx["hits"]],
        "facts": len(ctx["facts"]),
        "critique": review if review.get("score") is not None else {"skipped": review.get("skipped")},
        "budget": gate["state"]["left_usd"],
        "notice": notice,
    }


async def stream_answer(
    db,
    text: str,
    history: list[dict[str, str]] | None = None,
    *,
    temperature: float = 0.6,
    use_cache: bool = True,
    use_recall: bool = True,
) -> AsyncIterator[dict[str, Any]]:
    """Yield events: {delta}, then {done, cached, provider, usd}. Errors become {error}."""
    text = (text or "").strip()
    if not text:
        yield {"error": "nothing to say"}
        return
    text = text[:MAX_TEXT]
    if not ops.rate_ok("chat"):
        yield {"error": "slow down a moment", "retry_after": ops.rate_wait("chat")}
        return

    key = ops.cache_key(text, "", "")
    if use_cache:
        hit = await ops.cache_get(db, key)
        if hit:
            await ops.turn_seen(db, text, provider=hit.get("provider") or "cache", cached=True)
            yield {"delta": hit["answer"]}
            yield {"done": True, "cached": True, "provider": hit.get("provider") or "cache", "usd": 0.0}
            return

    gate = await budget.allow(db, "chat")
    if not gate["ok"]:
        yield {"error": gate["reason"], "code": 402, "budget": gate["state"], "free_voice": True}
        return

    if not providers.configured():
        yield {"error": "no brain provider configured"}
        return

    ctx = await recall(db, text) if use_recall else {"hits": [], "facts": []}
    msgs = build_messages(ops.redact_secrets(text), clean_history(history), ctx)
    t0 = time.time()
    parts: list[str] = []
    await ops.turn_seen(db, text)
    leader = (providers.fastest_first(providers.chain()) or [None])[0]
    notice = providers.standby_note(leader.id) if leader else ""
    if notice:
        yield {"notice": notice, "provider": leader.id}
    try:
        async for piece in providers.stream(msgs, temperature=temperature):
            parts.append(piece)
            yield {"delta": piece}
    except Exception as exc:
        yield {"error": str(exc)[:300] or "the brain did not answer"}
        return

    full = "".join(parts).strip()
    if not full:
        chain = ",".join(p.id for p in providers.chain()) or "no provider"
        yield {"error": f"empty reply from {chain}"}
        return
    who = providers.stream_last()
    name = who.get("provider") or (providers.chain() or [None])[0]
    name = name.id if hasattr(name, "id") else (name or "chain")
    await ops.health_note(db, name, True, int((time.time() - t0) * 1000))
    await ops.cache_put(db, key, text, full, provider=name)
    try:
        await ops.entities_scan(db, text)
    except Exception:
        pass
    yield {"done": True, "cached": False, "provider": name, "recall": len(ctx["hits"]),
           "notice": notice, "model": who.get("model", ""), "streamed": who.get("streamed", True)}
    if os.environ.get("ELLA_CRITIC_STREAM", "on").strip().lower() not in ("0", "off", "no", "false"):
        review = await critic.review(db, text, full)
        if review.get("score") is not None:
            yield {"critique": {"score": review["score"], "verdict": review.get("verdict"),
                                "issues": review.get("issues", [])}}
