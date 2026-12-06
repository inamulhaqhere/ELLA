# ELLA — phases, cutover, rollback

Static app: `index.html` + `css/app.css` + `js/*.js`, no build step.
`npm start` runs FastAPI, which serves that app at `/` and `/app` (plus `/js`, `/css`,
`/icons`, `/assets`, `/sw.js`, `/manifest`), so app and `/api` share an origin. Under a
plain static server `js/api.js` gets no `/healthz`, so the app runs offline (local brain +
Node bridge). React HUD: `web/`, built by `npm run build`, served at `/hud/`.

## Layers

| Layer | Files | Owns |
|---|---|---|
| Static app | `index.html`, `js/*.js` | panel, desk, voice, hands |
| API client | `js/api.js` | probe `/healthz`, chat + stream, `/api/state` KV, server TTS |
| Chat loop | `server/chat.py` | one turn: persona, recall, facts, cache, spend, health |
| State | `server/state.py` | `kv(ns,key,value,updated)`: desk layout, memory mirror, settings |
| Ops | `server/ops.py` | recall, cache, ledger, health, rate limit, forecast, entities, decay, digest, secrets |
| Scheduler | `server/scheduler.py` | cron, jobs + runs, triggers, reminders (`agents.run` only) |
| Documents | `server/docs.py` | docx/xlsx/pptx, csv/html/md |
| Push | `server/push.py` | P-256 VAPID, subscriptions, queue |
| Client ops | `js/evolve.js` | TTS cache, barge-in, secret guard, offline queue, ops panel, PWA |

## Routing (static app)

- `js/brain.js`: `ELLA.api.probe()` → server up and `preferServer` (default) → `POST /api/chat/stream`;
  the server builds persona and injects recall/facts. Any failure falls through to local → cloud.
- `js/voice.js` has a `server` provider via `POST /api/tts`; chain stays
  ElevenLabs → MiniMax → Cartesia → OpenAI → Local → browser.
- `js/desk.js` mirrors layout to `desk/layout`, hydrates from it when localStorage is empty.
  `js/brain.js` mirrors memory to `memory/brain` the same way.

## Voice (HUD)

- `server/tts.py` chain ElevenLabs → MiniMax; keys only in env `ELLA_ELEVEN_KEY`,
  `ELLA_ELEVEN_VOICE`, `ELLA_MINIMAX_KEY`, `ELLA_MINIMAX_GROUP`, `ELLA_MINIMAX_VOICE`.
- Presets `night / warm / studio / playful`; hour names `dawn / day / evening` alias onto them.
- `POST /api/tts {text, style}` → mp3, `X-Ella-Provider`; `503` with no key. `GET /api/tts/status`.
- `web/src/voice.ts`: clauses, per-clause gain/rate, compressor, prefetch, browser fallback.
- `js/evolve.js` caches clauses in Cache API `ella-tts-v1`; barge-in via `ella.evolve.barge`.

## API surface (`server/app.py`)

- `/api/chat`, `/api/chat/stream` — `{text, history}` or HUD `{messages}`; persona + recall +
  cache + ledger + health; SSE `{delta}` … `{provider, cached}`, `[DONE]`
- `/api/persona`; `/api/state`, `/api/state/{ns}`, `/api/state/{ns}/{key}` GET/PUT/DELETE (200 KB cap)
- `/api/ops/{digest,spend,health,entities,cache,recall,citations,secrets}`
- `/api/docs/ingest`; `/api/jobs` (+ toggle, DELETE), `/api/remind`, `/api/triggers` (+ `/fire`)
- `/api/push/{key,subscribe,pending,ack,notify}`; `/api/agents/chain`, `/api/agents/resume`

## Bridge actions (`bridge/local.js`)

`index`, `search_files`, `read_file`, `clip`, `windows`, `focus`, `keys`, `ocr`, `mcp`,
`tokens`, `revoke`, `revoke_all`. `windows`/`focus`/`keys` are Windows-only; `ocr` needs `tesseract`.

## Phases (one in flight; ships only when it builds and its smoke run passes)

| Phase | Content | Done when |
|---|---|---|
| 0 Shell | markup, CSS, canvases | tabs switch, no 404s, 390→1440 clean |
| 1 Face + voice | avatar core, voice chain, emotions, streaming TTS | talk → answers aloud |
| 2 Brain | local/cloud router, streaming, memory | short ask local, memory survives reload |
| 3 Guardrails | scopes, audit, kill switch, undo | destructive action stops, audit shows both |
| 4 Awareness | ambient loop, nudges, screen vision | real values, nudge cap enforced |
| 5 Everywhere | BroadcastChannel handoff, LAN pairing | session continues on phone |
| 6 Desk | glass cards, captions, pills, 25 systems | DESK clean 390→1280 |
| 7 HUD | FastAPI + WS + SQLite, React Bento | protocol test passes, HUD clean 390/768/1440 |
| 8 Ops | recall, cache, ledger, scheduler, push, docs | `/api/ops/*` answer, a job runs and reschedules |
| 9 One app (A) | `/`, `/app`, `/api/chat`, `/api/state`, `js/api.js`, server voice, desk/memory mirror | served by server, `/healthz` 200, turn streams then replays `cached: true`, desk survives cache clear |

Next: B security (token, CORS, scopes, pairing), C native tool calling + critic + budget,
D real embeddings (sqlite-vec), E server STT + wake word + VAD, F signed installer + auto-update.

## Preserved behaviour

Keys 1–4 / Space / S / Esc; localStorage `ella.{voice,memory,brain,audit,guard,session,bridge,desk,upgrades}.v1`,
`ella.evolve.*`, new `ella.api.v1` (`{base, token, preferServer}`). Settings are additive.

## Cutover / rollback

Lands on `feat/ella-voice-and-hud`, reviewed before merge; main stays servable.
Rollback: revert the phase commit, or turn the server path off with
`ELLA.api.config({preferServer:false})`. `kv` is `CREATE TABLE IF NOT EXISTS`, so an older
server ignores it; localStorage remains the fallback copy.

## Verification used here

`python -m pytest -q` (38 tests incl. phase A), `npm run build`, `node --check` on `js/*.js`
and `sw.js`. `node --check bridge/*.js` fails on HEAD too (`"type": "module"` + CommonJS with a
top-level `return`); copy to `.cjs` first. CI does this. Browser run on :3000 at 390/768/1440.
Not verified: live provider/voice keys, push against a real service, Windows-only bridge actions.
The chat loop was proved with a stubbed `providers.stream` (stream, then `cached: true` replay).
