"""Diff-aware bidirectional symbol impact analyzer (pure core, zero I/O).

Given a clicked identifier (function, method, class, variable, or attribute)
at `(source_file, source_line)`, traces:
1. Downstream (affected by this symbol): untouched external sites, sites
   updated in this diff, and reaching test sites.
2. Upstream (what affects this symbol): outgoing callees/dependencies for
   callables (highlighting ones also modified in this diff), or write/assignment
   sites for variables and attributes.
"""

from __future__ import annotations

from pathlib import PurePosixPath
import time

import tree_sitter
import tree_sitter_go
import tree_sitter_javascript
import tree_sitter_python
import tree_sitter_rust
import tree_sitter_typescript

from blastdiff.core.blast_radius import is_test_path
from blastdiff.core.languages.base import analyze_file_cached, detect_language
from blastdiff.core.models import (
    FileReview,
    FileSymbols,
    SymbolDef,
    SymbolImpactReport,
    SymbolOccurrence,
    UpstreamDependency,
)

_BUILTIN_CALLEES: frozenset[str] = frozenset(
    {
        # Python builtins
        "abs", "all", "any", "bool", "bytes", "callable", "chr", "dict", "dir",
        "enumerate", "eval", "exec", "filter", "float", "format", "frozenset",
        "getattr", "hasattr", "hash", "id", "input", "int", "isinstance",
        "issubclass", "iter", "len", "list", "map", "max", "min", "next",
        "object", "open", "ord", "pow", "print", "property", "range", "repr",
        "reversed", "round", "set", "setattr", "slice", "sorted", "str", "sum",
        "super", "tuple", "type", "vars", "zip",
        "Exception", "ValueError", "TypeError", "KeyError", "RuntimeError",
        "OSError", "FileNotFoundError", "AttributeError", "IndexError",
        # Common container methods
        "append", "extend", "get", "items", "keys", "values", "pop", "push",
        "join", "split", "strip", "lstrip", "rstrip", "replace", "lower", "upper",
        "startswith", "endswith", "encode", "decode", "format", "sort", "update",
        "add", "remove", "discard", "clear", "copy", "items", "read", "write",
        "close", "toString", "valueOf", "includes", "indexOf", "slice", "splice",
        "forEach", "reduce", "find", "some", "every", "trim", "match", "test",
        "log", "warn", "error", "info", "debug", "parse", "stringify", "assign",
        "resolve", "reject", "then", "catch", "finally",
    }
)

_MAX_OCCURRENCES_PER_BUCKET = 80
_MAX_UPSTREAM_ITEMS = 60

_PARSERS: dict[str, tree_sitter.Parser] = {}


def _get_parser(file_path: str) -> tuple[tree_sitter.Parser | None, str]:
    lang = detect_language(file_path)
    if lang == "python":
        key = "python"
        if key not in _PARSERS:
            _PARSERS[key] = tree_sitter.Parser(
                tree_sitter.Language(tree_sitter_python.language())
            )
        return _PARSERS[key], "python"
    if lang == "typescript":
        suffix = PurePosixPath(file_path.replace("\\", "/")).suffix.lower()
        key = "tsx" if suffix == ".tsx" else "ts"
        if key not in _PARSERS:
            ts_lang = (
                tree_sitter_typescript.language_tsx()
                if key == "tsx"
                else tree_sitter_typescript.language_typescript()
            )
            _PARSERS[key] = tree_sitter.Parser(tree_sitter.Language(ts_lang))
        return _PARSERS[key], "typescript"
    if lang == "javascript":
        key = "js"
        if key not in _PARSERS:
            _PARSERS[key] = tree_sitter.Parser(
                tree_sitter.Language(tree_sitter_javascript.language())
            )
        return _PARSERS[key], "javascript"
    if lang == "go":
        key = "go"
        if key not in _PARSERS:
            _PARSERS[key] = tree_sitter.Parser(
                tree_sitter.Language(tree_sitter_go.language())
            )
        return _PARSERS[key], "go"
    if lang == "rust":
        key = "rust"
        if key not in _PARSERS:
            _PARSERS[key] = tree_sitter.Parser(
                tree_sitter.Language(tree_sitter_rust.language())
            )
        return _PARSERS[key], "rust"
    return None, lang


