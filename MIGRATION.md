# ELLA — migration and modernisation record

What this app is, what was modernised, in what order, what must survive, and how to
undo any single step. Phase plan and the wider product roadmap live in `PHASES.md`;
this file is the migration ledger.

## Inventory before the work started

| Surface | State |
|---|---|
| Runtime | Browser only. Static files, no build step, no bundler, no package.json, no dependencies. |
| Framework | None (vanilla ES2020, plain `<script>` tags). Nothing to codemod. |
| Modules | `index.html` + `css/app.css` + `js/{widgets,voice,avatar,brain,app}.js`. |
| Backend | None. Optional outbound calls: user's voice provider, user's model endpoint. |
| State | Browser `localStorage` only, seven `ella.*` keys. |
| Tests | None existed. Characterisation checks were added as pure functions were extracted. |

No database, so no dual-write or backfill step applies: state is additive-only in the
browser profile and a release is a file swap.

## Migration order (one axis at a time)

1. **Runtime surface** — the app was inert (`index.html` referenced three missing files).
   Rebuilt shell first, so every later step had a working app to fall back to.
2. **Feature surface, voice** — replaced the single browser-voice path with a provider
   chain, then prosody, then timing. Each step ships behind the same `speak()` API.
3. **Behaviour fidelity** — mouth shapes and pitch moved from one global value per reply
   to per-clause and per-phoneme values, with the old behaviour still reachable
   (`humanise: false` disables contour, inhale and jitter).

## Ledger

| Commit | What changed | Rollback |
|---|---|---|
| `f5c1963` | Shell rebuilt: HUD markup, CSS system, canvases (feeds, radar, emblem, wave, LED pad), avatar panel | `git reset --hard 5bb4045` |
| `8c4d55b` | Stable idle waveform; honest provider badge instead of a fake "online" | revert `8c4d55b` |
| `c0e1189` | Provider chain (ElevenLabs → MiniMax → Cartesia → OpenAI → Local TTS → browser); code-aware speech; per-sentence emotion; voice picker | revert `c0e1189` |
| `8a7f396` | Character presets, thinking acknowledgement, room tone bed | revert `8a7f396` |
| `8f7a185` | Sentence prefetch, clock-driven mood, replay last line | revert `8f7a185` |
| `25087ae` | Per-emotion output level, compressor, soft barge-in | revert `25087ae` |
| `84d7937` | This ledger, phase plan, preserved behaviour | revert `84d7937` |
| `a8d6db5` | Vowel-driven mouth width, `progress()` from the engine, barge-in needs 2+ words | `git reset --hard 84d7937` |
| `4d857f3` | Clause pitch contour, synthesised inhale, bilabial timing fix | `git reset --hard a8d6db5` |
| `9a32d19` | Per-clause loudness ramp (`clauseGain`, `setClauseLevel`) | `git reset --hard 478fd6b` |
| `ee8c989` | Portrait face, speech-to-speech, pairing, vision, recall, skills, missions, telemetry, Tauri tray | `git reset --hard 2cc6af3` |
| `5d20d37` | Hidden-tab wake clock, punctuation-driven pauses, `intensityArc` energy curve, hash-based `wobble` instead of `Math.random`, cache key per clause | `git reset --hard 2cc6af3` |
| `df20360` | Holographic voice-locked core replaces the photo/vector face; `voice.bins` spectrum; avatar.js, portrait.js and the portrait asset removed | `git reset --hard e9852d0` |
| `601ef00` | Hands: `web` search/fetch, `browser` over Chrome DevTools, `patch` self-edit with a syntax gate and undo; CDP client in `bridge/cdp.js` | `git reset --hard 056cc01` |
| (local, uncommitted) | Model ladder: a 429/404 on one model moves to the next free model instead of ending the turn, and the turn is recorded (`server/providers.py`) | `git checkout -- server/providers.py && rm tests/test_model_ladder.py` |
| (local, uncommitted) | Free-model discovery: saved keys list their models with free ones marked, pick stores the model env (`server/keymodels.py` + `/api/keys/models`) | `git checkout -- server/app.py server/keys.py js/keys.js css/app.css web/src/components/Systems.tsx web/src/index.css && rm server/keymodels.py tests/test_keymodels.py` |

### Model ladder phase (local, uncommitted)

One good answer, then `429 quota` ended the turn — Google's free tier is per model
per minute, and a retired name (404) did the same. The page then answered from its own
browser brain, which is why the server reported "no model call has ever reached the
server" while she was clearly talking: those turns never touched `/api`.

- `server/providers.py` — `_model_ladder()`: Google tries the configured model, then
  `GEMINI_FALLBACKS` (`gemini-flash-lite-latest`, `gemini-2.5-flash-lite`,
  `gemini-3.1-flash-lite`), overridable with `ELLA_GEMINI_FALLBACKS=a,b`. `chat()`
  loops models before giving up, so a 429 or a retired name moves down the ladder
  instead of ending the turn. The model that answered is the one in the ledger.
- Other providers keep one model: no invented fallbacks where none were verified.

Preserved exactly: `Reply` shape, `attempts` reasons, `why()` normalisation,
`RETRIES`/backoff, the empty-reply contract (the caller raises, chat() never invents
text), and `stream()`'s fall-through to `chat()` for Gemini.

Rollback: `git checkout -- server/providers.py && rm tests/test_model_ladder.py`.

Verification: `pytest -q` 315 passed; live on :3000 with `ELLA_GEMINI_MODEL=gemini-2.5-flash`
(retired) — the turn answered on `gemini-flash-lite-latest` with the 404 kept in
`attempts`, and `/api/selftest` then reported `turns — 3 recent model call(s)`.

### Turn ledger phase (local, uncommitted) — current

The self test called a cached answer "no turn has ever reached the server", and a 429 was
retried three times on the same model before the ladder moved on — a dead turn took ~54 s
and spent the minute's quota.

- `server/ops.py` — `turn_seen(db, text, provider, cached)` / `turn_last(db)` keep an
  arrival count in the kv table (`ops/chat_turn`), so a cache hit and a restart both keep
  the proof. Bookkeeping failures never fail a turn.
- `server/chat.py` — `answer()` and `stream_answer()` record the arrival, once on the cache
  hit (marked `cached`) and once before the model call.
- `server/selftest.py`, `server/app.py` — `run(..., db=)` reads it: `turns` is ok when the
  ledger has model calls *or* a turn arrived, and says which. Rollback: drop the `db=`
  argument; the check falls back to the ledger only.
- `server/providers.py` — a 429 breaks out of the attempt loop immediately, so the next
  model on the ladder is tried instead of sleeping and re-asking the refused one.
- 3 new tests (`tests/test_selftest.py`, `tests/test_model_ladder.py`).

Rollback: `git revert` this commit; no schema change was made.

### Free-model discovery phase (local, uncommitted) — current

Saving a key used to answer only "saved", so a retired model name (`gemini-2.5-flash`
→ 404), a paid-only pick and a working one looked identical. This phase adds one
read-only question the panel can ask after a paste.

- `server/keymodels.py` — `models_for(key_env)` asks the vendor's own listing with the
  saved key and marks free ones: OpenRouter `pricing.prompt == pricing.completion == 0`,
  Google flash/lite/gemma, Groq and Mistral free tier, OpenAI/Anthropic/DeepSeek listed
  but none free, Ollama local. 5-minute in-memory cache; a dead lookup returns the
  static fallback list with `fallback: true` and the vendor's reason in `detail`.
- `server/app.py` — `GET /api/keys/models?name=<KEY_ENV>`; `POST /api/keys/model
  {name, value}` stores the pick in the provider's model env, so the chip is what she
  calls, not a decoration.
- `server/keys.py` — provider model envs (`ELLA_GEMINI_MODEL` …) become loadable and
  writable (`_model_envs()`) without adding an editor row per provider; `slot()` now
  carries `provider`, `model_env`, `model`.
- `js/keys.js`, `css/app.css`, `web/src/components/Systems.tsx`, `web/src/index.css` —
  FREE MODELS button and chips under every brain key (and every connector sharing one).

Preserved exactly: `POST /api/keys` and `/api/keys/test` shapes, the catalogue's slot
list and groups, `var/keys.json` format (a model pick is stored like any other value),
the existing env-precedence rules (`keys.load()` still overrides the environment).

