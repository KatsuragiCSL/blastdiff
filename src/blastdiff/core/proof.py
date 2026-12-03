"""Coverage parser (Cobertura XML and LCOV) and deterministic proof mapper."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from blastdiff.core.blast_radius import is_test_path
from blastdiff.core.models import (
    FileReview,
    ProofStatus,
    ProofSummary,
    StoryBucket,
)

_NON_EXECUTABLE_LANGUAGES: frozenset[str] = frozenset(
    {"markdown", "json", "yaml", "toml", "text", "html", "css"}
)


def _normalize_path(path: str) -> str:
    norm = path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def parse_coverage_xml(xml_text: str) -> dict[str, dict[int, int]]:
    """Parse Cobertura coverage.xml into {normalized_file_path: {lineno: hits}}."""
    if not xml_text or not xml_text.strip():
        return {}
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return {}

    coverage_map: dict[str, dict[int, int]] = {}
    for cls in root.iter("class"):
        filename = cls.attrib.get("filename", "").strip()
        if not filename:
            continue
        norm_file = _normalize_path(filename)
        file_hits = coverage_map.setdefault(norm_file, {})

        lines_elem = cls.find("lines")
        line_nodes = lines_elem.findall("line") if lines_elem is not None else cls.findall(".//line")
        for line_node in line_nodes:
            num_raw = line_node.attrib.get("number")
            hits_raw = line_node.attrib.get("hits", "0")
            if num_raw is None:
                continue
            try:
                lineno = int(num_raw)
                hits = int(hits_raw)
            except ValueError:
                continue
            prev = file_hits.get(lineno)
            file_hits[lineno] = hits if prev is None else max(prev, hits)

    return coverage_map


def parse_lcov(lcov_text: str) -> dict[str, dict[int, int]]:
    """Parse LCOV tracefile (`SF:` and `DA:line,hits`) into {normalized_path: {lineno: hits}}."""
    if not lcov_text or not lcov_text.strip():
        return {}

    coverage_map: dict[str, dict[int, int]] = {}
    current_file: str | None = None

    for raw_line in lcov_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("SF:"):
            path = _normalize_path(line[3:].strip())
            current_file = path or None
            if current_file is not None:
                coverage_map.setdefault(current_file, {})
        elif line.startswith("DA:") and current_file is not None:
            parts = line[3:].split(",")
            if len(parts) < 2:
                continue
            try:
                lineno = int(parts[0].strip())
                hits = int(parts[1].strip())
            except ValueError:
                continue
            file_hits = coverage_map[current_file]
            prev = file_hits.get(lineno)
            file_hits[lineno] = hits if prev is None else max(prev, hits)
        elif line == "end_of_record":
            current_file = None

    return coverage_map


def _match_coverage_for_file(
    file_path: str,
    coverage_map: dict[str, dict[int, int]],
) -> dict[int, int] | None:
    """Match a repo-relative path against coverage keys (exact or longest normalized suffix)."""
    if not coverage_map:
        return None

    norm_target = _normalize_path(file_path)
    if norm_target in coverage_map:
        return coverage_map[norm_target]

    best_match: dict[int, int] | None = None
    best_len = -1

    for raw_key, hits in coverage_map.items():
        norm_key = _normalize_path(raw_key)
        if norm_key == norm_target:
            return hits
        if norm_key.endswith("/" + norm_target):
            if len(norm_target) > best_len:
                best_match = hits
                best_len = len(norm_target)
        elif norm_target.endswith("/" + norm_key):
            if len(norm_key) > best_len:
                best_match = hits
                best_len = len(norm_key)

    return best_match


def _is_non_executable(file_review: FileReview) -> bool:
    if file_review.status == "deleted":
        return True
    if file_review.story_bucket in (StoryBucket.DOCS, StoryBucket.CONFIG):
        return True
    if file_review.language in _NON_EXECUTABLE_LANGUAGES:
        return True
    if file_review.additions == 0:
        return True
    return False


def apply_proof_to_files(
    files: list[FileReview],
    coverage_map: dict[str, dict[int, int]] | None,
    coverage_source: str | None,
) -> ProofSummary:
    """Map coverage data and static test reachability onto FileReview and Hunk models."""
    total_covered = 0
    total_uncovered = 0
    unmeasured_executable_added = 0

    for file_review in files:
        if _is_non_executable(file_review):
            file_review.proof_status = ProofStatus.NON_EXECUTABLE
            file_review.covered_added_lines = 0
            file_review.uncovered_added_lines = 0
            for hunk in file_review.hunks:
                hunk.proof_status = ProofStatus.NON_EXECUTABLE
                hunk.covered_lines = 0
                hunk.uncovered_lines = 0
            continue

        line_hits = (
            _match_coverage_for_file(file_review.path, coverage_map)
            if coverage_map
            else None
        )

        file_covered = 0
        file_uncovered = 0

        for hunk in file_review.hunks:
            hunk_covered = 0
            hunk_uncovered = 0
            hunk_added_count = 0

            for dl in hunk.lines:
                if dl.kind != "add" or dl.new_lineno is None:
                    continue
                hunk_added_count += 1
                if line_hits is not None and dl.new_lineno in line_hits:
                    hits = line_hits[dl.new_lineno]
                    dl.coverage_hits = hits
                    if hits > 0:
                        hunk_covered += 1
                    else:
                        hunk_uncovered += 1

            hunk.covered_lines = hunk_covered
            hunk.uncovered_lines = hunk_uncovered
            file_covered += hunk_covered
            file_uncovered += hunk_uncovered

            if hunk_added_count == 0:
                hunk.proof_status = ProofStatus.NON_EXECUTABLE
            elif line_hits is not None:
                if hunk_uncovered > 0:
                    hunk.proof_status = ProofStatus.UNVERIFIED
                elif hunk_covered > 0:
                    hunk.proof_status = ProofStatus.PROVEN_BY_COVERAGE
                elif file_review.reaching_tests:
                    hunk.proof_status = ProofStatus.REACHED_BY_TESTS
                else:
                    hunk.proof_status = ProofStatus.NON_EXECUTABLE
            elif file_review.reaching_tests:
                hunk.proof_status = ProofStatus.REACHED_BY_TESTS
            else:
                hunk.proof_status = ProofStatus.UNVERIFIED

        file_review.covered_added_lines = file_covered
        file_review.uncovered_added_lines = file_uncovered

        if line_hits is not None:
            if file_uncovered > 0:
                file_review.proof_status = ProofStatus.UNVERIFIED
            elif file_covered > 0:
                file_review.proof_status = ProofStatus.PROVEN_BY_COVERAGE
            elif file_review.reaching_tests:
                file_review.proof_status = ProofStatus.REACHED_BY_TESTS
            else:
                file_review.proof_status = ProofStatus.NON_EXECUTABLE
        elif file_review.reaching_tests:
            file_review.proof_status = ProofStatus.REACHED_BY_TESTS
        else:
            file_review.proof_status = ProofStatus.UNVERIFIED

        total_covered += file_covered
        total_uncovered += file_uncovered
        if line_hits is None:
            unmeasured_executable_added += file_review.additions

    measured_total = total_covered + total_uncovered
    if measured_total > 0:
        added_lines_total = measured_total
        coverage_pct: float | None = round((total_covered / measured_total) * 100.0, 1)
    else:
        added_lines_total = unmeasured_executable_added
        coverage_pct = None

    statically_reached = 0
    unreached = 0
    for file_review in files:
        if is_test_path(file_review.path):
            continue
        for sc in file_review.symbol_changes:
            if sc.test_callers:
                statically_reached += 1
            else:
                unreached += 1

    return ProofSummary(
        coverage_source=coverage_source,
        added_lines_total=added_lines_total,
        covered_added_lines=total_covered,
        uncovered_added_lines=total_uncovered,
        coverage_pct=coverage_pct,
        statically_reached_symbols=statically_reached,
        unreached_symbols=unreached,
    )
