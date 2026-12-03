"""Language analyzer exports for BlastDiff core."""

from blastdiff.core.languages.base import (
    LanguageAnalyzer,
    detect_language,
    get_analyzer_for_path,
)
from blastdiff.core.languages.python_lang import PythonAnalyzer
from blastdiff.core.languages.ts_lang import TypeScriptAnalyzer

__all__ = [
    "LanguageAnalyzer",
    "PythonAnalyzer",
    "TypeScriptAnalyzer",
    "detect_language",
    "get_analyzer_for_path",
]
