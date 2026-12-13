"""A caller that shaped nothing gets the panel's numbers, feeling included.

The panel's `shape()` builds every clause from `EMOTIONS[emo]` — the feeling's
own pace, breath and height (`profile.pace`, `profile.breath`, `profile.pitch`) —
and falls back to the character's feeling when the line has none. `preset()` on
the server had the same backfill for a *detected* feeling, from
`EMOTION_PACE`/`EMOTION_BREATH`, but not the feeling's height, and nothing at all
for a neutral line: a bare `/api/tts` request ran Night at the preset's flat
speed instead of seductive's, and a sad line sat at the character's height
instead of sinking.
"""
import pathlib
import re

import pytest

from server import tts

ROOT = pathlib.Path(__file__).resolve().parents[1]
PANEL = ROOT / "js" / "voice.js"


def _profiles() -> dict[str, dict[str, float]]:
    text = PANEL.read_text()
    start = text.index("const EMOTIONS = {")
    body = text[start:text.index("\n  };", start)]
    heads = [(m.group(1), m.start()) for m in re.finditer(r"\n    ([a-z]+): \{", body)]
    rows = {}
    for i, (name, at) in enumerate(heads):
        end = heads[i + 1][1] if i + 1 < len(heads) else len(body)
        rows[name] = {k: float(v) for k, v in
                      re.findall(r"(pace|pitch|breath): (-?\d*\.?\d+)", body[at:end])}
    return rows


@pytest.mark.parametrize("field,table", [("pace", "EMOTION_PACE"),
                                         ("breath", "EMOTION_BREATH"),
                                         ("pitch", "EMOTION_PITCH")])
def test_the_feeling_tables_are_the_panels_profiles(field, table):
    panel = _profiles()
    assert len(panel) == 12, sorted(panel)
    mine = getattr(tts, table)
    assert set(mine) == set(panel), (sorted(mine), sorted(panel))
    for feeling, profile in panel.items():
        assert mine[feeling] == pytest.approx(profile[field]), feeling


@pytest.mark.parametrize("name,feeling", [("night", "seductive"), ("warm", "warm"),
                                          ("studio", "focused"), ("playful", "playful")])
def test_an_unshaped_neutral_line_takes_the_characters_numbers(name, feeling):
    p = tts.preset(name, tts.Delivery(), "Theek hai, dekhti hoon abhi.")
    profile = _profiles()[feeling]
    assert p.speed == pytest.approx(tts.PRESETS[name].speed * profile["pace"])
    assert p.clause_breath == pytest.approx(profile["breath"])
    assert p.clause_pitch == pytest.approx(profile["pitch"])


@pytest.mark.parametrize("feeling", ["sad", "tired", "excited", "urgent"])
def test_an_unshaped_line_with_a_feeling_takes_its_height(feeling):
    line = {"sad": "Main bohot udaas hoon aaj.",
            "tired": "Bohot thak gayi hoon, neend aa rahi hai.",
            "excited": "Yay! Ho gaya!",
            "urgent": "Jaldi karo, abhi turant."}[feeling]
    p = tts.preset("night", tts.Delivery(), line)
    assert p.said == feeling, (line, p.said)
    assert p.clause_pitch == pytest.approx(tts.EMOTION_PITCH[feeling])
    assert p.clause_breath == pytest.approx(tts.EMOTION_BREATH[feeling])


def test_a_shaped_caller_keeps_every_number_it_sent():
    d = tts.Delivery(pace=1.2, breath=0.1, pitch=0.4, emotion="sad")
    p = tts.preset("night", d, "Main bohot udaas hoon aaj.")
    assert p.speed == pytest.approx(tts.PRESETS["night"].speed * 1.2)
    assert p.clause_breath == pytest.approx(0.1)
    assert p.clause_pitch == pytest.approx(0.4)


def test_a_listed_feeling_word_does_not_replace_the_model_direction():
    """A neutral line keeps the preset's provider word; only the numbers move.

    A detected feeling goes in front of it (`_apply`), the same way a shaped
    caller's does, so the provider still has a word to fall back on.
    """
    p = tts.preset("night", tts.Delivery(), "Theek hai, dekhti hoon abhi.")
    assert p.emotion == tts.PRESETS["night"].emotion
    p = tts.preset("night", tts.Delivery(), "Main bohot udaas hoon aaj.")
    assert p.emotion[0] == "sad"
    assert p.emotion[1:] == tts.PRESETS["night"].emotion
