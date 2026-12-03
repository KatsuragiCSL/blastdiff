"""Orchestration engine connecting GitAdapter, pure core analyzers, and ReviewStore."""

from __future__ import annotations

import hashlib
import shlex
import subprocess
import time
from pathlib import Path
from typing import Any

from blastdiff.core.blast_radius import analyze_blast_radius
from blastdiff.core.diff_parser import (
    build_untracked_file_review,
    compute_diff_fingerprint,
    parse_unified_diff,
)
from blastdiff.core.models import (
    DiffAnalysis,
    FileReview,
    Hazard,
    StoryBucket,
    SymbolImpactReport,
)
from blastdiff.core.proof import (
    apply_proof_to_files,
    parse_coverage_xml,
    parse_lcov,
)
from blastdiff.core.story import (
    classify_story_bucket,
    compute_risk_score,
    detect_hazards,
    sort_files_by_story,
)
from blastdiff.core.symbol_impact import analyze_symbol_impact
from blastdiff.git_adapter import GitAdapter
from blastdiff.store import ReviewStore

VERIFY_TIMEOUT_SECONDS = 300


def resolve_session_base_ref(
    base_ref: str | None = None, staged: bool = False
) -> str:
    """Return the canonical session base_ref key shared by CLI, HTTP, and MCP."""
    if base_ref:
        return base_ref
    if staged:
        return "staged"
    return "HEAD"


def compute_file_hashes(files: list[FileReview]) -> dict[str, str]:
    """Compute stable per-file hashes across hunks and diff metadata."""
    hashes: dict[str, str] = {}
    for file_review in files:
        digest = hashlib.sha256()
        digest.update(file_review.path.encode("utf-8", errors="replace"))
        digest.update(b"\0")
        digest.update((file_review.old_path or "").encode("utf-8", errors="replace"))
        digest.update(b"\0")
        digest.update(file_review.status.encode("ascii"))
        digest.update(f":{file_review.additions}:{file_review.deletions}".encode("ascii"))
        for hunk in file_review.hunks:
            digest.update(b"\0")
            digest.update(hunk.fingerprint.encode("utf-8", errors="replace"))
        hashes[file_review.path] = digest.hexdigest()[:16]
    return hashes


def _parse_coverage(
    coverage_source: str | None, coverage_text: str | None
) -> dict[str, dict[int, int]] | None:
    if not coverage_source or coverage_text is None:
        return None
    stripped = coverage_text.lstrip()
    if coverage_source.lower().endswith(".xml") or stripped.startswith("<"):
        return parse_coverage_xml(coverage_text)
    return parse_lcov(coverage_text)


