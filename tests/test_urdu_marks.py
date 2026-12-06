"""Urdu and Devanagari sentence marks must shape the voice, not just split it."""
import pathlib

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_both_clients_read_the_urdu_sentence_marks():
    panel = (ROOT / "js" / "voice.js").read_text()
    hud = (ROOT / "web" / "src" / "voice.ts").read_text()
    for src in (panel, hud):
        assert "؟" in src, "the Arabic question mark must lift and pause"
        assert "۔।" in src, "the Urdu and Devanagari full stops must end a thought"
        assert "،؛" in src, "their commas must give the soft pause"


def test_urdu_question_lifts():
    asked = tts.clause_delivery("Kya tum theek ho؟", 0, 2)
    stated = tts.clause_delivery("Kya tum theek ho", 0, 2)
    assert asked.pitch - stated.pitch > 0.5, "an Urdu question must lift like a Latin one"


def test_urdu_question_mark_ends_a_clause():
    parts = tts.clauses("Aap kaise hain؟ Main theek hoon۔")
    assert len(parts) == 2
    assert parts[0].endswith("؟")
    assert parts[1].endswith("۔")
