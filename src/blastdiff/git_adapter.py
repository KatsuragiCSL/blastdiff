"""Git boundary adapter for BlastDiff.

All subprocess calls to Git live here and translate repository state into
immutable models or plain UTF-8 strings for the pure core.
"""

from __future__ import annotations

import subprocess
import tomllib
from pathlib import Path

from pydantic import BaseModel

from blastdiff.core.models import ArchRule

MAX_WORKING_FILE_BYTES = 1_048_576  # 1 MB
MAX_SOURCE_FILE_BYTES = 512_000  # 500 KB
MAX_REPO_SOURCE_FILES = 1500
MAX_COVERAGE_FILE_BYTES = 20_971_520  # 20 MB

DEFAULT_SOURCE_EXTENSIONS: tuple[str, ...] = (
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".go",
    ".rs",
)

SKIP_DIR_NAMES: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "vendor",
        "third_party",
        "target",
        "dist",
        "build",
        "__pycache__",
        ".tox",
        ".mypy_cache",
        ".pytest_cache",
    }
)

SKIP_FILE_SUFFIXES: tuple[str, ...] = (
    ".min.js",
    ".min.mjs",
    ".min.cjs",
    ".bundle.js",
)

STANDARD_COVERAGE_PATHS: tuple[str, ...] = (
    "coverage.xml",
    "lcov.info",
    "coverage/lcov.info",
)


class GitError(RuntimeError):
    """Raised when a Git command fails or a path is not a valid Git repository."""


class GitRepoInfo(BaseModel):
    repo_root: str
    git_dir: str
    repo_name: str
    branch: str
    head_sha: str


def _normalize_rel_path(path_str: str) -> str:
    norm = path_str.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


def _is_binary_bytes(raw: bytes) -> bool:
    return b"\x00" in raw[:8192]


