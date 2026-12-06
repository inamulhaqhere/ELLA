"""The "why is she silent?" check.

One call walks the whole chain the way a spoken turn does — key, brain,
voice, and whether the browser ever reached the server — and returns a
list of checks, each with a plain-language hint for the one thing to fix.

Deliberately side-effect free: one tiny brain call, and a voice call only
when asked, so running it from the panel costs a fraction of a cent.
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any

from . import keys, ops, providers, tts

STARTED = time.time()

BRAIN_PROBE = "Reply with the single word: ready"


def _check(cid: str, ok: bool, detail: str, hint: str = "", ms: int = 0,
           **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": cid, "ok": bool(ok), "detail": detail,
        "hint": "" if ok else hint, "ms": ms,
    }
    out.update(extra)
    return out


def _keys() -> list[dict[str, Any]]:
    """Every brain slot: is it usable, and which copy of the key wins.

    A key typed in the panel is written into the environment at startup, so a
    stale browser copy silently beats a good Windows variable. That is worth
    saying out loud, because the person sees the variable and believes it.
    """
    out: list[dict[str, Any]] = []
    for p in providers.REGISTRY:
        if p.id == "ollama":
            continue
        source = keys.source(p.key_env)
        shadowed = bool(source == "browser" and (os.environ.get(p.key_env) or "").strip())
        out.append({
            "id": p.id,
            "label": p.label,
            "key_env": p.key_env,
            "configured": bool(keys.value(p.key_env)),
            "source": source or "none",
            "shadows_windows": shadowed,
            "model": p.model(),
        })
    return out


def _brain_hint(why: str) -> str:
    """Turn a provider's own words into the one action that fixes it."""
    low = why.lower()
    if "404" in low or "no longer available" in low or "not found" in low:
        return ("Google retired that model name. Set ELLA_GEMINI_MODEL to "
                "gemini-flash-latest (set-keys.bat now does this) and restart ELLA.")
    if "timeout" in low:
        return ("The provider never answered in time. Check the internet connection, then run this "
                "again; a VPN or a firewall is the usual cause.")
    if "api key" in low or "401" in low or "403" in low or "permission" in low:
        return ("The key was refused. gear, KEYS: press Forget on that slot, paste the key again, "
                "press Test. A browser-saved key beats the Windows one.")
    if "quota" in low or "429" in low or "rate" in low:
        return "That key is rate-limited or out of quota. Wait, or add a second provider key."
    if "empty reply" in low:
        return ("The model answered with nothing, usually a token cap that is too small or a "
                "safety block. Try again with a normal sentence.")
    return "Open the log in ELLA's black window; the last line names the provider's own error."


async def _brain(timeout: float) -> dict[str, Any]:
    began = time.time()
    try:
        answer = await providers.chat(
            [{"role": "user", "content": BRAIN_PROBE}],
            max_tokens=80, timeout=timeout,
        )
    except Exception as exc:  # noqa: BLE001 — the reason is the whole point
        why = "{0}: {1}".format(type(exc).__name__, str(exc)[:220])
        return _check("brain", False, why, _brain_hint(why),
                      ms=int((time.time() - began) * 1000))
    if answer is None:
        return _check(
            "brain", False, "no provider has a key",
            "Type a key in the panel (gear, KEYS) or run set-keys.bat, then restart ELLA.",
            ms=int((time.time() - began) * 1000),
        )
    if not answer.text:
        attempts = getattr(answer, "attempts", []) or []
        why = " | ".join(attempts[-3:]) or "every provider returned an empty reply"
        return _check("brain", False, why[:280], _brain_hint(why),
                      ms=int((time.time() - began) * 1000), attempts=attempts[-4:])
    return _check(
        "brain", True,
        "{0} / {1} / {2}".format(answer.provider, answer.model, answer.text.strip()[:60]),
        ms=int((time.time() - began) * 1000), provider=answer.provider,
    )


SAMPLE = ("Boss, ek baat suno. Raat ho gayi hai — kya tum aa rahe ho? "
          "Main tumhara intezaar kar rahi hoon.")


def prosody() -> dict[str, Any]:
    """The shaping of one sample reply, as numbers.

    Every humanness rule lives in these values (drift, the question lift, the
    settle at the end); when a change flattens them the voice goes back to a
    machine and nothing said so. This names them instead.
    """
    parts, _cut = tts.stream_clauses(SAMPLE)
    shaped = []
    for index, piece in enumerate(parts):
        p = tts.preset("night", tts.clause_delivery(piece, index, len(parts)))
        shaped.append({"clause": piece, "pace": round(p.speed, 4), "pitch": p.pitch})
    paces = [s["pace"] for s in shaped]
    pitches = [s["pitch"] for s in shaped]
    question = next((i for i, s in enumerate(shaped) if s["clause"].rstrip().endswith("?")), -1)
    lift = question > 0 and pitches[question] > pitches[question - 1]
    ok = len(shaped) >= 3 and len(set(paces)) >= 2 and len(set(pitches)) >= 2 and lift
    return {"ok": ok, "shaped": shaped, "paces": paces, "pitches": pitches, "lift": lift,
            "detail": "{0} clauses, paces {1}, pitches {2}, question lifts: {3}".format(
                len(shaped), sorted(set(paces)), pitches, "yes" if lift else "no")}


