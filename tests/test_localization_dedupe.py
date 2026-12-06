"""The dedupe plan is a run file; the script reads one config at the top level (#156)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
import runfiles
from repobuilder import git_init

SCRIPT = Path(__file__).resolve().parents[1] / "localization" / "scripts" / "find_duplicate_localizations.py"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "localization"
CONFIG = {"locales_dir": "src/i18n", "master_locale": "en-US"}

MASTER = {
    "common": {"save": "Save"},
    "dialog": {"saveButton": "Save", "cancel": "Cancel", "Dismiss": "Cancel"},
    "toolbar": {"save": "Save", "title": "Hello"},
    "page": {"greeting": "Hello"},
    "tos": {"a": "Shared text"},
    "tos2": {"b": "Shared text"},
    "note": {"comment": "Ignored", "x": "Ignored"},
}

CASES = {
    "reference": (["--reference"], "dedupe-plan.txt", "dedupe-plan.reference.txt"),
    "legacy": ([], "dedupe-plan.txt", "dedupe-plan.legacy.txt"),
    "yaml": (["--reference", "--format", "yaml"], "dedupe-plan.yaml", "dedupe-plan.reference.yaml"),
}


def make_project(base: Path, *, config: dict | None = CONFIG, repo: bool = True) -> Path:
    base.mkdir(parents=True, exist_ok=True)
    if repo:
        git_init(base)
    if config is not None:
        (base / ".claude").mkdir(exist_ok=True)
        (base / ".claude" / "i18n.config.json").write_text(json.dumps(config), encoding="utf-8")
    locales = base / "src" / "i18n"
    locales.mkdir(parents=True, exist_ok=True)
    (locales / "en-US.json").write_text(json.dumps(MASTER, indent=2), encoding="utf-8")
    return base


def run_script(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args], cwd=cwd, capture_output=True, text=True, check=False, timeout=120
    )


def runs_root() -> Path:
    return Path(tempfile.gettempdir()) / f"estack-{os.getuid()}" / "runs"


def run_dirs() -> list[Path]:
    root = runs_root()
    return sorted(p for p in root.iterdir() if p.is_dir()) if root.is_dir() else []


def run_id_of(result: subprocess.CompletedProcess) -> str:
    match = re.search(r"^Run: (\S+)$", result.stdout, re.MULTILINE)
    assert match, result.stdout
    return match.group(1)


def snapshot(base: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(base)): p.read_bytes()
        for p in sorted(base.rglob("*"))
        if p.is_file() and ".git" not in p.parts
    }


def stray_plans(*dirs: Path) -> list[Path]:
    return [p for d in dirs for p in d.rglob("localization_dedup_plan*") if ".git" not in p.parts]


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_plan_is_a_run_file(tmp_path, case):
    flags, key, golden = CASES[case]
    project = make_project(tmp_path / "p")
    result = run_script(project, *flags)
    assert result.returncode == 0, result.stderr
    run_id = run_id_of(result)
    run = runfiles.load_run(run_id)
    plan = runfiles.sealed_path(run, key)
    assert plan.name == key.replace("dedupe-plan.", f"dedupe-plan.{run_id}.")
    assert plan.read_bytes() == (FIXTURES / golden).read_bytes()
    assert f"De-duplication plan saved to: {plan}" in result.stdout
    assert stray_plans(project, tmp_path) == []
    manifest = json.loads(next(plan.parent.glob("run.*.json")).read_text(encoding="utf-8"))
    assert manifest["opened_by"] == "localization:backfill"


def test_a_second_plan_in_one_run_is_refused_without_force(tmp_path):
    project = make_project(tmp_path / "p")
    first = run_script(project, "--reference")
    run_id = run_id_of(first)
    plan = runfiles.sealed_path(runfiles.load_run(run_id), "dedupe-plan.txt")
    before = plan.read_bytes()
    second = run_script(project, "--run", run_id)
    assert second.returncode == 2, second.stdout + second.stderr
    assert run_id in second.stderr and "--force" in second.stderr
    assert plan.read_bytes() == before
    assert len(run_dirs()) == 1


def test_force_replaces_the_plan(tmp_path):
    project = make_project(tmp_path / "p")
    run_id = run_id_of(run_script(project, "--reference"))
    plan = runfiles.sealed_path(runfiles.load_run(run_id), "dedupe-plan.txt")
    forced = run_script(project, "--run", run_id, "--force")
    assert forced.returncode == 0, forced.stderr
    assert plan.read_bytes() == (FIXTURES / "dedupe-plan.legacy.txt").read_bytes()
    assert len(run_dirs()) == 1


@pytest.mark.parametrize("flags", [["-o", "x"], ["--output", "x"], ["--out", "x"], ["--config", "x"], ["--conf", "x"]])
def test_removed_and_abbreviated_flags_are_rejected(tmp_path, flags):
    project = make_project(tmp_path / "p")
    before = snapshot(project)
    result = run_script(project, *flags)
    assert result.returncode == 2
    assert run_dirs() == []
    assert snapshot(project) == before


@pytest.mark.parametrize(
    "value", ["latest", "../x", "/abs/x", "", "20261206T141503Z-3fa9c1\n", "20261206T141503Z-3FA9C1"]
)
def test_run_value_is_validated_before_anything_is_read(tmp_path, value):
    project = make_project(tmp_path / "p")
    before = snapshot(project)
    entries = sorted(p.name for p in project.iterdir())
    result = run_script(project, "--run", value)
    assert result.returncode == 2, result.stdout + result.stderr
    assert run_dirs() == []
    assert sorted(p.name for p in project.iterdir()) == entries
    assert snapshot(project) == before


def test_a_run_of_another_project_is_refused(tmp_path):
    first = make_project(tmp_path / "one")
    second = make_project(tmp_path / "two")
    run_id = run_id_of(run_script(first))
    before = snapshot(second)
    result = run_script(second, "--run", run_id)
    assert result.returncode == 2
    assert str(first.resolve()) in result.stderr and str(second.resolve()) in result.stderr
    assert snapshot(second) == before


def test_file_argument_is_relative_to_the_top_level_and_kept_inside_it(tmp_path):
    project = make_project(tmp_path / "p", config=None)
    found = run_script(project / "src", "--file", "src/i18n/en-US.json", "--reference")
    assert found.returncode == 0, found.stderr
    assert (
        runfiles.sealed_path(runfiles.load_run(run_id_of(found)), "dedupe-plan.txt").read_bytes()
        == (FIXTURES / "dedupe-plan.reference.txt").read_bytes()
    )
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.json").write_text(json.dumps({"k": "v"}), encoding="utf-8")
    (project / "link").symlink_to(outside)
    runs_before = len(run_dirs())
    for value in ("../x.json", str(outside / "x.json"), "~/x.json", "link/x.json"):
        result = run_script(project, "--file", value)
        assert result.returncode == 2, (value, result.stdout, result.stderr)
        assert value in result.stderr
    assert len(run_dirs()) == runs_before
    assert run_script(project / "src", "--file", "i18n/en-US.json").returncode != 0


def test_dedupe_plan_file_in_the_config_is_rejected(tmp_path):
    project = make_project(tmp_path / "p", config={**CONFIG, "dedupe_plan_file": "plan.txt"})
    before = snapshot(project)
    result = run_script(project)
    assert result.returncode == 2
    for needle in ("dedupe_plan_file", "dedupe-plan.<run_id>.txt", "Remove the key"):
        assert needle in result.stderr
    assert run_dirs() == []
    assert snapshot(project) == before


def test_run_from_a_subdirectory_finds_the_config_at_the_top_level(tmp_path):
    project = make_project(tmp_path / "p")
    result = run_script(project / "src", "--reference")
    assert result.returncode == 0, result.stderr
    manifest = json.loads(next((runs_root() / run_id_of(result)).glob("run.*.json")).read_text(encoding="utf-8"))
    assert Path(manifest["target"]).resolve() == project.resolve()


def test_no_config_and_no_file_names_the_top_level(tmp_path):
    project = make_project(tmp_path / "p", config=None)
    result = run_script(project)
    assert result.returncode == 2
    assert str(project.resolve() / ".claude" / "i18n.config.json") in result.stderr
    assert run_dirs() == []


def test_an_unreadable_master_opens_no_run(tmp_path):
    project = make_project(tmp_path / "p")
    (project / "src" / "i18n" / "en-US.json").write_text("not json", encoding="utf-8")
    result = run_script(project)
    assert result.returncode != 0
    assert run_dirs() == []
