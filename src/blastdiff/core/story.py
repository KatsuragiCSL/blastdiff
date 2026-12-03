"""Story-order classification, Tier-1 deterministic hazard detection, and risk scoring."""

from __future__ import annotations

import fnmatch
import hashlib
import re
from pathlib import PurePosixPath

import tree_sitter
import tree_sitter_javascript
import tree_sitter_python
import tree_sitter_typescript

from blastdiff.core.blast_radius import is_test_path
from blastdiff.core.languages.base import get_analyzer_for_path
from blastdiff.core.models import (
    STORY_ORDER,
    ArchRule,
    FileReview,
    Hazard,
    HazardKind,
    HazardSeverity,
    ImportRef,
    ProofStatus,
    StoryBucket,
    SymbolChange,
)

_DOC_EXTENSIONS: frozenset[str] = frozenset({".md", ".markdown", ".mdx", ".rst", ".txt"})
_CONFIG_EXTENSIONS: frozenset[str] = frozenset({".toml", ".yaml", ".yml", ".json", ".ini", ".cfg", ".xml", ".info"})
_CONFIG_BASENAMES: frozenset[str] = frozenset(
    {"dockerfile", "makefile", "docker-compose.yml", "docker-compose.yaml"}
)
_CONTRACT_PATH_RE = re.compile(
    r"(schema|models|types|contracts|interface|proto|openapi)",
    re.IGNORECASE,
)

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("GitHub personal access token", re.compile(r"ghp_[A-Za-z0-9]{20,}")),
    ("API secret key", re.compile(r"sk-[A-Za-z0-9]{20,}")),
    ("AWS access key ID", re.compile(r"AKIA[0-9A-Z]{16}")),
    (
        "Private key block",
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    ),
)

_PY_DEBUG_RE = re.compile(r"\b(?:breakpoint\s*\(|pdb\.set_trace\s*\()")
_JS_DEBUG_RE = re.compile(r"(?:^|[;\s{}])debugger\s*;?(?:\s*(?://.*)?$)")
_PY_EXCEPT_PASS_INLINE_RE = re.compile(r"^\s*except\b.*:\s*pass\s*(?:#.*)?$")
_PY_EXCEPT_HEADER_RE = re.compile(r"^\s*except\b.*:\s*(?:#.*)?$")
_PY_PASS_ONLY_RE = re.compile(r"^\s*pass\s*(?:#.*)?$")
_JS_EMPTY_CATCH_RE = re.compile(r"\bcatch\s*(?:\([^)]*\))?\s*\{\s*\}")

_PY_PARSER: tree_sitter.Parser | None = None
_TS_PARSER: tree_sitter.Parser | None = None
_TSX_PARSER: tree_sitter.Parser | None = None
_JS_PARSER: tree_sitter.Parser | None = None


def _get_parser_for_file(file_path: str, language: str) -> tree_sitter.Parser | None:
    global _PY_PARSER, _TS_PARSER, _TSX_PARSER, _JS_PARSER
    if language == "python":
        if _PY_PARSER is None:
            _PY_PARSER = tree_sitter.Parser(tree_sitter.Language(tree_sitter_python.language()))
        return _PY_PARSER
    if language == "typescript":
        suffix = PurePosixPath(file_path.replace("\\", "/")).suffix.lower()
        if suffix == ".tsx":
            if _TSX_PARSER is None:
                _TSX_PARSER = tree_sitter.Parser(
                    tree_sitter.Language(tree_sitter_typescript.language_tsx())
                )
            return _TSX_PARSER
        if _TS_PARSER is None:
            _TS_PARSER = tree_sitter.Parser(
                tree_sitter.Language(tree_sitter_typescript.language_typescript())
            )
        return _TS_PARSER
    if language == "javascript":
        if _JS_PARSER is None:
            _JS_PARSER = tree_sitter.Parser(tree_sitter.Language(tree_sitter_javascript.language()))
        return _JS_PARSER
    return None


def _is_exported_symbol_name(name: str) -> bool:
    if not name or name.startswith("_"):
        return False
    leaf = name.rsplit(".", 1)[-1]
    return not leaf.startswith(("_", "#"))


def _make_hazard_id(kind: HazardKind, file_path: str, line: int, key: str) -> str:
    raw = f"{kind.value}:{file_path}:{line}:{key}".encode("utf-8", errors="replace")
    digest = hashlib.sha256(raw).hexdigest()[:10]
    return f"{kind.value}:{digest}"


