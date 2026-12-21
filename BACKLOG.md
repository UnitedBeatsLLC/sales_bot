# Project Sirens: Prioritized Performance Backlog

This backlog outlines the necessary engineering tasks to scale the Project Sirens architecture from a single prototype to a multi-kiosk production deployment.

## High Priority (Critical for Stability)

- [ ] **Redis Payload Optimization:** Refactor `vision.py` and `llm_client.py` to utilize RAM disk (`/tmpfs`) for image passing instead of embedding base64 strings directly in Redis pub/sub payloads.
- [x] **Audio Queue Manager:** Dedicated `AudioQueueManager` in `audio_output.py` — Redis intake only enqueues, one worker speaks strictly FIFO, speaker failures are isolated/counted, and the bounded queue (32) drops new chunks instead of blocking or growing memory. Verified by `tests/test_audio_queue.py`.
- [ ] **PyAudio Device Layer (follow-up):** Replace the Piper -> `aplay` subprocess speaker inside `_speak_chunk` with `pyaudio` only after on-hardware (Pi) validation; the queue manager above is the seam for that swap.
- [x] **API Rate Limit Handling:** Exponential backoff and retry logic in `llm_client.py` for OpenAI HTTP 429 errors (3 attempts, 0.5s/1.0s delays, fallback after exhaustion; non-429 errors are not retried). Verified by `tests/test_llm_rate_limit.py`.

## Medium Priority (Performance & UX)

- [ ] **Semantic Caching Layer:** Integrate `Redisearch` or a local vector DB to cache LLM responses for common visual profiles (e.g., "red jacket", "casual wear") to bypass the LLM API and achieve near-zero latency for frequent profiles.
- [ ] **TensorRT Quantization:** Convert the YOLOv11 PyTorch model to a TensorRT engine optimized for the Raspberry Pi AI Camera to reduce CPU load and prevent thermal throttling.
- [x] **Connection Pooling:** SQLite funnel connections in `analytics.py` now mirror `hub/database.py` — WAL journal mode, `synchronous=NORMAL`, 5s busy timeout plus connect timeout via `_connect()`/`_apply_connection_pragmas` — so concurrent kiosk writers queue instead of raising "database is locked". Coverage in `tests/test_analytics_connection.py` — **verified cycle 23 (2026-12-21): 9 passed** with `test_sqlite_close.py` + `test_analytics_db_dir.py` (see `HANDOFF.md`).

## Low Priority (Long-Term Scaling)

- [ ] **Kubernetes Migration:** Transition from `docker-compose` to a lightweight Kubernetes distribution (K3s) for the Hub service to allow automatic horizontal scaling of the analytics and LLM routing tiers.
- [ ] **Telemetry Dashboard:** Add Prometheus/Grafana integration to the Hub to visualize Redis queue depth, API latency, and Pi thermal metrics in real-time.
