"""Which candidate files actually changed, according to git."""

import subprocess
from pathlib import Path

from .failures import mask


def repo_toplevel(cwd="."):
    """The git top level containing cwd, or None when cwd is not inside a repository."""
    try:
        r = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd, capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return Path(r.stdout.strip()).resolve()


def changed_files(candidates, cwd="."):
    """Subset of candidates (order preserved) that git reports modified or untracked.

    apply's contract promises the files it changed; a hardcoded list lies whenever the
    underlying command no-ops or fails. Outside a git work tree (not a repo, no binary) git
    cannot verify anything, so degrade to the candidates unchanged. Inside one, a failing
    `git status` is an error, not a reason to report unverified files: raise RuntimeError.
    """
    if repo_toplevel(cwd) is None:
        return list(candidates)
    try:
        prefix = subprocess.run(
            ["git", "rev-parse", "--show-prefix"], cwd=cwd, capture_output=True, text=True, check=True
        ).stdout.strip()
        r = subprocess.run(
            ["git", "status", "--porcelain", "--", *candidates], cwd=cwd, capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError) as e:
        detail = mask((getattr(e, "stderr", "") or str(e)).strip())
        raise RuntimeError(f"git status failed in {cwd}; cannot tell which files changed: {detail}") from e
    # porcelain paths are repo-root-relative; strip cwd's prefix so they compare against
    # the (cwd-relative) candidates as given.
    dirty = set()
    for line in r.stdout.splitlines():
        if len(line) <= 3:
            continue
        path = line[3:].strip().strip('"')
        if prefix and path.startswith(prefix):
            path = path[len(prefix) :]
        dirty.add(path)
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
