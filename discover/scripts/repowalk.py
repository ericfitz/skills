"""Repo file listing: git-aware, with a filesystem fallback.

The one walk shared by the project inventory (inventorylib) and the
dependency scanner (depscanlib), so both list the same files.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

# The single source of truth for what neither the inventory, the scanner, nor syft looks at.
# Unscoped, syft catalogues an installed tree as though it were the project's
# dependency set — 270 packages against 2 declared ones, measured on this repo.
EXCLUDE_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    ".venv",
    "venv",
    "env",
    "vendor",
    "dist",
    "build",
    "target",
    "out",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    ".next",
    ".gradle",
    "site-packages",
    ".idea",
    ".terraform",
    "Pods",
}


# Our own run databases: only the top level's, so the rest of .local/ and a nested .local/runs/ are still listed.
RUN_DATABASES = ".local/runs"

# The root may be a subdirectory of a checkout: without this, git takes one laid out like a repository for one and
# runs what its config says.
GIT = ("git", "-c", "safe.bareRepository=explicit")


def _excluded(rel):
    return any(part in EXCLUDE_DIRS for part in Path(rel).parts) or rel.startswith(f"{RUN_DATABASES}/")


def _split_git_z(raw):
    """Decode git's -z (NUL-terminated) byte output into filenames.

    Decoded with surrogateescape rather than strict UTF-8: a git-tracked
    filename that is not valid UTF-8 -- impossible on this machine's APFS,
    but ordinary on ext4/Linux -- would otherwise raise UnicodeDecodeError
    and crash the whole scan instead of degrading gracefully. surrogateescape
    round-trips the original bytes losslessly, so the path still opens
    correctly when handed back to the filesystem.
    """
    text = raw.decode("utf-8", "surrogateescape")
    # -z output is NUL-terminated, not NUL-separated: split() leaves one
    # trailing empty string to drop.
    return [f for f in text.split("\0") if f]


def _git_files(root):
    """Return git's view of the repo, or None if root is not a usable git repo.

    Uses -z (NUL-separated, unquoted paths) rather than the newline-delimited
    default: with core.quotepath's default of true, git C-quotes non-ASCII
    filenames in plain output ("caf\\303\\251.yaml" as literal characters),
    which turns into a path that does not exist on disk. -z also survives
    filenames containing newlines, which `-c core.quotepath=false` alone
    would not.
    """
    try:
        proc = subprocess.run(
            [*GIT, "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return _split_git_z(proc.stdout)


def _walk_files(root):
    found = []
    for path in Path(root).rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if not _excluded(rel):
            found.append(rel)
    return found


def git_ignored(root):
    """Return git-ignored repo-relative paths (whole dirs collapsed), or [].

    syft does not honour .gitignore, so these become its root-anchored
    excludes: nested worktrees, build output, and provider caches otherwise
    land in the package inventory.
    """
    try:
        proc = subprocess.run(
            [*GIT, "-C", str(root), "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory"],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    entries = _split_git_z(proc.stdout)
    # A wholly ignored dir is listed as "bin/" and again file by file.
    dirs = [e for e in entries if e.endswith("/")]
    return sorted(e.rstrip("/") for e in entries if not any(e != d and e.startswith(d) for d in dirs))


def is_unsafe_link(root, rel):
    """True when rel, or a directory on its way, is a symlink that is absolute or resolves outside root,
    or one that resolve() finds to loop.

    Only relative links that stay inside the repo are followed. Anything else
    in a repo under analysis is treated as hostile: following it would read
    whatever it points at (a key file, /etc) into the evidence index.
    """
    path = Path(root)
    for part in Path(rel).parts:
        path /= part
        if path.is_symlink():
            try:
                if os.path.isabs(os.readlink(path)) or not path.resolve().is_relative_to(Path(root).resolve()):
                    return True
            except RuntimeError:  # what resolve() raises for a link loop before Python 3.13
                return True
    return False


def walk_repo_and_links(root):
    """Return (paths, method, unsafe_links): walk_repo plus what it refused."""
    root = Path(root)
    files = _git_files(root)
    if files is None:
        listed, method = _walk_files(root), "walk"
        # without git's answer, nothing says which files are ignored: say so where there is a repository to ignore them
        real = root.resolve()
        if any(os.path.lexists(top / ".git") for top in (real, *real.parents)):
            note = f"git could not list {root}, so every file there is listed, ignored ones included"
            print(json.dumps({"note": note}), file=sys.stderr)
    else:
        listed, method = [f for f in files if not _excluded(f)], "git"
    unsafe = {f for f in listed if is_unsafe_link(root, f)}
    return sorted(set(listed) - unsafe), method, sorted(unsafe)


def walk_repo(root):
    """Return (sorted repo-relative POSIX paths, method) where method is git|walk.

    Unsafe symlinks (see is_unsafe_link) are never listed, so no scanner
    reads through them.
    """
    paths, method, _ = walk_repo_and_links(root)
    return paths, method


def read_text(root, rel, limit=None):
    """Read a repo-relative file as text, or return '' if it cannot be read."""
    try:
        text = (Path(root) / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text[:limit] if limit else text
