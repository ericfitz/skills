"""Build synthetic repo trees in a temp directory for inventory tests."""

import os
import subprocess
from pathlib import Path


def build_repo(base, files):
    """Create files under base. Keys are repo-relative POSIX paths, values file text.

    Returns base as a Path.
    """
    base = Path(base)
    for rel, text in files.items():
        path = base / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return base


# Background maintenance would add and remove files under .git while a test lists or deletes the tree. The tests
# package sets this for every test; an environment built from scratch adds it itself.
QUIET_GIT = {
    "GIT_CONFIG_COUNT": "2",
    "GIT_CONFIG_KEY_0": "maintenance.auto",
    "GIT_CONFIG_VALUE_0": "false",
    "GIT_CONFIG_KEY_1": "gc.auto",
    "GIT_CONFIG_VALUE_1": "0",
}


def git_init(base):
    """Initialize a git repo at base and stage nothing. Returns base."""
    base = Path(base)
    subprocess.run(["git", "init", "-q", str(base)], check=True)
    return base


def git_commit_all(base, message="init"):
    """Commit everything under base. Requires git_init to have run. Returns base."""
    base = Path(base)
    env = {
        **QUIET_GIT,
        "GIT_AUTHOR_NAME": "test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "PATH": os.environ.get("PATH", ""),
    }
    subprocess.run(["git", "-C", str(base), "add", "-A"], check=True, env=env)
    subprocess.run(["git", "-C", str(base), "commit", "-q", "-m", message], check=True, env=env)
    return base


def moved_submodule(root, then=None):
    """Leave ``root/.local`` as a submodule that has since moved to ``lib/``, after a pull and a submodule update.

    The files that were in ``.local/`` stay there, untracked, and its ``.git`` file still names the repository whose
    index and work tree are now those of ``lib/``. ``root`` must be a git repository with a ``.local/``.

    ``then="live"`` stops before the move: ``.local`` is a submodule, checked out and current.

    ``then`` goes on to leave the same files where git calls ``.local/`` a work tree of its own: ``"removed"`` drops
    the submodule with ``checkout --recurse-submodules``; ``"returned and removed"`` moves it back, then drops it.
    """
    root = Path(root)
    source, other = root.with_name(root.name + "-source"), root.with_name(root.name + "-other")

    def git(cwd, *args):
        config = ["user.name=t", "user.email=t@example.invalid", "commit.gpgsign=false", "protocol.file.allow=always"]
        command = ["git", "-C", str(cwd), *(part for item in config for part in ("-c", item)), *args]
        return subprocess.run(command, check=True, capture_output=True, text=True, timeout=60).stdout.strip()

    (root / ".local").rename(source)
    git_init(source)
    git(source, "add", "-A", "-f")
    git(source, "commit", "-q", "-m", "files")
    git(root, "submodule", "add", "-q", "--name", "x", str(source), ".local")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "submodule at .local")
    if then == "live":
        return
    git(source, "rm", "-q", "-r", ".")
    git(source, "commit", "-q", "--allow-empty", "-m", "no files")
    git(root, "clone", "-q", str(root), str(other))
    git(other, "mv", ".local", "lib")
    git(other, "update-index", "--cacheinfo", f"160000,{git(source, 'rev-parse', 'HEAD')},lib")
    git(other, "commit", "-q", "-m", "submodule moved to lib")

    def update():
        git(root, "pull", "-q", "--ff-only", str(other), "HEAD")
        git(root, "submodule", "update", "--init")

    update()
    if then == "removed":
        git(other, "rm", "-q", "-f", "lib")
        git(other, "commit", "-q", "-m", "submodule removed")
        git(root, "fetch", "-q", str(other), "HEAD")
        git(root, "checkout", "-q", "--recurse-submodules", "FETCH_HEAD")
    elif then == "returned and removed":
        git(other, "mv", "lib", ".local")
        git(other, "commit", "-q", "-m", "submodule moved back")
        update()
        git(other, "rm", "-q", "-f", ".local")
        git(other, "commit", "-q", "-m", "submodule removed")
        update()
