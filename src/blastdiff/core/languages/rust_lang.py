"""Tree-sitter based Rust AST analyzer."""

from __future__ import annotations

import re

import tree_sitter
import tree_sitter_rust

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


def _has_pub_visibility(node: tree_sitter.Node, source_bytes: bytes) -> bool:
    for child in node.children:
        if child.type == "visibility_modifier":
            txt = _node_text(child, source_bytes).strip()
            return txt.startswith("pub")
    return False


def _parse_use_clause(raw_use: str) -> list[tuple[str, list[str]]]:
    """Parse Rust `use crate::foo::{a, b};` into `(module_path, imported_names)` pairs."""
    cleaned = raw_use.strip()
    if cleaned.startswith("pub "):
        cleaned = re.sub(r"^pub(?:\([^)]*\))?\s+", "", cleaned)
    if cleaned.startswith("use "):
        cleaned = cleaned[4:].strip()
    cleaned = cleaned.rstrip(";").strip()
    if not cleaned:
        return []

    if "{" in cleaned and "}" in cleaned:
        prefix, rest = cleaned.split("{", 1)
        mod = prefix.rstrip(":").strip().replace("::", "/")
        inner = rest.rsplit("}", 1)[0]
        names: list[str] = []
        for item in inner.split(","):
            part = item.strip()
            if not part or part == "self":
                continue
            part = part.split(" as ", 1)[0].strip()
            leaf = part.rsplit("::", 1)[-1].strip()
            if leaf:
                names.append(leaf)
        return [(mod, names)]

    base = cleaned.split(" as ", 1)[0].strip()
    if "::" in base:
        mod_part, leaf = base.rsplit("::", 1)
        return [(mod_part.replace("::", "/"), [leaf] if leaf != "*" else ["*"])]
    return [(base, [])]


class RustAnalyzer:
    """Extracts Rust symbol definitions, imports, and call sites via tree-sitter."""

    language: str = "rust"
    extensions: tuple[str, ...] = (".rs",)

    def __init__(self) -> None:
        self._language = tree_sitter.Language(tree_sitter_rust.language())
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
            if fn_node.type == "scoped_identifier":
                name_node = fn_node.child_by_field_name("name")
                return _node_text(name_node, source_bytes).strip()
            if fn_node.type == "field_expression":
                field_node = fn_node.child_by_field_name("field")
                return _node_text(field_node, source_bytes).strip()
            if fn_node.type == "generic_function":
                inner = fn_node.child_by_field_name("function")
                return extract_callee_name(inner)
            return ""

        def visit(
            node: tree_sitter.Node,
            impl_type: str | None,
            enclosing_symbol: str | None,
        ) -> None:
            ntype = node.type

            if ntype == "use_declaration":
                line = node.start_point.row + 1
                raw = _node_text(node, source_bytes)
                for mod, names in _parse_use_clause(raw):
                    imports.append(
                        ImportRef(module=mod, names=names, line=line, file_path=file_path)
                    )
                return

            if ntype in ("struct_item", "enum_item", "trait_item", "type_item"):
                name_node = node.child_by_field_name("name")
                name = _node_text(name_node, source_bytes).strip()
                if name:
                    kind_map = {
                        "struct_item": "class",
                        "enum_item": "type",
                        "trait_item": "interface",
                        "type_item": "type",
                    }
                    kw_map = {
                        "struct_item": "struct",
                        "enum_item": "enum",
                        "trait_item": "trait",
                        "type_item": "type",
                    }
                    exported = _has_pub_visibility(node, source_bytes)
                    prefix = "pub " if exported else ""
                    definitions.append(
                        SymbolDef(
                            name=name,
                            qualified_name=name,
                            kind=kind_map[ntype],  # type: ignore[arg-type]
                            signature=f"{prefix}{kw_map[ntype]} {name}",
                            start_line=node.start_point.row + 1,
                            end_line=node.end_point.row + 1,
                            exported=exported,
                            file_path=file_path,
                        )
                    )
                return

            if ntype == "impl_item":
                type_node = node.child_by_field_name("type")
                type_name = _node_text(type_node, source_bytes).strip().split("<", 1)[0].strip()
                body = node.child_by_field_name("body")
                if body is not None:
                    for child in body.children:
                        visit(child, type_name or impl_type, enclosing_symbol)
                return

            if ntype == "function_item":
                name_node = node.child_by_field_name("name")
                params_node = node.child_by_field_name("parameters")
                ret_node = node.child_by_field_name("return_type")
                body_node = node.child_by_field_name("body")
                name = _node_text(name_node, source_bytes).strip()
                if name:
                    is_method = impl_type is not None
                    qualified = f"{impl_type}.{name}" if is_method else name
                    exported = _has_pub_visibility(node, source_bytes)
                    params_txt = _node_text(params_node, source_bytes) or "()"
                    ret_txt = _node_text(ret_node, source_bytes).strip()
                    pub_prefix = "pub " if exported else ""
                    sig_raw = (
                        f"{pub_prefix}fn {name}{params_txt} -> {ret_txt}"
                        if ret_txt
                        else f"{pub_prefix}fn {name}{params_txt}"
                    )
                    definitions.append(
                        SymbolDef(
                            name=name,
                            qualified_name=qualified,
                            kind="method" if is_method else "function",
                            signature=_collapse_ws(sig_raw),
                            start_line=node.start_point.row + 1,
                            end_line=node.end_point.row + 1,
                            exported=exported,
                            file_path=file_path,
                        )
                    )
                    if body_node is not None:
                        visit(body_node, impl_type, qualified)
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
                visit(child, impl_type, enclosing_symbol)

        visit(tree.root_node, None, None)
        return FileSymbols(
            file_path=file_path,
            language=self.language,
            definitions=definitions,
            imports=imports,
            calls=calls,
        )