def analyze_repository(
    repo_path: str | Path = ".",
    base_ref: str | None = None,
    staged: bool = False,
    coverage_path: str | Path | None = None,
    record_round: bool = True,
) -> DiffAnalysis:
    """Run deterministic end-to-end review analysis on a local Git repository."""
    started = time.perf_counter()

    adapter = GitAdapter(repo_path)
    repo_info = adapter.info()
    raw_diff, target_label = adapter.get_diff(base_ref=base_ref, staged=staged)

    files = parse_unified_diff(raw_diff)

    if base_ref is None and not staged:
        seen_paths = {item.path for item in files}
        for rel_path in adapter.list_untracked_files():
            if rel_path in seen_paths:
                continue
            content = adapter.read_working_file(rel_path)
            if content is not None:
                files.append(build_untracked_file_review(rel_path, content))
                seen_paths.add(rel_path)

    effective_base_ref: str | None
    if base_ref:
        if target_label.endswith("...HEAD") and adapter.has_head():
            effective_base_ref = adapter.get_merge_base(base_ref, "HEAD") or base_ref
        else:
            effective_base_ref = base_ref
    else:
        effective_base_ref = "HEAD" if adapter.has_head() else None

    base_sources: dict[str, str] = {}
    head_sources: dict[str, str] = {}

    if effective_base_ref:
        base_paths_to_read = [
            file_review.old_path or file_review.path
            for file_review in files
            if file_review.status != "added"
        ]
        base_blobs = adapter.read_files_at_ref_batch(effective_base_ref, base_paths_to_read)
        for file_review in files:
            if file_review.status == "added":
                continue
            old_rel = file_review.old_path or file_review.path
            base_text = base_blobs.get(old_rel)
            if base_text is not None:
                base_sources[file_review.path] = base_text
                if old_rel != file_review.path:
                    base_sources[old_rel] = base_text

    if base_ref and target_label.endswith("...HEAD"):
        head_paths_to_read = [f.path for f in files if f.status != "deleted"]
        head_sources = adapter.read_files_at_ref_batch("HEAD", head_paths_to_read)
    else:
        for file_review in files:
            if file_review.status == "deleted":
                continue
            if staged:
                head_text = adapter.read_staged_file(file_review.path)
                if head_text is None:
                    head_text = adapter.read_working_file(file_review.path)
            else:
                head_text = adapter.read_working_file(file_review.path)

            if head_text is not None:
                head_sources[file_review.path] = head_text

    repo_sources = adapter.list_repo_source_files()
    for file_review in files:
        if file_review.status == "deleted":
            repo_sources.pop(file_review.path, None)
        elif file_review.path in head_sources:
            repo_sources[file_review.path] = head_sources[file_review.path]

    blast_radius, symbol_changes_by_file, reaching_tests_by_file = analyze_blast_radius(
        files=files,
        base_sources=base_sources,
        head_sources=head_sources,
        repo_sources=repo_sources,
    )

    for file_review in files:
        file_review.symbol_changes = symbol_changes_by_file.get(file_review.path, [])
        file_review.reaching_tests = reaching_tests_by_file.get(file_review.path, [])
        file_review.story_bucket = classify_story_bucket(
            file_review, file_review.symbol_changes
        )

    coverage_source, coverage_text = adapter.auto_discover_coverage(
        explicit_path=coverage_path
    )
    coverage_map = _parse_coverage(coverage_source, coverage_text)
    proof_summary = apply_proof_to_files(files, coverage_map, coverage_source)

    arch_rules = adapter.load_arch_rules()
    hazards = detect_hazards(files, head_sources, arch_rules)

    hazards_by_file: dict[str, list[Hazard]] = {}
    for hazard in hazards:
        hazards_by_file.setdefault(hazard.file_path, []).append(hazard)

    for file_review in files:
        file_review.hazards = hazards_by_file.get(file_review.path, [])
        file_review.risk_score = compute_risk_score(file_review)

    files = sort_files_by_story(files)

    story_counts = {bucket.value: 0 for bucket in StoryBucket}
    for file_review in files:
        bucket_key = file_review.story_bucket.value
        story_counts[bucket_key] = story_counts.get(bucket_key, 0) + 1

    diff_fingerprint = compute_diff_fingerprint(files)
    file_hashes = compute_file_hashes(files)

    store = ReviewStore(repo_info.git_dir)
    session_base_ref = resolve_session_base_ref(base_ref=base_ref, staged=staged)
    session_id = store.get_or_create_session(
        branch=repo_info.branch, base_ref=session_base_ref
    )

    round_summary = (
        f"{len(files)} files, {len(hazards)} hazards, "
        f"{blast_radius.signature_breaks} signature breaks"
    )
    if record_round:
        current_round_obj, _ = store.record_round_if_changed(
            session_id=session_id,
            head_sha=repo_info.head_sha,
            diff_fingerprint=diff_fingerprint,
            file_hashes=file_hashes,
            summary=round_summary,
        )
        rounds = store.list_rounds(session_id)
        current_round = current_round_obj.round_number
    else:
        rounds = store.list_rounds(session_id)
        current_round = rounds[-1].round_number if rounds else 1

    delta_since_last_round = store.compute_delta(session_id, file_hashes)

    # Preserve every tracked thread without dropping open threads whose hunk moved.
    threads = store.list_threads(session_id)

    latest_verification = store.get_latest_verification(session_id)
    if latest_verification is not None:
        proof_summary.last_verify_command = latest_verification["command"]
        proof_summary.last_verify_passed = latest_verification["passed"]
        proof_summary.last_verify_output = latest_verification["output"]

    analysis_ms = max(0, int((time.perf_counter() - started) * 1000))

    return DiffAnalysis(
        repo_name=repo_info.repo_name,
        repo_root=repo_info.repo_root,
        branch=repo_info.branch,
        base_ref=session_base_ref,
        target_label=target_label,
        diff_fingerprint=diff_fingerprint,
        analysis_ms=analysis_ms,
        files=files,
        story_counts=story_counts,
        hazards=hazards,
        blast_radius=blast_radius,
        proof=proof_summary,
        arch_rules_loaded=len(arch_rules),
        current_round=current_round,
        rounds=rounds,
        threads=threads,
        delta_since_last_round=delta_since_last_round,
    )


