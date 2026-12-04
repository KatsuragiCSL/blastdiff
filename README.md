# BlastDiff

Local-first diff review and blast-radius workbench before `git push`.

AI coding agents edit twenty files in two minutes.
`git diff` still dumps those changes in alphabetical order with no call-graph impact, no line-level test coverage proof, and no way to review only what changed in round two.

BlastDiff runs locally, offline, with zero API keys and zero LLM guesswork. It parses your diff and repository with `tree-sitter`, traces signature breaks to untouched callers, intersects added lines with real test coverage, and closes the fix loop with Claude Code, Codex, Cursor, or Antigravity over Markdown or MCP.

![BlastDiff Local Review Workbench](https://raw.githubusercontent.com/KatsuragiCSL/blastdiff/main/docs/assets/workbench-overview.png)

## Why BlastDiff

- **Deterministic proof first.** Every finding cites a `file:line`, an AST caller edge, or a line-level coverage record. Core analysis runs offline in under one second.
- **Story order, not alphabetical order.** Files sort by review risk: `CONTRACT & SCHEMA` -> `CORE LOGIC` -> `TESTS` -> `CONFIG` -> `DOCS`.
- **AST blast radius & caller preview.** Detects changed or removed function and class signatures in Python, TypeScript, JavaScript, Go, and Rust, lists every untouched external caller in the repository, and lets you inspect surrounding code or jump to VS Code in one click.
- **Diff-aware bidirectional symbol impact.** Click any function, method, class, or variable inside the diff view to inspect `Called By` (`Untouched External`, `In This Diff`, `Tests`) and `Calls / Depends On` (highlighting dependencies also modified in this diff), with automatic `Diff Only` preview for changed items.
- **Line-level coverage proof.** Reads standard Cobertura `coverage.xml` or `lcov.info` (or runs your test command via `blastdiff verify`) and marks added lines as executed or uncovered directly in the diff gutter.
- **Review Rounds (delta-of-delta).** After leaving comments and asking an agent to fix them, toggle **Delta Since Round N** to inspect only the files touched since your previous review pass.
- **Zero repository pollution.** Sessions, comments, and round snapshots live strictly inside `.git/blastdiff/state.db`. Running `blastdiff` never modifies `git status`.
- **Agent-agnostic repair loop.** Export a structured Markdown repair prompt in one click, or connect any MCP-capable coding agent via `blastdiff mcp`.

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

# Run tests and attach proof to the active review session
blastdiff verify -- pytest --cov=src --cov-report=xml

# Print the Markdown repair prompt for open review threads and hazards
blastdiff export

# Start the stdio MCP server for Claude Code, Codex, Cursor, or Antigravity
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

Connect any MCP client to `blastdiff mcp` (stdio JSON-RPC 2.0). Available tools:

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
