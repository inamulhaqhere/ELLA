"""A question lifts as far on the phone as it does on the server.

clause_delivery() in server/tts.py and askLift() in web/src/voice.ts both set how
many semitones a question rises in each feeling. The phone's three feeling rows
carried a stale x1.2 (soft 1.02 against the server's 0.85, clipped 0.6 against
0.5, pushed 1.74 against 1.45) while the plain row matched at 1.2, so the same
line lifted a fifth higher on the phone than on the server or the panel. Both
tables are read from the files themselves, so the test cannot drift from either.
"""
import pathlib
import re

import pytest

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()
SERVER = (ROOT / "server" / "tts.py").read_text()


def _phone_rows() -> dict:
    body = PHONE[PHONE.index("function askLift("):]
    body = body[:body.index("\n}")]
    rows = {}
    for line in body.splitlines():
        m = re.search(r"(\w+)_FEELINGS\.has\(feeling\)\) return ([\d.]+);", line)
        if m:
            rows[m.group(1).lower()] = float(m.group(2))
    plain = [l for l in body.splitlines()
             if "return" in l and "_FEELINGS" not in l]
    rows["plain"] = float(re.search(r"return ([\d.]+);", plain[0]).group(1))
    return rows


def _server_rows() -> dict:
    """The ask table in clause_delivery: clipped 0.5, soft 0.85, pushed 1.45,
    plain 1.2, one per line of the `ask = (...)` expression."""
    i = SERVER.index("    ask = (")
    body = SERVER[i:SERVER.index(")\n", i)]
    rows = {}
    for value, name in re.findall(r"([\d.]+) if (?:emotion|felt) in (\w+)", body):
        rows[name.replace("_EMOTIONS", "").lower()] = float(value)
    rows["plain"] = float(re.search(r"else ([\d.]+)\s*$", body).group(1))
    return rows


@pytest.mark.parametrize("group", ["clipped", "soft", "pushed", "plain"])
def test_a_question_lifts_the_same_on_the_phone_as_on_the_server(group):
    phone, server = _phone_rows(), _server_rows()
    assert phone[group] == pytest.approx(server[group], abs=0.01)


def test_the_groups_are_the_same_feelings_on_both_sides():
    for phone_set, server_set in (("CLIPPED_FEELINGS", "CLIPPED_EMOTIONS"),
                                  ("SOFT_FEELINGS", "SOFT_EMOTIONS"),
                                  ("PUSHED_FEELINGS", "PUSHED_EMOTIONS")):
        phone_body = PHONE[PHONE.index(f"const {phone_set}"):]
        phone_body = phone_body[:phone_body.index(");")]
        phone_members = set(re.findall(r'"(\w+)"', phone_body))
        i = SERVER.index(f"{server_set} = frozenset({{")
        server_members = set(re.findall(r'"(\w+)"', SERVER[i:SERVER.index("})", i)]))
        assert phone_members == server_members, (phone_set, sorted(phone_members))
