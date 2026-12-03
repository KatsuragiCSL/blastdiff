"""End-to-end behavioral tests against real temporary Git repositories."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from blastdiff.cli import app as cli_app
from blastdiff.core.models import HazardKind, HazardSeverity, ProofStatus, StoryBucket
from blastdiff.engine import analyze_repository, run_verification
from blastdiff.export import render_agent_repair_prompt
from blastdiff.mcp_server import handle_mcp_request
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


def _init_repo(tmp_path: Path, name: str = "demo-repo") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test Engineer")
    _git(repo, "config", "user.email", "engineer@example.com")
    return repo


def _commit_all(repo: Path, message: str) -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def test_python_signature_break_blast_radius_and_zero_repo_pollution(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "py-billing")
    (repo / "src").mkdir()
    (repo / "tests").mkdir()

    (repo / "src" / "billing.py").write_text(
        "def calculate_total(amount: float) -> float:\n"
        "    return round(amount * 1.1, 2)\n",
        encoding="utf-8",
    )
    (repo / "src" / "checkout.py").write_text(
        "from src.billing import calculate_total\n\n"
        "def run_checkout(subtotal: float) -> float:\n"
        "    return calculate_total(subtotal)\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_billing.py").write_text(
        "from src.billing import calculate_total\n\n"
        "def test_total() -> None:\n"
        "    assert calculate_total(10.0) == 11.0\n",
        encoding="utf-8",
    )
    _commit_all(repo, "initial billing implementation")

    # Introduce a breaking signature change without updating src/checkout.py
    (repo / "src" / "billing.py").write_text(
        "def calculate_total(amount: float, currency: str) -> float:\n"
        "    if currency == 'USD':\n"
        "        return round(amount * 1.1, 2)\n"
        "    return round(amount, 2)\n",
        encoding="utf-8",
    )

    analysis = analyze_repository(repo)

    assert analysis.repo_name == "py-billing"
    assert analysis.analysis_ms < 1500
    assert len(analysis.files) == 1

    billing_file = analysis.files[0]
    assert billing_file.path == "src/billing.py"
    assert billing_file.story_bucket == StoryBucket.CONTRACT
    assert analysis.blast_radius.signature_breaks >= 1
    assert analysis.blast_radius.unmodified_callers_total >= 1

    sig_hazards = [h for h in analysis.hazards if h.kind == HazardKind.SIGNATURE_BREAK]
    assert len(sig_hazards) == 1
    assert sig_hazards[0].severity == HazardSeverity.CRITICAL
    assert "src/checkout.py" in sig_hazards[0].evidence

    assert any("test_billing.py" in t for t in billing_file.reaching_tests)
    assert billing_file.proof_status == ProofStatus.REACHED_BY_TESTS

    # Verify zero working-tree pollution: state.db must live inside .git/blastdiff/
    assert (repo / ".git" / "blastdiff" / "state.db").exists()
    porcelain = _git(repo, "status", "--porcelain")
    assert "blastdiff" not in porcelain
    assert ".blastdiff" not in porcelain


def test_typescript_blast_radius_arch_rules_and_tier1_hazards(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "ts-app")
    (repo / "src" / "api").mkdir(parents=True)
    (repo / "src" / "ui").mkdir(parents=True)
    (repo / "src" / "db").mkdir(parents=True)

    (repo / ".blastdiff.toml").write_text(
        '[[arch.rules]]\n'
        'name = "no-ui-to-db"\n'
        'source_glob = "src/ui/**"\n'
        'forbid_import = "db/client"\n'
        'reason = "UI components must call API modules instead of DB clients directly."\n',
        encoding="utf-8",
    )
    (repo / "src" / "db" / "client.ts").write_text(
        "export function queryUsers(): string[] { return []; }\n",
        encoding="utf-8",
    )
    (repo / "src" / "api" / "auth.ts").write_text(
        "export function verifyToken(token: string): boolean {\n"
        "  return token.length > 0;\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "src" / "ui" / "panel.ts").write_text(
        "import { verifyToken } from '../api/auth';\n\n"
        "export function renderPanel(tok: string): boolean {\n"
        "  return verifyToken(tok);\n"
        "}\n",
        encoding="utf-8",
    )
    _commit_all(repo, "initial ts app")

    # Change auth signature + introduce layer violation + empty catch + debugger
    (repo / "src" / "api" / "auth.ts").write_text(
        "export function verifyToken(token: string, strict: boolean): boolean {\n"
        "  debugger;\n"
        "  try {\n"
        "    return strict ? token.length > 8 : token.length > 0;\n"
        "  } catch (err) {}\n"
        "  return false;\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "src" / "ui" / "view.ts").write_text(
        "import { queryUsers } from '../db/client';\n\n"
        "export function listView(): string[] {\n"
        "  return queryUsers();\n"
        "}\n",
        encoding="utf-8",
    )

    analysis = analyze_repository(repo)
    kinds = {h.kind for h in analysis.hazards}

    assert analysis.arch_rules_loaded == 1
    assert HazardKind.SIGNATURE_BREAK in kinds
    assert HazardKind.LAYER_VIOLATION in kinds
    assert HazardKind.SWALLOWED_EXCEPTION in kinds
    assert HazardKind.DEBUG_LEFTOVER in kinds


def test_coverage_xml_and_lcov_proof_mapping(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "cov-repo")
    (repo / "src").mkdir()
    (repo / "src" / "calc.py").write_text(
        "def add(a: int, b: int) -> int:\n"
        "    return a + b\n",
        encoding="utf-8",
    )
    _commit_all(repo, "init calc")

    (repo / "src" / "calc.py").write_text(
        "def add(a: int, b: int) -> int:\n"
        "    result = a + b\n"
        "    if result < 0:\n"
        "        return 0\n"
        "    return result\n",
        encoding="utf-8",
    )

    # Cobertura XML: line 2 hit, line 4 missed
    (repo / "coverage.xml").write_text(
        '<?xml version="1.0" ?>\n'
        '<coverage version="7.0">\n'
        '  <packages><package name="src"><classes>\n'
        '    <class filename="src/calc.py" name="calc.py">\n'
        '      <lines>\n'
        '        <line number="2" hits="3"/>\n'
        '        <line number="3" hits="3"/>\n'
        '        <line number="4" hits="0"/>\n'
        '        <line number="5" hits="3"/>\n'
        '      </lines>\n'
        '    </class>\n'
        '  </classes></package></packages>\n'
        '</coverage>\n',
        encoding="utf-8",
    )

    analysis = analyze_repository(repo)
    assert analysis.proof.coverage_source is not None
    assert analysis.proof.covered_added_lines >= 2
    assert analysis.proof.uncovered_added_lines == 1
    assert analysis.files[0].proof_status == ProofStatus.UNVERIFIED

    # Now switch to LCOV with 100% coverage on added lines
    (repo / "coverage.xml").unlink()
    (repo / "lcov.info").write_text(
        "SF:src/calc.py\n"
        "DA:2,2\n"
        "DA:3,2\n"
        "DA:4,1\n"
        "DA:5,2\n"
        "end_of_record\n",
        encoding="utf-8",
    )
    analysis_lcov = analyze_repository(repo)
    assert analysis_lcov.proof.uncovered_added_lines == 0
    assert analysis_lcov.proof.covered_added_lines >= 3
    assert analysis_lcov.files[0].proof_status == ProofStatus.PROVEN_BY_COVERAGE


def test_review_rounds_delta_web_api_export_and_mcp_loop(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "loop-repo")
    (repo / "src").mkdir()
    (repo / "src" / "service.py").write_text(
        "def process(x: int) -> int:\n    return x\n",
        encoding="utf-8",
    )
    (repo / "src" / "helper.py").write_text(
        "def helper() -> str:\n    return 'ok'\n",
        encoding="utf-8",
    )
    _commit_all(repo, "baseline")

    # Round 1 changes
    (repo / "src" / "service.py").write_text(
        "def process(x: int) -> int:\n    return x * 2\n",
        encoding="utf-8",
    )
    (repo / "src" / "helper.py").write_text(
        "def helper() -> str:\n    return 'updated'\n",
        encoding="utf-8",
    )

    app = create_app(repo_path=repo)
    client = TestClient(app)

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    # Serve dashboard HTML
    home = client.get("/")
    assert home.status_code == 200
    assert "BlastDiff" in home.text

    r1 = client.get("/api/analysis")
    assert r1.status_code == 200
    data1 = r1.json()
    assert data1["current_round"] == 1
    svc_file = next(f for f in data1["files"] if f["path"] == "src/service.py")
    hunk_fp = svc_file["hunks"][0]["fingerprint"]

    # Reviewer leaves an inline comment
    created = client.post(
        "/api/threads",
        json={
            "file_path": "src/service.py",
            "line": 2,
            "symbol_name": "process",
            "hunk_fingerprint": hunk_fp,
            "severity": "blocker",
            "body": "Guard against negative values before multiplying.",
        },
    )
    assert created.status_code == 201
    thread_id = created.json()["id"]

    # Export Agent Repair Prompt
    exp = client.get("/api/export")
    assert exp.status_code == 200
    prompt_md = exp.json()["markdown"]
    assert "src/service.py:2" in prompt_md
    assert "Guard against negative values" in prompt_md

    # Agent edits ONLY src/service.py -> Round 2
    (repo / "src" / "service.py").write_text(
        "def process(x: int) -> int:\n"
        "    if x < 0:\n"
        "        raise ValueError('negative')\n"
        "    return x * 2\n",
        encoding="utf-8",
    )

    r2 = client.get("/api/analysis")
    assert r2.status_code == 200
    data2 = r2.json()
    assert data2["current_round"] == 2
    delta = data2["delta_since_last_round"]
    assert delta is not None
    assert "src/service.py" in delta["changed_files"]
    assert "src/helper.py" in delta["unchanged_files"]

    # Agent resolves the thread over MCP JSON-RPC
    init_resp = handle_mcp_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, str(repo))
    assert init_resp is not None and "result" in init_resp

    list_resp = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "blastdiff_list_threads", "arguments": {"status": "open"}},
        },
        str(repo),
    )
    assert list_resp is not None
    list_text = list_resp["result"]["content"][0]["text"]
    assert thread_id in list_text

    res_resp = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "blastdiff_resolve_thread",
                "arguments": {"thread_id": thread_id, "status": "resolved"},
            },
        },
        str(repo),
    )
    assert res_resp is not None and not res_resp["result"].get("isError", False)

    # Confirm thread is resolved in subsequent analysis
    r3 = analyze_repository(repo)
    resolved = [t for t in r3.threads if t.id == thread_id]
    assert len(resolved) == 1
    assert resolved[0].status == "resolved"
    assert "No open review threads" in render_agent_repair_prompt(r3, include_hazards=False)


def test_cli_check_and_verify_commands(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "cli-repo")
    (repo / "app.py").write_text("def greet(name: str) -> str:\n    return f'hi {name}'\n", encoding="utf-8")
    _commit_all(repo, "init")

    # Add a swallowed exception (HIGH) and debug leftover (MEDIUM)
    (repo / "app.py").write_text(
        "def greet(name: str) -> str:\n"
        "    breakpoint()\n"
        "    try:\n"
        "        return f'hi {name}'\n"
        "    except Exception:\n"
        "        pass\n",
        encoding="utf-8",
    )

    runner = CliRunner()
    res = runner.invoke(cli_app, ["check", "--repo", str(repo), "--json", "--fail-on-hazard"])
    assert res.exit_code == 1
    payload = json.loads(res.stdout)
    kinds = {h["kind"] for h in payload["hazards"]}
    assert "debug_leftover" in kinds
    assert "swallowed_exception" in kinds

    # Run verification command via engine
    verify = run_verification(repo, [sys.executable, "-c", "print('verified ok')"])
    assert verify["passed"] is True
    assert "verified ok" in verify["output"]
    assert verify["analysis"].proof.last_verify_passed is True


def test_file_context_endpoint_and_path_traversal_guard(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "ctx-repo")
    (repo / "src").mkdir()
    (repo / "src" / "checkout.py").write_text(
        "from src.billing import calculate_total\n\n"
        "def run_checkout(subtotal: float) -> float:\n"
        "    return calculate_total(subtotal)\n",
        encoding="utf-8",
    )
    _commit_all(repo, "init checkout")

    outside = tmp_path / "secret.txt"
    outside.write_text("TOP_SECRET", encoding="utf-8")

    client = TestClient(create_app(repo_path=repo))

    ok = client.get("/api/file-context", params={"path": "src/checkout.py", "line": 4, "radius": 2})
    assert ok.status_code == 200
    payload = ok.json()
    assert payload["file_path"] == "src/checkout.py"
    assert payload["target_line"] == 4
    assert payload["language"] == "python"
    assert any(item["lineno"] == 4 and "calculate_total" in item["content"] for item in payload["lines"])

    # Path traversal and .git internals must be rejected with HTTP 400
    traversal = client.get("/api/file-context", params={"path": "../secret.txt", "line": 1})
    assert traversal.status_code == 400

    git_internal = client.get("/api/file-context", params={"path": ".git/config", "line": 1})
    assert git_internal.status_code == 400


def test_bidirectional_symbol_impact_for_functions_and_variables(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "sym-impact")
    (repo / "src").mkdir()
    (repo / "tests").mkdir()

    (repo / "src" / "tax.py").write_text(
        "DEFAULT_TAX_RATE = 0.08\n\n"
        "def compute_tax(subtotal: float) -> float:\n"
        "    return subtotal * DEFAULT_TAX_RATE\n",
        encoding="utf-8",
    )
    (repo / "src" / "billing.py").write_text(
        "from src.tax import compute_tax\n\n"
        "def build_invoice(subtotal: float) -> float:\n"
        "    fee = compute_tax(subtotal)\n"
        "    total = subtotal + fee\n"
        "    return total\n",
        encoding="utf-8",
    )
    (repo / "src" / "checkout.py").write_text(
        "from src.billing import build_invoice\n\n"
        "def run_order(amount: float) -> float:\n"
        "    return build_invoice(amount)\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_billing.py").write_text(
        "from src.billing import build_invoice\n\n"
        "def test_invoice() -> None:\n"
        "    assert build_invoice(100.0) == 108.0\n",
        encoding="utf-8",
    )
    _commit_all(repo, "initial")

    # Modify BOTH upstream compute_tax AND billing.build_invoice (leave checkout.py untouched)
    (repo / "src" / "tax.py").write_text(
        "DEFAULT_TAX_RATE = 0.10\n\n"
        "def compute_tax(subtotal: float) -> float:\n"
        "    return round(subtotal * DEFAULT_TAX_RATE, 2)\n",
        encoding="utf-8",
    )
    (repo / "src" / "billing.py").write_text(
        "from src.tax import compute_tax\n\n"
        "def build_invoice(subtotal: float) -> float:\n"
        "    fee = compute_tax(subtotal)\n"
        "    total = subtotal + fee + 1.0\n"
        "    return total\n",
        encoding="utf-8",
    )

    client = TestClient(create_app(repo_path=repo))
    assert client.get("/api/analysis").status_code == 200

    # 1. Function symbol impact: build_invoice
    fn_resp = client.get(
        "/api/symbol-impact",
        params={"path": "src/billing.py", "line": 3, "symbol": "build_invoice"},
    )
    assert fn_resp.status_code == 200
    fn_data = fn_resp.json()
    assert fn_data["inferred_kind"] == "function"
    assert any(o["file_path"] == "src/checkout.py" for o in fn_data["downstream_untouched"])
    assert any(o["file_path"] == "tests/test_billing.py" for o in fn_data["downstream_tests"])
    # Upstream callee compute_tax must be flagged as changed_in_diff=True!
    assert any(
        u["name"] == "compute_tax" and u["changed_in_diff"] is True
        for u in fn_data["upstream"]
    )

    # 2. Local variable impact: `fee` inside build_invoice (scoped cleanly to local function!)
    var_resp = client.get(
        "/api/symbol-impact",
        params={"path": "src/billing.py", "line": 5, "symbol": "fee"},
    )
    assert var_resp.status_code == 200
    var_data = var_resp.json()
    assert var_data["inferred_kind"] == "variable"
    assert var_data["scope"] == "local"
    assert any(u["kind"] == "write" and u["line"] == 4 for u in var_data["upstream"])
    assert any(o["role"] == "read" and o["line"] == 5 for o in var_data["downstream_in_diff"])
    assert len(var_data["downstream_untouched"]) == 0

    # 3. MCP tool `blastdiff_get_symbol_impact`
    mcp_resp = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {
                "name": "blastdiff_get_symbol_impact",
                "arguments": {
                    "file_path": "src/billing.py",
                    "line": 3,
                    "symbol": "build_invoice",
                },
            },
        },
        str(repo),
    )
    assert mcp_resp is not None and not mcp_resp["result"].get("isError", False)
    mcp_payload = json.loads(mcp_resp["result"]["content"][0]["text"])
    assert mcp_payload["symbol"] == "build_invoice"
    assert mcp_payload["upstream_changed_in_diff_count"] >= 1


def test_refs_endpoint_and_clean_repo_base_ref_switching(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "refs-repo")
    (repo / "app.py").write_text("def v1() -> int:\n    return 1\n", encoding="utf-8")
    _commit_all(repo, "commit one")
    (repo / "app.py").write_text("def v1() -> int:\n    return 2\n", encoding="utf-8")
    _commit_all(repo, "commit two")

    client = TestClient(create_app(repo_path=repo))

    refs_resp = client.get("/api/refs")
    assert refs_resp.status_code == 200
    refs_data = refs_resp.json()
    assert refs_data["current_branch"] == "main"
    assert len(refs_data["recent_commits"]) == 2

    # Clean working tree vs HEAD -> 0 files
    clean_resp = client.get("/api/analysis")
    assert clean_resp.status_code == 200
    assert len(clean_resp.json()["files"]) == 0

    # Switch base_ref to HEAD~1 -> shows commit two diff immediately
    prev_resp = client.get("/api/analysis", params={"base_ref": "HEAD~1"})
    assert prev_resp.status_code == 200
    assert len(prev_resp.json()["files"]) == 1
    assert prev_resp.json()["files"][0]["path"] == "app.py"


def test_go_signature_break_blast_radius_and_symbol_impact(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "go-billing")
    (repo / "pkg" / "billing").mkdir(parents=True)
    (repo / "pkg" / "checkout").mkdir(parents=True)

    (repo / "pkg" / "billing" / "billing.go").write_text(
        "package billing\n\n"
        "func CalculateInvoice(cents int) int {\n"
        "    return cents\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "checkout" / "checkout.go").write_text(
        'package checkout\n\n'
        'import "demo/pkg/billing"\n\n'
        "func RunOrder(subtotal int) int {\n"
        "    return billing.CalculateInvoice(subtotal)\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "billing" / "billing_test.go").write_text(
        "package billing\n\n"
        "func TestCalculateInvoice() {\n"
        "    _ = CalculateInvoice(100)\n"
        "}\n",
        encoding="utf-8",
    )
    _commit_all(repo, "initial go billing")

    # Break exported Go function signature without updating checkout.go
    (repo / "pkg" / "billing" / "billing.go").write_text(
        "package billing\n\n"
        "func CalculateInvoice(cents int, currency string) int {\n"
        "    if currency == \"USD\" {\n"
        "        return cents + 10\n"
        "    }\n"
        "    return cents\n"
        "}\n",
        encoding="utf-8",
    )

    analysis = analyze_repository(repo)
    assert analysis.blast_radius.signature_breaks >= 1
    assert analysis.blast_radius.unmodified_callers_total >= 1
    sig_hazards = [h for h in analysis.hazards if h.kind == HazardKind.SIGNATURE_BREAK]
    assert len(sig_hazards) == 1
    assert "pkg/checkout/checkout.go" in sig_hazards[0].evidence
    assert any("billing_test.go" in t for t in analysis.files[0].reaching_tests)

    client = TestClient(create_app(repo_path=repo))
    assert client.get("/api/analysis").status_code == 200
    imp = client.get(
        "/api/symbol-impact",
        params={"path": "pkg/billing/billing.go", "line": 3, "symbol": "CalculateInvoice"},
    )
    assert imp.status_code == 200
    data = imp.json()
    assert data["inferred_kind"] == "function"
    assert any(o["file_path"] == "pkg/checkout/checkout.go" for o in data["downstream_untouched"])
    assert any(o["file_path"] == "pkg/billing/billing_test.go" for o in data["downstream_tests"])


def test_rust_signature_break_blast_radius_and_symbol_impact(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "rs-billing")
    (repo / "src").mkdir()
    (repo / "tests").mkdir()

    (repo / "src" / "billing.rs").write_text(
        "pub fn calculate_invoice(cents: i64) -> i64 {\n"
        "    cents\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "src" / "checkout.rs").write_text(
        "use crate::billing::calculate_invoice;\n\n"
        "pub fn run_order(subtotal: i64) -> i64 {\n"
        "    calculate_invoice(subtotal)\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "tests" / "billing_test.rs").write_text(
        "use crate::billing::calculate_invoice;\n\n"
        "fn test_invoice() {\n"
        "    let _ = calculate_invoice(100);\n"
        "}\n",
        encoding="utf-8",
    )
    _commit_all(repo, "initial rust billing")

    # Break pub fn signature without updating src/checkout.rs
    (repo / "src" / "billing.rs").write_text(
        "pub fn calculate_invoice(cents: i64, currency: &str) -> i64 {\n"
        "    if currency == \"USD\" { cents + 10 } else { cents }\n"
        "}\n",
        encoding="utf-8",
    )

    analysis = analyze_repository(repo)
    assert analysis.blast_radius.signature_breaks >= 1
    assert analysis.blast_radius.unmodified_callers_total >= 1
    sig_hazards = [h for h in analysis.hazards if h.kind == HazardKind.SIGNATURE_BREAK]
    assert len(sig_hazards) == 1
    assert "src/checkout.rs" in sig_hazards[0].evidence
    assert any("billing_test.rs" in t for t in analysis.files[0].reaching_tests)

    client = TestClient(create_app(repo_path=repo))
    assert client.get("/api/analysis").status_code == 200
    imp = client.get(
        "/api/symbol-impact",
        params={"path": "src/billing.rs", "line": 1, "symbol": "calculate_invoice"},
    )
    assert imp.status_code == 200
    data = imp.json()
    assert data["inferred_kind"] == "function"
    assert any(o["file_path"] == "src/checkout.rs" for o in data["downstream_untouched"])
    assert any(o["file_path"] == "tests/billing_test.rs" for o in data["downstream_tests"])




