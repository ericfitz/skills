"""The whole test-api-fuzzing plugin, driven by its CLI from a subdirectory, using only run ids (#156)."""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
from test_cats_runner import _FAKE_CATS_RUN, _LiveServer, _with_fake_cats

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "test-api-fuzzing" / "scripts" / "cats_tool.py"
RULE = "- id: DRAFT\n  why: whole-plugin test\n  when: {response_code: 400}\n"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _listing(root: Path) -> set[str]:
    return {str(p.relative_to(root)) for p in root.rglob("*") if ".git" not in p.relative_to(root).parts}


def test_the_whole_plugin_works_from_a_subdirectory_with_only_run_ids(tmp_path):
    repo = tmp_path / "repo"
    sub = repo / "sub" / "dir"
    sub.mkdir(parents=True)
    (repo / "openapi.json").write_text('{"openapi": "3.0.0", "info": {"title": "t", "version": "1"}, "paths": {}}\n')
    (repo / ".gitignore").write_text(".local/\n")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q"], cwd=repo, check=True)
    subprocess.run([*git, "add", "openapi.json", ".gitignore"], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "seed"], cwd=repo, check=True)

    bindir = tmp_path / "bin"
    bindir.mkdir()
    _with_fake_cats(bindir, _FAKE_CATS_RUN)
    server = _LiveServer()
    temp_root = Path(tempfile.gettempdir())
    temp_before = {p.name for p in temp_root.iterdir()}
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "TMPDIR": str(temp_root)}

    def cli(*argv, stdin=None):
        return subprocess.run(
            [sys.executable, str(TOOL), *argv], cwd=sub, env=env, input=stdin, text=True, capture_output=True
        )

    def ok(*argv, stdin=None):
        done = cli(*argv, stdin=stdin)
        assert done.returncode == 0, (argv, done.stdout, done.stderr)
        return done

    def run_id_of(done):
        return re.search(r"cats-results\.(\S+?)\.db", done.stdout + done.stderr).group(1)

    try:
        ok("init", "--spec", "openapi.json", "--non-interactive")
        config_path = repo / ".local" / "cats" / "config.yaml"
        config = yaml.safe_load(config_path.read_text())
        config["identities"]["default"]["token_cmd"] = "echo test-token"
        config["server"] = config["health_url"] = server.url
        config["retain_raw_report"] = True
        config_path.write_text(yaml.safe_dump(config))
        rules_file = repo / "test" / "cats" / "false-positives.yaml"
        assert rules_file.is_file()

        results = repo / ".local" / "cats" / "results"
        a = run_id_of(ok("run"))
        db_a = results / f"cats-results.{a}.db"
        assert db_a.is_file()

        ok("report", "--run", a)
        ok("report", "--run", a)
        assert [p.name for p in results.glob("cats-report.*.html")] == [f"cats-report.{a}.html"]

        before = _sha(db_a)
        dry = ok("classify", "--run", a, "--dry-run", "--draft", stdin=RULE)
        assert "flagged:" in dry.stdout
        assert _sha(db_a) == before

        queried = ok("query", "--run", a, "--json", "--sql", "SELECT run_id FROM run_meta")
        assert a in queried.stdout

        before = _sha(db_a)
        b = run_id_of(ok("run"))
        assert b != a
        assert _sha(db_a) == before
        assert (results / "latest.db").readlink().name == f"cats-results.{b}.db"

        c = run_id_of(ok("parse", "--run", a))
        assert c not in (a, b)
        db_c = results / f"cats-results.{c}.db"
        with sqlite3.connect(db_c) as conn:
            assert conn.execute("SELECT run_id FROM run_meta").fetchone()[0] == c
        assert (results / "latest.db").readlink().name == f"cats-results.{b}.db"

        names = {p.name for p in results.iterdir()}
        ok("prune", "--dry-run")
        assert {p.name for p in results.iterdir()} == names

        other = "20990101T000000Z-abcdef"
        (results / f"cats-results.{other}.db").write_bytes(db_a.read_bytes())
        bad = cli("query", "--run", other, "--sql", "SELECT 1")
        assert bad.returncode == 2
        assert other in bad.stderr and a in bad.stderr
        (results / f"cats-results.{other}.db").unlink()
    finally:
        server.stop()

    assert list(sub.iterdir()) == []
    created = _listing(repo) - {"openapi.json", ".gitignore", "sub", "sub/dir"}
    local_cats = {".local", ".local/cats", ".local/cats/config.yaml", ".local/cats/results"}
    stray = [
        p for p in created if not (p in local_cats or p.startswith(".local/cats/results/") or p.startswith("test"))
    ]
    assert not stray, stray
    assert not [
        p for p in created if p.startswith("test") and p not in ("test", "test/cats", "test/cats/false-positives.yaml")
    ]
    status = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True, check=True)
    assert status.stdout.splitlines() == ["?? test/"]
    new_temp = {p.name for p in temp_root.iterdir()} - temp_before
    assert all(name.startswith("estack-") for name in new_temp), new_temp
    assert not list(temp_root.rglob("cats-headers.yml"))
