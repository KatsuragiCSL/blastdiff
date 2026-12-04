# BlastDiff

[![PyPI version](https://img.shields.io/pypi/v/blastdiff)](https://pypi.org/project/blastdiff/)
[![Python 3.11+](https://img.shields.io/pypi/pyversions/blastdiff)](https://pypi.org/project/blastdiff/)
[![License: MIT](https://img.shields.io/github/license/KatsuragiCSL/blastdiff)](https://github.com/KatsuragiCSL/blastdiff/blob/main/LICENSE)

**Local-first pre-push diff review and blast-radius workbench.**

Your coding agent edits 15 files in two minutes, adds a required parameter to a shared function, updates one unit test, and reports "all tests pass." Meanwhile, two untouched callers outside the diff are now broken, and half the new branches were never executed.

BlastDiff catches those regressions locally *before* `git push`—offline, in under a second, with zero API keys and zero LLM guesswork.

```bash
# Run inside any local Git repository (no install needed)
uvx blastdiff
```

![BlastDiff Local Review Workbench](https://raw.githubusercontent.com/KatsuragiCSL/blastdiff/main/docs/assets/workbench-overview.png)

## Why Not `git diff`, GitHub PR View, or an LLM Bot?

| Capability | `git diff` | GitHub PR View | LLM PR Bots | **BlastDiff** |
| :--- | :---: | :---: | :---: | :---: |
| Runs locally before `git push` (offline, zero upload) | Yes | No | No | **Yes** |
| Finds **untouched callers outside your diff** (`tree-sitter`) | No | No | Unreliable | **Yes** |
| Overlays line-level `coverage.xml` / `lcov.info` onto added lines | No | No | No | **Yes** |
| Review Rounds delta-of-delta (**Since R1**) | No | Partial | No | **Yes** |
| Feeds review threads straight back to local agents via **MCP** | No | No | No | **Yes** |

## Key Features

- **Story order & triage controls.** Sorts files by review risk (`CONTRACT & SCHEMA` -> `CORE LOGIC` -> `TESTS` -> `CONFIG` -> `DOCS`) instead of alphabetical order. Collapse individual diff hunks or ignore reviewed files as you go.
- **Whole-repo AST blast radius (`tree-sitter`).** Detects changed or removed exported signatures in Python, TypeScript, JavaScript, Go, and Rust, lists every untouched external caller in the repository, and lets you inspect surrounding code or jump to VS Code in one click.
- **Diff-aware bidirectional symbol impact.** Click any function, method, class, or variable inside the diff view to inspect `Called By` (`Untouched External`, `In This Diff`, `Tests`) and `Calls / Depends On` (highlighting dependencies also modified in this branch), with clickable category filters and instant `Diff Only` preview.
- **Line-level coverage proof.** Reads standard Cobertura `coverage.xml` or `lcov.info` (or runs your test command via `blastdiff verify`) and marks added lines as executed or uncovered directly in the diff gutter.
- **Review Rounds (delta-of-delta).** After leaving comments and asking an agent to fix them, toggle **Since R1** to inspect only the files touched since your previous review pass.
- **Zero repository pollution.** Sessions, comments, and round snapshots live strictly inside `.git/blastdiff/state.db`. Running `blastdiff` never modifies `git status`.
- **Agent-agnostic repair loop.** Export a structured Markdown repair prompt in one click, or connect Claude Code, Codex, Cursor, or Antigravity via `blastdiff mcp`.

![BlastDiff Symbol Impact Drawer](https://raw.githubusercontent.com/KatsuragiCSL/blastdiff/main/docs/assets/symbol-impact.png)

## Install

Requires Python 3.11+ and Git.

```bash
# Run immediately with uv
uvx blastdiff

# Or install globally with pipx / pip
pipx install blastdiff
# pip install blastdiff
```

To install from source:

```bash
git clone https://github.com/KatsuragiCSL/blastdiff.git
cd blastdiff
python -m venv .venv
# Windows
.\.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -e ".[dev]"
```

## Quick Start

Run inside any Git repository with uncommitted changes, on a feature branch, or even on a clean working tree (use the top bar selector to switch to `HEAD~1` or any branch):

```bash
# Open the local Web Review Workbench at http://127.0.0.1:4173
blastdiff

# Review changes against a base branch or commit
blastdiff open --base main

# Fast terminal check for pre-push hooks and CI
blastdiff check --fail-on-hazard

# Run tests and attach coverage proof to the active review session
blastdiff verify -- pytest --cov=src --cov-report=xml

# Print the Markdown repair prompt for open review threads and hazards
blastdiff export

# Start the stdio MCP server
blastdiff mcp
```

## Tier-1 Hard-Fact Hazards

BlastDiff avoids subjective style warnings. Core hazards report concrete structural defects only:

| Kind | Severity | What It Proves |
| :--- | :--- | :--- |
| `signature_break` | Critical | An exported symbol signature changed while one or more external callers remain untouched. |
| `removed_symbol` | Critical | An exported symbol was deleted while external callers still reference it. |
| `layer_violation` | High | An import violates an explicit architecture rule in `.blastdiff.toml`. |
| `swallowed_exception` | High | Added lines introduce an empty `except: pass` or empty `catch {}` block. |
| `debug_leftover` | Medium | Added lines in non-test files introduce `breakpoint()`, `pdb.set_trace()`, or `debugger;`. |
| `hardcoded_secret` | Critical | Added lines match high-confidence credential token patterns. |

## Optional Architecture Rules (`.blastdiff.toml`)

Add `.blastdiff.toml` at your repository root to enforce import boundaries during local review:

```toml
[[arch.rules]]
name = "no-ui-to-db"
source_glob = "src/ui/**"
forbid_import = "db/client"
reason = "UI modules must call API services rather than database clients."
```

## MCP Integration

Connect Claude Code, Cursor, Codex, or any stdio MCP client to `blastdiff mcp`:

```json
{
  "mcpServers": {
    "blastdiff": {
      "command": "uvx",
      "args": ["blastdiff", "mcp"]
    }
  }
}
```

Available tools:
- `blastdiff_analyze`
- `blastdiff_list_threads`
- `blastdiff_resolve_thread`
- `blastdiff_get_blast_radius`
- `blastdiff_get_symbol_impact`
- `blastdiff_export_prompt`
- `blastdiff_get_round_delta`

## Language Support

- **All Git languages:** Story grouping, coverage proof mapping (`coverage.xml` / `lcov.info`), content-anchored review threads, round deltas, base-ref switching, Markdown export, and MCP.
- **Deep AST blast radius & symbol impact (`tree-sitter`):** Python, TypeScript, JavaScript, Go, and Rust. Adding a new language requires implementing one module against the `LanguageAnalyzer` protocol. See [CONTRIBUTING.md](https://github.com/KatsuragiCSL/blastdiff/blob/main/CONTRIBUTING.md).

## Project Governance

BlastDiff follows [CONSTITUTION.md](https://github.com/KatsuragiCSL/blastdiff/blob/main/CONSTITUTION.md), enforced in CI by `scripts/check_constitution.py`:

```bash
python scripts/check_constitution.py
pytest -q
```

## License

MIT. See [LICENSE](https://github.com/KatsuragiCSL/blastdiff/blob/main/LICENSE).
