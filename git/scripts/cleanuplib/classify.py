"""Evidence and rules for git:cleanup: what is merged, dirty, in progress or recently active."""

import contextlib
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from cleanuplib.inventory import Inventory, Pr, run

AGE_GUARD_SECONDS = 24 * 3600  # shortcut: fixed 24h guard, add --min-age if a run needs a different window

_OPERATION_MARKERS = ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG")


def target_refs(local: Iterable[str], targets: tuple[str, ...]) -> list[tuple[str, str]]:
    """(target, ref) pairs: the origin ref of each target, plus its local branch when one exists."""
    refs = []
    for t in targets:
        refs.append((t, f"refs/remotes/origin/{t}"))
        if t in local:
            refs.append((t, f"refs/heads/{t}"))
    return refs


def _is_ancestor(cwd: Path, tip: str, ref: str) -> bool:
    """``git merge-base --is-ancestor`` with git's stderr captured: an unusable ref is simply "no"."""
    result = subprocess.run(["git", "merge-base", "--is-ancestor", tip, ref], cwd=cwd, capture_output=True)
    return result.returncode == 0


def merged_evidence(
    cwd: Path, tip: str, branch: str | None, refs: list[tuple[str, str]], prs: tuple[Pr, ...]
) -> str | None:
    """Why `tip` counts as merged: ancestor of a target, a merged PR with this exact tip, or patch-id equivalence."""
    for target, ref in refs:
        if _is_ancestor(cwd, tip, ref):
            return f"ancestor of {target}"
    for pr in prs:
        is_this = pr.state == "MERGED" and branch is not None and pr.head_ref == branch and pr.head_oid == tip
        if is_this and pr.base_ref in {t for t, _ in refs}:  # a PR merged into a non-target proves nothing
            return f"PR #{pr.number} merged into {pr.base_ref}"
    for target, ref in refs:
        if int(run(cwd, "git", "rev-list", "--count", "--merges", f"{ref}..{tip}")):
            continue  # git cherry skips merge commits, so a merge could carry changes it never compared
        lines = run(cwd, "git", "cherry", ref, tip).splitlines()
        if lines and all(line.startswith("-") for line in lines):
            return f"patch-id on {target}"
    return None


def is_dirty(path: Path) -> bool:
    return bool(run(path, "git", "--no-optional-locks", "status", "--porcelain", "--untracked-files=normal").strip())


def _git_dir(path: Path) -> Path:
    return Path(run(path, "git", "rev-parse", "--absolute-git-dir").strip())


def operation_in_progress(git_dir: Path) -> str | None:
    return next((m for m in _OPERATION_MARKERS if (git_dir / m).exists()), None)


def worktree_activity(git_dir: Path) -> float:
    """Newest of the worktree's HEAD reflog entry and index mtime, epoch seconds; 0.0 when neither exists."""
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


@dataclass
class Row:
    kind: str  # worktree / local / remote
    name: str  # the path for a worktree
    action: str  # remove / prune / keep / delete -d / delete -D / delete remote
    reason: str
    sha: str | None
    outcome: str | None = None


def _hints(
    inv: Inventory, branch: str | None, tip: str | None, activity: float, now: float, remote: bool = False
) -> str:
    hints = []
    merged = next((p for p in inv.prs if p.state == "MERGED" and p.head_ref == branch and p.head_oid == tip), None)
    if merged:
        hints.append(f"PR #{merged.number} merged into {merged.base_ref}")
    closed = next((p for p in inv.prs if p.state == "CLOSED" and p.head_ref == branch), None)
    if closed:
        hints.append(f"PR #{closed.number} closed unmerged")
    if not remote and branch in inv.upstream and inv.upstream[branch][1]:
        hints.append("upstream gone")
    hints.append(f"idle {max(0, int((now - activity) // 86400))}d")
    return "; ".join(["not merged", *hints])


def _has_open_pr(inv: Inventory, branch: str) -> int | None:
    return next((p.number for p in inv.prs if p.state == "OPEN" and p.head_ref == branch), None)


def _delete_action(inv: Inventory, branch: str, tip: str, evidence: str) -> str:
    if evidence.startswith("ancestor of"):
        up = inv.upstream.get(branch)
        base = up[0] if up and not up[1] else "HEAD"
        if _is_ancestor(inv.current, tip, base):
            return "delete -d"
    return "delete -D"