def _node_text(node: tree_sitter.Node | None, source_bytes: bytes) -> str:
    if node is None:
        return ""
    return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _enclosing_for_line(line: int, defs: list[SymbolDef]) -> SymbolDef | None:
    containing = [d for d in defs if d.start_line <= line <= d.end_line]
    if not containing:
        return None
    containing.sort(key=lambda d: (d.end_line - d.start_line, d.start_line))
    return containing[0]


def _collect_diff_lines_by_file(files: list[FileReview]) -> dict[str, set[int]]:
    result: dict[str, set[int]] = {}
    for f in files:
        lines: set[int] = set()
        for hunk in f.hunks:
            for dl in hunk.lines:
                if dl.kind == "add" and dl.new_lineno is not None:
                    lines.add(dl.new_lineno)
        result[f.path] = lines
    return result


def _is_write_context_py(node: tree_sitter.Node) -> bool:
    parent = node.parent
    if parent is None:
        return False
    ptype = parent.type
    if ptype in ("assignment", "augmented_assignment"):
        left = parent.child_by_field_name("left")
        return left is not None and left.start_byte <= node.start_byte and node.end_byte <= left.end_byte
    if ptype in ("typed_parameter", "default_parameter", "typed_default_parameter", "parameters", "list_splat_pattern", "dictionary_splat_pattern"):
        name_field = parent.child_by_field_name("name")
        if name_field is not None:
            return name_field.start_byte == node.start_byte and name_field.end_byte == node.end_byte
        return ptype == "parameters"
    if ptype == "for_statement":
        left = parent.child_by_field_name("left")
        return left is not None and left.start_byte <= node.start_byte and node.end_byte <= left.end_byte
    if ptype == "as_pattern_target":
        return True
    if ptype == "attribute":
        gp = parent.parent
        if gp is not None and gp.type in ("assignment", "augmented_assignment"):
            left = gp.child_by_field_name("left")
            if left is not None and left.start_byte == parent.start_byte and left.end_byte == parent.end_byte:
                attr = parent.child_by_field_name("attribute")
                return attr is not None and attr.start_byte == node.start_byte
    return False


def _is_write_context_ts(node: tree_sitter.Node) -> bool:
    parent = node.parent
    if parent is None:
        return False
    ptype = parent.type
    if ptype in ("variable_declarator", "assignment_expression", "augmented_assignment_expression"):
        target = parent.child_by_field_name("name") or parent.child_by_field_name("left")
        return target is not None and target.start_byte <= node.start_byte and node.end_byte <= target.end_byte
    if ptype in ("required_parameter", "optional_parameter", "formal_parameters"):
        pattern = parent.child_by_field_name("pattern")
        if pattern is not None:
            return pattern.start_byte <= node.start_byte and node.end_byte <= pattern.end_byte
        return ptype == "formal_parameters"
    if ptype == "member_expression":
        gp = parent.parent
        if gp is not None and gp.type in ("assignment_expression", "augmented_assignment_expression"):
            left = gp.child_by_field_name("left")
            if left is not None and left.start_byte == parent.start_byte and left.end_byte == parent.end_byte:
                prop = parent.child_by_field_name("property")
                return prop is not None and prop.start_byte == node.start_byte
    return False


def _classify_occurrence_role(node: tree_sitter.Node, language: str) -> str:
    parent = node.parent
    if parent is None:
        return "read"
    ptype = parent.type

    if language == "python":
        if ptype in ("function_definition", "class_definition"):
            name_node = parent.child_by_field_name("name")
            if name_node is not None and name_node.start_byte == node.start_byte:
                return "definition"
        if ptype in ("import_statement", "import_from_statement", "aliased_import", "dotted_name"):
            cur = parent
            while cur is not None:
                if cur.type in ("import_statement", "import_from_statement"):
                    return "import"
                cur = cur.parent
        if ptype == "call":
            fn = parent.child_by_field_name("function")
            if fn is not None and fn.start_byte == node.start_byte:
                return "call"
        if ptype == "attribute":
            attr = parent.child_by_field_name("attribute")
            if attr is not None and attr.start_byte == node.start_byte:
                gp = parent.parent
                if gp is not None and gp.type == "call":
                    fn = gp.child_by_field_name("function")
                    if fn is not None and fn.start_byte == parent.start_byte:
                        return "call"
        if _is_write_context_py(node):
            return "write"
        return "read"

    # TypeScript / JavaScript
    if ptype in (
        "function_declaration",
        "method_definition",
        "class_declaration",
        "interface_declaration",
        "type_alias_declaration",
    ):
        name_node = parent.child_by_field_name("name")
        if name_node is not None and name_node.start_byte == node.start_byte:
            return "definition"
    if ptype in ("import_specifier", "import_clause", "namespace_import", "import_statement"):
        return "import"
    if ptype == "call_expression":
        fn = parent.child_by_field_name("function")
        if fn is not None and fn.start_byte == node.start_byte:
            return "call"
    if ptype == "member_expression":
        prop = parent.child_by_field_name("property")
        if prop is not None and prop.start_byte == node.start_byte:
            gp = parent.parent
            if gp is not None and gp.type == "call_expression":
                fn = gp.child_by_field_name("function")
                if fn is not None and fn.start_byte == parent.start_byte:
                    return "call"
    if _is_write_context_ts(node):
        return "write"
    return "read"


