"""Optional LLM adapter. ELLA already talks to a local Ollama or a cloud
endpoint in the browser app; the server reuses the same shape so either can
drive the HUD. Without a configured endpoint every module degrades to real,
deterministic behaviour instead of inventing a reply.
"""
from __future__ import annotations

import json
import os
from typing import Any

import httpx

URL = os.environ.get("ELLA_LLM_URL", "").rstrip("/")
KEY = os.environ.get("ELLA_LLM_KEY", "")
MODEL = os.environ.get("ELLA_LLM_MODEL", "llama3.1")


def configured() -> bool:
    return bool(URL)


async def chat(messages: list[dict[str, str]], *, temperature: float = 0.6,
               timeout: float = 30.0, json_mode: bool = False) -> str | None:
    if not URL:
        return None
    headers = {"content-type": "application/json"}
    if KEY:
        headers["authorization"] = f"Bearer {KEY}"
    if "/api/chat" in URL:  # native Ollama shape
        payload: dict[str, Any] = {"model": MODEL, "messages": messages, "stream": False,
                                   "options": {"temperature": temperature}}
        if json_mode:
            payload["format"] = "json"
        target = URL
    else:
        payload = {"model": MODEL, "messages": messages, "temperature": temperature,
                   "stream": False}
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        target = URL if URL.endswith("/chat/completions") else URL + "/v1/chat/completions"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            r = await client.post(target, headers=headers, json=payload)
            r.raise_for_status()
            data = r.json()
        if "message" in data:
            return str(data["message"].get("content", "")).strip() or None
        return str(data["choices"][0]["message"]["content"]).strip() or None
    except Exception:
        return None


def parse_json(text: str | None) -> dict[str, Any] | None:
    if not text:
        return None
    t = text.strip()
    if t.startswith("```"):
        t = t.split("```")[1] if "```" in t[3:] else t
        t = t.lstrip("json\n ")
    start = t.find("{")
    end = t.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(t[start:end + 1])
    except Exception:
        return None
