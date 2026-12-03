"""Unified Git diff parser and fingerprint helpers."""

from __future__ import annotations

import hashlib
import json
import re

from blastdiff.core.languages.base import detect_language
from blastdiff.core.models import DiffLine, FileReview, Hunk

_HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")

_C_ESCAPES: dict[str, int] = {
    "a": 0x07,
    "b": 0x08,
    "f": 0x0C,
    "n": 0x0A,
    "r": 0x0D,
    "t": 0x09,
    "v": 0x0B,
    "\\": ord("\\"),
    '"': ord('"'),
}


def _unquote_git_path(raw: str) -> str:
    """Decode Git C-quoted UTF-8 paths (including octal escapes) to normalized POSIX paths."""
    text = raw.strip()
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        inner = text[1:-1]
        buf = bytearray()
        i = 0
        n = len(inner)
        while i < n:
            ch = inner[i]
            if ch == "\\" and i + 1 < n:
                nxt = inner[i + 1]
                if "0" <= nxt <= "7":
                    oct_digits = inner[i + 1 : i + 4]
                    valid_oct = ""
                    for d in oct_digits:
                        if "0" <= d <= "7":
                            valid_oct += d
                        else:
                            break
                    buf.append(int(valid_oct, 8) & 0xFF)
                    i += 1 + len(valid_oct)
                    continue
                if nxt in _C_ESCAPES:
                    buf.append(_C_ESCAPES[nxt])
                    i += 2
                    continue
                buf.extend(nxt.encode("utf-8", errors="replace"))
                i += 2
                continue
            buf.extend(ch.encode("utf-8", errors="replace"))
            i += 1
        text = buf.decode("utf-8", errors="replace")
    return text.replace("\\", "/")


def _strip_diff_prefix(path: str, prefix: str) -> str:
    if path.startswith(prefix):
        return path[len(prefix) :]
    return path


def _parse_diff_git_header(line: str) -> tuple[str, str]:
    """Extract (old_path, new_path) from a `diff --git ...` header line."""
    rest = line[len("diff --git ") :].strip()
    if not rest:
        return "", ""

    # Parse quoted tokens if present
    if rest.startswith('"'):
        i = 1
        n = len(rest)
        while i < n:
            if rest[i] == "\\" and i + 1 < n:
                i += 2
                continue
            if rest[i] == '"':
                i += 1
                break
            i += 1
        left = _unquote_git_path(rest[:i])
        right = _unquote_git_path(rest[i:].strip())
        return _strip_diff_prefix(left, "a/"), _strip_diff_prefix(right, "b/")

    # Check if right side is quoted: `a/foo "b/bar"`
    quoted_b = rest.find(' "b/')
    if quoted_b != -1:
        left = _unquote_git_path(rest[:quoted_b])
        right = _unquote_git_path(rest[quoted_b + 1 :])
        return _strip_diff_prefix(left, "a/"), _strip_diff_prefix(right, "b/")

    # Unquoted `a/... b/...`
    marker = " b/"
    idx = rest.find(marker)
    if idx != -1:
        # Prefer a split where old_path == new_path when paths contain spaces
        start = 0
        best_idx = idx
        while True:
            pos = rest.find(marker, start)
            if pos == -1:
                break
            cand_a = _strip_diff_prefix(rest[:pos], "a/")
            cand_b = _strip_diff_prefix(rest[pos + 1 :], "b/")
            if cand_a == cand_b:
                best_idx = pos
                break
            start = pos + 1
        left = _unquote_git_path(rest[:best_idx])
        right = _unquote_git_path(rest[best_idx + 1 :])
        return _strip_diff_prefix(left, "a/"), _strip_diff_prefix(right, "b/")

    parts = rest.split(" ", 1)
    if len(parts) == 2:
        return (
            _strip_diff_prefix(_unquote_git_path(parts[0]), "a/"),
            _strip_diff_prefix(_unquote_git_path(parts[1]), "b/"),
        )
    p = _strip_diff_prefix(_unquote_git_path(rest), "a/")
    return p, p


def _compute_hunk_fingerprint(lines: list[DiffLine]) -> str:
    """Compute stable 12-char SHA-256 fingerprint over normalized +/- lines."""
    normalized: list[str] = []
    for dl in lines:
        if dl.kind == "add":
            normalized.append("+" + " ".join(dl.content.split()))
        elif dl.kind == "del":
            normalized.append("-" + " ".join(dl.content.split()))
    payload = "\n".join(normalized).encode("utf-8", errors="replace")
    return hashlib.sha256(payload).hexdigest()[:12]


