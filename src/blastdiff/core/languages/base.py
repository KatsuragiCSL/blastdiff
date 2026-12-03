"""Language detection and analyzer protocol for BlastDiff core."""

from __future__ import annotations

from collections import OrderedDict
import hashlib
from pathlib import PurePosixPath
from typing import Protocol

from blastdiff.core.models import FileSymbols

_EXT_TO_LANGUAGE: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".json": "json",
    ".jsonc": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".md": "markdown",
    ".markdown": "markdown",
    ".mdx": "markdown",
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".scss": "css",
    ".less": "css",
    ".go": "go",
    ".rs": "rust",
}


class LanguageAnalyzer(Protocol):
    """Protocol implemented by deterministic AST language analyzers."""

    language: str
    extensions: tuple[str, ...]

    def analyze_file(self, file_path: str, source: str) -> FileSymbols:
        """Extract symbols, imports, and call sites from source text."""
        ...


def detect_language(file_path: str) -> str:
    """Detect normalized language identifier from a repository-relative path."""
    norm = file_path.replace("\\", "/")
    suffix = PurePosixPath(norm).suffix.lower()
    return _EXT_TO_LANGUAGE.get(suffix, "text")


_ANALYZERS_CACHE: tuple[LanguageAnalyzer, ...] | None = None


def _get_registered_analyzers() -> tuple[LanguageAnalyzer, ...]:
    global _ANALYZERS_CACHE
    if _ANALYZERS_CACHE is None:
        from blastdiff.core.languages.go_lang import GoAnalyzer
        from blastdiff.core.languages.python_lang import PythonAnalyzer
        from blastdiff.core.languages.rust_lang import RustAnalyzer
        from blastdiff.core.languages.ts_lang import TypeScriptAnalyzer

        _ANALYZERS_CACHE = (
            PythonAnalyzer(),
            TypeScriptAnalyzer(),
            GoAnalyzer(),
            RustAnalyzer(),
        )
    return _ANALYZERS_CACHE


def get_analyzer_for_path(file_path: str) -> LanguageAnalyzer | None:
    """Return a matching LanguageAnalyzer for the file extension, or None."""
    norm = file_path.replace("\\", "/")
    suffix = PurePosixPath(norm).suffix.lower()
    if not suffix:
        return None
    for analyzer in _get_registered_analyzers():
        if suffix in analyzer.extensions:
            return analyzer
    return None


_MAX_SYMBOL_CACHE_ENTRIES = 4096
_FILE_SYMBOLS_CACHE: OrderedDict[tuple[str, str], FileSymbols] = OrderedDict()


def analyze_file_cached(file_path: str, source: str) -> FileSymbols | None:
    """Parse a file with its LanguageAnalyzer using an LRU content-hash cache."""
    analyzer = get_analyzer_for_path(file_path)
    if analyzer is None:
        return None
    norm = file_path.replace("\\", "/")
    content_hash = hashlib.sha256(source.encode("utf-8", errors="replace")).hexdigest()
    key = (norm, content_hash)
    cached = _FILE_SYMBOLS_CACHE.get(key)
    if cached is not None:
        _FILE_SYMBOLS_CACHE.move_to_end(key)
        return cached
    parsed = analyzer.analyze_file(norm, source)
    _FILE_SYMBOLS_CACHE[key] = parsed
    if len(_FILE_SYMBOLS_CACHE) > _MAX_SYMBOL_CACHE_ENTRIES:
        _FILE_SYMBOLS_CACHE.popitem(last=False)
    return parsed
