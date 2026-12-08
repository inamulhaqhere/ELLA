"""Keys the owner types in the browser, kept on this machine.

Every provider, voice and connector in ELLA reads its credential from an
environment variable (``ANTHROPIC_API_KEY``, ``ELLA_ELEVEN_KEY``,
``OPENAI_API_KEY`` …). Before this module the only way to set one was `setx` in
a Command Prompt and a restart, which is why the panel could show a voice chain
and a connector list that never worked.

The browser edit lands in ``var/keys.json`` (0600, gitignored). `load()` merges
that file into ``os.environ`` when the server starts (and every save updates both),
so the existing readers — `providers`, `tts`, `connectors`, tool calls — pick a key
up on the next request without a restart. It deliberately does not run at import:
a module that rewrites the process environment while being imported changes the
behaviour of every other import, tests included.

Precedence: a key saved from the browser wins over the same name in the
environment, because typing it into the panel is the more recent, explicit act.
Deleting it removes the file entry and the process copy, which is what makes
"forget this key" actually forget it.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
PATH = Path(os.environ.get("ELLA_KEYS_FILE") or (ROOT / "var" / "keys.json"))

# Slots are declared here rather than discovered from os.environ: an endpoint
# that writes any name it is given would let a page set PATH or LD_PRELOAD.
# (name, label, group, secret)
VOICE_SLOTS: tuple[tuple[str, str, str, bool], ...] = (
    ("ELLA_ELEVEN_KEY", "ElevenLabs key", "voice", True),
    ("ELEVEN_LABS_KEY", "ElevenLabs key — another name for ELLA_ELEVEN_KEY", "voice", True),
    ("ELLA_ELEVEN_KEY_2", "ElevenLabs key · spare — speaks when the first has no characters left", "voice", True),
    ("ELLA_ELEVEN_KEY_3", "ElevenLabs key · third spare", "voice", True),
    ("ELLA_ELEVEN_VOICE", "ElevenLabs voice id", "voice", False),
    ("ELLA_GEMINI_KEY", "Google AI Studio key for her Gemini voice (GEMINI_API_KEY works too)", "voice", True),
    ("ELLA_GEMINI_VOICE", "Gemini voice id (Kore, Aoede, Puck…)", "voice", False),
    ("ELLA_TTS_CHAIN", "Voice order — the first provider that answers speaks (e.g. gemini,elevenlabs)", "voice", False),
    ("ELLA_MINIMAX_KEY", "MiniMax key", "voice", True),
    ("ELLA_MINIMAX_GROUP", "MiniMax group id", "voice", False),
    ("ELLA_MINIMAX_VOICE", "MiniMax voice id", "voice", False),
    ("ELLA_OPENAI_VOICE", "OpenAI voice id (nova, shimmer, onyx…)", "voice", False),
    ("ELLA_CARTESIA_VOICE", "Cartesia voice id", "voice", False),
    ("CARTESIA_API_KEY", "Cartesia key", "voice", True),
    ("DEEPGRAM_API_KEY", "Deepgram key", "voice", True),
    ("PLAYHT_API_KEY", "PlayHT key", "voice", True),
    ("PLAYHT_USER_ID", "PlayHT user id", "voice", False),
    ("AZURE_SPEECH_KEY", "Azure Speech key", "voice", True),
    ("AZURE_SPEECH_REGION", "Azure Speech region", "voice", False),
    ("ELLA_TTS_URL", "Local TTS endpoint", "voice", False),
)

BRAIN_EXTRA_SLOTS: tuple[tuple[str, str, str, bool], ...] = (
    ("AZURE_OPENAI_ENDPOINT", "Azure OpenAI endpoint", "brain", False),
    ("ELLA_OLLAMA_URL", "Ollama URL (local brain)", "brain", False),
    ("ELLA_CUSTOM_LLM_URL", "Custom brain URL (OpenAI-compatible)", "brain", False),
    ("ELLA_CUSTOM_LLM_KEY", "Custom brain key", "brain", True),
    ("ELLA_LLM_PROVIDER", "Main brain (provider id: google, anthropic, openai…)", "brain", False),
)

GROUPS = ("brain", "voice", "connectors")


def _secret(name: str) -> bool:
    return name.endswith(("_KEY", "_TOKEN")) or name.endswith("USER_ID")


def _catalog() -> list[tuple[str, str, str, bool]]:
    """Brain and connector slots come from their own registries, so a new
    provider shows up in the key editor without a second list to keep in sync."""
    from . import connectors, providers

    slots: list[tuple[str, str, str, bool]] = []
    for p in providers.REGISTRY:
        slots.append((p.key_env, f"{p.label} key", "brain", True))
        # The same key under another name it is commonly exported as (a Google
        # AI Studio key saved as GOOGLE_AI_STUDIO_KEY feeds the same brain).
        for alias in p.aliases:
            words = alias.replace("_API_KEY", "").replace("_KEY", "").split("_")
            pretty = " ".join(w if w in ("AI", "LLM", "API", "URL") else w.capitalize() for w in words)
            slots.append((alias, f"{pretty} key — another name for {p.key_env}", "brain", True))
    slots.extend(BRAIN_EXTRA_SLOTS)
    slots.extend(VOICE_SLOTS)
    for c in connectors.CONNECTORS:
        slots.append((c.env, f"{c.label} credential", "connectors", _secret(c.env)))

    seen: set[str] = set()
    out: list[tuple[str, str, str, bool]] = []
    for name, label, group, secret in slots:
        if name in seen:
            continue
        seen.add(name)
        out.append((name, label, group, secret))
    return out


def names() -> tuple[str, ...]:
    return tuple(s[0] for s in _catalog())


# ── storage ──────────────────────────────────────────────────────────────

def _read() -> dict[str, str]:
    try:
        raw = PATH.read_text("utf-8")
    except FileNotFoundError:
        return {}
    except OSError:
        return {}
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if isinstance(v, str) and v}


def _write(data: dict[str, str]) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(PATH.parent), prefix=".keys-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, PATH)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _model_envs() -> dict[str, str]:
    """`ELLA_GEMINI_MODEL` and friends: the model a brain provider is set to.
    They are writable here (the panel's free-model picker sets one) but they are
    not slots of their own, so the editor does not grow a row per provider."""
    from . import providers

    return {p.model_env: p.id for p in providers.REGISTRY}


def _known(name: str) -> bool:
    return name in names() or name in _model_envs()


def load() -> int:
    """Merge the saved keys into the environment. Returns how many were set."""
    data = _read()
    n = 0
    for name, value in data.items():
        if not _known(name):
            continue
        os.environ[name] = value
        n += 1
    return n


def source(name: str) -> str:
    if _read().get(name):
        return "browser"
    if (os.environ.get(name) or "").strip():
        return "env"
    return ""


def value(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def set_value(name: str, raw: str | None) -> dict[str, Any]:
    """Save (or with an empty value, forget) one slot. Unknown names raise
    ValueError so a stray POST cannot write an arbitrary environment variable."""
    name = (name or "").strip()
    if not _known(name):
        raise ValueError(f"{name or '(blank)'} is not a key ELLA uses")
    text = (raw or "").strip()
    data = _read()
    if text:
        data[name] = text
        os.environ[name] = text
    else:
        data.pop(name, None)
        os.environ.pop(name, None)
    _write(data)
    return slot(name)


def slot(name: str) -> dict[str, Any]:
    from . import providers

    for n, label, group, secret in _catalog():
        if n == name:
            v = value(n)
            out: dict[str, Any] = {
                "name": n,
                "label": label,
                "group": group,
                "secret": secret,
                "set": bool(v),
                "source": source(n),
                "hint": (("…" + v[-4:]) if secret and len(v) >= 4 else ("" if secret else v)),
            }
            # A brain key can say which models it reaches; the editor uses this
            # to offer the vendor's free ones right under the field.
            p = next((p for p in providers.REGISTRY if n in p.key_envs()), None)
            if p is not None:
                out.update({"provider": p.id, "model_env": p.model_env, "model": p.model(),
                            "alias": n != p.key_env, "main": providers.main_id() == p.id})
            return out
    for env, pid in _model_envs().items():
        if env == name:
            return {"name": env, "label": f"{pid} model", "group": "brain", "secret": False,
                    "set": bool(value(env)), "source": source(env), "hint": value(env),
                    "provider": pid, "model_env": env, "model": value(env)}
    raise KeyError(name)


def catalog() -> dict[str, Any]:
    slots = [slot(n) for n in names()]
    return {
        "slots": slots,
        "groups": list(GROUPS),
        "file": str(PATH),
        "ready": {g: any(s["set"] for s in slots if s["group"] == g) for g in GROUPS},
    }
