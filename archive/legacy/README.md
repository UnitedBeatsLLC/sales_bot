# archive/legacy — retired code, kept for history

## src_dashboard.py (retired Dec 29, 2026)

`src/dashboard.py` was a second FastAPI dashboard bound to port 8000,
duplicating the supported hub in `hub/`. Two dashboards on one port
meant whichever started second failed (or shadowed the first), and
fixes landed in one but not the other. Under the one-dashboard
ruling (Dec 29, 2026), the hub is the only dashboard; this file and
its seven dedicated test files (`tests/` alongside it here) were moved
out of the live tree intact. Two more test files were mixed
(hub/analytics tests plus a dashboard test each); only their
dashboard tests were removed, in place, with notes left in their
docstrings (`tests/test_hub_price_finite.py`,
`tests/test_sqlite_close.py`). Nothing imports the archived files;
pytest does not collect anything under `archive/`. Restore by moving
the files back and re-wiring `serve_dashboard()` in `src/main.py` —
but ask why the hub isn't the answer first.
