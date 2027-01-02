"""The plugin copies of the resolver are generated and identical (#156)."""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GENERATOR = ROOT / "scripts" / "gen_runfiles.py"
CANONICAL = ROOT / "scripts" / "runfiles.py"
FILES = ["runfiles.py", "runshapes.json", "runtables.py"]


def _plugins() -> tuple[str, ...]:
    spec = importlib.util.spec_from_file_location("gen_runfiles_for_test", GENERATOR)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.PLUGINS


PLUGINS = _plugins()


def generate(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(GENERATOR), *args], capture_output=True, text=True, check=False)


def fake_repo(tmp_path: Path) -> Path:
    (tmp_path / "scripts").mkdir()
    for name in ("runfiles.py", "runtables.py"):
        (tmp_path / "scripts" / name).write_bytes((ROOT / "scripts" / name).read_bytes())
    for schemas in [ROOT / "scripts" / "run-schemas", *ROOT.glob("*/references/contracts")]:
        shutil.copytree(schemas, tmp_path / schemas.relative_to(ROOT))
    for plugin in PLUGINS:
        (tmp_path / plugin / "scripts").mkdir(parents=True, exist_ok=True)
    return tmp_path


def snapshot(repo: Path) -> dict[str, tuple[bytes, int]]:
    return {str(p.relative_to(repo)): (p.read_bytes(), p.stat().st_mtime_ns) for p in repo.rglob("*") if p.is_file()}


@pytest.mark.parametrize("plugin", PLUGINS)
def test_every_copy_is_byte_identical(plugin):
    assert (ROOT / plugin / "scripts" / "runfiles.py").read_bytes() == CANONICAL.read_bytes()


def test_check_names_a_stale_and_a_missing_copy(tmp_path):
    repo = fake_repo(tmp_path)
    assert generate("--repo", str(repo)).returncode == 0
    (repo / "discover/scripts/runfiles.py").write_text("# edited\n", encoding="utf-8")
    (repo / "report/scripts/runfiles.py").unlink()
    before = snapshot(repo)
    done = generate("--check", "--repo", str(repo))
    assert done.returncode == 1
    assert "discover/scripts/runfiles.py" in done.stderr and "report/scripts/runfiles.py" in done.stderr
    assert "test-integration/scripts/runfiles.py" not in done.stderr
    assert snapshot(repo) == before


def test_check_fails_when_the_canonical_module_is_missing(tmp_path):
    done = generate("--check", "--repo", str(tmp_path))
    assert done.returncode != 0 and "canonical" in done.stderr


def test_generating_fails_naming_a_plugin_directory_that_is_missing(tmp_path):
    repo = fake_repo(tmp_path)
    (repo / "report/scripts").rmdir()
    done = generate("--repo", str(repo))
    assert done.returncode != 0 and "report" in done.stderr


def test_generating_twice_changes_nothing(tmp_path):
    repo = fake_repo(tmp_path)
    assert generate("--repo", str(repo)).returncode == 0
    first = snapshot(repo)
    assert all(first[f"{p}/scripts/runfiles.py"][0] == CANONICAL.read_bytes() for p in PLUGINS)
    done = generate("--repo", str(repo))
    assert done.returncode == 0 and "wrote" not in done.stdout
    assert snapshot(repo) == first
    assert generate("--check", "--repo", str(repo)).returncode == 0


@pytest.mark.parametrize("plugin", PLUGINS)
def test_a_copy_learns_its_plugin_from_the_manifest_above_scripts(plugin, tmp_path):
    env = {**os.environ, "TMPDIR": str(tmp_path)}
    done = subprocess.run(
        [sys.executable, str(ROOT / plugin / "scripts" / "runfiles.py"), "open", "--skill", f"{plugin}:probe"],
        capture_output=True,
        text=True,
        check=False,
        cwd=ROOT,
        env=env,
    )
    assert done.returncode == 0, done.stderr
    records = list(tmp_path.glob(f"estack-*/runs/*/plugin.{plugin}.*.json"))
    assert len(records) == 1, done.stdout
    body = json.loads(records[0].read_text(encoding="utf-8"))
    assert body["plugin"] == plugin
    assert Path(body["contracts_dir"]) == ROOT / plugin / "references" / "contracts"