def _classify_occurrence_role_go(node: tree_sitter.Node) -> str:
    parent = node.parent
    if parent is None:
        return "read"
    ptype = parent.type
    if ptype in ("function_declaration", "method_declaration", "type_spec"):
        name_node = parent.child_by_field_name("name")
        if name_node is not None and name_node.start_byte == node.start_byte:
            return "definition"
    if ptype == "import_spec":
        return "import"
    if ptype == "call_expression":
        fn = parent.child_by_field_name("function")
        if fn is not None and fn.start_byte == node.start_byte:
            return "call"
    if ptype == "selector_expression":
        field = parent.child_by_field_name("field")
        if field is not None and field.start_byte == node.start_byte:
            gp = parent.parent
            if gp is not None and gp.type == "call_expression":
                fn = gp.child_by_field_name("function")
                if fn is not None and fn.start_byte == parent.start_byte:
                    return "call"
    if ptype in ("short_var_declaration", "assignment_statement", "var_spec", "const_spec"):
        left = parent.child_by_field_name("left") or parent.child_by_field_name("name")
        if left is not None and left.start_byte <= node.start_byte and node.end_byte <= left.end_byte:
            return "write"
    if ptype == "expression_list":
        gp = parent.parent
        if gp is not None and gp.type in ("short_var_declaration", "assignment_statement"):
            left = gp.child_by_field_name("left")
            if left is not None and left.start_byte == parent.start_byte:
                return "write"
    if ptype == "parameter_declaration":
        name_node = parent.child_by_field_name("name")
        if name_node is not None and name_node.start_byte == node.start_byte:
            return "write"
    return "read"


def _classify_occurrence_role_rust(node: tree_sitter.Node) -> str:
    parent = node.parent
    if parent is None:
        return "read"
    ptype = parent.type
    if ptype in ("function_item", "struct_item", "enum_item", "trait_item", "type_item"):
        name_node = parent.child_by_field_name("name")
        if name_node is not None and name_node.start_byte == node.start_byte:
            return "definition"
    cur = parent
    while cur is not None:
        if cur.type == "use_declaration":
            return "import"
        if cur.type in ("block", "function_item", "source_file"):
            break
        cur = cur.parent
    if ptype == "call_expression":
        fn = parent.child_by_field_name("function")
        if fn is not None and fn.start_byte == node.start_byte:
            return "call"
    if ptype in ("scoped_identifier", "field_expression"):
        gp = parent.parent
        if gp is not None and gp.type == "call_expression":
            fn = gp.child_by_field_name("function")
            if fn is not None and fn.start_byte == parent.start_byte:
                return "call"
    if ptype in ("let_declaration", "parameter"):
        pat = parent.child_by_field_name("pattern")
        if pat is not None and pat.start_byte <= node.start_byte and node.end_byte <= pat.end_byte:
            return "write"
    if ptype in ("assignment_expression", "compound_assignment_expr"):
        left = parent.child_by_field_name("left")
        if left is not None and left.start_byte <= node.start_byte and node.end_byte <= left.end_byte:
            return "write"
    return "read"


