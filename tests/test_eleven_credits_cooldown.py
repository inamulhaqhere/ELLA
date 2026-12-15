"""A key the vendor says is out of characters is not asked again on every line.

This machine's ElevenLabs free tier had 3 credits left and a clause needs 10, so
every clause paid a refused round trip (401, ~0.4 s) before the chain reached
Gemini, which spoke. A six-clause reply started about two seconds late. The key
is now remembered by fingerprint for a cooldown (ELLA_ELEVEN_COOLDOWN, default
600 s), so the next clause goes straight to MiniMax or Gemini — and is tried
again once the cooldown passes, because credits can be topped up mid-session.
"""
import asyncio
import json

import httpx
import pytest

from server import tts


class _Reply:
    status_code = 401
    content = b""

    def json(self):
        return {"detail": {"status": "quota_exceeded",
                           "message": "This request exceeds your quota of 10000. "
                                      "You have 3 credits remaining, while 10 credits "
                                      "are required for this request."}}

    def raise_for_status(self):
        raise httpx.HTTPStatusError(
            "Client error '401 Unauthorized'", request=httpx.Request("POST", "https://x"),
            response=httpx.Response(401, request=httpx.Request("POST", "https://x")))


class _Client:
    def __init__(self):
        self.calls = 0

    async def post(self, url, **kwargs):
        self.calls += 1
        return _Reply()


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setenv("ELLA_ELEVEN_KEY", "one-spent-key")
    monkeypatch.delenv("ELEVEN_LABS_KEY", raising=False)
    monkeypatch.setenv("ELLA_ELEVEN_COOLDOWN", "600")
    tts._SPENT_KEYS.clear()
    monkeypatch.setattr(tts, "SPENT_COOLDOWN", 600.0)
    yield
    tts._SPENT_KEYS.clear()


def _call(client):
    return asyncio.run(tts._elevenlabs(client, "Theek hai.", tts.preset("night")))


def test_a_spent_key_is_not_asked_twice_for_the_same_reply():
    client = _Client()
    with pytest.raises(httpx.HTTPStatusError) as first:
        _call(client)
    assert "quota" in str(first.value).lower()
    assert client.calls == 1

    with pytest.raises(RuntimeError, match="out of credits"):
        _call(client)
    assert client.calls == 1, "the second clause still made a refused round trip"


def test_the_key_is_asked_again_once_the_cooldown_passes(monkeypatch):
    client = _Client()
    with pytest.raises(httpx.HTTPStatusError):
        _call(client)
    monkeypatch.setattr(tts, "SPENT_COOLDOWN", 0.0)
    with pytest.raises(httpx.HTTPStatusError):
        _call(client)
    assert client.calls == 2, "a topped-up key was never tried again"


def test_the_status_says_why_elevenlabs_is_not_the_voice():
    client = _Client()
    with pytest.raises(httpx.HTTPStatusError):
        _call(client)
    assert tts.eleven_spent() is True
    eleven = [p for p in tts.status()["providers"] if p["name"] == "elevenlabs"][0]
    assert eleven["credits"] == "spent"
    assert json.dumps(eleven)  # the entry stays JSON-shaped for the panel


def test_a_key_with_credits_is_left_alone():
    tts._SPENT_KEYS.clear()
    assert tts.eleven_spent() is False
