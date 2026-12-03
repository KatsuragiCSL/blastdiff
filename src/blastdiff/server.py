"""Local FastAPI server for the BlastDiff Web Review Workbench."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from blastdiff import __version__
from blastdiff.core.languages.base import detect_language
from blastdiff.core.models import DiffAnalysis, ReviewThread, RoundDelta, SymbolImpactReport
from blastdiff.engine import analyze_repository, analyze_symbol_impact_in_repo
from blastdiff.export import render_agent_repair_prompt
from blastdiff.git_adapter import GitAdapter, GitError
from blastdiff.store import ReviewStore

WEB_DIR = Path(__file__).resolve().parent / "web"


class CreateThreadRequest(BaseModel):
    """Payload for creating a persisted inline review thread."""

    file_path: str = Field(min_length=1)
    line: int = Field(ge=1)
    body: str = Field(min_length=1)
    severity: Literal["blocker", "suggestion", "question", "note"] = "blocker"
    symbol_name: str | None = None
    hunk_fingerprint: str = ""
    base_ref: str | None = None
    round_created: int | None = Field(default=None, ge=1)


class UpdateThreadRequest(BaseModel):
    """Payload for updating a review thread's status."""

    status: Literal["open", "resolved", "outdated"]
    round_resolved: int | None = Field(default=None, ge=1)


class ExportResponse(BaseModel):
    """Rendered Markdown payload for the Agent Repair Prompt."""

    markdown: str


class FileContextLine(BaseModel):
    """Single numbered line returned for caller context preview."""

    lineno: int
    content: str


class FileContextResponse(BaseModel):
    """Surrounding source lines around a caller or test location."""

    file_path: str
    abs_path: str
    target_line: int
    start_line: int
    end_line: int
    total_lines: int
    language: str
    lines: list[FileContextLine] = Field(default_factory=list)


def _extract_session_id(session_obj: Any) -> str:
    """Normalize session return values from ReviewStore.get_or_create_session."""
    if isinstance(session_obj, str):
        return session_obj
    if isinstance(session_obj, dict) and "id" in session_obj:
        return str(session_obj["id"])
    session_id = getattr(session_obj, "id", None)
    if session_id is not None:
        return str(session_id)
    return str(session_obj)


def _derive_current_file_hashes(analysis: DiffAnalysis) -> dict[str, str]:
    """Return canonical file hashes matching the active DiffAnalysis state.

    Prefers the recorded ReviewRound whose diff_fingerprint matches the
    current analysis so hashes align identically with ReviewStore snapshots.
    """
    for review_round in reversed(analysis.rounds):
        if review_round.diff_fingerprint == analysis.diff_fingerprint and review_round.file_hashes:
            return dict(review_round.file_hashes)

    hashes: dict[str, str] = {}
    for file_review in analysis.files:
        raw = "|".join(hunk.fingerprint for hunk in file_review.hunks)
        if not raw:
            raw = f"{file_review.status}:{file_review.additions}:{file_review.deletions}"
        hashes[file_review.path] = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return hashes


