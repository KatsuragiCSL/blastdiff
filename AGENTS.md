# Agent Instructions for BlastDiff

Read `CONSTITUTION.md` before designing or editing anything in this repository.

## Mandatory Rules

1. **English only in this repo.** Write all code, comments, docs, ADRs, UI copy, and commit messages in plain English. User repositories analyzed by BlastDiff must still support full UTF-8 and multilingual content.
2. **Respect the core boundary.** `src/blastdiff/core/` must remain pure: never import `fastapi`, `uvicorn`, `typer`, `sqlite3`, `httpx`, or `subprocess` inside `core/`.
3. **Never pollute user repositories.** Runtime session data belongs exclusively inside `.git/blastdiff/`.
4. **Data shape first.** Define or update types in `src/blastdiff/core/models.py` before writing logic.
5. **Test against real Git repos.** Add behavior tests using temporary Git repositories in `tests/`; do not mock `git diff` output strings when a real repo fixture works.
6. **Run both checks before finishing any change:**
   - `python scripts/check_constitution.py`
   - `pytest -q`
7. **Keep the decision trail updated.** Append non-trivial architectural choices to `decisions.tsv`.
