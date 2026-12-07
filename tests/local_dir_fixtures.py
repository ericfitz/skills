"""The shared fixture of the one ``.local/`` rule (#161): every reader is driven through these cases.

``expected`` is what ``runfiles.local_dir`` answers on the case's working directory, never a hand-written path.
Each case that has the marker file (``.local/<marker>``, ``thing.json`` unless ``build`` is given another name)
holds it in exactly one directory, ``holders``.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import runfiles

_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
    "PATH": os.environ.get("PATH", ""),
}


@dataclass(frozen=True)
class Case:
    cwd: Path
    expected: Path
    holders: tuple[Path, ...] = field(default=())


def _git(*args: str) -> None:
    subprocess.run(["git", *args], check=True, env=_ENV, capture_output=True)


def _repo(path: Path) -> Path:
    path.mkdir(parents=True)
    _git("init", "-q", str(path))
    (path / "tracked.txt").write_text("x")
    _git("-C", str(path), "add", "tracked.txt")
    _git("-C", str(path), "commit", "-q", "-m", "init")
    return path


def _worktree(main: Path, path: Path, branch: str) -> Path:
    _git("-C", str(main), "worktree", "add", "-q", "-b", branch, str(path))
    return path


def _case(cwd: Path, *holders: Path) -> Case:
    return Case(cwd, runfiles.local_dir(cwd, ""), tuple(holders))


def build(base: Path, marker: str = "thing.json") -> dict[str, Case]:
    base = Path(base).resolve()
    main = _repo(base / "main")
    (main / ".local").mkdir()
    (main / ".local" / marker).write_text("{}")
    (main / "sub" / "dir").mkdir(parents=True)
    wt = _worktree(main, base / "wt", "wt")
    (wt / "sub" / "dir").mkdir(parents=True)
    own = _worktree(main, base / "wt-own", "wt-own")
    (own / ".local").mkdir()

    other = _repo(base / "other")
    neither = _worktree(other, base / "wt-neither", "wt-neither")

    seed = _repo(base / "bare-seed")
    bare = base / "bare" / "repo.git"
    bare.parent.mkdir()
    _git("clone", "-q", "--bare", str(seed), str(bare))
    (bare.parent / ".local").mkdir()
    (bare.parent / ".local" / marker).write_text("{}")
    bare_wt = base / "bare-wt"
    _git("-C", str(bare), "worktree", "add", "-q", str(bare_wt), "HEAD", "--detach")

    held = main / ".local"
    return {
        "main": _case(main, held),
        "main-subdir": _case(main / "sub" / "dir", held),
        "worktree-no-local": _case(wt, held),
        "worktree-own-empty-local": _case(own),
        "worktree-subdir": _case(wt / "sub" / "dir", held),
        "worktree-neither": _case(neither),
        "bare-worktree": _case(bare_wt, bare.parent / ".local"),
    }