@pytest.mark.parametrize("module", ["runfiles.py", "runtables.py"])
def test_the_module_imports_only_the_standard_library(module):
    tree = ast.parse((ROOT / "scripts" / module).read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "a relative import is not standard library"
            names.add((node.module or "").split(".")[0])
    assert names and names <= set(sys.stdlib_module_names) | {"runtables"}, names - set(sys.stdlib_module_names)


def test_no_plugin_script_declares_the_id_format_or_composes_a_run_path():
    id_pattern = re.compile(r"\[0-9\]\{8\}T|T\[0-9\]\{6\}Z|%Y%m%dT%H%M%SZ")
    runs_segment = re.compile(r"""["']runs["']""")
    offenders = []
    for plugin in PLUGINS:
        for path in sorted((ROOT / plugin).rglob("*.py")):
            if path.name == "runfiles.py":
                continue
            text = path.read_text(encoding="utf-8")
            if id_pattern.search(text) or "estack-" in text or runs_segment.search(text):
                offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []


def test_the_copies_are_the_seven_that_need_one():
    assert set(PLUGINS) == {
        "discover",
        "test-integration",
        "report",
        "test-api-workflows",
        "test-api-fuzzing",
        "dependencies",
        "localization",
    }


def test_a_copy_that_is_a_directory_is_named_by_check_and_generation(tmp_path):
    repo = fake_repo(tmp_path)
    (repo / "report/scripts/runfiles.py").mkdir()
    checked = generate("--check", "--repo", str(repo))
    assert checked.returncode == 1 and "report/scripts/runfiles.py: is not a regular file" in checked.stderr
    done = generate("--repo", str(repo))
    assert done.returncode != 0
    assert "is not a regular file" in done.stderr and "Traceback" not in done.stderr
    assert (repo / "report/scripts/runfiles.py").is_dir()


def test_a_copy_that_is_a_symlink_is_named_and_never_written_through(tmp_path):
    repo = fake_repo(tmp_path)
    real = tmp_path / "elsewhere.py"
    real.write_text("# not the resolver\n", encoding="utf-8")
    link = repo / "report/scripts/runfiles.py"
    link.symlink_to(real)
    checked = generate("--check", "--repo", str(repo))
    assert checked.returncode == 1 and "report/scripts/runfiles.py: is a symlink" in checked.stderr
    done = generate("--repo", str(repo))
    assert done.returncode != 0
    assert "is a symlink" in done.stderr and "Traceback" not in done.stderr
    assert link.is_symlink() and real.read_text(encoding="utf-8") == "# not the resolver\n"


def test_a_symlink_to_the_canonical_file_is_still_a_problem(tmp_path):
    repo = fake_repo(tmp_path)
    (repo / "report/scripts/runfiles.py").symlink_to(repo / "scripts" / "runfiles.py")
    checked = generate("--check", "--repo", str(repo))
    assert checked.returncode == 1 and "is a symlink" in checked.stderr


def test_generation_leaves_no_staged_file_beside_a_copy(tmp_path):
    repo = fake_repo(tmp_path)
    assert generate("--repo", str(repo)).returncode == 0
    for plugin in PLUGINS:
        assert sorted(p.name for p in (repo / plugin / "scripts").iterdir()) == FILES
    again = generate("--repo", str(repo))
    assert again.returncode == 0 and again.stdout == "" and again.stderr == ""


def test_a_failed_replace_leaves_the_copy_untouched_and_no_staged_file(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("gen_runfiles_inproc", GENERATOR)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    target = tmp_path / "runfiles.py"
    target.write_bytes(b"old\n")

    def boom(src, dst):
        raise OSError("replace refused")

    monkeypatch.setattr(module.os, "replace", boom)
    with pytest.raises(OSError, match="replace refused"):
        module._write_atomically(target, b"new\n")
    assert target.read_bytes() == b"old\n"
    assert [p.name for p in tmp_path.iterdir()] == ["runfiles.py"]


def _module():
    spec = importlib.util.spec_from_file_location("gen_runfiles_inproc", GENERATOR)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("mode", [0o600, 0o755])
def test_a_rewritten_copy_keeps_the_mode_the_old_copy_had(tmp_path, mode):
    target = tmp_path / "runfiles.py"
    target.write_bytes(b"old\n")
    os.chmod(target, mode)
    _module()._write_atomically(target, b"new\n")
    assert target.read_bytes() == b"new\n"
    assert (target.stat().st_mode & 0o777) == mode


def _age(path: Path, seconds: int) -> None:
    then = time.time() - seconds
    os.utime(path, (then, then))


def test_a_killed_run_leaves_a_staged_file_the_next_run_removes(tmp_path):
    repo = fake_repo(tmp_path)
    leftover = repo / "discover" / "scripts" / ".runfiles.py.staging"
    leftover.write_bytes(b"half a copy from a killed run")
    os.chmod(leftover, 0o400)
    _age(leftover, 120)
    assert generate("--repo", str(repo)).returncode == 0
    assert (repo / "discover/scripts/runfiles.py").read_bytes() == CANONICAL.read_bytes()
    assert sorted(p.name for p in (repo / "discover" / "scripts").iterdir()) == FILES


def test_a_fresh_foreign_staging_file_is_left_alone(tmp_path):
    repo = fake_repo(tmp_path)
    foreign = repo / "discover" / "scripts" / ".runfiles.py.abc123.staging"
    foreign.write_bytes(b"another generator is writing this")
    _age(foreign, 1)
    assert generate("--repo", str(repo)).returncode == 0
    assert foreign.read_bytes() == b"another generator is writing this"


def test_an_old_staging_file_is_removed(tmp_path):
    repo = fake_repo(tmp_path)
    scripts = repo / "discover" / "scripts"
    old = [scripts / ".runfiles.py.abc123.staging", scripts / ".runfiles.py.staging"]
    for path in old:
        path.write_bytes(b"leftover")
        _age(path, 120)
    assert generate("--repo", str(repo)).returncode == 0
    assert sorted(p.name for p in scripts.iterdir()) == FILES


def test_a_staging_glob_does_not_match_a_longer_file_name(tmp_path):
    repo = fake_repo(tmp_path)
    scripts = repo / "discover" / "scripts"
    other = scripts / ".runfiles.pyfoo.staging"
    other.write_bytes(b"not ours")
    _age(other, 120)
    assert generate("--repo", str(repo)).returncode == 0
    assert other.read_bytes() == b"not ours"


def test_concurrent_generators_all_succeed(tmp_path):
    repo = fake_repo(tmp_path)
    for round_number in range(10):
        for plugin in PLUGINS:
            (repo / plugin / "scripts" / "runfiles.py").write_bytes(b"stale %d\n" % round_number)
        procs = [
            subprocess.Popen(
                [sys.executable, str(GENERATOR), "--repo", str(repo)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            for _ in range(8)
        ]
        results = [(p.returncode, err) for p, err in ((p, p.communicate()[1]) for p in procs)]
        assert all(code == 0 for code, _ in results), results
        for plugin in PLUGINS:
            assert (repo / plugin / "scripts" / "runfiles.py").read_bytes() == CANONICAL.read_bytes()
        assert not list(repo.rglob("*.staging"))
