# Changelog

All notable changes to BlastDiff are documented in this file.

## [0.1.2] - 2026-12-04

### Added

- Clickable filter pills (`Untouched Callers`, `In This Diff`, `Tests`, `Calls / Deps`) in the Symbol Impact Drawer to isolate a single finding category.
- Per-file Ignore / Mark Reviewed controls in both the left Story Order sidebar and center Diff View header, with a collapsible `IGNORED` section, `Undo` toast, `Restore` / `Restore all`, and `localStorage` persistence per repository.
- Per-hunk `Hide` / `Expand` collapse controls on every diff block in the center Diff View (with per-file `Expand N` shortcut and `localStorage` persistence).

## [0.1.1] - 2026-12-04

### Fixed

- Use absolute GitHub URLs for README screenshots and documentation links so images and links render on PyPI.

## [0.1.0] - 2026-12-04

### Added
- Local-first Web Review Workbench (`blastdiff` / `blastdiff open`) with Story Order grouping (`CONTRACT & SCHEMA` -> `CORE LOGIC` -> `TESTS` -> `CONFIG` -> `DOCS`), Unified/Split diff modes, and keyboard navigation (`j`/`k`/`u`/`s`/`d`/`r`/`e`).
- Deterministic `tree-sitter` AST blast-radius analysis for Python, TypeScript, JavaScript, Go, and Rust detecting signature changes, removed symbols, and untouched external callers.
- Diff-aware bidirectional symbol impact drawer: click any identifier (function, method, class, variable, or attribute) inside the diff view to inspect `Called By` (`Untouched External`, `In This Diff`, `Tests`) and `Calls / Depends On` (highlighting dependencies also modified in the diff), with automatic `Diff Only` preview for changed items.
- Clickable Caller Context Preview slide-over drawer with `Diff Only | Full Context` toggle, VS Code jump link, and inline review comments on callers.
- Line-level test coverage proof mapping for Cobertura `coverage.xml` and `lcov.info` plus `blastdiff verify -- <command>`.
- Tier-1 hard-fact hazards (`signature_break`, `removed_symbol`, `layer_violation` via `.blastdiff.toml`, `swallowed_exception`, `debug_leftover`, `hardcoded_secret`).
- Review Rounds (`Delta Since Round N`) and content-anchored review threads stored exclusively inside `.git/blastdiff/state.db` for zero working-tree pollution.
- Agent-agnostic repair loop via Markdown prompt export (`blastdiff export`) and a JSON-RPC 2.0 stdio MCP server (`blastdiff mcp`, 7 tools).
- Terminal CI gate (`blastdiff check --fail-on-hazard --json`) and full UTF-8/multilingual repository support.
- Single-process `git cat-file --batch` blob reading, vendor/minified JS exclusion, and content-hashed LRU AST caching.
