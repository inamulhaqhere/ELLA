"""A dot inside a word never ends a clause, on any layer.

`"Aaj 3.5 baje"` was cut into `"Aaj 3."` | `"5 baje."` on the panel — a pause in
the middle of a number — and `"ella.ai pe file.txt kholo"` into `"ella."` |
`"ai pe file."` | `"txt kholo."`. The server masks a dot whose next character is
alphanumeric (`src[i + 1].isalnum()`), so it kept the word whole.

The phone had the mask, but ran it *before* its title list, so it ate the dot
that makes `"e.g."` an abbreviation and the phone opened a reply with a clause of
just `"e.g."`. Both clients now mask the word-dot after the titles, and both
carry the server's `p` (page) in that list, so `"p. 7 dekho"` is one clause on
all three instead of two on the clients and one on the server.
"""
import json
import pathlib
import re
import subprocess

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()

LINES = [
    "ella.ai pe file.txt kholo. 3.5 baje.",
    "e.g. report kal aayegi. i.e. do din baad.",
    "No. 5 pe likha hai. p. 7 dekho.",
    "Mera naam A. Khan hai. Theek hai.",
    "Haan, theek hai.",
    "Suno... ruko!! kya??",
    "Mr. Khan ne kiya. Dr. sahab aaye.",
    "Aaj 3.5 baje. theek?",
]


def _block(src, marker):
    i = src.index(marker)
    depth, k = 0, src.index("{", i)
    while k < len(src):
        depth += {"{": 1, "}": -1}.get(src[k], 0)
        k += 1
        if depth == 0:
            return src[i:k]
    raise AssertionError(f"unbalanced braces in {marker}")


def _node(script):
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _panel(lines=LINES):
    body = _block(PANEL, "function splitSentences(")
    return _node(body + "\nconsole.log(JSON.stringify(" + json.dumps(lines)
                 + ".map(splitSentences)));")


def _phone(lines=LINES):
    """The phone's `clauses()` with its type annotations stripped."""
    start = PHONE.index("function clauses(")
    end = PHONE.index("\n}", PHONE.index("return kept;")) + 2
    src = re.sub(r"\btext: string", "text", PHONE[start:end]).replace(": string[]", "")
    parts = PHONE[PHONE.index("const CLAUSE_PARTS"):]
    parts = parts[:parts.index("\n")].split("=", 1)[1].strip()
    return _node("const SPEAK_CHARS = 1600;\nconst CLAUSE_PARTS = " + parts + ";\n" + src
                 + "\nconsole.log(JSON.stringify(" + json.dumps(lines) + ".map(clauses)));")


def test_the_panel_keeps_a_word_whole():
    got = _panel()
    assert got[0] == ["ella.ai pe file.txt kholo.", "3.5 baje."]
    assert got[7] == ["Aaj 3.5 baje.", "theek?"]


def test_the_panel_keeps_an_abbreviation_whole():
    got = _panel()
    assert got[1] == ["e.g. report kal aayegi.", "i.e. do din baad."]
    assert got[2] == ["No. 5 pe likha hai.", "p. 7 dekho."]


def test_the_phone_keeps_an_abbreviation_whole():
    got = _phone()
    assert got[1] == ["e.g. report kal aayegi.", "i.e. do din baad."]
    assert got[2] == ["No. 5 pe likha hai.", "p. 7 dekho."]


def test_all_three_split_a_reply_the_same_way():
    for line, panel, phone in zip(LINES, _panel(), _phone()):
        assert panel == tts.clauses(line), line
        assert phone == tts.clauses(line), line


def test_the_word_dot_is_masked_after_the_titles():
    """Masking it first is what broke "e.g." on the phone."""
    panel = PANEL[PANEL.index("function splitSentences("):]
    phone = PHONE[PHONE.index("function clauses("):]
    for name, src, titles, mask in (
            ("panel", panel, r"Vol|p)\.", r"(\w)\.(?=\w)"),
            ("phone", phone, r"Vol|p)\.", r"(\w)\.(?=\w)")):
        assert titles in src, name
        assert mask in src, name
        assert src.index(titles) < src.index(mask), name
    # The server's own set, so a new abbreviation lands in all three or none.
    def titles(src):
        group = re.search(r"\\b\((Mr\|[^)]*)\)\\\.", src).group(1)
        return {w.replace("\\.", ".").lower() for w in group.split("|")}

    assert titles(PANEL) == set(tts.ABBREVIATIONS)
    assert titles(PHONE) == set(tts.ABBREVIATIONS)
