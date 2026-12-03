# Contributing to BlastDiff

Thank you for contributing to BlastDiff.
Read [CONSTITUTION.md](./CONSTITUTION.md) before opening a pull request. Every pull request must satisfy the four-question Feature Admission Gate.

## Development Setup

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

## Running Checks

Every pull request must pass both the structural constitution checks and the behavior test suite:

```bash
python scripts/check_constitution.py
pytest -q
```

## Adding a New Language Analyzer

BlastDiff supports universal Git diff grouping, coverage proof mapping, review threads, round deltas, and MCP export for every language.
To add AST blast-radius analysis for a new language (such as Java, C#, or C/C++):

1. Install the corresponding `tree-sitter-<lang>` package in `pyproject.toml`.
2. Add `src/blastdiff/core/languages/<lang>_lang.py` implementing the `LanguageAnalyzer` protocol (`analyze_file(file_path, source) -> FileSymbols`).
3. Register the analyzer in `src/blastdiff/core/languages/base.py`.
4. Add a real temporary Git repository test in `tests/` proving signature-break detection and untouched-caller reporting for that language.

## Code Standards

- Write all code, comments, UI copy, commit messages, and documentation in plain English.
- Keep `src/blastdiff/core/` pure (zero HTTP, CLI, database, or subprocess imports).
- Assert observable behavior against real Git repository fixtures instead of mocking unified diff strings.
