"""One fixture repository and one way to run plugin scripts, for the stage-by-stage chain test (#156)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from repobuilder import git_commit_all, git_init
from resilience_fixtures import build_fixture

REPO = Path(__file__).resolve().parents[1]


def target(tmp_path) -> Path:
    """The repository every stage of the chain works on: the resilience fixture, committed in a git repository."""
    root = git_init(build_fixture(Path(tmp_path) / "target"))
    git_commit_all(root)
    return root.resolve()


def elsewhere(tmp_path) -> Path:
    """A working directory unrelated to the target and to the run root."""
    path = Path(tmp_path) / "elsewhere"
    path.mkdir(exist_ok=True)
    return path


def script(plugin: str, name: str, *args, cwd) -> subprocess.CompletedProcess:
    """Run ``<plugin>/scripts/<name>`` with the current interpreter from ``cwd``; the environment carries TMPDIR."""
    return subprocess.run(
        [sys.executable, str(REPO / plugin / "scripts" / name), *map(str, args)],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def open_run(target_path, cwd, *extra, skill="discover:synthesize") -> dict:
    """``runfiles.py open`` for ``target_path``; returns the JSON it printed."""
    done = script("discover", "runfiles.py", "open", target_path, "--skill", skill, *extra, cwd=cwd)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)
