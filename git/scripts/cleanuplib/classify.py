"""Evidence and rules for git:cleanup: what is merged, dirty, in progress or recently active."""

import contextlib
import subprocess
from pathlib import Path

from cleanuplib.inventory import Pr, run

AGE_GUARD_SECONDS = 24 * 3600  # shortcut: fixed 24h guard, add --min-age if a run needs a different window

_OPERATION_MARKERS = ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG")


def _exists(cwd: Path, ref: str) -> bool:
    return subprocess.run(["git", "rev-parse", "--verify", "-q", ref], cwd=cwd, capture_output=True).returncode == 0


def target_refs(cwd: Path, targets: tuple[str, ...]) -> list[tuple[str, str]]:
    """(target, ref) pairs: the origin ref of each target, plus its local branch when one exists."""
    refs = []
    for t in targets:
        refs.append((t, f"refs/remotes/origin/{t}"))
        if _exists(cwd, f"refs/heads/{t}"):
            refs.append((t, f"refs/heads/{t}"))
    return refs


def merged_evidence(
    cwd: Path, tip: str, branch: str | None, refs: list[tuple[str, str]], prs: tuple[Pr, ...]
) -> str | None:
    """Why `tip` counts as merged: ancestor of a target, a merged PR with this exact tip, or patch-id equivalence."""
    for target, ref in refs:
        if subprocess.run(["git", "merge-base", "--is-ancestor", tip, ref], cwd=cwd).returncode == 0:
            return f"ancestor of {target}"
    for pr in prs:
        if pr.state == "MERGED" and branch is not None and pr.head_ref == branch and pr.head_oid == tip:
            return f"PR #{pr.number} merged"
    for target, ref in refs:
        lines = run(cwd, "git", "cherry", ref, tip).splitlines()
        if lines and all(line.startswith("-") for line in lines):
            return f"patch-id on {target}"
    return None


def is_dirty(path: Path) -> bool:
    return bool(run(path, "git", "status", "--porcelain").strip())


def _git_dir(path: Path) -> Path:
    return Path(run(path, "git", "rev-parse", "--absolute-git-dir").strip())


def operation_in_progress(path: Path) -> str | None:
    git_dir = _git_dir(path)
    return next((m for m in _OPERATION_MARKERS if (git_dir / m).exists()), None)


def worktree_activity(path: Path) -> float:
    """Newest of the worktree's HEAD reflog entry and index mtime, epoch seconds; 0.0 when neither exists."""
    try:
        git_dir = _git_dir(path)
    except (subprocess.CalledProcessError, OSError):
        return 0.0
    times = [0.0]
    if (git_dir / "index").exists():
        times.append((git_dir / "index").stat().st_mtime)
    log = git_dir / "logs" / "HEAD"
    if log.exists():
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
        if lines:
            # "<old> <new> <name> <<email>> <epoch> <tz>\t<message>"
            with contextlib.suppress(ValueError, IndexError):  # a malformed line only loses this signal
                times.append(float(lines[-1].split("\t", 1)[0].split()[-2]))
    return max(times)


def branch_activity(cwd: Path, name: str) -> float:
    """Time of the newest reflog entry of the local branch, else the tip's committer date."""
    entry = run(cwd, "git", "reflog", "show", "--date=unix", "--format=%gd", "-n1", f"refs/heads/{name}", check=False)
    if entry.strip().endswith("}"):
        return float(entry.strip().rsplit("@{", 1)[1].removesuffix("}"))
    return float(run(cwd, "git", "log", "-1", "--format=%ct", f"refs/heads/{name}").strip())
