# Project Sirens (`sales_bot`)

A proactive conversational sales agent for embedded hardware (designed
for a Raspberry Pi 5): it watches a camera feed, detects people, and
speaks personalized, LLM-generated sales pitches out loud without
waiting to be approached. Pitch content is generated from visual
attributes plus live inventory data.

**Version 1.5.1** — a project of **United Beats Technology Company**
(United Beats LLC).

> **Name note:** "sales_bot" is an overloaded name in this workspace.
> This repository is the *kiosk agent* (Project Sirens). It is not the
> Go outreach service whose Postgres database is also named `sales_bot`,
> and not the separate `enterprise_sales_bot` project.

## Status (December 29, 2026)

**Working prototype, fully tested, not deployed.** There is no live
store or kiosk deployment, and no measured sales outcome or verified
latency figure exists — those remain design goals, not results.

What is true today:

- The full v1.5.1 implementation was restored in December 2026 (an
  earlier merge had silently reverted `src/` and `hub/` to an older
  lineage; the complete implementation was recovered from history and
  verified byte-for-byte).
- The full test suite passes: **266 passed / 0 failed** (December 15,
  2026, Python 3.15, pytest 9.2). Test files: 59.
- Dependencies are pinned in `requirements.txt` and audit clean —
  all 87 known Dependabot/pip-audit vulnerabilities (6 packages) were
  resolved in December 2026; a fresh audit reports none.
- The repository tree is clean; the fleet session that maintains this
  project is currently dormant (last cycle December 23, 2026).

### Honest limitations

- **Speech-to-text is not wired for production.** `src/audio_input.py`
  ships with test doubles; no real STT engine is integrated yet.
- **Repeat-customer face matching is disabled.** The `face_recognition`
  package is not in `requirements.txt`, so embedding generation falls
  back to placeholder vectors and `is_match()` always returns `False`.
  Turning this into a working biometric feature is a deliberate
  decision (consent/privacy), not an oversight to fix silently.
- **TTS needs the Piper submodule.** `vendor/piper` is a git submodule;
  without `git submodule update --init`, speech output silently
  no-ops.
- **POS pricing is demo-grade.** `src/pos_client.py` derives prices
  from `config/inventory.json` with simulated scarcity dynamics; it is
  not connected to any real point-of-sale system.
- **Two dashboards exist.** The supported one is the FastAPI hub in
  `hub/`; `src/dashboard.py` is a legacy duplicate bound to the same
  port (8000). Use the hub.

## Architecture

Asynchronous services decoupled over a Redis pub/sub bus keyed by
`NODE_ID`, orchestrated with Docker Compose:

- **Vision** (`src/vision.py`) — YOLOv11 person detection/tracking
  with distance calibration; facial-embedding hooks (disabled, above).
- **Conversational agent** (`src/llm_client.py`) — streaming OpenAI
  `gpt-4o-mini`; turns visual attributes into pitches, runs stateful
  multi-turn dialogue, assigns A/B strategies (persona derivation +
  contextual bandit weighting).
- **Audio** (`src/audio_input.py`, `src/audio_output.py`) — STT input
  (see limitations) and sentence-chunked streaming output to the Piper
  TTS engine via `aplay`.
- **Hub** (`hub/`) — FastAPI service: dashboard (Chart.js), SQLite
  interaction store, multi-armed-bandit A/B engine (`hub/ab_engine.py`),
  signed CRM webhook relay (HMAC-SHA256), leads export.
- **Point-of-sale** (`src/pos_client.py`) — injects inventory-driven
  pricing into the prompt context.

Behavior is driven by local JSON in `config/` (`inventory.json`,
`prompt_modifiers.json` — sales framework, tactics, constraints).

## Run

```bash
git clone --recursive https://github.com/UnitedBeatsLLC/sales_bot.git
cd sales_bot
export OPENAI_API_KEY=<your key>
docker compose up --build -d   # Redis + hub + mock edge kiosks
```

Bare metal: install Redis and system deps,
`pip install -r requirements.txt`, then
`python3 -m src.main --mode all`. A benchmark mode
(`src/demo_benchmark.py`) mocks a camera detection and measures
time-to-first-audio through the pipeline.

## Tests

```bash
python -m pytest tests/ -q
```

The suite is self-contained except for one Redis-backed pricing test
(`tests/test_pos_client.py::test_dynamic_pricing`), which needs a
Redis server reachable or a fakeredis substitute; without one it
fails for environmental reasons, not code reasons.

## Project state and next steps

See `HANDOFF.md` for the current engineering state, open questions,
and the December 2026 restoration/cleanup history.
