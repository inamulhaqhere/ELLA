# ELLA — phase plan, what must not break, rollback

Static single-page app: `index.html`, `css/app.css`, `js/{widgets,voice,avatar,brain,app}.js`.
No build step, no backend, no database. Serve the folder with any static server.

## Phases

One phase in flight at a time. A phase ships only when the checks below pass and the
previous phase still works (strangler order: shell first, then voice, then brain, then hands).

| # | Phase | Contains | Done when |
|---|-------|----------|-----------|
| 0 | Shell | HUD markup, CSS system, live canvases (feeds, radar, emblem, wave, LED macropad) | tabs switch, no 404s, 390 → 1440 renders |
| 1 | Face + voice | avatar (breath, blink, gaze, lipsync), 5-provider voice chain, 8 emotions, characters | talk → she answers out loud, lips match, offline falls back to browser voice |
| 2 | Brain | local/cloud router with streaming, lexical memory | short ask answers locally, long ask escalates, memory survives reload and is deletable |
| 3 | Guardrails | capability scopes, append-only audit, kill switch, undo | destructive action stops and asks; audit shows both outcomes |
| 4 | Awareness | ambient loop (battery/online/clock), nudge cap, screen vision | live values shown, nudges stop at the cap |
| 5 | Everywhere | cross-window handoff (BroadcastChannel), LAN pairing | session continues in a second window; pairing still to build |

Current state: 0–4 done, 5 partially (handoff works, pairing pending).

## What must be preserved exactly

- Keyboard: `1`–`4` views, `Space` mic, `S` speak status, `Esc` closes drawer / cinema / speech.
- localStorage keys and shape: `ella.voice.v1`, `ella.memory.v1`, `ella.brain.v1`,
  `ella.audit.v1`, `ella.guard.v1`, `ella.nudges.v1`, `ella.session.v1`, `ella.handoff.v1`.
  Settings are additive: `load()` spreads over defaults, so unknown or missing keys are safe.
- Provider fallback order stays ElevenLabs → MiniMax → Cartesia → OpenAI → Local TTS → browser.
  Browser speech is the floor: she must never be mute.
- Nothing leaves the machine except the provider calls the user configures.

## Cutover

Every phase lands on `feat/ella-voice-and-hud`, reviewed before merge; `main` stays servable.
There is no data migration: state lives only in the browser profile, so a deploy is a file swap.

## Rollback

- Whole app: `git reset --hard 5bb4045` (workspace starting point) and reload.
- One phase: `git revert <phase commit>`.
- Latest phase (mouth shapes, speech progress, barge-in threshold): `git reset --hard 84d7937`.
- Previous phase (pitch contour, inhale, bilabial timing): `git reset --hard a8d6db5`.
- Current phase (per-clause loudness ramp): `git reset --hard 478fd6b`.
- Behaviour only: clear that browser's localStorage keys above; no server state to unwind.

## Verification (reproducible here)

```
for f in js/*.js; do node --check "$f"; done      # syntax, all files
node /tmp/ella-normalise-check.js                  # speech text normaliser, 6 cases
node /tmp/ella-character-check.js                  # 4 characters set all five prosody fields
node /tmp/ella-mood-check.js                       # characterForHour across 9 hour boundaries
node /tmp/ella-gain-check.js                       # per-emotion level, all 8 emotions
node /tmp/ella-vowel-check.js                      # vowel -> mouth width, 7 cases
node /tmp/ella-pitch-check.js                      # clause pitch contour, 8 cases
node /tmp/ella-clause-gain-check.js                # per-clause loudness curve, 7 cases
```
UI: open `http://127.0.0.1:3000` at 390px and 1280px; check tabs, drawer, presets, chat.

## Known gaps

- Real ElevenLabs / MiniMax / Cartesia / OpenAI calls are unverified: they need the user's key.
- The hosted preview check (`preview-check.vercel.run:3000`) returns 403 from this sandbox's
  egress proxy, so UI was verified in the local browser instead.
- `DEPLOY.md` in `.mlai/` is the same content proposed for repo memory, pending user approval.
