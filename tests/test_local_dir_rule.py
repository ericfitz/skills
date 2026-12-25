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

    The fixture plants a script at the expected directory in every case, so "not configured" is a wrong answer.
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
    assert named, done.stdout
    assert Path(named.group(1)) not in case.planted
    return Path(named.group(1))


SNIPPET = """\
if [ "$(git rev-parse --is-inside-work-tree 2>/dev/null)" = true ]; then
  top=$(git rev-parse --show-toplevel)
  LOCAL=$top/.local
  if [ ! -d "$LOCAL" ]; then
    gitdir=$(git rev-parse --path-format=absolute --git-dir)
    common=$(git rev-parse --path-format=absolute --git-common-dir)
    main=$(dirname "$common")/.local
    bare=$(git --git-dir="$common" rev-parse --is-bare-repository 2>/dev/null)
    if [ "$gitdir" != "$common" ] && [ -d "$main" ]; then
      if [ "$(basename "$common")" = .git ] || [ "$bare" = true ]; then LOCAL=$main; fi
    fi
  fi
elif git rev-parse --git-dir >/dev/null 2>&1; then
  echo "no work tree here ($PWD is inside .git/ or a bare repository); run from a checkout" >&2
  exit 1
else
  LOCAL=$PWD/.local
fi
"""
PHRASE = "main checkout's in a linked worktree that has none"
SNIPPET_FILES = [
    "environment/skills/init/SKILL.md",
    "issues/references/finding-the-tracker.md",
    "test-ui/skills/vrt/SKILL.md",
    "test-api-workflows/skills/init/SKILL.md",
    "test-api-workflows/skills/api-workflows/SKILL.md",
    "test-api-workflows/skills/arazzo/SKILL.md",
]
PHRASE_FILES = [
    "test-api-fuzzing/skills/init/SKILL.md",
    "test-integration/skills/chaos-plan/SKILL.md",
    "test-api-fuzzing/skills/api-fuzz/SKILL.md",
    "test-api-fuzzing/skills/analyze/SKILL.md",
    "test-api-fuzzing/skills/run/SKILL.md",
    "report/skills/project/SKILL.md",
]


def _run_snippet(cwd: Path) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    script = SNIPPET + 'printf %s "$LOCAL"'
    return subprocess.run(["bash", "-e", "-c", script], cwd=cwd, env=env, capture_output=True, text=True, timeout=60)


def _snippet(case: local_dir_fixtures.Case, tmp_path: Path) -> Path:
    """The lookup snippet the skills carry, run under ``bash -e``: it must exit 0 in every case."""
    done = _run_snippet(case.cwd)
    assert done.returncode == 0, done.stderr
    return Path(done.stdout)


CASE_NAMES = [
    "main",
    "main-subdir",
    "worktree-no-local",
    "worktree-own-empty-local",
    "worktree-subdir",
    "worktree-neither",
    "bare-worktree",
    "submodule",
    "submodule-worktree",
    "separate-git-dir",
    "separate-git-dir-worktree",
    "dotgit-bare-worktree",
    "bare-worktreeconfig-worktree",
    "plain",
    "worktree-own-empty-local-subdir",
    "worktree-neither-subdir",
    "bare-worktree-subdir",
    "submodule-subdir",
    "submodule-worktree-subdir",
    "separate-git-dir-subdir",
    "separate-git-dir-worktree-subdir",
    "dotgit-bare-worktree-subdir",
    "bare-worktreeconfig-worktree-subdir",
    "plain-subdir",
]
READERS = {
    "resolver": _resolver,
    "env_check": _env_check,
    "refresher": _refresher,
    "repo_state": _repo_state,
    "snippet": _snippet,
}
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
        # a script at every answer too, so a wrong root is seen in every case, not only where a holder sits
        for held in (*case.holders, *case.planted, case.expected):
            held.mkdir(parents=True, exist_ok=True)
            (held / "state-checks.sh").write_text(SCRIPT_BODY)
    return built


@pytest.mark.parametrize("reader", sorted(READERS))
@pytest.mark.parametrize("name", CASE_NAMES)
def test_every_reader_follows_the_rule(cases, marked_cases, tmp_path, reader, name):
    case = marked_cases[reader][name] if reader in MARKERS else cases[name]
    answered = READERS[reader](case, tmp_path)
    assert answered == case.expected
    assert answered not in case.planted, "answered a directory that must never be answered"
    if reader == "refresher" and name.split("-subdir")[0] in ("worktree-neither", "bare-worktree", "plain"):
        top = case.cwd.parents[1] if name.endswith("-subdir") else case.cwd
        for made in (case.cwd / ".local", top / ".local"):
            assert not made.exists(), f"the refresher never creates .local/ ({made})"


