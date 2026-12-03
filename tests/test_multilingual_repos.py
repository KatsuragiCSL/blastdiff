"""Multilingual and UTF-8 user repository behavior tests.

This file is intentionally named with 'multilingual' so it can embed Unicode/CJK
user repository fixtures verifying that BlastDiff supports non-English codebases
and review notes cleanly.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from blastdiff.engine import analyze_repository
from blastdiff.export import render_agent_repair_prompt
from blastdiff.server import create_app


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-c", "core.quotePath=false", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return proc.stdout.strip()


def test_multilingual_cjk_filenames_comments_and_review_notes(tmp_path: Path) -> None:
    repo = tmp_path / "multilingual-repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Dev")
    _git(repo, "config", "user.email", "dev@example.com")

    (repo / "src").mkdir()
    cjk_file = repo / "src" / "計費模組.py"
    cjk_file.write_text(
        "# 計算總金額\n"
        "def compute_fee(amount: float) -> float:\n"
        "    return amount * 1.05\n",
        encoding="utf-8",
    )
    (repo / "src" / "caller.py").write_text(
        "from src.計費模組 import compute_fee\n\n"
        "def run() -> float:\n"
        "    return compute_fee(100.0)\n",
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial multilingual commit")

    # Modify the CJK filename with a signature change and Unicode string
    cjk_file.write_text(
        "# 計算含稅總金額\n"
        "def compute_fee(amount: float, region: str) -> float:\n"
        "    label = '香港'\n"
        "    return amount * (1.0 if region == label else 1.05)\n",
        encoding="utf-8",
    )

    analysis = analyze_repository(repo)
    paths = [f.path for f in analysis.files]
    assert "src/計費模組.py" in paths
    assert analysis.blast_radius.signature_breaks >= 1
    assert analysis.blast_radius.unmodified_callers_total >= 1

    # Add a non-English review comment via HTTP API and export repair prompt
    client = TestClient(create_app(repo_path=repo))
    resp = client.post(
        "/api/threads",
        json={
            "file_path": "src/計費模組.py",
            "line": 2,
            "symbol_name": "compute_fee",
            "severity": "blocker",
            "body": "請同步更新 src/caller.py 入面嘅參數呼叫。",
        },
    )
    assert resp.status_code == 201

    reloaded = analyze_repository(repo)
    prompt = render_agent_repair_prompt(reloaded)
    assert "src/計費模組.py:2" in prompt
    assert "請同步更新 src/caller.py 入面嘅參數呼叫。" in prompt
