"""A markdown mark never changes what she says, on any of the three layers.

Two moves used to be made on the written line instead of the spoken one:

- The short-line softener appended its "…" *after* a closing `*`, so the star
  strip (`_STAR_EM` in `server/tts.py`, `speaksAloud()`'s rule on the phone)
  never matched and a short italic line went out as "*Chalo theek hai dekho *…"
  on the phone and the server while the panel said the words alone.
- The 70-character breath comma was cut at an index in the written line, so a
  backticked or bolded line drew its breath a word early on the server and the
  phone, where the panel (handed the spoken text) drew it at 55% of the words.

Both now shape the spoken line: `split_tail_marks()`/`spoken_index()` in
`server/tts.py`, `emphasisTail()` and `humanised()` in `web/src/voice.ts`.
"""
import pytest

from server import tts

from test_breath_point_parity import _panel, _phone

ITALIC = "*Chalo theek hai dekho*"
BACKTICK_LONG = "`Koi baat nahi achha koi baat nahi bahut bahut so sorry bilkul yaar bilkul`"
BOLD_LONG = "**So sorry koi baat nahi bas bas dekho chalo so sorry bahut haan na bas theek**"


def _three(text: str) -> tuple[str, str, str]:
    """What each layer hands the engine, compared as she would hear it."""
    return tuple(tts.speakable(x) for x in
                 (_panel(text), _phone(text), tts.clause_softener(text)))


def test_a_short_italic_line_is_said_without_its_stars():
    for said in _three(ITALIC):
        assert "*" not in said
        assert said == "Chalo theek hai dekho…"


def test_the_softener_lands_inside_the_marks():
    """So the strip that follows still sees the marks it closes on."""
    assert tts.clause_softener(ITALIC) == "*Chalo theek hai dekho…*"


@pytest.mark.parametrize("text", [BACKTICK_LONG, BOLD_LONG])
def test_a_marked_long_line_draws_its_breath_on_the_same_word(text):
    panel, phone, server = _three(text)
    assert panel == phone == server
    assert "," in panel


def test_spoken_index_never_cuts_a_word():
    """The point is carried back to a space, never into the middle of one."""
    cut = tts.spoken_index(BACKTICK_LONG, 45)
    assert BACKTICK_LONG[cut] == " "


def test_a_mark_does_not_change_what_she_says():
    """The marked line and the bare one come out of all three layers the same."""
    plain = BACKTICK_LONG.strip("`")
    assert _three(BACKTICK_LONG) == _three(plain) == _three(plain)
