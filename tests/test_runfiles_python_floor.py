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
    assert "Traceback" not in done.stderr, done.stderr  # validate.py answers a usage request with one JSON error
    assert json.loads(done.stderr or done.stdout)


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
    again = run_old(resolver, "open", str(target), "--skill", "discover:stack", tmp=tmp_path, cwd=target)
    assert again.returncode == 0, again.stderr  # a second open prunes with the datetime code on the old Python
    shutil.rmtree(tmp_path, ignore_errors=True)
