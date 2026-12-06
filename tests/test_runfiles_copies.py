"""The plugin copies of the resolver are generated and identical (#156)."""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GENERATOR = ROOT / "scripts" / "gen_runfiles.py"
CANONICAL = ROOT / "scripts" / "runfiles.py"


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
    (tmp_path / "scripts" / "runfiles.py").write_bytes(CANONICAL.read_bytes())
    for plugin in PLUGINS:
        (tmp_path / plugin / "scripts").mkdir(parents=True)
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
    (repo / "report").rmdir()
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


def test_the_module_imports_only_the_standard_library():
    tree = ast.parse(CANONICAL.read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "a relative import is not standard library"
            names.add((node.module or "").split(".")[0])
    assert names and names <= set(sys.stdlib_module_names), names - set(sys.stdlib_module_names)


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