def _glob_matches(file_path: str, pattern: str) -> bool:
    norm_path = file_path.replace("\\", "/").lstrip("./")
    norm_pat = pattern.replace("\\", "/").lstrip("./")
    if fnmatch.fnmatch(norm_path, norm_pat):
        return True
    if norm_pat.startswith("**/") and fnmatch.fnmatch(norm_path, norm_pat[3:]):
        return True
    return False


def _import_matches_forbid(imp: ImportRef, forbid_import: str) -> bool:
    forbid = forbid_import.strip()
    if not forbid:
        return False
    mod = imp.module.strip()
    targets = [mod] if mod else []
    for name in imp.names:
        if mod:
            targets.append(f"{mod}.{name}")
        else:
            targets.append(name)

    has_glob = any(ch in forbid for ch in ("*", "?", "["))
    for target in targets:
        if has_glob:
            if fnmatch.fnmatch(target, forbid):
                return True
        else:
            if target == forbid:
                return True
            if target.startswith(forbid + ".") or target.startswith(forbid + "/"):
                return True
            # Handle relative JS/TS imports like `../db/client` when forbidding `db` or `db/client`
            if "/" in target:
                segments = [s for s in target.split("/") if s and s not in (".", "..")]
                joined = "/".join(segments)
                if (
                    forbid in segments
                    or joined == forbid
                    or joined.startswith(forbid + "/")
                    or joined.endswith("/" + forbid)
                ):
                    return True
    return False


def _redact_secret(matched: str) -> str:
    if matched.startswith("-----BEGIN"):
        return matched
    if len(matched) <= 8:
        return "***"
    return f"{matched[:6]}...{matched[-2:]}"


def _collect_added_lines(file_review: FileReview) -> tuple[set[int], list[tuple[int, str]]]:
    added_set: set[int] = set()
    added_list: list[tuple[int, str]] = []
    for hunk in file_review.hunks:
        for dl in hunk.lines:
            if dl.kind == "add" and dl.new_lineno is not None:
                added_set.add(dl.new_lineno)
                added_list.append((dl.new_lineno, dl.content))
    return added_set, added_list


def _detect_swallowed_exceptions_ast(
    file_path: str,
    language: str,
    source: str,
    added_lines: set[int],
) -> list[tuple[int, str]]:
    """Find newly added swallowed exception handlers using tree-sitter AST."""
    parser = _get_parser_for_file(file_path, language)
    if parser is None or not source or not added_lines:
        return []

    source_bytes = source.encode("utf-8", errors="replace")
    tree = parser.parse(source_bytes)
    findings: list[tuple[int, str]] = []

    def walk(node: tree_sitter.Node) -> None:
        ntype = node.type
        if language == "python" and ntype == "except_clause":
            start_line = node.start_point.row + 1
            end_line = node.end_point.row + 1
            if any(start_line <= ln <= end_line for ln in added_lines):
                block = next((c for c in node.children if c.type == "block"), None)
                if block is not None:
                    stmts = [c for c in block.named_children if c.type != "comment"]
                    if len(stmts) == 1 and stmts[0].type == "pass_statement":
                        snippet = source_bytes[node.start_byte : node.end_byte].decode(
                            "utf-8", errors="replace"
                        )
                        first_line = snippet.splitlines()[0].strip() if snippet else "except: pass"
                        findings.append((start_line, first_line))
        elif language in ("typescript", "javascript") and ntype == "catch_clause":
            start_line = node.start_point.row + 1
            end_line = node.end_point.row + 1
            if any(start_line <= ln <= end_line for ln in added_lines):
                body = node.child_by_field_name("body")
                if body is None:
                    body = next((c for c in node.children if c.type == "statement_block"), None)
                if body is not None:
                    stmts = [c for c in body.named_children if c.type != "comment"]
                    if len(stmts) == 0:
                        snippet = source_bytes[node.start_byte : node.end_byte].decode(
                            "utf-8", errors="replace"
                        )
                        first_line = snippet.splitlines()[0].strip() if snippet else "catch () {}"
                        findings.append((start_line, first_line))

        for child in node.children:
            walk(child)

    walk(tree.root_node)
    return findings


