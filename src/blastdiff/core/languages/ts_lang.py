"""Tree-sitter based TypeScript and JavaScript AST analyzer."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

import tree_sitter
import tree_sitter_javascript
import tree_sitter_typescript

from blastdiff.core.languages.base import detect_language
from blastdiff.core.models import CallSite, FileSymbols, ImportRef, SymbolDef

_WS_RE = re.compile(r"\s+")
_MAX_SNIPPET_LEN = 160


def _collapse_ws(text: str) -> str:
    collapsed = _WS_RE.sub(" ", text).strip()
    collapsed = re.sub(r"\(\s+", "(", collapsed)
    collapsed = re.sub(r"\s+\)", ")", collapsed)
    collapsed = re.sub(r",\s*\)", ")", collapsed)
    return collapsed


def _node_text(node: tree_sitter.Node | None, source_bytes: bytes) -> str:
    if node is None:
        return ""
    return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _strip_quotes(raw: str) -> str:
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"', "`"):
        return raw[1:-1]
    return raw


class TypeScriptAnalyzer:
    """Extracts TS/TSX/JS/JSX symbol definitions, imports, and call sites."""

    language: str = "typescript"
    extensions: tuple[str, ...] = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")

    def __init__(self) -> None:
        self._ts_parser = tree_sitter.Parser(
            tree_sitter.Language(tree_sitter_typescript.language_typescript())
        )
        self._tsx_parser = tree_sitter.Parser(
            tree_sitter.Language(tree_sitter_typescript.language_tsx())
        )
        self._js_parser = tree_sitter.Parser(
            tree_sitter.Language(tree_sitter_javascript.language())
        )

    def _select_parser(self, file_path: str) -> tree_sitter.Parser:
        suffix = PurePosixPath(file_path.replace("\\", "/")).suffix.lower()
        if suffix == ".tsx":
            return self._tsx_parser
        if suffix in (".ts", ".mts", ".cts"):
            return self._ts_parser
        return self._js_parser

    def analyze_file(self, file_path: str, source: str) -> FileSymbols:
        lang = detect_language(file_path)
        if not source:
            return FileSymbols(file_path=file_path, language=lang)

        source_bytes = source.encode("utf-8", errors="replace")
        source_lines = source.splitlines()
        parser = self._select_parser(file_path)
        tree = parser.parse(source_bytes)

        definitions: list[SymbolDef] = []
        imports: list[ImportRef] = []
        calls: list[CallSite] = []
        re_exported_names: set[str] = set()

        def snippet_for_line(lineno: int) -> str:
            if 1 <= lineno <= len(source_lines):
                return source_lines[lineno - 1].strip()[:_MAX_SNIPPET_LEN]
            return ""

        def extract_import(node: tree_sitter.Node) -> None:
            line = node.start_point.row + 1
            src_node = node.child_by_field_name("source")
            module_name = _strip_quotes(_node_text(src_node, source_bytes))
            names: list[str] = []
            for child in node.children:
                if child.type == "import_clause":
                    for ic in child.children:
                        if ic.type == "identifier":
                            names.append(_node_text(ic, source_bytes).strip())
                        elif ic.type == "namespace_import":
                            names.append("*")
                        elif ic.type == "named_imports":
                            for spec in ic.children:
                                if spec.type == "import_specifier":
                                    orig = spec.child_by_field_name("name")
                                    orig_txt = _node_text(orig, source_bytes).strip()
                                    if orig_txt:
                                        names.append(orig_txt)
            if module_name:
                imports.append(
                    ImportRef(module=module_name, names=names, line=line, file_path=file_path)
                )

        def is_async_node(node: tree_sitter.Node) -> bool:
            return any(c.type == "async" for c in node.children)

        def is_private_member(node: tree_sitter.Node) -> bool:
            for child in node.children:
                if child.type == "accessibility_modifier":
                    if _node_text(child, source_bytes).strip() == "private":
                        return True
            return False

        def build_fn_signature(
            name: str,
            fn_node: tree_sitter.Node,
            include_keyword: bool = True,
        ) -> str:
            prefix = "async " if is_async_node(fn_node) else ""
            kw = "function " if include_keyword else ""
            type_params = _node_text(fn_node.child_by_field_name("type_parameters"), source_bytes).strip()
            params_node = fn_node.child_by_field_name("parameters")
            if params_node is not None:
                params_txt = _node_text(params_node, source_bytes).strip()
            else:
                single_param = fn_node.child_by_field_name("parameter")
                if single_param is not None:
                    params_txt = f"({_node_text(single_param, source_bytes).strip()})"
                else:
                    params_txt = "()"
            ret_node = fn_node.child_by_field_name("return_type")
            if ret_node is None:
                ret_node = next(
                    (c for c in fn_node.children if c.type == "type_annotation"),
                    None,
                )
            ret_txt = _node_text(ret_node, source_bytes).strip()
            return _collapse_ws(f"{prefix}{kw}{name}{type_params}{params_txt}{ret_txt}")

        def visit(
            node: tree_sitter.Node,
            class_stack: list[str],
            enclosing_symbol: str | None,
            inside_function: bool,
            parent_exported: bool,
        ) -> None:
            ntype = node.type

            if ntype == "import_statement":
                extract_import(node)
                return

            if ntype == "export_statement":
                # Collect `export { foo, bar }` names
                for child in node.children:
                    if child.type == "export_clause":
                        for spec in child.children:
                            if spec.type == "export_specifier":
                                name_n = spec.child_by_field_name("name")
                                nm = _node_text(name_n, source_bytes).strip()
                                if nm:
                                    re_exported_names.add(nm)
                for child in node.children:
                    visit(child, class_stack, enclosing_symbol, inside_function, True)
                return

            if ntype in ("function_declaration", "generator_function_declaration"):
                name_node = node.child_by_field_name("name")
                name = _node_text(name_node, source_bytes).strip()
                if name:
                    qualified = (
                        f"{enclosing_symbol}.{name}"
                        if (enclosing_symbol and inside_function)
                        else name
                    )
                    sig = build_fn_signature(name, node, include_keyword=True)
                    definitions.append(
                        SymbolDef(
                            name=name,
                            qualified_name=qualified,
                            kind="function",
                            signature=sig,
                            start_line=node.start_point.row + 1,
                            end_line=node.end_point.row + 1,
                            exported=parent_exported and not inside_function,
                            file_path=file_path,
                        )
                    )
                    body = node.child_by_field_name("body")
                    if body is not None:
                        for child in body.children:
                            visit(child, class_stack, qualified, True, False)
                    return

            if ntype == "class_declaration":
                name_node = node.child_by_field_name("name")
                name = _node_text(name_node, source_bytes).strip()
                if name:
                    qualified = ".".join([*class_stack, name]) if class_stack else name
                    heritage_parts: list[str] = []
                    for child in node.children:
                        if child.type in ("type_parameters", "class_heritage"):
                            heritage_parts.append(_node_text(child, source_bytes).strip())
                    heritage = " ".join(p for p in heritage_parts if p)
                    sig = _collapse_ws(f"class {name} {heritage}" if heritage else f"class {name}")
                    definitions.append(
                        SymbolDef(
                            name=name,
                            qualified_name=qualified,
                            kind="class",
                            signature=sig,
                            start_line=node.start_point.row + 1,
                            end_line=node.end_point.row + 1,
                            exported=parent_exported and not inside_function,
                            file_path=file_path,
                        )
                    )
                    body = node.child_by_field_name("body")
                    if body is not None:
                        next_classes = [*class_stack, name]
                        for child in body.children:
                            visit(child, next_classes, qualified, inside_function, parent_exported)
                    return

            if ntype == "method_definition":
                name_node = node.child_by_field_name("name")
                name = _node_text(name_node, source_bytes).strip()
                if name:
                    qualified = f"{'.'.join(class_stack)}.{name}" if class_stack else name
                    sig = build_fn_signature(name, node, include_keyword=False)
                    exported = (
                        not inside_function
                        and not is_private_member(node)
                        and not name.startswith(("_", "#"))
                    )
                    definitions.append(
                        SymbolDef(
                            name=name,
                            qualified_name=qualified,
                            kind="method",
                            signature=sig,
                            start_line=node.start_point.row + 1,
                            end_line=node.end_point.row + 1,
                            exported=exported,
                            file_path=file_path,
                        )
                    )
                    body = node.child_by_field_name("body")
                    if body is not None:
                        for child in body.children:
                            visit(child, class_stack, qualified, True, False)
                    return

            if ntype == "interface_declaration":
                name_node = node.child_by_field_name("name")
                name = _node_text(name_node, source_bytes).strip()
                if name:
                    sig = _collapse_ws(_node_text(node, source_bytes))
                    definitions.append(
                        SymbolDef(
                            name=name,
                            qualified_name=name,
                            kind="interface",
                            signature=sig,
                            start_line=node.start_point.row + 1,
                            end_line=node.end_point.row + 1,
                            exported=parent_exported and not inside_function,
                            file_path=file_path,
                        )
                    )
                return

            if ntype == "type_alias_declaration":
                name_node = node.child_by_field_name("name")
                name = _node_text(name_node, source_bytes).strip()
                if name:
                    raw = _node_text(node, source_bytes).strip().rstrip(";")
                    sig = _collapse_ws(raw)
                    definitions.append(
                        SymbolDef(
                            name=name,
                            qualified_name=name,
                            kind="type",
                            signature=sig,
                            start_line=node.start_point.row + 1,
                            end_line=node.end_point.row + 1,
                            exported=parent_exported and not inside_function,
                            file_path=file_path,
                        )
                    )
                return

            if ntype in ("lexical_declaration", "variable_declaration"):
                for child in node.children:
                    if child.type == "variable_declarator":
                        var_name_node = child.child_by_field_name("name")
                        value_node = child.child_by_field_name("value")
                        if (
                            var_name_node is not None
                            and var_name_node.type == "identifier"
                            and value_node is not None
                            and value_node.type in ("arrow_function", "function_expression")
                            and not inside_function
                        ):
                            name = _node_text(var_name_node, source_bytes).strip()
                            if name:
                                sig = build_fn_signature(name, value_node, include_keyword=False)
                                definitions.append(
                                    SymbolDef(
                                        name=name,
                                        qualified_name=name,
                                        kind="function",
                                        signature=sig,
                                        start_line=child.start_point.row + 1,
                                        end_line=child.end_point.row + 1,
                                        exported=parent_exported,
                                        file_path=file_path,
                                    )
                                )
                                body = value_node.child_by_field_name("body")
                                if body is not None:
                                    visit(body, class_stack, name, True, False)
                                continue
                    visit(child, class_stack, enclosing_symbol, inside_function, False)
                return

            if ntype == "call_expression":
                func_node = node.child_by_field_name("function")
                callee_name = ""
                if func_node is not None:
                    if func_node.type == "identifier":
                        callee_name = _node_text(func_node, source_bytes).strip()
                    elif func_node.type == "member_expression":
                        prop_node = func_node.child_by_field_name("property")
                        callee_name = _node_text(prop_node, source_bytes).strip()
                if callee_name == "require":
                    args_node = node.child_by_field_name("arguments")
                    if args_node is not None:
                        for arg in args_node.children:
                            if arg.type == "string":
                                mod = _strip_quotes(_node_text(arg, source_bytes))
                                if mod:
                                    imports.append(
                                        ImportRef(
                                            module=mod,
                                            names=[],
                                            line=node.start_point.row + 1,
                                            file_path=file_path,
                                        )
                                    )
                                break
                if callee_name:
                    line = node.start_point.row + 1
                    calls.append(
                        CallSite(
                            callee_name=callee_name,
                            line=line,
                            enclosing_symbol=enclosing_symbol,
                            file_path=file_path,
                            snippet=snippet_for_line(line),
                        )
                    )

            elif ntype == "new_expression":
                ctor_node = node.child_by_field_name("constructor")
                callee_name = ""
                if ctor_node is not None:
                    if ctor_node.type == "identifier":
                        callee_name = _node_text(ctor_node, source_bytes).strip()
                    elif ctor_node.type == "member_expression":
                        prop_node = ctor_node.child_by_field_name("property")
                        callee_name = _node_text(prop_node, source_bytes).strip()
                if callee_name:
                    line = node.start_point.row + 1
                    calls.append(
                        CallSite(
                            callee_name=callee_name,
                            line=line,
                            enclosing_symbol=enclosing_symbol,
                            file_path=file_path,
                            snippet=snippet_for_line(line),
                        )
                    )

            for child in node.children:
                visit(child, class_stack, enclosing_symbol, inside_function, False)

        visit(tree.root_node, [], None, False, False)

        if re_exported_names:
            for sym in definitions:
                if sym.name in re_exported_names and "." not in sym.qualified_name:
                    sym.exported = True

        return FileSymbols(
            file_path=file_path,
            language=lang,
            definitions=definitions,
            imports=imports,
            calls=calls,
        )
