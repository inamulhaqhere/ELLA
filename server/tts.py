"""Voice output: ElevenLabs first, MiniMax second, browser speech as the floor.

Keys never reach the browser; the HUD asks this module for audio bytes.
Presets carry the character (night = low, slow, breathy; warm; studio; playful)
and are translated per provider, because each one exposes emotion differently.

Env:
  ELLA_ELEVEN_KEY     ElevenLabs API key
  ELLA_ELEVEN_VOICE   voice id (default: a soft female premade voice)
  ELLA_MINIMAX_KEY    MiniMax API key
  ELLA_MINIMAX_GROUP  MiniMax group id (required by their endpoint)
  ELLA_MINIMAX_VOICE  voice id (default: a soft female premade voice)
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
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


# One character per preset. Numbers were chosen for a low, slow, close-mic feel:
# lower stability lets the model breathe and vary, higher style pushes expression.
PRESETS: dict[str, Preset] = {
    "night":   Preset(stability=0.32, similarity=0.82, style=0.62, speed=0.92, pitch=-2, volume=1.0,
                      emotion=["happy", "neutral"]),
    "warm":    Preset(stability=0.45, similarity=0.80, style=0.45, speed=0.97, pitch=0,   volume=1.0,
                      emotion=["happy"]),
    "studio":  Preset(stability=0.60, similarity=0.85, style=0.25, speed=1.00, pitch=0,   volume=1.0,
                      emotion=["neutral"]),
    "playful": Preset(stability=0.38, similarity=0.78, style=0.72, speed=1.06, pitch=2,   volume=1.0,
                      emotion=["happy", "surprised"]),
}
DEFAULT_PRESET = "night"

# The persona names its delivery by hour (dawn/day/evening/night); those map onto
# the four characters the audio layer actually has, so both names work.
ALIASES = {"dawn": "studio", "day": "studio", "evening": "warm", "night": "night"}


def preset(name: str) -> Preset:
    key = (name or "").lower()
    key = ALIASES.get(key, key)
    return PRESETS.get(key, PRESETS[DEFAULT_PRESET])


def providers() -> list[tuple[str, bool]]:
    return [
        ("elevenlabs", bool(os.environ.get("ELLA_ELEVEN_KEY"))),
        ("minimax", bool(os.environ.get("ELLA_MINIMAX_KEY"))),
    ]


def status() -> dict[str, Any]:
    return {
        "providers": [{"name": n, "configured": ok} for n, ok in providers()],
        "presets": list(PRESETS),
        "default": DEFAULT_PRESET,
    }


# ── cache ───────────────────────────────────────────────────
# A line repeated inside one answer ("yes", "okay") costs nothing twice.
_CACHE: dict[str, tuple[bytes, str]] = {}
_CACHE_MAX = 60


def _cache_key(provider: str, text: str, style: str) -> str:
    return hashlib.sha256(f"{provider}|{style}|{text}".encode()).hexdigest()


def _cache_get(key: str) -> tuple[bytes, str] | None:
    hit = _CACHE.get(key)
    if hit:
        _CACHE[key] = hit  # touch: keep hot lines
    return hit


def _cache_put(key: str, value: tuple[bytes, str]) -> None:
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = value


# ── providers ───────────────────────────────────────────────
async def _elevenlabs(client: httpx.AsyncClient, text: str, p: Preset) -> bytes:
    voice = os.environ.get("ELLA_ELEVEN_VOICE", "21m00Tcm4TlvDq8ikWAM")
    body = {
        "text": text,
        "model_id": os.environ.get("ELLA_ELEVEN_MODEL", "eleven_multilingual_v2"),
        "voice_settings": {
            "stability": p.stability,
            "similarity_boost": p.similarity,
            "style": p.style,
            "use_speaker_boost": True,
        },
    }
    r = await client.post(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice}",
        params={"output_format": "mp3_44100_128"},
        headers={"xi-api-key": os.environ["ELLA_ELEVEN_KEY"], "accept": "audio/mpeg"},
        json=body,
        timeout=25.0,
    )
    r.raise_for_status()
    if not r.content:
        raise RuntimeError("empty audio")
    return r.content


async def _minimax(client: httpx.AsyncClient, text: str, p: Preset) -> bytes:
    group = os.environ.get("ELLA_MINIMAX_GROUP")
    if not group:
        raise RuntimeError("ELLA_MINIMAX_GROUP not set")
    voice = os.environ.get("ELLA_MINIMAX_VOICE", "English_Graceful_Lady")
    body = {
        "model": os.environ.get("ELLA_MINIMAX_MODEL", "speech-02-hd"),
        "text": text,
        "stream": False,
        "voice_setting": {
            "voice_id": voice,
            "speed": p.speed,
            "vol": p.volume,
            "pitch": p.pitch,
            "emotion": p.emotion[0] if p.emotion else "neutral",
        },
        "audio_setting": {"sample_rate": 32000, "bitrate": 128000, "format": "mp3", "channel": 1},
    }
    r = await client.post(
        "https://api.minimax.io/v1/t2a_v2",
        params={"GroupId": group},
        headers={"Authorization": f"Bearer {os.environ['ELLA_MINIMAX_KEY']}", "Content-Type": "application/json"},
        json=body,
        timeout=25.0,
    )
    r.raise_for_status()
    data = r.json()
    hexed = (data.get("data") or {}).get("audio") or ""
    if not hexed:
        raise RuntimeError(data.get("base_resp", {}).get("status_msg") or "no audio in response")
    return bytes.fromhex(hexed)


CHAIN = (("elevenlabs", _elevenlabs), ("minimax", _minimax))


async def synthesize(text: str, style: str = DEFAULT_PRESET) -> tuple[bytes, str]:
    """First provider that answers wins. Raises LookupError when none is configured."""
    text = (text or "").strip()[:1200]
    if not text:
        raise ValueError("nothing to say")
    p = preset(style)
    tried: list[str] = []
    configured = False
    async with httpx.AsyncClient() as client:
        for name, fn in CHAIN:
            if not any(n == name and ok for n, ok in providers()):
                continue
            configured = True
            key = _cache_key(name, text, style)
            hit = _cache_get(key)
            if hit:
                return hit
            try:
                audio = await fn(client, text, p)
            except Exception as exc:  # provider down, quota, bad key: next in chain
                tried.append(f"{name}: {type(exc).__name__}")
                continue
            _cache_put(key, (audio, name))
            return audio, name
    if not configured:
        raise LookupError("no voice provider configured")
    raise RuntimeError("all providers failed: " + ", ".join(tried))


def metrics() -> dict[str, Any]:
    return {"cached_lines": len(_CACHE), "providers": status()["providers"]}