def _classify_worktree(inv: Inventory, wt, refs, now: float) -> Row:
    path = str(wt.path)

    def keep(reason: str) -> Row:
        return Row("worktree", path, "keep", reason, wt.head)

    # The main worktree may be bare and a prunable one has no directory: decide these before any git call on the path.
    if wt.is_main:
        return keep("main worktree")
    if wt.path == inv.current:
        return keep("current worktree")
    if wt.locked:
        return keep("locked")
    if wt.prunable:
        return Row("worktree", path, "prune", "directory missing", wt.head)
    git_dir = _git_dir(wt.path)
    if marker := operation_in_progress(git_dir):
        return keep(f"operation in progress: {marker}")
    if is_dirty(wt.path):
        return keep("uncommitted changes")
    activity = worktree_activity(git_dir)
    if now - activity < AGE_GUARD_SECONDS:
        return keep("active within 24h")
    if wt.head and (evidence := merged_evidence(inv.main_root, wt.head, wt.branch, refs, inv.prs)):
        return Row("worktree", path, "remove", evidence, wt.head)
    return keep(_hints(inv, wt.branch, wt.head, activity, now))


_CLASSIFY_ERRORS = (
    subprocess.CalledProcessError,
    ValueError,
    OSError,
)  # each keeps the item


def _unclassifiable(err: Exception) -> str:
    what = f"git {err.cmd[1]}" if isinstance(err, subprocess.CalledProcessError) else type(err).__name__
    return f"could not classify: {what} failed"


def _protected_name(inv: Inventory, name: str) -> str | None:
    if name == inv.default_branch:
        return "default branch"
    return "target branch" if name in inv.targets else None


def _local_decision(inv: Inventory, name: str, tip: str, refs, kept_at: dict[str, str], now: float) -> tuple[str, str]:
    if reason := _protected_name(inv, name):
        return "keep", reason
    if name in kept_at:
        return "keep", f"checked out in kept worktree {kept_at[name]}"
    if (pr := _has_open_pr(inv, name)) is not None:
        return "keep", f"open PR #{pr}"
    activity = branch_activity(inv.main_root, name)
    if now - activity < AGE_GUARD_SECONDS:
        return "keep", "active within 24h"
    if evidence := merged_evidence(inv.main_root, tip, name, refs, inv.prs):
        return _delete_action(inv, name, tip, evidence), evidence
    return "keep", _hints(inv, name, tip, activity, now)


def _remote_decision(inv: Inventory, name: str, tip: str, origin_refs, kept_local: set[str], now: float):
    if reason := _protected_name(inv, name):
        return "keep", reason
    if name in inv.protected:
        return "keep", "protected on GitHub"
    if (pr := _has_open_pr(inv, name)) is not None:
        return "keep", f"open PR #{pr}"
    if name in kept_local:
        return "keep", "local branch kept"
    committed = float(run(inv.main_root, "git", "log", "-1", "--format=%ct", tip).strip())
    if now - committed < AGE_GUARD_SECONDS:
        return "keep", "active within 24h"
    if evidence := merged_evidence(inv.main_root, tip, name, origin_refs, inv.prs):
        return "delete remote", evidence
    return "keep", _hints(inv, name, tip, committed, now, remote=True)


def classify(inv: Inventory, now: float) -> list[Row]:
    """Rows for every worktree, local branch and origin branch: what to do and why. Reads only.

    A git failure on one item keeps that item and the run goes on.
    """
    refs = target_refs(inv.local, inv.targets)
    origin_refs = [(t, r) for t, r in refs if r.startswith("refs/remotes/")]
    rows = []
    for wt in inv.worktrees:
        try:
            rows.append(_classify_worktree(inv, wt, refs, now))
        except _CLASSIFY_ERRORS as err:
            rows.append(Row("worktree", str(wt.path), "keep", _unclassifiable(err), wt.head))
    kept_at = {
        wt.branch: row.name for wt, row in zip(inv.worktrees, rows, strict=True) if wt.branch and row.action == "keep"
    }
    local_rows = []
    for name, tip in sorted(inv.local.items()):
        try:
            action, reason = _local_decision(inv, name, tip, refs, kept_at, now)
        except _CLASSIFY_ERRORS as err:
            action, reason = "keep", _unclassifiable(err)
        local_rows.append(Row("local", name, action, reason, tip))
    kept_local = {r.name for r in local_rows if r.action == "keep"}
    remote_rows = []
    for name, tip in sorted(inv.remote.items()):
        try:
            action, reason = _remote_decision(inv, name, tip, origin_refs, kept_local, now)
        except _CLASSIFY_ERRORS as err:
            action, reason = "keep", _unclassifiable(err)
        remote_rows.append(Row("remote", name, action, reason, tip))
    return [*rows, *local_rows, *remote_rows]
