"""A link is "a link" however its scheme is capitalised, on every layer.

`https?://` was matched case-sensitively in all three layers
(`js/voice.js`, `web/src/voice.ts`, `_URL` in `server/tts.py`), so a link
written "HTTP://Example.com" or "Http://…" missed the rule, reached the
acronym table and was spelled out: "H T T P://Example.com". A bare "http" is
still an acronym and still said "H T T P" — only a scheme in front of "://"
becomes a link.
"""
import pytest

from server import tts

from test_breath_point_parity import _panel, _phone

LINKS = [
    "Http://x.test/a dekho",
    "HTTP://Example.com par",
    "https://a.b/c",
    "http://x.test/a",
]


def _three(text: str) -> list[str]:
    return [tts.speakable(x) for x in (_panel(text), _phone(text), tts.speakable(text))]


@pytest.mark.parametrize("line", LINKS)
def test_a_capitalised_scheme_is_still_a_link(line):
    for said in _three(line):
        assert said.startswith("a link")
        assert "H T T P" not in said
        assert "://" not in said


def test_a_bare_http_is_still_an_acronym():
    for said in _three("the http protocol"):
        assert said.startswith("the H T T P protocol")


def test_the_layers_agree_on_a_capitalised_link():
    panel, phone, server = _three("Http://x.test/a dekho")
    assert panel.rstrip("…") == phone.rstrip("…") == server