def _detect_swallowed_exceptions_fallback(
    language: str,
    added_list: list[tuple[int, str]],
) -> list[tuple[int, str]]:
    """Fallback detector when head_sources is unavailable for a file."""
    findings: list[tuple[int, str]] = []
    if language == "python":
        for idx, (lineno, text) in enumerate(added_list):
            if _PY_EXCEPT_PASS_INLINE_RE.match(text):
                findings.append((lineno, text.strip()))
            elif _PY_EXCEPT_HEADER_RE.match(text) and idx + 1 < len(added_list):
                next_lineno, next_text = added_list[idx + 1]
                if next_lineno == lineno + 1 and _PY_PASS_ONLY_RE.match(next_text):
                    findings.append((lineno, text.strip()))
    elif language in ("typescript", "javascript"):
        for lineno, text in added_list:
            if _JS_EMPTY_CATCH_RE.search(text):
                findings.append((lineno, text.strip()))
    return findings


def _detect_debug_leftovers_ast(
    file_path: str,
    language: str,
    source: str,
    added_lines: set[int],
) -> list[tuple[int, str]]:
    """Find newly added debugger calls/statements via tree-sitter AST."""
    parser = _get_parser_for_file(file_path, language)
    if parser is None or not source or not added_lines:
        return []

    source_bytes = source.encode("utf-8", errors="replace")
    tree = parser.parse(source_bytes)
    findings: list[tuple[int, str]] = []

    def walk(node: tree_sitter.Node) -> None:
        ntype = node.type
        if language == "python" and ntype == "call":
            line = node.start_point.row + 1
            if line in added_lines:
                func_node = node.child_by_field_name("function")
                if func_node is not None:
                    func_txt = source_bytes[func_node.start_byte : func_node.end_byte].decode(
                        "utf-8", errors="replace"
                    ).strip()
                    if func_txt in ("breakpoint", "pdb.set_trace"):
                        call_txt = source_bytes[node.start_byte : node.end_byte].decode(
                            "utf-8", errors="replace"
                        ).strip()
                        findings.append((line, call_txt))
        elif language in ("typescript", "javascript") and ntype == "debugger_statement":
            line = node.start_point.row + 1
            if line in added_lines:
                findings.append((line, "debugger;"))

        for child in node.children:
            walk(child)

    walk(tree.root_node)
    return findings


def _detect_debug_leftovers_fallback(
    language: str,
    added_list: list[tuple[int, str]],
) -> list[tuple[int, str]]:
    findings: list[tuple[int, str]] = []
    for lineno, text in added_list:
        stripped = text.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("//"):
            continue
        if language == "python" and _PY_DEBUG_RE.search(stripped):
            findings.append((lineno, stripped))
        elif language in ("typescript", "javascript") and _JS_DEBUG_RE.search(stripped):
            findings.append((lineno, stripped))
    return findings


def classify_story_bucket(
    file_review: FileReview,
    symbol_changes: list[SymbolChange],
) -> StoryBucket:
    """Assign a file to its deterministic review story bucket."""
    norm_path = file_review.path.replace("\\", "/")
    low_path = norm_path.lower()
    p = PurePosixPath(norm_path)
    basename = p.name
    basename_lower = basename.lower()
    suffix = p.suffix.lower()
    parts_lower = [part.lower() for part in p.parts]

    if is_test_path(norm_path):
        return StoryBucket.TESTS

    if (
        suffix in _DOC_EXTENSIONS
        or "docs" in parts_lower[:-1]
        or basename.upper().startswith("README")
    ):
        return StoryBucket.DOCS

    is_openapi = "openapi" in low_path
    if not is_openapi and (
        suffix in _CONFIG_EXTENSIONS
        or basename_lower in _CONFIG_BASENAMES
        or basename_lower.startswith("dockerfile.")
        or ".github" in parts_lower[:-1]
    ):
        return StoryBucket.CONFIG

    has_contract_symbol_change = any(
        sc.change_type in ("signature_changed", "removed") and _is_exported_symbol_name(sc.name)
        for sc in symbol_changes
    )
    if has_contract_symbol_change or _CONTRACT_PATH_RE.search(low_path):
        return StoryBucket.CONTRACT

    return StoryBucket.CORE


