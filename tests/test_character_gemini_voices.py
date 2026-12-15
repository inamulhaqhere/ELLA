"""Each character has its own Gemini voice, not one voice with four moods.

Gemini was the provider that actually spoke while ElevenLabs was out of credits
and MiniMax unset, and all four presets carried the same voice ("Kore"): Night,
Warm, Studio and Playful answered in the same person's voice with different
prompt notes. Night keeps Kore (the voice her user has heard), the rest get a
voice Google describes as their character. `ELLA_GEMINI_VOICE` and a per-request
voice still override every character, as the panel's picker relies on.
"""
import asyncio
import base64
import json
import pathlib

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]


class _Client:
    def __init__(self):
        self.bodies = []

    async def post(self, url, **kwargs):
        self.bodies.append(kwargs.get("json"))
        pcm = base64.b64encode(b"\x00\x00" * 240).decode()
        return _Reply({
            "candidates": [{"content": {"parts": [
                {"inlineData": {"data": pcm,
                                "mimeType": "audio/L16;codec=pcm;rate=24000"}}]}}]})


class _Reply:
    status_code = 200
    content = b""

    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data

    def raise_for_status(self):
        return None


def _voice_sent(preset_name):
    client = _Client()
    p = tts.preset(preset_name)
    asyncio.run(tts._gemini(client, "Haan.", p))
    body = client.bodies[-1]
    return body["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"]


def test_the_four_characters_speak_in_four_voices(monkeypatch):
    monkeypatch.delenv("ELLA_GEMINI_VOICE", raising=False)
    voices = {n: _voice_sent(n) for n in ("night", "warm", "studio", "playful")}
    assert voices == {"night": "Kore", "warm": "Sulafat",
                      "studio": "Erinome", "playful": "Zephyr"}
    assert len(set(voices.values())) == 4


def test_the_pickers_voice_still_overrides_every_character(monkeypatch):
    monkeypatch.setenv("ELLA_GEMINI_VOICE", "Aoede")
    for name in ("night", "warm", "studio", "playful"):
        assert _voice_sent(name) == "Aoede"


def test_a_delivery_voice_wins_over_the_picker(monkeypatch):
    monkeypatch.setenv("ELLA_GEMINI_VOICE", "Aoede")
    client = _Client()
    p = tts.preset("playful", tts.Delivery(voice="Leda"))
    asyncio.run(tts._gemini(client, "Haan.", p))
    sent = client.bodies[-1]["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"]
    assert sent == "Leda"


def test_the_panel_mirrors_the_character_voices():
    panel = (ROOT / "js" / "voice.js").read_text()
    assert "const CHARACTER_GOOGLE = { night: 'Kore', warm: 'Sulafat', studio: 'Erinome', playful: 'Zephyr' };" in panel
    assert "voiceName: googleVoice(cfg)" in panel
    assert "prov === 'google' ? googleVoice(cfg) : voiceId()" in panel


def test_a_new_character_cannot_repeat_a_voice_or_leave_it_blank():
    voices = [p.gemini_voice for p in tts.PRESETS.values()]
    assert all(voices), "a character without a voice falls back to Kore silently"
    assert len(set(voices)) == len(voices)
    assert json.dumps(tts.status())[0] == "{"
