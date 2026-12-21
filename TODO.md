# TODO

## Blocked — needs Robert
- [ ] **P0: Privacy direction ruling needed (third-party rights)** — `VISION.md`/`README.md` describe proactive proximity-triggered pitches plus facial-embedding repeat-customer tracking, while `ROADMAP.md` Phase 5 requires explicit opt-in (wake word), removal of facial embeddings, immediate discard of visual attributes, and mic/camera indicators. Code still follows the old model. No ship until Robert rules; consensus is advisory only here.
- [ ] **P0: Muse.ai thread binding unverified** — Edge CDP `GET /json/list` returns 200; Muse.ai tab `74D3612A…` (`(2) Chat — Bobbi`, `https://muse.ai/`) is present, but whether that thread is bound to this repo is **unknown** (generic title, body not inspected without a CDP driver). Section 2 debate and Section 4 dual-agent sweep stay blocked until Robert confirms/points the thread. Existing tabs untouched.
- [ ] **Credential location (do not copy value):** untracked `config/system_config.json` holds an `OPENAI_API_KEY` entry (test-pollution key per 2026-12-16 cycle notes). File is now gitignored; move any real key to the vault (Bitwarden) and rotate if it was ever real. Live hub smoke showed `has_openai_key:true` from this file.

## Done this cycle (verified)
- [x] Shell sandbox recovered via escalated session; git fetch + fast-forward to `origin/main` (`fc47dcf`), submodules restored (`vendor/piper`, `vendor/yolov11-edge`).
- [x] Test suite green: **529 passed** (`.venv` Python 3.12, minimal deps). Fixed shutdown-thread SIGTERM killing pytest, `_finite_stored_int` float rounding (SQLite max → max+1), bandit arms admitting visitor-controlled framework names, vision `_encode_frame_b64` annotation, and LLM publish-guard source route. One conflicting Dec-14 stream-error expectation was superseded by the Dec-16 publish-guard behavior (see `tests/test_llm_stream_error.py`).
- [x] Live hub smoke (verified): `GET /api/status` 200 `healthy` v1.5.1; `GET /` 200 with `Hub v1.5.1` badge. Server stopped by PID after the check.

## Cycle 2026-12-21 (verified this pass)
- [x] Git re-synced: fetch + `pull --ff-only` = already up to date; `jules-*` local/remote branches show zero commits ahead of `main` (nothing stranded); submodules clean.
- [x] Scoped pytest evidence under severe host CPU saturation (unrelated long-running Python processes at 100k+ CPU-s each): `tests/test_dashboard.py` **2 passed** (115s), `tests/test_vision.py` + `tests/test_hub_shutdown_guard.py` + `tests/test_tray.py` **11 passed** (235s). Full suite and `tests/test_api.py` exceeded 300s windows and were terminated — **not** claimed as passing; the 529-pass figure remains prior-cycle only.
- [x] Live hub smoke re-verified with Basic auth (defaults `admin`/`password` from `hub/main.py`, env-overridable): `GET /api/status` 200 `healthy` v1.5.1 (`mock_vision:true`, `has_openai_key:true` from the known config location, value never read); `GET /` 200 (96,618 bytes, `Hub v1.5.1` badge); OpenAPI enumerates 29 HTTP paths matching the code route manifest (plus `/ws/events` WebSocket). Unauthenticated requests correctly return 401. Hub stopped by PID.
- [ ] Full Edge CDP interactive route crawl + Muse.ai dual-agent sweep: still blocked — no CDP driver in this harness to drive the Edge tab, Muse tab `74D3612A…` present (title `Muse`) but thread-to-repo binding **unknown**, no `sales_bot` hub tab open. HTTP-level route enumeration above is the verified substitute this pass.
- [x] Cycle 8 re-verified: scoped slice **13 passed** in 133s (dashboard/vision/shutdown-guard/tray); hub smoke healthy v1.5.1, `/` 200 with badge, unauth 401, 29 OpenAPI paths; hub stopped by PID. Full suite still not re-run under host CPU saturation — 529-pass remains prior-cycle only.
- [ ] Cycle 9 (2026-12-21, read-only): shell sandbox down (`windows_elevated setup_required`) — git/tests/build/commit did not run; CDP `:9222` 200 (58,140 bytes, truncated list) so Muse-tab presence is **unknown** this pass; Redis base64 payload re-verified at `src/vision.py:426`/`:487`. Docs updated in `HANDOFF.md` but **uncommitted** until the sandbox returns.

## P1 — verified from code
- [ ] **Redis payload still embeds base64 JPEG** — `src/vision.py` `_encode_frame_b64` + `frame_data` in the `CUSTOMER_DETECTED` packet (mock and real loops). Open `BACKLOG.md` "Redis Payload Optimization" item; move frames to RAM-disk/file reference. Also entangled with the P0 privacy ruling, so no refactor without Robert's direction.

## P1 — reported in BACKLOG.md, not yet verified in code
- [x] Audio queue manager: `AudioQueueManager` in `audio_output.py` decouples Redis intake from speech (FIFO single worker, failure isolation, bounded 32-chunk queue with counted drops). Verified: audio slice **16 passed**. PyAudio replacement of the Piper/`aplay` speaker remains a separate on-hardware follow-up in `BACKLOG.md`.
- [x] API rate-limit handling: exponential backoff/retry for OpenAI HTTP 429 in `llm_client.py` — `_is_rate_limit_error` + bounded `_create_chat_completion` (3 attempts, 0.5s/1.0s), non-429 fails fast, fallback after exhaustion. Verified: `tests/test_llm_rate_limit.py` + `test_llm_config_api_key.py` + `test_conversation.py` = **20 passed**.
- [ ] SQLite connection pooling in `analytics.py`; semantic caching; TensorRT quantization (see `BACKLOG.md`).

## P2 — long horizon (keep warm, Tier 3)
- [ ] K3s migration spike, Prometheus/Grafana telemetry dashboard (`BACKLOG.md` Low Priority).
- [ ] Phase 4 hardware-accelerated local inference; Phase 5 opt-in/anonymization implementation once ruled.
- [ ] Reconcile ~105 staged `CYCLE_ENTRY_*.md` / `FLEET_*.md` files in the repo root into the fleet report; they are deliberately not committed to this repo.
