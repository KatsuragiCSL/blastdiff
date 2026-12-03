"""Agent Repair Prompt exporter for BlastDiff."""

from __future__ import annotations

from blastdiff.core.models import (
    DiffAnalysis,
    Hazard,
    HazardSeverity,
    ReviewThread,
)

_SEVERITY_RANK: dict[HazardSeverity, int] = {
    HazardSeverity.CRITICAL: 0,
    HazardSeverity.HIGH: 1,
    HazardSeverity.MEDIUM: 2,
}

_THREAD_SEVERITY_RANK: dict[str, int] = {
    "blocker": 0,
    "suggestion": 1,
    "question": 2,
    "note": 3,
}


def render_agent_repair_prompt(
    analysis: DiffAnalysis, include_hazards: bool = True
) -> str:
    """Render a focused Markdown repair brief for any AI coding agent."""
    lines: list[str] = [
        "# BlastDiff Repair Brief",
        "",
        f"- Repository: `{analysis.repo_name}`",
        f"- Branch: `{analysis.branch}`",
        f"- Base: `{analysis.base_ref}` (target: `{analysis.target_label}`)",
        f"- Review Round: `{analysis.current_round}`",
        "",
    ]

    file_order = {
        file_review.path: index for index, file_review in enumerate(analysis.files)
    }

    open_threads = [
        thread for thread in analysis.threads if thread.status == "open"
    ]
    lines.append("## Open Review Threads")
    lines.append("")

    if not open_threads:
        lines.append("No open review threads.")
        lines.append("")
    else:
        grouped: dict[str, list[ReviewThread]] = {}
        for thread in open_threads:
            grouped.setdefault(thread.file_path, []).append(thread)

        sorted_paths = sorted(
            grouped.keys(),
            key=lambda path: (file_order.get(path, 10_000), path),
        )
        for file_path in sorted_paths:
            lines.append(f"### `{file_path}`")
            file_threads = sorted(
                grouped[file_path],
                key=lambda item: (
                    item.line,
                    _THREAD_SEVERITY_RANK.get(item.severity, 9),
                    item.id,
                ),
            )
            for thread in file_threads:
                anchor = f"`{thread.file_path}:{thread.line}`"
                symbol_part = (
                    f" (`{thread.symbol_name}`)" if thread.symbol_name else ""
                )
                severity_tag = thread.severity.upper()
                lines.append(
                    f"- **[{severity_tag}]** {anchor}{symbol_part} "
                    f"[thread `{thread.id}`]: {thread.body}"
                )
            lines.append("")

    if include_hazards:
        priority_hazards: list[Hazard] = sorted(
            (
                hazard
                for hazard in analysis.hazards
                if hazard.severity
                in (HazardSeverity.CRITICAL, HazardSeverity.HIGH)
            ),
            key=lambda item: (
                _SEVERITY_RANK.get(item.severity, 9),
                file_order.get(item.file_path, 10_000),
                item.file_path,
                item.line,
            ),
        )

        lines.append("## Structural Hazards (Critical & High)")
        lines.append("")
        if not priority_hazards:
            lines.append("No critical or high structural hazards detected.")
            lines.append("")
        else:
            for hazard in priority_hazards:
                anchor = f"`{hazard.file_path}:{hazard.line}`"
                symbol_part = (
                    f" (`{hazard.symbol_name}`)" if hazard.symbol_name else ""
                )
                lines.append(
                    f"- **[{hazard.severity.value.upper()}]** "
                    f"{anchor}{symbol_part}: {hazard.title}"
                )
                if hazard.evidence:
                    lines.append(f"  - Evidence: {hazard.evidence}")
                if hazard.suggestion:
                    lines.append(f"  - Fix: {hazard.suggestion}")
            lines.append("")

        untouched_changes = [
            change
            for change in analysis.blast_radius.changes
            if change.unmodified_caller_count > 0
        ]
        if untouched_changes:
            lines.append("## Untouched Callers to Verify")
            lines.append("")
            for change in untouched_changes:
                lines.append(
                    f"- `{change.file_path}:{change.start_line}` "
                    f"`{change.name}` ({change.change_type}, "
                    f"{change.unmodified_caller_count} untouched caller(s)):"
                )
                untouched = [
                    caller for caller in change.callers if not caller.in_diff
                ]
                for caller in untouched[:15]:
                    enclosing = (
                        f" in `{caller.enclosing_symbol}`"
                        if caller.enclosing_symbol
                        else ""
                    )
                    lines.append(
                        f"  - `{caller.file_path}:{caller.line}`{enclosing}"
                    )
            lines.append("")

    lines.extend(
        [
            "## Instructions",
            "",
            "1. Fix only the listed open review threads and structural hazards.",
            "2. Update all affected callers for any changed or removed symbols.",
            "3. Run the relevant tests and confirm changed lines are covered and passing.",
            "4. Leave unrelated files and formatting untouched.",
        ]
    )

    return "\n".join(lines) + "\n"