async def _voice(deep: bool) -> list[dict[str, Any]]:
    ready = [name for name, on in tts.providers() if on]
    shape = prosody()
    out = [_check(
        "voice_key", bool(ready),
        ", ".join(ready) if ready else "no voice provider has a key",
        "Set ELLA_ELEVEN_KEY (elevenlabs.io, Profile, API Keys) or GEMINI_API_KEY.",
        chain=tts.status(),
    ), _check(
        "voice_prosody", shape["ok"], shape["detail"],
        "The clauses are shaped alike — the drift, the question lift or the settle "
        "was lost; the voice will read flat.",
        shaped=shape["shaped"],
    )]
    if not (deep and ready):
        return out
    began = time.time()
    try:
        audio, name = await tts.synthesize("Haan jaan, main sun rahi hoon.", "warm")
    except Exception as exc:  # noqa: BLE001 — the reason is the whole point
        out.append(_check(
            "voice_call", False, "{0}: {1}".format(type(exc).__name__, str(exc)[:220]),
            "The voice provider refused the call. Check the key and its quota.",
            ms=int((time.time() - began) * 1000),
        ))
        return out
    out.append(_check(
        "voice_call", len(audio) > 2000,
        "{0} / {1} bytes of mp3".format(name, len(audio)),
        "The provider answered with almost no audio — try another voice key.",
        ms=int((time.time() - began) * 1000), provider=name,
    ))
    return out


def _turns(arrival: dict[str, Any] | None = None) -> dict[str, Any]:
    """Proof of whether a spoken turn ever reached the server.

    An empty ledger after she stayed silent is the useful signal: the brain was
    never asked, so the problem is upstream of it (mic, or a swallowed turn).
    A cached reply never reaches a model, so the ledger stays empty while the
    panel does get answers; that arrival is counted separately and proves the
    turn was not swallowed.
    """
    recent = providers.ledger().get("recent") or []
    if recent:
        return _check(
            "turns", True,
            "{0} recent model call(s)".format(len(recent)),
            recent=recent[-3:],
        )
    if arrival and arrival.get("at"):
        ago = int(max(0.0, time.time() - float(arrival["at"])))
        count = int(arrival.get("count") or 1)
        where = "answered from cache" if arrival.get("cached") else "reached the brain"
        return _check(
            "turns", True,
            "{0} turn(s) reached the server; the last {1}s ago, {2}".format(count, ago, where),
            arrival=arrival,
        )
    return _check(
        "turns", False, "no turn has ever reached the server",
        "Nothing arrived here, so the mic produced no sentence: open /selftest in the "
        "same tab and run the microphone step. If that hears you, the turn is being "
        "swallowed before it is sent.",
        recent=recent[-3:],
    )


async def run(deep_voice: bool = False, timeout: float = 30.0, db=None) -> dict[str, Any]:
    chain = [p.id for p in providers.chain()]
    slot_state = _keys()
    any_key = any(s["configured"] for s in slot_state)
    started = int(time.time() - STARTED)
    arrival = await ops.turn_last(db) if db is not None else None
    checks: list[dict[str, Any]] = [
        _check("server", True, "up {0}s on {1}, chain {2}".format(started, os.name, chain)),
        _check("any_key", any_key,
               "at least one brain key is set" if any_key else "no brain key at all",
               "gear, KEYS, paste the Google key, press Test."),
        await _brain(timeout),
    ]
    checks.extend(await _voice(deep_voice))
    checks.append(_turns(arrival))
    brain_ok = next((c["ok"] for c in checks if c["id"] == "brain"), False)
    voice_ok = next((c["ok"] for c in checks if c["id"] == "voice_key"), False)
    if brain_ok:
        # The brain answered, so a key demonstrably exists: never send the person
        # to the key screen after the key has already proven itself.
        for c in checks:
            if c["id"] == "any_key":
                c["ok"] = True
                c["hint"] = ""
                c["detail"] = "a key answered the brain probe"
    by_id = {c["id"]: c for c in checks}
    # The earliest broken link in the chain is the one thing worth doing first;
    # `turns` is a signal about the browser, not a fix, so it never leads.
    fix = next((by_id[i]["hint"] for i in ("brain", "voice_call", "voice_key", "any_key")
                if i in by_id and not by_id[i]["ok"] and by_id[i]["hint"]), "")
    return {
        "ok": bool(brain_ok and voice_ok),
        "brain": brain_ok,
        "voice": voice_ok,
        "checks": checks,
        "keys": slot_state,
        "fix": fix,
        "next": "Open http://127.0.0.1:3000/selftest for the microphone step.",
    }


def checks() -> list[dict[str, Any]]:
    """The bare list, for a caller that just wants to show what is broken.

    Zero arguments on purpose: a panel, a script or a test can ask for the
    state of the chain without knowing about asyncio or the deep-voice flag.
    """
    return _sync(run())["checks"]


def _sync(coro):
    """Run a coroutine from sync code, including when a loop is already running."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()
