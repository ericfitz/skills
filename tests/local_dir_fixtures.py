"""The shared fixture of the one ``.local/`` rule (#161): every reader is driven through these cases.

``expected`` is a hand-pinned directory for every case, independent of ``runfiles.local_dir``, so each reader is
compared to an answer the resolver did not produce. Each case that has the marker file (``.local/<marker>``,
``thing.json`` unless ``build`` is given another name) holds it in exactly one directory, ``holders``.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from repobuilder import QUIET_GIT

_ENV = {
    **QUIET_GIT,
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
    planted: tuple[Path, ...] = field(default=())  # hold the marker and must never be answered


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


def _case(cwd: Path, expected: Path, *holders: Path, planted: tuple[Path, ...] = ()) -> Case:
    return Case(cwd, expected, tuple(holders), planted)


def _plant(local: Path, marker: str) -> Path:
    local.mkdir(parents=True)
    (local / marker).write_text("{}")
    return local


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
    bare_own = base / "bare-wt-own"
    _git("-C", str(bare), "worktree", "add", "-q", str(bare_own), "HEAD", "--detach")
    (bare_own / ".local").mkdir()

    # a submodule: its git dir lives in super/.git/modules/s, and a .local/ planted beside it must never be answered
    sub_seed = _repo(base / "sub-seed")
    sup = _repo(base / "super")
    _git("-C", str(sup), "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub_seed), "s")
    _git("-C", str(sup), "commit", "-q", "-m", "add submodule")
    sub_planted = _plant(sup / ".git" / "modules" / ".local", marker)
    sub = sup / "s"
    sub_wt = base / "sub-wt"
    _git("-C", str(sub), "worktree", "add", "-q", "--detach", str(sub_wt))

    # a separate git dir: the git dir is sepgit/store, and sepgit/.local must never be answered
    sep = base / "sep"
    sep.mkdir()
    (base / "sepgit").mkdir()
    _git("init", "-q", "--separate-git-dir", str(base / "sepgit" / "store"), str(sep))
    (sep / "tracked.txt").write_text("x")
    _git("-C", str(sep), "add", "tracked.txt")
    _git("-C", str(sep), "commit", "-q", "-m", "init")
    sep_planted = _plant(base / "sepgit" / ".local", marker)
    sep_wt = base / "sep-wt"
    _git("-C", str(sep), "worktree", "add", "-q", "--detach", str(sep_wt))

    # a bare repository in a directory named .git falls back like any bare repository
    dotbare = base / "dotbare" / ".git"
    dotbare.parent.mkdir()
    _git("clone", "-q", "--bare", str(seed), str(dotbare))
    _plant(dotbare.parent / ".local", marker)
    dotbare_wt = base / "dotbare-wt"
    _git("-C", str(dotbare), "worktree", "add", "-q", str(dotbare_wt), "HEAD", "--detach")

    # a bare repository whose core.bare lives in config.worktree
    bare3 = base / "bare3" / "repo.git"
    bare3.parent.mkdir()
    _git("clone", "-q", "--bare", str(seed), str(bare3))
    _git("-C", str(bare3), "config", "extensions.worktreeConfig", "true")
    _git("-C", str(bare3), "config", "--unset", "core.bare")
    _git("-C", str(bare3), "config", "--worktree", "core.bare", "true")
    _plant(bare3.parent / ".local", marker)
    bare3_wt = base / "bare3-wt"
    _git("-C", str(bare3), "worktree", "add", "-q", str(bare3_wt), "HEAD", "--detach")

    held = main / ".local"
    cases = {
        "main": _case(main, held, held),
        "main-subdir": _case(main / "sub" / "dir", held, held),
        "worktree-no-local": _case(wt, held, held),
        "worktree-own-empty-local": _case(own, own / ".local"),
        "worktree-subdir": _case(wt / "sub" / "dir", held, held),
        "worktree-neither": _case(neither, neither / ".local"),
        "bare-worktree": _case(bare_wt, bare.parent / ".local", bare.parent / ".local"),
        "bare-worktree-own-empty-local": _case(bare_own, bare_own / ".local"),
        "submodule": _case(sub, sub / ".local", planted=(sub_planted,)),
        "submodule-worktree": _case(sub_wt, sub_wt / ".local", planted=(sub_planted,)),
        "separate-git-dir": _case(sep, sep / ".local", planted=(sep_planted,)),
        "separate-git-dir-worktree": _case(sep_wt, sep_wt / ".local", planted=(sep_planted,)),
        "dotgit-bare-worktree": _case(dotbare_wt, dotbare.parent / ".local", dotbare.parent / ".local"),
        "bare-worktreeconfig-worktree": _case(bare3_wt, bare3.parent / ".local", bare3.parent / ".local"),
        "plain": _case(other, other / ".local"),
    }
    # every case with a work tree gets a twin whose cwd is a subdirectory of it (worktree-subdir is wt's twin)
    for name, case in list(cases.items()):
        if name.endswith("-subdir") or name == "worktree-no-local":
            continue
        deep = case.cwd / "sub" / "dir"
        deep.mkdir(parents=True, exist_ok=True)
        cases[f"{name}-subdir"] = _case(deep, case.expected, *case.holders, planted=case.planted)
    return cases


def refusals(base: Path) -> dict[str, Path]:
    """Directories inside a repository that git refuses a work tree for: every reader must refuse them (#180)."""
    base = Path(base).resolve()
    return {
        "main/.git": base / "main" / ".git",
        "main/.git/objects": base / "main" / ".git" / "objects",
        "bare/repo.git": base / "bare" / "repo.git",
        "super/.git/modules/s": base / "super" / ".git" / "modules" / "s",
    }
