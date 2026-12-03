# ADR 0001: BlastDiff Architecture and Data Shape

- Status: Accepted
- Date: 2026-12-04

## Context

AI coding tools let engineers modify 10 to 30 files per task, turning code review into the main delivery bottleneck.
Existing local tools either render raw alphabetical diffs (`delta`, `difftastic`) or collect comments in a terminal without structural awareness (`tuicr`).
Cloud PR bots run only after code is pushed and flood reviews with subjective commentary.

## Decision

Build BlastDiff as a local-first, single-package Python 3.11+ tool with four strict architectural boundaries:

1. **Git Boundary (`git_adapter.py`)**: Executes `git` with `-c core.quotePath=false` for full UTF-8 path fidelity and reads base/head blobs and unified diffs.
2. **Pure Core (`core/`)**: Contains zero I/O, HTTP, database, or CLI imports. Transforms raw diffs, file snapshots, and coverage files into immutable domain models (`DiffAnalysis`, `StoryGroup`, `BlastRadiusReport`, `ProofSummary`, `Hazard`).
   - Uses official prebuilt `tree-sitter` language wheels (`python`, `typescript`, `javascript`) behind a `LanguageAnalyzer` protocol so contributors can add new languages in one module.
3. **Single State Owner (`store.py`)**: Persists review sessions, content-anchored comment threads (`file_path`, `symbol_name`, `hunk_fingerprint`), and Review Round snapshots in `.git/blastdiff/state.db` (SQLite WAL).
4. **Thin Delivery Shells (`cli.py`, `server.py`, `web/`, `mcp_server.py`)**: Expose identical domain output over terminal CLI, a zero-build ES-module local Web Workbench, Markdown Agent Repair Prompts, and a standard JSON-RPC 2.0 stdio MCP server.

## Alternatives Considered

- **Node/TypeScript monorepo (`npx blastdiff`)**: Rejected because native `tree-sitter` bindings (`node-gyp`) frequently break cross-platform installs on Windows and add heavy `node_modules` build overhead.
- **Storing session files in `.blastdiff/` inside the repo root**: Rejected because it pollutes `git status` in user repositories.

## Consequences

- `blastdiff` runs offline in under 1 second with zero API keys.
- All rules in `CONSTITUTION.md` are structurally checked via `scripts/check_constitution.py` in CI.
