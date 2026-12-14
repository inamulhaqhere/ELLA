"""A short line is 3% quicker wherever it sits in the reply.

Both clients multiply the clause's pace by `(short ? 0.97 : 1)` flat: the panel
at the end of `shape()`'s clamp and the phone's `(short ? 0.97 : 1)`. The
server had folded the same factor into `shape`, which the arc then scaled — so a
short *opening* clause was quickened by the arc's worth (about 1.5%) instead of
3%, and "Haan." ran at a different speed from the panel's to the server's.
"""
import pytest

from server import tts


def _still(monkeypatch):
    """Fix the per-line variation so only the short-line factor is measured.

    The server jitters the tempo by `wobble(text, 'pace') * 0.03` (the clients'
    own rule), which is a different factor from the short-line quicken these
    tests pin, so both it and the pitch drift are held at zero here.
    """
    real = tts.wobble
    monkeypatch.setattr(tts, "clause_drift", lambda *a, **k: 0.0)
    monkeypatch.setattr(tts, "wobble",
                        lambda text, salt: 0.0 if salt == "pace" else real(text, salt))


def _paces(monkeypatch):
    _still(monkeypatch)
    base = tts.Delivery(pace=1.0)
    short = tts.clause_delivery("Haan.", 0, 4, base=base)
    long = tts.clause_delivery("Kal subah chai peete hain aur baat karte hain.", 0, 4, base=base)
    return short.pace, long.pace


def test_a_short_opening_clause_is_three_percent_quicker(monkeypatch):
    short, long = _paces(monkeypatch)
    assert short / long == pytest.approx(0.97, abs=1e-9)


def test_the_quicken_is_not_scaled_by_the_arc(monkeypatch):
    """The same 3% at every position: first clause and last clause."""
    _still(monkeypatch)
    base = tts.Delivery(pace=1.0)
    for index, total in ((0, 4), (1, 4), (3, 4)):
        short = tts.clause_delivery("Haan.", index, total, base=base)
        long = tts.clause_delivery("Kal subah chai peete hain aur baat karte hain.", index, total, base=base)
        assert short.pace / long.pace == pytest.approx(0.97, abs=1e-9), (index, total)


def test_a_long_clause_is_untouched(monkeypatch):
    _still(monkeypatch)
    base = tts.Delivery(pace=1.0)
    said = "Kal subah chai peete hain aur baat karte hain."
    d = tts.clause_delivery(said, 0, 4, base=base)
    # A plain statement at the start of the reply carries no mark at all.
    assert d.pace == pytest.approx(tts.EMOTION_PACE.get(tts.infer_emotion(said), 1.0), abs=1e-9)
