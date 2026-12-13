"""The server hears every feeling-cue the panel hears.

`EMOTION_WORDS` in js/voice.js and `EMOTION_CUES` in server/tts.py decide what a
sentence feels like. The panel's table has grown (English and Hinglish cues added
over time) and the server's had not: "miss you yaar" was sad on the panel and a
plain warm line from the server, "good news!" happy on one and level on the other.

The invariant is one-way on purpose: the server may carry extra cues of its own, but
it must never be missing one the panel knows, or the same reply lands in a different
feeling depending on which half speaks it.
"""
import pathlib
import re

from server import tts

PANEL = pathlib.Path(__file__).resolve().parents[1] / "js" / "voice.js"


def _panel_cues() -> dict[str, set[str]]:
    text = PANEL.read_text()
    start = text.index("const EMOTION_WORDS = {")
    body = text[start:text.index("\n  };", start)]
    rows = {}
    for m in re.finditer(r"\n    ([a-z]+): \[([^\]]*)\]", body):
        rows[m.group(1)] = {w.strip().strip("'").strip('"')
                            for w in m.group(2).split(",") if w.strip()}
    return rows


# Two words are deliberately one-feeling-only on the server: "sorry" belongs to
# the apology (a second copy under caring split its score, and a bare "sorry"
# stopped being one), and "error" belongs to focused (two feelings hearing it made
# a build failure ask for one and get the other).
WITHHELD = {"caring": {"sorry"}, "urgent": {"error"}}


def test_the_server_hears_every_panel_cue():
    missing = {}
    for feeling, cues in _panel_cues().items():
        gap = sorted(cues - WITHHELD.get(feeling, set()) - set(tts.EMOTION_CUES.get(feeling, ())))
        if gap:
            missing[feeling] = gap
    assert not missing, missing


def test_the_words_that_used_to_disagree_land_on_the_same_feeling():
    for line, feeling in (("miss you yaar", "sad"),
                          ("good news mili hai", "happy"),
                          ("abhi now bolo", "urgent"),
                          ("sorry yaar", "apologetic")):
        assert tts.infer_emotion(line) == feeling, line


def test_error_belongs_to_focused_in_every_table():
    """Two feelings hearing "error" made a mixed line land on neither.

    The panel carried it under urgent as well as focused, so "abhi error dekho"
    was urgent on the panel (urgent 2, focused 1) and feeling-less through the
    server and the phone, where both cues tie at one and a tie is no feeling.
    The panel now lists it under focused only.
    """
    panel = _panel_cues()
    assert "error" in panel["focused"]
    for feeling, cues in panel.items():
        if feeling != "focused":
            assert "error" not in cues, feeling
    for feeling, cues in tts.EMOTION_CUES.items():
        if feeling != "focused":
            assert "error" not in cues, feeling
    phone = (PANEL.parents[1] / "web" / "src" / "voice.ts").read_text()
    for feeling, words in re.findall(r"\n  ([a-z]+): \[([^\]]*)\]", phone):
        if feeling != "focused":
            assert '"error"' not in words, feeling


def test_a_bare_sorry_is_one_apology_in_both_client_tables():
    """A second copy under caring split the score, so a lone "sorry" said nothing.

    The server already withholds it (WITHHELD above); the panel and the phone
    still carried it, so "Sorry! bohot galat hua" was apologetic through the
    server and a flat line with no provider key.
    """
    assert "sorry" not in _panel_cues()["caring"]
    phone = (PANEL.parents[1] / "web" / "src" / "voice.ts").read_text()
    caring = re.search(r'caring: \[([^\]]*)\]', phone).group(1)
    assert '"sorry"' not in caring