def parse_unified_diff(raw_diff: str) -> list[FileReview]:
    """Parse `git diff --unified=3 --no-color` output into FileReview models."""
    if not raw_diff or not raw_diff.strip():
        return []

    text = raw_diff.replace("\r\n", "\n").replace("\r", "\n")
    raw_lines = text.split("\n")

    reviews: list[FileReview] = []
    i = 0
    total_lines = len(raw_lines)

    while i < total_lines:
        line = raw_lines[i]
        if not line.startswith("diff --git "):
            i += 1
            continue

        header_old, header_new = _parse_diff_git_header(line)
        old_path: str | None = header_old or None
        new_path: str = header_new or header_old
        status: str = "modified"
        is_binary = False
        hunks: list[Hunk] = []
        additions = 0
        deletions = 0

        i += 1
        # Parse extended file headers before first hunk or next diff
        while i < total_lines and not raw_lines[i].startswith("diff --git "):
            cur = raw_lines[i]
            if cur.startswith("@@ "):
                break
            if cur.startswith("new file mode "):
                status = "added"
            elif cur.startswith("deleted file mode "):
                status = "deleted"
            elif cur.startswith("rename from "):
                status = "renamed"
                old_path = _unquote_git_path(cur[len("rename from ") :])
            elif cur.startswith("rename to "):
                status = "renamed"
                new_path = _unquote_git_path(cur[len("rename to ") :])
            elif cur.startswith("--- "):
                raw_old = cur[4:].split("\t", 1)[0].strip()
                if raw_old == "/dev/null":
                    status = "added"
                    old_path = None
                else:
                    old_path = _strip_diff_prefix(_unquote_git_path(raw_old), "a/")
            elif cur.startswith("+++ "):
                raw_new = cur[4:].split("\t", 1)[0].strip()
                if raw_new == "/dev/null":
                    status = "deleted"
                else:
                    new_path = _strip_diff_prefix(_unquote_git_path(raw_new), "b/")
            elif cur.startswith("Binary files ") or cur.startswith("GIT binary patch"):
                is_binary = True
            i += 1

        if status == "deleted" and old_path:
            file_path = old_path
        else:
            file_path = new_path or old_path or ""

        # Parse hunks for non-binary files
        if not is_binary:
            while i < total_lines and not raw_lines[i].startswith("diff --git "):
                cur = raw_lines[i]
                match = _HUNK_HEADER_RE.match(cur)
                if not match:
                    i += 1
                    continue

                old_start = int(match.group(1))
                old_count = int(match.group(2)) if match.group(2) is not None else 1
                new_start = int(match.group(3))
                new_count = int(match.group(4)) if match.group(4) is not None else 1
                header_ctx = match.group(5).strip()

                old_cur = old_start
                new_cur = new_start
                diff_lines: list[DiffLine] = []
                i += 1

                while i < total_lines:
                    hline = raw_lines[i]
                    if hline.startswith("diff --git ") or _HUNK_HEADER_RE.match(hline):
                        break
                    if hline.startswith("\\ No newline at end of file"):
                        i += 1
                        continue
                    if hline.startswith("+"):
                        diff_lines.append(
                            DiffLine(
                                kind="add",
                                old_lineno=None,
                                new_lineno=new_cur,
                                content=hline[1:],
                            )
                        )
                        new_cur += 1
                        additions += 1
                    elif hline.startswith("-"):
                        diff_lines.append(
                            DiffLine(
                                kind="del",
                                old_lineno=old_cur,
                                new_lineno=None,
                                content=hline[1:],
                            )
                        )
                        old_cur += 1
                        deletions += 1
                    elif hline.startswith(" "):
                        diff_lines.append(
                            DiffLine(
                                kind="ctx",
                                old_lineno=old_cur,
                                new_lineno=new_cur,
                                content=hline[1:],
                            )
                        )
                        old_cur += 1
                        new_cur += 1
                    elif hline == "":
                        # Trailing empty line at EOF of raw_diff should not become a fake context line
                        if i == total_lines - 1:
                            i += 1
                            break
                        if old_cur < old_start + old_count and new_cur < new_start + new_count:
                            diff_lines.append(
                                DiffLine(
                                    kind="ctx",
                                    old_lineno=old_cur,
                                    new_lineno=new_cur,
                                    content="",
                                )
                            )
                            old_cur += 1
                            new_cur += 1
                    i += 1

                hunk_idx = len(hunks)
                hunks.append(
                    Hunk(
                        id=f"{file_path}:{hunk_idx}",
                        file_path=file_path,
                        old_start=old_start,
                        old_count=old_count,
                        new_start=new_start,
                        new_count=new_count,
                        header=header_ctx,
                        fingerprint=_compute_hunk_fingerprint(diff_lines),
                        lines=diff_lines,
                    )
                )
        else:
            # Skip remaining lines of binary section
            while i < total_lines and not raw_lines[i].startswith("diff --git "):
                i += 1

        if status != "renamed" and old_path == file_path:
            recorded_old = None
        else:
            recorded_old = old_path if status == "renamed" else None

        reviews.append(
            FileReview(
                path=file_path,
                old_path=recorded_old,
                status=status,  # type: ignore[arg-type]
                language=detect_language(file_path),
                additions=additions,
                deletions=deletions,
                hunks=hunks,
            )
        )

    return reviews


def build_untracked_file_review(rel_path: str, content: str) -> FileReview:
    """Convert a newly created untracked text file into a single-hunk FileReview."""
    norm_path = rel_path.replace("\\", "/").lstrip("./")
    normalized_content = content.replace("\r\n", "\n").replace("\r", "\n")
    raw_lines = normalized_content.splitlines()

    diff_lines = [
        DiffLine(kind="add", old_lineno=None, new_lineno=idx, content=line)
        for idx, line in enumerate(raw_lines, start=1)
    ]

    hunks: list[Hunk] = []
    if diff_lines:
        hunks.append(
            Hunk(
                id=f"{norm_path}:0",
                file_path=norm_path,
                old_start=0,
                old_count=0,
                new_start=1,
                new_count=len(diff_lines),
                header="",
                fingerprint=_compute_hunk_fingerprint(diff_lines),
                lines=diff_lines,
            )
        )

    return FileReview(
        path=norm_path,
        old_path=None,
        status="added",
        language=detect_language(norm_path),
        additions=len(diff_lines),
        deletions=0,
        hunks=hunks,
    )


def compute_diff_fingerprint(files: list[FileReview]) -> str:
    """Compute stable 16-char SHA-256 fingerprint across all files and hunks."""
    canonical = sorted(
        (f.path, f.status, [h.fingerprint for h in f.hunks])
        for f in files
    )
    payload = json.dumps(canonical, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]