def _scan_identifier_occurrences(
    file_path: str,
    source: str,
    symbol: str,
    defs: list[SymbolDef],
    diff_paths: set[str],
    diff_lines: set[int],
    line_range: tuple[int, int] | None = None,
) -> tuple[list[SymbolOccurrence], bool]:
    """Walk tree-sitter AST of a single file to classify every occurrence of `symbol`.

    Returns `(occurrences, saw_attribute_access)`.
    """
    if not source or symbol not in source:
        return [], False

    parser, language = _get_parser(file_path)
    if parser is None:
        return [], False

    source_bytes = source.encode("utf-8", errors="replace")
    source_lines = source.splitlines()
    tree = parser.parse(source_bytes)
    sym_bytes = symbol.encode("utf-8")

    occurrences: list[SymbolOccurrence] = []
    saw_attribute = False
    in_diff_file = file_path in diff_paths
    is_test_file = is_test_path(file_path)

    if language == "python":
        ident_types = {"identifier"}
    elif language == "go":
        ident_types = {"identifier", "field_identifier", "type_identifier"}
    elif language == "rust":
        ident_types = {"identifier", "field_identifier", "type_identifier"}
    else:
        ident_types = {"identifier", "property_identifier", "type_identifier", "shorthand_property_identifier"}

    stack: list[tree_sitter.Node] = [tree.root_node]
    while stack:
        node = stack.pop()
        if line_range is not None:
            n_start = node.start_point.row + 1
            n_end = node.end_point.row + 1
            if n_end < line_range[0] or n_start > line_range[1]:
                continue

        if node.type in ident_types:
            if source_bytes[node.start_byte : node.end_byte] == sym_bytes:
                lineno = node.start_point.row + 1
                col = node.start_point.column + 1
                if line_range is not None and not (line_range[0] <= lineno <= line_range[1]):
                    continue

                parent = node.parent
                if parent is not None:
                    if language == "python" and parent.type == "attribute":
                        attr = parent.child_by_field_name("attribute")
                        if attr is not None and attr.start_byte == node.start_byte:
                            saw_attribute = True
                    elif language in ("typescript", "javascript") and parent.type == "member_expression":
                        prop = parent.child_by_field_name("property")
                        if prop is not None and prop.start_byte == node.start_byte:
                            saw_attribute = True
                    elif language == "go" and parent.type == "selector_expression":
                        field = parent.child_by_field_name("field")
                        if field is not None and field.start_byte == node.start_byte:
                            saw_attribute = True
                    elif language == "rust" and parent.type == "field_expression":
                        field = parent.child_by_field_name("field")
                        if field is not None and field.start_byte == node.start_byte:
                            saw_attribute = True

                if language == "go":
                    role = _classify_occurrence_role_go(node)
                elif language == "rust":
                    role = _classify_occurrence_role_rust(node)
                else:
                    role = _classify_occurrence_role(node, language)
                enclosing_def = _enclosing_for_line(lineno, defs)
                snippet = source_lines[lineno - 1].strip()[:160] if 1 <= lineno <= len(source_lines) else ""
                occurrences.append(
                    SymbolOccurrence(
                        file_path=file_path,
                        line=lineno,
                        column=col,
                        enclosing_symbol=enclosing_def.qualified_name if enclosing_def else None,
                        role=role,  # type: ignore[arg-type]
                        snippet=snippet,
                        in_diff=in_diff_file,
                        is_test=is_test_file,
                        line_in_diff=(lineno in diff_lines),
                    )
                )
        else:
            children = node.children
            if children:
                stack.extend(reversed(children))

    return occurrences, saw_attribute


