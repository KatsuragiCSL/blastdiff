"""Structural enforcement for CONSTITUTION.md rules.

Run via: python scripts/check_constitution.py
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE_DIR = ROOT / "src" / "blastdiff" / "core"

FORBIDDEN_CORE_IMPORTS = {
    "fastapi",
    "starlette",
    "uvicorn",
    "typer",
    "rich",
    "sqlite3",
    "subprocess",
    "httpx",
    "urllib",
    "webbrowser",
}

BANNED_SLOP_WORDS = [
    "delve",
    "tapestry",
    "vibrant",
    "testament",
    "pivotal",
    "seamless",
    "seamlessly",
    "utilize",
    "leverage",
    "north star",
    "flywheel",
    "paradigm",
    "synergy",
]

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]")


def check_core_purity() -> list[str]:
    errors: list[str] = []
    if not CORE_DIR.exists():
        return errors
    for py_file in sorted(CORE_DIR.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top in FORBIDDEN_CORE_IMPORTS:
                        errors.append(
                            f"[core-purity] {py_file.relative_to(ROOT)}:{node.lineno} imports forbidden module '{top}'"
                        )
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                if top in FORBIDDEN_CORE_IMPORTS:
                    errors.append(
                        f"[core-purity] {py_file.relative_to(ROOT)}:{node.lineno} imports from forbidden module '{top}'"
                    )
    return errors


def check_english_only() -> list[str]:
    errors: list[str] = []
    targets: list[Path] = []
    for rel in ("README.md", "CONSTITUTION.md", "AGENTS.md", "decisions.tsv"):
        p = ROOT / rel
        if p.exists():
            targets.append(p)
    for folder in ("src", "docs", "scripts"):
        d = ROOT / folder
        if d.exists():
            for f in sorted(d.rglob("*")):
                if f.is_file() and f.suffix in {".py", ".md", ".html", ".css", ".js", ".yml", ".yaml", ".toml"}:
                    targets.append(f)
    # Check tests too, except explicit unicode/multilingual fixture test files
    tests_dir = ROOT / "tests"
    if tests_dir.exists():
        for f in sorted(tests_dir.rglob("*.py")):
            if "unicode" in f.name or "multilingual" in f.name:
                continue
            targets.append(f)

    for path in targets:
        text = path.read_text(encoding="utf-8", errors="replace")
        for idx, line in enumerate(text.splitlines(), start=1):
            if CJK_RE.search(line):
                errors.append(
                    f"[english-only] {path.relative_to(ROOT)}:{idx} contains non-English CJK characters"
                )
    return errors


def check_unslop_docs() -> list[str]:
    errors: list[str] = []
    doc_files: list[Path] = []
    for rel in ("README.md", "CONSTITUTION.md", "AGENTS.md"):
        p = ROOT / rel
        if p.exists():
            doc_files.append(p)
    docs_dir = ROOT / "docs"
    if docs_dir.exists():
        doc_files.extend(sorted(docs_dir.rglob("*.md")))

    for path in doc_files:
        text = path.read_text(encoding="utf-8", errors="replace")
        for idx, line in enumerate(text.splitlines(), start=1):
            low = line.lower()
            for word in BANNED_SLOP_WORDS:
                if re.search(rf"\b{re.escape(word)}\b", low):
                    errors.append(
                        f"[unslop-docs] {path.relative_to(ROOT)}:{idx} contains banned slop word '{word}'"
                    )
    return errors


def main() -> int:
    all_errors = [
        *check_core_purity(),
        *check_english_only(),
        *check_unslop_docs(),
    ]
    if all_errors:
        print("Constitution check FAILED:")
        for err in all_errors:
            print("  -", err)
        return 1
    print("Constitution check PASSED (core-purity, english-only, unslop-docs).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
