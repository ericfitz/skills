"""The scripts skills run with plain ``python3`` import and run on the stock macOS Python 3.9 (#156).

Skills document ``python3 <script>`` as the primary command for the resolver and the validator, so neither may use
a construct newer than the interpreter a user is likely to have (``datetime.UTC`` is 3.11+).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
OLD_PYTHON = "/usr/bin/python3"
PLUGINS = ("discover", "test-integration", "report", "test-api-workflows")


def _old_version() -> tuple[int, int] | None:
    if not Path(OLD_PYTHON).exists():
        return None
    done = subprocess.run(
        [OLD_PYTHON, "-c", "import sys; print(sys.version_info[0], sys.version_info[1])"],
        capture_output=True,
        text=True,
        check=False,
    )
    match = re.fullmatch(r"(\d+) (\d+)\s*", done.stdout)
    return (int(match.group(1)), int(match.group(2))) if match else None


_VERSION = _old_version()
pytestmark = pytest.mark.skipif(
    _VERSION is None or _VERSION >= (3, 11), reason=f"{OLD_PYTHON} is missing or is Python 3.11 or newer"
)


def run_old(script: Path, *args: str, tmp: Path, cwd: Path | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ, "TMPDIR": str(tmp)}
    return subprocess.run(
        [OLD_PYTHON, str(script), *args], capture_output=True, text=True, check=False, env=env, cwd=cwd or tmp
    )


@pytest.mark.parametrize("plugin", PLUGINS)
def test_each_resolver_copy_prints_its_help_under_the_old_python(plugin, tmp_path):
    done = run_old(ROOT / plugin / "scripts" / "runfiles.py", "--help", tmp=tmp_path)
    assert done.returncode == 0, done.stderr
    assert "usage" in done.stdout


def test_the_canonical_resolver_prints_its_help_under_the_old_python(tmp_path):
    done = run_old(ROOT / "scripts" / "runfiles.py", "--help", tmp=tmp_path)
    assert done.returncode == 0, done.stderr


def test_the_validator_starts_under_the_old_python(tmp_path):
    done = run_old(ROOT / "discover" / "scripts" / "validate.py", "--help", tmp=tmp_path)
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("usage:"), done.stdout


_VIEW_QUERIES = """
import sqlite3, sys
db = sqlite3.connect(sys.argv[1])
for view in ("components", "dependencies", "evidence", "edges", "health_conditions", "findings", "handling"):
    db.execute("SELECT * FROM " + view).fetchall()
"""


def test_open_draft_seal_and_validate_run_under_the_old_python(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    resolver = ROOT / "discover" / "scripts" / "runfiles.py"
    validator = ROOT / "discover" / "scripts" / "validate.py"
    opened = run_old(resolver, "open", str(target), "--skill", "discover:stack", tmp=tmp_path, cwd=target)
    assert opened.returncode == 0, opened.stderr
    run_id = json.loads(opened.stdout)["run_id"]
    drafted = run_old(resolver, "draft", "--run", run_id, "stack.json", tmp=tmp_path, cwd=target)
    assert drafted.returncode == 0, drafted.stderr
    example = json.loads((ROOT / "discover/references/contracts/examples/stack.example.json").read_text())
    example["run_id"] = run_id
    Path(drafted.stdout.strip()).write_text(json.dumps(example), encoding="utf-8")
    sealed = run_old(resolver, "seal", "--run", run_id, "stack.json", tmp=tmp_path, cwd=target)
    assert sealed.returncode == 0, sealed.stderr
    checked = run_old(validator, "stack", "--run", run_id, tmp=tmp_path, cwd=target)
    assert checked.returncode == 0, checked.stderr
    database = target / ".local" / "runs" / f"run.{run_id}.db"
    queried = subprocess.run(
        [OLD_PYTHON, "-c", _VIEW_QUERIES, str(database)], capture_output=True, text=True, check=False, cwd=tmp_path
    )
    assert queried.returncode == 0, queried.stderr
    again = run_old(resolver, "open", str(target), "--skill", "discover:stack", tmp=tmp_path, cwd=target)
    assert again.returncode == 0, again.stderr  # a second open prunes with the datetime code on the old Python
    shutil.rmtree(tmp_path, ignore_errors=True)


_PRUNE_DRIVER = """
import importlib.util, json, os, sys, time
from pathlib import Path
spec = importlib.util.spec_from_file_location("runfiles", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
go = Path(sys.argv[4])
while not go.exists():
    time.sleep(0.001)
print(json.dumps(module.prune(Path(sys.argv[2]), Path(sys.argv[3]))))
"""


def test_two_overlapping_prunes_of_populated_runs_both_succeed_under_the_old_python(tmp_path):
    import runfiles

    target = tmp_path / "target"
    target.mkdir()
    root = tmp_path / "root"
    runs = [runfiles.open_run(target, skill="discover:stack", root=root) for _ in range(8)]
    stamp = time.time() - 3 * 24 * 60 * 60
    for run in runs:
        for number in range(200):
            folder = run.directory / "work" / "x" / f"d{number % 5}"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"f{number}").write_text("x", encoding="utf-8")
        for entry in [*run.directory.rglob("*"), run.directory]:
            os.utime(entry, (stamp, stamp), follow_symlinks=False)
    driver, go = tmp_path / "driver.py", tmp_path / "go"
    driver.write_text(_PRUNE_DRIVER, encoding="utf-8")
    script = ROOT / "scripts" / "runfiles.py"
    procs = [
        subprocess.Popen(
            [OLD_PYTHON, str(driver), str(script), str(root), str(target), str(go)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(2)
    ]
    try:
        go.write_text("", encoding="utf-8")
        outputs = [proc.communicate(timeout=120) for proc in procs]
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
    assert [proc.returncode for proc in procs] == [0, 0], outputs
    assert [json.loads(out) for out, _ in outputs] == [[], []]
    assert len(list((root / "runs").iterdir())) == 5
