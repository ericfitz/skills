"""Filesystem-based containment test shared by the writers that must stay out of a scan root."""

import os
from pathlib import Path


def inside(path: Path, root: Path) -> bool:
    """True when `path` (it need not exist) is `root` or lies under it, judged by the filesystem, not by strings."""
    resolved, root_resolved = path.resolve(), root.resolve()
    if resolved.is_relative_to(root_resolved):
        return True
    if not root_resolved.exists():
        return False
    # The strings differ, but the filesystem may still call them one place (a case-insensitive volume).
    for ancestor in (resolved, *resolved.parents):
        if ancestor.exists() and os.path.samefile(ancestor, root_resolved):
            return True
    return False