def create_app(
    repo_path: str | Path = ".",
    base_ref: str | None = None,
    staged: bool = False,
    coverage_path: str | Path | None = None,
) -> FastAPI:
    """Create and configure the local BlastDiff FastAPI application."""
    resolved_repo = Path(repo_path).resolve()
    resolved_coverage = Path(coverage_path).resolve() if coverage_path is not None else None

    runtime_context: dict[str, Any] = {
        "resolved_base_ref": base_ref,
        "staged": staged,
        "current_round": 1,
        "last_files": None,
    }

    app = FastAPI(
        title="BlastDiff",
        version=__version__,
        description="Local-first AI diff review and blast-radius workbench.",
    )

    if WEB_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

    def _effective_options(
        req_base_ref: str | None = None,
        req_staged: bool | None = None,
    ) -> tuple[str | None, bool]:
        effective_base = req_base_ref if req_base_ref not in (None, "") else base_ref
        effective_staged = staged if req_staged is None else req_staged
        return effective_base, effective_staged

    def _open_store_and_session(
        req_base_ref: str | None = None,
    ) -> tuple[ReviewStore, str, int]:
        try:
            git_info = GitAdapter(resolved_repo).info()
        except GitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        active_base = req_base_ref or runtime_context["resolved_base_ref"]
        active_round = int(runtime_context["current_round"])

        if active_base is None:
            try:
                snapshot = analyze_repository(
                    resolved_repo,
                    base_ref=base_ref,
                    staged=staged,
                    coverage_path=resolved_coverage,
                    record_round=False,
                )
            except GitError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            active_base = snapshot.base_ref
            active_round = snapshot.current_round
            runtime_context["resolved_base_ref"] = active_base
            runtime_context["current_round"] = active_round

        store = ReviewStore(git_info.git_dir)
        session = store.get_or_create_session(git_info.branch, active_base)
        return store, _extract_session_id(session), active_round

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        index_path = WEB_DIR / "index.html"
        if not index_path.exists():
            raise HTTPException(status_code=404, detail="Web workbench assets not found.")
        return FileResponse(index_path, media_type="text/html; charset=utf-8")

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/api/refs")
    def list_refs() -> dict[str, Any]:
        try:
            adapter = GitAdapter(resolved_repo)
            git_info = adapter.info()
            refs = adapter.list_recent_refs(limit=8)
        except GitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "current_branch": git_info.branch,
            "default_base_ref": base_ref or "",
            "branches": refs["branches"],
            "recent_commits": refs["recent_commits"],
        }

    @app.get("/api/analysis", response_model=DiffAnalysis)
    def get_analysis(
        base_ref_param: str | None = Query(default=None, alias="base_ref"),
        staged_param: bool | None = Query(default=None, alias="staged"),
        record_round: bool = Query(default=True),
    ) -> DiffAnalysis:
        effective_base, effective_staged = _effective_options(base_ref_param, staged_param)
        try:
            analysis = analyze_repository(
                resolved_repo,
                base_ref=effective_base,
                staged=effective_staged,
                coverage_path=resolved_coverage,
                record_round=record_round,
            )
        except GitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        runtime_context["resolved_base_ref"] = analysis.base_ref
        runtime_context["staged"] = effective_staged
        runtime_context["current_round"] = analysis.current_round
        runtime_context["last_files"] = analysis.files
        return analysis

    @app.post("/api/threads", response_model=ReviewThread, status_code=201)
    def create_thread(payload: CreateThreadRequest) -> ReviewThread:
        body = payload.body.strip()
        if not body:
            raise HTTPException(status_code=422, detail="Review comment body cannot be empty.")

        store, session_id, active_round = _open_store_and_session(payload.base_ref)
        round_created = payload.round_created if payload.round_created is not None else active_round
        thread = store.add_thread(
            session_id=session_id,
            file_path=payload.file_path,
            line=payload.line,
            body=body,
            severity=payload.severity,
            symbol_name=payload.symbol_name,
            hunk_fingerprint=payload.hunk_fingerprint,
            round_created=round_created,
        )
        return thread

    @app.patch("/api/threads/{thread_id}")
    def patch_thread(thread_id: str, payload: UpdateThreadRequest) -> Any:
        try:
            git_info = GitAdapter(resolved_repo).info()
        except GitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        store = ReviewStore(git_info.git_dir)
        round_resolved = payload.round_resolved
        if payload.status == "resolved" and round_resolved is None:
            round_resolved = int(runtime_context["current_round"])

        try:
            updated = store.update_thread_status(
                thread_id=thread_id,
                status=payload.status,
                round_resolved=round_resolved,
            )
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        if updated is None or updated is False:
            raise HTTPException(status_code=404, detail=f"Review thread '{thread_id}' not found.")
        if isinstance(updated, ReviewThread):
            return updated
        return {"id": thread_id, "status": payload.status, "round_resolved": round_resolved}

    @app.delete("/api/threads/{thread_id}")
    def remove_thread(thread_id: str) -> dict[str, Any]:
        try:
            git_info = GitAdapter(resolved_repo).info()
        except GitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        store = ReviewStore(git_info.git_dir)
        deleted = store.delete_thread(thread_id)
        if deleted is False:
            raise HTTPException(status_code=404, detail=f"Review thread '{thread_id}' not found.")
        return {"deleted": True, "id": thread_id}

    @app.get("/api/export", response_model=ExportResponse)
    def export_repair_prompt(
        include_hazards: bool = Query(default=True),
        base_ref_param: str | None = Query(default=None, alias="base_ref"),
        staged_param: bool | None = Query(default=None, alias="staged"),
    ) -> ExportResponse:
        effective_base, effective_staged = _effective_options(base_ref_param, staged_param)
        try:
            analysis = analyze_repository(
                resolved_repo,
                base_ref=effective_base,
                staged=effective_staged,
                coverage_path=resolved_coverage,
                record_round=False,
            )
        except GitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        markdown = render_agent_repair_prompt(analysis, include_hazards=include_hazards)
        return ExportResponse(markdown=markdown)

    @app.get("/api/rounds/{round_number}/delta", response_model=RoundDelta)
    def get_round_delta(
        round_number: int,
        base_ref_param: str | None = Query(default=None, alias="base_ref"),
        staged_param: bool | None = Query(default=None, alias="staged"),
    ) -> RoundDelta:
        if round_number < 1:
            raise HTTPException(status_code=400, detail="Round number must be >= 1.")

        effective_base, effective_staged = _effective_options(base_ref_param, staged_param)
        try:
            git_info = GitAdapter(resolved_repo).info()
            analysis = analyze_repository(
                resolved_repo,
                base_ref=effective_base,
                staged=effective_staged,
                coverage_path=resolved_coverage,
                record_round=False,
            )
        except GitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if not any(r.round_number == round_number for r in analysis.rounds):
            raise HTTPException(
                status_code=404,
                detail=f"Review round {round_number} not found for this branch session.",
            )

        store = ReviewStore(git_info.git_dir)
        session_id = _extract_session_id(
            store.get_or_create_session(git_info.branch, analysis.base_ref)
        )
        current_hashes = _derive_current_file_hashes(analysis)
        delta = store.compute_delta(
            session_id=session_id,
            current_file_hashes=current_hashes,
            from_round=round_number,
        )
        if delta is None:
            raise HTTPException(
                status_code=404,
                detail=f"Could not compute delta from round {round_number}.",
            )
        return delta

    @app.get("/api/file-context", response_model=FileContextResponse)
    def get_file_context(
        path: str = Query(..., min_length=1),
        line: int = Query(default=1, ge=1),
        radius: int = Query(default=18, ge=1, le=100),
    ) -> FileContextResponse:
        if "\x00" in path:
            raise HTTPException(status_code=400, detail="Invalid file path.")

        try:
            git_info = GitAdapter(resolved_repo).info()
        except GitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        repo_root = Path(git_info.repo_root).resolve()
        normalized_rel = path.replace("\\", "/")
        while normalized_rel.startswith("./"):
            normalized_rel = normalized_rel[2:]
        if (
            normalized_rel.startswith("/")
            or Path(normalized_rel).is_absolute()
            or ".." in normalized_rel.split("/")
            or normalized_rel == ".git"
            or normalized_rel.startswith(".git/")
        ):
            raise HTTPException(status_code=400, detail="Access outside working tree is forbidden.")

        target = (repo_root / normalized_rel).resolve()
        if not target.is_relative_to(repo_root):
            raise HTTPException(status_code=400, detail="Path traversal outside repository root is forbidden.")
        rel_parts = target.relative_to(repo_root).parts
        if ".git" in rel_parts:
            raise HTTPException(status_code=400, detail="Reading .git internals is forbidden.")
        if not target.exists() or not target.is_file():
            raise HTTPException(status_code=404, detail=f"File '{normalized_rel}' not found.")
        if target.stat().st_size > 1_000_000:
            raise HTTPException(status_code=400, detail="File exceeds 1MB preview limit.")

        raw_bytes = target.read_bytes()
        if b"\x00" in raw_bytes[:8192]:
            raise HTTPException(status_code=400, detail="Binary files cannot be previewed.")

        all_lines = raw_bytes.decode("utf-8", errors="replace").splitlines()
        total_lines = len(all_lines)
        clamped_target = min(max(1, line), max(1, total_lines))
        start_line = max(1, clamped_target - radius)
        end_line = min(total_lines, clamped_target + radius)

        context_lines = [
            FileContextLine(lineno=idx, content=all_lines[idx - 1])
            for idx in range(start_line, end_line + 1)
        ]
        canonical_rel = target.relative_to(repo_root).as_posix()
        return FileContextResponse(
            file_path=canonical_rel,
            abs_path=target.as_posix(),
            target_line=clamped_target,
            start_line=start_line,
            end_line=end_line,
            total_lines=total_lines,
            language=detect_language(canonical_rel),
            lines=context_lines,
        )

    @app.get("/api/symbol-impact", response_model=SymbolImpactReport)
    def get_symbol_impact(
        path: str = Query(..., min_length=1),
        line: int = Query(default=1, ge=1),
        symbol: str = Query(..., min_length=1, max_length=128),
        base_ref_param: str | None = Query(default=None, alias="base_ref"),
        staged_param: bool | None = Query(default=None, alias="staged"),
    ) -> SymbolImpactReport:
        clean_sym = symbol.strip()
        if not clean_sym:
            raise HTTPException(status_code=400, detail="Symbol name cannot be empty.")

        effective_base, effective_staged = _effective_options(base_ref_param, staged_param)
        cached_files = (
            runtime_context["last_files"]
            if base_ref_param in (None, "") and staged_param is None
            else None
        )
        try:
            return analyze_symbol_impact_in_repo(
                repo_path=resolved_repo,
                symbol=clean_sym,
                file_path=path,
                line=line,
                base_ref=effective_base,
                staged=effective_staged,
                cached_files=cached_files,
            )
        except GitError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return app
