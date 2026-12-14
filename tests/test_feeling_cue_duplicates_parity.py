"""No feeling carries a cue twice in any table.

`EMOTION_WORDS` in js/voice.js listed five apologetic cues twice ("maaf", "my
fault", "mistake", "meri ghalti", "galti ho gayi"). The score adds one cue's
worth per match, not per distinct cue, so each of those was worth double on the
panel: "Maaf, thak gaya hoon" scored apologetic 2 against tired 2 and the panel's
order puts the apology first, so it was apologetic there while the server and the
phone both scored 1 against 2 and said tired.

The server's weighting is the one the panel's own comment points at: a longer cue
carries more (up to four) and a repeat of the same word insists.
"""
import pathlib
import re

from server import tts

PANEL = pathlib.Path(__file__).resolve().parents[1] / "js" / "voice.js"
PHONE = pathlib.Path(__file__).resolve().parents[1] / "web" / "src" / "voice.ts"


def _table(path: pathlib.Path, quote: str) -> dict[str, list[str]]:
    text = path.read_text()
    start = text.index("EMOTION_WORDS")
    body = text[start:text.index("\n" + ("  };" if quote == "'" else "};"), start)]
    rows, feeling, chunk = {}, None, ""
    for line in body.splitlines():
        m = re.match(r"\s+([a-z]+): \[(.*)", line)
        if m:
            feeling, chunk = m.group(1), m.group(2)
            rows[feeling] = []
        elif feeling:
            chunk += " " + line.strip()
        else:
            continue
        if "]" in chunk:
            rows[feeling] = re.findall(quote + r"([^" + quote + r"]*)" + quote, chunk)
            feeling = None
    return rows


def _score(text: str, table: dict[str, list[str]], order: list[str]) -> dict[str, float]:
    said = text.lower()
    scores = {}
    for feeling in order:
        total = 0.0
        for cue in table[feeling]:
            if not tts._hit(said, cue) or tts._negated(said, cue):
                continue
            total += (1 if len(cue) <= 5 else min(4, 1 + len(cue) // 6)) * max(1, said.count(cue))
        scores[feeling] = total
    return scores


def _feeling(scores: dict[str, float], order: list[str]) -> str:
    best, top = "", 0
    for feeling in order:
        if scores[feeling] > top:
            best, top = feeling, scores[feeling]
    if top >= 2:
        return best
    return best if top >= 1 and best in tts.SELF_SUFFICIENT else ""


def test_no_table_lists_a_cue_twice():
    for label, table in (("panel", _table(PANEL, "'")), ("phone", _table(PHONE, '"'))):
        doubled = {feeling: sorted({c for c in cues if cues.count(c) > 1})
                   for feeling, cues in table.items()}
        assert not any(doubled.values()), (label, {k: v for k, v in doubled.items() if v})


def test_every_table_carries_the_same_apologetic_cues():
    server = set(tts.EMOTION_CUES["apologetic"])
    for path, quote in ((PANEL, "'"), (PHONE, '"')):
        assert set(_table(path, quote)["apologetic"]) == server, path.name


def test_a_tired_line_with_one_maaf_stays_tired_on_every_table():
    line = "Maaf, thak gaya hoon"
    assert tts.infer_emotion(line) == "tired"
    for path, quote in ((PANEL, "'"), (PHONE, '"')):
        table = _table(path, quote)
        order = list(table)
        assert _feeling(_score(line, table, order), order) == "tired", path.name
