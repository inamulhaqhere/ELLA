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


def _panel_sends(clauses, indices, totals, characters, feelings):
    """The panel's shape() per clause, as js/voice.js sends it to `/api/tts`."""
    script = f"""
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const PANEL = require("fs").readFileSync("js/voice.js", "utf8");
const pick = (name) => {{
  const start = PANEL.indexOf("function " + name + "(");
  let i = PANEL.indexOf("{{", start), depth = 0;
  for (;;) {{
    depth += PANEL[i] === "{{" ? 1 : PANEL[i] === "}}" ? -1 : 0;
    i += 1;
    if (!depth) return PANEL.slice(start, i);
  }}
}};
const emo = PANEL.slice(PANEL.indexOf("const EMOTIONS = {{"));
const tables = emo.slice(0, emo.indexOf("\\n  }};") + 5);
const sets = [...PANEL.matchAll(/const (?:CLIPPED|SOFT|PUSHED)_FEELINGS = new Set\\(\\[[^\\]]*\\]\\);/g)].map(m => m[0]).join("\\n");
const marks = PANEL.match(/const CLAUSE_PITCH = \\{{[^}}]*\\}};/)[0];
eval(tables + "\\n" + marks + "\\n" + sets + "\\n" + ["hash", "wobble", "intensityArc", "clausePitchOffset", "askScale", "clauseDrift", "humanised", "shape"].map(pick).join("\\n"));
const chars = {json.dumps({k: v for k, v in CHARS.items()})};
const rows = {json.dumps(list(zip(clauses, indices, totals, characters, feelings)))};
console.log(JSON.stringify(rows.map(([clause, i, total, ch, emo]) => {{
  const c = chars[ch];
  const cfg = {{ intensity: c.intensity, pace: c.pace, pitch: c.pitch, breath: c.breath, humanise: true, character: ch }};
  const s = shape(clause, emo, cfg, i, i === total - 1, total);
  return s.pitch - (cfg.pitch || 0) * 0.5 - (s.profile.pitch || 0);
}})));
"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True,
                         cwd=str(ROOT))
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


CHARS = {"night": {"intensity": 0.7, "pace": 0.92, "pitch": -0.06, "breath": 0.78},
         "warm": {"intensity": 0.62, "pace": 0.97, "pitch": -0.03, "breath": 0.45},
         "studio": {"intensity": 0.4, "pace": 1.0, "pitch": 0.0, "breath": 0.22},
         "playful": {"intensity": 0.66, "pace": 1.06, "pitch": 0.06, "breath": 0.3}}


def test_the_panel_subtracts_the_base_half_and_the_feeling():
    panel = (ROOT / "js" / "voice.js").read_text()
    assert "pitch: shaped.pitch - (cfg.pitch || 0) * 0.5" in panel
    assert "- (shaped.profile.pitch || 0)" in panel


def test_the_panels_clause_rounds_to_the_servers_semitone():
    parts = [["Theek hai.", "Aa jao?"], ["Haan."], ["Kal dekho:", "Bolo tum…", "Suno…"]]
    chars = ["night", "warm", "playful"]
    feels = [["caring", "excited"], ["seductive"], ["happy", "annoyed", "seductive"]]
    clauses, idx, totals, chs, fels = [], [], [], [], []
    for ch, (line, em) in zip(chars, zip(parts, feels)):
        for i, clause in enumerate(line):
            clauses.append(clause)
            idx.append(i)
            totals.append(len(line))
            chs.append(ch)
            fels.append(em[i])
    sent = _panel_sends(clauses, idx, totals, chs, fels)
    for clause, i, total, ch, feel, number in zip(clauses, idx, totals, chs, fels, sent):
        own = _apply(PRESETS[ch], clause_delivery(
            clause, i, total, Delivery(emotion=feel), character=ch, overall="")).pitch
        cfg = CHARS[ch]
        via = _apply(PRESETS[ch], Delivery(
            pace=max(0.6, min(1.4, 1)), pitch=number, emotion=feel, voice="")).pitch
        assert via == own, (clause, ch, feel, number, via, own)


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
