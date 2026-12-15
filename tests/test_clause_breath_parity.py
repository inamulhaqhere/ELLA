"""The breath a person draws on one clause is the same on all three layers.

The clients' `humanised()` makes two moves: a comma inside a long run-on with
no punctuation of its own, and a trailing "…" on a very short line, which reads
warm rather than clipped. The server's `clause_breath()` had only the first,
and its punctuation set counted a hyphen, so "Haan" was clipped through the
server (the default path) and warm on the panel and the phone.
"""
import json
import re
import subprocess
from pathlib import Path

import pytest

from server import tts

ROOT = Path(__file__).resolve().parents[1]
PANEL = ROOT / "js" / "voice.js"
PHONE = ROOT / "web" / "src" / "voice.ts"

CORPUS = [
    "Haan",
    "Haan bilkul",
    "Theek hai.",
    "Aaj mausam bahut acha hai aur main tumhare saath chai peena chahti hoon",
    "Yeh ek well-known problem hai jo humein aaj solve karni hai bhai log",
    "Chalo, phir milte hain",
    "Main aa rahi hoon — thoda ruk jao",
    "Kya baat hai?",
    "Namaste ji",
    "Ek minute",
]


def _function(src: str, name: str) -> str:
    start = src.index(f"function {name}(")
    i, depth = src.index("{", start), 0
    while i < len(src):
        depth += {"{": 1, "}": -1}.get(src[i], 0)
        i += 1
        if depth == 0:
            return src[start:i]
    raise AssertionError(f"unbalanced braces in {name}")


def _run(path: Path, name: str, text: str, strip: bool, prelude: str = "") -> str:
    body = _function(path.read_text(), name)
    if strip:  # TypeScript annotations: `function humanised(text: string)`
        body = body.replace("(text: string)", "(text)").replace("let s: string", "let s")
    script = f"{prelude}{body}\nconsole.log(JSON.stringify({name}({json.dumps(text)})));"
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _phone_prelude() -> str:
    """`humanised()` reads the spoken line, so the phone's rule set comes with it."""
    src = PHONE.read_text()

    def const(marker, end):
        i = src.index(marker)
        j = src.index(end, i)
        return src[i:j + len(end)]

    body = "\n".join([const("const SOUNDABLE", ");"), const("const ACRONYMS", "};"),
                      const("const SPOKEN_FRACTIONS", "};"), const("const MONTHS", "];"),
                      _function(src, "spokenDate"), _function(src, "speaksAloud"),
                      _function(src, "heardLength"), _function(src, "breathPoint")])
    return re.sub(r":\s*(string|number|Record<[^>]*>)", "", body) + "\n"


@pytest.mark.parametrize("text", CORPUS)
def test_the_breath_and_the_softener_are_the_same_everywhere(text):
    server = tts.clause_softener(tts.clause_breath(text))
    assert server == _run(PANEL, "humanised", text, strip=False), text
    assert server == _run(PHONE, "humanised", text, strip=True,
                          prelude=_phone_prelude()), text


def test_a_short_line_gets_the_warm_ending_and_a_long_one_the_comma():
    assert tts.clause_softener(tts.clause_breath("Haan")) == "Haan…"
    assert "…" not in tts.clause_softener(tts.clause_breath("Theek hai."))
    long_line = "Aaj mausam bahut acha hai aur main tumhare saath chai peena chahti hoon"
    assert tts.clause_softener(tts.clause_breath(long_line)).count(",") == 1