def run_verification(
    repo_path: str | Path,
    command: list[str],
    base_ref: str | None = None,
    staged: bool = False,
) -> dict[str, Any]:
    """Run a verification command in the repo, store the result, and re-analyze."""
    if not command:
        raise ValueError("Verification command must not be empty.")

    adapter = GitAdapter(repo_path)
    repo_info = adapter.info()
    command_str = shlex.join(command)

    try:
        proc = subprocess.run(
            command,
            cwd=str(adapter.repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=VERIFY_TIMEOUT_SECONDS,
            check=False,
        )
        exit_code = int(proc.returncode)
        passed = exit_code == 0
        output_parts = [part for part in (proc.stdout, proc.stderr) if part]
        output = "\n".join(output_parts).strip()
    except subprocess.TimeoutExpired as exc:
        exit_code = 124
        passed = False
        stdout = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        output = "\n".join(
            part
            for part in (
                stdout,
                stderr,
                f"Command timed out after {VERIFY_TIMEOUT_SECONDS}s: {command_str}",
            )
            if part
        ).strip()
    except FileNotFoundError:
        exit_code = 127
        passed = False
        output = f"Command executable not found: {command[0]}"
    except OSError as exc:
        exit_code = 1
        passed = False
        output = f"Failed to execute verification command: {exc}"

    coverage_source, _ = adapter.auto_discover_coverage()
    store = ReviewStore(repo_info.git_dir)
    session_base_ref = resolve_session_base_ref(base_ref=base_ref, staged=staged)
    session_id = store.get_or_create_session(
        branch=repo_info.branch, base_ref=session_base_ref
    )
    store.record_verification(
        session_id=session_id,
        command=command_str,
        passed=passed,
        output=output,
        coverage_source=coverage_source,
    )

    analysis = analyze_repository(
        repo_path=repo_path,
        base_ref=base_ref,
        staged=staged,
        record_round=True,
    )

    return {
        "passed": passed,
        "exit_code": exit_code,
        "command": command_str,
        "output": output,
        "analysis": analysis,
    }


def analyze_symbol_impact_in_repo(
    repo_path: str | Path,
    symbol: str,
    file_path: str,
    line: int,
    base_ref: str | None = None,
    staged: bool = False,
    cached_files: list[FileReview] | None = None,
) -> SymbolImpactReport:
    """Resolve diff-aware bidirectional impact for a symbol at (file_path, line)."""
    adapter = GitAdapter(repo_path)

    if cached_files is None:
        analysis = analyze_repository(
            repo_path=repo_path,
            base_ref=base_ref,
            staged=staged,
            record_round=False,
        )
        diff_files = analysis.files
        target_label = analysis.target_label
    else:
        diff_files = cached_files
        target_label = f"{base_ref}...HEAD" if base_ref else ("staged" if staged else "working-tree")

    head_sources: dict[str, str] = {}
    if base_ref and target_label.endswith("...HEAD"):
        head_paths = [f.path for f in diff_files if f.status != "deleted"]
        head_sources = adapter.read_files_at_ref_batch("HEAD", head_paths)
    else:
        for f in diff_files:
            if f.status == "deleted":
                continue
            content = (
                adapter.read_staged_file(f.path) if staged else adapter.read_working_file(f.path)
            )
            if content is None:
                content = adapter.read_working_file(f.path)
            if content is not None:
                head_sources[f.path] = content

    repo_sources = adapter.list_repo_source_files()
    for f in diff_files:
        if f.status == "deleted":
            repo_sources.pop(f.path, None)
        elif f.path in head_sources:
            repo_sources[f.path] = head_sources[f.path]

    return analyze_symbol_impact(
        symbol=symbol,
        source_file=file_path,
        source_line=line,
        files=diff_files,
        head_sources=head_sources,
        repo_sources=repo_sources,
    )
