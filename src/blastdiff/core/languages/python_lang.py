"""Tree-sitter based Python AST analyzer."""

from __future__ import annotations

import re

import tree_sitter
import tree_sitter_python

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


class PythonAnalyzer:
    """Extracts Python symbol definitions, imports, and call sites via tree-sitter."""

    language: str = "python"
    extensions: tuple[str, ...] = (".py", ".pyi")

    def __init__(self) -> None:
        self._language = tree_sitter.Language(tree_sitter_python.language())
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

        def visit(
            node: tree_sitter.Node,
            class_stack: list[str],
            enclosing_symbol: str | None,
            inside_function: bool,
        ) -> None:
            ntype = node.type

            if ntype == "import_statement":
                line = node.start_point.row + 1
                for child in node.children:
                    if child.type == "dotted_name":
                        mod = _node_text(child, source_bytes).strip()
                        if mod:
                            imports.append(
                                ImportRef(module=mod, names=[], line=line, file_path=file_path)
                            )
                    elif child.type == "aliased_import":
                        name_node = child.child_by_field_name("name")
                        alias_node = child.child_by_field_name("alias")
                        mod = _node_text(name_node, source_bytes).strip()
                        alias = _node_text(alias_node, source_bytes).strip()
                        if mod:
                            imports.append(
                                ImportRef(
                                    module=mod,
                                    names=[alias] if alias else [],
                                    line=line,
                                    file_path=file_path,
                                )
                            )
                return

            if ntype == "import_from_statement":
                line = node.start_point.row + 1
                mod_node = node.child_by_field_name("module_name")
                module_name = _node_text(mod_node, source_bytes).strip()
                imported_names: list[str] = []
                seen_import_kw = False
                for child in node.children:
                    if child.type == "import":
                        seen_import_kw = True
                        continue
                    if not seen_import_kw:
                        continue
                    if child.type == "dotted_name":
                        name_txt = _node_text(child, source_bytes).strip()
                        if name_txt:
                            imported_names.append(name_txt)
                    elif child.type == "aliased_import":
                        orig_node = child.child_by_field_name("name")
                        orig_txt = _node_text(orig_node, source_bytes).strip()
                        if orig_txt:
                            imported_names.append(orig_txt)
                    elif child.type == "wildcard_import":
                        imported_names.append("*")
                if module_name or imported_names:
                    imports.append(
                        ImportRef(
                            module=module_name,
                            names=imported_names,
                            line=line,
                            file_path=file_path,
                        )
                    )
                return

            if ntype == "class_definition":
                name_node = node.child_by_field_name("name")
                name = _node_text(name_node, source_bytes).strip()
                if name:
                    qualified = ".".join([*class_stack, name]) if class_stack else name
                    super_node = node.child_by_field_name("superclasses")
                    super_txt = _node_text(super_node, source_bytes).strip()
                    sig = _collapse_ws(f"class {name}{super_txt}" if super_txt else f"class {name}")
                    definitions.append(
                        SymbolDef(
                            name=name,
                            qualified_name=qualified,
                            kind="class",
                            signature=sig,
                            start_line=node.start_point.row + 1,
                            end_line=node.end_point.row + 1,
                            exported=(not inside_function) and (not name.startswith("_")),
                            file_path=file_path,
                        )
                    )
                    body = node.child_by_field_name("body")
                    if body is not None:
                        next_classes = [*class_stack, name]
                        for child in body.children:
                            visit(child, next_classes, qualified, inside_function)
                    return

            if ntype == "function_definition":
                name_node = node.child_by_field_name("name")
                name = _node_text(name_node, source_bytes).strip()
                if name:
                    is_method = bool(class_stack) and not inside_function
                    kind = "method" if is_method else "function"
                    if is_method:
                        qualified = f"{'.'.join(class_stack)}.{name}"
                    elif enclosing_symbol and inside_function:
                        qualified = f"{enclosing_symbol}.{name}"
                    else:
                        qualified = name

                    is_async = any(c.type == "async" for c in node.children)
                    prefix = "async def " if is_async else "def "
                    params_node = node.child_by_field_name("parameters")
                    params_txt = _node_text(params_node, source_bytes).strip() or "()"
                    ret_node = node.child_by_field_name("return_type")
                    ret_txt = _node_text(ret_node, source_bytes).strip()
                    raw_sig = f"{prefix}{name}{params_txt}"
                    if ret_txt:
                        raw_sig = f"{raw_sig} -> {ret_txt}"
                    sig = _collapse_ws(raw_sig)

                    exported = (not inside_function) and (not name.startswith("_"))
                    definitions.append(
                        SymbolDef(
                            name=name,
                            qualified_name=qualified,
                            kind=kind,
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
                            visit(child, class_stack, qualified, True)
                    return

            if ntype == "call":
                func_node = node.child_by_field_name("function")
                callee_name = ""
                if func_node is not None:
                    if func_node.type == "identifier":
                        callee_name = _node_text(func_node, source_bytes).strip()
                    elif func_node.type == "attribute":
                        attr_node = func_node.child_by_field_name("attribute")
                        callee_name = _node_text(attr_node, source_bytes).strip()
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
                visit(child, class_stack, enclosing_symbol, inside_function)

        visit(tree.root_node, [], None, False)

        return FileSymbols(
            file_path=file_path,
            language=self.language,
            definitions=definitions,
            imports=imports,
            calls=calls,
        )
