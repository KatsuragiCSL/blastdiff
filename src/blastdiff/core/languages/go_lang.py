"""Tree-sitter based Go AST analyzer."""

from __future__ import annotations

import re

import tree_sitter
import tree_sitter_go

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
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ('"', "`"):
        return raw[1:-1]
    return raw


def _extract_receiver_type(receiver_node: tree_sitter.Node | None, source_bytes: bytes) -> str:
    if receiver_node is None:
        return ""
    for child in receiver_node.children:
        if child.type == "parameter_declaration":
            type_node = child.child_by_field_name("type")
            if type_node is not None:
                raw = _node_text(type_node, source_bytes).strip().lstrip("*")
                # Strip generic type arguments like Box[T]
                return raw.split("[", 1)[0].strip()
    return ""


class GoAnalyzer:
    """Extracts Go symbol definitions, imports, and call sites via tree-sitter."""

    language: str = "go"
    extensions: tuple[str, ...] = (".go",)

    def __init__(self) -> None:
        self._language = tree_sitter.Language(tree_sitter_go.language())
        self._parser = tree_sitter.Parser(self._language)

    def analyze_file(self, file_path: str, source: str) -> FileSymbols:
        if not source:
            return FileSymbols(file_path=file_path, language=self.language)

        source_bytes = source.encode("utf-8", errors="replace")
        source_lines = source.splitlines()
        tree = self._parser.parse(source_bytes)

        definitions: list[SymbolDef] = []
        imports: list[ImportRef] = []
        calls: list[CallSite] = []

        def snippet_for_line(lineno: int) -> str:
            if 1 <= lineno <= len(source_lines):
                return source_lines[lineno - 1].strip()[:_MAX_SNIPPET_LEN]
            return ""

        def extract_callee_name(fn_node: tree_sitter.Node | None) -> str:
            if fn_node is None:
                return ""
            if fn_node.type == "identifier":
                return _node_text(fn_node, source_bytes).strip()
            if fn_node.type == "selector_expression":
                field_node = fn_node.child_by_field_name("field")
                return _node_text(field_node, source_bytes).strip()
            if fn_node.type == "parenthesized_expression":
                for c in fn_node.named_children:
                    return extract_callee_name(c)
            return ""

        def visit(node: tree_sitter.Node, enclosing_symbol: str | None) -> None:
            ntype = node.type

            if ntype == "import_spec":
                line = node.start_point.row + 1
                path_node = node.child_by_field_name("path")
                name_node = node.child_by_field_name("name")
                mod_path = _strip_quotes(_node_text(path_node, source_bytes))
                alias = _node_text(name_node, source_bytes).strip()
                names = [alias] if alias and alias not in (".", "_") else []
                if mod_path:
                    imports.append(
                        ImportRef(module=mod_path, names=names, line=line, file_path=file_path)
                    )
                return

            if ntype == "type_spec":
                name_node = node.child_by_field_name("name")
                type_node = node.child_by_field_name("type")
                name = _node_text(name_node, source_bytes).strip()
                if name:
                    if type_node is not None and type_node.type == "struct_type":
                        kind = "class"
                        sig = f"type {name} struct"
                    elif type_node is not None and type_node.type == "interface_type":
                        kind = "interface"
                        sig = f"type {name} interface"
                    else:
                        kind = "type"
                        sig = _collapse_ws(f"type {name} {_node_text(type_node, source_bytes)}")[:140]
                    definitions.append(
                        SymbolDef(
                            name=name,
                            qualified_name=name,
                            kind=kind,  # type: ignore[arg-type]
                            signature=sig,
                            start_line=node.start_point.row + 1,
                            end_line=node.end_point.row + 1,
                            exported=bool(name and name[0].isupper()),
                            file_path=file_path,
                        )
                    )
                return

            if ntype == "function_declaration":
                name_node = node.child_by_field_name("name")
                params_node = node.child_by_field_name("parameters")
                result_node = node.child_by_field_name("result")
                body_node = node.child_by_field_name("body")
                name = _node_text(name_node, source_bytes).strip()
                if name:
                    params_txt = _node_text(params_node, source_bytes) or "()"
                    result_txt = _node_text(result_node, source_bytes).strip()
                    sig_raw = f"func {name}{params_txt} {result_txt}" if result_txt else f"func {name}{params_txt}"
                    definitions.append(
                        SymbolDef(
                            name=name,
                            qualified_name=name,
                            kind="function",
                            signature=_collapse_ws(sig_raw),
                            start_line=node.start_point.row + 1,
                            end_line=node.end_point.row + 1,
                            exported=bool(name and name[0].isupper()),
                            file_path=file_path,
                        )
                    )
                    if body_node is not None:
                        visit(body_node, name)
                    return

            if ntype == "method_declaration":
                recv_node = node.child_by_field_name("receiver")
                name_node = node.child_by_field_name("name")
                params_node = node.child_by_field_name("parameters")
                result_node = node.child_by_field_name("result")
                body_node = node.child_by_field_name("body")
                name = _node_text(name_node, source_bytes).strip()
                if name:
                    recv_type = _extract_receiver_type(recv_node, source_bytes)
                    qualified = f"{recv_type}.{name}" if recv_type else name
                    recv_txt = _node_text(recv_node, source_bytes)
                    params_txt = _node_text(params_node, source_bytes) or "()"
                    result_txt = _node_text(result_node, source_bytes).strip()
                    sig_raw = (
                        f"func {recv_txt} {name}{params_txt} {result_txt}"
                        if result_txt
                        else f"func {recv_txt} {name}{params_txt}"
                    )
                    definitions.append(
                        SymbolDef(
                            name=name,
                            qualified_name=qualified,
                            kind="method",
                            signature=_collapse_ws(sig_raw),
                            start_line=node.start_point.row + 1,
                            end_line=node.end_point.row + 1,
                            exported=bool(name and name[0].isupper()),
                            file_path=file_path,
                        )
                    )
                    if body_node is not None:
                        visit(body_node, qualified)
                    return

            if ntype == "call_expression":
                fn_node = node.child_by_field_name("function")
                callee = extract_callee_name(fn_node)
                if callee:
                    line = node.start_point.row + 1
                    calls.append(
                        CallSite(
                            callee_name=callee,
                            line=line,
                            enclosing_symbol=enclosing_symbol,
                            file_path=file_path,
                            snippet=snippet_for_line(line),
                        )
                    )

            for child in node.children:
                visit(child, enclosing_symbol)

        visit(tree.root_node, None)
        return FileSymbols(
            file_path=file_path,
            language=self.language,
            definitions=definitions,
            imports=imports,
            calls=calls,
        )