Rollback: `git checkout -- server/app.py server/keys.py js/keys.js css/app.css
web/src/components/Systems.tsx web/src/index.css && rm server/keymodels.py
tests/test_keymodels.py`. No schema, no data, no deploy; the old server ignores the
extra model env values if the UI is rolled back alone.

Verification: full `pytest -q` 310 passed (302 before this phase, 8 new in
`tests/test_keymodels.py`); `npm run build` (HUD) passed; `node --check js/keys.js`;
live `GET /api/keys/models` against the real Google key returned flash/lite/gemma as
free and pro as paid, and `POST /api/keys/model` returned
`{"model_env":"ELLA_GEMINI_MODEL","model":"gemini-3.5-flash"}`.

### Voice delivery phase (`eef91c9`) — current

Order: confirm provider fields from vendor docs → server request shape → client tag vocabulary
→ tests. No runtime or framework change; the browser floor and `speak()` are untouched.

| Step | What changed | Preserved | Rollback |
|---|---|---|---|
| 1 | ElevenLabs per-clause `previous_text`/`next_text` (skipped on v3/v4, which reject them); `ELLA_ELEVEN_LANGUAGE`, `ELLA_ELEVEN_NORMALIZE` | provider order, browser speech floor | revert `eef91c9` |
| 2 | MiniMax `voice_modify` + emotion from its real enum (`neutral` never sent); `whisper` only on speech-2.6/2.8 | same `/api/tts` contract and 503 without a key | revert `eef91c9` |
| 3 | Audio tags kept only for v3/v4, stripped everywhere else, on both the server and the browser path | `speak()` signature, `ella.voice.v1` shape | revert `eef91c9` |
| 4 | MiniMax interjections: bracketed tags become `(sighs)`/`(chuckle)` on speech-2.8, dropped elsewhere; `text_normalization_mode` basic by default, `ELLA_MINIMAX_NORMALIZE=quality` opt-in | `/api/tts` bytes contract, emotion enum rule from step 2 | revert `4a26804` |
| 5 | Browser path sends and translates the same tags for its direct MiniMax call on 2.8 | browser speech floor when a key is absent | revert `4a26804` |
| 6 | `/api/tts` takes `previous`/`next` (600 chars each) and hands them to the provider as `Context`, so the one-clause POST path conditions on its neighbours like the stream path | request shape without them: absent fields mean no context, exactly as before | revert this commit |
| 7 | `js/api.js` + `js/voice.js` send the neighbouring clauses with every clause | per-clause prosody, provider order | revert this commit |
| 8 | HUD `web/src/voice.ts`: per-clause delivery (pace/pitch/intensity/breath from the character and the clause's arc), neighbours sent, and a punctuation-derived pause between clauses instead of clips butted together | browser speech floor, mute/stop, prefetch | revert this commit |
| 9 | Per-clause emotion reaches the providers: the app's own names (`seductive`, `caring`, `apologetic`…) are translated by `EMOTION_MAP` into a MiniMax emotion plus a stability/style nudge, and the clause's feeling leads the preset's list | preset mood for an unmarked clause, provider order, cache key (emotion is part of `Delivery`) | revert this commit |
| 10 | HUD plays a generated inhale into the pause at a sentence end, scaled by the clause's `breath`, instead of a bare silence | comma pauses stay silent; the classic panel's own breath is untouched | revert this commit |
| 11 | The audio cache key carries the clause emotion, so the same words said two ways are two takes instead of one replay | cache hits for identical deliveries, disk cache format | revert this commit |
| 12 | `server/persona.py` teaches the voice markup the chain already implements (one tag per reply, only where a person would show it); the browser voices no longer read a tag out loud (`spokenText` in `js/voice.js`, `speaksAloud` in `web/src/voice.ts`) | prompts for models that ignore tags (they just get a short rule), server-side stripping, classic panel prosody | revert this commit |
| 13 | A clause that arrives without a feeling gets one read from its words (`infer_emotion`): Hinglish and English cues, two-point floor; a client-sent emotion still wins | explicit emotion from a client, neutral text stays on the preset | revert this commit |
| 14 | `synthesize_stream` shapes each clause (`clause_delivery`): question lifts, closing line settles and slows, last clause breathes more, feeling inferred per clause; same rules as the HUD's `contour()` | client-sent pace/pitch/breath as the base value, neighbour context, stream frame format | revert this commit |
| 15 | `js/api.js` converts the panel's pitch ratio (−1..1) into the semitones `Delivery.pitch` means, clamped to ±6 — before this every lift was a fraction of a semitone | HUD path (already semitones), direct ElevenLabs/MiniMax calls from the panel | revert this commit |
| 16 | The classic panel locks the provider that spoke the first clause: a later failure drops to the phone's own voice instead of handing the rest of the reply to another vendor mid-answer | provider order for a new reply, prefetch, HUD (speaks clause by clause through the server) | revert this commit |
| 17 | The HUD stops speaking the moment a word of yours is recognised (barge-in); before this she only stopped when a new line started | wake-word listening with no transcript (she keeps talking), mute/stop, classic panel's own barge-in | revert this commit |
| 18 | HUD phone layout: labels under 12 px raised to 9.5–11 px, the source and screens buttons no longer print both their long and short label, and the top bar wraps instead of pressing into the status pill | desktop/tablet widths (labels unchanged), the classic panel | revert this commit |
| 19 | The classic panel's own-key ElevenLabs call sends `previous_text`/`next_text` like the server path (skipped for eleven_v3/v4, which reject neighbours) | server path, MiniMax direct path | revert this commit |
| 20 | `spoken_short` cuts at a whole word (and drops trailing `, ; :`) when no sentence end is in reach; before this a long reply could end mid-syllable ("…and the repor…") | short replies (untouched), sentence-end trimming | revert this commit |
| 21 | `js/voice.js` EMOTION_WORDS carries the same Hinglish cues as `server/tts.py`; a parity test fails if the two lists drift | English cues, scoring threshold | revert this commit |
| 22 | Sentence splitting knows the Urdu full stop `۔` and the Devanagari danda `।` in `server/tts.py`, `js/voice.js` and `web/src/voice.ts`; before this an Urdu-script reply was one long clause with no pauses | Latin punctuation, streaming frames, chunk limits | revert this commit |
| 23 | `js/voice.js` KNOWN_TAGS carries all 29 tags `server/tts.py` supports (seven were missing, so `[long pause]` would be read out loud); a parity test pins panel and HUD lists to the server's set | tag injection for tag-capable models, stripping for the rest | revert this commit |
| 24 | `/api/tts/stream` takes `emotion` (lowercased, 24 chars) like the POST route, so a streaming reply can be told how a line feels | callers that send no emotion (preset/inference still apply), frame format | revert this commit |
| 25 | The clause drift now rides on tempo as well as the note: MiniMax and the Gemini direction round pitch to whole semitones, so a drift under half a semitone reached no provider and two plain clauses arrived at the same speed | client-sent pace as the base value, pitch semantics (still semitones), cache key (pace is in it) | revert this commit |
| 26 | ElevenLabs v3/v4 get only the settings that model acts on — stability snapped to its tuned 0.0/0.5/1.0, no `style`, `speed` or `use_speaker_boost` (accepted and ignored on those models, and an in-between stability read as neither) | v2 bodies unchanged, tag handling, stitching rule from step 1 | revert this commit |
| 27 | A free ElevenLabs plan answers `402 paid_plan_required` for a library voice, and the long-standing default (`21m00Tcm4TlvDq8ikWAM`) is one — so the provider was lost on every turn. The request retries once on the premade voice that fits the character (verified live: 502 → 200 mp3) and remembers it per key | provider order, `/api/tts` bytes contract, a 402 for another reason still fails, `/api/tts/status` gains `eleven_voice` | revert this commit |
| 28 | The streamed voice no longer stops after twelve clauses in silence: `stream_clauses` keeps every clause up to `STREAM_CHARS` (1600 characters) and the last frame carries `cut: true` when a very long answer is clipped, which `js/api.js` passes on | POST `/api/tts` (single clause, unchanged), frame shape for callers that ignore `cut`, clause delivery | revert this commit |
| 29 | The speech cache key carries the model and voice that will say the line (`voice_signature`): keyed on the provider name alone, switching `ELLA_ELEVEN_MODEL`/voice or moving to a premade voice replayed an old recording in the old voice | delivery values already in the key, disk and memory cache layout (keys are opaque hashes), provider order | revert this commit |
| 30 | Gemini's direction prompt now carries the clause lift (a question rises, a closing line settles); before, every clause of a reply got the same wording, so both were read alike. Same rule in `js/voice.js` for the panel's own Google key | Gemini request body shape, a neutral clause still sends no direction, MiniMax/ElevenLabs paths | revert this commit |
| 31 | The provider that spoke the first clause speaks the rest of the reply (`synthesize(prefer=...)`): a hiccup mid-answer used to hand the next clause to another provider and change her voice mid-sentence | provider order when `prefer` is empty, cache (still per provider), fallback to the normal chain when the preferred one fails | revert this commit |
| 32 | Every supported tag and inferred feeling has wording for Gemini's prompt (`GEMINI_DIRECTIONS` complete, a coverage test holds it): a feeling with no entry was silently dropped, so "[chuckles]" read flat on the Gemini voice | wording only; the prompt shape, a plain read and the other providers are unchanged | revert this commit |
| 33 | `/api/selftest` gains `voice_prosody`: the pace and pitch of a sample three-clause reply, with a pass when the drift differs and the question lifts — the shaping rules were invisible, so a regression could flatten the voice silently | the check list gains one entry (pages that print ids), no network call and no key needed | revert this commit |
| 34 | The HUD plays server audio at its own rate (1): `/api/tts` already synthesises the clause at `delivery.pace`, so playing it again at `c.rate` slowed every clause twice and dragged the pitch down with it — the browser voice still shapes itself from `c.rate` | pause/gain contour, the browser fallback path, the panel (it never used playbackRate) | revert this commit |
| 35 | A failed clause backs the HUD off the server voice for 30 s (doubling to 5 min) instead of latching the browser's robotic voice on for the whole session; one successful clause resets it | first-word latency when no server runs (one failed request per back-off window), `serverSpoke`/`serverFailed` states | revert this commit |
| 36 | The in-memory speech cache evicts the least-used line: the `_CACHE[key] = hit` touch reinserted at the end, but eviction took the first *inserted* key, so the cold line that just came off disk pushed the warm line she says every night out of memory | cache size, disk cache and keys, spoken output | revert this commit |
| 37 | A question closed by a quote or bracket (`"Aa jao?"`, `(Aa jao?)`) keeps its lift and its pause: the mark checks read the last character, saw `"`, and spoke it flat. `spoken_tail` in `server/tts.py` and the same strip in `web/src/voice.ts`; the panel already stripped | mark detection only; clause splitting, pauses for plain clauses, the panel | revert this commit |
| 38 | Measured, no change: the Gemini direction really carries pace. Same sentence, live key — pace 1.0 took 3.93 s, 0.75 took 4.53 s (asked 1.33×, got 1.15×), 1.3 took 3.13 s (asked 0.77×, got 0.80×); a stronger "stretching the vowels" wording overshot to 1.59×, so the existing wording stays | the direction wording, provider order | revert this commit |
| 39 | A markdown table is no longer read aloud pipe by pipe: the separator row goes silent and a data row becomes its cells, comma-separated (`speakable` and the panel's `spokenText`) | prose, lists, code blocks, URLs — all unchanged; only lines that open and close with a pipe | revert this commit |
| 40 | Sadness and good news now reach the voice in Hinglish: `sad` and `happy` cues ("udaasi", "bura laga", "khushkhabri"), an `EMOTION_MAP` profile each (MiniMax sad/happy, stability and style deltas) and matching panel profiles — before, both feelings were read in her ordinary voice | emotions that already had cues, a neutral line (still inferred as none), the parity test between the two cue lists | revert this commit |
| 41 | The HUD hears every feeling the server does: `web/src/voice.ts` carried an English-only word list, so "udaasi", "jaan", "zabardast" and friends never shaped the phone's voice at all; the list now matches the panel's and a test pins server cues ⊆ HUD words | the panel's own list (it also has extras), the server's inference, a neutral clause (still none) | revert this commit |
| 42 | Keys → her keys carries a "Hear it" row: one tap says a short Hinglish line in each mood (seductive, warm, playful, sad, focused) through the real chain, `autoEmotion` off so the tapped mood is the one spoken; it shows even when the server is down, so the browser voice can be tried | keys saving, the voice tab, a reply's own emotion (untouched), the static panel without a server (row visible, browser voice) | revert this commit |
| 43 | `!` is no longer shaped as a full stop: `clause_delivery` lifts an exclamation (`+0.9` vs a question's `+1.2`) and quickens it, and an excited last clause keeps its energy instead of settling (measured: "Chalo shuru karte hain!" `+0.87 / pace 1.024` where the same line with `.` settles at `-0.59 / 0.898`). `js/voice.js` (`clausePitchOffset`, `shape` decay, `clauseGain`) and `web/src/voice.ts` (`EXCLAIM_END`, contour gain/rate/pitch/arc, a 260 ms run-on pause) carry the same rule | every question/statement contour, the closing-line settle for a `.` end, emotion inference (unchanged), the panel and HUD loading without a server | revert this commit |
| 44 | `tts.clauses` breaks at the marks a person stops at beyond a full stop — `; ؛` and the dash `— –` always, `: ：` only when a space follows — so a spoken list gets its own beat per item instead of one flat long clause; `web/src/voice.ts` `CLAUSE_PARTS` + the sentence regex carry the same marks and `SOFT_END` gains `:：—–`, so a dash or colon clause gets the 180 ms soft pause. A dot inside a word (`ella.ai`, `file.txt`, `3.14`) is no longer a sentence end, server and HUD both, so a link is not cut in half | `?`/`!`/`.` sentence splitting, `12:30` and `https:` (no split), Urdu/Hindi `۔ ।` ends, the 220-char limit, HUD clip budget (12 clauses) | revert this commit |
| 45 | Every clause of a reply reached the provider with the same breath, because the panel's `/api/tts/stream` request carries text and style only, so `clause_delivery` kept the base's `breath=0` and `_apply` never moved ElevenLabs' stability or softening. `clause_delivery` now sets a clause's own distance: +0.30 for a trailing `…`, +0.20 for a soft feeling (`SOFT_EMOTIONS`: seductive/caring/sad/apologetic), -0.20 for an excited or pushed one (`PUSHED_EMOTIONS` plus `!`), +0.10 for a short line, +0.12 for the closing line, and a caller's own `breath` is added, not replaced (measured on `night`: breath 0 -> stability 0.320 / softening 0.367, breath 0.6 -> 0.260 / 0.542) | pace and pitch shaping, the panel request shape, the HUD's own breath contour, the closing-line settle, a caller that passes its own breath (still honoured) | revert this commit |
| 46 | The lines ELLA says most when something went wrong — "ghabrao mat", "tension mat lo", "fikr mat", "main hoon na", "koi baat nahi", "ro mat", "honsla", "sambhal jaoge" — had no emotion cue anywhere, so a condolence was read in the same flat voice as a status update. They are now `caring` cues in `server/tts.py` `EMOTION_CUES`, `js/voice.js` `EMOTION_WORDS` and `web/src/voice.ts`, so each one lifts the caring profile and a breath of +0.20 (closer, softer) | the neutral read of an ordinary line (tested: "Mausam aaj theek hai." still infers nothing), the existing caring cues, the cue-parity tests (they now enforce the three lists match) | revert this commit |
| 47 | The HUD split her reply itself and returned the first twelve clauses, so a long answer stopped being spoken part-way with no sign — the same bug fixed on the server in step 30, left in the client. `clauses()` now keeps whole text up to `SPEAK_CHARS = 1600`, the server's own `STREAM_CHARS`, and always keeps the first clause so an over-long one still speaks | the server stream budget and its `cut` flag (unchanged), the HUD's per-clause request shape, the panel path (it never split client-side), a fifteen-clause answer that now reaches its last clause (tested) | revert this commit |
| 48 | The panel has two speaking paths, and they breathed differently: the buffered chain waited `pauseAfter` between clauses, while the ElevenLabs stream scheduled each frame `nextStart` with only 40 ms, so the same reply ran together when streamed and only the buffer path paused at a full stop. `streamEleven` now reads the `clause` text the server puts on every frame and adds `pauseAfter(prevClause, msg.clause)` before the next one starts | the stream's 40 ms minimum start, the buffered path's gap (unchanged), the server frame shape, the caption clock | revert this commit |
| 49 | The cue scorer gives a word of five letters or fewer one point against a threshold of two, so the bare Hinglish words she actually uses — "pyar", "miss", "khush" — never reached a feeling: "Main tumse pyar karti hoon" and "Tumhe bahut miss kar rahi thi" were read in her neutral voice. The phrases are cues now (pyar karti / pyar karta / tumse pyar / miss kar rahi / tumhare bina / dil karta / khush hoon / bahut khush / mazaa aa gaya / dhoka diya / rona aa) in `server/tts.py`, `js/voice.js` and `web/src/voice.ts` | the plain read of "Mausam aaj theek hai." and "File save ho gayi." (tested), the existing short cues, the cue-parity tests, the raising path once a feeling is set | revert this commit |
| 50 | A colon is a lead-in — "Teen cheezein:" announces what follows — but it was shaped exactly like a plain statement and held at comma length (120 ms on the panel, 180 ms on the HUD). `clause_delivery` now lifts a colon clause (`+0.4`, between a statement's `-0.8` and a question's `+1.2`), `js/voice.js` lifts `+0.03` and holds 240 ms, and `web/src/voice.ts` gets `COLON_END`, a 240 ms hold and `+0.4` — split out of `SOFT_END` so a comma keeps its shorter pause | a statement's flat read, the question lift, the comma/semicolon pause, the exclamation rule, the HUD's `SOFT_END` (which the step-44 test now checks together with `COLON_END`) | revert this commit |
| 51 | The streamed path connected each frame to the shared gain node and never set it, while the buffered path called `setClauseLevel` per clause — so a quiet trailing thought played as loud as an excited line when her reply streamed. `streamEleven` now schedules `clauseGain(clause, index, false)` on the level node at each frame's own start time, the same helper the buffered path uses | the buffered path's `setClauseLevel` (unchanged), the emotion gain it also applies (the stream takes only the clause gain, kept inside the existing comment so the contract text is untouched), the clause gap and the 40 ms minimum start | revert this commit |
| 52 | The browser fallback (no provider key answers, or the server is down) set `u.volume = 1` for every clause, so a trailing whisper played as loud as an excited line on that path while the audio paths shaped loudness per clause. `browserSpeak` now takes `clamp((shaped.gain || 1) * emotionGain(shaped.emotion), 0.35, 1)`; rate and pitch shaping are unchanged | the rate/pitch shaping (untouched), the audio paths' gain, the utterance safety timeout, the engine's own volume ceiling (clamped to 1) | revert this commit |
| 53 | The server, the panel and the HUD each shape a clause, and the panel bent its pace on one mark only (an exclamation), so a question or a lead-in ran at a different speed there than on the other two. `shape()` now reads `question`/`lead` and bends `exclaim ? 1.05 : question ? 1.03 : lead ? 0.98 : 1` — the server's own factors — on top of the existing arc, decay and jitter | the exclamation rule (now 1.05 to match the server and HUD, was 1.04), the closing-line decay, `clausePitchOffset`, the panel's provider text and tags | revert this commit |
| 54 | Only the first mark of a run ended a clause, so "Suno..." produced `['Suno.', '.', '.']` and "Tum theek ho?!" produced a lone `!`: each stray mark was sent to the provider and spoken as a separate one-character chunk with its own pause. `clauses()` now folds a marks-only piece into the clause it follows (dropped when there is nothing before it) | the colon/space rule, the dot-inside-a-word rule, the list beats of step 44, the 220-char limit, the HUD splitter (its regex already kept a run together) | revert this commit |
| 55 | Money reached the voice as symbols: "₹500 bache hain" lost its unit and a trailing "5$" lost the sense of the number, because `speakable()` handled `%` and `&` but not currency. `₹`/`€`/`$` now become words after the amount (leading and trailing forms), before any suffix | the percent and ampersand rules, `12:30`/file/url handling, the cache key (it hashes the spoken text, so old entries simply miss) | revert this commit |
| 56 | The symbol sweep of step 55 left the written forms: "Rs 500", "Rs.500" and "INR 250" reached the engine as an abbreviation it spells out or drops. `speakable()` now says them as "500 rupees", word-bounded so a name like "Roshan 500" is untouched | the symbol rule of step 55, `12:30`, file and url handling, capitalisation of other words | revert this commit |
| 57 | The panel's own `splitSentences` took only . ! ? … as sentence ends, so on its buffered and browser paths "Teen cheezein: pehla; doosra — teesra" stayed one long breath while the server (step 44) and the HUD (step 44/50) split it. It now breaks after a semicolon, a dash or a colon before whitespace, masks a colon inside a word or number (12:30, https://) and puts it back, and the comma merge skips a beat on either side so a list is not re-joined | the 60-character merge for commas, the 240/200-character long-sentence cap, the `؟`/`！` normalisation, the server's and HUD's own splitters | revert this commit |
| 58 | The panel shaped a feeling's loudness (`EMOTION_GAIN`: seductive 0.72, caring 0.82, excited 1.05) and the HUD applied none, so her most intimate line was 28% quieter on the desktop and at full level on the phone. `web/src/voice.ts` carries the same table and `contour` multiplies the clause gain by it (both the audio path and the browser fallback, which reads `c.gain`) | the question/exclamation/closing gain steps, the HUD's character delivery, the pause table, the panel's numbers (unchanged) | revert this commit |
| 59 | The panel jitters pace by up to 3% on every line so she is never mechanically identical, and `_cache_key` hashed pace to three decimals — so almost every repeat of a familiar line was a miss and was re-synthesised every time (latency and provider cost), which also undercut the warm-line work of step 35. Pace is bucketed at 0.2 and pitch/breath/intensity at 0.1, which absorbs the jitter while a deliberate difference (a closing line at 0.9, a lift of 0.9, breath 0.5, another emotion) still makes a new recording | the deliberate pace/pitch/breath/emotion differences (tested), the context hash for stitched lines, the voice id in the key, existing disk entries (they simply miss once) | revert this commit |
| 60 | "thak gaye" was the only tired form in the caring cues, so "aaj tum thak lag rahe ho" — how a tired person is usually described — reached the voice neutral, with no caring profile and no breath. "thak lag", "thak rahe" and "thak lage" join the three cue lists; a plain line still infers nothing | the neutral read of an ordinary line (tested), the step-46 comfort cues, the cue-parity tests, the caring profile itself | revert this commit |
| 61 | Her two "hear a mood" preview lines were read flat outside the preview: "Aa jao, raat ho gayi hai… main tumhara intezaar kar rahi hoon." and "Chai bana li hai, baith jao — batao kya chal raha hai?" carry no cue longer than five characters, so neither the seductive nor the caring read was chosen. "intezaar", "raat ho gayi", "baith jao", "chai bana" and "kya chal raha" join the three cue lists | the plain line still infers nothing, the cue-parity test, every earlier cue | revert this commit |
| 62 | A negated feeling word still chose that feeling: "Aaj bahut khushi nahi hai." was delivered as a happy line, "Mujhe pyar nahi chahiye." in her close, low voice. A cue with a negation in the two words beside it now scores nothing (Hinglish puts it after, English before), and a cue ending inside a longer word skips the rest of that word before looking. `mat` is only honoured after the cue, so "aaj mat jao, main khush hoon" stays happy | every earlier cue reads as before, plain positive lines unchanged, panel and HUD carry the same rule | revert this commit |
| 63 | Tiredness and irritation had no cues, so "Main thak gaya hoon." and "Aaj bahut gussa aa raha hai." came back at her full pace and brightness — the two moments a human voice softens. New `tired` (soft: pace 0.86, pitch -0.11, breath 0.75, gain 0.78) and `annoyed` (pushed but clipped: gain 1.02) with Hinglish cues, EMOTION_MAP provider mapping (minimax sad / angry), Gemini directions and HUD gain; the mood row gains TIRED and ANNOYED buttons | plain lines still infer nothing, the negation rule covers the new cues ("Mujhe gussa mat karo." is not annoyed), cue parity between the three scorers | revert this commit |
| 64 | The question lift was a flat 1.2 semitones whatever she was feeling, so a tired or sad question rose like an excited one and the feeling rode on the words alone. Soft feelings lift 0.85 x (1.02 in the HUD), pushed ones 1.45 x (1.74), neutral unchanged; a statement has no question lift to scale and is untouched. Measured: "Kya karun?" tired 0.615 / neutral 0.944 / excited 1.179 | statements identical in every feeling, the question-lift tests from earlier phases | revert this commit |
| 65 | A short cue matched anywhere, so "profile" scored as "file" and "login" as "log" — an account sentence was delivered focused and clipped. A cue of five characters or fewer now has to be its own word (a plural "s" still counts), on the server, the panel and the HUD. The cue lists also gain the spellings people type: "naraz", "afsos", "bura hua", "dil dukha", "bakwas", "jaldi batao/jaldi karo/fatafat", "miss karti/karta", "tumhari yaad", "khushkhabri hai" | plain lines unchanged, the focused/error lines still hit, the negation rule covers the new phrases | revert this commit |
| 66 | "&&" was replaced one ampersand at a time, so a command was spoken "build and and deploy"; and a typed trail of dots ("aa... ... ...") became a string of dots to read or a long silence where a breath belongs. The pair is taken before the single ampersand, and a run of dots (or ellipses) collapses to one "… " — decimals such as 1.5 untouched. Same two rules in spokenText() in js/voice.js | single "&", a lone ellipsis and decimals read as before, URLs, code fences and file extensions unchanged | revert this commit |
| 67 | Every full stop split a clause, so "Mr. Khan" became two — the title spoken alone and a pause in the middle of a name ("Boss, ye kaam Mr. | Khan ne kiya, e.g. | report me likha hai"). A stop after a title, a Latin abbreviation or a middle initial is no longer a sentence end on the server, and the panel and HUD mask those dots before their own split | real sentence ends still split, decimals (1.500, 4.2) untouched, the 12:30 masking and list splitting unchanged | revert this commit |
| 68 | The number rule took one "%" per match, so a doubled sign left the second one behind and she said "100 percent percent-sign". A run of percent signs is one sign before the number is read, on the server and in spokenText() in js/voice.js | a single "%", "20 %" with a space and a decimal (50.5%) read as before | revert this commit |
| 69 | A Google AI Studio key is her brain under its own name: `Provider.aliases` lets `GEMINI_API_KEY` also read `GOOGLE_AI_STUDIO_KEY` (registry, `keys.slot()`/catalog, `keymodels._provider_for`, `/api/keys/test`), `providers.main_id()` and the catalog's `main` say which brain answers first, and `ELLA_LLM_PROVIDER` now leads the chain instead of replacing it, so the others stay as fallback; the panel lists every reachable model as a chip (free ones first, all tappable) and adds MAKE MAIN BRAIN | the single-key env precedence (`keys.load()` still wins), the `/api/keys` and `/api/keys/model` shapes, every existing slot name; a forced provider that has no key still yields an empty chain | revert this commit — no data, schema or config step |
| 70 | A Google AI Studio endpoint is reached at its real route: `cloudBase()` in js/brain.js rewrites generativelanguage.googleapis.com to /v1beta/openai (bare host, /v1beta, a trailing slash all land there), and `cloudModel()` replaces a non-Gemini model name (gpt-4o-mini, claude, llama…) or an empty one with gemini-flash-lite-latest — the model a free AI Studio key answers on; the chat body, image call, router label and the panel hint use both | an OpenAI-compatible endpoint is untouched, /v1 path kept, openrouter.ai still gets /api/v1 | revert this commit |
| 71 | Her ElevenLabs key is read under the name the Vault uses: `tts.eleven_key()` takes ELLA_ELEVEN_KEY first, then ELEVEN_LABS_KEY / ELEVENLABS_API_KEY / ELEVEN_LAB_API_KEY, and `_has`, the synthesis headers, `/api/keys` aliases and the voice test all use it; the panel's untouched default (browser voice) now leads the chain with `server` so it borrows the key the server holds, and a refused voice reports the vendor's own line (“You have 3 credits remaining”) instead of HTTPStatusError | a key saved in the panel still wins, the 402→premade-voice retry and its default voice are unchanged | revert this commit |
| 72 | She can speak in the voice the owner picks, and one spent key no longer ends her voice: `tts.google_key()` also reads GOOGLE_AI_STUDIO_KEY, so the brain's Google key is a voice key; `tts.eleven_keys()` takes ELLA_ELEVEN_KEY_2 / _3 and `_elevenlabs` rotates to the next key on a 402 `quota_exceeded` instead of falling to the browser voice; `tts.voice_choices()` + `GET /api/tts/voices` list every backend with named voices (`VOICE_OPTIONS`), `POST /api/tts/voice` saves the pick through `keys.set_value` and can make a backend speak first (ELLA_TTS_CHAIN); the KEYS tab draws them as chips. The voice key TEST also stopped asking for a provider called "eleven" (it is "elevenlabs", so it always said no) | a typed voice id is still accepted, the default ElevenLabs voice and the premade-voice retry are unchanged, a single key behaves exactly as before | revert this commit |

| 73 | A clipped feeling climbed like a glad one: `annoyed` (and `angry`) sit on the pushed path, so "Tumne aisa kyun kiya?" lifted 1.45 semitones like a delighted question and a short irritated line was pushed back from the microphone — the opposite of its own direction, "clipped but not raised". `CLIPPED_EMOTIONS` now lifts a question 0.5 semitones, keeps the line level at the mic (−0.05 instead of −0.20) and drops the closing settle, so an irritated sign-off does not sound hurt; `CLIPPED_FEELINGS` in `js/voice.js` (askScale 0.42) and `web/src/voice.ts` (askLift 0.6) carry the same rule on the panel and the phone | every other feeling's lift, breath and settle are unchanged; the set membership of `annoyed` in PUSHED_EMOTIONS and its MiniMax mapping are untouched, so the provider still gets `angry` | revert this commit — no data or config step |

| 74 | The HUD heard fewer sad lines than the server and the panel: its `sad` list had neither "o" nor "laga", so "o asaan nahi tha" and "aisa laga" stayed at full pace. Both join `web/src/voice.ts`, and the same two join the server and panel lists so all three agree | revert this commit |

| 75 | A reply that ends in a question was slowed by the panel alone: `shape()` applied its last-clause decay (0.96) after the question bend, so "Samajh rahe ho?" ran 4% slower there while `clause_delivery()` and the HUD's `spokenClauses()` let the question and the colon lead-in win over the settle. The decay now skips both marks | every other clause's pace unchanged; the closing-statement soften (0.96) still applies | revert this commit |

| 76 | The phone knew each feeling's loudness and cue words but not its baseline pitch, so a tired line on the HUD sat at the height of a neutral one while the panel lowered it (`EMOTIONS[feeling].pitch`: tired −0.11, sad −0.09, excited +0.10). `EMOTION_PITCH` in `web/src/voice.ts` carries the panel's numbers and is added in the audio path, with a 0.35 scale in the browser fallback whose pitch runs 0..2 | the panel and the server are untouched; the cue lists, the gain map and the question lift are unchanged | revert this commit |

| 77 | The server voice put every feeling on the same note: `clause_delivery()` added only the question/exclaim/lead lift, never the feeling's baseline height, so on the ElevenLabs/MiniMax path (the default when a key is set) "main thak gaya hoon" came out at a neutral pitch while the panel and the phone already lowered it. `EMOTION_PITCH` now carries the panel's own numbers into `server/tts.py`, added only when the caller did not shape pitch itself | a client sending its own `pitch` is not lowered twice; the lift, breath, pause and clipped rules are unchanged | revert this commit |

| 78 | The gap between clauses was the punctuation's length alone, so a tired line and an excited one took the same breath between sentences. `PAUSE_FEELING` in `js/voice.js` and `FEELING_PAUSE` in `web/src/voice.ts` scale that gap by the feeling (tired 1.3, sad 1.25 … excited 0.88, urgent 0.85); the panel's clamp rose 320→420 ms so a held gap is not cut back to a comma's length | every unfelt line keeps its old gap; the mark lengths, the +40 ms opener and the server's streaming (the client owns the gap) are unchanged | revert this commit |

| 79 | Step 77 was a no-op at the provider: `_apply()` rounds a clause's pitch to whole semitones, so the panel's own height (−0.11 for tired) became 0 and MiniMax never moved. `EMOTION_STEP` now gives the provider one whole semitone where it reads as that feeling (seductive/apologetic/sad/tired −1, excited/happy/playful +1, annoyed and urgent flat by character), added only when the caller shaped no pitch of its own | the panel's and the phone's fractional heights are untouched; the question/exclaim/lead lift, breath, pause and clipped rules are unchanged; a client `pitch` is still not compounded | revert this commit |

| 80 | The panel's ElevenLabs request and its streaming socket disagreed on pace: the socket sent `voice_settings.speed`, the normal request never did, so the same key said one line fast and the next at the character's own speed (night 0.92, studio 1.0). The non-tag branch now sends `speed: clamp(shaped.pace, 0.7, 1.2)`, the socket's own rule and the API's accepted range | v3/v4 are untouched (they ignore speed); stability, style, similarity and the tags are unchanged | revert this commit |

| 81 | The panel and the phone chose the browser's fallback voice by two different rules. The phone searched female names under an exact language and knew no Indian ones, so a phone whose only female voice is `en-IN` (setting `en-US`) picked the default — often a male voice — while the panel picked the warm one. `pickBrowserVoice()` in `web/src/voice.ts` now carries the panel's list (kalpana, heera, lekha, aditi …), a remembered pick first and a language-family match | the panel's own rule is unchanged; the audio providers are untouched (this is only the no-key floor) | revert this commit |

| 82 | Two things reached the engine as written. An amount grouped the Indian way ("₹2,50,000", "1,00,000 rupees") kept its commas, which a voice takes as pauses — "one, zero zero, zero zero zero" — and a unit against the number ("3km", "4GB", "250ml") is spelled out letter by letter by some engines. `_NUMBER`/`_ungroup` join a real grouping only (English 1,000,000, Indian 1,00,000; an ambiguous "12,30" keeps its comma), and a unit gets its space; `js/voice.js` carries both rules | the `%`, currency and tag rules are unchanged; "2.5 GB" and a bare "90F" are untouched | revert this commit |

| 83 | Four things a Hinglish reply writes were read as symbols: a date ("15/12/2026", "2026-12-15") as three numbers and slashes, a clock with a dot ("12.30 baje") as "twelve point three zero", a range of small numbers ("2-3 din") as a dash, and doubled marks ("Suno!!") as extra punctuation. `_date_dmy`/`_date_ymd` say the month (day first, as India writes), a dot before baje/am/pm becomes a time, a dash between two single digits becomes "se", and a run of `!`/`?` collapses to one; `js/voice.js` carries the same four | a real decimal ("1.5 din"), a month 13, a colon time and longer dashes are untouched; the date is only said when the month is 1..12 | revert this commit |

| 84 | A range was only recognised between two single digits, so "50-60 log" kept its dash, and arithmetic between digits ("5*3 = 15", "3x4") reached the engine as an asterisk and an equals sign. The range rule now takes one to three digits on each side and `x`/`*`/`×`/`=` between digits become "times"/"equals"; `js/voice.js` carries both | a phone number (9820-123456), a negative number (−5) and an ISO date are untouched, and the date rule still runs first | revert this commit |

| 85 | A fed-up line came out cheerful: "sab kuch bas bas ho gaya" scored 2 for annoyed and 2 for excited ("ho gaya"), and a tie went to whichever set is read first. Every cue over five characters scored the same 2, so a whole phrase could not outrank a fragment. A cue now scores 1 up to five characters and 1 + len//6 above it (max 4), a cue said twice counts twice, and the fed-up phrases ("bas bas ho gaya", "ab bas", "sab kuch bas") are cues in all three lists | "Ho gaya!" is still excited, tired/happy/sad unchanged; the two-digit floor (2) still applies | revert this commit |

| 86 | A one-word apology was said flat: "Sorry!" scored 1, under the two-point floor, and "maaf kar do" was not a cue at all, so the softest line she has landed at ordinary pitch. The apology phrases ("maaf kar", "maaf kar do", "maaf karna", "sorry yaar") are cues, and a hit in a self-sufficient feeling (`SELF_SUFFICIENT`, only `apologetic`) reaches the floor on its own; every other feeling still needs two points, so "love" in a list stays quiet | "Profile file", "file khol do" and "Main theek hoon" are unchanged; the two-point floor holds everywhere else | revert this commit |

| 87 | The panel sent ElevenLabs `similarity_boost` 0.82 for all four characters while the server sent each one's own (night 0.82, warm 0.80, studio 0.85, playful 0.78), so the panel's night, warm, studio and playful came out more alike than the server's. Each character now carries its own `similarity` in `js/voice.js` and both request bodies (HTTP and socket) use it | the fallback stays 0.82 when a profile has none; the server is untouched | revert this commit |

| 88 | The panel built ElevenLabs stability from the feeling's absolute number alone, while the server starts from the character's own base, lowers it by breathiness (a breathy line is a less steady voice) and moves it by the feeling. So the panel's Night was not as close-mic and its Studio not as steady as the server's. `CHARACTERS` gains the server's base (0.32/0.45/0.60/0.38), a new `FEELING_STABILITY` carries the server's deltas, and the body uses base − breath×0.12 + delta inside 0.05..0.95 | the v3/v4 three-point mapping is unchanged; the tag path ignores stability as before | revert this commit |

| 89 | The panel's expression knob was the feeling's style times intensity alone, so warm came out at 0.22 where the server sends 0.57 — her panel voice was barely acted, which is the opposite of the point. The panel now uses the server's rule: character style × 0.6 + the chosen intensity × 0.4 + the feeling's nudge, inside 0..1. `CHARACTERS` gains the server's style (0.62/0.45/0.25/0.72) and `FEELING_STYLE` the twelve deltas | the v3 tag path ignores style as before; stability, similarity, speed and the tags are unchanged | revert this commit |

| 90 | The panel sent MiniMax `voice_setting.pitch` as the clause pitch × 6. That field is whole semitones (−12..12), the same unit the server sends `p.pitch` in, so a question's +1.18 semitone went out as **+7** — a fifth instead of a lift, and a closing clause's −0.9 became −5. It is now one semitone, clamped to the provider's −12..12 | the emotion, speed, volume, `voice_modify` and the host fallback are unchanged; the server path is untouched | revert this commit |
| 91 | The panel sent MiniMax `voice_modify` (the close-mic knob) only above breath 0.55, so warm (0.45), studio (0.22) and playful (0.30) went out with no close-mic at all while the server sent it for every character. It also ignored the character's own closeness and read the feeling's breath instead of the clause's. `CHARACTERS` gains the server's `softening` (0.62/0.35/0.10/0.22) and the body uses the server's rule: character × 0.5 + (breath × 0.7 + (1 − intensity) × 0.3) × 0.5, sent whenever it clears 0.02 | the +intensity/−timbre mapping (70/40), the whisper case, the pitch, volume and host fallback are unchanged; the server path is untouched | revert this commit |
| 92 | The panel sent Cartesia's `speed` at the top level, where Cartesia ignores it, and no `volume` at all — the server puts both under `generation_config` (`_cartesia`). The panel's body now matches: `generation_config: { speed: clamp(pace, 0.7, 1.2), volume: 1.0 }`, with the server's clamp instead of 0.6..1.5 | the voice id, model, output format and the `emotion` field are unchanged; the server path is untouched | revert this commit |
| 93 | The panel's streamed ElevenLabs socket built its own `voice_settings`: `style = feeling × intensity × 2` (warm 0.22 where the server sends 0.57) and `stability = feeling base − breath`, ignoring the character's own stability and the feeling's nudge — the numbers the request path had already been fixed to send. Both paths now call one `elevenSettings(shaped, cfg)` | the tag-model snapping, the played-back timing, the chunk schedule and the server path are unchanged | revert this commit |
| 94 | A bare "Sorry!" had no feeling on the panel and the phone: both required two cue points, while the server lets a self-sufficient feeling through on one (`SELF_SUFFICIENT`), so the apology was said as one only on the server path and read flat on the other two. `SELF_SUFFICIENT = {'apologetic'}` now sits in `js/voice.js` and `web/src/voice.ts` with the server's floor | the two-point floor, the question fallback to playful and the cue lists are unchanged | revert this commit |
| 95 | The panel and the phone counted each cue once at weight 1 or 2; the server weighs a cue by its length (1–4) and counts every time it is said, so a repeated cue insists. "sab kuch bas bas ho gaya" and other repeated or long cues stayed under the two-point floor there while the server heard the feeling. Both now use one `cueWeight(s, cue)` with the server's formula | the two-point floor, `SELF_SUFFICIENT` and the question fallback are unchanged; the cue lists are untouched | revert this commit |
| 96 | The server turns "₹500", "Rs 500" and "5$" into words, but the panel's own cleanup had no money rule, so a locally spoken line dropped the unit or had the engine read a stray symbol. The panel now applies the server's five money rules in the same order | the server's rules, the panel's date/number rules and the HUD (which posts raw text and inherits the server) are unchanged | revert this commit |
| 97 | The panel sent MiniMax `pitch: Math.round(shaped.pitch)` while `shape()` clamps that value to a -1..1 fraction, so every clause rounded to 0 and her tone never moved on that path; the scale removed in step 90 was right in principle but had no ceiling. It is now `Math.round(shaped.pitch * 3)`, three semitones being the server's ceiling (preset 2 + feeling step 1 + contour) | MiniMax's -12..12 clamp and the server path are unchanged; the old test that pinned the unscaled form now pins the scaled one, and its docstring states why | revert this commit |
| 98 | The panel carried a question fallback — a question that is not clearly another feeling becomes playful — but the next line returned null unless the score cleared two, so it could never run. The server and the HUD have no question rule, so the branch is removed and the three paths agree by construction | the two-point floor, `SELF_SUFFICIENT` and every cue list are unchanged; no line sounds different, because the branch was unreachable | revert this commit |
| 99 | The panel's `/api/tts` call passed the *feeling* where the server expects a preset name ('seductive' for Night, 'focused' for Studio). Neither is a preset, so `preset()` fell through to `DEFAULT_PRESET`: a chosen Night or Studio was heard as Warm on the server voice while the panel shaped that character's delivery; Warm and Playful worked only because their feelings share their names. It now sends `cfg.character \|\| 'night'`, with the feeling still in `emotion` | the delivery fields, the server's presets and ALIASES are unchanged | revert this commit |
| 100 | The panel's clause contour was a fraction of a semitone (question 0.06, exclamation 0.05, colon 0.03, final stop −0.05, jitter ±0.06), while the phone lifts 1.2 and the server reads `Delivery.pitch` as semitones; the pitch sent to MiniMax and to the server therefore rounded to 0 and her tone never moved on either. The contour is `CLAUSE_PITCH` in semitones (1.2 / 0.9 / 0.4 / −0.8, jitter ±0.4), `shape()` bounds it at the server's −6..6, and MiniMax takes the rounded value unscaled | the character/feeling pitch stays a fraction (it only nudges); the HUD, the server and the cue lists are untouched; two tests that pinned the old literals now assert the named constants | revert this commit |
| 101 | Dates were expanded for d/m/yyyy and the ISO form, but not the dotted form this house writes ("05.12.2026"), so an engine read it as three numbers ("five point twelve point twenty twenty-six"). Both the server's `speakable()` and the panel expand three parts with a four-digit year; a plain "5.12" and an impossible month stay as they are | the ISO and slash rules, the clock-time rule and the HUD (which inherits the server) are unchanged | revert this commit |
| 102 | The panel asked ElevenLabs for `eleven_flash_v2_5` while the server asks for `eleven_multilingual_v2` (`ELLA_ELEVEN_MODEL`): same key, same voice id, two different voices — quick and flat on the panel, warmer and better at Hinglish through the server. The panel's default is now the server's model, and the model field and provider row say so; a model the owner types still wins | the voice id, the tag-model snapping, the socket and the server's model setting are unchanged | revert this commit |
| 103 | The panel and the server defaulted to different voice ids for the same provider and key: Sarah (`EXAVITQu4vr4xnSDxMaL`) on the panel against Rachel (`21m00Tcm4TlvDq8ikWAM`) through the server, `shimmer` against `nova`, and two different Cartesia ids. The OpenAI body also still sent `'shimmer'` after the default table named nova. Every panel default is now the server's own `ELLA_*_VOICE` fallback, and the body falls back the same way | a saved voice id still wins on both sides; the voice lists in the picker are unchanged (shimmer is still offered) | revert this commit |
| 104 | With step 100 the panel's pitch became semitones, but `js/api.js` still multiplied it by six on the way to `/api/tts` (the old −1..1 ratio), so a question's 1.2-semitone lift went out as 6 — a fourth, then clamped at the ceiling. The pitch is now sent as it is, still bounded at ±6 | the server's own preset pitch and clamp, the delivery's other fields and the HUD (which posts semitones already) are unchanged | revert this commit |
| 105 | The server folds a delivery pace into the preset's own speed (`_apply`: `speed = p.speed × pace`), and each preset already carries the character's pace (0.92/0.97/1.00/1.06). The panel sent its whole product (character × feeling × clause), so the character's pace was applied twice on the server voice — Night at 0.83 where the panel says 0.90, Playful quickened twice. It now sends `shaped.pace / cfg.pace`, the clause's own factor, as the phone already does | the panel's own provider paths keep using the full pace; breath, intensity and emotion are unchanged | revert this commit |
| 106 | `EMOTION_GAIN` had no row for `sad` or `happy`, so those two lines played at full level while every other table (pitch, pause, stability, style) already gave a sad line its own quieter, lower treatment: a sad sentence came out as loud as a happy one. Both now carry `sad: 0.8, happy: 1.02` in the panel and the phone | the other ten rows, the question/exclaim/last-clause gains and the server (which has no gain table) are unchanged | revert this commit |
| 107 | The server drops the commas that are grouping — English "1,000,000" and Indian "1,00,000" — and keeps an ambiguous "12,30" (`_ungroup`). The panel mirrored the dates, ranges, times and money but not that rule, so a locally spoken amount reached the engine as digits with commas in the middle. The panel now carries the same two groupings | the server's rule, the date and money rules, the HUD (which posts raw text) are unchanged; an ambiguous comma and a decimal still keep their comma and point | revert this commit |
| 108 | Both engines read "25°C" as "25 C": the unit rule spaced out km and kg but left the degree sign, which a voice drops or spells as a bare letter. The server's `speakable()` and the panel now turn a degree into words — "25 degrees celsius", "98.6 degrees fahrenheit" — with the same number-adjacent rule the other units use | the other unit rules, the money and date rules and the HUD (which posts raw text) are unchanged; a stray "°" not beside a number is untouched | revert this commit |
| 109 | A voice reads "1/2 cup chai" as "one slash two". The server and the panel now say the seven fractions a person writes in a recipe as words ("half", "a quarter", "three quarters", "a third", "two thirds", "an eighth", "three eighths") from one map, number-adjacent | only those seven become words; a date-shaped "5/12" and "and/or" keep their slash, and the other unit, money and date rules are unchanged | revert this commit |
| 110 | An irritated closing line ("Bas bas ho gaya.") ended on the same downward sigh as a sad one. The server already gives a clipped feeling (annoyed, angry) a settle of 0; the panel's clausePitchOffset took no feeling, and the phone's contour and browser fallback applied the flat -0.8 / -0.06 drop to every last clause. All three now share the clipped rule. | only annoyed and angry keep their note; every other feeling still settles, and nothing else about pitch shaping changed | revert this commit |

### Hands-on phase (`server/pc.py`) — current

Order: action registry and permission model → the spoken grammar → HTTP boundary →
panel → installer bundle. Nothing here changes how chat answers; a sentence only
becomes a computer command when `pcintent.interpret` recognises it.

| Step | What changed | Preserved | Rollback |
|---|---|---|---|
| 25 | `server/pc.py`: 54 platform-aware actions (sound, screen, apps, windows, input, files, system, network, power, timers/notes, your AIs) with three tiers (`safe`/`confirm`/`danger`), one-use approval tokens (120 s), `always` remembering only for non-danger, and a JSONL audit; `server/pcintent.py` maps Hinglish/English speech onto them; `/api/pc/*` is loopback-only (or `x-ella-pc` with `ELLA_PC_TOKEN`) and therefore needs no pairing scope; `js/pc.js` adds the voice hook, the permission sheet and the Computer panel | chat routing (unmatched sentences still go to the brain), `/hud/`, the bridge's own actions | revert this commit |
| 26 | Google AI Studio joins the panel's voice providers (`js/voice.js`: PCM→WAV, 30 Gemini voices), and `server/tts.py` accepts `GEMINI_API_KEY`, `GOOGLE_API_KEY` or `ELLA_GEMINI_KEY` for the same chain entry | provider order, key names already documented | revert this commit |
| 27 | Design layer: warm espresso/sand palette, Instrument Serif headings, hairline surfaces, no grid/scanlines (classic panel and HUD share the tokens) | every token *name*, so all component rules still apply | revert this commit |
| 28 | `server/advanced.py`: 51 utilities behind one registry (`/api/adv` lists them, `/api/adv/{name}` runs one), grouped text / code / time / files / ops / plan; cron takes the classic five fields or six with seconds first; file work is fenced to the project tree, an unknown name is a 404 and bad input a 400 with a sentence; `js/advanced.js` is the panel (search, per-card argument shape, the real result), loaded from `index.html`; the model gets the same utilities as one read-only `adv` tool in `server/toolcall.py` | every existing route, the pairing model (only the GET catalogue is public), chat behaviour when the model does not call the tool | revert this commit |
| 29 | Phone and modal layout: the status ticker wraps instead of scrolling a cut-off marquee (and is hidden under 900px, where ELLA.SYS carries the same lines), log rows wrap instead of truncating, panel headers wrap, the core card's emotion line sits on its own row and the VU is hidden on phones, and the deck is hidden while the first-run setup card owns the screen | every panel's header text, the ticker copy on desktop, the setup card's own layout | revert this commit |
| 30 | Installer path: `desktop/sidecar.spec` is valid Python again (the `datas` list is built before `Analysis` instead of being spliced into the call, which was a `SyntaxError` and failed the PyInstaller freeze step); `desktop/src-tauri/icons/icon.ico` exists in 7 sizes because `tauri-build` refuses a Windows build with only `icon.png`; `stop_sidecar` takes the child as `mut` (it did not compile: E0596 on `child.kill()`); the shell waits up to 30 s for `127.0.0.1:7317` and then navigates instead of opening a webview error page on first launch; and `desktop/README.md` carries the Windows install walkthrough and a symptom table | the sidecar's file name, the port, the panel/HUD routes, every existing bundle target | revert this commit |
| 31 | Urdu/Devanagari sentence marks shape the delivery, not just the split: `pauseAfter()` and `clausePitchOffset()` in `js/voice.js`, `contour()` in `web/src/voice.ts` and `clause_delivery()` in `server/tts.py` read `؟ ۔ । ！` as a sentence end, `? ؟ ？` as a question, `, ; ، ؛` as the soft pause; `CLAUSE_SPLIT` gains `؟`, and the panel folds `؟ → ?` / `！ → !` before splitting, so an Urdu question is a clause of its own instead of one run-on spoken at the 55 ms default | Latin punctuation values (unchanged), stream frame format, `/api/tts` contract, provider order, cache key | revert this commit — punctuation rules only, no data or config |
| 32 | A refused turn now says why: `providers.why()` compresses `Reply.attempts` into one line per provider (the vendor's own `message` when the body has one, e.g. "google: API key not valid"), `providers.stream()` raises `ProviderError(502, why)` when the non-streaming fallback returns no text instead of yielding nothing, `chat.stream_answer` keeps 300 chars of that reason and names the chain when the reply is still empty, and `js/brain.js` shows a reached server's refusal ("My brain refused this turn: …") before the "paste a key" hint, so an invalid key or a retired model name no longer looks like ELLA ignoring the message | SSE frame shape (`data: {...}` then `[DONE]`), the `/api/chat` contract, provider order, the model/voice paths | revert this commit — no data, schema or config step |
| 33 | The server speaks the words, not the markdown: `tts.speakable()` mirrors `spokenText()` from `js/voice.js` (code fences and backticks, bold/italic, headings, bullets, markdown links, URLs → "a link", emoji, `file.ext` → "file dot ext", `snake_case` → spaced, `&`/`→`/`%` spoken) and runs inside `synthesize()` and `synthesize_stream()`, so the HUD — which posts raw chat text to `/api/tts` — no longer has `**Done**`, backticks and 🎉 read aloud. Idempotent, so the panel's already-cleaned text is unchanged | every sound the panel made before (its text is cleaned twice to the same result), `[tag]` sound tags (kept, stripped only at the provider as before), Urdu/Devanagari text (left byte-for-byte), the `/api/tts` and `/api/tts/stream` contracts | revert this commit — no data, schema or config step |

Step 6 is the axis that matters: the live HUD posts one clause at a time, so before it,
every clause reached ElevenLabs from silence and the reply sounded assembled from pieces.

Cutover: none — a restart of `server/app.py` picks up the new request bodies; the browser
gets them with the next file swap. Cache keys include the neighbouring clauses, so old
cached audio is not reused for a stitched line. Rollback is a single revert: no data, schema
or config step.

Whole-app rollback: `git reset --hard 5bb4045`.

## What must be preserved exactly

- Keyboard: `1`–`4` views, `Space` mic, `S` speak status, `Esc` closes drawer / cinema / speech.
- `localStorage` keys and shape: `ella.voice.v1`, `ella.memory.v1`, `ella.brain.v1`,
  `ella.audit.v1`, `ella.guard.v1`, `ella.nudges.v1`, `ella.session.v1`, `ella.handoff.v1`.
  `load()` spreads saved settings over defaults, so old and new profiles both work.
- Provider fallback order. Browser speech stays the floor: she is never mute.
- Nothing leaves the machine except the provider calls the user configures.
- `speak(text, opts)` keeps its signature; every voice change is internal to it.

## Deprecated or replaced

| Removed / replaced | By | Note |
|---|---|---|
| One `speechSynthesis` path | Provider chain with browser as fallback | Same public call |
| Constant pitch per emotion | Per-clause contour (`clausePitchOffset`) | Deterministic; `humanise: false` restores flat pitch |
| Loudness-only mouth open/close | Vowel + bilabial driven `vowelWidth` | Falls back to 0.5 on empty text |
| Barge-in on any 2+ characters | 2+ words or 10+ characters | One-word noise no longer cuts her off |

Per-clause intensity landed with `clauseGain` + `setClauseLevel`; `setLevel(emotion)` remains the
per-reply baseline that the ramp starts from, so it stays.

## Cutover

Every phase lands on `feat/ella-voice-and-hud` and is reviewed before merge; `main` stays
servable the whole time. A release is a file swap — no server state to unwind, no schema
step, no cache to purge beyond the browser.

## Verification per phase

```
for f in js/*.js; do node --check "$f"; done      # syntax, all files
node /tmp/ella-normalise-check.js                  # speech text normaliser, 6 cases
node /tmp/ella-character-check.js                  # 4 characters set all five prosody fields
node /tmp/ella-mood-check.js                       # characterForHour across 9 hour boundaries
node /tmp/ella-gain-check.js                       # per-emotion level, all 8 emotions
node /tmp/ella-vowel-check.js                      # vowel -> mouth width, 7 cases
node /tmp/ella-pitch-check.js                      # clause pitch contour, 8 cases
node /tmp/ella-clause-gain-check.js                # per-clause loudness curve, 7 cases
node /tmp/ella-prosody-check.js                    # pauses, energy arc, deterministic wobble, cache key
node /tmp/ella-core-check.js                       # core mapping (palette, energy, ringSpec, spectrumBars) + one painted frame
node /tmp/ella-cdp-check.js                        # devtools client against a stub server: handshake, masked frames, tabs/goto/read/click/type/key/shot
node /tmp/ella-bridge2-check.js                    # bridge smoke: pair, web guards, patch preview/apply/syntax-rollback/undo, patch outside root refused
.venv/bin/python -m pytest -q tests/test_phase_ef.py -k "google_ai_studio or spare_eleven or voice_choices or chosen_voice"
                                                   # Google key as a voice key, spare-key rotation, voice chips, save + speak-first
```

UI smoke: open `http://127.0.0.1:3000` at 390px and 1280px, switch tabs, open the voice
drawer, send one chat message.

## Known gaps

- Real ElevenLabs / MiniMax / Cartesia / OpenAI calls are unverified: they need the user's key.
- The hosted preview check (`preview-check.vercel.run:3000`) 403s from this sandbox's egress
  proxy, so UI was verified in the local browser instead.
- Phase 5 LAN pairing is unbuilt; only the cross-window handoff exists.
