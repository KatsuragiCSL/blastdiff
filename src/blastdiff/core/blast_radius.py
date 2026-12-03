"""Deterministic AST symbol-diff and caller blast-radius analyzer."""

from __future__ import annotations

from pathlib import PurePosixPath

from blastdiff.core.languages.base import analyze_file_cached, get_analyzer_for_path
from blastdiff.core.models import (
    BlastRadiusReport,
    CallerImpact,
    CallSite,
    FileReview,
    FileSymbols,
    ImportRef,
    SymbolChange,
    SymbolDef,
)

# Common builtins and generic container/object methods that require an explicit
# module import link to count as a cross-file caller.
_COMMON_GENERIC_NAMES: frozenset[str] = frozenset(
    {
        "get",
        "set",
        "put",
        "pop",
        "add",
        "run",
        "open",
        "close",
        "read",
        "write",
        "items",
        "keys",
        "values",
        "append",
        "extend",
        "update",
        "copy",
        "clear",
        "format",
        "split",
        "join",
        "strip",
        "replace",
        "find",
        "index",
        "count",
        "sort",
        "reverse",
        "push",
        "shift",
        "slice",
        "splice",
        "map",
        "filter",
        "reduce",
        "forEach",
        "includes",
        "toString",
        "valueOf",
        "len",
        "str",
        "int",
        "float",
        "bool",
        "list",
        "dict",
        "tuple",
        "print",
        "super",
        "type",
        "isinstance",
        "hasattr",
        "getattr",
        "setattr",
        "next",
        "iter",
        "range",
        "enumerate",
        "zip",
        "min",
        "max",
        "sum",
        "any",
        "all",
        "__init__",
        "__str__",
        "__repr__",
        "constructor",
    }
)


def is_test_path(file_path: str) -> bool:
    """Return True if a repository-relative path represents a test file."""
    norm = file_path.replace("\\", "/").lower()
    parts = [p for p in norm.split("/") if p]
    if not parts:
        return False
    basename = parts[-1]
    dir_parts = parts[:-1]
    if any(p in ("tests", "test", "__tests__") for p in dir_parts):
        return True
    if basename.startswith("test_"):
        return True
    if "_test." in basename or ".test." in basename or ".spec." in basename:
        return True
    return False


def _find_enclosing_symbol(
    line_numbers: list[int],
    definitions: list[SymbolDef],
) -> SymbolDef | None:
    """Return the innermost SymbolDef overlapping any line in line_numbers."""
    if not line_numbers or not definitions:
        return None
    best: SymbolDef | None = None
    best_span: int | None = None
    for sym in definitions:
        if any(sym.start_line <= ln <= sym.end_line for ln in line_numbers):
            span = sym.end_line - sym.start_line
            if best is None or best_span is None or span < best_span:
                best = sym
                best_span = span
    return best


def _module_candidates_for_path(file_path: str) -> set[str]:
    """Derive possible import module tokens matching a file path."""
    norm = file_path.replace("\\", "/").lstrip("./")
    p = PurePosixPath(norm)
    parts = list(p.parts)
    if not parts:
        return set()
    stem = p.stem
    candidates: set[str] = set()
    if stem and stem not in ("__init__", "index"):
        candidates.add(stem)
    elif len(parts) >= 2:
        candidates.add(parts[-2])

    # Build dotted and slash suffixes without file extension
    no_ext_parts = [*parts[:-1], stem] if stem not in ("__init__", "index") else parts[:-1]
    for i in range(len(no_ext_parts)):
        suffix_parts = no_ext_parts[i:]
        if suffix_parts:
            candidates.add(".".join(suffix_parts))
            candidates.add("/".join(suffix_parts))
    return candidates


def _file_imports_target(
    imports: list[ImportRef],
    target_candidates: set[str],
    bare_name: str,
    enclosing_class: str | None,
) -> bool:
    """Return True if a file's imports reference the defining module or symbol."""
    for imp in imports:
        if bare_name in imp.names or (enclosing_class and enclosing_class in imp.names):
            return True
        mod = imp.module.strip()
        if not mod:
            continue
        mod_clean = mod.lstrip(".").lstrip("/")
        if mod_clean in target_candidates:
            return True
        # Handle relative JS/TS imports like `./pricing`, `../utils/pricing`
        if "/" in mod_clean:
            mod_no_ext = mod_clean
            for ext in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"):
                if mod_no_ext.endswith(ext):
                    mod_no_ext = mod_no_ext[: -len(ext)]
                    break
            if mod_no_ext in target_candidates or mod_no_ext.rsplit("/", 1)[-1] in target_candidates:
                return True
        if "." in mod_clean:
            last_seg = mod_clean.rsplit(".", 1)[-1]
            if last_seg in target_candidates:
                return True
        # Handle `from . import module_stem`
        for name in imp.names:
            if name in target_candidates:
                return True
    return False