def analyze_symbol_impact(
    symbol: str,
    source_file: str,
    source_line: int,
    files: list[FileReview],
    head_sources: dict[str, str],
    repo_sources: dict[str, str],
) -> SymbolImpactReport:
    """Compute diff-aware bidirectional impact for a clicked symbol in the repo."""
    started = time.perf_counter()
    clean_symbol = symbol.strip()
    norm_source_file = source_file.replace("\\", "/")

    diff_paths = {f.path for f in files}
    diff_lines_by_file = _collect_diff_lines_by_file(files)

    # Track symbols modified in this diff for upstream ripple detection
    changed_symbol_names: set[str] = set()
    changed_symbol_keys: set[tuple[str, str]] = set()
    for f in files:
        for sc in f.symbol_changes:
            changed_symbol_names.add(sc.name)
            changed_symbol_names.add(sc.name.rsplit(".", 1)[-1])
            changed_symbol_keys.add((f.path, sc.name.rsplit(".", 1)[-1]))

    effective_sources: dict[str, str] = {}
    for p, src in repo_sources.items():
        effective_sources[p.replace("\\", "/")] = src
    for p, src in head_sources.items():
        effective_sources[p.replace("\\", "/")] = src

    # Parse FileSymbols across repo (cached by content hash)
    parsed_files: dict[str, FileSymbols] = {}
    defs_by_name: dict[str, list[SymbolDef]] = {}
    for p, src in effective_sources.items():
        syms = analyze_file_cached(p, src)
        if syms is None:
            continue
        parsed_files[p] = syms
        for d in syms.definitions:
            defs_by_name.setdefault(d.name, []).append(d)

    source_syms = parsed_files.get(norm_source_file)
    source_defs = source_syms.definitions if source_syms else []
    enclosing_def = _enclosing_for_line(source_line, source_defs)

    # 1. Resolve matching callable / type definitions
    matching_defs = defs_by_name.get(clean_symbol, [])
    # Prefer definition in source_file, then imported files, then exported repo defs
    same_file_defs = [d for d in matching_defs if d.file_path == norm_source_file]
    imported_modules: set[str] = set()
    if source_syms:
        for imp in source_syms.imports:
            if clean_symbol in imp.names:
                imported_modules.add(imp.module.strip("."))
            if imp.module:
                imported_modules.add(imp.module.strip("."))

    def _def_rank(d: SymbolDef) -> tuple[int, int, str, int]:
        is_same = 0 if d.file_path == norm_source_file else 1
        stem = PurePosixPath(d.file_path).stem
        is_imp = 0 if any(stem in m or m in d.file_path for m in imported_modules) else 1
        return (is_same, is_imp, d.file_path, d.start_line)

    matching_defs_sorted = sorted(matching_defs, key=_def_rank)

    # Check local occurrences in source_file to distinguish local variables vs attributes vs callables
    src_text = effective_sources.get(norm_source_file, "")
    src_occs, saw_attr_in_src = _scan_identifier_occurrences(
        norm_source_file,
        src_text,
        clean_symbol,
        source_defs,
        diff_paths,
        diff_lines_by_file.get(norm_source_file, set()),
    )

    clicked_is_attr = saw_attr_in_src and any(
        o.line == source_line for o in src_occs
    )

    inferred_kind: str = "unknown"
    scope: str = "repository"
    primary_def: SymbolDef | None = None

    if same_file_defs:
        primary_def = same_file_defs[0]
        inferred_kind = primary_def.kind
    elif matching_defs_sorted and not clicked_is_attr:
        primary_def = matching_defs_sorted[0]
        inferred_kind = primary_def.kind
    elif clicked_is_attr:
        inferred_kind = "attribute"
        scope = "repository"
    else:
        # Check if this identifier is written inside enclosing_def (local variable / param)
        inferred_kind = "variable"
        if enclosing_def is not None:
            local_writes = [
                o
                for o in src_occs
                if o.role == "write"
                and enclosing_def.start_line <= o.line <= enclosing_def.end_line
            ]
            module_level_writes = [
                o for o in src_occs if o.role == "write" and o.enclosing_symbol is None
            ]
            if local_writes and not module_level_writes:
                scope = "local"

    definitions: list[SymbolOccurrence] = []
    downstream_untouched: list[SymbolOccurrence] = []
    downstream_in_diff: list[SymbolOccurrence] = []
    downstream_tests: list[SymbolOccurrence] = []
    upstream: list[UpstreamDependency] = []

    if scope == "local" and enclosing_def is not None:
        # Trace exact reads (downstream) and writes (upstream) strictly inside enclosing function
        local_occs, _ = _scan_identifier_occurrences(
            norm_source_file,
            src_text,
            clean_symbol,
            source_defs,
            diff_paths,
            diff_lines_by_file.get(norm_source_file, set()),
            line_range=(enclosing_def.start_line, enclosing_def.end_line),
        )
        for occ in local_occs:
            if occ.role == "write":
                if not definitions:
                    definitions.append(occ.model_copy(update={"role": "definition"}))
                upstream.append(
                    UpstreamDependency(
                        name=clean_symbol,
                        kind="write",
                        file_path=occ.file_path,
                        line=occ.line,
                        target_file=occ.file_path,
                        target_line=occ.line,
                        snippet=occ.snippet,
                        changed_in_diff=occ.line_in_diff,
                    )
                )
            elif occ.role in ("read", "call"):
                if occ.is_test:
                    downstream_tests.append(occ)
                else:
                    downstream_in_diff.append(occ)
    else:
        # Repository-wide diff-aware tracing
        for d in matching_defs_sorted[:10]:
            d_src = effective_sources.get(d.file_path, "")
            d_lines = d_src.splitlines()
            snippet = d_lines[d.start_line - 1].strip()[:160] if 1 <= d.start_line <= len(d_lines) else d.signature
            definitions.append(
                SymbolOccurrence(
                    file_path=d.file_path,
                    line=d.start_line,
                    column=1,
                    enclosing_symbol=d.qualified_name,
                    role="definition",
                    snippet=snippet,
                    in_diff=(d.file_path in diff_paths),
                    is_test=is_test_path(d.file_path),
                    line_in_diff=(d.start_line in diff_lines_by_file.get(d.file_path, set())),
                )
            )

        is_callable_or_type = inferred_kind in ("function", "method", "class", "interface", "type")

        for p, src in effective_sources.items():
            if clean_symbol not in src:
                continue
            p_syms = parsed_files.get(p)
            p_defs = p_syms.definitions if p_syms else []
            occs, _ = _scan_identifier_occurrences(
                p,
                src,
                clean_symbol,
                p_defs,
                diff_paths,
                diff_lines_by_file.get(p, set()),
            )
            for occ in occs:
                if occ.role == "definition":
                    continue
                if not is_callable_or_type and occ.role == "write":
                    if not definitions:
                        definitions.append(occ.model_copy(update={"role": "definition"}))
                    upstream.append(
                        UpstreamDependency(
                            name=clean_symbol,
                            kind="write",
                            file_path=occ.file_path,
                            line=occ.line,
                            target_file=occ.file_path,
                            target_line=occ.line,
                            snippet=occ.snippet,
                            changed_in_diff=occ.line_in_diff or occ.in_diff,
                        )
                    )
                    continue

                if occ.is_test:
                    downstream_tests.append(occ)
                elif occ.in_diff:
                    downstream_in_diff.append(occ)
                else:
                    downstream_untouched.append(occ)

        # Upstream dependencies for callables/classes: outgoing calls inside primary definition
        if is_callable_or_type and primary_def is not None:
            def_syms = parsed_files.get(primary_def.file_path)
            if def_syms is not None:
                seen_callees: set[tuple[str, int]] = set()
                for call in def_syms.calls:
                    if not (primary_def.start_line <= call.line <= primary_def.end_line):
                        continue
                    callee = call.callee_name
                    if not callee or callee == clean_symbol or callee in _BUILTIN_CALLEES:
                        continue
                    key = (callee, call.line)
                    if key in seen_callees:
                        continue
                    seen_callees.add(key)

                    target_defs = defs_by_name.get(callee, [])
                    target_def = target_defs[0] if target_defs else None
                    is_changed = (
                        callee in changed_symbol_names
                        or (
                            target_def is not None
                            and (target_def.file_path, callee) in changed_symbol_keys
                        )
                    )
                    upstream.append(
                        UpstreamDependency(
                            name=callee,
                            kind="call",
                            file_path=primary_def.file_path,
                            line=call.line,
                            target_file=target_def.file_path if target_def else None,
                            target_line=target_def.start_line if target_def else None,
                            snippet=call.snippet,
                            changed_in_diff=is_changed,
                        )
                    )

    # Sort deterministically: changed/important first
    downstream_untouched.sort(key=lambda o: (o.file_path, o.line))
    downstream_in_diff.sort(key=lambda o: (not o.line_in_diff, o.file_path, o.line))
    downstream_tests.sort(key=lambda o: (o.file_path, o.line))
    upstream.sort(key=lambda u: (not u.changed_in_diff, u.target_file is None, u.file_path, u.line))

    elapsed_ms = max(0, int((time.perf_counter() - started) * 1000))
    return SymbolImpactReport(
        symbol=clean_symbol,
        source_file=norm_source_file,
        source_line=source_line,
        inferred_kind=inferred_kind,  # type: ignore[arg-type]
        scope=scope,  # type: ignore[arg-type]
        enclosing_symbol=enclosing_def.qualified_name if enclosing_def else None,
        definitions=definitions[:10],
        downstream_untouched=downstream_untouched[:_MAX_OCCURRENCES_PER_BUCKET],
        downstream_in_diff=downstream_in_diff[:_MAX_OCCURRENCES_PER_BUCKET],
        downstream_tests=downstream_tests[:_MAX_OCCURRENCES_PER_BUCKET],
        upstream=upstream[:_MAX_UPSTREAM_ITEMS],
        upstream_changed_in_diff_count=sum(1 for u in upstream if u.changed_in_diff),
        analysis_ms=elapsed_ms,
    )
