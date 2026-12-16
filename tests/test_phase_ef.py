"""Phase E and F: speech in, streamed voice, signed updates, crash reports."""

from __future__ import annotations

import asyncio
import base64
import json
import re
import time
from pathlib import Path

import aiosqlite
import httpx
import pytest

from server import crash, keys, ops, stt, tts, update


def run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def fake_key() -> str:
    return "sk-" + "dummy" + "0" * 40


# ── speech in ─────────────────────────────────────────────────────────────

def test_stt_status_reports_what_is_configured(monkeypatch):
    for name in ("ELLA_WHISPER_BIN", "OPENAI_API_KEY", "GROQ_API_KEY", "DEEPGRAM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert stt.status()["configured"] is False
    assert not any(ok for _, ok in stt.providers())
    monkeypatch.setenv("GROQ_API_KEY", fake_key())
    assert stt.status()["configured"] is True


def test_stt_without_provider_raises_lookuperror(monkeypatch):
    for name in ("ELLA_WHISPER_BIN", "OPENAI_API_KEY", "GROQ_API_KEY", "DEEPGRAM_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    async def go():
        await stt.transcribe(b"RIFF....WAVE", "audio/wav")
    with pytest.raises(LookupError):
        run(go())


def test_stt_rejects_empty_and_oversized_audio(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", fake_key())

    async def empty():
        await stt.transcribe(b"", "audio/wav")
    with pytest.raises(ValueError):
        run(empty())

    async def huge():
        await stt.transcribe(b"x" * (stt.MAX_BYTES + 1), "audio/wav")
    with pytest.raises(ValueError):
        run(huge())

    assert stt._guess_mime(b"RIFF....") == "audio/wav"
    assert stt._guess_mime(b"\x1aE\xdf\xa3") == "audio/webm"
    assert stt._guess_mime(b"OggS....") == "audio/ogg"


def test_stt_normalises_a_groq_reply(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", fake_key())
    for name in ("OPENAI_API_KEY", "DEEPGRAM_API_KEY", "ELLA_WHISPER_BIN"):
        monkeypatch.delenv(name, raising=False)

    class Resp:
        status_code = 200
        text = ""

        def json(self):
            return {"text": " kal subah baje milte hain ", "language": "ur"}

    class Client:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, **kw):
            assert "groq.com" in url and kw["files"]["file"][0].endswith(".webm")
            return Resp()

    monkeypatch.setattr(stt.httpx, "AsyncClient", Client)

    async def go():
        return await stt.transcribe(b"\x1aE\xdf\xa3fake", "audio/webm")
    out = run(go())
    assert out["text"] == "kal subah baje milte hain"
    assert out["provider"] == "groq" and out["language"] == "ur"
    assert out["usd"] >= 0


# ── voice out ─────────────────────────────────────────────────────────────

def test_clauses_split_on_punctuation_not_mid_word():
    parts = tts.clauses("Ye pehla jumla hai. Aur yeh doosra! Kya teesra?")
    assert parts == ["Ye pehla jumla hai.", "Aur yeh doosra!", "Kya teesra?"]
    long = "word " * 90
    parts = tts.clauses(long, limit=60)
    assert len(parts) > 1 and all(len(p) <= 75 for p in parts)


def test_disk_cache_survives_a_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("ELLA_TTS_DIR", str(tmp_path / "tts"))
    key = tts._cache_key("eleven", "hello there", "night")
    assert tts._disk_get(key) is None
    tts._disk_put(key, b"\xff\xfb" + b"x" * 900, "eleven")
    got = tts._disk_get(key)
    assert got and got[1] == "disk" and len(got[0]) > 512
    assert tts.disk_stats()["files"] == 1


def test_disk_cache_prunes_to_the_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("ELLA_TTS_DIR", str(tmp_path / "tts"))
    monkeypatch.setattr(tts, "DISK_KEEP", 2)
    for i in range(4):
        tts._disk_put(f"k{i}", b"x" * 600, "eleven")
        time.sleep(0.01)
    assert tts.disk_stats()["files"] == 2


def test_stream_speaks_a_long_answer_to_the_end_and_reports_a_cut(monkeypatch):
    """It used to stop after twelve clauses with no sign, so the end of a long
    answer was never spoken; the cap is on characters and is reported."""
    async def fake_synth(piece, style, delivery=None, context=None, prefer=""):
        return b"\xff\xfb" + piece.encode()[:8], "minimax"
    monkeypatch.setattr(tts, "synthesize", fake_synth)

    twenty = " ".join(f"Jumla {i} hai." for i in range(20))
    kept, cut = tts.stream_clauses(twenty)
    assert len(kept) == 20 and cut is False

    every = " ".join(f"Jumla {i} hai." for i in range(20))
    long_text = " ".join([every] * 10)
    kept, cut = tts.stream_clauses(long_text)
    assert cut is True and 0 < sum(len(k) for k in kept) <= tts.STREAM_CHARS

    async def go():
        return [item async for item in tts.synthesize_stream(long_text, "night")]
    items = run(go())
    assert len(items) == len(kept)
    assert items[-1].get("cut") is True
    assert not any(i.get("cut") for i in items[:-1])

    async def short():
        return [item async for item in tts.synthesize_stream(twenty, "night")]
    frames = run(short())
    assert len(frames) == 20 and not any(f.get("cut") for f in frames)


def test_stream_yields_one_line_per_clause(monkeypatch):
    async def fake_synth(piece, style, delivery=None, context=None, prefer=""):
        return b"\xff\xfb" + piece.encode()[:8], "minimax"
    monkeypatch.setattr(tts, "synthesize", fake_synth)

    async def go():
        out = []
        async for item in tts.synthesize_stream("Ek. Do. Teen.", "night"):
            out.append(item)
        return out
    items = run(go())
    assert len(items) == 3
    assert base64.b64decode(items[0]["audio"]).startswith(b"\xff\xfb")
    assert items[0]["provider"] == "minimax"


# ── per-clause delivery reaches the server voice ──────────────────────────

def test_delivery_moves_the_preset_clause_by_clause():
    base = tts.preset("night")
    got = tts.preset("night", tts.Delivery(pace=1.2, pitch=2, intensity=0.9, breath=1.0))
    assert got.speed > base.speed
    assert got.pitch == base.pitch + 2
    assert got.style > base.style
    assert got.stability < base.stability


def test_delivery_is_clamped_to_provider_limits():
    loud = tts.preset("warm", tts.Delivery(pace=9, pitch=99, intensity=5, breath=9))
    assert 0.5 <= loud.speed <= 1.5
    assert -12 <= loud.pitch <= 12
    assert 0 <= loud.style <= 1
    assert loud.stability >= 0.05
    soft = tts.preset("warm", tts.Delivery(pace=0.01, pitch=-99, intensity=-3))
    assert soft.speed >= 0.5 and soft.pitch >= -12 and soft.style >= 0


def test_delivery_voice_overrides_the_env_default():
    got = tts.preset("night", tts.Delivery(voice="my-voice"))
    assert got.voice == "my-voice"
    assert tts.preset("night").voice == ""


def test_cache_key_separates_two_deliveries_of_the_same_words():
    plain = tts._cache_key("eleven", "same words", "night")
    assert plain == tts._cache_key("eleven", "same words", "night", tts.Delivery())
    assert tts._cache_key("eleven", "same words", "night", tts.Delivery(breath=0.8)) != plain


def test_cache_key_follows_the_model_and_voice(monkeypatch):
    """A new model or voice must not be served a recording of the old one."""
    monkeypatch.delenv("ELLA_ELEVEN_VOICE", raising=False)
    monkeypatch.delenv("ELLA_ELEVEN_MODEL", raising=False)
    tts._BLOCKED_VOICE.clear()
    try:
        before = tts.voice_signature("elevenlabs")
        assert before.endswith(tts.DEFAULT_ELEVEN_VOICE)
        monkeypatch.setenv("ELLA_ELEVEN_MODEL", "eleven_v3")
        after_model = tts.voice_signature("elevenlabs")
        assert after_model != before and after_model.startswith("eleven_v3|")
        monkeypatch.setenv("ELLA_ELEVEN_VOICE", "EXAVITQu4vr4xnSDxMaL")
        after_voice = tts.voice_signature("elevenlabs")
        assert after_voice != after_model
        assert after_voice.endswith("EXAVITQu4vr4xnSDxMaL")

        a = tts._cache_key("elevenlabs", "raat", "night", None, None, before)
        b = tts._cache_key("elevenlabs", "raat", "night", None, None, after_voice)
        assert a != b
        # a provider without a model/voice knob keeps the plain key
        assert tts.voice_signature("local") == "local"
    finally:
        tts._BLOCKED_VOICE.clear()


def test_stream_passes_delivery_to_each_clause(monkeypatch):
    seen = []

    async def fake_synth(piece, style, delivery=None, context=None, prefer=""):
        seen.append(delivery)
        return b"\xff\xfb" + piece.encode()[:8], "minimax"
    monkeypatch.setattr(tts, "synthesize", fake_synth)

    delivery = tts.Delivery(pace=1.1, breath=0.4)

    async def go():
        async for _ in tts.synthesize_stream("Ek. Do.", "night", delivery):
            pass
    run(go())
    # the client's delivery reaches every clause, shaped by its place in the reply
    assert [d.pace for d in seen] and all(isinstance(d, tts.Delivery) for d in seen)
    assert seen[0].breath >= delivery.breath and seen[1].breath >= delivery.breath
    assert seen[0].pace != seen[1].pace


def test_stream_conditions_each_clause_on_its_neighbours(monkeypatch):
    seen = []

    async def fake_synth(piece, style, delivery=None, context=None, prefer=""):
        seen.append(context)
        return b"\xff\xfb" + piece.encode()[:8], "elevenlabs"
    monkeypatch.setattr(tts, "synthesize", fake_synth)

    async def go():
        async for _ in tts.synthesize_stream("Ek. Do. Teen.", "night"):
            pass
    run(go())
    assert [c.previous for c in seen] == ["", "Ek.", "Do."]
    assert [c.next for c in seen] == ["Do.", "Teen.", ""]


class _Reply:
    status_code = 200

    def __init__(self, body=b"ID3audio", data=None):
        self.content = body
        self._data = data or {}

    def raise_for_status(self):
        return None

    def json(self):
        return self._data


class _Client:
    def __init__(self, body=b"ID3audio", data=None):
        self.calls = []
        self._reply = _Reply(body, data)

    async def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self._reply


def test_elevenlabs_stitches_clauses_and_never_sends_a_tag_to_v2(monkeypatch):
    monkeypatch.setenv("ELLA_ELEVEN_KEY", fake_key())
    monkeypatch.delenv("ELLA_ELEVEN_MODEL", raising=False)
    client = _Client()
    ctx = tts.Context(previous="Pehla jumla.", next="Teesra jumla.")
    run(tts._elevenlabs(client, "[softly] Dusra jumla.", tts.preset("night"), ctx))
    body = client.calls[0][1]["json"]
    assert body["text"] == "Dusra jumla."
    assert body["previous_text"] == "Pehla jumla."
    assert body["next_text"] == "Teesra jumla."


def test_elevenlabs_v3_keeps_tags_and_skips_stitching(monkeypatch):
    monkeypatch.setenv("ELLA_ELEVEN_KEY", fake_key())
    monkeypatch.setenv("ELLA_ELEVEN_MODEL", "eleven_v3")
    client = _Client()
    run(tts._elevenlabs(client, "[softly] hi", tts.preset("night"),
                        tts.Context(previous="a", next="b")))
    body = client.calls[0][1]["json"]
    assert body["text"] == "[softly] hi"
    assert "previous_text" not in body and "next_text" not in body


def test_elevenlabs_tag_model_gets_only_the_controls_it_has(monkeypatch):
    """v3/v4 are tuned around 0.0 creative / 0.5 natural / 1.0 robust and
    ignore style and speed, so an in-between stability read as neither."""
    monkeypatch.setenv("ELLA_ELEVEN_KEY", fake_key())
    monkeypatch.setenv("ELLA_ELEVEN_MODEL", "eleven_v3")
    client = _Client()
    run(tts._elevenlabs(client, "raat", tts.preset("night"), tts.Context()))
    v3 = client.calls[0][1]["json"]["voice_settings"]
    assert v3["stability"] == 0.0
    assert "style" not in v3 and "speed" not in v3 and "use_speaker_boost" not in v3

    night = tts.preset("night")
    assert tts.eleven_settings(tts.preset("studio"), "eleven_v4")["stability"] == 0.5
    v2 = tts.eleven_settings(night, "eleven_multilingual_v2")
    assert v2["stability"] == night.stability
    assert v2["style"] == night.style
    assert v2["speed"] == tts.clamp(night.speed, 0.7, 1.2)


def test_clause_drift_is_audible_as_tempo_not_just_the_note():
    """MiniMax and the Gemini direction round the note to whole semitones, so a
    drift under half a semitone vanished; two plain clauses must not arrive at
    the same speed either, or a reply keeps one clock."""
    base = tts.Delivery(pace=1.0, pitch=0.0)
    first = tts.clause_delivery("Main tumhe yaad karti hoon.", 0, 3, base)
    second = tts.clause_delivery("Aaj raat ka mausam accha hai.", 1, 3, base)
    assert abs(first.pitch - second.pitch) < 0.5
    a = tts.preset("night", first)
    b = tts.preset("night", second)
    assert round(a.pitch) == round(b.pitch)
    assert round(a.speed, 4) != round(b.speed, 4)
    assert 0.5 <= a.speed <= 1.5 and 0.5 <= b.speed <= 1.5


def test_elevenlabs_free_plan_retries_on_a_premade_voice(monkeypatch):
    """A free plan answers 402 for a library voice (the old default), which is
    why the provider was lost on every turn; the premade set is allowed."""
    monkeypatch.setenv("ELLA_ELEVEN_KEY", fake_key())
    monkeypatch.delenv("ELLA_ELEVEN_VOICE", raising=False)
    tts._BLOCKED_VOICE.clear()
    try:
        class Plan:
            def __init__(self):
                self.calls = []

            async def post(self, url, **kwargs):
                self.calls.append(url)
                if len(self.calls) == 1:
                    blocked = _Reply(b"", {"detail": {"code": "paid_plan_required"}})
                    blocked.status_code = 402

                    def refuse():
                        raise httpx.HTTPStatusError(
                            "402 payment_required", request=httpx.Request("POST", url),
                            response=httpx.Response(402, json={"detail": {"code": "paid_plan_required"}}))
                    blocked.raise_for_status = refuse
                    return blocked
                return _Reply()

        plan = Plan()
        night = tts.preset("night")
        run(tts._elevenlabs(plan, "raat ho gayi", night, tts.Context()))
        assert plan.calls[0].endswith(tts.DEFAULT_ELEVEN_VOICE)
        assert plan.calls[1].endswith(tts.PREMADE_VOICES["close"])
        assert tts.eleven_voice(night) == tts.PREMADE_VOICES["close"]
        run(tts._elevenlabs(plan, "aur", night, tts.Context()))
        assert len(plan.calls) == 3 and plan.calls[2].endswith(tts.PREMADE_VOICES["close"])
    finally:
        tts._BLOCKED_VOICE.clear()


def test_elevenlabs_a_blocked_voice_for_another_reason_still_fails(monkeypatch):
    monkeypatch.setenv("ELLA_ELEVEN_KEY", fake_key())
    tts._BLOCKED_VOICE.clear()
    try:
        class Once(_Client):
            async def post(self, url, **kwargs):
                self.calls.append((url, kwargs))
                reply = _Reply(b"", {"detail": {"code": "invalid_api_key"}})

                def refuse():
                    raise httpx.HTTPStatusError(
                        "401", request=httpx.Request("POST", url), response=httpx.Response(401))
                reply.raise_for_status = refuse
                return reply

        with pytest.raises(httpx.HTTPStatusError):
            run(tts._elevenlabs(Once(), "hi", tts.preset("night"), tts.Context()))
        assert tts._BLOCKED_VOICE == {}
    finally:
        tts._BLOCKED_VOICE.clear()


def test_minimax_emotion_never_sends_neutral():
    for name in tts.PRESETS:
        got = tts.minimax_emotion(tts.preset(name), "speech-02-hd")
        assert got in tts.MINIMAX_EMOTIONS
        assert got != "neutral"


def test_minimax_voice_modify_follows_the_breath(monkeypatch):
    monkeypatch.setenv("ELLA_MINIMAX_KEY", fake_key())
    monkeypatch.setenv("ELLA_MINIMAX_GROUP", "group")
    monkeypatch.setenv("ELLA_MINIMAX_VOICE", "voice")
    client = _Client(body=b"", data={"data": {"audio": "494433"}})
    delivery = tts.Delivery(breath=1.0, intensity=0.2)
    run(tts._minimax(client, "close to you", tts.preset("night", delivery)))
    body = client.calls[0][1]["json"]
    assert body["voice_modify"]["intensity"] > 0     # + is softer, closer
    assert body["voice_modify"]["timbre"] < 0        # - is fuller
    assert body["voice_setting"]["emotion"] in tts.MINIMAX_EMOTIONS


def test_cache_key_separates_the_same_clause_in_two_places():
    a = tts._cache_key("elevenlabs", "yes", "night", None, tts.Context(previous="one"))
    b = tts._cache_key("elevenlabs", "yes", "night", None, tts.Context(previous="two"))
    assert a != b
    assert a == tts._cache_key("elevenlabs", "yes", "night", None, tts.Context(previous="one"))


def test_a_tag_is_kept_only_for_the_models_that_read_it():
    assert tts.for_model("[softly] hi", "eleven_multilingual_v2") == "hi"
    assert tts.for_model("[softly] hi", "eleven_v4") == "[softly] hi"
    assert tts.strip_tags("[warmly] hello [breathily] there") == "hello there"
    assert tts.known_tags("[sighs] hi [warmly]") == ["sighs"]


def test_minimax_gets_an_interjection_only_on_the_model_that_performs_it():
    assert tts.minimax_text("[sighs] close to you", "speech-2.8-hd") == "(sighs) close to you"
    # 02 and 2.6 read a parenthesis as pronunciation, so the tag is dropped.
    assert tts.minimax_text("[sighs] close to you", "speech-02-hd") == "close to you"
    assert tts.minimax_text("[softly] hi", "speech-2.8-hd") == "hi"   # no such interjection


def test_minimax_text_says_each_interjection_once():
    got = tts.minimax_text("[sighs] a whole line [sighs] and more [chuckles]", "speech-2.8-turbo")
    assert got == "(sighs) (chuckle) a whole line and more"


def test_minimax_body_normalises_numbers_and_requests_interjections(monkeypatch):
    monkeypatch.setenv("ELLA_MINIMAX_KEY", fake_key())
    monkeypatch.setenv("ELLA_MINIMAX_GROUP", "group")
    monkeypatch.setenv("ELLA_MINIMAX_VOICE", "voice")
    monkeypatch.setenv("ELLA_MINIMAX_MODEL", "speech-2.8-hd")
    client = _Client(body=b"", data={"data": {"audio": "494433"}})
    run(tts._minimax(client, "[sighs] it is 12:02", tts.preset("night")))
    body = client.calls[0][1]["json"]
    assert body["text"] == "(sighs) it is 12:02"
    assert body["text_normalization_mode"] == "basic"


def test_quality_normalisation_falls_back_where_the_model_cannot_do_it(monkeypatch):
    monkeypatch.setenv("ELLA_MINIMAX_KEY", fake_key())
    monkeypatch.setenv("ELLA_MINIMAX_GROUP", "group")
    monkeypatch.setenv("ELLA_MINIMAX_VOICE", "voice")
    monkeypatch.setenv("ELLA_MINIMAX_MODEL", "speech-02-hd")
    monkeypatch.setenv("ELLA_MINIMAX_NORMALIZE", "quality")
    client = _Client(body=b"", data={"data": {"audio": "494433"}})
    run(tts._minimax(client, "it is 12:02", tts.preset("studio")))
    assert client.calls[0][1]["json"]["text_normalization_mode"] == "basic"


def test_api_request_becomes_a_delivery():
    from server.app import TTSRequest, _delivery
    req = TTSRequest(text="hi", pace=1.2, pitch=2, intensity=0.8, breath=0.5, voice="v1")
    got = _delivery(req)
    assert (got.pace, got.pitch, got.intensity, got.breath, got.voice) == (1.2, 2.0, 0.8, 0.5, "v1")
    assert _delivery(TTSRequest(text="hi")) == tts.Delivery()


# ── signed updates ────────────────────────────────────────────────────────

VECTOR = {
    "pub": "d/qPh+d/M1RSFcbAD+FuPZ1laRextkB7QQ0qJDcviT4=",
    "sig": "kf4wqgR1Hie7o0lIRCaPpyRODCy4/WMZuPGdHzX+Vxwb0KuocD9XCWem0n5uqnLVfrxUyDXF+FRhvtuek1YHDQ==",
    "msg": '{"version":"9.9.9"}',
}


def test_ed25519_verifies_a_real_signature():
    pub = base64.b64decode(VECTOR["pub"])
    sig = base64.b64decode(VECTOR["sig"])
    assert update.verify(pub, VECTOR["msg"].encode(), sig) is True


def test_ed25519_rejects_tampering():
    pub = base64.b64decode(VECTOR["pub"])
    sig = base64.b64decode(VECTOR["sig"])
    assert update.verify(pub, b'{"version":"9.9.8"}', sig) is False
    assert update.verify(pub[:31] + b"\x00", VECTOR["msg"].encode(), sig) is False
    assert update.verify(pub, VECTOR["msg"].encode(), sig[:-1] + b"\x00") is False


def test_version_compare_and_pinned_key(tmp_path, monkeypatch):
    assert update._newer("1.2.0", "1.1.9")
    assert not update._newer("1.1.0", "1.1.0")
    monkeypatch.delenv("ELLA_UPDATE_PUBKEY", raising=False)
    monkeypatch.setenv("ELLA_UPDATE_PUBKEY_FILE", str(tmp_path / "k.txt"))
    assert update.pubkey() is None
    (tmp_path / "k.txt").write_text(VECTOR["pub"] + "\n")
    assert update.pubkey() == base64.b64decode(VECTOR["pub"])


def test_update_check_refuses_an_unsigned_manifest(monkeypatch):
    monkeypatch.setenv("ELLA_UPDATE_PUBKEY", VECTOR["pub"])
    monkeypatch.setenv("ELLA_VERSION", "1.0.0")

    async def fake_fetch(url, timeout=12.0):
        body = {"version": "2.0.0", "platforms": {"win": {"url": "x", "sha256": "y"}}}
        return body, json.dumps(body).encode()
    monkeypatch.setattr(update, "fetch", fake_fetch)

    out = run(update.check("https://example.test/update.json"))
    assert out["ok"] and out["verified"] is False
    assert out["update_available"] is False and "signature" in out["reason"]


def test_update_check_refuses_a_body_that_differs_from_the_signature(monkeypatch):
    manifest = {"version": "1.0.0", "platforms": {"win": {"url": "https://example.test/setup.exe",
                                                          "sha256": "a" * 64, "size": 5}},
                "signature": VECTOR["sig"]}

    async def fake_fetch(url, timeout=12.0):
        return manifest, b"{}"
    monkeypatch.setattr(update, "fetch", fake_fetch)
    monkeypatch.setenv("ELLA_UPDATE_PUBKEY", VECTOR["pub"])
    monkeypatch.setenv("ELLA_VERSION", "1.0.0")
    out = run(update.check("https://example.test/update.json"))
    assert out["ok"] and out["verified"] is False, "a body that differs from what was signed is refused"
    assert out["update_available"] is False


def test_update_check_without_url_or_key(monkeypatch):
    monkeypatch.delenv("ELLA_UPDATE_URL", raising=False)
    assert run(update.check(None))["ok"] is False
    monkeypatch.setenv("ELLA_UPDATE_URL", "https://example.test/u.json")
    monkeypatch.delenv("ELLA_UPDATE_PUBKEY", raising=False)
    monkeypatch.setenv("ELLA_UPDATE_PUBKEY_FILE", "/nonexistent/key.txt")
    assert run(update.check(None))["ok"] is False


def test_download_refuses_a_sha_mismatch(tmp_path, monkeypatch):
    class Resp:
        content = b"payload"
        status_code = 200

        def raise_for_status(self):
            return None

    class Client:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url):
            return Resp()

    monkeypatch.setattr(update.httpx, "AsyncClient", Client)

    async def go():
        await update.download_verified({"url": "https://example.test/x.exe", "sha256": "0" * 64},
                                       str(tmp_path / "x.exe"))
    with pytest.raises(ValueError) as exc:
        run(go())
    assert "mismatch" in str(exc.value)


# ── crash reports ─────────────────────────────────────────────────────────

@pytest.fixture()
def db_factory():
    async def make():
        db = await aiosqlite.connect(":memory:")
        db.row_factory = aiosqlite.Row
        await ops.init(db)
        await crash.init(db)
        return db
    return make


def test_crash_dedupes_and_redacts_tokens(db_factory):
    token_like = "sk-" + "live" + "abcdefghijklmnop"

    async def go():
        db = await db_factory()
        payload = {"kind": "error", "message": "boom " + token_like,
                   "stack": "Error: boom\n  at boot (app.js:12)"}
        first = await crash.report(db, payload, "ua/1")
        second = await crash.report(db, payload, "ua/1")
        rows = await crash.listing(db)
        stats = await crash.stats(db)
        await db.close()
        return first, second, rows, stats
    first, second, rows, stats = run(go())
    assert first["fingerprint"] == second["fingerprint"]
    assert second["count"] == 2
    assert len(rows) == 1 and stats["events"] == 2
    assert "abcdefghijklmnop" not in rows[0]["message"]


def test_crash_rate_limit_and_shape_check():
    crash._IP_HIT.clear()
    assert crash.looks_like_crash({"message": "boom"}) is True
    assert crash.looks_like_crash({}) is False
    assert all(crash.rate_ok("10.0.0.5", 3) for _ in range(3))
    assert crash.rate_ok("10.0.0.5", 3) is False


def test_tts_endpoint_stitches_neighbour_clauses(monkeypatch):
    """The live HUD posts one clause at a time; without the neighbours each
    clause is synthesised from silence and the reply sounds assembled from
    pieces. The endpoint has to hand them to the provider as Context."""
    import httpx
    from server import app as appmod

    seen = []

    async def fake_synth(text, style, delivery=None, context=None):
        seen.append((text, context))
        return b"ID3audio", "elevenlabs"

    monkeypatch.setattr(tts, "synthesize", fake_synth)

    async def go(client):
        return await client.post("/api/tts", json={
            "text": "Doosra jumla.", "style": "night",
            "previous": "Pehla jumla.", "next": "Teesra jumla.",
            "pace": 0.94, "pitch": -0.8, "intensity": 0.6, "breath": 0.5,
        })

    async def main():
        transport = httpx.ASGITransport(app=appmod.app)
        async with appmod.app.router.lifespan_context(appmod.app):
            async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
                return await go(c)

    r = run(main())
    assert r.status_code == 200, r.text
    text, ctx = seen[-1]
    assert text == "Doosra jumla."
    assert ctx.previous == "Pehla jumla." and ctx.next == "Teesra jumla."


def test_tts_endpoint_without_neighbours_sends_no_context(monkeypatch):
    import httpx
    from server import app as appmod

    seen = []

    async def fake_synth(text, style, delivery=None, context=None):
        seen.append(context)
        return b"ID3audio", "elevenlabs"

    monkeypatch.setattr(tts, "synthesize", fake_synth)

    async def main():
        transport = httpx.ASGITransport(app=appmod.app)
        async with appmod.app.router.lifespan_context(appmod.app):
            async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
                return await c.post("/api/tts", json={"text": "Akela jumla.", "style": "warm"})

    r = run(main())
    assert r.status_code == 200, r.text
    assert seen[-1] is None


def test_tts_context_is_bounded():
    from server.app import TTSRequest, _context

    req = TTSRequest(text="a", previous="p" * 5000, next="")
    ctx = _context(req)
    assert len(ctx.previous) == 600 and ctx.next == ""
    assert _context(TTSRequest(text="a")) is None


def test_clause_emotion_becomes_the_provider_emotion():
    """A clause that reads as seductive has to reach MiniMax as "whisper" and must
    not change the preset for the rest of the reply."""
    base = tts.preset("warm")
    said = tts._apply(base, tts.Delivery(emotion="seductive"))
    assert said.emotion[0] == "whisper"
    assert said.style > base.style and said.stability < base.stability
    assert tts.minimax_emotion(said, "speech-2.8-hd") == "whisper"


def test_apologetic_clause_turns_sad_and_focused_stays_calm():
    base = tts.preset("night")
    assert tts.minimax_emotion(tts._apply(base, tts.Delivery(emotion="apologetic")), "speech-02-hd") == "sad"
    assert tts.minimax_emotion(tts._apply(base, tts.Delivery(emotion="focused")), "speech-02-hd") == "calm"


def test_clause_emotion_never_moves_a_preset_out_of_range():
    base = tts.preset("warm")
    for name in tts.EMOTION_MAP:
        got = tts._apply(base, tts.Delivery(emotion=name, pace=9, pitch=99, intensity=9, breath=9))
        assert 0.0 <= got.style <= 1.0 and 0.0 <= got.stability <= 1.0
        assert 0.6 <= got.speed <= 1.4


def test_tts_endpoint_forwards_emotion(monkeypatch):
    import httpx
    from server import app as appmod

    seen = []

    async def fake_synth(text, style, delivery=None, context=None):
        seen.append(delivery)
        return b"ID3audio", "elevenlabs"

    monkeypatch.setattr(tts, "synthesize", fake_synth)

    async def main():
        transport = httpx.ASGITransport(app=appmod.app)
        async with appmod.app.router.lifespan_context(appmod.app):
            async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
                return await c.post("/api/tts", json={"text": "a", "emotion": "Seductive"})

    r = run(main())
    assert r.status_code == 200, r.text
    assert seen[-1].emotion == "seductive"


def test_cache_key_separates_two_feelings_of_the_same_words():
    """The same words said seductive and said apologetic are two recordings; a
    cache that ignored the emotion would replay the first take forever."""
    soft = tts._cache_key("elevenlabs", "Main theek hoon.", "night", tts.Delivery(emotion="seductive"))
    sad = tts._cache_key("elevenlabs", "Main theek hoon.", "night", tts.Delivery(emotion="apologetic"))
    plain = tts._cache_key("elevenlabs", "Main theek hoon.", "night", tts.Delivery())
    assert soft != sad and soft != plain and sad != plain


def test_two_feelings_are_two_provider_calls(monkeypatch):
    """End to end: the second feeling must not be answered from the first one's
    cache entry."""
    calls = []

    async def provider(client, text, p, ctx=None):
        calls.append(p.emotion[0])
        return b"ID3" + bytes([len(calls)])

    monkeypatch.setenv("ELLA_ELEVEN_KEY", "k")
    monkeypatch.setitem(tts._BY_NAME, "elevenlabs", provider)
    monkeypatch.setattr(tts, "_disk_get", lambda key: None)
    monkeypatch.setattr(tts, "_disk_put", lambda key, audio, name: None)
    tts._CACHE.clear()

    a = run(tts.synthesize("Main theek hoon.", "night", tts.Delivery(emotion="seductive")))
    b = run(tts.synthesize("Main theek hoon.", "night", tts.Delivery(emotion="apologetic")))
    c = run(tts.synthesize("Main theek hoon.", "night", tts.Delivery(emotion="seductive")))

    assert a[0] != b[0]
    assert a[0] == c[0] and len(calls) == 2


def test_persona_only_names_tags_the_chain_understands():
    """The prompt teaches her bracketed delivery; every tag it names has to be one
    the providers accept, or the persona would hand out words a model reads out."""
    from server import persona

    named = {t.strip().lower() for t in tts._TAG.findall(persona.BASE)}
    assert named, "the persona should name some voice tags"
    assert named <= tts.SUPPORTED_TAGS, sorted(named - tts.SUPPORTED_TAGS)


def test_persona_tells_her_to_use_tags_rarely():
    from server import persona

    text = persona.BASE.lower()
    assert "at most" in text and "one per reply" in text


def test_feeling_is_read_from_hinglish_and_english():
    assert tts.infer_emotion("Yaar dil se keh rahi hoon, raat ko paas aao") == "seductive"
    assert tts.infer_emotion("Aap thak gaye hain, aram karein aur pani pi lein") == "caring"
    assert tts.infer_emotion("Sorry yaar, meri ghalti thi") == "apologetic"
    assert tts.infer_emotion("Deploy ke baad error log dekho, build fail") == "focused"


def test_one_word_does_not_decide_the_feeling():
    """A single cue is a coincidence; two are a feeling."""
    assert tts.infer_emotion("Two pineapples and a love of lists") == ""
    assert tts.infer_emotion("") == ""
    assert tts.infer_emotion("The report is on the table.") == ""


def test_preset_reads_a_clause_that_arrives_without_a_feeling():
    base = tts.preset("warm")
    said = tts.preset("warm", tts.Delivery(), "Yaar dil se, raat ko paas aao")
    assert said.emotion[0] == "whisper"
    assert base.emotion[0] != "whisper"
    # an explicit feeling from the client still wins over the words
    told = tts.preset("warm", tts.Delivery(emotion="apologetic"), "Yaar dil se, paas aao")
    assert told.emotion[0] == "sad"
    assert tts.preset("warm", tts.Delivery(emotion="apologetic"), "sad").emotion[0] == "sad"


def test_stream_gives_each_clause_its_own_delivery(monkeypatch):
    """The stream used to hand the same delivery to every clause, so a question
    and the closing line were read in exactly the same metre."""
    seen = []

    async def fake_synth(text, style, delivery=None, context=None, prefer=""):
        seen.append((text, delivery))
        return b"ID3x", "elevenlabs"

    monkeypatch.setattr(tts, "synthesize", fake_synth)
    frames = run_collect(tts.synthesize_stream("Kya abhi turant aa rahe ho? Sorry yaar, meri ghalti thi.", "night"))
    assert len(frames) == 2 and len(seen) == 2
    (q_text, q), (a_text, a) = seen
    assert q_text.endswith("?") and q.pitch > (a.pitch or 0)
    assert a.pace < q.pace
    assert q.emotion == "urgent" and a.emotion == "apologetic"


def test_clause_delivery_matches_the_hud_rules():
    base = tts.Delivery(pace=1, pitch=0, breath=0.4)
    q = tts.clause_delivery("Kya tum sun rahi ho?", 0, 2, base)
    last = tts.clause_delivery("Main theek hoon.", 1, 2, base)
    mid = tts.clause_delivery("Aur tum kaise ho", 0, 3, base)
    assert q.pitch > mid.pitch > last.pitch
    assert last.pace < mid.pace
    # The breath follows what is spoken: `mid` has no punctuation, so the
    # softener gives it a "…" and it leans in — the clients have always read it
    # that way (`trailingBreath` in js/voice.js, `trailing` in web/src/voice.ts).
    assert mid.breath > last.breath
    assert 0.6 <= last.pace <= 1.4 and -6 <= q.pitch <= 6


def test_clause_delivery_keeps_a_told_feeling():
    told = tts.Delivery(emotion="playful")
    got = tts.clause_delivery("Sorry yaar, meri ghalti thi", 0, 1, told)
    assert got.emotion == "playful"
    assert tts.clause_delivery("Sorry yaar, meri ghalti thi", 0, 1).emotion == "apologetic"


def test_no_two_clauses_sit_on_the_same_note():
    """Every plain clause used to arrive at exactly the base pitch, so a three
    line answer was recited on one note instead of spoken."""
    a = tts.clause_delivery("Main theek hoon yaar", 0, 3)
    b = tts.clause_delivery("Aaj mausam acha hai", 0, 3)
    assert a.pitch != b.pitch
    assert a.pitch == tts.clause_delivery("Main theek hoon yaar", 0, 3).pitch
    assert abs(a.pitch) < 0.5 and abs(b.pitch) < 0.5


def test_the_reply_leans_in_then_settles():
    """The arc scales the server's own lift, so a question asked mid-reply is
    more alive than the same question in a two-line answer."""
    assert tts.clause_arc(0, 5) < tts.clause_arc(1, 5)
    assert tts.clause_arc(4, 5) < tts.clause_arc(3, 5) < tts.clause_arc(1, 5)
    assert tts.clause_arc(0, 1) == 0.98
    assert (tts.clause_delivery("Kya tum sun rahi ho?", 1, 4).pitch
            > tts.clause_delivery("Kya tum sun rahi ho?", 0, 2).pitch)


def test_a_long_clause_gets_a_breath_not_a_cut():
    long = ("Main aapko batana chahti hoon ki aaj ka din kaisa raha aur kya kya hua "
            "sab theek hai na")
    got = tts.clause_breath(long)
    assert got != long and got.count(",") == 1
    assert got.replace(",", "").replace(" ", "") == long.replace(" ", "")
    assert tts.clause_breath("Chhota line hai") == "Chhota line hai"
    told = "Haan, sab theek hai aur aaj mausam bhi bahut acha hai to soche bata doon"
    assert tts.clause_breath(told) == told


def run_collect(agen):
    """Collect every frame an async generator yields."""
    async def go():
        return [frame async for frame in agen]

    return run(go())


def test_delivery_pitch_is_semitones_over_the_preset():
    """The panel sends a ratio and converts to semitones; the server adds them to
    the character's own pitch in whole semitones and never goes wild."""
    night = tts.preset("night")                      # pitch -2
    lift = tts.preset("night", tts.Delivery(pitch=2.4))
    drop = tts.preset("night", tts.Delivery(pitch=-2.4))
    assert lift.pitch == night.pitch + 2
    assert drop.pitch == night.pitch - 2
    assert tts.preset("night", tts.Delivery(pitch=99)).pitch == 12


def test_pitch_reaches_the_server_in_semitones():
    """The panel carried pitch as a -1..1 ratio once, and api.js converted it
    (x6, clamped). The panel now carries semitones itself (CLAUSE_PITCH), so the
    value must go out as it is: the conversion turned a question's 1.2 into 6."""
    import pathlib
    src = (pathlib.Path(__file__).resolve().parents[1] / "js" / "api.js").read_text()
    assert "Math.min(6, p.pitch)" in src
    assert "p.pitch * 6" not in src


def test_one_reply_keeps_one_voice():
    """A provider that fails on clause four used to hand the rest of the answer to
    the next vendor; the panel now locks the first voice and drops to the phone."""
    import pathlib

    src = (pathlib.Path(__file__).resolve().parents[1] / "js" / "voice.js").read_text()
    assert "let voiceLock = ''" in src
    assert "[voiceLock, 'browser']" in src
    assert "if (!voiceLock) voiceLock = candidate" in src


def test_hud_stops_speaking_when_you_talk():
    """The classic panel has barge-in; the HUD talked over the user until a new
    line arrived. Starting a phrase now cuts her off."""
    import pathlib

    src = (pathlib.Path(__file__).resolve().parents[1] / "web" / "src" / "App.tsx").read_text()
    assert "if (aud.transcript) stopSpeaking()" in src
    assert "stopSpeaking" in src.split("} from \"./voice\"")[0]


def test_panel_elevenlabs_call_stitches_and_skips_v3():
    """The panel's own-key path now sends the neighbours, and still skips them for
    eleven_v3/v4, which reject previous_text (server/tts.py does the same)."""
    import pathlib

    src = (pathlib.Path(__file__).resolve().parents[1] / "js" / "voice.js").read_text()
    assert "body.previous_text = shaped.previous" in src
    assert "body.next_text = shaped.next" in src
    assert "/^eleven_(v3|v4)/" in src


def test_spoken_text_never_stops_on_a_syllable():
    """A voice that ends mid-word ("...and the repor…") sounds broken, not short."""
    from server import persona

    long = ("yeh ek lambi baat hai jo khatam hi nahi hoti aur chalte chale jati hai "
            "bina kisi pause ke jab tak microphone band na ho jaye aur phir bhi") * 3
    out = persona.spoken_short(long, limit=120)
    assert out.endswith("…")
    assert not out[:-1].endswith(" ")
    head = out[:-1]
    assert head == head.rstrip() and not head.endswith(",") and not head.endswith(";")
    # the whole words before the ellipsis are intact words of the original
    assert head.split()[-1] in long
    assert len(out) <= 121


def test_spoken_text_prefers_a_finished_sentence():
    from server import persona

    text = "Pehla jumla poora hai. Doosra jumla bhi poora hai lekin lamba hai zyada."
    out = persona.spoken_short(text, limit=40)
    assert out.endswith(".") and not out.endswith("…")


def test_panel_and_server_hear_the_same_feelings():
    """js/voice.js detects emotion for its own-key path; the server does it for
    everyone else. One vocabulary, or the same reply sounds happy in one place and
    flat in the other."""
    import pathlib
    import re

    src = (pathlib.Path(__file__).resolve().parents[1] / "js" / "voice.js").read_text()
    block = re.search(r"const EMOTION_WORDS = \{(.*?)\n  \};", src, re.S).group(1)
    panel = {}
    for m in re.finditer(r"(\w+): \[(.*?)\]", block, re.S):
        panel[m.group(1)] = {x.strip().strip("'") for x in m.group(2).split(",") if x.strip()}

    for name, cues in tts.EMOTION_CUES.items():
        missing = [c for c in cues if c not in panel.get(name, set())]
        assert not missing, f"{name}: panel cannot hear {missing}"


def test_urdu_and_devanagari_sentences_split():
    """She speaks Hinglish and may answer in Urdu script; its full stop is ۔, and
    Devanagari uses ।. Without them a whole reply was one long clause: no pauses,
    no streaming, one flat delivery."""
    urdu = tts.clauses("Yeh pehli baat hai۔ Aur doosri baat hai۔")
    hindi = tts.clauses("Yeh pehli baat hai। Aur doosri baat hai।")
    assert len(urdu) == 2 and len(hindi) == 2


def test_both_clients_split_the_same_way():
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    hud = (root / "web" / "src" / "voice.ts").read_text()
    assert "۔।" in panel and "۔।" in hud


def test_panel_and_hud_know_every_tag_the_server_does():
    """A tag the clients do not know is read out loud by a browser voice ("long
    pause" as words). Both client lists must be exactly the server's set."""
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[1]
    panel = re.search(r"const KNOWN_TAGS = new Set\(\[(.*?)\]\);",
                      (root / "js" / "voice.js").read_text(), re.S).group(1)
    hud = re.search(r"const SOUNDABLE.*?\]\.map",
                    (root / "web" / "src" / "voice.ts").read_text(), re.S).group(0)
    panel_tags = {t.strip().strip("'") for t in panel.split(",") if t.strip()}
    hud_tags = set(re.findall(r'"([^"]+)"', hud))
    assert panel_tags == set(tts.SUPPORTED_TAGS), sorted(set(tts.SUPPORTED_TAGS) ^ panel_tags)
    assert hud_tags == set(tts.SUPPORTED_TAGS), sorted(set(tts.SUPPORTED_TAGS) ^ hud_tags)


def test_stream_endpoint_forwards_the_feeling(monkeypatch):
    """The stream route carried pace, pitch, breath and voice but not emotion, so a
    streaming reply could not be told how a line feels."""
    import httpx
    from server import app as appmod

    seen = []

    async def fake_stream(text, style, delivery=None):
        seen.append(delivery)
        yield {"clause": "a", "audio": "", "provider": "elevenlabs"}

    monkeypatch.setattr(tts, "synthesize_stream", fake_stream)

    async def main():
        transport = httpx.ASGITransport(app=appmod.app)
        async with appmod.app.router.lifespan_context(appmod.app):
            async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
                return await c.get("/api/tts/stream",
                                   params={"text": "a", "emotion": "Seductive", "pace": 0.95})

    r = run(main())
    assert r.status_code == 200, r.text
    assert seen[-1].emotion == "seductive" and seen[-1].pace == 0.95


def test_gemini_gets_the_feeling_in_its_prompt():
    """Gemini TTS has no emotion or pace field: the steer is the prompt text. The
    body used to be the bare clause, so a Google-only setup read every reply in
    one flat default no matter what mood the client sent."""
    import asyncio
    import base64

    pcm = base64.b64encode(b"\x00\x00" * 240).decode()
    data = {"candidates": [{"content": {"parts": [
        {"inlineData": {"data": pcm, "mimeType": "audio/L16;codec=pcm;rate=24000"}}]}}]}
    client = _Client(body=b"", data=data)
    delivery = tts.Delivery(emotion="seductive", pace=0.9, breath=0.8)
    p = tts.preset("night", delivery)
    asyncio.run(tts._gemini(client, "Aa jao paas.", p))
    said = client.calls[-1][1]["json"]["contents"][0]["parts"][0]["text"]
    assert said.startswith("Say the following in a low, breathy, intimate voice")
    assert "a little slower than normal" in said
    assert said.endswith("Aa jao paas.")


def test_gemini_keeps_the_feeling_the_client_used_not_the_vendor_copy():
    """'seductive' maps to MiniMax's 'whisper' for the vendor call; Gemini must
    still hear the word the person's client actually sent, or both come out the
    same breathy read."""
    assert "whisper" in tts.preset("night", tts.Delivery(emotion="seductive")).emotion
    assert tts.gemini_direction(tts.preset("night", tts.Delivery(emotion="seductive"))) \
        .startswith("Say the following in a low, breathy, intimate voice")
    playful = tts.preset("day", tts.Delivery(emotion="playful"))
    assert "playfully" in tts.gemini_direction(playful)


def test_stream_keeps_the_voice_that_spoke_first(monkeypatch):
    """A provider hiccup in the middle of an answer used to swap her voice
    between clauses; the first speaker is asked for the rest of the reply."""
    seen = []

    async def fake_synth(piece, style, delivery=None, context=None, prefer=""):
        seen.append(prefer)
        return b"\xff\xfb", "primeira"

    monkeypatch.setattr(tts, "synthesize", fake_synth)

    async def go():
        return [item async for item in tts.synthesize_stream("Ek. Do. Teen.", "night")]
    run(go())
    assert seen == ["", "primeira", "primeira"]


def test_a_preferred_provider_is_tried_before_the_chain(monkeypatch):
    calls = []

    async def fake_a(client, text, p, ctx=None):
        calls.append("a")
        return b"ID3a"

    async def fake_b(client, text, p, ctx=None):
        calls.append("b")
        return b"ID3b"

    monkeypatch.setitem(tts._BY_NAME, "a", fake_a)
    monkeypatch.setitem(tts._BY_NAME, "b", fake_b)
    monkeypatch.setattr(tts, "_chain_names", lambda: ["b", "a"])
    monkeypatch.setattr(tts, "_has", lambda name: True)
    audio, name = run(tts.synthesize("pin the speaker test", "night", None, None, prefer="a"))
    assert name == "a" and calls == ["a"] and audio.startswith(b"ID3")


def test_a_quoted_question_still_lifts():
    """`"Aa jao?"` ends on the quote, not the mark, so it was read as a statement."""
    base = tts.Delivery(pace=1.0, pitch=0.0)
    plain = tts.clause_delivery("Kya tum aa rahe ho?", 0, 2, base)
    quoted = tts.clause_delivery('"Kya tum aa rahe ho?"', 0, 2, base)
    stated = tts.clause_delivery("Main aa rahi hoon.", 0, 2, base)
    assert abs(quoted.pitch - plain.pitch) < 0.02  # drift aside, same lift
    assert quoted.pitch > stated.pitch
    assert tts.spoken_tail('"Aa jao?"').endswith("?")
    assert tts.spoken_tail("(Aa jao?)").endswith("?")

    hud = (Path(__file__).resolve().parents[1] / "web" / "src" / "voice.ts").read_text()
    assert 'const said = clause.trim().replace(/[)\\]"\'”’»]+$/, "");' in hud
    assert "QUESTION_END.test(said)" in hud


def test_the_memory_cache_evicts_the_least_used_line():
    """First-inserted eviction pushed the line she says every night out of the
    memory cache the moment 60 cold lines went by; a touched line is kept."""
    tts._CACHE.clear()
    try:
        for i in range(tts._CACHE_MAX):
            tts._cache_put(f"k{i}", (b"a", "local"))
        assert tts._cache_get("k0") is not None
        tts._cache_put("k-new", (b"b", "local"))
        assert len(tts._CACHE) == tts._CACHE_MAX
        assert "k0" in tts._CACHE, "a touched line was evicted while a colder one stayed"
        assert "k1" not in tts._CACHE
    finally:
        tts._CACHE.clear()


def test_the_hud_retries_the_server_voice_after_a_failed_clause():
    """One 429 used to latch the browser's robotic voice on for the session."""
    src = (Path(__file__).resolve().parents[1] / "web" / "src" / "voice.ts").read_text()
    assert "let serverVoice = true;" not in src
    assert "serverDownUntil" in src and "function serverUsable" in src
    assert "serverFails = Math.min(serverFails + 1, 5);" in src
    assert "serverFailed();" in src and "serverSpoke();" in src


def test_the_hud_does_not_slow_server_audio_twice():
    """The server speaks a clause at its own pace; playing that audio again at
    rate slowed it twice and dragged the pitch down with it."""
    src = (Path(__file__).resolve().parents[1] / "web" / "src" / "voice.ts").read_text()
    assert "await play(audio, c.gain, 1);" in src
    # the pace does reach the server, and the browser voice still shapes itself
    assert "pace: delivery.pace" in src
    assert "u.rate = clamp(characterPace * c.delivery.pace, 0.6, 1.5);" in src


def test_a_sad_or_glad_hinglish_line_reaches_the_providers():
    """Neither feeling had a cue, so a condolence was read in her ordinary voice."""
    sad = tts.infer_emotion("Boss, aaj mujhe bahut udaasi ho rahi hai.")
    glad = tts.infer_emotion("Khushkhabri hai — tumhara kaam ho gaya.")
    assert sad == "sad" and glad == "happy"
    for name in (sad, glad):
        p = tts.preset("night", tts.Delivery(emotion=name))
        assert name in tts.gemini_direction(p).lower() or tts.GEMINI_DIRECTIONS[name] in tts.gemini_direction(p)
        assert tts.minimax_emotion(p, "speech-02-hd") == name
    # a plain line is still neutral
    assert tts.infer_emotion("File save ho gayi.") == ""


def test_every_supported_feeling_has_a_gemini_direction():
    """A feeling with no wording was silently dropped from Gemini's prompt."""
    for name in tts.SUPPORTED_TAGS | set(tts.EMOTION_CUES):
        said = tts.GEMINI_DIRECTIONS.get(name) or tts.GEMINI_DIRECTIONS.get(name.rstrip("s"))
        assert said, f"no Gemini direction for {name!r}"


def test_a_question_lifts_and_a_close_settles_for_gemini_too():
    """Every clause used to get the same direction wording, so Gemini read a
    question and a trailing close exactly alike."""
    lift = tts.gemini_direction(tts.preset("warm", tts.Delivery(pitch=2)))
    settle = tts.gemini_direction(tts.preset("warm", tts.Delivery(pitch=-1)))
    assert "lifting at the end" in lift
    assert "settling at the end" in settle
    assert lift != settle


def test_a_plain_read_is_not_steered():
    """Steering every clause would colour a neutral read; a preset with no feeling,
    normal pace and no breath must send the words themselves."""
    p = tts.Preset(stability=0.5, similarity=0.75, style=0.4, speed=1.0, pitch=0, volume=0.9)
    assert tts.gemini_direction(p) == ""


def test_panel_google_path_steers_the_same_way():
    """js/voice.js with a pasted Google key had the same hole as the server: the
    request body was the bare clause."""
    import pathlib

    src = (pathlib.Path(__file__).resolve().parents[1] / "js" / "voice.js").read_text()
    assert "geminiDirection(shaped, cfg)" in src
    assert "text: said ? `${said} ${shaped.text}` : shaped.text" in src
    assert "function geminiDirection(" in src


# ── keys typed in the browser ─────────────────────────────────────────────
def test_a_key_typed_in_the_browser_reaches_every_reader(tmp_path, monkeypatch):
    """The whole complaint: the panel could list providers, voice chains and
    connectors but there was no field to put a key in — every reader only looked
    at os.environ, so a browser edit was impossible without `setx` and a restart.
    A saved key must land in the environment at once, so providers, tts and
    connectors see it on the next request."""
    from server import keys, providers

    monkeypatch.setattr(keys, "PATH", tmp_path / "keys.json")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)

    slot = keys.set_value("GROQ_API_KEY", "gsk_" + "x" * 20)
    assert slot["set"] is True and slot["source"] == "browser"
    assert slot["hint"] == "…" + "x" * 4
    assert keys.value("GROQ_API_KEY").startswith("gsk_")
    assert next(p for p in providers.REGISTRY if p.id == "groq").configured() is True

    keys.set_value("GROQ_API_KEY", "")
    assert keys.value("GROQ_API_KEY") == ""
    assert next(p for p in providers.REGISTRY if p.id == "groq").configured() is False
    assert (tmp_path / "keys.json").read_text().strip() == "{}"


def test_the_key_file_is_owner_only_and_a_restart_is_not_needed(tmp_path, monkeypatch):
    import os

    from server import keys

    monkeypatch.setattr(keys, "PATH", tmp_path / "keys.json")
    keys.set_value("ELLA_ELEVEN_KEY", "el-" + "k" * 12)
    assert (os.stat(tmp_path / "keys.json").st_mode & 0o777) == 0o600
    # a fresh import with the same file puts it back into the environment
    monkeypatch.delenv("ELLA_ELEVEN_KEY", raising=False)
    assert keys.load() >= 1 and keys.value("ELLA_ELEVEN_KEY").startswith("el-")


def test_a_browser_key_wins_over_the_environment(tmp_path, monkeypatch):
    """Typing a key into the panel is the newer, explicit act: a stale `setx`
    value must not shadow it, or the fix looks broken to the person who just
    pasted a working key."""
    from server import keys

    monkeypatch.setattr(keys, "PATH", tmp_path / "keys.json")
    monkeypatch.setenv("GEMINI_API_KEY", "old-env-key")
    keys.set_value("GEMINI_API_KEY", "new-browser-key")
    assert keys.value("GEMINI_API_KEY") == "new-browser-key"


def test_the_key_endpoint_saves_lists_and_refuses_arbitrary_names(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from server import keys, security
    from server.app import app

    monkeypatch.setattr(keys, "PATH", tmp_path / "keys.json")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(security, "MODE", "off")

    with TestClient(app) as client:
        catalog = client.get("/api/keys").json()
        names = {s["name"] for s in catalog["slots"]}
        assert {"ANTHROPIC_API_KEY", "ELLA_ELEVEN_KEY", "OPENAI_API_KEY"} <= names
        assert any(s["group"] == "connectors" for s in catalog["slots"])

        saved = client.post("/api/keys", json={"name": "ANTHROPIC_API_KEY", "value": "sk-ant-" + "a" * 30})
        assert saved.status_code == 200 and saved.json()["slot"]["set"] is True
        assert saved.json()["ready"]["brain"] is True

        # a page must not be able to write just any environment variable
        assert client.post("/api/keys", json={"name": "PATH", "value": "/evil"}).status_code == 400
        assert client.post("/api/keys", json={"name": "LD_PRELOAD", "value": "/x.so"}).status_code == 400

        cleared = client.post("/api/keys", json={"name": "ANTHROPIC_API_KEY", "value": ""})
        assert cleared.status_code == 200 and cleared.json()["slot"]["set"] is False


def test_the_panel_and_the_hud_both_have_a_key_editor():
    """A field the user cannot find is the bug: the panel's drawer needs a KEYS
    tab wired to /api/keys, and the HUD's systems panel needs the same editor on
    its provider and connector cards."""
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    html = (root / "index.html").read_text()
    assert 'data-dtab="keys"' in html and 'id="keysList"' in html
    assert 'js/keys.js' in html
    panel = (root / "js" / "keys.js").read_text()
    assert "/api/keys" in panel and "/api/keys/test" in panel

    hud = (root / "web" / "src" / "components" / "Systems.tsx").read_text()
    assert "/api/keys" in hud and "KeyEditor" in hud


def test_typing_does_not_lose_the_draft_or_steal_the_focus():
    """Two real typing faults in the HUD: the caption bar closed on blur, which
    dropped focus to <body> so the next space opened the mic instead of typing,
    and `/` opened the bar while the owner was typing in another field."""
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    tel = (root / "web" / "src" / "components" / "Telemetry.tsx").read_text()
    assert "onBlur" not in tel, "the caption bar must not close when it loses focus"
    assert "input.current?.focus()" in tel, "focus stays in the field after sending"
    assert "isContentEditable" in tel, "`/` must not fire while typing in another field"

    css = (root / "web" / "src" / "index.css").read_text()
    assert "font-size: 16px" in css, "phones zoom into a field below 16px and eat keystrokes"


def test_her_answer_is_shown_in_full_not_cut_to_44_characters():
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    tel = (root / "web" / "src" / "components" / "Telemetry.tsx").read_text()
    assert "p.speech.slice(0, 44)" not in tel
    assert 'data-testid="answer"' in tel and "p.speech" in tel

    css = (root / "web" / "src" / "index.css").read_text()
    assert ".caption-answer" in css


def test_a_saved_key_does_not_stay_in_the_field():
    """SAVE cleared the input but kept the draft, so the next redraw put the
    secret back in the field — and it survived until a reload."""
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    panel = (root / "js" / "keys.js").read_text()
    save = panel[panel.index("save.addEventListener"):]
    save = save[:save.index("await refresh(true)")]
    assert "delete drafts[slot.name]" in save, "a saved value must leave the draft"
    forget = panel[panel.index("forget.addEventListener"):]
    forget = forget[:forget.index("await refresh(true)")]
    assert "delete drafts[slot.name]" in forget, "a forgotten value must leave the draft"


def test_tools_and_computer_do_not_float_over_the_cards():
    """Both buttons were fixed over the desk and sat on top of card text —
    worst on a phone, where they covered the TELEMETRY and SPEND headers."""
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    adv = (root / "js" / "advanced.js").read_text()
    pc = (root / "js" / "pc.js").read_text()
    for name, src in (("Tools", adv), ("Computer", pc)):
        assert "querySelector('.cmdbar')" in src, name + " docks into the command strip"
        assert "is-docked" in src, name + " carries the docked style"
    css = adv[adv.index(".adv-fab.is-docked"):]
    assert "position:static" in css.split("}")[0], "a docked button must not float"


def test_the_intro_skips_on_the_first_click():
    """The splash said "click to skip" but ignored a click until every line had
    printed, so the desk stayed covered for two seconds."""
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    app = (root / "js" / "app.js").read_text()
    click = app[app.index("overlay.onclick"):]
    click = click[:click.index(";")]
    assert "finish(" in click, "the click must finish the intro at once"
    assert "i < BOOT_LINES.length" not in click, "no click is refused while the lines print"


def test_the_hud_hears_every_feeling_the_server_can():
    """web/src/voice.ts keeps its own copy of the cue words; one missing there
    and a clause the server would read as sad leaves the HUD's delivery empty."""
    hud = (Path(__file__).resolve().parents[1] / "web" / "src" / "voice.ts").read_text()
    for name, cues in tts.EMOTION_CUES.items():
        block = hud.split(f'{name}: [', 1)
        assert len(block) == 2, f"the HUD has no {name} cues"
        window = block[1].split("]", 1)[0]
        missing = [c for c in cues if c not in window]
        assert not missing, f"{name}: HUD cannot hear {missing}"


def test_an_exclamation_lifts_and_runs_on():
    """`!` used to be shaped exactly like a full stop, so "Yay! Ho gaya!" was
    recited flat. A person lifts her voice and pushes an excited line on."""
    base = tts.Delivery(pace=1.0, pitch=0.0)
    told = tts.clause_delivery("Yay! Ho gaya!", 0, 2, base)
    stated = tts.clause_delivery("Ho gaya.", 0, 2, base)
    asked = tts.clause_delivery("Ho gaya?", 0, 2, base)
    assert told.pitch > stated.pitch
    assert asked.pitch > told.pitch          # a question still lifts most
    assert told.pace > stated.pace           # and an excited line runs on
    assert 0.6 <= told.pace <= 1.4 and -6 <= told.pitch <= 6


def test_an_excited_last_clause_does_not_settle():
    """The closing line settles and slows; an excited one keeps its energy to
    the end, so "Chalo shuru karte hain!" is not read as "Chalo shuru karte hain."."""
    base = tts.Delivery(pace=1.0, pitch=0.0)
    excited = tts.clause_delivery("Chalo shuru karte hain!", 2, 3, base)
    closed = tts.clause_delivery("Chalo shuru karte hain.", 2, 3, base)
    assert excited.pitch > closed.pitch
    assert excited.pace > closed.pace
    # A quoted or bracketed exclamation is the same mark, same lift.
    quoted = tts.clause_delivery('"Chalo shuru karte hain!"', 2, 3, base)
    assert abs(quoted.pitch - excited.pitch) < 0.02
    assert tts.spoken_tail('"Yay!"').endswith("!")


def test_both_clients_carry_the_exclamation_rule():
    """The panel and the HUD shape her voice themselves when the server is not
    speaking; if either keeps `!` as a full stop the two voices disagree."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    hud = (root / "web" / "src" / "voice.ts").read_text()

    lift = panel.split("function clausePitchOffset(", 1)[1].split("function ", 1)[0]
    assert "/[!！][" in lift and "CLAUSE_PITCH.exclaim" in lift
    assert "const exclaim = /[!！][" in panel
    decay = panel.split("const decay =", 1)[1].split(";", 1)[0]
    assert "!exclaim" in decay and "1 + (0.9 - 1) * arc" in decay

    assert "const EXCLAIM_END = /[!！]$/;" in hud
    assert "const exclaim = EXCLAIM_END.test(said);" in hud
    assert "exclaim ? 0.9" in hud and "exclaim ? 1.05" in hud


def test_a_list_pauses_at_its_own_marks():
    """A person stops at a semicolon, a dash and a colon, not only at a full
    stop. Those marks were absent from the splitter, so a spoken list —
    "Teen cheezein: pehla ... ; doosra ... — teesra" — arrived as one long
    clause with a single flat delivery and no beat between the items."""
    parts = tts.clauses("Teen cheezein: pehla kaam; doosra kaam — teesra kaam.")
    assert parts == ["Teen cheezein:", "pehla kaam;", "doosra kaam —", "teesra kaam."]
    assert not any("; " in p or ": " in p for p in parts)


def test_a_colon_only_breaks_when_a_space_follows():
    """12:30 and https: are not beats. Splitting there would cut a number or a
    link in half and say it wrong."""
    assert tts.clauses("Meeting 12:30 baje hai.") == ["Meeting 12:30 baje hai."]
    assert tts.clauses("Dekho https://ella.ai par.") == ["Dekho https://ella.ai par."]
    assert tts.clauses("Suno: sab theek hai.") == ["Suno:", "sab theek hai."]
    # A dot inside a word is not a sentence end either: she used to say
    # "Dekho https://ella." and then "ai par." with a pause in the middle.
    assert tts.clauses("Pi 3.14 hai.") == ["Pi 3.14 hai."]
    assert tts.clauses("Dekho https://ella.ai/file.txt par.") == ["Dekho https://ella.ai/file.txt par."]


def test_the_hud_breaks_at_the_same_marks():
    """web/src/voice.ts splits her reply itself, so it must break at every mark.

    The full-width marks (\u061f \uff1f \uff01) and the CJK and Urdu full
    stops are normalised to ASCII before the split, so the class only needs the
    ASCII, Urdu and Devanagari marks. Checked against the server's own set.
    """
    from server import tts

    root = Path(__file__).resolve().parents[1]
    hud = (root / "web" / "src" / "voice.ts").read_text()

    assert r'replace(/[\u061f\uff1f]/g, "?")' in hud
    assert r'replace(/\uff01/g, "!")' in hud
    assert r'replace(/[\u3002\u06d4]/g, ".")' in hud
    assert "\u060c" in hud and "\u061b" in hud
    for cp in (0x061F, 0xFF1F, 0xFF01, 0x3002, 0x06D4):
        assert chr(cp) in tts.CLAUSE_BREAK, hex(cp)


def test_a_clause_sets_its_own_distance_from_the_microphone():
    """The panel's request carries text and style only, so every clause used to
    reach the provider with the same breath (zero) — the whole reply sat at one
    distance. A trailing thought and a soft feeling lean in; an excited line
    pulls back."""
    base = tts.Delivery(pace=1.0, pitch=0.0)
    plain = tts.clause_delivery("Aaj mausam accha hai.", 1, 4, base)
    trailing = tts.clause_delivery("Suno jaan…", 1, 4, base)
    caring = tts.clause_delivery("Aaj tum thak gaye ho.", 1, 4, base)
    excited = tts.clause_delivery("Bahut badhiya!", 1, 4, base)

    assert plain.breath < trailing.breath
    assert plain.breath < caring.breath
    assert excited.breath < plain.breath
    assert all(0.0 <= d.breath <= 1.0 for d in (plain, trailing, caring, excited))
    # A caller that asks for its own breath keeps it, and the clause adds to it.
    asked = tts.clause_delivery("Suno jaan…", 1, 4, tts.Delivery(pace=1.0, breath=0.4))
    assert asked.breath > trailing.breath


def test_the_breath_reaches_the_provider_settings():
    """A value that never leaves clause_delivery changes nothing; it has to move
    ElevenLabs' stability and softening, which is what the listener hears."""
    night = tts.preset("night")
    plain = tts._apply(night, tts.Delivery(pace=1.0, pitch=0.0, breath=0.0))
    close = tts._apply(night, tts.Delivery(pace=1.0, pitch=0.0, breath=0.6))
    assert close.stability < plain.stability
    assert close.softening > plain.softening


def test_two_clauses_of_one_reply_do_not_share_a_distance():
    """End to end through the splitter: a soft line and an excited one in the
    same reply are not delivered at the same stability."""
    base = tts.Delivery(pace=1.0, pitch=0.0)
    pieces = tts.clauses("Sun lo… tumne kar diya! Ab aaram karo.")
    deliveries = [tts.clause_delivery(p, i, len(pieces), base) for i, p in enumerate(pieces)]
    assert len({round(d.breath, 3) for d in deliveries}) > 1


def test_her_comfort_lines_are_read_as_caring():
    """The lines ELLA says most — "ghabrao mat", "main hoon na", "tension mat
    lo" — had no cue at all, so a condolence was delivered in the same flat
    voice as a status update. Each one is now a caring clause."""
    for line in ("Ghabrao mat, main hoon na.",
                 "Tension mat lo, sab theek ho jayega.",
                 "Koi baat nahi, main sambhal jaoge?"):
        assert tts.infer_emotion(line) == "caring", line
        d = tts.clause_delivery(line, 0, 2, tts.Delivery(pace=1.0, pitch=0.0))
        assert d.emotion == "caring" and d.breath > 0.0, line


def test_a_plain_line_still_infers_no_feeling():
    """The new cues must not turn everything soft: an ordinary sentence keeps
    its neutral read."""
    for line in ("Mausam aaj theek hai.", "File save ho gayi.", "Do baj gaye."):
        assert tts.infer_emotion(line) == "", line


def test_the_hud_keeps_a_long_reply_whole():
    """The HUD split her reply itself and kept only the first twelve clauses, so
    a long answer stopped being spoken part-way with no sign of it. The budget is
    on characters now and matches the server's, so both voices stop in the same
    place."""
    root = Path(__file__).resolve().parents[1]
    hud = (root / "web" / "src" / "voice.ts").read_text()
    assert tts.STREAM_CHARS == 1600
    assert "const SPEAK_CHARS = 1600;" in hud
    assert "slice(0, 12)" not in hud
    start = hud.index("function clauses(")
    body = hud[start:hud.index("\n}", start)]
    assert "SPEAK_CHARS" in body and "kept.length && used + c.length > SPEAK_CHARS" in body


def test_a_long_answer_still_reaches_its_last_clause():
    """Fifteen short clauses fit the budget, so the end of a long answer is not
    silently dropped the way a twelve-clause cap dropped it."""
    text = " ".join(f"Jumla {i} yahan hai." for i in range(15))
    kept, cut = tts.stream_clauses(text)
    assert len(kept) == 15 and cut is False
    assert kept[-1] == "Jumla 14 yahan hai."
    # Beyond the budget it reports the cut instead of ending quietly.
    long_text = " ".join("Yeh ek lamba jumla hai jo kaafi lamba chalega." for _ in range(60))
    kept_long, cut_long = tts.stream_clauses(long_text)
    assert cut_long is True
    assert sum(len(p) for p in kept_long) <= tts.STREAM_CHARS
    assert kept_long  # the first clause always speaks


def test_the_streamed_voice_leaves_the_same_gap_as_the_buffered_one():
    """Two paths speak one reply: the ElevenLabs stream and the buffered chain.
    The buffered path already waited `pauseAfter` between clauses; the stream
    scheduled each frame 40 ms after the last, so the same answer read from a
    buffer breathed at its full stops and ran together when streamed."""
    root = Path(__file__).resolve().parents[1]
    src = (root / "js" / "voice.js").read_text()
    stream = src.split("async function streamEleven(", 1)[1].split("async function speak(", 1)[0]
    assert "let prevClause = '';" in stream
    assert "const gap = msg.clause ? (prevClause ? pauseAfter(prevClause, msg.clause || '', emotion) : 0) : pendingGap;" in stream
    # Real ElevenLabs frames carry alignment, not clause text; finishing a
    # clause's character span queues its pause for the next frame.
    assert "pendingGap = pauseAfter(spans[clauseIdx].text, spans[clauseIdx + 1].text, emotion);" in stream
    assert "nextStart + gap / 1000" in stream
    # The buffered path keeps its own gap, from the same function.
    assert "const base = pauseAfter(shaped.text, shapedClauses[i + 1].text, emotion);" in src
    # The gap is computed from the clause text the server puts on every frame.
    server = (root / "server" / "tts.py").read_text()
    assert '"clause": piece' in server


def test_her_loving_and_glad_lines_reach_the_voice():
    """"Pyар" and "miss" are four letters, so the scorer gave them one point
    against a threshold of two: "Main tumse pyar karti hoon" and "Tumhe bahut
    miss kar rahi thi" were read in her neutral voice. The phrase, not the bare
    word, is what carries the feeling."""
    want = {
        "Main tumse pyar karti hoon.": "seductive",
        "Main tumhe bahut miss kar rahi thi, aur tum?": "seductive",
        "Tumhare bina din nahi katta.": "seductive",
        "Main bahut khush hoon aaj.": "happy",
        "Tumne mujhe dhoka diya.": "sad",
    }
    for line, feeling in want.items():
        assert tts.infer_emotion(line) == feeling, line
    # And the plain sentences stay plain.
    for line in ("Mausam aaj theek hai.", "Do baj gaye.", "File save ho gayi."):
        assert tts.infer_emotion(line) == "", line


def test_the_new_cues_reach_both_providers():
    """A feeling that only changes the pitch is half a feeling: it has to reach
    ElevenLabs' stability/style and MiniMax's emotion field."""
    d = tts.clause_delivery("Main tumse pyar karti hoon.", 0, 2, tts.Delivery(pace=1.0, pitch=0.0))
    assert d.emotion == "seductive" and d.breath > 0.0
    night = tts.preset("night", d)
    assert tts.minimax_emotion(night, "speech-2.8") == tts.EMOTION_MAP["seductive"]["minimax"]
    assert night.stability < tts.preset("night").stability


def test_a_lead_in_rises_into_what_it_announces():
    """"Teen cheezein:" was shaped like a plain statement, so the announcement
    and the list after it sat on one note. A colon now lifts a little — over a
    statement, well under a question — and is held longer than a comma."""
    base = tts.Delivery(pace=1.0, pitch=0.0)
    lead = tts.clause_delivery("Teen cheezein:", 0, 4, base)
    stated = tts.clause_delivery("Teen cheezein hain.", 0, 4, base)
    asked = tts.clause_delivery("Teen cheezein?", 0, 4, base)
    assert stated.pitch < lead.pitch < asked.pitch
    assert 0.6 <= lead.pace <= 1.4

    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    hud = (root / "web" / "src" / "voice.ts").read_text()
    assert "if (/[:：][\"'”’)\\]" in panel and "CLAUSE_PITCH.lead" in panel
    assert "else if (/[:：—–]$/.test(s)) ms = 240;" in panel
    assert "const COLON_END = /[:：—–]$/;" in hud
    assert "COLON_END.test(s)) ms = 240;" in hud
    assert "COLON_END.test(said) ? 0.4" in hud


def test_the_streamed_path_sets_each_clause_loudness():
    """The buffered path calls setClauseLevel per clause; the stream only ever
    connected frames to the shared node, so a quiet trailing thought played as
    loud as an excited line. The stream now sets the level at each frame's own
    start time, from the same clauseGain the buffered path uses."""
    root = Path(__file__).resolve().parents[1]
    src = (root / "js" / "voice.js").read_text()
    stream = src.split("async function streamEleven(", 1)[1].split("async function speak(", 1)[0]
    assert "level.gain.setValueAtTime(" in stream
    assert "level.gain.setValueAtTime(emotionGain(emotion) * clauseGain(frameClause, clauseIdx, clauseIdx === spans.length - 1), at);" in stream
    # The buffered path keeps using the same helper.
    assert "setClauseLevel(shaped.emotion || overall, clauseGain(shaped.text, i, i === shapedClauses.length - 1));" in src


def test_the_browser_fallback_speaks_at_each_clauses_own_volume():
    """When no provider key answers, the panel speaks through the browser, and
    that path set `u.volume = 1` for every clause — a trailing whisper came out
    as loud as an excited line. It takes the clause gain and its feeling now,
    the same pair the audio paths use."""
    root = Path(__file__).resolve().parents[1]
    src = (root / "js" / "voice.js").read_text()
    body = src.split("function browserSpeak(", 1)[1].split("function ", 1)[0]
    assert "u.volume = 1;" not in body
    assert "u.volume = clamp((shaped.gain || 1) * emotionGain(shaped.emotion || ''), 0.35, 1);" in body
    # Rate and pitch shaping are untouched.
    assert "u.rate = clamp(shaped.pace, 0.6, 1.5);" in body
    # The pitch ratio itself is pinned by tests/test_browser_pitch_ratio.py.
    assert "u.pitch = clamp(" in body


def test_the_three_layers_bend_the_pace_the_same_way():
    """The server, the panel and the HUD each shape a clause before it speaks.
    The panel quickened only an exclamation, so its questions and lead-ins ran at
    a different pace than the other two. All three now bend on the same marks."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    hud = (root / "web" / "src" / "voice.ts").read_text()
    server = tts.clause_delivery("Kya tum sun rahi ho?", 0, 3, tts.Delivery(pace=1.0))
    asked = tts.clause_delivery("Kya tum sun rahi ho?", 0, 3, tts.Delivery(pace=1.0))
    flat = tts.clause_delivery("Tum sun rahi ho.", 0, 3, tts.Delivery(pace=1.0))
    assert asked.pace >= flat.pace  # the server leans a question forward

    assert "const bend = !human ? 1 : 1 + ((exclaim ? 1.05 : question ? 1.03 : lead ? 0.98 : 1) - 1) * arc;" in panel
    assert "const question = /[?？؟]" in panel and "const lead = /[:：]" in panel
    # The HUD's rate curve carries the same three marks.
    assert "question ? 1.03 : exclaim ? 1.05" in hud
    # And the server's own factors are unchanged.
    assert tts.clause_delivery("Ho gaya!", 0, 2, tts.Delivery(pace=1.0)).pace > \
        tts.clause_delivery("Ho gaya.", 0, 2, tts.Delivery(pace=1.0)).pace
    assert server.pace > 0


def test_a_run_of_marks_belongs_to_its_clause():
    """Only the first mark of "Suno..." ended a clause; each further dot became a
    one-character clause of its own, was sent to the provider and spoken as a
    separate meaningless chunk with an extra pause. The whole run stays with the
    clause now."""
    marks = tts.CLAUSE_SPLIT + " \t"
    for text, want in (
        ("Suno... main hoon na.", ["Suno...", "main hoon na."]),
        ("Ruko!! Suno.", ["Ruko!!", "Suno."]),
        ("Kya?? Sach.", ["Kya??", "Sach."]),
        ("Tum theek ho?!", ["Tum theek ho?!"]),
    ):
        got = tts.clauses(text)
        assert got == want, text
        assert not any(p.strip(marks) == "" for p in got), text
    # The step-44 rules still hold around it.
    assert tts.clauses("Teen cheezein: pehla kaam; doosra.") == ["Teen cheezein:", "pehla kaam;", "doosra."]
    assert tts.clauses("Meeting 12:30 baje hai.") == ["Meeting 12:30 baje hai."]


def test_money_is_said_as_words():
    """An engine reads "₹" and a trailing "$" as nothing or as a stray symbol, so
    "₹500 bache hain" lost its unit and "5$" lost the sense of the number. The
    amount stays, the symbol becomes the word."""
    assert tts.speakable("₹500 bache hain") == "500 rupees bache hain"
    assert tts.speakable("₹1,20,000 ka nuksan") == "120000 rupees ka nuksan"
    assert tts.speakable("₹ 250") == "250 rupees"
    assert tts.speakable("cost 5$ hai") == "cost 5 dollars hai"
    assert tts.speakable("$5 do") == "5 dollars do"
    assert tts.speakable("€30") == "30 euros"
    # Nothing else moved: a plain sentence and the percent rule are unchanged.
    assert tts.speakable("90% kaam ho gaya") == "90 percent kaam ho gaya"
    assert tts.speakable("Chai & biscuit") == "Chai and biscuit"


def test_a_written_rupee_abbreviation_is_said_as_a_word():
    """"Rs 500", "Rs.500" and "INR 250" reached the engine as an abbreviation,
    which it spells out or drops; a person says the amount. A name that merely
    starts with those letters is left alone."""
    assert tts.speakable("Rs 500 de do") == "500 rupees de do"
    assert tts.speakable("Rs.500 bacha") == "500 rupees bacha"
    assert tts.speakable("INR 250") == "250 rupees"
    assert tts.speakable("rs 99") == "99 rupees"
    assert tts.speakable("Roshan 500") == "Roshan 500"
    assert tts.speakable("₹500") == "500 rupees"


def test_the_panel_splits_a_spoken_list_like_the_server_and_hud():
    """The panel's own splitter took only . ! ? … as sentence ends, so on its
    buffered and browser paths "Teen cheezein: pehla; doosra — teesra" stayed one
    long breath while the server and the HUD split it. It now breaks at the same
    marks, keeps 12:30 whole, and the comma merge cannot re-join a list."""
    root = Path(__file__).resolve().parents[1]
    src = (root / "js" / "voice.js").read_text()
    body = src.split("function splitSentences(", 1)[1].split("function ", 1)[0]
    assert "const safe = clean.replace(/(\\w):(?=[\\w/])/g, '$1\\u2236')" in body
    assert "s.split(/(?<=[;；—–:])\\s+/)" in body
    assert r'replace(/\u2236/g, ":").replace(/\u2024/g, ".")' in body
    # The merge keeps its 60-character rule but skips a beat on either side.
    assert "const beat = /[;；—–:：]" in body and "if (buf && !beat &&" in body


def test_the_phone_applies_the_same_feeling_gain_as_the_panel():
    """The panel made a seductive line 28% quieter and the HUD applied no feeling
    gain at all, so her most intimate line was quiet on the desktop and full
    level on the phone. The table and its use now match."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    hud = (root / "web" / "src" / "voice.ts").read_text()
    table = "seductive: 0.72, caring: 0.82, apologetic: 0.8, warm: 1,"
    assert table in panel and table in hud
    body = hud.split("function contour(", 1)[1].split("\n}", 1)[0]
    assert "const feelingGain = EMOTION_GAIN[feeling] ?? 1;" in body
    assert "const gain = clauseGain(said, index, last) * feelingGain;" in body
    assert "emotion: feeling," in body


def test_the_pace_jitter_no_longer_misses_the_cache():
    """The panel jitters pace by up to 3% per line so she is never mechanically
    identical, and the key hashed pace to three decimals, so almost every repeat
    of a familiar line was a miss and was re-synthesised (latency and cost). The
    pace is bucketed now; a deliberate difference still makes a new recording."""
    key = tts._cache_key
    plain = key("eleven", "main hoon na", "warm", tts.Delivery(pace=1.0, pitch=0.0))
    for jittered in (0.97, 0.98, 1.02, 1.03):
        assert key("eleven", "main hoon na", "warm",
                   tts.Delivery(pace=jittered, pitch=0.0)) == plain, jittered
    # Different recordings stay different.
    assert key("eleven", "main hoon na", "warm", tts.Delivery(pace=0.9, pitch=0.0)) != plain
    assert key("eleven", "main hoon na", "warm", tts.Delivery(pitch=0.9)) != plain
    assert key("eleven", "main hoon na", "warm", tts.Delivery(breath=0.5)) != plain
    assert key("eleven", "main hoon na", "warm", tts.Delivery(emotion="sad")) != plain


def test_she_hears_a_tired_user_in_every_phrasing():
    """"thak gaye" was the only form she knew, so "aaj tum thak lag rahe ho" —
    the way a tired person is usually described — came out in her neutral voice
    on a clause that deserves the caring read."""
    for line in ("aaj tum thak lag rahe ho.", "Tum thak rahe ho kya?", "Aaj tum thak lage."):
        d = tts.clause_delivery(line, 1, 3, tts.Delivery(pace=1.0, pitch=0.0))
        assert d.emotion == "caring", line
        assert d.breath > 0.1, line
    plain = tts.clause_delivery("Mausam theek hai.", 1, 3, tts.Delivery(pace=1.0, pitch=0.0))
    assert plain.emotion == ""


def test_her_own_sample_lines_carry_their_feeling():
    """The two lines the panel offers as "hear a mood" previews were read in her
    flat voice outside the preview: "intezaar" and the tea-and-sit-down line
    were not cues, so the very sentences that demo a feeling had none."""
    assert tts.infer_emotion("Aa jao, raat ho gayi hai… main tumhara intezaar kar rahi hoon.") == "seductive"
    assert tts.infer_emotion("Chai bana li hai, baith jao — batao kya chal raha hai?") == "caring"
    assert tts.infer_emotion("Mausam theek hai.") == ""


def test_a_negated_feeling_is_not_said_with_that_feeling():
    """A feeling word with a negation beside it means its absence, but the scorer
    only counted words: "aaj bahut khushi nahi hai" was delivered as a happy
    line and "mujhe pyar nahi chahiye" in her close, low voice."""
    assert tts.infer_emotion("Aaj bahut khushi nahi hai.") == ""
    assert tts.infer_emotion("Mujhe pyar nahi chahiye.") == ""
    assert tts.infer_emotion("Main tumse pyar nahi karti.") == ""
    # The other clause's "mat" is not this clause's negation.
    assert tts.infer_emotion("Aaj mat jao, main khush hoon.") == "happy"
    assert tts.infer_emotion("Chinta mat karo, main khush hoon.") == "happy"
    # A plain line is still read the way it was.
    assert tts.infer_emotion("Main bahut khush hoon.") == "happy"
    assert tts.infer_emotion("Tumse bahut pyar karti hoon.") == "seductive"


def test_the_panel_and_the_hud_drop_a_negated_cue_too():
    """Both other scorers keep their own copy of the rule; a negation the server
    honours but they ignore makes the same reply sound different on each path."""
    for path, call in (("js/voice.js", "negated(s, w)"),
                       ("web/src/voice.ts", "negated(s, w)")):
        src = (Path(__file__).resolve().parents[1] / path).read_text()
        assert "const NEGATIONS" in src, f"{path} has no negation list"
        assert "function negated(" in src, f"{path} has no negated() rule"
        assert call in src, f"{path} scores a cue without asking if it is negated"


def test_a_tired_user_and_a_frustrated_one_are_heard():
    """The two things a tired or irritated user says most had no cues at all, so
    "main thak gaya hoon" and "bahut gussa aa raha hai" came back at her full
    pace and brightness — the two moments a human voice would soften."""
    assert tts.infer_emotion("Main thak gaya hoon.") == "tired"
    assert tts.infer_emotion("Neend aa rahi hai mujhe.") == "tired"
    assert tts.infer_emotion("Aaj bahut gussa aa raha hai.") == "annoyed"
    assert tts.infer_emotion("Tum mujhe irritate kar rahe ho.") == "annoyed"
    # A feeling she is told not to have is still not hers to lend.
    assert tts.infer_emotion("Mujhe gussa mat karo.") == ""
    assert tts.infer_emotion("Sab theek hai.") == ""


def test_the_new_feelings_reach_every_voice_path():
    """A name with no profile is a feeling she cannot speak in: the server, the
    panel and the HUD each keep their own shaping table."""
    root = Path(__file__).resolve().parents[1]
    for name, minimax in (("tired", "sad"), ("annoyed", "angry")):
        assert tts.EMOTION_MAP[name]["minimax"] == minimax
        assert name in tts.SOFT_EMOTIONS or name in tts.PUSHED_EMOTIONS
        assert name in tts.GEMINI_DIRECTIONS
    assert "tired" in tts.SOFT_EMOTIONS and "annoyed" in tts.PUSHED_EMOTIONS
    panel = (root / "js" / "voice.js").read_text()
    hud = (root / "web" / "src" / "voice.ts").read_text()
    for name in ("tired", "annoyed"):
        assert f"    {name}: {{" in panel, f"the panel has no {name} profile"
        assert f"  {name}:" in hud, f"the HUD has no {name} gain"


def test_a_tired_question_lifts_less_than_a_glad_one():
    """The question lift was a flat 1.2 semitones for every feeling, so a tired
    or sad question rose like an excited one and the feeling was carried by the
    words alone."""
    plain = tts.clause_delivery("Kya karun?", 0, 2).pitch
    tired = tts.clause_delivery("Kya karun?", 0, 2, tts.Delivery(emotion="tired")).pitch
    glad = tts.clause_delivery("Kya karun?", 0, 2, tts.Delivery(emotion="excited")).pitch
    assert tired < plain < glad
    # A statement has no question lift to scale, and the feeling's own height is
    # applied where the provider is built (EMOTION_STEP), not in this contour.
    quiet = tts.clause_delivery("Sab theek hai.", 0, 2, tts.Delivery(emotion="tired")).pitch
    bright = tts.clause_delivery("Sab theek hai.", 0, 2, tts.Delivery(emotion="excited")).pitch
    assert quiet == bright


def test_the_panel_and_the_hud_scale_the_question_lift_too():
    """A rule only the server knows makes the same reply bend differently on the
    panel and on the phone."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    hud = (root / "web" / "src" / "voice.ts").read_text()
    assert "function askScale(" in panel and "askScale(emo)" in panel
    assert "function askLift(" in hud and "askLift(feeling)" in hud
    soft_panel = panel.split("const SOFT_FEELINGS")[1].split(";")[0]
    soft_hud = hud.split("const SOFT_FEELINGS")[1].split(";")[0]
    pushed_panel = panel.split("const PUSHED_FEELINGS")[1].split(";")[0]
    pushed_hud = hud.split("const PUSHED_FEELINGS")[1].split(";")[0]
    for name in tts.SOFT_EMOTIONS:
        assert f"'{name}'" in soft_panel and f'"{name}"' in soft_hud, name
    for name in tts.PUSHED_EMOTIONS - {"angry"}:
        assert f"'{name}'" in pushed_panel and f'"{name}"' in pushed_hud, name


def test_a_short_cue_inside_a_longer_word_is_not_heard():
    """"file" inside "profile" and "log" inside "login" made a sentence about an
    account a focused, clipped line. A short cue now has to be its own word."""
    assert tts.infer_emotion("Aapka profile aur login dono theek hai.") == ""
    assert tts.infer_emotion("Login kar lo, phir batao.") == ""
    # The word itself, or its plural, still counts.
    assert tts.infer_emotion("Mujhe code me error aa raha hai, file check karo.") == "focused"
    assert tts.infer_emotion("Deploy ho gaya, test pass hua.") == "focused"


def test_the_spellings_people_actually_type_are_heard():
    """The cue lists held one spelling each, so "naraz" beside "gussa", "afsos"
    beside "afsoos" and "jaldi batao" beside "jaldi" all came back neutral."""
    assert tts.infer_emotion("Tumne mujhe naraz kar diya.") == "annoyed"
    assert tts.infer_emotion("Bahut bura hua, mujhe afsos hai.") == "sad"
    assert tts.infer_emotion("Chalo, jaldi batao.") == "urgent"
    assert tts.infer_emotion("Main tumhe miss karti hoon.") == "seductive"
    assert tts.infer_emotion("Mujhe tumhari yaad aa rahi hai.") == "seductive"
    # The negation rule reaches the new phrases too.
    assert tts.infer_emotion("Mujhe naraz mat karo.") == ""
    assert tts.infer_emotion("Sab theek hai.") == ""


def test_the_panel_and_the_hud_use_the_same_word_rule():
    """Only the server requiring a whole word leaves the panel and the phone
    hearing "profile" as "file" and sending that feeling to the server."""
    root = Path(__file__).resolve().parents[1]
    for path in ("js/voice.js", "web/src/voice.ts"):
        src = (root / path).read_text()
        assert "function hits(" in src, f"{path} has no whole-word rule"
        assert "if (!hits(s, w)) continue;" in src, f"{path} still matches inside words"


def test_a_shell_command_is_not_said_with_a_stutter():
    """"&&" was replaced one ampersand at a time, so a command was read "build and
    and deploy". The acronym table now runs here as it does on the panel, so
    "npm" is said "N P M" — the word the test is about ("and") is unchanged."""
    assert "and and" not in tts.speakable("npm run build && deploy karo")
    assert tts.speakable("npm run build && deploy karo") == "N P M run build and deploy karo"
    assert tts.speakable("chai & biscuit") == "chai and biscuit"


def test_a_run_of_dots_is_one_pause():
    """A typed trail of dots became a string of dots to read or a long silence in
    place of a breath."""
    assert tts.speakable("Idhar aa... ... ... phir baat karte hain.") == "Idhar aa… phir baat karte hain."
    assert tts.speakable("Aa jao… main tumhara intezaar kar rahi hoon.") == "Aa jao… main tumhara intezaar kar rahi hoon."
    # A decimal is not a pause.
    assert tts.speakable("Decimal 1.5 hai.") == "Decimal 1.5 hai."


def test_the_panel_cleans_the_same_two_things():
    """The panel speaks its own text before asking for audio; a rule only the
    server knows leaves the desktop saying "and and"."""
    src = (Path(__file__).resolve().parents[1] / "js" / "voice.js").read_text()
    assert "s.replace(/&&/g, ' and ')" in src
    assert r"(?:\.{2,}|…)" in src


def test_a_name_is_not_cut_in_two_at_a_title():
    """Every full stop split a sentence, so "Mr. Khan" became two clauses — the
    title spoken alone and a pause in the middle of a name."""
    assert tts.clauses("Boss, ye kaam Mr. Khan ne kiya, e.g. report me likha hai.") == [
        "Boss, ye kaam Mr. Khan ne kiya, e.g. report me likha hai."]
    assert tts.clauses("Version 4.2 chalu hai, Dr. sahab ne bola.") == [
        "Version 4.2 chalu hai, Dr. sahab ne bola."]
    assert tts.clauses("A. Khan ne kaha ki ho gaya.") == ["A. Khan ne kaha ki ho gaya."]
    # A real sentence end still splits, and a decimal is still not one.
    assert tts.clauses("Sab theek hai. Kal milte hain.") == ["Sab theek hai.", "Kal milte hain."]
    assert tts.clauses("Price 1.500 hai. Kal bataungi.") == ["Price 1.500 hai.", "Kal bataungi."]


def test_every_splitter_knows_a_title_from_a_sentence():
    """The panel and the HUD split the text themselves; a rule only the server
    knows still cuts the name in two on the other two paths."""
    root = Path(__file__).resolve().parents[1]
    for path in ("js/voice.js", "web/src/voice.ts"):
        src = (root / path).read_text()
        assert "Mr|Mrs|Ms|Dr|Er|Prof" in src, f"{path} does not know a title"
        assert "u2024" in src, f"{path} has no mask for a title's dot"


def test_a_doubled_percent_is_said_once():
    """The number rule took one "%" per match, so a doubled sign left the second
    one behind and she said "100 percent percent-sign"."""
    assert tts.speakable("Main 100%% sure hoon.") == "Main 100 percent sure hoon."
    assert tts.speakable("5%%% aur zyada.") == "5 percent aur zyada."
    assert tts.speakable("50% off hai.") == "50 percent off hai."
    assert tts.speakable("Growth 50.5% raha.") == "Growth 50.5 percent raha."
    panel = (Path(__file__).resolve().parents[1] / "js" / "voice.js").read_text()
    assert ".replace(/%+/g, '%')" in panel


# --- Google AI Studio key as the main brain ---------------------------------

def _google_brain(monkeypatch, key: str = "g-studio") -> None:
    from server import providers
    for env in ("GEMINI_API_KEY", "GOOGLE_AI_STUDIO_KEY", "ELLA_LLM_PROVIDER",
                "ELLA_LLM_CHAIN", "ELLA_LLM_URL", "ELLA_CUSTOM_LLM_URL"):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setenv("GOOGLE_AI_STUDIO_KEY", key)


def test_a_google_ai_studio_key_is_the_same_brain(monkeypatch):
    """The owner's key is exported as GOOGLE_AI_STUDIO_KEY, which the registry
    only knew as GEMINI_API_KEY — so her brain looked keyless while the key sat
    right there in the environment."""
    from server import keys, providers
    _google_brain(monkeypatch)
    p = providers.BY_ID["google"]
    assert "GOOGLE_AI_STUDIO_KEY" in p.key_envs()
    assert p.key() == "g-studio"
    assert p.configured() is True
    slot = keys.slot("GOOGLE_AI_STUDIO_KEY")
    assert slot["provider"] == "google" and slot["alias"] is True
    names = {s["name"] for s in keys.catalog()["slots"]}
    assert "GOOGLE_AI_STUDIO_KEY" in names and "ELLA_LLM_PROVIDER" in names


def test_the_models_of_a_google_ai_studio_key_are_listed(monkeypatch):
    """The model list looked the key up under GEMINI_API_KEY only, so an alias
    key answered "paste the key" even though it was saved."""
    from server import keymodels, providers
    _google_brain(monkeypatch)
    keymodels._CACHE.clear()
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["key"] = request.headers.get("x-goog-api-key", "")
        return httpx.Response(200, json={"models": [
            {"name": "models/gemini-3.5-flash", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-3-pro", "supportedGenerationMethods": ["generateContent"]},
        ]})

    async def run_it():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await keymodels.models_for("GOOGLE_AI_STUDIO_KEY", c)

    out = asyncio.run(run_it())
    assert seen["key"] == "g-studio"
    assert out["ok"] and [m["id"] for m in out["models"]][0] == "gemini-3.5-flash", "free ones first"
    assert out["key_envs"] == ["GEMINI_API_KEY", "GOOGLE_AI_STUDIO_KEY"]
    assert providers.BY_ID["google"].key() == "g-studio"


def test_a_chosen_brain_leads_and_the_others_stay_as_fallback(monkeypatch):
    """Forcing one provider used to drop every other brain, so a Google quota
    error left her silent instead of failing over."""
    from server import providers
    _google_brain(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("ELLA_LLM_PROVIDER", "google")
    chain = providers.chain()
    assert chain[0].id == "google"
    assert [p.id for p in chain[1:]] == ["openai"], "the others stay behind it"
    assert providers.main_id() == "google"
    g = next(p for p in providers.catalog() if p["id"] == "google")
    assert g["main"] is True and "GOOGLE_AI_STUDIO_KEY" in g["aliases"]


def test_the_panel_offers_every_model_and_a_main_brain_tap():
    """The panel showed only free chips and three paid ids in a sentence, so
    the owner could not see — or pick — the rest of what the key reaches."""
    src = Path("js/keys.js").read_text()
    assert "out.models || []" in src, "every model is a chip, not just the free ones"
    assert "MAKE MAIN BRAIN" in src and "ELLA_LLM_PROVIDER" in src
    assert ".slice(0, 3)" not in src, "the paid half is no longer hidden in a sentence"


def _js_function(src: str, name: str) -> str:
    """The source of one `function name(...) {...}` block, braces matched."""
    start = src.index(f"function {name}(")
    i, depth = src.index("{", start), 0
    while i < len(src):
        depth += {"{": 1, "}": -1}.get(src[i], 0)
        i += 1
        if depth == 0:
            return src[start:i]
    raise AssertionError(f"unbalanced braces in {name}")


def test_a_google_ai_studio_endpoint_is_called_at_its_openai_route():
    """The panel asked https://generativelanguage.googleapis.com/chat/completions,
    which Google answers 404 — so a good AI Studio key read as "cannot reach it".
    Google serves the OpenAI shape only under /v1beta/openai, and gpt-4o-mini is
    not one of its models."""
    import json
    import subprocess
    src = Path("js/brain.js").read_text()
    parts = [_js_function(src, n) for n in ("isGoogleAI", "cloudBase", "cloudModel")]
    script = ("const GOOGLE_MODEL = 'gemini-flash-lite-latest';\n" + "\n".join(parts) + """
const g = 'https://generativelanguage.googleapis.com';
console.log(JSON.stringify({
  bare: cloudBase(g),
  v1beta: cloudBase(g + '/v1beta'),
  already: cloudBase(g + '/v1beta/openai/'),
  openrouter: cloudBase('https://openrouter.ai'),
  openai: cloudBase('https://api.openai.com/v1'),
  wrongModel: cloudModel(g, 'gpt-4o-mini'),
  geminiModel: cloudModel(g, 'gemini-3.5-flash'),
  empty: cloudModel(g, ''),
  notGoogle: cloudModel('https://api.openai.com/v1', ''),
}));""")
    out = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
    assert out["bare"] == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert out["v1beta"] == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert out["already"] == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert out["openrouter"] == "https://openrouter.ai/api/v1"
    assert out["openai"] == "https://api.openai.com/v1"
    assert out["wrongModel"] == "gemini-flash-lite-latest"
    assert out["geminiModel"] == "gemini-3.5-flash"
    assert out["empty"] == "gemini-flash-lite-latest"
    assert out["notGoogle"] == "gpt-4o-mini"
    assert "model: cloudModel(url, model)" in src, "the chat body uses the resolved model"


def test_elevenlabs_reads_the_key_under_the_vault_name(monkeypatch):
    """The Vault keeps the key as ELEVEN_LABS_KEY, while the server only looked
    at ELLA_ELEVEN_KEY — so her best voice read as unconfigured."""
    from server import tts
    for name in tts.ELEVEN_KEY_ENVS:
        monkeypatch.delenv(name, raising=False)
    assert tts.eleven_key() == "" and tts.providers()[0] == ("elevenlabs", False)
    monkeypatch.setenv("ELEVEN_LABS_KEY", "el-test")
    assert tts.eleven_key() == "el-test"
    assert tts.providers()[0] == ("elevenlabs", True), "ElevenLabs still leads the chain"
    monkeypatch.setenv("ELLA_ELEVEN_KEY", "own-key")
    assert tts.eleven_key() == "own-key", "her own variable still wins"


def test_the_panel_borrows_the_server_elevenlabs_voice_by_default():
    """The panel's untouched default is the browser voice, which ignored the key
    the server holds, so she sounded robotic until a key was pasted by hand."""
    src = Path("js/voice.js").read_text()
    assert "const chain = [lead];" in src
    assert "cfg.provider === 'browser' && api.providerReady('server')" in src


def test_a_refused_voice_says_the_vendors_own_reason():
    """A failed synthesis used to say only "elevenlabs: HTTPStatusError", which
    hides the one line the owner can act on: the plan's characters are used up."""
    import httpx
    from server import tts
    refused = httpx.Response(401, json={"detail": {
        "code": "quota_exceeded", "message": "You have 3 credits remaining."}})
    assert "3 credits remaining" in tts._vendor_why(refused)
    assert tts._vendor_why(httpx.Response(500, text="<html>boom</html>")) == ""
    src = Path("server/tts.py").read_text()
    assert "' '.join(str(exc).split())" in src, "the chain keeps the reason on one line"


# ── her voice: the Google AI Studio key, a spare ElevenLabs key, and picking
#    a voice by the sound it has instead of by id ──────────────────────────

def _clear_voice_env(monkeypatch) -> None:
    for name in ("ELLA_ELEVEN_KEY", "ELEVEN_LABS_KEY", "ELEVENLABS_API_KEY", "ELEVEN_LAB_API_KEY",
                 "ELLA_ELEVEN_KEY_2", "ELLA_ELEVEN_KEY_3", "ELLA_ELEVEN_VOICE",
                 "ELLA_GEMINI_KEY", "GEMINI_API_KEY", "GOOGLE_AI_STUDIO_KEY", "GOOGLE_API_KEY",
                 "ELLA_GEMINI_VOICE", "ELLA_TTS_CHAIN"):
        monkeypatch.delenv(name, raising=False)


def test_google_ai_studio_key_is_also_her_gemini_voice(monkeypatch):
    """The key saved as the brain's Google AI Studio key was invisible to the
    voice chain, so Gemini TTS reported "no key" while the brain worked."""
    _clear_voice_env(monkeypatch)
    monkeypatch.setenv("GOOGLE_AI_STUDIO_KEY", fake_key())
    assert tts.google_key() == fake_key()
    assert dict(tts.providers())["gemini"] is True


def test_a_spare_eleven_key_speaks_when_the_first_is_out_of_characters(monkeypatch):
    """A spent free plan answers 402 quota_exceeded; the next key keeps her in
    her own voice instead of dropping to the browser voice for the month."""
    _clear_voice_env(monkeypatch)
    monkeypatch.setenv("ELLA_ELEVEN_KEY", "first-key")
    monkeypatch.setenv("ELLA_ELEVEN_KEY_2", "second-key")
    assert tts.eleven_keys() == ["first-key", "second-key"]
    assert tts.eleven_key() == "first-key"

    class Spent:
        def __init__(self):
            self.keys = []

        async def post(self, url, **kwargs):
            key = kwargs["headers"]["xi-api-key"]
            self.keys.append(key)
            if key != "first-key":
                return _Reply()
            reply = _Reply(b"", {"detail": {"code": "quota_exceeded"}})
            reply.status_code = 402

            def refuse():
                raise httpx.HTTPStatusError(
                    "402 quota", request=httpx.Request("POST", url),
                    response=httpx.Response(402, json={"detail": {"code": "quota_exceeded"}}))
            reply.raise_for_status = refuse
            return reply

    spent = Spent()
    tts._BLOCKED_VOICE.clear()
    tts._KEY_AT[0] = 0
    try:
        run(tts._elevenlabs(spent, "raat ho gayi", tts.preset("night"), tts.Context()))
        assert spent.keys[0] == "first-key" and spent.keys[-1] == "second-key"
        assert tts._KEY_AT[0] == 1
        spent.keys.clear()
        run(tts._elevenlabs(spent, "aur", tts.preset("night"), tts.Context()))
        assert spent.keys[0] == "second-key", "a spent key must not be tried on every clause"
    finally:
        tts._BLOCKED_VOICE.clear()
        tts._KEY_AT[0] = 0


def test_voice_choices_offer_voices_by_name_and_mark_the_one_in_use(monkeypatch):
    _clear_voice_env(monkeypatch)
    monkeypatch.setenv("ELLA_GEMINI_VOICE", "Aoede")
    choices = tts.voice_choices()
    assert choices["first"] == choices["chain"][0]
    gemini = next(p for p in choices["providers"] if p["id"] == "gemini")
    assert gemini["env"] == "ELLA_GEMINI_VOICE" and gemini["current"] == "Aoede"
    names = [v["name"] for v in gemini["voices"]]
    assert len(names) >= 30 and any(n.startswith("Kore") for n in names)
    eleven = next(p for p in choices["providers"] if p["id"] == "elevenlabs")
    assert any(v["id"] == tts.DEFAULT_ELEVEN_VOICE for v in eleven["voices"])


def test_a_chosen_voice_is_saved_and_can_be_made_to_speak_first(monkeypatch, tmp_path):
    _clear_voice_env(monkeypatch)
    monkeypatch.setenv("ELLA_GEMINI_VOICE", "")
    monkeypatch.setenv("ELLA_TTS_CHAIN", "")
    monkeypatch.setattr(keys, "PATH", tmp_path / "keys.json")
    assert tts.pick_voice("gemini", "Kore") == {"name": "ELLA_GEMINI_VOICE", "value": "Kore"}
    with pytest.raises(ValueError):
        tts.pick_voice("telepathy", "Kore")
    with pytest.raises(ValueError):
        tts.pick_voice("gemini", "not a voice id")

    from fastapi.testclient import TestClient
    from server import security
    from server.app import app
    monkeypatch.setattr(security, "MODE", "off")
    with TestClient(app) as client:
        r = client.post("/api/tts/voice", json={"provider": "gemini", "voice": "Kore", "first": True})
        assert r.status_code == 200
        body = r.json()
        assert body["slot"]["name"] == "ELLA_GEMINI_VOICE" and body["slot"]["set"]
        assert body["order"][0] == "gemini" and body["chain"]["name"] == "ELLA_TTS_CHAIN"
        assert client.get("/api/tts/voices").json()["first"] == "gemini"
    assert keys.value("ELLA_GEMINI_VOICE") == "Kore"


def test_a_clipped_feeling_does_not_climb():
    """"Clipped but not raised" is the annoyed preset's own direction, but
    `annoyed` rode the pushed path: "Tumne aisa kyun kiya?" lifted 1.45 semitones
    like a delighted question, and an irritated remark was pushed back from the
    microphone with the excited lines."""
    plain = tts.clause_delivery("Tumne aisa kyun kiya?", 0, 2).pitch
    annoyed = tts.clause_delivery("Tumne aisa kyun kiya?", 0, 2,
                                  tts.Delivery(emotion="annoyed")).pitch
    tired = tts.clause_delivery("Tumne aisa kyun kiya?", 0, 2,
                                tts.Delivery(emotion="tired")).pitch
    glad = tts.clause_delivery("Tumne aisa kyun kiya?", 0, 2,
                               tts.Delivery(emotion="excited")).pitch
    assert annoyed < tired < plain < glad
    # A clipped exclamation stays close to the listener instead of pulling back.
    annoyed_bang = tts.clause_delivery("Bas ab!", 1, 2, tts.Delivery(emotion="annoyed")).breath
    glad_bang = tts.clause_delivery("Bas ab!", 1, 2, tts.Delivery(emotion="excited")).breath
    assert annoyed_bang > glad_bang


def test_a_clipped_closing_line_does_not_sigh():
    """The last clause settles 0.8 semitones, which turns an irritated sign-off
    into a hurt one; a clipped feeling stays level."""
    annoyed = tts.clause_delivery("Sab theek hai.", 1, 2,
                                  tts.Delivery(emotion="annoyed")).pitch
    plain = tts.clause_delivery("Sab theek hai.", 1, 2).pitch
    assert annoyed > plain
    # Away from the closing line nothing settles, and the feeling's own height is
    # the provider's business (EMOTION_STEP), not this contour's.
    annoyed_mid = tts.clause_delivery("Sab theek hai.", 0, 2,
                                      tts.Delivery(emotion="annoyed")).pitch
    plain_mid = tts.clause_delivery("Sab theek hai.", 0, 2).pitch
    assert annoyed_mid == plain_mid


def test_the_panel_and_the_hud_clip_the_lift_too():
    """A rule only the server knows makes the same irritated line climb on the
    panel and on the phone."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    hud = (root / "web" / "src" / "voice.ts").read_text()
    assert "CLIPPED_EMOTIONS" in Path(tts.__file__).read_text()
    for src in (panel, hud):
        assert "CLIPPED_FEELINGS" in src
        clipped = src.split("const CLIPPED_FEELINGS")[1].split(";")[0]
        assert "'annoyed'" in clipped or '"annoyed"' in clipped
    assert panel.split("function askScale(")[1].split("}")[0].count("CLIPPED_FEELINGS") == 1
    assert hud.split("function askLift(")[1].split("}")[0].count("CLIPPED_FEELINGS") == 1


def test_the_three_sad_lists_agree():
    """The HUD's own sad list missed the cues "o" and "laga", so "o asaan nahi
    tha" and "aisa laga" played at full pace on the phone while the same line
    slowed down on the server and the desktop."""
    assert tts.infer_emotion("O, aisa laga aaj.") == "sad"
    root = Path(__file__).resolve().parents[1]
    for cue in ("udaas", "afsos", "dukh", "dil dukha", "o", "laga"):
        assert cue in tts.EMOTION_CUES["sad"]
    for name, path in (("hud", "web/src/voice.ts"), ("panel", "js/voice.js")):
        src = (root / path).read_text()
        assert "EMOTION_WORDS" in src
        body = src.split("sad: [", 1)[1].split("]", 1)[0]
        items = re.findall(r"['\"]([^'\"]+)['\"]", body)
        for cue in ("o", "laga", "udaas", "afsos", "dukh", "dil dukha"):
            assert cue in items, f"{name} missing {cue}"


def test_a_closing_question_keeps_its_pace_everywhere():
    """A reply that ends in "Samajh rahe ho?" was slowed 4% by the panel while the
    server and the HUD let the question win over the last-clause settle, so the
    same sentence ran at two paces depending on which path spoke it."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    hud = (root / "web" / "src" / "voice.ts").read_text()
    server = (root / "server" / "tts.py").read_text()
    decay = panel.split("const decay =")[1].split(";")[0]
    assert "!question" in decay and "!lead" in decay
    # The other two already order the marks ahead of the settle; keep them there.
    assert "1.03 if question else 1.05 if exclaim else 0.98 if lead else 0.9 if last" in server
    assert "question ? 1.03 : exclaim ? 1.05 : COLON_END.test(said) ? 0.98 : last ? 0.9 : 1" in hud
    # A closing statement still softens on the panel, by the server's tenth.
    assert "1 + (0.9 - 1) * arc" in decay


def test_the_phone_hears_each_feelings_height():
    """The HUD had each feeling's loudness and cue words but not its baseline
    pitch, so a tired line on the phone sat at the same height as a neutral one
    while the panel lowered it. The phone's map must equal the panel's."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    hud = (root / "web" / "src" / "voice.ts").read_text()
    pb = panel[panel.index("const EMOTIONS"):]
    pb = pb[:pb.index("\n  };")]
    panel_pitch = {}
    for chunk in pb.split("\n    },"):
        name = re.search(r"(\w+):\s*\{", chunk)
        pitch = re.search(r"pitch:\s*(-?[0-9.]+)", chunk)
        if name and pitch:
            panel_pitch[name.group(1)] = float(pitch.group(1))
    hb = hud[hud.index("const EMOTION_PITCH"):]
    hb = hb[:hb.index("};")]
    hud_pitch = {name: float(v) for name, v in re.findall(r"(\w+):\s*(-?[0-9.]+)", hb)}
    assert len(panel_pitch) == 12 and hud_pitch == panel_pitch, (panel_pitch, hud_pitch)
    # And the phone applies it, in the audio path and the browser fallback.
    assert "EMOTION_PITCH[feeling]" in hud
    assert "Math.pow(2, (c.delivery.pitch ?? 0) / 12)" in hud


def test_the_server_voice_hears_a_feelings_height():
    """_apply() rounded a clause's pitch to whole semitones, so the panel's own
    height (-0.11 for tired) became 0 and the feeling never reached MiniMax.
    The provider now gets one whole semitone in the feeling's direction."""
    warm = tts.preset("warm")
    tired = tts.preset("warm", tts.Delivery(emotion="tired"))
    glad = tts.preset("warm", tts.Delivery(emotion="excited"))
    assert tired.pitch == warm.pitch - 1
    assert glad.pitch == warm.pitch + 1
    # A feeling that is flat by character is not moved.
    assert tts.preset("warm", tts.Delivery(emotion="annoyed")).pitch == warm.pitch
    assert tts.preset("warm", tts.Delivery(emotion="urgent")).pitch == warm.pitch
    # A caller that shaped the pitch itself is not lowered a second time.
    shaped = tts.preset("warm", tts.Delivery(emotion="tired", pitch=-2.0))
    assert shaped.pitch == warm.pitch - 2
    # The step is what the MiniMax body carries, and it stays a whole number.
    assert isinstance(tired.pitch, int)
    assert set(tts.EMOTION_STEP.values()) <= {-1, 1}


def test_a_feeling_sets_how_long_she_breathes():
    """Every gap between clauses was the punctuation's length alone, so a tired
    line and an excited one took the same breath between sentences. Both client
    paths now scale the gap by the feeling."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    hud = (root / "web" / "src" / "voice.ts").read_text()

    def table(src, name):
        rest = src.split(name, 1)[1]
        body = rest[rest.index("{"):].split("};", 1)[0]
        return {k: float(v) for k, v in re.findall(r"(\w+):\s*([0-9.]+)", body)}

    panel_table = table(panel, "PAUSE_FEELING")
    hud_table = table(hud, "FEELING_PAUSE")
    assert len(panel_table) == 12 and panel_table == hud_table
    assert panel_table["tired"] > 1 > panel_table["excited"]
    assert panel_table["sad"] > panel_table["playful"]
    # The gap is scaled, not replaced, and both paths apply it.
    assert "ms *= PAUSE_FEELING[detectEmotion(clause) || overall || ''] || 1;" in panel
    assert "FEELING_PAUSE[feeling] ?? 1" in hud
    # The clamp was raised so a held sad gap is not cut back to a comma's length.
    assert "return clamp(Math.round(ms), 40, 420);" in panel


def test_the_panel_sends_one_pace_on_every_elevenlabs_call():
    """The panel's streaming socket sent voice_settings.speed and its normal
    request did not, so the same key said the same line at two speeds — and the
    character's own pace (night 0.92) was lost on the normal path."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    # It sits in the non-tag branch of the one shared builder, where v2 models
    # accept it; v3/v4 ignore speed. Both paths call that builder, so the
    # socket and the request cannot disagree again.
    helper = panel.split("function elevenSettings(shaped, cfg) {", 1)[1].split("\n  }", 1)[0]
    assert "out.speed = clamp(shaped.pace, 0.7, 1.2)" in helper
    assert "const settingsBody = elevenSettings(shaped, cfg);" in panel
    assert "voice_settings: elevenSettings(shaped, cfg)" in panel


def test_the_phone_picks_the_same_fallback_voice_as_the_panel():
    """The phone's browser voice looked for a female name only under an exact
    language, so a phone whose only female voice is en-IN picked the default
    while the panel picked the warm one. They now share one name list and one
    language-family rule."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    hud = (root / "web" / "src" / "voice.ts").read_text()

    def names(src):
        found = re.search(r"/([^/\n]*female[^/\n]*)/i", src)
        assert found, "female voice list not found"
        return {w.strip() for w in found.group(1).split("|") if w.strip()}

    assert names(hud) == names(panel)
    # Language family, not exact match, plus a remembered pick first.
    assert "function pickBrowserVoice(want: string, chosen?: string)" in hud
    assert 'startsWith(family)' in hud
    assert "if (chosen)" in hud
    # And the fallback actually uses it.
    assert "pickBrowserVoice(s.lang)" in hud


def test_amounts_and_units_are_spoken_not_spelled():
    """An amount grouped the Indian way went to the engine with its commas, which
    a voice takes as pauses ("one, zero zero, zero zero zero"), and a unit written
    against the number ("4GB") is spelled out letter by letter by some engines."""
    assert tts.speakable("₹2,50,000 bache hain") == "250000 rupees bache hain"
    assert tts.speakable("1,00,000 rupees") == "100000 rupees"
    assert tts.speakable("hello, 1,000 log") == "hello, 1000 log"
    assert tts.speakable("1,000,000 log") == "1000000 log"
    # A comma that is not grouping keeps its pause.
    assert tts.speakable("12,30 baje") == "12,30 baje"
    assert tts.speakable("theek hai, 500") == "theek hai, 500"
    # Units get the space they need, and a number that is not a unit is untouched.
    assert tts.speakable("3km chalna") == "3 km chalna"
    assert tts.speakable("4GB file") == "4 GB file"
    assert tts.speakable("250ml doodh") == "250 ml doodh"
    assert tts.speakable("2.5 GB") == "2.5 GB"
    assert tts.speakable("90F") == "90F"
    # The panel carries the same two rules.
    panel = (Path(__file__).resolve().parents[1] / "js" / "voice.js").read_text()
    assert "1,00,000" in panel and "\\d{1,2}(?:,\\d{2})*,\\d{3}" in panel
    assert "km|cm|mm|kg|mg|ml|GB|MB|KB|TB" in panel


def test_dates_times_and_ranges_are_said_like_a_person():
    """A date written 15/12/2026 was three numbers and two slashes, a clock with
    a dot was "twelve point three zero", and "2-3 din" was a dash."""
    assert tts.speakable("15/12/2026 ko milte hain") == "15 December 2026 ko milte hain"
    assert tts.speakable("2026-12-15 ko") == "15 December 2026 ko"
    assert tts.speakable("12.30 baje milte hain") == "12:30 baje milte hain"
    assert tts.speakable("2-3 din mein") == "2 se 3 din mein"
    assert tts.speakable("Suno!!") == "Suno!"
    assert tts.speakable("kya hua???") == "kya hua?"
    # Nothing that is not one of those is touched.
    assert tts.speakable("1.5 din") == "1.5 din"
    assert tts.speakable("30/13/2026 ko") == "30/13/2026 ko"  # not a month
    assert tts.speakable("12:30 baje") == "12:30 baje"
    # The panel carries the same rules.
    panel = (Path(__file__).resolve().parents[1] / "js" / "voice.js").read_text()
    assert "15 December 2026" not in panel
    assert "baje|bje|am|pm" in panel
    assert "'$1 se $2'" in panel


def test_a_range_and_a_sum_are_said_as_words():
    """A two-digit range was read as a dash, and "5*3 = 15" as an asterisk and an
    equals sign. Both are now words; a phone number and an ISO date are not."""
    assert tts.speakable("50-60 log aaye") == "50 se 60 log aaye"
    assert tts.speakable("2-3 din mein") == "2 se 3 din mein"
    assert tts.speakable("5*3 = 15") == "5 times 3 equals 15"
    assert tts.speakable("3x4 hota hai") == "3 times 4 hota hai"
    assert tts.speakable("15-20% discount") == "15 se 20 percent discount"
    # Not a range: a phone number, a negative number, an ISO date.
    assert tts.speakable("9820-123456 par call") == "9820-123456 par call"
    assert tts.speakable("-5 degree") == "-5 degree"
    assert tts.speakable("2026-12-15 ko") == "15 December 2026 ko"
    # The panel carries the arithmetic and the wider range.
    panel = (Path(__file__).resolve().parents[1] / "js" / "voice.js").read_text()
    assert "'$1 se $2'" in panel and "' times '" in panel and "' equals '" in panel


def test_a_fed_up_line_is_not_voiced_cheerful():
    """"sab kuch bas bas ho gaya" scored 2 for annoyed and 2 for excited ("ho
    gaya"), and the tie went to excited because its cues are read first, so a fed
    up line came out cheerful. A longer, more specific cue now outranks a generic
    fragment, and the whole phrase is a cue."""
    assert tts.infer_emotion("Yaar, aaj sab kuch bas bas ho gaya hai…") == "annoyed"
    assert tts.infer_emotion("Ab bas, chhodo") == "annoyed"
    assert tts.infer_emotion("Hadd ho gayi yaar.") == "annoyed"
    # A plain completion is still glad, and the other feelings are unmoved.
    assert tts.infer_emotion("Ho gaya!") == "excited"
    assert tts.infer_emotion("Main thak gaya hoon.") == "tired"
    assert tts.infer_emotion("Main bahut khush hoon.") == "happy"
    # A longer cue really does score more than a short one.
    assert (1 + len("bas bas ho gaya") // 6) > (1 + len("ho gaya") // 6)


def test_a_one_word_apology_is_still_an_apology():
    """"Sorry!" scored 1, under the two-point floor, so a one-word apology was
    said at ordinary pitch, and "maaf kar do" was not a cue at all."""
    assert tts.infer_emotion("Sorry! fir se try karo") == "apologetic"
    assert tts.infer_emotion("Sorry") == "apologetic"
    assert tts.infer_emotion("maaf kar do pls") == "apologetic"
    assert tts.infer_emotion("sorry yaar, ho gaya galti") == "apologetic"
    # A word that only looks like a cue stays quiet.
    assert tts.infer_emotion("file khol do") != "apologetic"
    assert tts.infer_emotion("Main theek hoon.") == ""
    # The floor still holds for every other feeling.
    assert tts.infer_emotion("love") == ""
    assert tts.infer_emotion("Ho gaya!") == "excited"
    # The panel and the HUD carry the same apology cues.
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    hud = (root / "web" / "src" / "voice.ts").read_text()
    for cue in ("maaf kar do", "maaf karna", "sorry yaar"):
        assert f"'{cue}'" in panel and f'"{cue}"' in hud


def test_each_character_keeps_its_own_similarity():
    """The panel sent similarity_boost 0.82 for all four characters while the
    server sent each one's own (night 0.82, warm 0.80, studio 0.85, playful
    0.78), so the panel's voices were more alike than the server's."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    chars = panel.split("const CHARACTERS = {", 1)[1].split("\n  };", 1)[0]
    panel_sim = {name: float(v) for name, v in
                 re.findall(r"(\w+): \{[^}]*similarity: ([0-9.]+)", chars)}
    server_sim = {name: p.similarity for name, p in tts.PRESETS.items()}
    assert panel_sim and panel_sim == server_sim, (panel_sim, server_sim)
    # One builder now feeds both request bodies, so it cannot be hardcoded in
    # one path and forgotten in the other.
    assert panel.count("similarity_boost: cfg.similarity ?? 0.82,") == 1
    assert "voice_settings: elevenSettings(shaped, cfg)" in panel
    assert "similarity_boost: 0.82," not in panel


def test_the_panel_builds_stability_the_way_the_server_does():
    """The panel sent the feeling's absolute stability and ignored the character
    and the breathiness, so its night was not as close-mic and its studio not as
    steady as the server's: the server's base is the character's, lowered by
    breath and moved by the feeling (0.05..0.95)."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    chars = panel.split("const CHARACTERS = {", 1)[1].split("\n  };", 1)[0]
    panel_stability = {name: float(v) for name, v in
                       re.findall(r"(\w+): \{[^}]*stability: ([0-9.]+)", chars)}
    server_stability = {name: p.stability for name, p in tts.PRESETS.items()}
    assert panel_stability == server_stability, (panel_stability, server_stability)
    table = panel.split("const FEELING_STABILITY = {", 1)[1].split("};", 1)[0]
    panel_delta = {k: float(v) for k, v in re.findall(r"(\w+): (-?[0-9.]+)", table)}
    server_delta = {k: v["stability"] for k, v in tts.EMOTION_MAP.items() if "stability" in v}
    assert panel_delta == server_delta
    # The three terms and the provider's own bounds.
    assert "- shaped.breath * 0.12 + (FEELING_STABILITY[shaped.emotion] ?? 0), 0.05, 0.95)" in panel
    assert "(cfg.stability ?? 0.45)" in panel


def test_the_panel_acts_her_the_way_the_server_does():
    """The panel's expression knob was the feeling's style times intensity alone,
    so warm came out at 0.22 where the server sends 0.57 and her panel voice was
    barely acted. The server's rule is character x 0.6 + intensity x 0.4 +
    the feeling's nudge, inside 0..1."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    chars = panel.split("const CHARACTERS = {", 1)[1].split("\n  };", 1)[0]
    panel_style = {name: float(v) for name, v in
                   re.findall(r"(\w+): \{[^}]*style: ([0-9.]+)", chars)}
    server_style = {name: p.style for name, p in tts.PRESETS.items()}
    assert panel_style == server_style, (panel_style, server_style)
    table = panel.split("const FEELING_STYLE = {", 1)[1].split("};", 1)[0]
    panel_delta = {k: float(v) for k, v in re.findall(r"(\w+): (-?[0-9.]+)", table)}
    server_delta = {k: v["style"] for k, v in tts.EMOTION_MAP.items() if "style" in v}
    assert panel_delta == server_delta
    body = panel.split("out.style =", 1)[1].split(";", 1)[0]
    assert "* 0.6" in body and "* 0.4" in body and "FEELING_STYLE[shaped.emotion]" in body


def test_the_panel_sends_minimax_a_whole_semitone():
    """MiniMax's voice_setting.pitch is whole semitones (-12..12). The panel
    sends the same number as the server's `_apply`: the clause's own swing
    rounded half-to-even, the character's height on top, and the feeling's
    whole-semitone step when the clause carries no swing at all."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    body = panel.split("if (provider === 'minimax') {", 1)[1]
    pitch = body.split("pitch:", 1)[1].split("\n", 1)[0]
    assert "miniPitch" in pitch
    calc = body.split("const swing =", 1)[1].split("const body =", 1)[0]
    assert "* 6" not in calc and "* 3" not in calc
    assert "clamp(" in calc and "-12, 12" in calc
    assert "const swing = shaped.pitch - (cfg.pitch || 0) * 0.5 - (shaped.profile.pitch || 0);" in body
    assert "FEELING_STEP[feeling]" in body
    # The server's own numbers are a whole semitone, so the two paths agree.
    d = tts.clause_delivery("Tum kaise ho?", 0, 1)
    assert tts.preset("warm", d).pitch == round(d.pitch) or abs(tts.preset("warm", d).pitch) == 1


def test_every_character_is_close_mic_on_the_panel_too():
    """voice_modify is MiniMax's close-mic knob. The panel sent it only above
    breath 0.55, so warm (0.45), studio (0.22) and playful (0.30) went out with
    no close-mic while the server sent it for every character (softening 0.35 /
    0.10 / 0.22). It also ignored the character's own closeness and read the
    feeling's breath instead of the clause's, so the same line was close to the
    ear on the server path and flat one step further away on the panel's."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    chars = panel.split("const CHARACTERS = {", 1)[1].split("\n  };", 1)[0]
    panel_soft = {name: float(v) for name, v in
                  re.findall(r"(\w+): \{[^}]*softening: ([0-9.]+)", chars)}
    server_soft = {name: p.softening for name, p in tts.PRESETS.items()}
    assert panel_soft and panel_soft == server_soft, (panel_soft, server_soft)
    # The server's rule, both halves of it, and no breath gate.
    block = panel.split("// voice_modify is the close-mic knob", 1)[1].split("\n", 6)
    code = "\n".join(block)
    assert "* 0.5" in code and "breath * 0.7" in code and "(1 - intensity) * 0.3" in code
    assert "soft > 0.02" in code and "breath > 0.55" not in code
    assert "shaped.breath" in code and "shaped.intensity" in code
    # The same numbers as the server's `_apply`, character by character.
    for name, p in tts.PRESETS.items():
        heard = tts._apply(p, tts.Delivery(pace=1.0, pitch=0.0, breath=0.45, intensity=0.62))
        panel_value = (p.softening * 0.5 + (0.45 * 0.7 + (1 - 0.62) * 0.3) * 0.5)
        assert round(heard.softening, 6) == round(min(1.0, panel_value), 6), name
        # Every character is close-mic'd, even a level plain line.
        plain = p.softening * 0.5 + (0.0 * 0.7 + (1 - 0.4) * 0.3) * 0.5
        assert plain > 0.02, name


def test_the_panel_paces_cartesia_the_way_the_server_does():
    """Cartesia takes speed and volume under generation_config. The panel sent
    `speed` at the top level, where it is ignored, and no volume at all, so a
    line whose pace and loudness were shaped came out at one fixed speed and
    level while the server path paced it. Same field shape as `_cartesia`."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    body = panel.split("if (provider === 'cartesia') {", 1)[1].split("const url", 1)[0]
    assert "generation_config: {" in body
    assert "speed: clamp(shaped.pace, 0.7, 1.2)" in body
    assert "volume: 1.0" in body
    # No bare top-level speed, and the old wide clamp is gone.
    assert "\n        speed:" not in body and "0.6, 1.5" not in body
    # The server half of the same contract, so the two cannot drift apart. The body
    # moved into `cartesia_body()` when the feeling's steering was added, so the
    # contract is read there.
    src = (root / "server" / "tts.py").read_text()
    server = src.split("def cartesia_body(", 1)[1].split("async def", 1)[0]
    assert '"speed": clamp(p.speed, 0.7, 1.2)' in server
    assert '"volume": p.volume}' in server
    assert 0.7 <= tts.PRESETS["night"].speed <= 1.2
    assert 0.7 <= tts.PRESETS["playful"].speed <= 1.2


def test_the_streamed_voice_is_acted_like_the_buffered_one():
    """The panel has two ElevenLabs paths: a request and a socket. The request
    path was fixed to send the character's stability moved by the feeling and a
    style built from character, intensity and feeling; the socket still sent the
    old style (feeling × intensity × 2 — warm came out 0.22 where the server
    sends 0.57) and a stability that ignored the character and the feeling, so
    the same reply was acted differently depending on which path spoke it."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    # One builder, used by both paths.
    assert panel.count("function elevenSettings(shaped, cfg)") == 1
    buffered = panel.split("const settingsBody = elevenSettings(shaped, cfg);", 1)[1]
    assert "voice_settings: settingsBody" in buffered[:400]
    socket = panel.split("async function streamEleven(", 1)[1].split("async function", 1)[0]
    assert "voice_settings: elevenSettings(shaped, cfg)" in socket
    # The old socket-only numbers are gone.
    assert "eleven.style * cfg.intensity * 2" not in panel
    assert "profile.eleven.stability - shaped.breath * 0.12" not in panel
    # The builder carries the server's rule.
    body = panel.split("function elevenSettings(shaped, cfg) {", 1)[1].split("\n  }", 1)[0]
    assert "(cfg.stability ?? 0.45)" in body
    assert "FEELING_STABILITY[shaped.emotion] ?? 0)" in body
    assert "(cfg.style ?? 0.45) * 0.6 + cfg.intensity * 0.4" in body
    assert "FEELING_STYLE[shaped.emotion] ?? 0), 0, 1)" in body
    assert "speed = clamp(shaped.pace, 0.7, 1.2)" in body


def test_a_bare_sorry_is_an_apology_on_every_path():
    """`SELF_SUFFICIENT` lets the server say "Sorry!" as an apology on one hit;
    the panel and the phone required two, so the same line was read flat there
    while the server said it as one. All three now share the floor."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    hud = (root / "web" / "src" / "voice.ts").read_text()
    for name, src in (("panel", panel), ("hud", hud)):
        assert "SELF_SUFFICIENT" in src, name
        body = src.split("function detectEmotion", 1)[1].split("\n}", 1)[0]
        assert "SELF_SUFFICIENT.has(best)" in body, name
        assert "bestScore >= 2 ||" in body, name
    assert tts.SELF_SUFFICIENT == {"apologetic"}
    # The server's own behaviour, which the two other paths now match.
    assert tts.infer_emotion("Sorry!") == "apologetic"
    assert tts.infer_emotion("Sorry yaar") == "apologetic"
    # One ordinary cue still needs the two-point floor: no feeling on a word.
    assert tts.infer_emotion("mujhe dekh kar") == ""


def test_the_three_paths_weigh_a_cue_the_same():
    """The server weighs a cue by its length (1..4) and counts every time it is
    said, so a repeated cue insists; the panel and the phone counted each cue
    once at 1 or 2, so "sab kuch bas bas ho gaya" and other repeated or long
    cues stayed under the two-point floor there while the server heard them.
    All three now use the same weight."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    hud = (root / "web" / "src" / "voice.ts").read_text()
    for name, src in (("panel", panel), ("hud", hud)):
        assert "function cueWeight(" in src, name
        assert "cue.length <= 5 ? 1 : Math.min(4, 1 + Math.floor(cue.length / 6))" in src, name
        assert "Math.max(1, said)" in src, name
        assert "cueWeight(s, w)" in src, name
        assert "(w.length > 5 ? 2 : 1)" not in src, name
    # The server's own formula, and the numbers both sides must agree on.
    def server_weight(cue: str, said: int = 1) -> int:
        return (1 if len(cue) <= 5 else min(4, 1 + len(cue) // 6)) * max(1, said)

    def panel_weight(cue: str, said: int = 1) -> int:
        weight = 1 if len(cue) <= 5 else min(4, 1 + len(cue) // 6)
        return weight * max(1, said)

    for cue, said in [("bas", 2), ("sorry", 1), ("bas bas", 1), ("maaf kar do", 1)]:
        assert server_weight(cue, said) == panel_weight(cue, said), (cue, said)
    # A repeated short cue now reaches the floor on its own.
    assert server_weight("bas", 2) >= 2


def test_the_panel_says_money_as_words():
    """The server turns "₹500" and "Rs 500" into "500 rupees", but the panel's
    own cleanup had no money rule at all, so a locally spoken line dropped the
    unit (or had the engine read a stray symbol). Same words, same order."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    rules = [
        r"/₹\s*(\d[\d,]*(?:\.\d+)?)/g, '$1 rupees'",
        r"/€\s*(\d[\d,]*(?:\.\d+)?)/g, '$1 euros'",
        r"/\$\s*(\d[\d,]*(?:\.\d+)?)/g, '$1 dollars'",
        r"/(\d[\d,]*(?:\.\d+)?)\s*\$/g, '$1 dollars'",
        r"/\b(?:Rs\.?|INR)\s*(\d[\d,]*(?:\.\d+)?)/gi, '$1 rupees'",
    ]
    at = [panel.index(rule) for rule in rules]
    assert at == sorted(at), "the panel applies the money rules out of order"
    # The server's half, so the two cannot drift apart.
    assert tts.speakable("₹500 bache hain") == "500 rupees bache hain"
    assert tts.speakable("Rs 500 bache hain") == "500 rupees bache hain"
    assert tts.speakable("Rs.500") == "500 rupees"
    assert tts.speakable("INR 250") == "250 rupees"
    assert tts.speakable("that is 5$") == "that is 5 dollars"


def test_the_panel_moves_her_pitch_on_minimax():
    """The panel's clause contour used to be a fraction of a semitone (0.06 for a
    question), so the pitch sent to MiniMax and to the server was a rounding to
    zero: her tone never moved, while the phone lifts 1.2 semitones and the
    server's `Delivery.pitch` is read as semitones. The contour is semitones now
    and shape() bounds it at the server's -6..6."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    body = panel.split("voice_setting: {", 1)[1].split("},", 1)[0]
    assert "pitch: miniPitch," in body
    minimax = panel.split("if (provider === 'minimax') {", 1)[1]
    assert "const miniPitch = clamp((cfg.height || 0) + rounded" in minimax
    assert "FEELING_STEP[feeling]" in minimax
    shape = panel.split("function shape(", 1)[1].split("\n  }", 1)[0]
    assert "const pitch = clamp(" in shape and ", -6, 6)" in shape
    # A question lifts as far here as it does on the phone.
    assert "question: 1.2" in panel
    hud = (root / "web" / "src" / "voice.ts").read_text()
    hud_body = hud.split("function askLift(", 1)[1].split("\n}", 1)[0]
    assert "return 1.2;" in hud_body
    # The server's own delivery really is in semitones of that size.
    d = tts.clause_delivery("Tum theek ho?", 0, 1)
    assert 0.5 <= d.pitch <= 2.0


def test_no_path_promises_a_feeling_it_cannot_return():
    """The panel carried a question fallback — a question that is not clearly
    another feeling becomes playful — but the line right after it returned null
    unless the score cleared two, so the fallback could never run: a bare
    "Kya karun?" was neutral there. The server has no question rule either, so
    the branch is gone and the three paths now agree by construction."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    body = panel.split("function detectEmotion(", 1)[1].split("\n  }", 1)[0]
    assert "playful" not in body
    assert "?؟？" not in body
    # Both remaining paths return the same answer for a bare question.
    hud = (root / "web" / "src" / "voice.ts").read_text()
    hud_body = hud.split("function detectEmotion(", 1)[1].split("\n}", 1)[0]
    assert "playful" not in hud_body
    assert tts.infer_emotion("Kya karun?") == ""
    assert tts.infer_emotion("Tum theek ho?") == ""


def test_the_server_voice_gets_the_character_you_picked():
    """The second argument of the panel's /api/tts call is the server's preset
    name. The panel sent the *feeling* there ('seductive' for Night, 'focused'
    for Studio), and neither is a preset, so `preset()` fell through to
    DEFAULT_PRESET: picking Night or Studio was heard as Warm on the server path
    while the panel shaped that character's delivery. Warm and Playful only
    worked because their feelings happen to share their names."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    body = panel.split("if (provider === 'server') {", 1)[1].split("if (provider ===", 1)[0]
    assert "A.tts(shaped.text, cfg.character || 'night'" in body
    assert "shaped.emotion || cfg.emotion || 'night'" not in panel
    # Every character the panel offers is a real preset on the server, so the
    # fallback to DEFAULT_PRESET can no longer swallow a choice.
    chars = panel.split("const CHARACTERS = {", 1)[1].split("\n  };", 1)[0]
    keys = re.findall(r"^\s*(\w+): \{", chars, re.M)
    assert set(keys) == set(tts.PRESETS), (keys, list(tts.PRESETS))
    # And the feelings are not preset names — the reason this was silent.
    assert tts.preset("seductive") == tts.PRESETS[tts.DEFAULT_PRESET]
    assert tts.preset("night") == tts.PRESETS["night"]


def test_a_dotted_date_is_a_date():
    """This house writes dates with dots ("05.12.2026"). The server expanded
    d/m/yyyy and the ISO form but not that one, so the engine read it as three
    numbers — and the panel had the same hole. Both now expand it, while a plain
    decimal keeps its dot."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    assert r"/\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b/g" in panel
    assert tts.speakable("05.12.2026 ko milte hain") == "5 December 2026 ko milte hain"
    assert tts.speakable("15.12.2026") == "15 December 2026"
    # A real decimal is untouched, and so is an impossible month.
    assert tts.speakable("pi 3.14.1592") == "pi 3.14.1592"
    assert tts.speakable("99.99.2026") == "99.99.2026"


def test_the_panel_and_the_server_ask_for_the_same_voice_model():
    """Same key, same voice id, but the panel asked ElevenLabs for flash v2.5
    while the server asks for eleven_multilingual_v2: the same reply came back
    as two different voices, flat and quick on the panel and warmer (and better
    at Hinglish) through the server."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    assert "model: 'eleven_multilingual_v2' }" in panel
    assert "eleven_flash_v2_5" not in panel
    src = (root / "server" / "tts.py").read_text()
    assert '"ELLA_ELEVEN_MODEL", "eleven_multilingual_v2"' in src
    page = (root / "index.html").read_text()
    assert 'placeholder="eleven_multilingual_v2"' in page


def test_the_panel_and_the_server_pick_the_same_woman():
    """Same key, same provider — a different default voice id on each side meant
    two different women depending on which half spoke: Sarah on the panel and
    Rachel through the server, shimmer against nova, two Cartesia ids. Every
    panel default is now the server's own `ELLA_*_VOICE` fallback."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    server = (root / "server" / "tts.py").read_text()
    pairs = [
        ("elevenlabs", "21m00Tcm4TlvDq8ikWAM", 'DEFAULT_ELEVEN_VOICE = "21m00Tcm4TlvDq8ikWAM"'),
        ("openai", "nova", '"ELLA_OPENAI_VOICE", "nova"'),
        ("minimax", "English_Graceful_Lady", '"ELLA_MINIMAX_VOICE", "English_Graceful_Lady"'),
        ("gemini", "Kore", '"ELLA_GEMINI_VOICE", "Kore"'),
        ("cartesia", "694f9389-aac1-45b6-b726-9d9369183238",
         '"ELLA_CARTESIA_VOICE", "694f9389-aac1-45b6-b726-9d9369183238"'),
    ]
    for provider, voice, server_rule in pairs:
        assert f"voiceId: '{voice}'" in panel, provider
        assert server_rule in server, provider
    # The ids and names that used to differ are gone, and the request bodies
    # fall back to the same voice the table names — the OpenAI body still sent
    # 'shimmer' after the table said nova.
    for gone in ("EXAVITQu4vr4xnSDxMaL", "|| 'shimmer'", "f786b574-daa5-4673-aa0c-cbe3e8534c02"):
        assert gone not in panel, gone
    assert "voice: voiceId() || 'nova'" in panel


def test_the_panel_does_not_multiply_her_pitch_again():
    """js/voice.js carries pitch in semitones (CLAUSE_PITCH, -6..6) and the
    server reads `pitch` in the same unit, but js/api.js still multiplied by six
    from the old -1..1 ratio, so a question's 1.2-semitone lift went out as 6 —
    a fourth, clamped at the ceiling."""
    root = Path(__file__).resolve().parents[1]
    api = (root / "js" / "api.js").read_text()
    body = api.split("async function tts(", 1)[1].split("});", 1)[0]
    assert "Math.min(6, p.pitch)" in body
    assert "p.pitch * 6" not in api
    # The server's own bound, so the two cannot disagree: the delivery's pitch is
    # added to the preset's own (warm sits at 0) and clamped at 6.
    assert tts._apply(tts.preset("warm"), tts.Delivery(pitch=6.0)).pitch == 6
    assert tts._apply(tts.preset("warm"), tts.Delivery(pitch=1.2)).pitch == 1


def test_the_server_hears_the_clause_pace_once():
    """The server folds a delivery pace into the preset's own speed
    (`_apply`: speed = p.speed × pace), and each preset already carries the
    character's pace. The panel sent the whole product, so the character's pace
    was applied twice on the server voice: Night went out at 0.83 where the
    panel says 0.90, and Playful was quickened twice."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    body = panel.split("if (provider === 'server') {", 1)[1].split("if (provider ===", 1)[0]
    assert "const clausePace = clamp(shaped.pace / (cfg.pace || 1), 0.6, 1.4);" in body
    assert "pace: clausePace," in body
    assert "pace: shaped.pace," not in body
    # The panel really does multiply the character's pace into its own.
    shape = panel.split("function shape(", 1)[1].split("\n  }", 1)[0]
    assert "(cfg.pace || 1)" in shape
    # And the server's rule is the one the fix assumes: p.speed × pace.
    d = tts.Delivery(pace=0.9)
    night = tts._apply(tts.preset("night"), d)
    assert round(night.speed, 4) == round(tts.PRESETS["night"].speed * 0.9, 4)
    assert night.speed < 0.9   # the character's own pace is part of the preset


def test_every_feeling_has_its_loudness():
    """sad and happy had no row in EMOTION_GAIN, so those two lines played at full
    level while every other table (pitch, pause, stability, style) already gave a
    sad line its own quieter, lower treatment — a sad sentence came out as loud as
    a happy one."""
    root = Path(__file__).resolve().parents[1]
    sources = {
        "panel": (root / "js" / "voice.js").read_text(),
        "hud": (root / "web" / "src" / "voice.ts").read_text(),
    }
    tables = {}
    for name, src in sources.items():
        i = src.index("EMOTION_GAIN")
        block = src[i:src.index("}", i)]
        tables[name] = {k: float(v) for k, v in re.findall(r"(\w+): ([0-9.]+)", block)}
    assert tables["panel"] == tables["hud"], tables
    # Every feeling the server knows has a row here; `warm` is extra on purpose,
    # because it is also a character name the panel speaks in.
    assert set(tts.EMOTION_CUES) - set(tables["panel"]) == set()
    inner = tables["panel"]
    assert inner["sad"] < inner["happy"], "a sad line must not be as loud as a happy one"
    assert inner["sad"] < 1 <= inner["happy"]


def test_the_panel_drops_grouping_commas():
    """The server drops the commas that are grouping ("1,00,000", "1,000,000")
    and keeps an ambiguous "12,30". The panel mirrored the dates, ranges and
    money but not that rule, so a locally spoken amount reached the engine as
    digits with commas in the middle."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    assert "const grouped = " in panel
    assert r"/^\d{1,3}(?:,\d{3})+$/" in panel
    assert r"/^\d{1,2}(?:,\d{2})*,\d{3}$/" in panel
    # The server's own answers, which the panel now matches.
    assert tts.speakable("1,00,000 rupaye") == "100000 rupaye"
    assert tts.speakable("1,000,000") == "1000000"
    assert tts.speakable("12,30") == "12,30"


def test_a_degree_is_a_word():
    """Both engines read "25°C" as "25 C" — the unit rule spaced out km and kg
    but left the degree sign, which a voice either drops or spells as a letter.
    The panel and the server now both say "25 degrees celsius"."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    assert r"/(\d)\s*°\s*C\b/gi, '$1 degrees celsius'" in panel
    assert r"/(\d)\s*°\s*F\b/gi, '$1 degrees fahrenheit'" in panel
    assert tts.speakable("25°C bahar") == "25 degrees celsius bahar"
    assert tts.speakable("98.6°F") == "98.6 degrees fahrenheit"
    assert tts.speakable("36 °x") == "36 °x"   # a stray sign is not a unit


def test_a_recipe_amount_is_words():
    """A voice reads "1/2 cup chai" as "one slash two". Only the fractions a
    person writes in a recipe become words; "5/12" stays, because in this house
    that is a date (day/month) and not five twelfths."""
    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    assert "'1/2': 'half', '1/4': 'a quarter', '3/4': 'three quarters'" in panel
    assert tts.speakable("1/2 cup chai") == "half cup chai"
    assert tts.speakable("3/4 glass") == "three quarters glass"
    assert tts.speakable("2/3 hissa") == "two thirds hissa"
    # A date-shaped pair and a word with a slash keep their slash.
    assert tts.speakable("5/12 ko") == "5/12 ko"
    assert tts.speakable("and/or") == "and/or"
    # The map is the panel's map, so the two cannot drift apart.
    for key, word in tts._FRACTIONS.items():
        assert f"'{key}': '{word}'" in panel, key


def test_a_fed_up_line_does_not_sigh_away():
    """An irritated last line settles to a sigh if every closing clause gets -0.8.

    `clause_delivery` gives a clipped feeling settle 0.0, so "Bas bas ho gaya."
    ends firm. Both clients carried the flat -0.8: the panel's clausePitchOffset
    took no feeling at all, and the phone's contour and browser fallback applied
    the same drop to an annoyed line as to a sad one — read as hurt, not fed up.
    """
    from server import tts

    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    phone = (root / "web" / "src" / "voice.ts").read_text()

    assert tts.CLIPPED_EMOTIONS == {"annoyed", "angry"}
    assert "const CLIPPED_FEELINGS = new Set(['annoyed', 'angry']);" in panel
    assert 'const CLIPPED_FEELINGS = new Set(["annoyed", "angry"]);' in phone

    assert "function clausePitchOffset(text, index, isLast, emo)" in panel
    assert "return CLIPPED_FEELINGS.has(emo) ? 0 : CLAUSE_PITCH.stop;" in panel
    assert "clausePitchOffset(clause, index, isLast, emo)" in panel

    assert "const settle = CLIPPED_FEELINGS.has(feeling) ? 0 : -0.8;" in phone
    assert "closing ? settle : 0" in phone
    # The browser fallback now reads that settled mark from the delivery itself.
    assert "Math.pow(2, (c.delivery.pitch ?? 0) / 12)" in phone

    annoyed = tts.clause_delivery("Bas bas ho gaya.", 1, 2,
                                  tts.Delivery(emotion="annoyed"))
    warm = tts.clause_delivery("Bas bas ho gaya.", 1, 2,
                               tts.Delivery(emotion="warm"))
    assert annoyed.pitch - warm.pitch > 0.5
    # A sad closing line still settles, as it should.
    sad = tts.clause_delivery("Bas bas ho gaya.", 1, 2,
                              tts.Delivery(emotion="sad"))
    assert sad.pitch - warm.pitch < 0.1


def test_the_breath_moves_clause_by_clause_off_the_server():
    """Every clause of a panel or phone reply sat at one distance from the mic.

    `clause_delivery` leans the last clause in (×1.12 + 0.12), draws a trailing
    thought (0.30) and a soft feeling (0.20) close, pulls an excited, pushed or
    clipped one back (-0.20 / -0.05), and gives a short aside 0.10. The panel's
    shape() applied none of those marks and the phone carried only two of them,
    so a whole answer arrived at one distance from the listener. Both now carry
    the server's rule, and `angry` joins the pushed set the server already has.
    """
    from server import tts

    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    phone = (root / "web" / "src" / "voice.ts").read_text()

    assert "pullback" in panel
    for term in ("1.12", "0.30", "0.20", "0.10", "0.12"):
        assert term in panel and term in phone
    assert "(exclaim || PUSHED_FEELINGS.has(emo)) ? -0.20 : 0" in panel
    assert "(exclaim || PUSHED_FEELINGS.has(feeling)) ? 0.20 : 0)" in phone
    assert "'urgent', 'annoyed', 'angry']" in panel
    assert '"urgent", "annoyed", "angry"]' in phone
    assert tts.PUSHED_EMOTIONS == {"excited", "happy", "playful",
                                   "urgent", "annoyed", "angry"}

    base = tts.Delivery(breath=0.5, emotion="warm")
    last = tts.clause_delivery("Theek hai.", 2, 3, base)
    mid = tts.clause_delivery("Theek hai.", 1, 3, base)
    # The base breath now rides the arc (the panel's `* arc * (isLast ? 1.12 : 1)`
    # and the phone's same line), so the lean-in is that curve plus the closing
    # 0.12, not the arc-free 0.18 this guard was written against. Pin the curve
    # itself: exact parity with the other two layers is the stronger claim.
    assert last.breath == pytest.approx(0.5 * tts.clause_arc(2, 3) * 1.12 + 0.12 + 0.10, abs=1e-3)
    assert mid.breath == pytest.approx(0.5 * tts.clause_arc(1, 3) + 0.10, abs=1e-3)
    assert last.breath - mid.breath > 0.09

    sad = tts.clause_delivery("Theek hai.", 1, 3,
                              tts.Delivery(breath=0.5, emotion="sad"))
    excited = tts.clause_delivery("Theek hai!", 1, 3,
                                  tts.Delivery(breath=0.5, emotion="excited"))
    assert sad.breath - excited.breath > 0.3


def test_the_mark_is_bent_where_the_clause_is_spoken():
    """`/api/tts` speaks one clause and never runs `clause_delivery`.

    Only `synthesize_stream` shapes by place in the reply, so a mark folded into
    the pace or a drift in the pitch is bent by the client or by nothing — the
    send path must keep both. (An earlier change divided them out on the
    assumption the server re-applied them; it does not on this path.)
    """
    from server import tts

    root = Path(__file__).resolve().parents[1]
    app = (root / "server" / "app.py").read_text()
    panel = (root / "js" / "voice.js").read_text()
    phone = (root / "web" / "src" / "voice.ts").read_text()

    # The whole clause is spoken by one call; only the stream shapes by index.
    speak = app[app.index('@app.post("/api/tts")'):]
    speak = speak[:speak.index("@app.get")]
    assert "clause_delivery" not in speak
    assert "synthesize(" in speak or "synthesize_stream(" not in speak

    assert "markPace" not in panel
    assert "shaped.pace / (cfg.pace || 1)" in panel

    # The phone carries the mark and its arc itself.
    assert "const contour = question ? askLift(feeling)" in phone
    assert 'pace: clamp((1 + (rate - 1) * arc) * (short ? 0.97 : 1) * feelingPace\n      * (1 + wobble(clause, "pace") * 0.03), 0.6, 1.4)' in phone
    assert "pitch: clamp(mood.pitch * 0.5 + feelingPitch + contour * arc + clauseDrift(clause, index)\n      + (writtenTrailing ? 0.4 : 0), -6, 6)" in phone

    last = tts.clause_delivery("Theek hai.", 2, 3, tts.Delivery(pace=1.0))
    mid = tts.clause_delivery("Theek hai.", 1, 3, tts.Delivery(pace=1.0))
    assert last.pace < mid.pace
    q = tts.clause_delivery("Theek hai?", 1, 3, tts.Delivery(pace=1.0))
    assert q.pace > mid.pace


def test_two_identical_sentences_are_not_one_note():
    """A reply said every clause on the one pitch its marks gave it.

    `clause_drift` gives each clause a deterministic drift under a quarter tone
    (keyed on its text and index) so a person's pitch never holds one note; the
    panel and the phone had no such term, so "Haan. Theek hai. Aata hoon." was
    said flat. Both clients carry the same function, and because `/api/tts`
    never runs `clause_delivery`, each keeps the drift in the pitch it sends.
    """
    from server import tts

    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    phone = (root / "web" / "src" / "voice.ts").read_text()

    assert "function clauseDrift(text, index)" in panel
    assert "function clauseDrift(text: string, index: number)" in phone
    # The drift (and the mark's contour) stay in what is sent; only the two
    # fractions `_apply` adds again on the server side come back out.
    assert ("pitch: shaped.pitch - (cfg.pitch || 0) * 0.5 - "
            "(shaped.profile.pitch || 0),") in panel
    assert "contour * arc + clauseDrift(clause, index)" in phone
    assert "browserClause(parts[i], character, c, i)" in phone

    a = tts.clause_drift("Theek hai.", 0)
    b = tts.clause_drift("Theek hai.", 1)
    assert abs(a - b) > 0.05          # never the same note twice
    assert abs(a) < 0.25 and abs(b) < 0.25   # still under a quarter tone
    # Stable: the same clause always drifts the same way.
    assert tts.clause_drift("Theek hai.", 1) == b
    # A rising index does not mean a rising pitch.
    drifts = [tts.clause_drift(f"baat {i}", i) for i in range(6)]
    assert any(d > 0 for d in drifts) and any(d < 0 for d in drifts)


def test_the_arc_never_moves_the_feelings_own_height():
    """The arc scaled the panel's whole pitch sum, so a mood sat at two heights.

    `clause_arc` is documented to scale "the server's own shaping (the lift, the
    settle), never the client's pitch", and `clause_delivery` keeps `d.pitch`
    as it arrives. The panel multiplied `(base + contour)` by the arc, so a
    seductive 1.2 semitones became 1.02 on a closing line and 1.27 on the first
    — a thing you can hear when the same mood lands in two places.
    """
    from server import tts

    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()

    assert "const pitch = clamp(base + contour * arc + drift + (writtenTrailing ? 0.4 : 0), -6, 6);" in panel
    assert "clamp((base + contour) * arc" not in panel

    # The server leaves the feeling's height where it is, whatever the arc.
    base = tts.Delivery(pitch=1.2, emotion="seductive")
    first = tts.clause_delivery("Haan, suno.", 0, 3, base)
    last = tts.clause_delivery("Haan, suno.", 2, 3, base)
    assert abs((first.pitch - tts.clause_drift("Haan, suno.", 0)) - 1.2) < 0.05
    assert abs((last.pitch - tts.clause_drift("Haan, suno.", 2)) - (1.2 - 0.8 * 0.86)) < 0.1


def test_the_energy_curve_is_one_curve():
    """The phone's energy ran a private three-step curve.

    intensityArc() in the panel and clause_arc in the server are the same curve
    (0.94 → 1.06 at a third, down to 0.86); the phone held every middle clause at
    0.97 and gave an excited ending 0.99 where the server settles it like any
    other. The phone now carries that curve too, so a five-clause reply rises and
    falls the same way whichever half of her speaks.
    """
    from server import tts

    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    phone = (root / "web" / "src" / "voice.ts").read_text()

    body = ["const n = Math.max(1, total | 0);", "if (n === 1) return 0.98;",
            "const x = clamp(index / (n - 1), 0, 1);", "const peak = 0.3;",
            "if (x <= peak) return 0.94 + 0.12 * (x / peak);",
            "return 1.06 - 0.2 * ((x - peak) / (1 - peak));"]
    for src in (panel, phone):
        lines = [ln.strip() for ln in src.splitlines()]
        assert body == lines[lines.index(body[0]):lines.index(body[0]) + len(body)]
    assert "const arc = clauseArc(index, total);" in phone
    assert "exclaim ? 0.99 : index === 0 ? 1" not in phone

    # The server's curve is the same numbers (peak a third through, settling to 0.86).
    assert [round(tts.clause_arc(i, 5), 3) for i in range(5)] == [0.94, 1.04, 1.003, 0.931, 0.86]
    assert tts.clause_arc(0, 1) == 0.98


def test_the_phone_says_the_same_words_as_the_server():
    """The phone's browser voice read the raw text: it only stripped tags.

    shape() in the panel and speakable() in the server turn "₹500", "1/2 cup",
    "25°C" and "1,00,000" into words; the phone carried none of those rules, so
    the voice she actually speaks with now read a currency sign as nothing, a
    fraction as "one slash two", a degree as "25 C" and an Indian-grouped amount
    with commas in the middle of the number. It now carries the same rule set,
    and these are the words the server says for the same lines.
    """
    from server import tts

    root = Path(__file__).resolve().parents[1]
    phone = (root / "web" / "src" / "voice.ts").read_text()

    for rule in ("$1 rupees", "$1 dollars", "$1 euros", "$1 percent",
                 "$1 degrees celsius", "$1 degrees fahrenheit",
                 "SPOKEN_FRACTIONS[m]", "$1 se $2", '" equals "',
                 "const SPOKEN_FRACTIONS", '1/2": "half"',
                 "function spokenDate(day: string, month: string, year: string)"):
        assert rule in phone, rule
    assert "function speaksAloud(text: string): string" in phone

    assert tts.speakable("₹500 bache hain") == "500 rupees bache hain"
    assert tts.speakable("1,00,000 rupaye") == "100000 rupaye"
    assert tts.speakable("1/2 cup chai") == "half cup chai"
    assert tts.speakable("25°C hai") == "25 degrees celsius hai"
    assert tts.speakable("05.12.2026 ko") == "5 December 2026 ko"
    assert tts.speakable("4GB") == "4 GB"
    assert tts.speakable("50% log") == "50 percent log"
    assert tts.speakable("5*3 = 15") == "5 times 3 equals 15"


def test_a_closing_line_slows_by_a_tenth_everywhere():
    """The panel settled a closing line to 0.96 where the other two use 0.9.

    `shape()` in the panel, `shape` inside clause_delivery in the server and
    `rate` in the phone all carry the closing mark; the panel's 0.96 gave a
    four per cent drop where the server and the phone give ten, so the same
    line ended quicker on the panel's own voice. All three now settle by a tenth.
    """
    from server import tts

    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    phone = (root / "web" / "src" / "voice.ts").read_text()

    assert "!exclaim && !question && !lead" in panel and "? 1 + (0.9 - 1) * arc : 1;" in panel
    assert "? 0.96 : 1;" not in panel
    assert 'const rate = question ? 1.03 : exclaim ? 1.05 : COLON_END.test(said) ? 0.98 : last ? 0.9 : 1;' in phone

    base = tts.Delivery(pace=1.0)
    last = tts.clause_delivery("Theek hai.", 2, 3, base)
    mid = tts.clause_delivery("Theek hai.", 1, 3, base)
    assert last.pace < mid.pace
    # The phone's mark, scaled by its arc, matches the server's — within the
    # server's own tempo drift (±1.44%), which the phone keeps separately.
    arc = tts.clause_arc(2, 3)
    assert abs((1 + (0.9 - 1) * arc) - last.pace) < 0.04


def test_a_character_keeps_her_pace_in_the_browser_voice():
    """The phone's browser voice used its own speeds: Night 0.9, Playful 1.07, the rest 1.

    The panel's characters carry 0.92 / 0.97 / 1.00 / 1.06 and so do the server
    presets, so on the phone Night was slower than she is, Playful quicker, and
    Warm read at a straight 1.0 where both other voices have her unhurried. The
    browser voice now takes the character's pace from the same table.
    """
    from server import tts

    root = Path(__file__).resolve().parents[1]
    phone = (root / "web" / "src" / "voice.ts").read_text()

    for row in ('night: { intensity: 0.7, breath: 0.78, pace: 0.92, pitch: -0.06 }',
                'warm: { intensity: 0.62, breath: 0.45, pace: 0.97, pitch: -0.03 }',
                'studio: { intensity: 0.4, breath: 0.22, pace: 1.0, pitch: 0 }',
                'playful: { intensity: 0.66, breath: 0.3, pace: 1.06, pitch: 0.06 }'):
        assert row in phone, row
    assert "const characterPace = CHARACTER_DELIVERY[style]?.pace ?? 1;" in phone
    assert "u.rate = clamp(characterPace * c.delivery.pace, 0.6, 1.5);" in phone
    assert 'const slow = style === "night" ? 0.9' not in phone

    assert [tts.preset(n).speed for n in ("night", "warm", "studio", "playful")] == [0.92, 0.97, 1.0, 1.06]


def test_the_feeling_reaches_the_panel_providers():
    """shape() never returned the feeling, so five readers of `shaped.emotion` missed.

    elevenSettings() looks up FEELING_STABILITY and FEELING_STYLE with it, the
    ElevenLabs body and the /api/tts body both read it, and the browser voice's
    volume does too. Undefined there meant stability and style were the
    character's alone — a seductive line was as steady as a statement — and the
    server was told no emotion at all.
    """
    from server import tts

    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()

    assert "emotion: emo," in panel
    assert "FEELING_STABILITY[shaped.emotion]" in panel
    assert "emotion: shaped.emotion || ''," in panel

    # The server's own nudge for the same feeling is not zero.
    assert tts.EMOTION_MAP["seductive"]["stability"] < 0
    assert tts.EMOTION_MAP["excited"]["style"] > 0
    assert tts.preset("night").stability == 0.32


def test_the_feeling_picks_the_minimax_emotion():
    """The panel gave MiniMax only the character's emotion, never the feeling's.

    The server builds a preset's emotion list from EMOTION_MAP, so a sad clause
    reaches MiniMax as "sad" there; the panel sent the character's default
    (night = whisper, warm = happy) whatever the line felt like, so a sad or
    apologetic clause on the panel came back in the character's mood.
    """
    from server import tts

    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()

    assert "const FEELING_MINIMAX = {" in panel
    assert "shaped.emotion && FEELING_MINIMAX[shaped.emotion]" in panel
    assert "shaped.profile.miniEmotion || 'happy'" in panel

    for feeling, name in tts.EMOTION_MAP.items():
        assert f"{feeling}: '{name['minimax']}'" in panel, feeling


def test_a_full_width_line_gets_its_own_clause():
    """Only the server split on the full-width marks; both clients left such a line whole.

    CLAUSE_BREAK in server/tts.py carries \u061f \uff1f \uff01 and \u3002, and a
    model writing a tidy full-width line uses them. The phone's own class did not
    carry them all, so that reply went out as one long clause with no breath in
    it. The phone now normalises them before splitting, the panel splits on them
    directly, and the server is unchanged.
    """
    from server import tts

    root = Path(__file__).resolve().parents[1]
    panel = (root / "js" / "voice.js").read_text()
    phone = (root / "web" / "src" / "voice.ts").read_text()

    for cp in (0x061F, 0xFF1F, 0xFF01, 0x3002, 0x06D4, 0x0964):
        assert chr(cp) in tts.CLAUSE_BREAK, hex(cp)
        assert chr(cp) in panel, hex(cp)
    assert r'replace(/[\u061f\uff1f]/g, "?")' in phone
    assert r'replace(/\uff01/g, "!")' in phone
    assert r'replace(/[\u3002\u06d4]/g, ".")' in phone

    parts = tts.clauses("Haan theek hai？Chalo phir！Theek。")
    assert len(parts) >= 3


def test_a_quota_error_is_known_before_the_next_turn():
    """A 429 on Gemini used to be discovered again on every turn — after a round
    trip. `note_fail` keeps it, `fastest_first` moves it behind the others, and
    the turn starts with one honest line about who is answering instead."""
    from server import providers

    google, claude = providers.BY_ID["google"], providers.BY_ID["anthropic"]
    providers._COOLDOWN.clear()
    try:
        assert providers.cooling() == {}
        providers.note_fail("google", 429)
        away = providers.cooling()
        assert away["google"]["reason"] == "out of quota"
        order = providers.fastest_first([google, claude])
        assert order[-1].id == "google", "a brain out of quota must not lead the turn"
        line = providers.standby_note("anthropic")
        assert "Gemini" in line and "out of quota" in line and "answering from Claude" in line

        providers.note_ok("google")
        assert providers.cooling() == {}
        assert providers.standby_note("anthropic") == ""
    finally:
        providers._COOLDOWN.clear()


def test_a_remaining_figure_is_shown_only_when_a_vendor_sent_it():
    """Only Anthropic and the OpenAI family put remaining in headers. Google sends
    none, so the status says remaining is unknown rather than inventing a number."""
    from server import providers, status

    providers._LIMITS.clear()
    try:
        providers.note_limits("anthropic", {"anthropic-ratelimit-tokens-remaining": "12,400"})
        providers.note_limits("google", {"content-type": "application/json"})
        lim = providers.limits()
        assert lim["anthropic"]["tokens"] == 12400.0
        assert lim["anthropic"]["source"] == "vendor response header"
        assert "google" not in lim, "no remaining header means no remaining figure"

        db = run(_memory_db())
        brief = run(status.brief(db))
        assert "not something the vendors email us" in brief["remaining_note"]
        assert brief["line"].startswith("today ")
        assert "brain" in brief["line"]
    finally:
        providers._LIMITS.clear()


async def _memory_db():
    db = await aiosqlite.connect(":memory:")
    db.row_factory = aiosqlite.Row
    await ops.init(db)
    return db


def test_the_spend_ledger_keeps_tokens_beside_the_money():
    """A spend figure alone cannot answer "how much is left", so the tokens that
    produced it are written to the same row and survive the process."""
    db = run(_memory_db())
    run(ops.spend_add(db, "anthropic", "claude-sonnet-4-5", 0.02, tokens_in=1200, tokens_out=300))
    today = run(ops.spend_today(db))
    assert today["tokens_in"] == 1200 and today["tokens_out"] == 300
    assert today["tokens"] == 1500
    assert today["calls"] == 1
    budget = run(__import__("server.budget", fromlist=["state"]).state(db))
    assert budget["tokens"] == 1500


def test_the_stream_credits_who_actually_answered(monkeypatch):
    """The stream path reported the head of the chain whether or not it spoke.
    Now the provider that answered is recorded and reported."""
    from server import providers

    monkeypatch.setenv("ANTHROPIC_API_KEY", fake_key())
    monkeypatch.setattr(providers, "_client", lambda: (_ for _ in ()).throw(RuntimeError("no net")))

    async def fake_chat(messages, **kw):
        return providers.Reply(text="hello", provider="anthropic", model="m", ms=5)

    monkeypatch.setattr(providers, "chat", fake_chat)
    providers._STREAM_LAST.clear()
    pieces = run(_collect(providers.stream([{"role": "user", "content": "hi"}])))
    assert "".join(pieces) == "hello"
    who = providers.stream_last()
    assert who["provider"] == "anthropic" and who["streamed"] is False and who["fallback"] is True


async def _collect(gen):
    return [piece async for piece in gen]


def test_the_panel_speaks_the_notice_instead_of_only_captioning_it():
    """The honest line reaches the ear: the stream returns it, the brain hands it
    on, the panel appends it to the spoken reply, and a notice frame is never
    mistaken for the done frame."""
    api = Path("js/api.js").read_text()
    brain = Path("js/brain.js").read_text()
    app = Path("js/app.js").read_text()
    tele = Path("js/telemetry.js").read_text()
    assert "ev.notice && !ev.delta && !ev.done" in api
    assert "onNotice" in api and "onNotice: (line)" in brain and "notice = String(line" in app
    assert "speak(notice ? notice + ' ' + reply : reply" in app
    assert "id=\"capNote\"" in Path("index.html").read_text()
    assert "remaining not sent by the vendor" in tele


def test_only_a_refusal_that_needs_the_owner_cools_a_brain():
    """The rule is the class of the refusal, not a list of vendor codes: a server
    error is transient, a model name the ladder already stepped past is not the
    brain's fault, and an access refusal needs the owner to act."""
    from server import providers

    providers._COOLDOWN.clear()
    try:
        for transient in (500, 502, 503, 408, 404):
            assert providers._hard_reason(transient) == "", transient
        assert providers._hard_reason(429) == "out of quota"
        assert providers._hard_reason(403) == "refused"
        assert providers._hard_reason(401) == "refused"
        assert providers.COOLDOWN_SECS["out of quota"] < providers.COOLDOWN_SECS["refused"]
    finally:
        providers._COOLDOWN.clear()
