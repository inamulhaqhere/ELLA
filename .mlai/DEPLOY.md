# ELLA — phases, cutover, rollback

Single-page static app: `index.html` + `css/app.css` + `js/{widgets,voice,avatar,brain,bridge,tasks,app}.js`.
No build step, no backend. Serve the folder with any static server (the preview serves it on :3000).
`bridge/ella-bridge.js` is the only server: a zero-dependency Node agent you run yourself.

## Phases (one in flight at a time; each ships only when it builds and its smoke run passes)

| Phase | Content | Done when |
|---|---|---|
| 0 Shell | HUD markup, CSS system, live canvases | tabs switch, no 404s, 390→1440 clean |
| 1 Face + voice | avatar, 5-provider voice chain, emotions, streaming TTS | talk → answers out loud, lips match |
| 2 Brain | local/cloud router, streaming, memory store + local embeddings | short ask answers locally, memory survives reload |
| 3 Guardrails | capability scopes, audit, kill switch, undo | destructive action stops, audit shows both |
| 4 Awareness | ambient loop, nudges, screen vision | bios/clock/battery real values, nudge cap enforced |
| 5 Everywhere | BroadcastChannel handoff, LAN pairing via the bridge | session continues in a second window / on the phone |

## Bridge

```
node bridge/ella-bridge.js            # 127.0.0.1:7842, prints a 6-digit code
node bridge/ella-bridge.js --lan      # reachable from the phone on the same wifi
node bridge/ella-bridge.js --root ~/projects --no-shell
```

- Pair: `POST /pair {code}` → token; every later call is `POST /action {token, action, args}`.
- Actions: `status, list, read, write, undo, shell, open, screenshot, notify`.
- Defaults are closed: shell matches an allow-list and refuses destructive patterns, writes stay inside
  `--root`, `.env` / keys / `.ssh` paths are refused, tokens expire after 24h, pairing is rate-limited.
- The HUD (`js/bridge.js`) checks `brain.guard` before calling and writes every call to the audit.
- `js/tasks.js` plans an outcome into ≤5 steps and runs them through the same door; writes/opens ask first.
- https pages cannot call `http://127.0.0.1` (mixed content): use the HUD over http locally or a tunnel.

## Preserved behaviour
Keyboard 1–4 / Space / S / Esc, localStorage keys (`ella.voice.v1`, `ella.memory.v1`, `ella.brain.v1`,
`ella.audit.v1`, `ella.guard.v1`, `ella.session.v1`, `ella.bridge.v1`), and the fallback chain
ElevenLabs → MiniMax → Cartesia → OpenAI → Local → browser.

## Cutover
Every phase lands on a branch (`feat/ella-voice-and-hud`) and is reviewed before merge; main stays
servable at all times. Settings changes are additive — unknown keys are ignored by `load()`.

## Rollback
`git reset --hard 5bb4045` (workspace starting point, HUD markup only) or revert the phase commit.
Settings live in localStorage only, so a rollback never loses user data beyond that browser profile.

## Verification used here
`node --check js/*.js bridge/*.js sw.js`; headless node harnesses for the text normaliser, character
presets, `characterForHour()`, memory embeddings and the planner/guard path; bridge smoke over curl
(pair, write/read, outside-root refused, destructive refused, bad token 401).
Browser checks do not render in this sandbox (preview host answers 403); that pass is manual.
