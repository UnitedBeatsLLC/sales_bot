# HANDOFF — Project Sirens (sales_bot), December 29, 2026

Current engineering state for whoever picks this project up next.
Public-facing summary lives in `README.md`; this file is the
operator's record. Everything below was verified live on the dates
given. (This file previously held a version-by-version feature
changelog; that history lives in `CHANGELOG.md` and git history.)

## Where things live

- **Repo:** github.com/UnitedBeatsLLC/sales_bot (public, Python).
  Transferred from robertpelloni/sales_bot to the UnitedBeatsLLC org
  at some point before Dec 29, 2026 (discovered via API redirect
  during the Dec 29 doc rewrite); the old path still redirects and
  old remotes still push. GitHub description set Dec 29 (it was
  empty): "Project Sirens — a proactive conversational sales agent
  for embedded hardware… Working prototype (v1.5.1), fully tested,
  not yet deployed."
- **Working checkout:** `C:\Users\hyper\workspace\sales_bot` on the
  Windows machine "pink" — HEAD `5ebd76b`, tree fully clean, pushed.
- **Fleet session:** a Muse session maintains this project from
  `C:\Users\hyper\bobbi-system\muse-fleet\sales_bot\` (report.md,
  cycle staging, archives). It is **dormant**: report.md stale since
  Dec 16, last commits Dec 23 (docs cycles 67–73). Whether it resumes
  is an open question for Robert (see below).
- **Not this project:** the Go outreach service + its `sales_bot`
  Postgres DB on the Hetzner box (`/opt/marketing_agent`), and
  `enterprise_sales_bot` on pink. The name collision has caused two
  cross-team mix-ups; check which store a request means.

## December 2026 work (all verified, all on `main`)

1. **Lost-work sweep (Dec 12):** found that merge `3ada6904` had kept
   an older `src/`/`hub/` lineage while taking only tests from the
   v1.5.1 branch. The full implementation survived intact at commit
   `420990166b4c1f3d751903a49ce0eb6d370162b6`. Inventory:
   `~/workspace/sales_bot/LOST-WORK-INVENTORY.md` (operator-side).
2. **Restore (Dec 13, commit `90ceb45`):** the five v1.5.1 files
   (`src/llm_client.py`, `src/vision.py`, `hub/main.py`,
   `hub/templates/index.html`, `requirements.txt`) restored by named
   checkout from `42099016` — byte-identical, verified. The 58
   pre-restore dirty/untracked files were snapshotted first
   (SHA-256 manifest) and a named stash taken:
   `stash@{0} "pre-v1.5.1-restore-snapshot-2026-12-13"` — still
   intact; do not drop it without Robert's word.
3. **Stash port (Dec 15, commit `830418a`):** two stash test files
   ported (`test_bandit_malformed_stats.py`,
   `test_connection_manager.py`); the fleet's prompt-hardening edits
   to `llm_client.py` ruled intended by Robert and their guard tests
   reconciled ("20.0% off" float rendering). Everything else in the
   stash was superseded or pre-restore lineage — per-item record in
   the operator's port report.
4. **Dependabot (Dec 15, commits `0fa2e57` + `ded8f66`):** 87
   vulnerabilities in 6 transitive packages (pillow, filelock,
   setuptools, anyio, certifi, urllib3) — all bumped; post-bump
   pip-audit: **no known vulnerabilities**.
5. **Restore completion (Dec 15, commit `0b71b02`):**
   `hub/database.py` timestamp default modernized
   (`utcnow` → `now(UTC)`), making the restore byte-complete against
   `42099016`. Suite after: **266 passed / 0 failed / 0 errors** —
   the first fully green run.
6. **Cleanup (Dec 29):** the fleet session's 110 untracked staging
   docs (CYCLE_ENTRY_*.md etc.) were archived out of the repo root to
   the fleet folder's `archive-2026-12-29\` (SHA-256 manifest). Git
   status is now completely clean. Smoke tests after: 10/10.

## Running the suite on pink (hard-won)

- pytest 9.2 lives in **hyper's** Python 3.15 user site-packages;
  fleet SSH lands as user **bobbi**. Working invocation:
  `PYTHONPATH=C:\Users\hyper\AppData\Roaming\Python\Python315\site-packages`
  with `C:\Python315\python.exe -u -m pytest`.
- Full-suite runs can die silently mid-run in an SSH session; run
  detached (WMI Win32_Process.Create), unbuffered, output to files,
  in alphabetical chunks.
- `tests/test_dashboard.py::test_read_dashboard` alone takes ~48s.
  The one Redis-dependent test passes only when a Redis server is
  actually reachable.

## Open questions (Robert's calls, raised Dec 15–29)

1. Trim the 9 held stash test files to their passing tests, or leave
   them archived in the snapshot/stash?
2. Fleet session: resume cycling, retask it at the recommendation
   backlog, or formally close it?
3. Face recognition: add the real dependency (biometric/consent
   decision) or remove the feature from the surface?
4. GitHub Actions CI state has not been verifiable from the API
   (no checks endpoint in the connector); it was red in November.

## Recommendations awaiting approval (Dec 29)

Filed with the main coordinator (`RECOMMENDATIONS-2026-12-29`,
operator-side): wire real STT (local faster-whisper) and make POS
pricing a pure function of inventory; give the suite a Redis;
verify/fix CI; retire the legacy `src/dashboard.py`; run the stack
on real hardware once (Pi + camera + Piper submodule) or formally
park the project. Nothing here is approved until the coordinator
says so.
