"""Speech in: whisper-class providers behind one call, plus a local binary.

Order is cheapest-and-closest first: a local whisper.cpp build if the owner
installed one (`ELLA_WHISPER_BIN`), then OpenAI, then Groq, then Deepgram.
Every path returns the same shape: text, language, provider, milliseconds, and
the cost so the ledger can hold it. Nothing is transcribed if no path exists —
the caller gets a clear 503 rather than an invented sentence.
"""

from __future__ import annotations

import os
import time
from typing import Any

import httpx

MAX_BYTES = int(float(os.environ.get("ELLA_STT_MAX_MB", "12")) * 1024 * 1024)
_PRICE_PER_MIN = {"openai": 0.006, "groq": 0.00185, "deepgram": 0.0043, "local": 0.0}


def providers() -> list[tuple[str, bool]]:
    return [
        ("local", bool(os.environ.get("ELLA_WHISPER_BIN"))),
        ("openai", bool(os.environ.get("OPENAI_API_KEY"))),
        ("groq", bool(os.environ.get("GROQ_API_KEY"))),
        ("deepgram", bool(os.environ.get("DEEPGRAM_API_KEY"))),
    ]


def configured() -> bool:
    return any(ok for _, ok in providers()) or bool(os.environ.get("CUSTOM_STT_URL"))


def _ext(mime: str) -> str:
    m = (mime or "").lower()
    if "wav" in m:
        return "wav"
    if "ogg" in m or "opus" in m:
        return "ogg"
    if "mp4" in m or "m4a" in m:
        return "m4a"
    if "webm" in m:
        return "webm"
    return "webm"


def _guess_mime(raw: bytes, given: str = "") -> str:
    if given:
        return given
    if raw[:4] == b"RIFF":
        return "audio/wav"
    if raw[:4] == b"OggS":
        return "audio/ogg"
    if raw[:3] == b"ID3":
        return "audio/mpeg"
    return "audio/webm"


async def transcribe(audio: bytes, mime: str = "", language: str = "") -> dict[str, Any]:
    """Bytes in, words out. Raises LookupError when no provider is configured."""
    if not audio:
        raise ValueError("empty audio")
    if len(audio) > MAX_BYTES:
        raise ValueError(f"audio over {MAX_BYTES // (1024 * 1024)} MB")
    mime = _guess_mime(audio, mime)
    ext = _ext(mime)
    tried: list[str] = []
    started = time.perf_counter()

    local = os.environ.get("ELLA_WHISPER_BIN")
    if local:
        try:
            import asyncio
            import tempfile
            from pathlib import Path
            with tempfile.TemporaryDirectory() as tmp:
                src = Path(tmp) / f"in.{ext}"
                src.write_bytes(audio)
                model = os.environ.get("ELLA_WHISPER_MODEL", "")
                cmd = [local, "-f", str(src), "-nt", "-np"]
                if model:
                    cmd += ["-m", model]
                if language:
                    cmd += ["-l", language]
                proc = await asyncio.create_subprocess_exec(
                    *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
                out, _ = await asyncio.wait_for(proc.communicate(), timeout=60)
            text = out.decode(errors="replace").strip()
            if text:
                return {"text": text, "language": language or "auto", "provider": "local",
                        "ms": int((time.perf_counter() - started) * 1000), "usd": 0.0}
        except Exception as exc:
            tried.append(f"local: {type(exc).__name__}")

    key = os.environ.get("OPENAI_API_KEY")
    if key:
        try:
            return await _openai_compatible(
                "https://api.openai.com/v1/audio/transcriptions", key, audio, ext, mime,
                "whisper-1", language, "openai", started)
        except Exception as exc:
            tried.append(f"openai: {type(exc).__name__}")

    key = os.environ.get("GROQ_API_KEY")
    if key:
        try:
            return await _openai_compatible(
                "https://api.groq.com/openai/v1/audio/transcriptions", key, audio, ext, mime,
                os.environ.get("GROQ_STT_MODEL", "whisper-large-v3"), language, "groq", started)
        except Exception as exc:
            tried.append(f"groq: {type(exc).__name__}")

    key = os.environ.get("DEEPGRAM_API_KEY")
    if key:
        try:
            return await _deepgram(key, audio, mime, language, started)
        except Exception as exc:
            tried.append(f"deepgram: {type(exc).__name__}")

    if not tried:
        raise LookupError("no speech-to-text provider configured")
    raise RuntimeError("speech-to-text failed: " + ", ".join(tried))


async def _openai_compatible(url: str, key: str, audio: bytes, ext: str, mime: str,
                             model: str, language: str, name: str, started: float) -> dict[str, Any]:
    data = {"model": model, "response_format": "json"}
    if language:
        data["language"] = language
    async with httpx.AsyncClient(timeout=60.0) as client:
        r = await client.post(url, headers={"authorization": f"Bearer {key}"},
                              data=data,
                              files={"file": (f"audio.{ext}", audio, mime or "audio/webm")})
    if r.status_code >= 400:
        raise RuntimeError(f"{r.status_code}: {r.text[:160]}")
    body = r.json()
    text = (body.get("text") or "").strip()
    if not text:
        raise RuntimeError("transcript was empty")
    return {"text": text, "language": body.get("language") or (language or "auto"),
            "provider": name, "ms": int((time.perf_counter() - started) * 1000),
            "usd": round(_PRICE_PER_MIN.get(name, 0) * (len(audio) / (1024 * 1024)), 6)}


async def _deepgram(key: str, audio: bytes, mime: str, language: str, started: float) -> dict[str, Any]:
    params = {"model": os.environ.get("DEEPGRAM_STT_MODEL", "nova-2"), "smart_format": "true",
              "punctuate": "true"}
    if language:
        params["language"] = language
    else:
        params["detect_language"] = "true"
    async with httpx.AsyncClient(timeout=60.0) as client:
        r = await client.post("https://api.deepgram.com/v1/listen", params=params,
                              headers={"authorization": f"Token {key}",
                                       "content-type": mime or "audio/webm"},
                              content=audio)
    if r.status_code >= 400:
        raise RuntimeError(f"{r.status_code}: {r.text[:160]}")
    body = r.json()
    alt = (((body.get("results") or {}).get("channels") or [{}])[0].get("alternatives") or [{}])[0]
    text = (alt.get("transcript") or "").strip()
    if not text:
        raise RuntimeError("transcript was empty")
    return {"text": text, "language": (body.get("results") or {}).get("channels", [{}])[0].get(
        "detected_language") or (language or "auto"), "provider": "deepgram",
        "ms": int((time.perf_counter() - started) * 1000),
        "usd": round(_PRICE_PER_MIN["deepgram"] * (len(audio) / (1024 * 1024)), 6)}


def status() -> dict[str, Any]:
    return {"configured": configured(), "providers": providers(),
            "max_mb": MAX_BYTES // (1024 * 1024)}