def detect_hazards(
    files: list[FileReview],
    head_sources: dict[str, str],
    arch_rules: list[ArchRule],
) -> list[Hazard]:
    """Detect Tier-1 deterministic hard-fact hazards across reviewed files."""
    all_hazards: list[Hazard] = []
    hazards_by_file: dict[str, list[Hazard]] = {f.path: [] for f in files}

    for file_review in files:
        fpath = file_review.path
        file_hazards = hazards_by_file[fpath]
        is_test = is_test_path(fpath)

        # 1 & 2. SIGNATURE_BREAK and REMOVED_SYMBOL
        for sc in file_review.symbol_changes:
            if not _is_exported_symbol_name(sc.name):
                continue
            if sc.unmodified_caller_count <= 0:
                continue

            untouched = [c for c in sc.callers if not c.in_diff and not c.is_test]
            caller_locs = ", ".join(f"{c.file_path}:{c.line}" for c in untouched[:5])
            if len(untouched) > 5:
                caller_locs = f"{caller_locs} (+{len(untouched) - 5} more)"

            if sc.change_type == "signature_changed":
                hz = Hazard(
                    id=_make_hazard_id(HazardKind.SIGNATURE_BREAK, fpath, sc.start_line, sc.name),
                    kind=HazardKind.SIGNATURE_BREAK,
                    severity=HazardSeverity.CRITICAL,
                    file_path=fpath,
                    line=sc.start_line,
                    symbol_name=sc.name,
                    title=f"Signature break in '{sc.name}' affects {sc.unmodified_caller_count} untouched caller(s)",
                    evidence=(
                        f"Old: {sc.old_signature} | New: {sc.new_signature} | "
                        f"Untouched callers: {caller_locs}"
                    ),
                    suggestion=(
                        f"Update untouched callers ({caller_locs}) or keep backwards-compatible defaults."
                    ),
                )
                file_hazards.append(hz)
                all_hazards.append(hz)
            elif sc.change_type == "removed":
                hz = Hazard(
                    id=_make_hazard_id(HazardKind.REMOVED_SYMBOL, fpath, sc.start_line, sc.name),
                    kind=HazardKind.REMOVED_SYMBOL,
                    severity=HazardSeverity.CRITICAL,
                    file_path=fpath,
                    line=sc.start_line,
                    symbol_name=sc.name,
                    title=f"Removed symbol '{sc.name}' still called by {sc.unmodified_caller_count} untouched caller(s)",
                    evidence=f"Removed: {sc.old_signature or sc.name} | Untouched callers: {caller_locs}",
                    suggestion=f"Update or remove remaining callers ({caller_locs}) before deleting '{sc.name}'.",
                )
                file_hazards.append(hz)
                all_hazards.append(hz)

        if file_review.status == "deleted":
            continue

        head_src = head_sources.get(fpath, "")

        # 3. LAYER_VIOLATION
        if arch_rules and head_src:
            matching_rules = [r for r in arch_rules if _glob_matches(fpath, r.source_glob)]
            if matching_rules:
                analyzer = get_analyzer_for_path(fpath)
                if analyzer is not None:
                    syms = analyzer.analyze_file(fpath, head_src)
                    for rule in matching_rules:
                        for imp in syms.imports:
                            if _import_matches_forbid(imp, rule.forbid_import):
                                hz = Hazard(
                                    id=_make_hazard_id(
                                        HazardKind.LAYER_VIOLATION,
                                        fpath,
                                        imp.line,
                                        f"{rule.name}:{imp.module}",
                                    ),
                                    kind=HazardKind.LAYER_VIOLATION,
                                    severity=HazardSeverity.HIGH,
                                    file_path=fpath,
                                    line=imp.line,
                                    symbol_name=None,
                                    title=f"Layer violation ({rule.name}): forbidden import '{imp.module}'",
                                    evidence=(
                                        f"Rule '{rule.name}' forbids '{rule.forbid_import}' in "
                                        f"'{rule.source_glob}'; found import '{imp.module}' at {fpath}:{imp.line}."
                                    ),
                                    suggestion=rule.reason
                                    or f"Remove import '{imp.module}' to satisfy rule '{rule.name}'.",
                                )
                                file_hazards.append(hz)
                                all_hazards.append(hz)

        added_set, added_list = _collect_added_lines(file_review)
        if not added_list:
            continue

        # 4. SWALLOWED_EXCEPTION
        if file_review.language in ("python", "typescript", "javascript"):
            if head_src:
                swallowed = _detect_swallowed_exceptions_ast(
                    fpath, file_review.language, head_src, added_set
                )
            else:
                swallowed = _detect_swallowed_exceptions_fallback(file_review.language, added_list)

            for lineno, snippet in swallowed:
                hz = Hazard(
                    id=_make_hazard_id(HazardKind.SWALLOWED_EXCEPTION, fpath, lineno, snippet),
                    kind=HazardKind.SWALLOWED_EXCEPTION,
                    severity=HazardSeverity.HIGH,
                    file_path=fpath,
                    line=lineno,
                    symbol_name=None,
                    title="Swallowed exception with empty handler",
                    evidence=f"{fpath}:{lineno}: {snippet}",
                    suggestion="Log, handle, or re-raise the exception instead of ignoring it silently.",
                )
                file_hazards.append(hz)
                all_hazards.append(hz)

        # 5. DEBUG_LEFTOVER (non-test files only)
        if not is_test and file_review.language in ("python", "typescript", "javascript"):
            if head_src:
                debug_hits = _detect_debug_leftovers_ast(
                    fpath, file_review.language, head_src, added_set
                )
            else:
                debug_hits = _detect_debug_leftovers_fallback(file_review.language, added_list)

            for lineno, snippet in debug_hits:
                hz = Hazard(
                    id=_make_hazard_id(HazardKind.DEBUG_LEFTOVER, fpath, lineno, snippet),
                    kind=HazardKind.DEBUG_LEFTOVER,
                    severity=HazardSeverity.MEDIUM,
                    file_path=fpath,
                    line=lineno,
                    symbol_name=None,
                    title=f"Debug statement left in code: '{snippet}'",
                    evidence=f"{fpath}:{lineno}: {snippet}",
                    suggestion="Remove debug breakpoints before merging.",
                )
                file_hazards.append(hz)
                all_hazards.append(hz)

        # 6. HARDCODED_SECRET (non-test files only)
        if not is_test:
            for lineno, line_text in added_list:
                for label, pattern in _SECRET_PATTERNS:
                    match = pattern.search(line_text)
                    if match:
                        redacted = _redact_secret(match.group(0))
                        hz = Hazard(
                            id=_make_hazard_id(HazardKind.HARDCODED_SECRET, fpath, lineno, label),
                            kind=HazardKind.HARDCODED_SECRET,
                            severity=HazardSeverity.CRITICAL,
                            file_path=fpath,
                            line=lineno,
                            symbol_name=None,
                            title=f"Potential hardcoded secret detected ({label})",
                            evidence=f"{fpath}:{lineno}: matched {label} ({redacted})",
                            suggestion="Remove the secret from source control and load it from environment variables.",
                        )
                        file_hazards.append(hz)
                        all_hazards.append(hz)
                        break

    for file_review in files:
        file_review.hazards = hazards_by_file.get(file_review.path, [])

    severity_rank = {
        HazardSeverity.CRITICAL: 0,
        HazardSeverity.HIGH: 1,
        HazardSeverity.MEDIUM: 2,
    }
    all_hazards.sort(key=lambda h: (severity_rank[h.severity], h.file_path, h.line, h.kind.value))
    return all_hazards


