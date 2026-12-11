"""The clock picks the same character on the panel as on the server and the phone.

`style_for()` in server/persona.py names the hour (5-9 dawn, 9-17 day, 17-22
evening, else night) and `ALIASES` turns that into a character; `HOUR_CHARACTER`
in web/src/voice.ts carries the same pairs. The panel's `characterForHour()` cut
the day on its own boundaries (6/12/18) with its own characters, so 7am was Warm on
the panel and Studio everywhere else, 1pm Studio here and there but 7pm Playful
here against Warm there.

These run the panel's own function, extracted from js/voice.js, for all 24 hours.
"""
import json
import pathlib
import re
import subprocess

from server import tts
from server.persona import style_for

ROOT = pathlib.Path(__file__).resolve().parents[1]
VOICE = ROOT / "js" / "voice.js"


def _panel_hours() -> dict[int, str]:
    text = VOICE.read_text()
    found = re.search(r"const HOUR_CHARACTER = \{.*?\};", text, re.S)
    table = found.group(0) if found else ""
    func = text[text.index("function characterForHour(hour) {"):]
    func = func[:func.index("\n  }\n") + 4]
    script = (
        table + "\n" + func +
        "\nconst out = {};\n"
        "for (let h = 0; h < 24; h++) out[h] = characterForHour(h);\n"
        "console.log(JSON.stringify(out));\n"
    )
    res = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    return {int(k): v for k, v in json.loads(res.stdout).items()}


def _server_hour(hour: int) -> str:
    # A fixed local timestamp for each hour of the day.
    import time
    ts = time.mktime((2026, 12, 11, hour, 30, 0, 0, 0, -1))
    name, _ = style_for(ts)
    return tts.ALIASES[name]


def test_every_hour_picks_the_same_character():
    panel = _panel_hours()
    wrong = {h: (panel[h], _server_hour(h)) for h in range(24)
             if panel[h] != _server_hour(h)}
    assert not wrong, wrong


def test_only_characters_that_exist_are_returned():
    assert set(_panel_hours().values()) <= set(tts.PRESETS)
