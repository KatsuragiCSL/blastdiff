"""JSON-RPC 2.0 Model Context Protocol (MCP) stdio server for BlastDiff."""

from __future__ import annotations

import json
import sys
from typing import Any

from blastdiff import __version__
from blastdiff.engine import (
    analyze_repository,
    analyze_symbol_impact_in_repo,
    compute_file_hashes,
    resolve_session_base_ref,
)
from blastdiff.export import render_agent_repair_prompt
from blastdiff.git_adapter import GitAdapter, GitError
from blastdiff.store import ReviewStore

DEFAULT_PROTOCOL_VERSION = "2024-11-05"

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "blastdiff_analyze",
        "description": (
            "Run deterministic review analysis on the local Git repository and "
            "return a concise JSON summary of story buckets, hazards, blast "
            "radius, coverage proof, and open threads."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "base_ref": {
                    "type": "string",
                    "description": "Optional Git base ref (for example 'main').",
                },
                "staged": {
                    "type": "boolean",
                    "description": "Analyze staged index changes only.",
                    "default": False,
                },
                "coverage_path": {
                    "type": "string",
                    "description": "Optional path to coverage.xml or lcov.info.",
                },
                "record_round": {
                    "type": "boolean",
                    "description": "Record a review round snapshot if the diff changed.",
                    "default": True,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "blastdiff_list_threads",
        "description": (
            "List review threads anchored to files, lines, and symbols in the "
            "current review session."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["open", "resolved", "outdated"],
                    "description": "Optional status filter.",
                },
                "base_ref": {
                    "type": "string",
                    "description": "Optional Git base ref matching the review session.",
                },
                "staged": {
                    "type": "boolean",
                    "description": "Target the staged review session.",
                    "default": False,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "blastdiff_resolve_thread",
        "description": "Mark a review thread as resolved after fixing the issue.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "thread_id": {
                    "type": "string",
                    "description": "ID of the review thread to resolve.",
                },
                "status": {
                    "type": "string",
                    "enum": ["resolved", "open", "outdated"],
                    "default": "resolved",
                    "description": "New status for the thread.",
                },
                "base_ref": {
                    "type": "string",
                    "description": "Optional Git base ref matching the review session.",
                },
                "staged": {
                    "type": "boolean",
                    "description": "Target the staged review session.",
                    "default": False,
                },
            },
            "required": ["thread_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "blastdiff_get_blast_radius",
        "description": (
            "Return modified or removed AST symbols and their untouched "
            "external callers across the repository."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "base_ref": {
                    "type": "string",
                    "description": "Optional Git base ref.",
                },
                "staged": {
                    "type": "boolean",
                    "description": "Analyze staged changes only.",
                    "default": False,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "blastdiff_export_prompt",
        "description": (
            "Return the Markdown Agent Repair Brief containing open review "
            "threads and high-priority structural hazards."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_hazards": {
                    "type": "boolean",
                    "description": "Include critical and high structural hazards.",
                    "default": True,
                },
                "base_ref": {
                    "type": "string",
                    "description": "Optional Git base ref.",
                },
                "staged": {
                    "type": "boolean",
                    "description": "Analyze staged changes only.",
                    "default": False,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "blastdiff_get_round_delta",
        "description": (
            "Return files added, changed, removed, or unchanged since a "
            "previous review round."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "from_round": {
                    "type": "integer",
                    "description": "Optional round number to compare against.",
                },
                "base_ref": {
                    "type": "string",
                    "description": "Optional Git base ref.",
                },
                "staged": {
                    "type": "boolean",
                    "description": "Analyze staged changes only.",
                    "default": False,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "blastdiff_get_symbol_impact",
        "description": (
            "Trace diff-aware bidirectional impact (upstream dependencies/writes "
            "and downstream untouched/in-diff/test references) for a function, "
            "method, class, or variable at a specific file and line."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "Repository-relative path containing the symbol.",
                },
                "line": {
                    "type": "integer",
                    "description": "1-based line number of the symbol.",
                    "default": 1,
                },
                "symbol": {
                    "type": "string",
                    "description": "Identifier name (function, method, class, or variable).",
                },
                "base_ref": {
                    "type": "string",
                    "description": "Optional Git base ref.",
                },
                "staged": {
                    "type": "boolean",
                    "description": "Analyze staged changes only.",
                    "default": False,
                },
            },
            "required": ["file_path", "symbol"],
            "additionalProperties": False,
        },
    },
]

_TOOL_NAMES = frozenset(tool["name"] for tool in TOOL_DEFINITIONS)


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": code, "message": message},
    }


def _tool_text_result(text: str, is_error: bool = False) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": text}],
        "isError": is_error,
    }


def _tool_json_result(payload: Any, is_error: bool = False) -> dict[str, Any]:
    return _tool_text_result(
        json.dumps(payload, indent=2, ensure_ascii=False), is_error=is_error
    )


def _call_blastdiff_analyze(
    repo_path: str, args: dict[str, Any]
) -> dict[str, Any]:
    analysis = analyze_repository(
        repo_path=repo_path,
        base_ref=args.get("base_ref"),
        staged=bool(args.get("staged", False)),
        coverage_path=args.get("coverage_path"),
        record_round=bool(args.get("record_round", True)),
    )
    open_threads = [t for t in analysis.threads if t.status == "open"]
    summary = {
        "repo_name": analysis.repo_name,
        "branch": analysis.branch,
        "base_ref": analysis.base_ref,
        "target_label": analysis.target_label,
        "current_round": analysis.current_round,
        "analysis_ms": analysis.analysis_ms,
        "story_counts": analysis.story_counts,
        "open_threads_count": len(open_threads),
        "blast_radius": {
            "total_symbol_changes": analysis.blast_radius.total_symbol_changes,
            "signature_breaks": analysis.blast_radius.signature_breaks,
            "removed_symbols": analysis.blast_radius.removed_symbols,
            "unmodified_callers_total": analysis.blast_radius.unmodified_callers_total,
        },
        "proof": analysis.proof.model_dump(mode="json"),
        "hazards": [h.model_dump(mode="json") for h in analysis.hazards],
        "files": [
            {
                "path": f.path,
                "status": f.status,
                "story_bucket": f.story_bucket.value,
                "risk_score": f.risk_score,
                "additions": f.additions,
                "deletions": f.deletions,
                "proof_status": f.proof_status.value,
                "hazards_count": len(f.hazards),
                "symbol_changes_count": len(f.symbol_changes),
            }
            for f in analysis.files
        ],
    }
    return _tool_json_result(summary)


def _call_blastdiff_list_threads(
    repo_path: str, args: dict[str, Any]
) -> dict[str, Any]:
    adapter = GitAdapter(repo_path)
    repo_info = adapter.info()
    store = ReviewStore(repo_info.git_dir)
    session_base = resolve_session_base_ref(
        base_ref=args.get("base_ref"), staged=bool(args.get("staged", False))
    )
    session_id = store.get_or_create_session(
        branch=repo_info.branch, base_ref=session_base
    )
    threads = store.list_threads(session_id=session_id, status=args.get("status"))
    return _tool_json_result(
        {
            "session_id": session_id,
            "count": len(threads),
            "threads": [t.model_dump(mode="json") for t in threads],
        }
    )


def _call_blastdiff_resolve_thread(
    repo_path: str, args: dict[str, Any]
) -> dict[str, Any]:
    thread_id = args.get("thread_id")
    if not isinstance(thread_id, str) or not thread_id.strip():
        return _tool_text_result("Missing required argument: thread_id", is_error=True)

    new_status = str(args.get("status", "resolved"))
    adapter = GitAdapter(repo_path)
    repo_info = adapter.info()
    store = ReviewStore(repo_info.git_dir)
    session_base = resolve_session_base_ref(
        base_ref=args.get("base_ref"), staged=bool(args.get("staged", False))
    )
    session_id = store.get_or_create_session(
        branch=repo_info.branch, base_ref=session_base
    )
    rounds = store.list_rounds(session_id)
    current_round = rounds[-1].round_number if rounds else 1

    updated = store.update_thread_status(
        thread_id=thread_id.strip(),
        status=new_status,
        round_resolved=current_round if new_status == "resolved" else None,
    )
    if updated is None:
        return _tool_text_result(
            f"Review thread not found: {thread_id}", is_error=True
        )
    return _tool_json_result({"thread": updated.model_dump(mode="json")})


def _call_blastdiff_get_blast_radius(
    repo_path: str, args: dict[str, Any]
) -> dict[str, Any]:
    analysis = analyze_repository(
        repo_path=repo_path,
        base_ref=args.get("base_ref"),
        staged=bool(args.get("staged", False)),
        record_round=False,
    )
    changes_payload = []
    for change in analysis.blast_radius.changes:
        untouched_callers = [
            caller.model_dump(mode="json")
            for caller in change.callers
            if not caller.in_diff
        ]
        changes_payload.append(
            {
                "file_path": change.file_path,
                "name": change.name,
                "kind": change.kind,
                "change_type": change.change_type,
                "old_signature": change.old_signature,
                "new_signature": change.new_signature,
                "start_line": change.start_line,
                "unmodified_caller_count": change.unmodified_caller_count,
                "untouched_callers": untouched_callers,
                "all_callers": [c.model_dump(mode="json") for c in change.callers],
                "test_callers": [
                    c.model_dump(mode="json") for c in change.test_callers
                ],
            }
        )
    return _tool_json_result(
        {
            "total_symbol_changes": analysis.blast_radius.total_symbol_changes,
            "signature_breaks": analysis.blast_radius.signature_breaks,
            "removed_symbols": analysis.blast_radius.removed_symbols,
            "unmodified_callers_total": analysis.blast_radius.unmodified_callers_total,
            "changes": changes_payload,
        }
    )


def _call_blastdiff_export_prompt(
    repo_path: str, args: dict[str, Any]
) -> dict[str, Any]:
    analysis = analyze_repository(
        repo_path=repo_path,
        base_ref=args.get("base_ref"),
        staged=bool(args.get("staged", False)),
        record_round=False,
    )
    prompt = render_agent_repair_prompt(
        analysis=analysis,
        include_hazards=bool(args.get("include_hazards", True)),
    )
    return _tool_text_result(prompt)


def _call_blastdiff_get_round_delta(
    repo_path: str, args: dict[str, Any]
) -> dict[str, Any]:
    base_ref = args.get("base_ref")
    staged = bool(args.get("staged", False))
    from_round = args.get("from_round")

    analysis = analyze_repository(
        repo_path=repo_path,
        base_ref=base_ref,
        staged=staged,
        record_round=True,
    )

    delta = analysis.delta_since_last_round
    if from_round is not None:
        adapter = GitAdapter(repo_path)
        repo_info = adapter.info()
        store = ReviewStore(repo_info.git_dir)
        session_base = resolve_session_base_ref(base_ref=base_ref, staged=staged)
        session_id = store.get_or_create_session(
            branch=repo_info.branch, base_ref=session_base
        )
        file_hashes = compute_file_hashes(analysis.files)
        delta = store.compute_delta(
            session_id=session_id,
            current_file_hashes=file_hashes,
            from_round=int(from_round),
        )

    return _tool_json_result(
        {
            "current_round": analysis.current_round,
            "total_rounds": len(analysis.rounds),
            "delta": delta.model_dump(mode="json") if delta is not None else None,
            "rounds": [
                {
                    "round_number": r.round_number,
                    "created_at": r.created_at,
                    "head_sha": r.head_sha,
                    "summary": r.summary,
                }
                for r in analysis.rounds
            ],
        }
    )


def _call_blastdiff_get_symbol_impact(
    repo_path: str, args: dict[str, Any]
) -> dict[str, Any]:
    file_path = str(args.get("file_path", "")).strip()
    symbol = str(args.get("symbol", "")).strip()
    line = int(args.get("line", 1))
    if not file_path or not symbol:
        return _tool_text_result("file_path and symbol are required.", is_error=True)

    report = analyze_symbol_impact_in_repo(
        repo_path=repo_path,
        symbol=symbol,
        file_path=file_path,
        line=line,
        base_ref=args.get("base_ref"),
        staged=bool(args.get("staged", False)),
    )
    return _tool_json_result(report.model_dump(mode="json"))


def _dispatch_tool(
    name: str, arguments: dict[str, Any], repo_path: str
) -> dict[str, Any]:
    if name == "blastdiff_analyze":
        return _call_blastdiff_analyze(repo_path, arguments)
    if name == "blastdiff_list_threads":
        return _call_blastdiff_list_threads(repo_path, arguments)
    if name == "blastdiff_resolve_thread":
        return _call_blastdiff_resolve_thread(repo_path, arguments)
    if name == "blastdiff_get_blast_radius":
        return _call_blastdiff_get_blast_radius(repo_path, arguments)
    if name == "blastdiff_export_prompt":
        return _call_blastdiff_export_prompt(repo_path, arguments)
    if name == "blastdiff_get_round_delta":
        return _call_blastdiff_get_round_delta(repo_path, arguments)
    if name == "blastdiff_get_symbol_impact":
        return _call_blastdiff_get_symbol_impact(repo_path, arguments)
    raise KeyError(name)


def handle_mcp_request(
    request: dict[str, Any], repo_path: str = "."
) -> dict[str, Any] | None:
    """Pure dispatcher for a single JSON-RPC 2.0 MCP request."""
    if not isinstance(request, dict):
        return _jsonrpc_error(None, -32600, "Invalid Request")

    has_id = "id" in request
    req_id = request.get("id")
    method = request.get("method")
    params = request.get("params")
    if params is None:
        params = {}

    if not isinstance(method, str):
        return _jsonrpc_error(req_id, -32600, "Invalid Request: missing method")

    if method.startswith("notifications/"):
        return None

    if method == "initialize":
        protocol_version = (
            params.get("protocolVersion", DEFAULT_PROTOCOL_VERSION)
            if isinstance(params, dict)
            else DEFAULT_PROTOCOL_VERSION
        )
        return _jsonrpc_result(
            req_id,
            {
                "protocolVersion": str(protocol_version),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "blastdiff", "version": __version__},
            },
        )

    if method == "ping":
        return _jsonrpc_result(req_id, {})

    if method == "tools/list":
        return _jsonrpc_result(req_id, {"tools": TOOL_DEFINITIONS})

    if method == "tools/call":
        if not isinstance(params, dict):
            return _jsonrpc_error(req_id, -32602, "Invalid params")
        tool_name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(tool_name, str) or tool_name not in _TOOL_NAMES:
            return _jsonrpc_error(
                req_id, -32602, f"Unknown tool: {tool_name}"
            )
        if not isinstance(arguments, dict):
            return _jsonrpc_error(
                req_id, -32602, "Invalid params: arguments must be an object"
            )
        try:
            result = _dispatch_tool(tool_name, arguments, repo_path)
        except (GitError, ValueError) as exc:
            result = _tool_text_result(str(exc), is_error=True)
        except Exception as exc:
            result = _tool_text_result(
                f"Internal error executing {tool_name}: {exc}", is_error=True
            )
        return _jsonrpc_result(req_id, result)

    if not has_id:
        return None

    return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")


def run_mcp_stdio(repo_path: str = ".") -> None:
    """Serve MCP JSON-RPC 2.0 requests over newline-delimited stdin/stdout."""
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            err = _jsonrpc_error(None, -32700, f"Parse error: {exc}")
            sys.stdout.write(json.dumps(err, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue

        response = handle_mcp_request(payload, repo_path=repo_path)
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()
