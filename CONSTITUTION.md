# BlastDiff Constitution

This document governs every design, feature, and code decision in BlastDiff.
Rules here are not suggestions. Where possible, they are enforced by `scripts/check_constitution.py` and CI.

## 1. Core Philosophy

1. **Deterministic proof first.** Every finding must point to an exact `file:line`, an AST symbol edge, or a real test coverage record. Never ship vague LLM commentary as a core signal.
2. **Zero repository pollution.** Local review state, round snapshots, and comments live strictly inside `.git/blastdiff/`. Running `blastdiff` must never dirty `git status` or require `.gitignore` edits.
3. **Ten-second local value.** Running `blastdiff` on any Git working tree or branch must deliver an actionable review immediately, offline, with zero accounts, zero API keys, and cold analysis under 1 second on a typical repository.
4. **Agent-agnostic repair loop.** BlastDiff works identically for human commits and any AI coding agent (Claude Code, Codex, Cursor, Antigravity) through standard Git, structured Markdown export, and MCP.
5. **Multilingual user repositories.** BlastDiff analyzes any UTF-8 user repository (including CJK filenames, Unicode comments, and non-English review notes) without restriction.

## 2. Explicit Non-Goals

BlastDiff will NOT become:

- A hosted cloud SaaS with user accounts, billing, or mandatory code uploads.
- A Kanban board, chat wrapper, or multi-agent task launcher.
- A noisy subjective style linter. Any heuristic with a false-positive rate above 5% does not belong in Tier 1 findings and must be removed.

## 3. Development Principles

1. **English-only project artifacts.** All BlastDiff source code, code comments, commit messages, ADRs, UI copy, and documentation must be written in plain, unslopped English. (Verified by `scripts/check_constitution.py`; explicit multilingual test fixtures are exempt.)
2. **Pure core, thin shells.** Modules under `src/blastdiff/core/` perform pure data transformation with zero imports from `fastapi`, `uvicorn`, `typer`, `sqlite3`, or `subprocess`. System boundaries (`git_adapter.py`, `store.py`, `cli.py`, `server.py`, `mcp_server.py`) parse external inputs into immutable core models and pass them inward. (Verified by `scripts/check_constitution.py`.)
3. **One owner per state, strict types.** Review session state has a single owner (`store.py`). Core models use immutable dataclasses or Pydantic schemas so illegal states cannot be constructed.
4. **Tiered language support.** Universal Git features (story grouping, coverage mapping, round deltas, review threads, MCP) work for every language. Deep AST blast-radius analysis ships through the `LanguageAnalyzer` protocol, starting with rock-solid Python and TypeScript/JavaScript support.
5. **Behavior tests on real Git fixtures.** Tests run against real temporary Git repositories and real coverage files, asserting observable behavior instead of mocking internal helpers.
6. **Encode repeated lessons in structure.** Whenever the same mistake occurs twice, add a structural check (type, lint, constitution check, or regression test) rather than another paragraph of prose.

## 4. Feature Admission Gate

Every new feature proposal or PR must answer four questions before implementation starts:

1. **Weekly pain:** Which recurring code-review bottleneck does this eliminate for a developer reviewing AI or team diffs?
2. **Subtraction check:** Can we remove or simplify an existing screen, flag, or abstraction instead of adding a new one?
3. **Deterministic proof:** How can an automated test prove this feature works against a real Git repository fixture?
4. **Cold-start budget:** Does local analysis still complete in under 1 second with zero network calls?

If a proposal fails any question, do not ship it.

## 5. Enforcement Table

| Rule | Enforced By |
| :--- | :--- |
| English-only codebase & docs | `scripts/check_constitution.py` (`check_english_only`) |
| Pure core boundary (no HTTP/CLI/DB/subprocess in `core/`) | `scripts/check_constitution.py` (`check_core_purity`) |
| Unslopped documentation (banned filler words) | `scripts/check_constitution.py` (`check_unslop_docs`) |
| Real Git behavior & UTF-8 user repo support | `pytest tests/` |
| End-to-end UI + CLI + MCP proof | `.agents/skills/verify-blastdiff/SKILL.md` |
