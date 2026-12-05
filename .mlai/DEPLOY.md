# ELLA — phases, cutover, rollback

Single-page static app: `index.html` + `css/app.css` + `js/*.js`.
No build step, no backend. Serve the folder with any static server (the preview serves it on :3000).
`bridge/ella-bridge.js` is the only server: a zero-dependency Node agent you run yourself.

The HUD (React) lives in `web/` and is served by the FastAPI backend in `server/`.
`npm run build` builds `web/dist`; `npm start` serves it with the WebSocket on :3000.
The managed preview on :3000 is a plain static server and cannot host the WebSocket, so use `npm start`
to exercise the HUD end to end.

## Voice output (HUD)

- `server/tts.py` — provider chain ElevenLabs → MiniMax, keys only in env:
  `ELLA_ELEVEN_KEY`, `ELLA_ELEVEN_VOICE`, `ELLA_MINIMAX_KEY`, `ELLA_MINIMAX_GROUP`, `ELLA_MINIMAX_VOICE`.
- Presets `night / warm / studio / playful`; the persona's hour names (`dawn`, `day`, `evening`) alias onto them.
- `POST /api/tts {text, style}` → mp3 bytes, `X-Ella-Provider` header; `503` when no key is set.
  `GET /api/tts/status` lists configured providers.
- `web/src/voice.ts` splits answers into clauses, gives each clause its own gain/rate (question rises,
  last beat drops), runs a low shelf + 3:1 compressor, prefetches the next clause, and falls back to the
  browser voice when `/api/tts` fails.
- Character choice persists in `ella.voice.v1` (`{character, auto, lang, muted}`); `auto` follows the hour.

## Phases (one in flight at a time; each ships only when it builds and its smoke run passes)

| Phase | Content | Done when |
|---|---|---|
| 0 Shell | HUD markup, CSS system, live canvases | tabs switch, no 404s, 390→1440 clean |
| 1 Face + voice | avatar core, voice chain, emotions, streaming TTS | talk → answers out loud |
| 2 Brain | local/cloud router, streaming, memory store | short ask answers locally, memory survives reload |
| 3 Guardrails | capability scopes, audit, kill switch, undo | destructive action stops, audit shows both |
| 4 Awareness | ambient loop, nudges, screen vision | real device values, nudge cap enforced |
| 5 Everywhere | BroadcastChannel handoff, LAN pairing via the bridge | session continues in a second window / on the phone |
| 6 Desk | floating glass cards, word captions, command pills, 25 systems | DESK tab renders 390→1280, no card overlap |
| 7 HUD | FastAPI + WebSocket + SQLite library, React Bento HUD, spatial blocks | protocol test passes, HUD clean at 390/768/1440 |

## Preserved behaviour
Keyboard 1–4 / Space / S / Esc, localStorage keys (`ella.voice.v1`, `ella.memory.v1`, `ella.brain.v1`,
`ella.audit.v1`, `ella.guard.v1`, `ella.session.v1`, `ella.bridge.v1`, `ella.desk.v1`, `ella.upgrades.v1`),
and the fallback chain ElevenLabs → MiniMax → Cartesia → OpenAI → Local → browser in `js/voice.js`.

## Cutover
Every phase lands on `feat/ella-voice-and-hud` and is reviewed before merge; main stays servable.
Settings changes are additive — unknown keys are ignored by `load()`.

## Rollback
`git reset --hard 5bb4045` (HUD markup only) or revert the phase commit.
Settings live in localStorage only, so a rollback never loses user data beyond that browser profile.

## Verification used here
`node --check` on every `js/*.js`, `bridge/*.js`, `sw.js`; `/tmp/ella45-check.js` (44 assertions).
HUD: `web/node_modules/.bin/tsc --noEmit -p web/tsconfig.json`, `npm run build`,
`python tests/ws_two_clients.py` (protocol, replay, session caps — prints ALL PASS), and a browser run of
the built HUD on :3000 with `ELLA_SERVE_DIST=1` at 390/768/1440 (overflow, clipped text, overlaps, axe).
