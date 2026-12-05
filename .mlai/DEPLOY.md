# ELLA — phases, cutover, rollback

Single-page static app: `index.html` + `css/app.css` + `js/{widgets,voice,core,core3d,brain,bridge,tasks,hands2,desk,upgrades,app}.js`.
No build step, no backend. Serve the folder with any static server (the preview serves it on :3000).
`bridge/ella-bridge.js` is the only server: a zero-dependency Node agent you run yourself.

## Phases (one in flight at a time; each ships only when it builds and its smoke run passes)

| Phase | Content | Done when |
|---|---|---|
| 0 Shell | HUD markup, CSS system, live canvases | tabs switch, no 404s, 390→1440 clean |
| 1 Face + voice | avatar core, 5-provider voice chain, emotions, streaming TTS | talk → answers out loud |
| 2 Brain | local/cloud router, streaming, memory store + local embeddings | short ask answers locally, memory survives reload |
| 3 Guardrails | capability scopes, audit, kill switch, undo | destructive action stops, audit shows both |
| 4 Awareness | ambient loop, nudges, screen vision | real device values, nudge cap enforced |
| 5 Everywhere | BroadcastChannel handoff, LAN pairing via the bridge | session continues in a second window / on the phone |
| 6 Desk | floating glass cards, word captions, command pills, emblem, 25 systems | DESK tab renders 390→1280, no card overlap |

## Desk layer (phase 6)

- `js/desk.js` — card registry (`clock, device, voice, spectrum, memory, missions, cost, bridge, camera, notes, focus, weather`),
  drag/resize/z-order, layout in `localStorage ella.desk.v1`, word captions fed by `voice.onClause`, command pills
  `SILENT TALK VIEW CAMERA HANDS GAMMA SYSTEMS`. On ≤760px cards stack and become static.
- `js/upgrades.js` — 25 tiles in one overlay (`ELLA.upgrades.open()`): dnd, quiet hours, captions, language, wake word,
  mood, compaction, meeting notes, focus, cost cap, backup/restore, audit export, guard, kill, clipboard, knowledge,
  handoff, realtime, screenshot, media keys, night voice, health, voice clone, desk reset.
- `js/voice.js` — `settings.lang` drives recognition and browser voice choice, `settings.wakeWord` drives the wake regex,
  `settings.muted` turns a line into captions only, `api.onClause` / `api.clause` expose per-clause text and timing.
- CSS: `.cmdbar`, `.desk-stage`, `.dcard`, `.captions`, `.sys`; the macropad is hidden while the desk view is active.

## Bridge

```
node bridge/ella-bridge.js            # 127.0.0.1:7842, prints a 6-digit code
node bridge/ella-bridge.js --lan      # reachable from the phone on the same wifi
node bridge/ella-bridge.js --root ~/projects --no-shell
```

- Pair: `POST /pair {code}` → token; every later call is `POST /action {token, action, args}`.
- Actions: `status, list, read, write, undo, shell, open, screenshot, notify, web, browser, patch`.
- Defaults are closed: shell matches an allow-list and refuses destructive patterns, writes stay inside
  `--root`, `.env` / keys / `.ssh` paths are refused, tokens expire after 24h, pairing is rate-limited.

## Preserved behaviour
Keyboard 1–4 / Space / S / Esc, localStorage keys (`ella.voice.v1`, `ella.memory.v1`, `ella.brain.v1`,
`ella.audit.v1`, `ella.guard.v1`, `ella.session.v1`, `ella.bridge.v1`, `ella.desk.v1`, `ella.upgrades.v1`),
and the fallback chain ElevenLabs → MiniMax → Cartesia → OpenAI → Local → browser.

## Cutover
Every phase lands on `feat/ella-voice-and-hud` and is reviewed before merge; main stays servable.
Settings changes are additive — unknown keys are ignored by `load()`.

## Rollback
`git reset --hard 5bb4045` (HUD markup only) or revert the phase commit.
Settings live in localStorage only, so a rollback never loses user data beyond that browser profile.

## Verification used here
`node --check` on every `js/*.js`, `bridge/*.js`, `sw.js`; `/tmp/ella45-check.js` (44 assertions) for planner,
guard, TELEGRAM-free helpers and bridge shape; browser check of `tmp-desk.html` (a copy of index.html without
`app.js`, with the boot screen hidden and a tab-switch stub) because the full HUD crashes the headless renderer.
Push from this workspace fails with 403: the Vault GitHub token has no write access to `inamulhaqhere/ELLA`.
