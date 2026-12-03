"""Core immutable domain schemas for BlastDiff."""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class StoryBucket(str, Enum):
    CONTRACT = "contract"
    CORE = "core"
    TESTS = "tests"
    CONFIG = "config"
    DOCS = "docs"


STORY_ORDER: dict[StoryBucket, int] = {
    StoryBucket.CONTRACT: 0,
    StoryBucket.CORE: 1,
    StoryBucket.TESTS: 2,
    StoryBucket.CONFIG: 3,
    StoryBucket.DOCS: 4,
}


class ProofStatus(str, Enum):
    PROVEN_BY_COVERAGE = "proven_by_coverage"
    REACHED_BY_TESTS = "reached_by_tests"
    UNVERIFIED = "unverified"
    NON_EXECUTABLE = "non_executable"


class HazardSeverity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"


class HazardKind(str, Enum):
    SIGNATURE_BREAK = "signature_break"
    REMOVED_SYMBOL = "removed_symbol"
    LAYER_VIOLATION = "layer_violation"
    SWALLOWED_EXCEPTION = "swallowed_exception"
    DEBUG_LEFTOVER = "debug_leftover"
    HARDCODED_SECRET = "hardcoded_secret"
    UNVERIFIED_LOGIC = "unverified_logic"


class ArchRule(BaseModel):
    name: str
    source_glob: str
    forbid_import: str
    reason: str = ""


class DiffLine(BaseModel):
    kind: Literal["add", "del", "ctx"]
    old_lineno: int | None = None
    new_lineno: int | None = None
    content: str
    coverage_hits: int | None = None


class Hunk(BaseModel):
    id: str
    file_path: str
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    header: str = ""
    symbol_name: str | None = None
    fingerprint: str
    lines: list[DiffLine] = Field(default_factory=list)
    proof_status: ProofStatus = ProofStatus.NON_EXECUTABLE
    covered_lines: int = 0
    uncovered_lines: int = 0


class SymbolDef(BaseModel):
    name: str
    qualified_name: str
    kind: Literal["function", "method", "class", "interface", "type"]
    signature: str
    start_line: int
    end_line: int
    exported: bool = True
    file_path: str = ""


class ImportRef(BaseModel):
    module: str
    names: list[str] = Field(default_factory=list)
    line: int
    file_path: str = ""


class CallSite(BaseModel):
    callee_name: str
    line: int
    enclosing_symbol: str | None = None
    file_path: str
    snippet: str = ""


class FileSymbols(BaseModel):
    file_path: str
    language: str
    definitions: list[SymbolDef] = Field(default_factory=list)
    imports: list[ImportRef] = Field(default_factory=list)
    calls: list[CallSite] = Field(default_factory=list)


class CallerImpact(BaseModel):
    file_path: str
    line: int
    enclosing_symbol: str | None = None
    snippet: str = ""
    in_diff: bool = False
    is_test: bool = False


class SymbolChange(BaseModel):
    file_path: str
    name: str
    kind: str
    change_type: Literal["signature_changed", "removed", "modified", "added"]
    old_signature: str | None = None
    new_signature: str | None = None
    start_line: int = 1
    callers: list[CallerImpact] = Field(default_factory=list)
    unmodified_caller_count: int = 0
    test_callers: list[CallerImpact] = Field(default_factory=list)


class Hazard(BaseModel):
    id: str
    kind: HazardKind
    severity: HazardSeverity
    file_path: str
    line: int
    symbol_name: str | None = None
    title: str
    evidence: str
    suggestion: str = ""


class FileReview(BaseModel):
    path: str
    old_path: str | None = None
    status: Literal["added", "modified", "deleted", "renamed"] = "modified"
    language: str = "text"
    story_bucket: StoryBucket = StoryBucket.CORE
    risk_score: int = 0
    additions: int = 0
    deletions: int = 0
    hunks: list[Hunk] = Field(default_factory=list)
    symbol_changes: list[SymbolChange] = Field(default_factory=list)
    hazards: list[Hazard] = Field(default_factory=list)
    proof_status: ProofStatus = ProofStatus.NON_EXECUTABLE
    covered_added_lines: int = 0
    uncovered_added_lines: int = 0
    reaching_tests: list[str] = Field(default_factory=list)


