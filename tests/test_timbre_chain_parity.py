"""One voice, one timbre: the "close mic" chain is the same on both clients.

The phone put a gentle low shelf (+2.5 dB at 220 Hz) before a 3:1 compressor
and the panel had no shelf and a looser compressor (-20 dB, knee 22, 3.2:1,
0.22 s release), so the same reply sounded close and spoken on the phone and
thinner on the desktop.
"""
import re
from pathlib import Path

PANEL = Path(__file__).resolve().parents[1] / "js" / "voice.js"
PHONE = Path(__file__).resolve().parents[1] / "web" / "src" / "voice.ts"


def _numbers(src: str, node: str) -> dict:
    """`node.threshold.value = -18;` → {'threshold': -18.0}, per named node."""
    return {key: float(value) for key, value in re.findall(
        rf"{node}\.(\w+)\.value\s*=\s*(-?\d+(?:\.\d+)?)", src)}


def _shelf(src: str) -> dict:
    return {key: float(value) for key, value in re.findall(
        r"warm\.(\w+)\.value\s*=\s*(-?\d+(?:\.\d+)?)", src)}


def test_the_compressor_is_the_same_on_the_panel_and_the_phone():
    panel = _numbers(PANEL.read_text(), "comp")
    phone = _numbers(PHONE.read_text(), "bus")
    assert panel == phone, (panel, phone)


def test_both_clients_lift_the_low_end_the_same_way():
    panel = _shelf(PANEL.read_text())
    phone = _shelf(PHONE.read_text())
    assert panel == phone == {"frequency": 220.0, "gain": 2.5}


def test_the_panel_shelf_sits_before_the_compressor():
    src = PANEL.read_text()
    assert "level.connect(warm)" in src and "warm.connect(master)" in src
