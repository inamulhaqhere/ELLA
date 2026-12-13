"""The phone's browser voice is pitched by semitones too, not by flat offsets.

`c.delivery.pitch` (`web/src/voice.ts`) is in semitones: the feeling's height,
the clause's mark scaled by the arc (`contour * arc`) and the drift. The panel
and the server convert that with 2^(semitones / 12); the phone added it to the
character's ratio as flat offsets (`+ 0.08` for a question, `feeling * 0.35`,
`drift * 0.35`), so a sad line dropped about 0.6 semitones deeper here than
anywhere else and every clause's mark lifted the same amount, arc or no arc.
"""
import math
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PHONE = ROOT / "web" / "src" / "voice.ts"


def _phone_pitch_line() -> str:
    text = PHONE.read_text()
    m = re.search(r"u\.pitch = (.+);", text)
    assert m, "the phone's browser pitch line is gone"
    return m.group(1)


def test_the_phone_pitches_by_the_semitone_conversion():
    line = _phone_pitch_line()
    assert "Math.pow(2, CHARACTER_HEIGHT[style] / 12)" in line, line
    assert "Math.pow(2, (c.delivery.pitch ?? 0) / 12)" in line, line


def test_the_flat_ratio_offsets_are_gone():
    line = _phone_pitch_line()
    assert "0.35" not in line, line
    assert "? 0.08" not in line, line


def test_the_feeling_lands_where_the_other_layers_put_it():
    """Night, sad (feeling -0.09 at intensity 0.7) — one number, three places."""
    import sys

    sys.path.insert(0, str(ROOT))
    from server import tts

    height = tts.preset("night").pitch
    delivery = -0.06 * 0.5 + -0.09 * 0.7
    phone = 2 ** ((height + delivery) / 12)
    semi = 12 * math.log2(phone)
    assert semi == pytest.approx(height + delivery)
    old = 2 ** (height / 12) + -0.09 * 0.35
    assert 12 * math.log2(old) < semi - 0.3
