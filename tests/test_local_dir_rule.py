"""One ``.local/`` rule for every reader (#161): each reader answers the same directory as ``runfiles.local_dir``.

``READERS`` maps a reader's name to a callable ``(case, tmp_path) -> Path`` giving the ``.local`` directory it used. A new
reader is added to the table and is driven through every case of ``local_dir_fixtures``.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import local_dir_fixtures
import pytest

REPO = Path(__file__).resolve().parents[1]
REFRESHER = REPO / "issues" / "scripts" / "refresh_gh_projects.py"
ENV_CHECK = REPO / "environment" / "scripts" / "env_check.py"
REPO_STATE = REPO / "session" / "scripts" / "repo-state.sh"


def _resolver(case: local_dir_fixtures.Case, tmp_path: Path) -> Path:
    import runfiles

    return runfiles.local_dir(case.cwd, "")


def _env_check(case: local_dir_fixtures.Case, tmp_path: Path) -> Path:
    """The ``.local`` env_check looked in: named by the finding, or, with none, the one directory holding the file."""
    root = tmp_path / "thing"
    root.mkdir(parents=True, exist_ok=True)
    (root / ".claude-plugin").mkdir(exist_ok=True)
    (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "thing", "version": "1.0.0"}))
    (root / "requirements.json").write_text(
        json.dumps(
            {
                "requirements_version": "1.0.0",
                "plugin": "thing",
                "config": [{"path": ".local/thing.json", "scope": "repo", "required": True, "why": "x", "remedy": "y"}],
            }
        )
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    done = subprocess.run(
        [sys.executable, str(ENV_CHECK), "check", "--json", "--root", str(root)],
        cwd=case.cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    report = json.loads(done.stdout)
    if report["missing"]:
        detail = report["missing"][0]["detail"]
        assert detail.startswith("not found: "), detail
        return Path(detail.removeprefix("not found: ")).parent
    assert len(case.holders) == 1, "an ok finding is only unambiguous when one directory holds the file"
    return case.holders[0]


def _refresher(case: local_dir_fixtures.Case, tmp_path: Path) -> Path:
    """The directory of the cache path the refresher names on stderr; ``gh`` is a stub that always fails.

    The stub is a safety net: the rows never reach it, because their cache is ``{}`` and holds no entry to refresh;
    were it reached, a failure keeps the cached value and the cache stays untouched.
    """
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text("#!/bin/sh\nexit 1\n")
    gh.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["PATH"] = f"{bindir}{os.pathsep}{env.get('PATH', '')}"
    done = subprocess.run(
        [sys.executable, str(REFRESHER), "--verbose", "--cwd", str(case.cwd)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    named = re.search(r"^(\S.*?)/gh-projects\.json:", done.stderr, re.MULTILINE)
    assert named, done.stderr
    return Path(named.group(1))


def _repo_state(case: local_dir_fixtures.Case, tmp_path: Path) -> Path:
    """The directory whose ``state-checks.sh`` ``repo-state.sh`` ran: each fixture script prints ``LOCAL=<its directory>``.

    With no script to run the report says ``not configured``; that is only right when the expected directory has none.
    """
    gh = tmp_path / "gh"
    gh.write_text("#!/bin/sh\nexit 1\n")
    gh.chmod(0o755)
    home = tmp_path / "state-home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"XDG_STATE_HOME": str(home), "REPO_STATE_GH": str(gh)})
    done = subprocess.run(["bash", str(REPO_STATE)], cwd=case.cwd, env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    named = re.search(r"^LOCAL=(.+)$", done.stdout, re.MULTILINE)
    if named:
        return Path(named.group(1))
    assert "STATE-CHECKS: not configured" in done.stdout, done.stdout
    assert not (case.expected / "state-checks.sh").exists(), "a script was there but did not run"
    return case.expected


CASE_NAMES = [
    "main",
    "main-subdir",
    "worktree-no-local",
    "worktree-own-empty-local",
    "worktree-subdir",
    "worktree-neither",
    "bare-worktree",
]
READERS = {"resolver": _resolver, "env_check": _env_check, "refresher": _refresher, "repo_state": _repo_state}
# a reader that may rewrite its marker gets a fixture of its own, marked with its own file name
MARKERS = {"refresher": "gh-projects.json", "repo_state": "state-checks.sh"}
SCRIPT_BODY = '#!/bin/bash\necho "LOCAL=$(cd "$(dirname "$0")" && pwd -P)"\n'


@pytest.fixture(scope="module")
def cases(tmp_path_factory):
    return local_dir_fixtures.build(tmp_path_factory.mktemp("local-dir"))


@pytest.fixture(scope="module")
def marked_cases(tmp_path_factory):
    built = {
        reader: local_dir_fixtures.build(tmp_path_factory.mktemp(f"local-dir-{reader}"), marker)
        for reader, marker in MARKERS.items()
    }
    for case in built["repo_state"].values():
        for held in case.holders:
            (held / "state-checks.sh").write_text(SCRIPT_BODY)
    return built


@pytest.mark.parametrize("reader", sorted(READERS))
@pytest.mark.parametrize("name", CASE_NAMES)
def test_every_reader_follows_the_rule(cases, marked_cases, tmp_path, reader, name):
    case = marked_cases[reader][name] if reader in MARKERS else cases[name]
    assert READERS[reader](case, tmp_path) == case.expected
    if reader == "refresher" and name in ("worktree-neither", "bare-worktree"):
        assert not (case.cwd / ".local").exists(), "the refresher never creates .local/"


def test_the_fixture_is_what_it_claims(cases):
    assert set(cases) == set(CASE_NAMES)
    assert cases["worktree-no-local"].expected == cases["main"].expected
    assert cases["worktree-own-empty-local"].expected == cases["worktree-own-empty-local"].cwd / ".local"
    assert cases["worktree-neither"].expected == cases["worktree-neither"].cwd / ".local"
    assert cases["bare-worktree"].expected.parent.name == "bare"
