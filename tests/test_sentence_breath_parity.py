"""Two finished sentences are two breaths, on every layer.

`clauses()` in server/tts.py starts a new clause at every end mark and never joins
two sentences. The phone's `clauses()` does the same (each sentence under its
budget is kept whole). The panel's splitter had a merge for short fragments —
`(buf + ' ' + s).length < 60` — which also ran across a finished sentence, so
"Aaj mausam acha hai. Chai piyenge?" came out as one clause there and two
everywhere else: no pause, and one contour instead of a closing lift.

The panel half is checked by reading its splitter, since it lives inside an IIFE;
the server half by calling it.
"""
import pathlib
import re

from server import tts

VOICE = pathlib.Path(__file__).resolve().parents[1] / "js" / "voice.js"
PHONE = pathlib.Path(__file__).resolve().parents[1] / "web" / "src" / "voice.ts"

TWO_SENTENCES = "Aaj mausam acha hai. Chai piyenge?"


def test_the_server_keeps_two_sentences_apart():
    assert tts.clauses(TWO_SENTENCES) == ["Aaj mausam acha hai.", "Chai piyenge?"]


def test_the_panel_does_not_glue_a_finished_sentence():
    text = VOICE.read_text()
    merge = re.search(r"const closed = .*?\n\s*if \(buf && !beat[^\n]*\)", text, re.S)
    assert merge, "the panel's merge rule is gone"
    assert "!closed" in merge.group(0), merge.group(0)


def test_the_phone_keeps_two_sentences_apart():
    text = PHONE.read_text()
    body = text[text.index("function clauses("):]
    body = body[:body.index("\n}\n")]
    assert "if (s.length <= 120) { out.push(s); continue; }" in body
    # Nothing in the phone's splitter joins two sentences back together.
    assert "out[out.length - 1] +=" not in body


def test_a_short_comma_piece_is_one_breath_on_every_layer():
    """A comma inside a sentence is not a pause: both clients join, the server split.

    `splitSentences` in js/voice.js and `clauses()` in web/src/voice.ts keep a
    short piece (`< 60` and `< 120` characters) attached to the breath before it
    unless a beat mark or a finished sentence separates them. The server emitted
    "Haan," and "theek hai." as two clauses, so on the default server path such a
    line was given a comma-length pause the clients never played.
    """
    assert tts.clauses("Haan, theek hai.") == ["Haan, theek hai."]
    assert tts.clauses("Ruko, suno, main aayi.") == ["Ruko, suno, main aayi."]
    # A beat mark still holds its own beat, and a finished sentence still ends.
    assert len(tts.clauses("Teen cheezein: pehla; doosra — teesra")) > 1
    assert tts.clauses(TWO_SENTENCES) == ["Aaj mausam acha hai.", "Chai piyenge?"]