def compute_risk_score(file_review: FileReview) -> int:
    """Compute a deterministic 0-100 risk score for a single FileReview."""
    score = 0

    for hz in file_review.hazards:
        if hz.severity == HazardSeverity.CRITICAL:
            score += 40
        elif hz.severity == HazardSeverity.HIGH:
            score += 25
        elif hz.severity == HazardSeverity.MEDIUM:
            score += 10

    untouched_callers = 0
    for sc in file_review.symbol_changes:
        if sc.change_type == "signature_changed":
            score += 20
        elif sc.change_type == "removed":
            score += 15
        untouched_callers += sc.unmodified_caller_count

    score += min(30, untouched_callers * 5)

    if file_review.proof_status == ProofStatus.UNVERIFIED:
        score += 10

    if file_review.story_bucket == StoryBucket.CONTRACT:
        score += 10
    elif file_review.story_bucket == StoryBucket.CORE:
        score += 5

    churn = file_review.additions + file_review.deletions
    score += min(15, churn // 20)

    return min(100, score)


def sort_files_by_story(files: list[FileReview]) -> list[FileReview]:
    """Return files sorted by story bucket order, descending risk score, and path."""
    return sorted(
        files,
        key=lambda f: (STORY_ORDER.get(f.story_bucket, 99), -f.risk_score, f.path),
    )
