"""The streamed reply moves in and back, like the panel's and the phone's.

`shape()` in js/voice.js and `contour()` in web/src/voice.ts both scale the
character's base breath by the clause arc before adding the trailing, soft,
pull-back, short and closing terms. `clause_delivery()` in server/tts.py added it
flat, so a three-clause answer from the stream stood at one distance from the
listener — the base breath was the same 0.72 on the first, middle and last clause
— while the same answer spoken in the browser leaned in on the closing line.

These call the server's own function, so they prove the behaviour and not the
shape of a source line.
"""
import pytest

from server.tts import Delivery, clause_arc, clause_delivery

# Long enough that the `short` term stays out, with no trailing mark and a
# feeling that carries none of the soft or push-back terms.
PLAIN = "plain words that carry no punctuation mark at all"


def _breath(index: int, total: int = 3, base: float = 0.72) -> float:
    return clause_delivery(PLAIN, index, total, Delivery(breath=base, emotion="neutral")).breath


def test_the_base_breath_follows_the_arc():
    assert _breath(0) == pytest.approx(0.72 * clause_arc(0, 3))
    assert _breath(1) == pytest.approx(0.72 * clause_arc(1, 3))
    assert _breath(2) == pytest.approx(0.72 * clause_arc(2, 3) * 1.12 + 0.12)


def test_the_closing_line_leans_in_more_than_the_opening_one():
    assert _breath(2) > _breath(0) + 0.1


def test_a_long_middle_clause_does_not_sit_on_the_opening_note():
    assert _breath(1) != pytest.approx(_breath(0))