class GitAdapter:
    """Thin boundary around the local Git CLI with full UTF-8 path support."""

    def __init__(self, start_path: str | Path = ".") -> None:
        candidate = Path(start_path).resolve()
        if not candidate.exists():
            raise GitError(f"Repository path does not exist: {candidate}")
        search_dir = candidate.parent if candidate.is_file() else candidate

        root_proc = self._run_git(
            ["rev-parse", "--show-toplevel"], cwd=search_dir, check=True
        )
        git_dir_proc = self._run_git(
            ["rev-parse", "--absolute-git-dir"], cwd=search_dir, check=True
        )

        self.repo_root = Path(root_proc.stdout.strip()).resolve()
        self.git_dir = Path(git_dir_proc.stdout.strip()).resolve()

    def _run_git(
        self,
        args: list[str],
        cwd: Path | None = None,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        target_cwd = cwd if cwd is not None else self.repo_root
        cmd = ["git", "-c", "core.quotePath=false", *args]
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(target_cwd),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        except FileNotFoundError as exc:
            raise GitError("Git executable was not found in PATH.") from exc
        except OSError as exc:
            raise GitError(f"Failed to invoke Git: {exc}") from exc

        if check and proc.returncode != 0:
            detail = proc.stderr.strip() or proc.stdout.strip()
            raise GitError(
                detail or f"Git command failed ({proc.returncode}): {' '.join(args)}"
            )
        return proc

    def has_head(self) -> bool:
        proc = self._run_git(["rev-parse", "--verify", "HEAD"], check=False)
        return proc.returncode == 0

    def info(self) -> GitRepoInfo:
        branch_proc = self._run_git(
            ["symbolic-ref", "--short", "HEAD"], check=False
        )
        if branch_proc.returncode == 0 and branch_proc.stdout.strip():
            branch = branch_proc.stdout.strip()
        else:
            abbrev_proc = self._run_git(
                ["rev-parse", "--abbrev-ref", "HEAD"], check=False
            )
            branch = (
                abbrev_proc.stdout.strip()
                if abbrev_proc.returncode == 0 and abbrev_proc.stdout.strip()
                else "HEAD"
            )

        sha_proc = self._run_git(["rev-parse", "HEAD"], check=False)
        head_sha = sha_proc.stdout.strip() if sha_proc.returncode == 0 else ""

        return GitRepoInfo(
            repo_root=str(self.repo_root),
            git_dir=str(self.git_dir),
            repo_name=self.repo_root.name,
            branch=branch,
            head_sha=head_sha,
        )

    def get_merge_base(self, ref_a: str, ref_b: str = "HEAD") -> str | None:
        proc = self._run_git(["merge-base", ref_a, ref_b], check=False)
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
        return None

    def list_recent_refs(self, limit: int = 8) -> dict[str, object]:
        """List local branches and recent commits for quick base-ref switching."""
        branch_proc = self._run_git(
            ["for-each-ref", "--format=%(refname:short)", "refs/heads"], check=False
        )
        branches = [
            line.strip()
            for line in branch_proc.stdout.splitlines()
            if line.strip()
        ] if branch_proc.returncode == 0 else []

        commits: list[dict[str, str]] = []
        if self.has_head():
            log_proc = self._run_git(
                ["log", f"-n{limit}", "--format=%h\t%s"], check=False
            )
            if log_proc.returncode == 0:
                for line in log_proc.stdout.splitlines():
                    if "\t" in line:
                        sha, subject = line.split("\t", 1)
                        commits.append({"sha": sha.strip(), "subject": subject.strip()[:72]})
        return {"branches": branches, "recent_commits": commits}

    def get_diff(
        self, base_ref: str | None = None, staged: bool = False
    ) -> tuple[str, str]:
        """Return (raw_unified_diff, target_label)."""
        if base_ref:
            has_head = self.has_head()
            has_working_changes = True
            if has_head:
                wt_proc = self._run_git(["diff", "--quiet", "HEAD"], check=False)
                has_working_changes = wt_proc.returncode == 1

            if has_head and not has_working_changes:
                mb = self.get_merge_base(base_ref, "HEAD")
                if mb is not None:
                    proc = self._run_git(
                        [
                            "diff",
                            "--unified=3",
                            "--no-color",
                            f"{base_ref}...HEAD",
                        ],
                        check=False,
                    )
                    if proc.returncode == 0:
                        return proc.stdout, f"{base_ref}...HEAD"

            proc = self._run_git(
                ["diff", "--unified=3", "--no-color", base_ref], check=True
            )
            return proc.stdout, f"{base_ref}..working-tree"

        if staged:
            proc = self._run_git(
                ["diff", "--cached", "--unified=3", "--no-color"], check=True
            )
            return proc.stdout, "staged"

        if self.has_head():
            proc = self._run_git(
                ["diff", "HEAD", "--unified=3", "--no-color"], check=True
            )
            return proc.stdout, "working-tree"

        proc = self._run_git(
            ["diff", "--cached", "--unified=3", "--no-color"], check=True
        )
        return proc.stdout, "staged"

    def list_untracked_files(self) -> list[str]:
        proc = self._run_git(
            ["ls-files", "--others", "--exclude-standard"], check=True
        )
        paths = [
            _normalize_rel_path(line.strip())
            for line in proc.stdout.splitlines()
            if line.strip()
        ]
        return sorted(set(paths))

    def read_files_at_ref_batch(self, ref: str, rel_paths: list[str]) -> dict[str, str]:
        """Read multiple files at a Git ref using a single `git cat-file --batch` process."""
        if not ref or not rel_paths:
            return {}
        if ref == "HEAD" and not self.has_head():
            return {}

        unique_paths: list[str] = []
        seen: set[str] = set()
        for raw_path in rel_paths:
            norm = _normalize_rel_path(raw_path)
            if norm and norm not in seen:
                seen.add(norm)
                unique_paths.append(norm)

        if not unique_paths:
            return {}

        stdin_payload = "".join(f"{ref}:{p}\n" for p in unique_paths).encode("utf-8")
        try:
            proc = subprocess.run(
                ["git", "-c", "core.quotePath=false", "cat-file", "--batch"],
                cwd=str(self.repo_root),
                input=stdin_payload,
                capture_output=True,
                check=False,
            )
        except (FileNotFoundError, OSError):
            return {}

        if proc.returncode != 0:
            return {}

        out = proc.stdout
        pos = 0
        out_len = len(out)
        results: dict[str, str] = {}

        for rel_path in unique_paths:
            if pos >= out_len:
                break
            nl = out.find(b"\n", pos)
            if nl == -1:
                break
            header = out[pos:nl].decode("utf-8", errors="replace").strip()
            pos = nl + 1

            if header.endswith(" missing") or header.endswith(" ambiguous"):
                continue

            parts = header.rsplit(" ", 2)
            if len(parts) != 3:
                break
            obj_type, size_str = parts[1], parts[2]
            try:
                size = int(size_str)
            except ValueError:
                break

            blob = out[pos : pos + size]
            pos += size
            if pos < out_len and out[pos : pos + 1] == b"\n":
                pos += 1

            if obj_type != "blob" or size > MAX_WORKING_FILE_BYTES:
                continue
            if _is_binary_bytes(blob):
                continue
            results[rel_path] = blob.decode("utf-8", errors="replace")

        return results

    def read_file_at_ref(self, ref: str, rel_path: str) -> str | None:
        if not ref:
            return None
        if ref == "HEAD" and not self.has_head():
            return None
        norm = _normalize_rel_path(rel_path)
        proc = self._run_git(["show", f"{ref}:{norm}"], check=False)
        if proc.returncode != 0:
            return None
        text = proc.stdout
        if "\x00" in text[:8192]:
            return None
        if len(text.encode("utf-8", errors="ignore")) > MAX_WORKING_FILE_BYTES:
            return None
        return text

    def read_staged_file(self, rel_path: str) -> str | None:
        norm = _normalize_rel_path(rel_path)
        proc = self._run_git(["show", f":{norm}"], check=False)
        if proc.returncode != 0:
            return None
        text = proc.stdout
        if "\x00" in text[:8192]:
            return None
        if len(text.encode("utf-8", errors="ignore")) > MAX_WORKING_FILE_BYTES:
            return None
        return text

    def read_working_file(
        self, rel_path: str, max_bytes: int = MAX_WORKING_FILE_BYTES
    ) -> str | None:
        norm = _normalize_rel_path(rel_path)
        full_path = (self.repo_root / norm).resolve()
        try:
            full_path.relative_to(self.repo_root)
        except ValueError:
            return None

        if not full_path.is_file():
            return None

        try:
            if full_path.stat().st_size > max_bytes:
                return None
            raw = full_path.read_bytes()
        except OSError:
            return None

        if _is_binary_bytes(raw):
            return None
        return raw.decode("utf-8", errors="replace")

    def list_repo_source_files(
        self,
        extensions: tuple[str, ...] = DEFAULT_SOURCE_EXTENSIONS,
    ) -> dict[str, str]:
        tracked_proc = self._run_git(["ls-files"], check=True)
        tracked = [
            _normalize_rel_path(line.strip())
            for line in tracked_proc.stdout.splitlines()
            if line.strip()
        ]
        untracked = self.list_untracked_files()

        lower_exts = tuple(ext.lower() for ext in extensions)
        candidates = sorted(set(tracked) | set(untracked))

        sources: dict[str, str] = {}
        for rel_path in candidates:
            if len(sources) >= MAX_REPO_SOURCE_FILES:
                break
            parts = Path(rel_path).parts
            if any(part in SKIP_DIR_NAMES for part in parts):
                continue
            low_path = rel_path.lower()
            if not low_path.endswith(lower_exts) or low_path.endswith(SKIP_FILE_SUFFIXES):
                continue
            content = self.read_working_file(
                rel_path, max_bytes=MAX_SOURCE_FILE_BYTES
            )
            if content is None:
                continue
            # Skip bundled/minified JS files (very long average line length)
            if low_path.endswith((".js", ".mjs", ".cjs")) and len(content) > 20_000:
                line_count = content.count("\n") + 1
                if (len(content) / line_count) > 400:
                    continue
            sources[rel_path] = content
        return sources

    def load_arch_rules(self) -> list[ArchRule]:
        config_path = self.repo_root / ".blastdiff.toml"
        if not config_path.is_file():
            return []
        try:
            raw = config_path.read_bytes()
            data = tomllib.loads(raw.decode("utf-8", errors="replace"))
        except (OSError, tomllib.TOMLDecodeError):
            return []

        arch_section = data.get("arch")
        if not isinstance(arch_section, dict):
            return []
        raw_rules = arch_section.get("rules")
        if not isinstance(raw_rules, list):
            return []

        rules: list[ArchRule] = []
        for entry in raw_rules:
            if not isinstance(entry, dict):
                continue
            name = entry.get("name")
            source_glob = entry.get("source_glob")
            forbid_import = entry.get("forbid_import")
            reason = entry.get("reason", "")
            if (
                isinstance(name, str)
                and isinstance(source_glob, str)
                and isinstance(forbid_import, str)
                and name
                and source_glob
                and forbid_import
            ):
                rules.append(
                    ArchRule(
                        name=name,
                        source_glob=source_glob,
                        forbid_import=forbid_import,
                        reason=str(reason) if reason is not None else "",
                    )
                )
        return rules

    def auto_discover_coverage(
        self, explicit_path: str | Path | None = None
    ) -> tuple[str | None, str | None]:
        """Return (source_label, content) from an explicit or standard coverage file."""
        if explicit_path is not None:
            raw_path = Path(explicit_path)
            if raw_path.is_absolute():
                target = raw_path
            else:
                repo_candidate = self.repo_root / raw_path
                target = repo_candidate if repo_candidate.is_file() else raw_path
            if not target.is_file():
                return None, None
            content = self._read_coverage_file(target)
            if content is None:
                return None, None
            try:
                label = _normalize_rel_path(
                    str(target.resolve().relative_to(self.repo_root))
                )
            except ValueError:
                label = str(target)
            return label, content

        for rel in STANDARD_COVERAGE_PATHS:
            candidate = self.repo_root / rel
            if candidate.is_file():
                content = self._read_coverage_file(candidate)
                if content is not None:
                    return rel, content
        return None, None

    def _read_coverage_file(self, path: Path) -> str | None:
        try:
            if path.stat().st_size > MAX_COVERAGE_FILE_BYTES:
                return None
            raw = path.read_bytes()
        except OSError:
            return None
        if _is_binary_bytes(raw):
            return None
        return raw.decode("utf-8", errors="replace")
