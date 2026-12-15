"""The semitone a clause is said on is the same, however it reaches the voice.

The phone shapes a clause in `contour()` and sends the number to `/api/tts`;
the server shapes the same clause in `clause_delivery()` and `_apply()` rounds
it to a whole semitone for MiniMax. The phone's number carries two fractions
its server road adds in its own shaping — the character's half-height
(`CHARACTER_DELIVERY[*].pitch * 0.5`) and the feeling's (`EMOTION_PITCH`) — so
the `/api/tts` body subtracts both before sending. Without that, the two roads
could round to different sides of the half-semitone and the same clause sat a
semitone apart: "Udaas udaas?" said sad at +1 on the server and level at 0
through the phone (2-4 clauses of a 200-clause sweep).
"""
import json
import pathlib
import random
import subprocess
import sys

from server.tts import Delivery, PRESETS, _apply, clause_delivery

ROOT = pathlib.Path(__file__).resolve().parents[1]
PHONE = (ROOT / "web" / "src" / "voice.ts").read_text()

BASE = {"night": -0.06, "warm": -0.03, "studio": 0.0, "playful": 0.06}


def _phone_sends(clause: str, index: int, total: int, character: str,
                 overall: str, nxt: str) -> float:
    """The phone's contour(), minus the two fractions it must not send."""
    out = subprocess.run(
        ["node", "-e", f"""
const m = await import("/tmp/sweep/phone.mjs");
const c = m.__c({index}, {total}, {json.dumps(clause)}, {json.dumps(character)}, {json.dumps(nxt)}, {json.dumps(overall)});
const base = ({json.dumps(BASE)})[{json.dumps(character)}];
const feel = {{ "warm": -0.03, "seductive": -0.08, "playful": 0.06,
  "caring": -0.04, "focused": -0.02, "excited": 0.1, "apologetic": -0.07,
  "urgent": 0.04, "sad": -0.09, "happy": 0.07, "tired": -0.11,
  "annoyed": -0.04 }}[c.delivery.emotion] ?? 0;
console.log(c.delivery.pitch - base * 0.5 - feel);
"""],
        capture_output=True, text=True, check=True, cwd="/tmp/sweep")
    return float(out.stdout.strip())


def test_the_phone_subtracts_the_base_half_and_the_feeling():
    assert "pitch: delivery.pitch - CHARACTER_DELIVERY[style].pitch * 0.5" in PHONE
    assert "- (EMOTION_PITCH[delivery.emotion] ?? 0)" in PHONE


def test_the_server_rounds_the_same_semitone_both_ways():
    d = clause_delivery("Udaas udaas?", 0, 1, Delivery(), character="warm", overall="sad")
    own = _apply(PRESETS["warm"], d).pitch
    sent = _phone_sends("Udaas udaas?", 0, 1, "warm", "sad", "")
    via = _apply(PRESETS["warm"], Delivery(pace=d.pace, pitch=sent,
                                            emotion=d.emotion, breath=d.breath,
                                            intensity=d.intensity)).pitch
    assert via == own


def test_two_hundred_clauses_round_to_the_same_semitone():
    words = ["theek hai", "achha", "yaar", "bahut", "pyar", "maaf karo",
             "shukriya", "so sorry", "bas", "chalo", "dekho", "suno",
             "haan na", "abhi nahi", "kitna pyara", "jaldi",
             "samajh rahe ho", "kya", "mast", "udaas"]
    marks = ["", "", "", ".", "!", "?", "…", ":", ",", " —"]
    chars = ["night", "warm", "studio", "playful"]
    overalls = ["", "", "", "sad", "happy", "caring", "excited", "tired",
                "annoyed", "seductive"]
    random.seed(20261220)
    rows = []
    for _ in range(200):
        n = random.randint(1, 4)
        parts = []
        for _ in range(n):
            line = " ".join(random.choice(words) for _ in range(random.randint(1, 5)))
            parts.append(line[0].upper() + line[1:] + random.choice(marks))
        rows.append((parts, random.randrange(n), random.choice(chars),
                     random.choice(overalls)))
    for parts, i, ch, ov in rows:
        d = clause_delivery(parts[i], i, len(parts), Delivery(),
                            character=ch, overall=ov)
        own = _apply(PRESETS[ch], d).pitch
        sent = _phone_sends(parts[i], i, len(parts), ch, ov,
                            parts[i + 1] if i + 1 < len(parts) else "")
        via = _apply(PRESETS[ch], Delivery(pace=d.pace, pitch=sent,
                                            emotion=d.emotion, breath=d.breath,
                                            intensity=d.intensity)).pitch
        assert via == own, (parts[i], ch, d.emotion, via, own)
