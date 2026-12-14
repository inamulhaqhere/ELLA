"""A question bends by the feeling in force, not only by the clause's own.

The panel shapes every clause with `detectEmotion(clause) || overall || cfg.emotion`
and the phone does the same (`contour()`), so a plain question inside a sad reply
takes the sad lift (0.85) and a plain closing line in an annoyed reply never
settles — an irritated end would read as hurt otherwise. The server already read
that feeling in force (`felt`) for the pace and the breath, but the lift and the
settle still read the clause's own `emotion`, so with no cue in the words they
rose the full 1.2 semitones and dropped the full 0.8: a plain question in a sad
answer lifted 1.128 st here against 0.785 on the two clients.
"""
import pytest

from server import tts

QUESTION = "Aa jao?"
CLOSING = "Theek hai."
BASE = tts.Delivery(pitch=0.0, pace=1.0, breath=0.0)


def lift_of(line, overall=""):
    shaped = tts.clause_delivery(line, 0, 1, base=BASE, character="warm", overall=overall)
    return shaped.pitch - tts.clause_drift(line, 0)


def test_a_plain_question_takes_the_replys_lift():
    arc = tts.clause_arc(0, 1)
    assert tts.infer_emotion(QUESTION) == ""
    assert lift_of(QUESTION, "sad") == pytest.approx(0.85 * arc, abs=1e-9)
    assert lift_of(QUESTION, "excited") == pytest.approx(1.45 * arc, abs=1e-9)
    assert lift_of(QUESTION, "warm") == pytest.approx(1.2 * arc, abs=1e-9)


def test_a_plain_closing_line_does_not_settle_in_a_clipped_reply():
    arc = tts.clause_arc(0, 1)
    assert tts.infer_emotion(CLOSING) == ""
    assert lift_of(CLOSING, "annoyed") == pytest.approx(0.0, abs=1e-9)
    assert lift_of(CLOSING, "sad") == pytest.approx(-0.8 * arc, abs=1e-9)
    assert lift_of(CLOSING, "warm") == pytest.approx(-0.8 * arc, abs=1e-9)


def test_the_clauses_own_feeling_still_wins():
    """A cue in the words beats the reply's: the panel's rule too."""
    said = "Bohot bura hua, aa jao?"
    assert tts.infer_emotion(said)
    by_own = tts.clause_delivery(said, 0, 1, base=BASE, character="warm", overall="excited")
    plain = tts.clause_delivery(said, 0, 1, base=BASE, character="warm")
    assert by_own.pitch == pytest.approx(plain.pitch, abs=1e-9)


def test_both_clients_read_the_feeling_in_force():
    """The two clients that were already right, pinned so they stay so."""
    panel = open("js/voice.js", encoding="utf-8").read()
    phone = open("web/src/voice.ts", encoding="utf-8").read()
    assert "let emo = overall;" in panel
    assert "const feeling = detectEmotion(clause) || overall" in phone
    assert "askScale(emo)" in panel
    assert "askLift(feeling)" in phone
    assert "CLIPPED_FEELINGS.has(emo) ? 0" in panel
    assert "CLIPPED_FEELINGS.has(feeling) ? 0 : -0.8" in phone
