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
| Internet (client) | `js/web.js` | key-less search (Wikipedia + DuckDuckGo, CORS-open), page read, AUTO/ALWAYS/OFF |
| Internet (server) | `server/websearch.py` | same search/read server-side; feeds research and the `web_search` tool |
| Chat loop | `server/chat.py` | one turn: persona, recall, facts, cache, spend, health |
| State | `server/state.py` | `kv(ns,key,value,updated)`: desk layout, memory mirror, settings |
| Ops | `server/ops.py` | recall, cache, ledger, health, rate limit, forecast, entities, decay, digest, secrets |
| Scheduler | `server/scheduler.py` | cron, jobs + runs, triggers, reminders (`agents.run` only) |
| Documents | `server/docs.py` | docx/xlsx/pptx, csv/html/md |
| Push | `server/push.py` | P-256 VAPID, subscriptions, queue |
| Client ops | `js/evolve.js` | TTS cache, barge-in, secret guard, offline queue, ops panel, PWA |
| Her hands | `server/pc.py`, `server/pcintent.py`, `js/pc.js` | 54 machine actions, spoken grammar, permission tiers, audit |

## Her hands (PC control)

- Tiers: `safe` runs at once; `confirm`/`danger` need a one-use token (120 s) from
  `pc.preview`/`pc.approve`. `always` (var/pc-policy.json) skips the question for
  `confirm` only — danger always asks. Every attempt lands in var/pc-audit.jsonl.
- `/api/pc/*` guards itself: loopback only, or `x-ella-pc: $ELLA_PC_TOKEN`. It is
  therefore listed in `security.is_public` and needs no pairing scope.
- A failed action is spoken as `Nahi ho paya — <reason>`, never as success.
- `js/pc.js` runs `ELLA.pc.tryVoice(text)` from `js/app.js` before skills/hands;
  unmatched sentences fall through to chat untouched.

## Voice providers

Server chain in `server/tts.py`; the panel's own-key chain in `js/voice.js`.
Google AI Studio (Gemini TTS) is in both; the key is read from `GEMINI_API_KEY`,
`GOOGLE_API_KEY` or `ELLA_GEMINI_KEY`. Panel-side Gemini returns raw PCM wrapped
into WAV by `pcm16ToWav`.

## Routing (static app)

- `js/brain.js`: `ELLA.api.probe()` → server up and `preferServer` (default) → `POST /api/chat/stream`;
  the server builds persona and injects recall/facts. Any failure falls through to local → cloud.
- Before the model call `js/brain.js` asks `ELLA.web.shouldSearch(text)`; a hit runs
  `ELLA.web.brief()` and the results are pasted into the system message with their URLs.
  Mode lives in localStorage `ella.web.v1` (`auto` default). A failed lookup never blocks the turn.
- History sent to a model is the last 6 turns, each clipped to 1200 chars (latency).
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

## Provider chain (latency)

- One keep-alive `httpx.AsyncClient` for the process (`providers._client()`): no TCP/TLS
  handshake per turn. `providers.aclose()` on shutdown.
- `providers.fastest_first()` leads with the provider that answered fastest in the last 60
  recorded turns; declared order stands until something is measured.
- Every attempt is bounded by `asyncio.wait_for(..., timeout)`; a hung provider is skipped
  and the next one answers, with the timeout named in `Reply.attempts`.

## API surface (`server/app.py`)

- `/api/chat`, `/api/chat/stream` — `{text, history}` or HUD `{messages}`; persona + recall +
  cache + ledger + health; SSE `{delta}` … `{provider, cached}`, `[DONE]`
- `/api/persona`; `/api/state`, `/api/state/{ns}`, `/api/state/{ns}/{key}` GET/PUT/DELETE (200 KB cap)
- `/api/web/search?q=&limit=`, `/api/web/read?url=` — key-less internet, same engine as the tool
- `/api/pc/{status,capabilities,intent,run,approve,allow,audit,timers}` — her hands (loopback only)
- `/api/ops/{digest,spend,health,entities,cache,recall,citations,secrets}`
- `/api/docs/ingest`; `/api/jobs` (+ toggle, DELETE),

## Windows installer

- `.github/workflows/windows-installer.yml` → `ELLA_<version>_x64-setup.exe` (Tauri NSIS).
- `desktop/sidecar.spec` bundles `server/*` plus the classic panel (`index.html`, `js`,
  `css`, `icons`) so `/` works inside the frozen app; window opens at `/`, tray switches
  panel/HUD. `scripts/ella_server.py` no longer sets `ELLA_SERVE_DIST=1`.
- Not built in this workspace (no Rust toolchain or display): the first local
  `npx tauri build` may need a version bump.
