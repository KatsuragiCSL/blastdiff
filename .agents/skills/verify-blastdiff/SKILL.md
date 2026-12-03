---
name: verify-blastdiff
description: "End-to-end verification harness for BlastDiff across its CLI, local FastAPI Web Workbench, coverage proof mapping, and stdio MCP server. Use before releases or after changing core analysis, server endpoints, or web UI."
---

# Verify BlastDiff

Drives the real installed `blastdiff` CLI, live HTTP Web Workbench, and stdio MCP subprocess against an isolated temporary Git repository.

## Launch

Ensure editable install in the repository virtual environment:

```powershell
.\.venv\Scripts\python.exe -m pip install -e . --no-deps
```

Start the local Web Workbench against any Git repository (use a dedicated port for isolated verification):

```powershell
.\.venv\Scripts\blastdiff.exe open --repo <path> --host 127.0.0.1 --port 4179 --no-open
```

Ready condition: `GET http://127.0.0.1:4179/api/health` returns HTTP 200 with `{"status": "ok"}`.

## Doctor

Run these read-only checks before driving features:

1. `.\.venv\Scripts\python.exe scripts\check_constitution.py` -> must exit 0 (`Constitution check PASSED`).
2. `.\.venv\Scripts\python.exe -m pytest -q` -> all tests pass against real temporary Git repositories.
3. `.\.venv\Scripts\blastdiff.exe --help` -> prints `open`, `check`, `verify`, `export`, `mcp`.

## Drive

1. **CLI Check:** Run `blastdiff check --repo <fixture> --json --fail-on-hazard` and verify exit code `1` on Critical/High hazards with `signature_break` evidence citing untouched callers.
2. **Web Workbench HTTP & Static Assets:** Fetch `/`, `/static/styles.css`, `/static/app.js`, `/api/analysis`, create a thread via `POST /api/threads` (expect 201), export Markdown via `GET /api/export`, and confirm `.git/blastdiff/state.db` exists while `git status --porcelain` has zero BlastDiff untracked files.
3. **MCP Stdio Subprocess:** Spawn `blastdiff mcp --repo <fixture>` and exchange JSON-RPC 2.0 `initialize`, `tools/list`, and `tools/call` (`blastdiff_analyze`) lines over stdin/stdout.

## Evidence & Cleanup

Capture exit codes, response status codes, analysis latency (`analysis_ms`), and JSON payloads. Stop only the child PID spawned for verification and remove temporary fixture directories after assertions complete.
