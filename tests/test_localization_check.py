"""check-i18n.py keeps originals in the run and reads one config at the top level (#156)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from repobuilder import git_init

SCRIPT = Path(__file__).resolve().parents[1] / "localization" / "scripts" / "check-i18n.py"
CONFIG = {"locales_dir": "src/i18n", "master_locale": "en-US"}

MASTER = {
    "b": "Bee",
    "a": "Ay",
    "nest": {"z": "Zed", "y": "Why"},
    "keep": "Same",
    "keep.comment": "should not be translated.",
}
DE = {"nest": {"y": "Warum"}, "b": "Biene", "a": "Ay", "extra": "x", "keep": "Same"}
FR = {"b": "Abeille", "a": "Ah", "nest": {"y": "Pourquoi", "z": "Zede"}, "keep": "Same"}


def dump(data: dict) -> str:
    return json.dumps(data, indent=4, ensure_ascii=False)  # deliberately not the script's indent


def make_project(base: Path, *, config: dict | None = CONFIG, repo: bool = True) -> Path:
    base.mkdir(parents=True, exist_ok=True)
    if repo:
        git_init(base)
    if config is not None:
        (base / ".claude").mkdir(exist_ok=True)
        (base / ".claude" / "i18n.config.json").write_text(json.dumps(config), encoding="utf-8")
    locales = base / "src" / "i18n"
    locales.mkdir(parents=True, exist_ok=True)
    (locales / "en-US.json").write_text(dump(MASTER), encoding="utf-8")
    (locales / "de-DE.json").write_text(dump(DE), encoding="utf-8")
    (locales / "fr-FR.json").write_text(dump(FR), encoding="utf-8")
    return base


def run_script(cwd: Path, *args: str, stdin: str = "") -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
        input=stdin,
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
    return {str(p.relative_to(base)): p.read_bytes() for p in sorted((base / "src").rglob("*.json"))}


def sorted_text(data: dict) -> str:
    def order(obj):
        if isinstance(obj, dict):
            return {k: order(v) for k, v in sorted(obj.items())}
        return obj

    return json.dumps(order(data), indent=2, ensure_ascii=False) + "\n"


def test_the_comparison_report_is_unchanged(tmp_path):
    project = make_project(tmp_path / "p")
    result = run_script(project, "-y")
    assert result.returncode == 0, result.stderr
    out = result.stdout
    for locale in ("de-DE", "fr-FR"):
        assert "src/i18n/en-US.json with " in out
        assert f"{locale}.json ===" in out
    assert "Keys present in" in out and "missing in" in out
    assert "  nest.z" in out  # missing in de
    assert "  extra" in out  # extra in de
    assert "Potentially untranslated" in out
    assert "No untranslated placeholders detected." in out  # fr: only the exempt key is equal
    assert "  a" in out  # de: "Ay" equals the master
    assert "  keep" not in out  # the .comment exemption
    locales = project / "src" / "i18n"
    assert (locales / "en-US.json").read_text(encoding="utf-8") == sorted_text(MASTER)
    assert (locales / "de-DE.json").read_text(encoding="utf-8") == sorted_text(DE)
    assert (locales / "fr-FR.json").read_text(encoding="utf-8") == sorted_text(FR)


def test_originals_are_copied_into_the_run(tmp_path):
    project = make_project(tmp_path / "p")
    before = snapshot(project)
    result = run_script(project, "-y")
    assert result.returncode == 0, result.stderr
    run_id = run_id_of(result)
    run_dir = runs_root() / run_id
    for name in ("en-US", "de-DE", "fr-FR"):
        original = run_dir / "work" / "analyze" / "src" / "i18n" / f"{name}.json"
        assert original.read_bytes() == before[f"src/i18n/{name}.json"]
    manifest = json.loads((run_dir / f"run.{run_id}.json").read_text(encoding="utf-8"))
    assert manifest["opened_by"] == "localization:analyze"
    assert Path(manifest["target"]).resolve() == project.resolve()
    assert not list(Path(tempfile.gettempdir()).glob("old-*"))


def test_a_second_pass_in_one_run_keeps_the_first_original(tmp_path):
    project = make_project(tmp_path / "p")
    before = snapshot(project)
    first = run_script(project, "-y")
    run_id = run_id_of(first)
    (project / "src" / "i18n" / "de-DE.json").write_text(dump({"b": "edited"}), encoding="utf-8")
    second = run_script(project, "-y", "--run", run_id)
    assert second.returncode == 0, second.stderr
    kept = runs_root() / run_id / "work" / "analyze" / "src" / "i18n" / "de-DE.json"
    assert kept.read_bytes() == before["src/i18n/de-DE.json"]
    assert len(run_dirs()) == 1


def test_two_files_with_one_base_name_keep_separate_originals(tmp_path):
    project = make_project(tmp_path / "p")
    (project / "a").mkdir()
    (project / "b").mkdir()
    (project / "a" / "en.json").write_text(dump({"q": "A"}), encoding="utf-8")
    (project / "b" / "en.json").write_text(dump({"q": "B"}), encoding="utf-8")
    result = run_script(project, "a/en.json", "--diff", "b/en.json", "-y")
    assert result.returncode == 0, result.stderr
    work = runs_root() / run_id_of(result) / "work" / "analyze"
    assert (work / "a" / "en.json").read_text(encoding="utf-8") == dump({"q": "A"})
    assert (work / "b" / "en.json").read_text(encoding="utf-8") == dump({"q": "B"})


def test_run_from_a_subdirectory_finds_the_config_at_the_top_level(tmp_path):
    project = make_project(tmp_path / "p")
    result = run_script(project / "src", "-y")
    assert result.returncode == 0, result.stderr
    assert (project / "src" / "i18n" / "de-DE.json").read_text(encoding="utf-8") == sorted_text(DE)
    manifest = json.loads(next((runs_root() / run_id_of(result)).glob("run.*.json")).read_text(encoding="utf-8"))
    assert Path(manifest["target"]).resolve() == project.resolve()


def test_a_config_below_the_top_level_is_not_used(tmp_path):
    project = make_project(tmp_path / "p", config=None)
    (project / "src" / ".claude").mkdir()
    (project / "src" / ".claude" / "i18n.config.json").write_text(json.dumps(CONFIG), encoding="utf-8")
    before = snapshot(project)
    result = run_script(project / "src", "-y")
    assert result.returncode == 2
    assert f"no .claude/i18n.config.json at {project.resolve()} (the repository top level)" in result.stderr
    assert str(project.resolve() / ".claude" / "i18n.config.json") in result.stderr
    assert str(project / "src") not in result.stderr
    assert snapshot(project) == before
    assert run_dirs() == []


def test_outside_a_repository_the_working_directory_is_the_project(tmp_path):
    project = make_project(tmp_path / "plain", repo=False)
    result = run_script(project, "-y")
    assert result.returncode == 0, result.stderr
    assert (project / "src" / "i18n" / "de-DE.json").read_text(encoding="utf-8") == sorted_text(DE)
    manifest = json.loads(next((runs_root() / run_id_of(result)).glob("run.*.json")).read_text(encoding="utf-8"))
    assert Path(manifest["target"]).resolve() == project.resolve()


def test_file_arguments_are_relative_to_the_top_level(tmp_path):
    project = make_project(tmp_path / "p", config=None)
    found = run_script(project / "src", "src/i18n/en-US.json", "--diff", "src/i18n/de-DE.json", "-y")
    assert found.returncode == 0, found.stderr
    assert "de-DE.json" in found.stdout
    before = snapshot(project)
    missing = run_script(project / "src", "i18n/en-US.json", "-y")
    assert missing.returncode == 1
    text = missing.stdout + missing.stderr
    assert str(project.resolve() / "i18n" / "en-US.json") in text
    assert f"paths are relative to {project.resolve()}" in text
    assert snapshot(project) == before


def test_a_diff_glob_expands_under_the_top_level(tmp_path):
    project = make_project(tmp_path / "p", config=None)
    result = run_script(project / "src", "src/i18n/en-US.json", "--diff", "src/i18n/*.json", "-y")
    assert result.returncode == 0, result.stderr
    assert "de-DE.json ===" in result.stdout and "fr-FR.json ===" in result.stdout
    assert (project / "src" / "i18n" / "fr-FR.json").read_text(encoding="utf-8") == sorted_text(FR)


@pytest.mark.parametrize("where", ["file", "diff"])
@pytest.mark.parametrize("kind", ["relative", "absolute", "home", "symlink"])
def test_a_file_argument_outside_the_repository_is_refused(tmp_path, where, kind):
    project = make_project(tmp_path / "p", config=None)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.json").write_text(dump({"k": "v"}), encoding="utf-8")
    value = {
        "relative": "../x.json",
        "absolute": str(outside / "x.json"),
        "home": "~/x.json",
        "symlink": "link/x.json",
    }[kind]
    if kind == "symlink":
        (project / "link").symlink_to(outside)
    master = "src/i18n/en-US.json"
    args = [value, "--diff", "src/i18n/de-DE.json"] if where == "file" else [master, "--diff", value]
    before = snapshot(project)
    result = run_script(project, *args, "-y")
    assert result.returncode == 2, result.stdout + result.stderr
    assert value in result.stderr
    assert run_dirs() == []
    assert snapshot(project) == before
    assert (outside / "x.json").read_text(encoding="utf-8") == dump({"k": "v"})


def test_locales_dir_outside_the_repository_is_refused(tmp_path):
    project = make_project(tmp_path / "p", config={"locales_dir": "../elsewhere", "master_locale": "en-US"})
    before = snapshot(project)
    result = run_script(project, "-y")
    assert result.returncode == 2
    assert "locales_dir" in result.stderr
    assert run_dirs() == []
    assert snapshot(project) == before


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("master_locale", "../../outside/secret"),
        ("master_locale", "sub/en-US"),
        ("master_locale", ""),
        ("file_extension", "../x"),
        ("file_extension", "json/.."),
    ],
)
def test_master_locale_and_file_extension_must_be_plain_names(tmp_path, key, value):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.json").write_text(dump({"k": "v"}), encoding="utf-8")
    project = make_project(tmp_path / "p", config={**CONFIG, key: value})
    before = snapshot(project)
    result = run_script(project, "-y")
    assert result.returncode == 2, result.stdout + result.stderr
    assert key in result.stderr
    assert run_dirs() == []
    assert snapshot(project) == before
    assert (outside / "secret.json").read_text(encoding="utf-8") == dump({"k": "v"})


def test_a_symlink_in_locales_dir_pointing_outside_is_refused(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "es-ES.json").write_text(dump({"k": "v"}), encoding="utf-8")
    project = make_project(tmp_path / "p")
    (project / "src" / "i18n" / "es-ES.json").symlink_to(outside / "es-ES.json")
    before = snapshot(project)
    result = run_script(project, "-y")
    assert result.returncode == 2, result.stdout + result.stderr
    assert "es-ES.json" in result.stderr
    assert run_dirs() == []
    assert (project / "src" / "i18n" / "es-ES.json").is_symlink()
    assert (outside / "es-ES.json").read_text(encoding="utf-8") == dump({"k": "v"})
    assert {k: v for k, v in snapshot(project).items() if "es-ES" not in k} == {
        k: v for k, v in before.items() if "es-ES" not in k
    }


@pytest.mark.parametrize("answer", ["n\n", ""])
def test_declining_the_overwrite_opens_no_run(tmp_path, answer):
    project = make_project(tmp_path / "p")
    before = snapshot(project)
    result = run_script(project, stdin=answer)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "Operation aborted" in result.stdout
    assert "Traceback" not in result.stderr
    assert run_dirs() == []
    assert snapshot(project) == before


def test_each_existing_diff_file_is_prompted_for_before_it_is_rewritten(tmp_path):
    project = make_project(tmp_path / "p")
    locales = project / "src" / "i18n"
    before = {name: (locales / name).read_bytes() for name in ("de-DE.json", "fr-FR.json")}
    result = run_script(
        project, "src/i18n/en-US.json", "--diff", "src/i18n/de-DE.json", "src/i18n/fr-FR.json", stdin="y\nn\ny\n"
    )
    assert result.stdout.count("Overwrite? (y/n)") == 3, result.stdout
    assert (locales / "en-US.json").read_text(encoding="utf-8") == sorted_text(MASTER)
    assert (locales / "de-DE.json").read_bytes() == before["de-DE.json"]  # declined
    assert (locales / "fr-FR.json").read_text(encoding="utf-8") == sorted_text(FR)  # accepted
    assert result.returncode == 1
    assert "Cannot overwrite" in result.stdout


def test_a_backup_never_creates_directories_through_a_planted_link(tmp_path):
    sys.path.insert(0, str(SCRIPT.parent))
    try:
        import i18n_files
        import runfiles
    finally:
        sys.path.remove(str(SCRIPT.parent))
    project = make_project(tmp_path / "p")
    root = project.resolve()
    run = runfiles.open_run(root, skill="localization:analyze")
    outside = tmp_path / "outside"
    outside.mkdir()
    (runfiles.scratch(run, "analyze") / "src").symlink_to(outside)
    with pytest.raises(i18n_files.I18nError, match="outside"):
        i18n_files.back_up(run, "analyze", root, root / "src" / "i18n" / "en-US.json")
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize("key", ["master_locale", "file_extension", "locales_dir"])
def test_a_nul_in_a_config_value_is_one_message_and_exit_2(tmp_path, key):
    project = make_project(tmp_path / "p", config={**CONFIG, key: "en\u0000x"})
    before = snapshot(project)
    result = run_script(project, "-y")
    assert result.returncode == 2, result.stdout + result.stderr
    assert "Traceback" not in result.stderr
    assert result.stderr.startswith("Error: ") and result.stderr.count("\n") == 1
    assert run_dirs() == []
    assert snapshot(project) == before


def test_a_failed_backup_leaves_no_partial_original(tmp_path):
    sys.path.insert(0, str(SCRIPT.parent))
    try:
        import i18n_files
        import runfiles
    finally:
        sys.path.remove(str(SCRIPT.parent))
    project = make_project(tmp_path / "p")
    root = project.resolve()
    run = runfiles.open_run(root, skill="localization:analyze")
    with pytest.raises(OSError):
        i18n_files.back_up(run, "analyze", root, root / "src" / "i18n" / "missing.json")
    copy = runfiles.scratch(run, "analyze") / "src" / "i18n" / "missing.json"
    assert not copy.exists()


def test_dedupe_plan_file_in_the_config_is_rejected(tmp_path):
    project = make_project(tmp_path / "p", config={**CONFIG, "dedupe_plan_file": "plan.txt"})
    before = snapshot(project)
    result = run_script(project, "-y")
    assert result.returncode == 2
    for needle in ("dedupe_plan_file", "dedupe-plan.<run_id>.txt", "Remove the key"):
        assert needle in result.stderr
    assert run_dirs() == []
    assert snapshot(project) == before


@pytest.mark.parametrize("flag", ["--config", "--conf"])
def test_removed_and_abbreviated_flags_are_rejected(tmp_path, flag):
    project = make_project(tmp_path / "p")
    before = snapshot(project)
    result = run_script(project, flag, "x", "-y")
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
    result = run_script(project, "-y", "--run", value)
    assert result.returncode == 2, result.stdout + result.stderr
    assert run_dirs() == []
    assert sorted(p.name for p in project.iterdir()) == entries
    assert snapshot(project) == before


def test_a_run_of_another_project_is_refused(tmp_path):
    first = make_project(tmp_path / "one")
    second = make_project(tmp_path / "two")
    run_id = run_id_of(run_script(first, "-y"))
    before = snapshot(second)
    result = run_script(second, "-y", "--run", run_id)
    assert result.returncode == 2
    assert str(first.resolve()) in result.stderr and str(second.resolve()) in result.stderr
    assert snapshot(second) == before


def test_dry_run_opens_no_run_and_writes_nothing(tmp_path):
    project = make_project(tmp_path / "p")
    before = snapshot(project)
    result = run_script(project, "-y", "--dry-run")
    assert result.returncode == 0, result.stderr
    assert "[DRY RUN]" in result.stdout
    assert "Run:" not in result.stdout
    assert run_dirs() == []
    assert snapshot(project) == before


def test_a_failed_invocation_opens_no_run(tmp_path):
    project = make_project(tmp_path / "p")
    (project / "src" / "i18n" / "en-US.json").write_text("not json", encoding="utf-8")
    before = snapshot(project)
    result = run_script(project, "-y")
    assert result.returncode == 1
    assert run_dirs() == []
    assert snapshot(project) == before


def test_no_config_message_names_the_top_level(tmp_path):
    project = make_project(tmp_path / "p", config=None)
    result = run_script(project, "-y")
    assert result.returncode == 2
    assert f"no .claude/i18n.config.json at {project.resolve()} (the repository top level)" in result.stderr


def test_a_config_missing_a_required_key_is_rejected(tmp_path):
    project = make_project(tmp_path / "p", config={"locales_dir": "src/i18n"})
    result = run_script(project, "-y")
    assert result.returncode == 2
    assert "master_locale" in result.stderr
    assert run_dirs() == []
