"""Which candidate files actually changed, according to git."""

import os
import subprocess
from pathlib import Path

from .failures import mask


def _git(args, cwd):
    # LC_ALL=C: `repo_toplevel` tells "not a repository" from other failures by git's message.
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True, env={**os.environ, "LC_ALL": "C"}
    )


def repo_toplevel(cwd="."):
    """The git top level containing cwd, or None when git cannot tell: cwd is not inside a
    repository, or there is no git binary or cwd. Any other git failure (`safe.directory`
    refusing a foreign owner, a corrupt repository) raises RuntimeError with git's message,
    so it is not mistaken for "not a repository"."""
    try:
        r = _git(["rev-parse", "--show-toplevel"], cwd)
    except OSError:
        return None
    except subprocess.CalledProcessError as e:
        detail = mask((e.stderr or "").strip())
        if "not a git repository" in detail:
            return None
        raise RuntimeError(f"git rev-parse failed in {cwd}: {detail}") from e
    return Path(r.stdout.strip()).resolve()


def changed_files(candidates, cwd=".", context=""):
    """Subset of candidates (order preserved) that git reports modified or untracked.

    apply's contract promises the files it changed; a hardcoded list lies whenever the
    underlying command no-ops or fails. Outside a git work tree (not a repo, no binary) git
    cannot verify anything, so degrade to the candidates unchanged. Inside one, a failing
    `git status` is an error, not a reason to report unverified files: raise RuntimeError.
    By then the package manager may already have edited the tree, so the message names the
    candidate files and `context` (the package manager's own error, when a step failed).
    """
    if repo_toplevel(cwd) is None:
        return list(candidates)
    try:
        prefix = _git(["rev-parse", "--show-prefix"], cwd).stdout.strip()
        r = _git(["status", "--porcelain", "-z", "--", *candidates], cwd)
    except (OSError, subprocess.CalledProcessError) as e:
        detail = mask((getattr(e, "stderr", "") or str(e)).strip())
        extra = f" (candidates: {', '.join(candidates)})" + (f"; the step reported: {context}" if context else "")
        raise RuntimeError(
            f"git status failed in {cwd}; cannot tell which files changed: {detail}; "
            f"the working tree may already be modified{extra}"
        ) from e
    # -z: NUL-separated, never quoted; a rename or copy entry (`R  new`) is followed by its
    # origin path, which changed too. Paths are repo-root-relative; strip cwd's prefix so they
    # compare against the (cwd-relative) candidates as given.
    dirty = set()
    entries = iter(r.stdout.split("\0"))
    for entry in entries:
        if len(entry) <= 3:
            continue
        paths = [entry[3:]]
        if "R" in entry[:2] or "C" in entry[:2]:
            paths.append(next(entries, ""))
        for path in paths:
            dirty.add(path[len(prefix) :] if prefix and path.startswith(prefix) else path)
    # A candidate ending in "/" is a directory: kept when any dirty path lies under it
    # (porcelain lists an untracked directory as "dir/sub/", which also starts with it).
    # Candidates compare without a leading "./" (porcelain never prints one); the result
    # keeps each candidate as the caller wrote it.
    kept = []
    for c in candidates:
        n = c
        while n.startswith("./"):
            n = n[2:]
        if n in dirty or (n.endswith("/") and any(d.startswith(n) for d in dirty)):
            kept.append(c)
    return kept