def test_the_fixture_is_what_it_claims(cases):
    assert set(cases) == set(CASE_NAMES)
    assert len(CASE_NAMES) == 24
    assert cases["plain"].expected == cases["plain"].cwd / ".local"
    for name, case in cases.items():
        if name.endswith("-subdir"):
            twin = cases[name.removesuffix("-subdir")] if name != "worktree-subdir" else cases["worktree-no-local"]
            assert case.cwd == twin.cwd / "sub" / "dir", name
            assert case.expected == twin.expected, name
    assert cases["worktree-no-local"].expected == cases["main"].expected
    assert cases["worktree-own-empty-local"].expected == cases["worktree-own-empty-local"].cwd / ".local"
    assert cases["worktree-neither"].expected == cases["worktree-neither"].cwd / ".local"
    assert cases["bare-worktree"].expected.parent.name == "bare"
    for name in ("submodule", "submodule-worktree", "separate-git-dir", "separate-git-dir-worktree"):
        assert cases[name].expected == cases[name].cwd / ".local", name
        assert cases[name].planted, name
    assert cases["dotgit-bare-worktree"].expected.parent.name == "dotbare"
    assert cases["bare-worktreeconfig-worktree"].expected.parent.name == "bare3"


def test_the_resolver_bounds_a_hanging_git(tmp_path, monkeypatch):
    import runfiles

    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "git").write_text("#!/bin/sh\nsleep 30\n")
    (fake / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setattr(runfiles, "GIT_TIMEOUT", 0.5)
    with pytest.raises(
        runfiles.RunFilesError, match=r"git rev-parse --is-inside-work-tree.*" + re.escape(str(tmp_path))
    ):
        runfiles.local_dir(tmp_path, "")


def test_the_snippet_outside_a_repository_names_the_working_directory(tmp_path):
    done = _run_snippet(tmp_path)
    assert done.returncode == 0, done.stderr
    assert Path(done.stdout) == tmp_path / ".local"


def test_the_resolver_outside_a_repository_names_the_working_directory(tmp_path):
    import runfiles

    assert runfiles.local_dir(tmp_path, "") == tmp_path / ".local"


def _refusal_dirs(cases) -> dict[str, Path]:
    return local_dir_fixtures.refusals(cases["main"].cwd.parent)


REFUSAL_NAMES = ["main/.git", "main/.git/objects", "bare/repo.git", "super/.git/modules/s"]


def _clean_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _tree(path: Path) -> set[Path]:
    return set(path.rglob("*"))


@pytest.mark.parametrize("refusal", REFUSAL_NAMES)
def test_the_fixture_has_every_refusal_directory(cases, refusal):
    assert set(_refusal_dirs(cases)) == set(REFUSAL_NAMES)
    assert _refusal_dirs(cases)[refusal].is_dir()


@pytest.mark.parametrize("refusal", REFUSAL_NAMES)
def test_the_resolver_refuses_where_there_is_no_work_tree(cases, refusal):
    import runfiles

    with pytest.raises(runfiles.RunFilesError, match="no work tree"):
        runfiles.local_dir(_refusal_dirs(cases)[refusal], "")


@pytest.mark.parametrize("refusal", REFUSAL_NAMES)
def test_the_snippet_refuses_where_there_is_no_work_tree(cases, refusal):
    done = _run_snippet(_refusal_dirs(cases)[refusal])
    assert done.returncode == 1
    assert "no work tree" in done.stderr
    assert done.stdout == ""


@pytest.mark.parametrize("name", SNIPPET_FILES)
@pytest.mark.parametrize("refusal", REFUSAL_NAMES)
def test_each_shipped_block_refuses_where_there_is_no_work_tree(cases, tmp_path, name, refusal):
    target = _refusal_dirs(cases)[refusal]
    block = _shipped_block(name)
    cwd = target
    if name in CD_FILES:
        block = block.replace("<path>", str(target))
        cwd = tmp_path
    done = subprocess.run(["bash", "-e", "-c", block], cwd=cwd, env=_clean_env(), capture_output=True, text=True)
    assert done.returncode == 1, done.stdout
    assert "no work tree" in done.stderr
    assert done.stdout == ""


@pytest.mark.parametrize("refusal", REFUSAL_NAMES)
def test_env_check_refuses_where_there_is_no_work_tree(cases, tmp_path, refusal):
    case = local_dir_fixtures.Case(_refusal_dirs(cases)[refusal], Path("/unused"))
    root = tmp_path / "thing"
    (root / ".claude-plugin").mkdir(parents=True)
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
    done = subprocess.run(
        [sys.executable, str(ENV_CHECK), "check", "--json", "--root", str(root)],
        cwd=case.cwd,
        env=_clean_env(),
        capture_output=True,
        text=True,
        timeout=60,
    )
    report = json.loads(done.stdout)
    findings = [f for key in report if isinstance(report[key], list) for f in report[key] if isinstance(f, dict)]
    details = [f.get("detail", "") for f in findings if "thing.json" in json.dumps(f)]
    assert details, done.stdout
    assert all(d.startswith("no work tree here") for d in details), details


@pytest.mark.parametrize("refusal", REFUSAL_NAMES)
def test_the_refresher_refuses_quietly_where_there_is_no_work_tree(cases, tmp_path, refusal):
    target = _refusal_dirs(cases)[refusal]
    before = _tree(target)
    done = subprocess.run(
        [sys.executable, str(REFRESHER), "--verbose", "--cwd", str(target)],
        env=_clean_env(),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert "no work tree" in done.stderr
    assert _tree(target) == before, "the refresher created a file"


@pytest.mark.parametrize("refusal", REFUSAL_NAMES)
def test_repo_state_refuses_where_there_is_no_work_tree(cases, refusal):
    done = subprocess.run(
        ["bash", str(REPO_STATE)],
        cwd=_refusal_dirs(cases)[refusal],
        env=_clean_env(),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 2, done.stdout
    assert "no work tree" in done.stderr


def _snippets_in(text: str) -> list[str]:
    """Every snippet in a skill file, as the file carries it with the common indentation removed."""
    lines = text.splitlines()
    found = []
    for start, line in enumerate(lines):
        if line.lstrip().startswith('if [ "$(git rev-parse --is-inside-work-tree'):
            indent = line[: len(line) - len(line.lstrip())]
            for end in range(start + 1, len(lines)):
                if lines[end] == f"{indent}fi":
                    block = lines[start : end + 1]
                    margin = min(len(b) - len(b.lstrip()) for b in block if b.strip())
                    found.append("\n".join(b[margin:] for b in block) + "\n")
                    break
            else:
                found.append("")
    return found


@pytest.mark.parametrize("name", SNIPPET_FILES)
def test_the_lookup_snippet_is_identical_everywhere(name):
    found = _snippets_in((REPO / name).read_text(encoding="utf-8"))
    assert found
    assert all(each == SNIPPET for each in found)


PRINT_LINE = "printf '%s\\n' \"$LOCAL\"\n"
CD_LINE = 'cd "<path>" || exit 1   # only when path is given\n'
BLOCK_PLAIN = "(\n" + SNIPPET + PRINT_LINE + ")\n"
BLOCK_WITH_CD = "(\n" + CD_LINE + SNIPPET + PRINT_LINE + ")\n"
CD_FILES = [name for name in SNIPPET_FILES if name.startswith("test-api-workflows/")]
PLAIN_FILES = [name for name in SNIPPET_FILES if name not in CD_FILES]


def _blocks_in(text: str) -> list[str]:
    """Every wrapped block in a skill file, from its ``(`` line to its ``)`` line, common indentation removed."""
    lines = text.splitlines()
    found = []
    for start, line in enumerate(lines):
        if line.strip() == "(":
            for end in range(start + 1, len(lines)):
                if lines[end].strip() == ")":
                    block = lines[start : end + 1]
                    margin = min(len(b) - len(b.lstrip()) for b in block if b.strip())
                    found.append("\n".join(b[margin:] for b in block) + "\n")
                    break
            else:
                found.append("")
    return found


def _shipped_block(name: str) -> str:
    found = _blocks_in((REPO / name).read_text(encoding="utf-8"))
    assert len(found) == 1, f"{name} must carry exactly one wrapped block, found {len(found)}"
    return found[0]


@pytest.mark.parametrize("name", PLAIN_FILES)
def test_the_whole_shipped_block_is_pinned(name):
    assert _shipped_block(name) == BLOCK_PLAIN


@pytest.mark.parametrize("name", CD_FILES)
def test_the_whole_shipped_block_with_cd_is_pinned(name):
    assert _shipped_block(name) == BLOCK_WITH_CD


@pytest.mark.parametrize("name", SNIPPET_FILES)
@pytest.mark.parametrize("case_name", CASE_NAMES)
def test_the_shipped_block_prints_the_expected_path(cases, tmp_path, name, case_name):
    """Run the block exactly as the skill carries it, under ``bash -e``, and compare what it prints."""
    case = cases[case_name]
    block = _shipped_block(name)
    cwd = case.cwd
    if name in CD_FILES:
        assert 'cd "<path>"' in block
        block = block.replace("<path>", str(case.cwd))
        cwd = tmp_path  # outside any repository: only the cd line can find the target
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    done = subprocess.run(["bash", "-e", "-c", block], cwd=cwd, env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert Path(done.stdout.strip()) == case.expected


def _collapsed(text: str) -> str:
    return " ".join(text.split())


@pytest.mark.parametrize("name", PHRASE_FILES)
def test_prose_that_names_a_script_lookup_states_the_rule(name):
    assert PHRASE in _collapsed((REPO / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", SNIPPET_FILES + PHRASE_FILES)
def test_no_skill_says_walk_up(name):
    text = (REPO / name).read_text(encoding="utf-8")
    assert not re.search(r"walk(ed)? up from", _collapsed(text))


LEAD_IN = "When a linked worktree has none"
LOOSE = re.compile(
    r"in the project root|the repository's top level|at the git top level|at the top level|repository root|repo root",
    re.IGNORECASE,
)


@pytest.mark.parametrize("name", SNIPPET_FILES + PHRASE_FILES)
def test_a_place_for_dot_local_comes_with_the_phrase(name):
    """A paragraph that places ``.local/`` at the project root or top level states the rule in the same paragraph."""
    text = (REPO / name).read_text(encoding="utf-8")
    bad = [
        _collapsed(p)[:60]
        for p in re.split(r"\n\s*\n", text)
        if LOOSE.search(_collapsed(p))
        and ".local" in p
        and PHRASE not in _collapsed(p)
        and LEAD_IN not in _collapsed(p)
    ]
    assert not bad


RESOLVER_COPIES = [
    f"{plugin}/scripts/runfiles.py"
    for plugin in (
        "dependencies",
        "discover",
        "localization",
        "report",
        "test-api-fuzzing",
        "test-api-workflows",
        "test-integration",
    )
]
READERS_BY_FILE = {
    "scripts/runfiles.py": "the resolver, the reference",
    **dict.fromkeys(RESOLVER_COPIES, "generated copy of the resolver"),
    "environment/scripts/env_check.py": "applies the rule to a repo-scope .local path",
    "issues/scripts/refresh_gh_projects.py": "finds the project cache by the rule",
    "environment/skills/init/SKILL.md": "prose reader and writer, carries the snippet",
    "issues/references/finding-the-tracker.md": "prose reader, carries the snippet",
    "issues/skills/backlog/SKILL.md": "prose reader, follows finding-the-tracker.md",
    "issues/skills/create-issue/SKILL.md": "prose reader, follows finding-the-tracker.md",
    "test-ui/skills/vrt/SKILL.md": "prose reader, carries the snippet",
    "test-api-workflows/skills/init/SKILL.md": "prose reader and writer, carries the snippet",
    "test-api-workflows/skills/api-workflows/SKILL.md": "prose check, carries the snippet",
    "test-api-workflows/skills/arazzo/SKILL.md": "prose check, carries the snippet",
    "session/scripts/repo-state.sh": "finds state-checks.sh by the whole-directory rule",
    "session/skills/go/SKILL.md": "describes state-checks.sh, follows repo-state.sh",
    "test-api-fuzzing/scripts/cats_tool.py": "finds the config through local_dir",
    "test-api-fuzzing/scripts/catslib/config.py": "derives the results directory from the config's .local",
    "test-api-fuzzing/scripts/catslib/results.py": "finds the results through local_dir",
    "test-api-workflows/scripts/arazzo_lint.py": "finds the config through local_dir",
    "test-api-fuzzing/skills/init/SKILL.md": "prose reader, carries the phrase",
    "test-api-fuzzing/skills/api-fuzz/SKILL.md": "prose reader, carries the phrase",
    "test-api-fuzzing/skills/analyze/SKILL.md": "prose reader, carries the phrase",
    "test-api-fuzzing/skills/run/SKILL.md": "prose reader, carries the phrase",
    "test-integration/skills/chaos-plan/SKILL.md": "prose reader, carries the phrase",
    "report/skills/project/SKILL.md": "prose reader (the chaos plan), carries the phrase",
}
NOT_READERS = {
    ".claude-plugin/marketplace.json": "description",
    ".gitignore": "ignore entry",
    "CLAUDE.md": "description",
    "README.md": "description",
    "environment/references/contracts/issue-tracker.schema.json": "description",
    "environment/references/requirements.schema.json": "description",
    "environment/skills/check/SKILL.md": "describes how env_check.py looks up a repo-scope path",
    "git/scripts/cleanuplib/classify.py": "inv.local is the inventory's dict of local branches",
    "scripts/install.sh": "comment",
    "session/scripts/apply-title.sh": "XDG state home, ~/.local/state",
    "session/scripts/handoff-hint.sh": "XDG state home, ~/.local/state",
    "session/scripts/idle-handoff.sh": "XDG state home, ~/.local/state",
    "discover/references/running-discovery.md": "describes a path a script resolves",
    "test-integration/skills/integration-test-plan/SKILL.md": "describes a path a script resolves",
    "test-api-fuzzing/skills/report/SKILL.md": "describes a path a script resolves",
    "report/scripts/project_report.py": "docstring and help text; resolves through local_dir",
    "test-integration/scripts/chaos_plan.py": "docstring and help text; resolves through local_dir",
    "test-integration/scripts/chaos_report.py": "docstring and help text; resolves through local_dir",
    **{
        f"{plugin}/requirements.json": "declares a path; env_check.py reads it"
        for plugin in (
            "issues",
            "report",
            "session",
            "test-api-fuzzing",
            "test-api-workflows",
            "test-integration",
            "test-ui",
        )
    },
}


def test_every_file_naming_dot_local_is_accounted_for():
    tracked = subprocess.run(
        ["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    naming = [
        f
        for f in tracked
        if not f.startswith(("docs/", "tests/"))
        and (REPO / f).is_file()
        and re.search(r"\.local\b", (REPO / f).read_text(encoding="utf-8", errors="ignore"))
    ]
    assert not set(READERS_BY_FILE) & set(NOT_READERS)
    unaccounted = [f for f in naming if f not in READERS_BY_FILE and f not in NOT_READERS]
    assert not unaccounted, f"name .local/ but are in neither READERS_BY_FILE nor NOT_READERS: {unaccounted}"
    stale = [f for f in [*READERS_BY_FILE, *NOT_READERS] if f not in naming]
    assert not stale, f"listed but no longer name .local/: {stale}"


HANDOFF_HINT = REPO / "session" / "scripts" / "handoff-hint.sh"


def _hints(cwd: Path, tmp_path: Path) -> bool:
    env = {**_clean_env(), "XDG_STATE_HOME": str(tmp_path / "state")}
    done = subprocess.run(
        ["bash", str(HANDOFF_HINT)],
        input=json.dumps({"source": "startup", "cwd": str(cwd)}),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return "HANDOFF.md exists" in done.stdout


@pytest.mark.parametrize("name", CASE_NAMES)
def test_handoff_hint_looks_where_the_rule_says(cases, tmp_path, name):
    """HANDOFF.md follows the .local/ rule (#188): found beside the answered directory, never beside a planted one."""
    case = cases[name]
    for held, want in [(case.expected.parent, True), *[(p.parent, False) for p in case.planted]]:
        marker = held / "HANDOFF.md"
        marker.write_text("x")
        try:
            assert _hints(case.cwd, tmp_path) is want, f"{marker} should{'' if want else ' not'} be found"
        finally:
            marker.unlink()


@pytest.mark.parametrize("refusal", REFUSAL_NAMES)
def test_handoff_hint_is_silent_where_there_is_no_work_tree(cases, tmp_path, refusal):
    assert _hints(_refusal_dirs(cases)[refusal], tmp_path) is False
