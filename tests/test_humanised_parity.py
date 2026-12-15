"""The phone humanises a clause the way the panel does before speaking it.

humanised() in js/voice.js puts a comma where a person would draw breath inside
a long run-on clause and a trailing softener on a very short line. The phone sent
every clause exactly as written, so a 90-character sentence went out as one held
breath and "Haan" arrived clipped — the two moves behind "make the voice humanly"
were simply absent there. Both copies are read from the files and run in node.
"""
import json
import re
import pathlib
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()

CLAUSES = [
    "Aaj maine subah se kaam kiya aur phir bazaar gaya tha kuch saman lene ke liye",  # long run-on
    "Haan",                                                     # very short
    "Theek hai.",                                               # short with a mark
    "Kya karun?",                                               # short question
    "Ruko…",                                                    # already trailing
    "Aur phir, hum chale gaye",                                 # already has a comma
    "Ek line jo kehti hai ke dair ho gayi hai aaj thoda ruk jao",  # long, has comma
]


def _body(src: str, name: str) -> str:
    start = src.index(f"function {name}(")
    i, depth = src.index("{", start), 0
    while i < len(src):
        depth += {"{": 1, "}": -1}.get(src[i], 0)
        i += 1
        if depth == 0:
            return src[start:i]
    raise AssertionError(f"unbalanced braces in {name}")


def _out(src: str, prelude: str = "") -> list:
    script = prelude + _body(src, "humanised") + "\nconsole.log(JSON.stringify(" \
        + json.dumps(CLAUSES) + ".map(humanised)));"
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def _phone_prelude() -> str:
    """`humanised()` reads the spoken line, so the phone's rule set comes with it."""
    def const(marker, end):
        i = PHONE.index(marker)
        j = PHONE.index(end, i)
        return PHONE[i:j + len(end)]

    body = "\n".join([const("const SOUNDABLE", ");"), const("const ACRONYMS", "};"),
                      const("const SPOKEN_FRACTIONS", "};"), const("const MONTHS", "];"),
                      _body(PHONE, "spokenDate"), _body(PHONE, "speaksAloud"),
                      _body(PHONE, "heardLength"), _body(PHONE, "breathPoint"),
                      _body(PHONE, "humanised")])
    return re.sub(r":\s*(string|number|Record<[^>]*>)", "", body) + "\n"


@pytest.mark.parametrize("clause", CLAUSES)
def test_the_phone_humanises_a_clause_like_the_panel(clause):
    panel, phone = _out(PANEL), _out(PHONE, _phone_prelude())
    i = CLAUSES.index(clause)
    assert phone[i] == panel[i]


def test_a_long_run_on_gets_a_breath():
    said = _out(PHONE, _phone_prelude())[0]
    assert said.count(",") == 1 and said.startswith("Aaj maine subah se")


def test_a_short_line_gets_the_softener():
    assert _out(PHONE, _phone_prelude())[1] == "Haan…"


def test_a_short_line_that_already_ends_stays_as_it_is():
    assert _out(PHONE, _phone_prelude())[2] == "Theek hai."
