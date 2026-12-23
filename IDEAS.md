# IDEAS

Long-horizon and exploratory directions for Project Sirens. Everything
below is **proposed**, not committed work; items blocked on Robert's
ruling say so and do not start without it. Committed sequencing lives
in `ROADMAP.md`; the engineering queue lives in `BACKLOG.md`/`TODO.md`.

## Blocked on Robert's ruling (third-party rights)

- **Opt-in-first kiosk (ROADMAP Phase 5):** wake-word ("Hey Sirens")
  passive-until-invoked model replacing proactive proximity pitches,
  immediate discard of visual attributes after each isolated session,
  mic/camera activity indicators, and removal of any facial-embedding
  repeat-customer tracking. Code still follows the proactive model in
  `VISION.md`; no Phase 5 work starts until Robert rules.
- **Frame transport rework:** move frames off base64-in-Redis
  (`src/vision.py` `frame_data`, consumed in `src/llm_client.py`) to a
  RAM-disk/file reference (`BACKLOG.md` Redis Payload Optimization).
  Entangled with the privacy ruling above, so no refactor first.

## Exploratory (Tier 3 — keep warm, small spikes only)

- **Semantic response caching:** cache LLM replies for common visual
  profiles to cut latency/cost on frequent profiles (`BACKLOG.md`).
  Spike: measure profile repeat rate before picking Redisearch vs. a
  local vector store.
- **TensorRT quantization:** YOLOv11 engine for the Pi AI Camera to
  reduce CPU load/thermal throttling (`BACKLOG.md`). Needs on-hardware
  (Pi) validation; no desktop-only claim.
- **Telemetry surface:** Prometheus/Grafana for Redis queue depth, API
  latency, and Pi thermals (`BACKLOG.md`). Follows the parity-first,
  one-UI rule: surface it in the existing hub, not a second console,
  unless Robert rules otherwise per surface.
- **K3s migration spike:** lightweight Kubernetes for the hub tier
  (`BACKLOG.md`). Reference-staging only until a real multi-kiosk
  deployment needs it.
