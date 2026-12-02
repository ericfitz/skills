"""Filesystem-based path tests shared by the writers that must stay out of a scan root or off an input file."""

import os
from pathlib import Path


def _samefile(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:  # an ancestor vanished between exists() and samefile(): not provably the same place
        return False


def same_file(a: Path, b: Path) -> bool:
    """True when `a` and `b` name one file, judged by the filesystem (symlinks, hard links, case variants)."""
    ra, rb = a.resolve(), b.resolve()
    return ra == rb or (ra.exists() and rb.exists() and _samefile(ra, rb))


def inside(path: Path, root: Path) -> bool:
    """True when `path` (it need not exist) is `root` or lies under it, judged by the filesystem, not by strings."""
    resolved, root_resolved = path.resolve(), root.resolve()
    if resolved.is_relative_to(root_resolved):
        return True
    if not root_resolved.exists():
        return False
    # The strings differ, but the filesystem may still call them one place (a case-insensitive volume).
    return any(a.exists() and _samefile(a, root_resolved) for a in (resolved, *resolved.parents))
