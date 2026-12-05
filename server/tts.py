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

import base64
import hashlib
import os
import struct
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
    """Every voice backend and whether its key is present, in chain order."""
    return [(name, _has(name)) for name in _chain_names()]


def _has(name: str) -> bool:
    if name == "elevenlabs":
        return bool(os.environ.get("ELLA_ELEVEN_KEY"))
    if name == "minimax":
        return bool(os.environ.get("ELLA_MINIMAX_KEY")) and bool(os.environ.get("ELLA_MINIMAX_GROUP"))
    if name == "openai":
        return bool(os.environ.get("OPENAI_API_KEY"))
    if name == "gemini":
        return bool(os.environ.get("GEMINI_API_KEY"))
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


def status() -> dict[str, Any]:
    return {
        "providers": [{"name": n, "configured": ok,
                       **{k: v for k, v in VOICES.get(n, {}).items() if k != "env"}}
                      for n, ok in providers()],
        "presets": list(PRESETS),
        "default": DEFAULT_PRESET,
        "chain": _chain_names(),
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


def _pcm_to_wav(pcm: bytes, rate: int = 24000, channels: int = 1) -> bytes:
    """Gemini returns raw PCM; wrap it so a browser can play it."""
    header = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt "
    header += struct.pack("<IHHIIHH", 16, 1, channels, rate, rate * channels * 2, channels * 2, 16)
    return header + b"data" + struct.pack("<I", len(pcm)) + pcm


async def _openai(client: httpx.AsyncClient, text: str, p: Preset) -> bytes:
    body: dict[str, Any] = {
        "model": os.environ.get("ELLA_OPENAI_TTS_MODEL", "gpt-4o-mini-tts"),
        "voice": os.environ.get("ELLA_OPENAI_VOICE", "nova"),
        "input": text,
        "speed": p.speed,
        "response_format": "mp3",
    }
    # The steerable model accepts a plain-English direction; cheap models reject it.
    if body["model"].startswith("gpt-4o"):
        body["instructions"] = (
            "Speak as a close, warm female assistant. Low and unhurried, soft breath "
            f"between phrases, expressive but never theatrical. Delivery: {'breathy, intimate' if p.style > 0.55 else 'calm, clear'}."
        )
    r = await client.post("https://api.openai.com/v1/audio/speech",
                          headers={"authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
                          json=body, timeout=30.0)
    r.raise_for_status()
    if not r.content:
        raise RuntimeError("empty audio")
    return r.content


async def _gemini(client: httpx.AsyncClient, text: str, p: Preset) -> bytes:
    model = os.environ.get("ELLA_GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts")
    voice = os.environ.get("ELLA_GEMINI_VOICE", "Kore")
    body = {
        "contents": [{"parts": [{"text": text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
        },
    }
    r = await client.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"], "content-type": "application/json"},
        json=body, timeout=30.0)
    r.raise_for_status()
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


async def _cartesia(client: httpx.AsyncClient, text: str, p: Preset) -> bytes:
    body = {
        "model_id": os.environ.get("ELLA_CARTESIA_MODEL", "sonic-2"),
        "transcript": text,
        "voice": {"mode": "id", "id": os.environ.get("ELLA_CARTESIA_VOICE", "694f9389-aac1-45b6-b726-9d9369183238")},
        "output_format": {"container": "mp3", "bit_rate": 128000, "sample_rate": 44100},
        "generation_config": {"speed": p.speed, "volume": p.volume},
    }
    r = await client.post("https://api.cartesia.ai/tts/bytes",
                          headers={"X-API-Key": os.environ["CARTESIA_API_KEY"],
                                   "Cartesia-Version": "2024-06-10",
                                   "content-type": "application/json"},
                          json=body, timeout=25.0)
    r.raise_for_status()
    if not r.content:
        raise RuntimeError("empty audio")
    return r.content


async def _deepgram(client: httpx.AsyncClient, text: str, p: Preset) -> bytes:
    model = os.environ.get("ELLA_DEEPGRAM_VOICE", "aura-asteria-en")
    r = await client.post(f"https://api.deepgram.com/v1/speak?model={model}&encoding=mp3",
                          headers={"authorization": f"Token {os.environ['DEEPGRAM_API_KEY']}",
                                   "content-type": "application/json"},
                          json={"text": text}, timeout=25.0)
    r.raise_for_status()
    if not r.content:
        raise RuntimeError("empty audio")
    return r.content


async def _playht(client: httpx.AsyncClient, text: str, p: Preset) -> bytes:
    voice = os.environ.get("ELLA_PLAYHT_VOICE", "")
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


async def _azure(client: httpx.AsyncClient, text: str, p: Preset) -> bytes:
    voice = os.environ.get("ELLA_AZURE_VOICE", "en-US-AvaMultilingualNeural")
    region = os.environ["AZURE_SPEECH_REGION"]
    escaped = (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
    ssml = (
        f'<speak version="1.0" xml:lang="en-US"><voice name="{voice}">'
        f'<prosody rate="{p.speed:+.0%}" pitch="{p.pitch:+d}st">{escaped}</prosody>'
        f'</voice></speak>'
    )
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
        "voice": os.environ.get("ELLA_TTS_VOICE", "alloy"),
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


async def synthesize(text: str, style: str = DEFAULT_PRESET) -> tuple[bytes, str]:
    """First provider that answers wins. Raises LookupError when none is configured."""
    text = (text or "").strip()[:1200]
    if not text:
        raise ValueError("nothing to say")
    p = preset(style)
    tried: list[str] = []
    configured = False
    order = [(n, _BY_NAME[n]) for n in _chain_names() if n in _BY_NAME]
    async with httpx.AsyncClient() as client:
        for name, fn in order:
            if not _has(name):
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
