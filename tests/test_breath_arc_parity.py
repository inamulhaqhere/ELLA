"""The phone settles a clause's breath with the same energy curve as the panel.

shape() in js/voice.js scales the character's base breath by the arc
(`... * arc * (isLast ? 1.12 : 1)`) before adding the trailing, soft, pull-back,
short and closing terms. contour() in web/src/voice.ts carried the same five
additions but not the arc, so the base breath was the one field on the phone that
ignored the shared curve: a closing seductive line arrived at
0.72 * 1.12 = 0.81 where the panel has 0.72 * 0.86 * 1.12 = 0.69.
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = (ROOT / "js" / "voice.js").read_text()
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()

TERMS = ["0.20", "0.05", "0.10", "0.12", "1.12"]


def _breath_expression(src: str, marker: str) -> str:
    i = src.index(marker)
    return src[i:src.index("),", i)]


def _panel() -> str:
    return _breath_expression(PANEL, "const breath = clamp(")


def _phone() -> str:
    return _breath_expression(PHONE, "breath: clamp(0.6 * (mood.breath")


def test_the_phone_scales_the_base_breath_by_the_arc():
    """The character's and the feeling's breath together, then the arc — the
    panel's `(cfg.breath * 0.6 + profile.breath * 0.6) * arc`."""
    phone = _phone()
    assert re.search(r"0\.6 \* \(mood\.breath \+ \(EMOTION_BREATH\[feeling\] \?\? 0\)\) \* arc\s*\n?\s*\* \(last \? 1\.12 : 1\)", phone), phone
    assert re.search(r"\) \* arc\s*\n?\s*\* \(isLast \? 1\.12 : 1\)", _panel())


def test_both_layers_add_the_same_breath_terms():
    """The five additions were already equal; this keeps them equal. The panel
    spells two of them with a local (`trailingBreath`, `pullback`), so each side
    is checked against its own spelling."""
    panel, phone = PANEL, PHONE
    for term in ("trailingBreath", "pullback", "SOFT_FEELINGS.has(emo) ? 0.20",
                 "!exclaim ? 0.10 : 0", "(isLast ? 0.12 : 0"):
        assert term in panel, term
    for term in ("trailing ? 0.30 : 0", "SOFT_FEELINGS.has(feeling) ? 0.20",
                 "!exclaim ? 0.10 : 0", "(last ? 0.12 : 0",
                 "CLIPPED_FEELINGS.has(feeling) ? 0.05"):
        assert term in phone, term