def analyze_blast_radius(
    files: list[FileReview],
    base_sources: dict[str, str],
    head_sources: dict[str, str],
    repo_sources: dict[str, str],
) -> tuple[BlastRadiusReport, dict[str, list[SymbolChange]], dict[str, list[str]]]:
    """Analyze symbol changes across diff files and compute caller blast radius."""
    diff_paths = {f.path for f in files}
    deleted_paths = {f.path for f in files if f.status == "deleted"}

    parsed_head_cache: dict[str, FileSymbols] = {}
    all_symbol_changes: list[tuple[SymbolChange, SymbolDef]] = []
    per_file_changes_map: dict[str, list[tuple[SymbolChange, SymbolDef]]] = {}

    for file_review in files:
        analyzer = get_analyzer_for_path(file_review.path)
        if analyzer is None:
            continue

        base_key = file_review.old_path or file_review.path
        base_text = base_sources.get(base_key, "") if file_review.status != "added" else ""
        head_text = head_sources.get(file_review.path, "") if file_review.status != "deleted" else ""

        base_syms = (
            analyze_file_cached(file_review.path, base_text)
            if base_text
            else None
        ) or FileSymbols(file_path=file_review.path, language=file_review.language)
        head_syms = (
            analyze_file_cached(file_review.path, head_text)
            if head_text
            else None
        ) or FileSymbols(file_path=file_review.path, language=file_review.language)
        if head_text:
            parsed_head_cache[file_review.path] = head_syms

        # Map each hunk to its innermost enclosing symbol
        added_lines: set[int] = set()
        deleted_lines: set[int] = set()
        for hunk in file_review.hunks:
            hunk_new_lines = [
                dl.new_lineno for dl in hunk.lines if dl.kind == "add" and dl.new_lineno is not None
            ]
            hunk_old_lines = [
                dl.old_lineno for dl in hunk.lines if dl.kind == "del" and dl.old_lineno is not None
            ]
            hunk_ctx_new = [
                dl.new_lineno for dl in hunk.lines if dl.kind == "ctx" and dl.new_lineno is not None
            ]
            added_lines.update(hunk_new_lines)
            deleted_lines.update(hunk_old_lines)

            enclosing = _find_enclosing_symbol(hunk_new_lines or hunk_ctx_new, head_syms.definitions)
            if enclosing is None and hunk_old_lines:
                enclosing = _find_enclosing_symbol(hunk_old_lines, base_syms.definitions)
            if enclosing is not None:
                hunk.symbol_name = enclosing.qualified_name

        base_defs: dict[str, SymbolDef] = {d.qualified_name: d for d in base_syms.definitions}
        head_defs: dict[str, SymbolDef] = {d.qualified_name: d for d in head_syms.definitions}

        # Collect method line spans per class to avoid marking a class modified
        # solely because a child method body changed.
        head_child_spans: dict[str, list[tuple[int, int]]] = {}
        for d in head_syms.definitions:
            if d.kind == "method" and "." in d.qualified_name:
                cls_name = d.qualified_name.rsplit(".", 1)[0]
                head_child_spans.setdefault(cls_name, []).append((d.start_line, d.end_line))

        base_child_spans: dict[str, list[tuple[int, int]]] = {}
        for d in base_syms.definitions:
            if d.kind == "method" and "." in d.qualified_name:
                cls_name = d.qualified_name.rsplit(".", 1)[0]
                base_child_spans.setdefault(cls_name, []).append((d.start_line, d.end_line))

        file_changes: list[tuple[SymbolChange, SymbolDef]] = []

        # Changed or removed symbols
        for qname, bdef in base_defs.items():
            hdef = head_defs.get(qname)
            if hdef is None:
                sc = SymbolChange(
                    file_path=file_review.path,
                    name=qname,
                    kind=bdef.kind,
                    change_type="removed",
                    old_signature=bdef.signature,
                    new_signature=None,
                    start_line=bdef.start_line,
                )
                file_changes.append((sc, bdef))
            elif bdef.signature != hdef.signature:
                sc = SymbolChange(
                    file_path=file_review.path,
                    name=qname,
                    kind=hdef.kind,
                    change_type="signature_changed",
                    old_signature=bdef.signature,
                    new_signature=hdef.signature,
                    start_line=hdef.start_line,
                )
                file_changes.append((sc, hdef))
            else:
                # Check if body lines overlap the diff
                if hdef.kind == "class":
                    h_spans = head_child_spans.get(qname, [])
                    b_spans = base_child_spans.get(qname, [])
                    head_hit = any(
                        hdef.start_line <= ln <= hdef.end_line
                        and not any(s <= ln <= e for s, e in h_spans)
                        for ln in added_lines
                    )
                    base_hit = any(
                        bdef.start_line <= ln <= bdef.end_line
                        and not any(s <= ln <= e for s, e in b_spans)
                        for ln in deleted_lines
                    )
                else:
                    head_hit = any(hdef.start_line <= ln <= hdef.end_line for ln in added_lines)
                    base_hit = any(bdef.start_line <= ln <= bdef.end_line for ln in deleted_lines)

                if head_hit or base_hit:
                    sc = SymbolChange(
                        file_path=file_review.path,
                        name=qname,
                        kind=hdef.kind,
                        change_type="modified",
                        old_signature=bdef.signature,
                        new_signature=hdef.signature,
                        start_line=hdef.start_line,
                    )
                    file_changes.append((sc, hdef))

        # Newly added symbols
        for qname, hdef in head_defs.items():
            if qname not in base_defs:
                sc = SymbolChange(
                    file_path=file_review.path,
                    name=qname,
                    kind=hdef.kind,
                    change_type="added",
                    old_signature=None,
                    new_signature=hdef.signature,
                    start_line=hdef.start_line,
                )
                file_changes.append((sc, hdef))

        file_changes.sort(key=lambda pair: (pair[0].start_line, pair[0].name))
        per_file_changes_map[file_review.path] = file_changes
        all_symbol_changes.extend(file_changes)

    # Index all repository sources (preferring head_sources for changed files)
    effective_sources: dict[str, str] = {}
    for path, src in repo_sources.items():
        norm = path.replace("\\", "/")
        if norm not in deleted_paths:
            effective_sources[norm] = src
    for path, src in head_sources.items():
        norm = path.replace("\\", "/")
        if norm not in deleted_paths:
            effective_sources[norm] = src

    calls_by_name: dict[str, list[CallSite]] = {}
    imports_by_file: dict[str, list[ImportRef]] = {}

    if all_symbol_changes:
        for path, src in effective_sources.items():
            syms = parsed_head_cache.get(path)
            if syms is None:
                syms = analyze_file_cached(path, src)
                if syms is None:
                    continue
                parsed_head_cache[path] = syms
            imports_by_file[path] = syms.imports
            for call in syms.calls:
                calls_by_name.setdefault(call.callee_name, []).append(call)

    # Match callers to each SymbolChange
    module_candidates_cache: dict[str, set[str]] = {}
    for sc, sym_def in all_symbol_changes:
        def_file = sc.file_path
        bare_name = sym_def.name
        enclosing_class = (
            sym_def.qualified_name.rsplit(".", 1)[0]
            if sym_def.kind == "method" and "." in sym_def.qualified_name
            else None
        )
        if def_file not in module_candidates_cache:
            module_candidates_cache[def_file] = _module_candidates_for_path(def_file)
        target_candidates = module_candidates_cache[def_file]

        raw_calls = calls_by_name.get(bare_name, [])
        seen_keys: set[tuple[str, int, str | None]] = set()
        impacts: list[CallerImpact] = []

        for call in raw_calls:
            # Exclude definition line itself
            if call.file_path == def_file and call.line == sc.start_line:
                continue

            if call.file_path != def_file:
                caller_imports = imports_by_file.get(call.file_path, [])
                has_import_link = _file_imports_target(
                    caller_imports,
                    target_candidates,
                    bare_name,
                    enclosing_class,
                )
                if not has_import_link:
                    if not sym_def.exported:
                        continue
                    if bare_name in _COMMON_GENERIC_NAMES:
                        continue

            dedup_key = (call.file_path, call.line, call.enclosing_symbol)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

            impacts.append(
                CallerImpact(
                    file_path=call.file_path,
                    line=call.line,
                    enclosing_symbol=call.enclosing_symbol,
                    snippet=call.snippet,
                    in_diff=(call.file_path in diff_paths),
                    is_test=is_test_path(call.file_path),
                )
            )

        impacts.sort(key=lambda c: (c.is_test, c.in_diff, c.file_path, c.line))
        sc.callers = impacts
        sc.unmodified_caller_count = sum(1 for c in impacts if not c.in_diff and not c.is_test)
        sc.test_callers = [c for c in impacts if c.is_test]

    per_file_symbol_changes: dict[str, list[SymbolChange]] = {}
    per_file_reaching_tests: dict[str, list[str]] = {}

    for file_review in files:
        pairs = per_file_changes_map.get(file_review.path, [])
        changes = [sc for sc, _ in pairs]
        per_file_symbol_changes[file_review.path] = changes
        file_review.symbol_changes = changes

        reaching_set: set[str] = set()
        for sc in changes:
            for tc in sc.test_callers:
                label = (
                    f"{tc.file_path}::{tc.enclosing_symbol}"
                    if tc.enclosing_symbol
                    else f"{tc.file_path}:{tc.line}"
                )
                reaching_set.add(label)
        reaching_sorted = sorted(reaching_set)
        per_file_reaching_tests[file_review.path] = reaching_sorted
        file_review.reaching_tests = reaching_sorted

    flat_changes = [sc for sc, _ in all_symbol_changes]
    report = BlastRadiusReport(
        total_symbol_changes=len(flat_changes),
        signature_breaks=sum(1 for c in flat_changes if c.change_type == "signature_changed"),
        removed_symbols=sum(1 for c in flat_changes if c.change_type == "removed"),
        unmodified_callers_total=sum(c.unmodified_caller_count for c in flat_changes),
        changes=flat_changes,
    )

    return report, per_file_symbol_changes, per_file_reaching_tests
