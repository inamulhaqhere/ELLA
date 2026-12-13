"""A refused voice call says the vendor's own words on the server too.

The panel's Google branch reads `json.error.message` (js/voice.js); the server's
`_gemini()` and `_cartesia()` called `raise_for_status()` and so reported
"Client error '400 Bad Request' for url …" — a spent free tier or a rejected
voice name reached the owner as an HTTP code. `_vendor_why()` now reads both
shapes (Google's `error.message`, MiniMax's `detail.message`) and `_raise_vendor()`
puts the sentence into the exception.
"""
import asyncio

import httpx
import pytest

from server import tts


def _response(url: str, status: int, body: dict) -> httpx.Response:
    return httpx.Response(status, json=body,
                          request=httpx.Request("POST", url))


GOOGLE_BODY = {"error": {"code": 400, "status": "INVALID_ARGUMENT",
                         "message": "Voice name 21m00Tcm4TlvDq8ikWAM is not supported."}}
MINIMAX_BODY = {"base_resp": {"status_code": 1008},
                "detail": {"code": "insufficient_balance", "message": "quota_exceeded — 3 credits remaining"}}


def test_the_google_sentence_is_read():
    r = _response("https://generativelanguage.googleapis.com/x", 400, GOOGLE_BODY)
    assert tts._vendor_why(r) == "Voice name 21m00Tcm4TlvDq8ikWAM is not supported."


def test_the_detail_shape_still_reads():
    r = _response("https://api.cartesia.ai/tts/bytes", 402, MINIMAX_BODY)
    assert tts._vendor_why(r) == "quota_exceeded — 3 credits remaining"


def test_a_body_without_words_says_nothing():
    r = _response("https://api.cartesia.ai/tts/bytes", 500, {"ok": False})
    assert tts._vendor_why(r) == ""


def test_gemini_refusal_carries_the_sentence(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    seen = {}

    def handler(request):
        seen["body"] = request.content
        return _response(str(request.url), 400, GOOGLE_BODY)

    async def run():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            await tts._gemini(client, "Haan theek hai.", tts.preset("night"))

    with pytest.raises(httpx.HTTPStatusError) as caught:
        asyncio.run(run())
    assert "Voice name 21m00Tcm4TlvDq8ikWAM is not supported." in str(caught.value)
    assert "(HTTP 400)" in str(caught.value)


def test_cartesia_refusal_carries_the_sentence(monkeypatch):
    monkeypatch.setenv("CARTESIA_API_KEY", "test-key")

    def handler(request):
        return _response(str(request.url), 402, MINIMAX_BODY)

    async def run():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            await tts._cartesia(client, "Haan theek hai.", tts.preset("night"))

    with pytest.raises(httpx.HTTPStatusError) as caught:
        asyncio.run(run())
    assert "quota_exceeded — 3 credits remaining" in str(caught.value)


BAD_KEY = {"error": {"code": 400, "status": "INVALID_ARGUMENT",
                     "message": "API key not valid. Please pass a valid API key."}}
QUOTA = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                   "message": "You exceeded your current quota."}}


@pytest.fixture(autouse=True)
def _fresh_dead_keys():
    tts._DEAD_KEYS.clear()
    yield
    tts._DEAD_KEYS.clear()


def _only_google_keys(monkeypatch, saved: str = "", env: str = ""):
    for name in tts.GOOGLE_KEY_ENVS:
        monkeypatch.delenv(name, raising=False)
    if saved:
        monkeypatch.setenv("GEMINI_API_KEY", saved)
    if env:
        monkeypatch.setenv("GOOGLE_AI_STUDIO_KEY", env)


def test_a_revoked_saved_key_falls_through_to_the_working_one(monkeypatch):
    """The panel's saved key is first, but a dead one must not silence her."""
    _only_google_keys(monkeypatch, saved="saved-revoked", env="env-working")
    assert tts.google_keys() == ["saved-revoked", "env-working"]

    seen = []

    def handler(request):
        seen.append(request.headers["x-goog-api-key"])
        if request.headers["x-goog-api-key"] == "saved-revoked":
            return _response(str(request.url), 400, BAD_KEY)
        return _response(str(request.url), 200, {"candidates": [{"content": {"parts": []}}]})

    async def run():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await tts._gemini(client, "Haan theek hai.", tts.preset("night"))

    # No audio in the stub's body, but the point is which keys were tried.
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(run())
    assert "no audio" in str(caught.value)
    assert seen == ["saved-revoked", "env-working"]


def test_a_rejected_voice_name_does_not_hunt_for_another_key(monkeypatch):
    _only_google_keys(monkeypatch, saved="saved", env="env")
    seen = []

    def handler(request):
        seen.append(request.headers["x-goog-api-key"])
        return _response(str(request.url), 400, GOOGLE_BODY)

    async def run():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            await tts._gemini(client, "Haan theek hai.", tts.preset("night"))

    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(run())
    assert seen == ["saved"]


def test_the_same_key_under_two_names_is_tried_once(monkeypatch):
    _only_google_keys(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "same")
    monkeypatch.setenv("GOOGLE_AI_STUDIO_KEY", "same")
    assert tts.google_keys() == ["same"]
    assert tts.google_key() == "same"


def _gemini_calls(handler):
    async def run():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            try:
                await tts._gemini(client, "Haan theek hai.", tts.preset("night"))
            except Exception:
                pass
    asyncio.run(run())


def test_a_refused_key_is_not_paid_for_again(monkeypatch):
    """A dead saved key costs one failed round-trip, not one per clause."""
    _only_google_keys(monkeypatch, saved="saved-dead", env="env-working")
    seen = []

    def handler(request):
        seen.append(request.headers["x-goog-api-key"])
        if request.headers["x-goog-api-key"] == "saved-dead":
            return _response(str(request.url), 400, BAD_KEY)
        return _response(str(request.url), 200, {"candidates": [{"content": {"parts": []}}]})

    _gemini_calls(handler)
    assert seen == ["saved-dead", "env-working"]
    # Second line: the dead key is already known, so only the live one is asked.
    seen.clear()
    _gemini_calls(handler)
    assert seen == ["env-working"]


def test_a_spent_key_is_tried_again(monkeypatch):
    """A quota is not a bad key: it may work again, so it is not remembered."""
    _only_google_keys(monkeypatch, saved="saved-spent", env="env-working")
    seen = []

    def handler(request):
        seen.append(request.headers["x-goog-api-key"])
        return _response(str(request.url), 429, QUOTA)

    _gemini_calls(handler)
    assert seen == ["saved-spent", "env-working"]
    seen.clear()
    _gemini_calls(handler)
    assert seen == ["saved-spent", "env-working"]
    assert tts._DEAD_KEYS == set()


def test_the_dead_key_memory_holds_no_key(monkeypatch):
    _only_google_keys(monkeypatch, saved="saved-secret-value", env="env-working")

    def handler(request):
        if request.headers["x-goog-api-key"] == "saved-secret-value":
            return _response(str(request.url), 401, BAD_KEY)
        return _response(str(request.url), 200, {"candidates": [{"content": {"parts": []}}]})

    _gemini_calls(handler)
    assert tts._DEAD_KEYS
    assert all("saved-secret-value" not in held for held in tts._DEAD_KEYS)
