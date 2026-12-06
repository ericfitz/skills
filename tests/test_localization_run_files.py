"""The localization plugin end to end in one run, from a subdirectory of the project (#156)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from repobuilder import git_commit_all, git_init

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "localization" / "scripts"
CONFIG = {"locales_dir": "src/i18n", "master_locale": "en-US"}
MASTER = {"b": "Bee", "a": "Ay", "dialog": {"save": "Save", "ok": "Save"}, "title": "Hello", "greeting": "Hello"}
DE = {"title": "Hallo", "b": "Biene", "a": "Ay", "dialog": {"save": "Speichern", "ok": "Speichern"}}
FR = {"b": "Abeille", "a": "Ah", "title": "Bonjour"}


def make_project(base: Path) -> Path:
    git_init(base)
    (base / ".claude").mkdir()
    (base / ".claude" / "i18n.config.json").write_text(json.dumps(CONFIG), encoding="utf-8")
    locales = base / "src" / "i18n"
    locales.mkdir(parents=True)
    for name, data in (("en-US", MASTER), ("de-DE", DE), ("fr-FR", FR)):
        (locales / f"{name}.json").write_text(json.dumps(data, indent=4), encoding="utf-8")
    git_commit_all(base)
    return base


def run(cwd: Path, script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / script), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


def porcelain(project: Path) -> list[str]:
    done = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=project,
        capture_output=True,
        text=True,
        check=True,
    )
    return sorted(done.stdout.splitlines())


def test_the_whole_plugin_works_in_one_run_from_a_subdirectory(tmp_path):
    project = make_project(tmp_path / "p")
    src = project / "src"
    locales = project / "src" / "i18n"
    before = {p.name: p.read_bytes() for p in locales.glob("*.json")}

    opened = run(src, "runfiles.py", "open", "--skill", "localization:backfill")
    assert opened.returncode == 0, opened.stderr
    run_id = json.loads(opened.stdout)["run_id"]
    run_dir = Path(tempfile.gettempdir()) / f"estack-{os.getuid()}" / "runs" / run_id

    steps = [
        ("find_duplicate_localizations.py", "--run", run_id, "--skippolicy", "--reference"),
        ("check-i18n.py", "--run", run_id, "-y"),
        ("find_duplicate_localizations.py", "--run", run_id, "--skippolicy", "--reference", "--force"),
        ("check-i18n.py", "--run", run_id, "-y"),
    ]
    for step in steps:
        done = run(src, *step)
        assert done.returncode == 0, f"{step}: {done.stdout}{done.stderr}"

    assert sorted(p.name for p in run_dir.iterdir()) == [
        f"dedupe-plan.{run_id}.txt",
        f"plugin.localization.{run_id}.json",
        f"run.{run_id}.json",
        "work",
    ]
    assert sorted(p.name for p in (run_dir / "work").iterdir()) == ["analyze"]
    kept = run_dir / "work" / "analyze" / "src" / "i18n"
    assert {p.name: p.read_bytes() for p in kept.glob("*.json")} == before

    assert porcelain(project) == [f" M src/i18n/{n}.json" for n in ("de-DE", "en-US", "fr-FR")]
    assert sorted(p.name for p in src.iterdir()) == ["i18n"]
    assert sorted(p.name for p in Path(tempfile.gettempdir()).iterdir()) == [f"estack-{os.getuid()}"]


def test_both_scripts_refuse_another_projects_run(tmp_path):
    first = make_project(tmp_path / "one")
    second = make_project(tmp_path / "two")
    opened = run(second, "runfiles.py", "open", "--skill", "localization:backfill")
    run_id = json.loads(opened.stdout)["run_id"]
    before = {p.name: p.read_bytes() for p in (first / "src" / "i18n").glob("*.json")}
    for script, extra in (("find_duplicate_localizations.py", ()), ("check-i18n.py", ("-y",))):
        done = run(first / "src", script, "--run", run_id, *extra)
        assert done.returncode == 2, f"{script}: {done.stdout}{done.stderr}"
        assert run_id in done.stderr
    assert {p.name: p.read_bytes() for p in (first / "src" / "i18n").glob("*.json")} == before
    assert porcelain(first) == []
