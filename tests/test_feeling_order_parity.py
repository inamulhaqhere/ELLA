"""All three tables rank feelings in the same order, so a tie lands the same way.

On a tie the first feeling in the table wins, and the tables were written in
different orders: the panel had playful before caring and happy last, the phone
had playful before caring, the server has caring before playful and happy before
tired. So "acha laga, thak gaya" (happy 2, tired 2) was tired on the panel and
happy on the server and the phone, and "wah wah, chai bana" (caring 2, playful 2)
was caring on the server and playful on both clients.

The server's order is the reference: it is the default path, and bringing the
clients to it leaves what she sounds like through `preferServer` untouched.
"""
import pathlib
import re

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
TABLES = (("panel", ROOT / "js" / "voice.js", "'"), ("phone", ROOT / "web" / "src" / "voice.ts", '"'))


def _table(path: pathlib.Path, quote: str) -> dict[str, list[str]]:
    text = path.read_text()
    body = text[text.index("EMOTION_WORDS"):]
    body = body[:body.index("\n" + ("  };" if quote == "'" else "};"))]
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


def _feeling(text: str, table: dict[str, list[str]]) -> str:
    said = text.lower()
    best, top = "", 0
    for feeling, cues in table.items():
        score = 0.0
        for cue in cues:
            if not tts._hit(said, cue) or tts._negated(said, cue):
                continue
            score += (1 if len(cue) <= 5 else min(4, 1 + len(cue) // 6)) * max(1, said.count(cue))
        if score > top:
            best, top = feeling, score
    if top >= 2:
        return best
    return best if top >= 1 and best in tts.SELF_SUFFICIENT else ""


def test_both_clients_rank_feelings_in_the_servers_order():
    server = list(tts.EMOTION_CUES)
    for label, path, quote in TABLES:
        assert list(_table(path, quote)) == server, label


def test_a_line_that_ties_two_feelings_lands_the_same_way_everywhere():
    for line, expected in (("acha laga, thak gaya", "happy"), ("wah wah, chai bana", "caring")):
        assert tts.infer_emotion(line) == expected, line
        for label, path, quote in TABLES:
            assert _feeling(line, _table(path, quote)) == expected, (line, label)