class BlastRadiusReport(BaseModel):
    total_symbol_changes: int = 0
    signature_breaks: int = 0
    removed_symbols: int = 0
    unmodified_callers_total: int = 0
    changes: list[SymbolChange] = Field(default_factory=list)


class ProofSummary(BaseModel):
    coverage_source: str | None = None
    added_lines_total: int = 0
    covered_added_lines: int = 0
    uncovered_added_lines: int = 0
    coverage_pct: float | None = None
    statically_reached_symbols: int = 0
    unreached_symbols: int = 0
    last_verify_command: str | None = None
    last_verify_passed: bool | None = None
    last_verify_output: str = ""


class ReviewThread(BaseModel):
    id: str
    session_id: str
    file_path: str
    line: int
    symbol_name: str | None = None
    hunk_fingerprint: str = ""
    severity: Literal["blocker", "suggestion", "question", "note"] = "blocker"
    body: str
    status: Literal["open", "resolved", "outdated"] = "open"
    round_created: int = 1
    round_resolved: int | None = None
    created_at: str
    updated_at: str


class ReviewRound(BaseModel):
    round_number: int
    created_at: str
    head_sha: str
    diff_fingerprint: str
    file_hashes: dict[str, str] = Field(default_factory=dict)
    summary: str = ""


class RoundDelta(BaseModel):
    from_round: int
    to_label: str = "current"
    changed_files: list[str] = Field(default_factory=list)
    added_files: list[str] = Field(default_factory=list)
    removed_files: list[str] = Field(default_factory=list)
    unchanged_files: list[str] = Field(default_factory=list)


class SymbolOccurrence(BaseModel):
    file_path: str
    line: int
    column: int = 1
    enclosing_symbol: str | None = None
    role: Literal["definition", "call", "read", "write", "import"]
    snippet: str = ""
    in_diff: bool = False
    is_test: bool = False
    line_in_diff: bool = False


class UpstreamDependency(BaseModel):
    name: str
    kind: Literal["call", "import", "write", "definition"]
    file_path: str
    line: int
    target_file: str | None = None
    target_line: int | None = None
    snippet: str = ""
    changed_in_diff: bool = False


class SymbolImpactReport(BaseModel):
    symbol: str
    source_file: str
    source_line: int
    inferred_kind: Literal[
        "function", "method", "class", "interface", "type", "variable", "attribute", "unknown"
    ] = "unknown"
    scope: Literal["local", "repository"] = "repository"
    enclosing_symbol: str | None = None
    definitions: list[SymbolOccurrence] = Field(default_factory=list)
    downstream_untouched: list[SymbolOccurrence] = Field(default_factory=list)
    downstream_in_diff: list[SymbolOccurrence] = Field(default_factory=list)
    downstream_tests: list[SymbolOccurrence] = Field(default_factory=list)
    upstream: list[UpstreamDependency] = Field(default_factory=list)
    upstream_changed_in_diff_count: int = 0
    analysis_ms: int = 0


class DiffAnalysis(BaseModel):
    repo_name: str
    repo_root: str
    branch: str
    base_ref: str
    target_label: str
    diff_fingerprint: str
    analysis_ms: int = 0
    files: list[FileReview] = Field(default_factory=list)
    story_counts: dict[str, int] = Field(default_factory=dict)
    hazards: list[Hazard] = Field(default_factory=list)
    blast_radius: BlastRadiusReport = Field(default_factory=BlastRadiusReport)
    proof: ProofSummary = Field(default_factory=ProofSummary)
    arch_rules_loaded: int = 0
    current_round: int = 1
    rounds: list[ReviewRound] = Field(default_factory=list)
    threads: list[ReviewThread] = Field(default_factory=list)
    delta_since_last_round: RoundDelta | None = None
