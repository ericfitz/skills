"""`callgraph.py` and the call graph tables of the run database (#213)."""

from __future__ import annotations

import contextlib
import json
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest
import runfiles
import watched
import tree_sitter_python
from runfiles_fixtures import new_run
from schema_check import validate
from tree_sitter import Language, Parser

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "discover" / "scripts"
CONTRACTS = ROOT / "discover" / "references" / "contracts"
FIXTURE = ROOT / "tests" / "fixtures" / "callgraph"
sys.path.insert(0, str(SCRIPTS))

import callgraph
import depscan
import repowalk
from callgraphlib import engine, python

TABLES = ("definitions", "calls", "call_targets", "call_facts", "callbacks")


def repository(tmp_path, files) -> Path:
    target = tmp_path / "target"
    target.mkdir()
    for name, content in files.items():
        (target / name).parent.mkdir(parents=True, exist_ok=True)
        (target / name).write_bytes(content if isinstance(content, bytes) else content.encode())
    return target


def build(run, capsys, expected=0):
    code = callgraph.main(["--run", run.run_id])
    out, err = capsys.readouterr()
    assert code == expected, err
    return json.loads(out) if code == 0 else json.loads(err.splitlines()[-1])["error"]  # a note may come before it


def query(run, sql):
    with contextlib.closing(sqlite3.connect(str(runfiles.database_path(run)))) as db:
        return db.execute(sql).fetchall()


def names(run):
    return {name for (name,) in query(run, "SELECT name FROM sqlite_master")}


def commit(target):
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    for command in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "one"]):
        subprocess.run(["git", "-C", str(target), *identity, *command], check=True)


def graph_of(tmp_path, capsys, files):
    run = new_run(repository(tmp_path, files), skill="discover:call-graph")
    build(run, capsys)
    return run, runfiles.read_json(run, "call-graph.json")


def test_the_fixture_is_stored_and_matches_the_example(tmp_path, capsys):
    target = tmp_path / "target"
    shutil.copytree(FIXTURE, target)
    run = new_run(target, skill="discover:call-graph")
    printed = build(run, capsys)
    assert printed == {
        "document": str(runfiles.sealed_path(run, "call-graph.json")),
        "database": str(runfiles.database_path(run)),
    }
    document = runfiles.read_json(run, "call-graph.json")
    schema = json.loads((CONTRACTS / "call-graph.schema.json").read_text(encoding="utf-8"))
    example = json.loads((CONTRACTS / "examples" / "call-graph.example.json").read_text(encoding="utf-8"))
    assert validate(document, schema) == [] == validate(example, schema)
    assert document["contract_version"] == "1.0.0"
    assert {**document, "run_id": example["run_id"], "target": example["target"]} == example
    counted = dict(query(run, "SELECT outcome, count(*) FROM calls GROUP BY outcome"))
    assert sum(counted.values()) == sum(sum(each["calls"].values()) for each in document["languages"].values())
    # go.mod and tsconfig.json were read: these calls go through them
    resolved = (
        "SELECT t.file FROM calls c JOIN call_targets ct ON ct.call_id = c.id "
        "JOIN definitions t ON t.id = ct.target_id WHERE c.callee IN ('Log', 'format')"
    )
    assert sorted(query(run, resolved)) == [("go/util/util.go",), ("web/format.ts",)]


def test_a_second_build_is_refused_and_changes_nothing(tmp_path, capsys, monkeypatch):
    run, document = graph_of(tmp_path, capsys, {"a.py": "def f():\n    f()\n"})
    monkeypatch.setattr(callgraph, "Program", None)  # refused before anything is analyzed
    before = query(run, "SELECT * FROM calls")
    (run.target / "a.py").write_text("def g():\n    g()\n    g()\n", encoding="utf-8")
    refusal = build(run, capsys, expected=2)
    assert "start a new run" in refusal and "force" not in refusal
    assert query(run, "SELECT * FROM calls") == before
    assert runfiles.read_json(run, "call-graph.json") == document


ROWS = {
    "definitions": [(1, "python", "module", "<module>", "a.py", 1, 1)],
    "calls": [],
    "call_targets": [],
    "call_facts": [],
    "callbacks": [],
}


@pytest.mark.parametrize("failure", ["a row", "the copy"])
def test_the_tables_and_the_document_appear_together_or_not_at_all(tmp_path, monkeypatch, failure):
    run = new_run(repository(tmp_path, {}), skill="discover:call-graph")
    runfiles.write_json(run, "ids.json", {})
    rows = ROWS
    if failure == "a row":
        rows = {**ROWS, "call_targets": [(1, 1), (1, 1)]}
    else:

        def full(*_args, **_kwargs):
            raise OSError("disk full")

        monkeypatch.setattr(runfiles, "_write_atomic", full)
    with pytest.raises(runfiles.RunFilesError):
        runfiles.write_json(run, "call-graph.json", {}, tables=rows)
    assert not names(run) & set(TABLES)
    assert not runfiles.is_sealed(run, "call-graph.json")
    assert not runfiles.sealed_path(run, "call-graph.json").exists()


def test_a_store_that_would_pass_the_size_limit_changes_nothing(tmp_path, monkeypatch):
    run = new_run(repository(tmp_path, {}), skill="discover:call-graph")
    runfiles.write_json(run, "ids.json", {})
    before = runfiles.sealed_path(run, "ids.json").read_bytes()
    monkeypatch.setattr(runfiles, "_MAX_DATABASE_BYTES", 200_000)
    rows = {**ROWS, "definitions": [(i, "python", "module", "x" * 200, "a.py", 1, 1) for i in range(1, 2000)]}
    for key, kwargs in (("call-graph.json", {"tables": rows}), ("ids.json", {"force": True})):
        with pytest.raises(runfiles.RunFilesError, match=r"over the limit.*does not help.*subdirectory"):
            runfiles.write_json(run, key, {"big": "x" * (300_000 if key == "ids.json" else 0)}, **kwargs)
    assert runfiles.read_sealed_bytes(run, "ids.json") == before == runfiles.sealed_path(run, "ids.json").read_bytes()
    assert not names(run) & set(TABLES)
    assert not runfiles.sealed_path(run, "call-graph.json").exists()


def test_links_that_loop_are_left_out_on_every_python(tmp_path, capsys):
    target = repository(tmp_path, {})
    (target / "a.py").symlink_to("b.py")
    (target / "b.py").symlink_to("a.py")
    # ``stat`` stops at the missing directory; ``resolve`` drops it and meets the loop, which raises before 3.13
    (target / "c.py").symlink_to("nosuch/../a.py")
    subprocess.run(["git", "init", "-q", str(target)], check=True)  # the walk without git lists files only
    assert repowalk.walk_repo_and_links(target)
    run = new_run(target, skill="discover:call-graph")
    build(run, capsys)
    assert runfiles.read_json(run, "call-graph.json")["left_out"] == [
        {"file": name, "reason": "unreadable"} for name in ("a.py", "b.py", "c.py")
    ]


@pytest.mark.parametrize(
    "planted",
    [
        "CREATE TABLE calls (id, caller_id)",
        "CREATE VIEW Definitions AS SELECT 1 AS id",
        "CREATE TABLE call_targets(call_id, target_id)",
    ],
)
def test_a_table_of_these_names_that_is_not_ours_is_refused(tmp_path, capsys, planted):
    run = new_run(repository(tmp_path, {"a.py": "f()\n"}), skill="discover:call-graph")
    runfiles.write_json(run, "ids.json", {})
    with contextlib.closing(sqlite3.connect(str(runfiles.database_path(run)))) as db:
        db.execute(planted)
    assert "start a new run" in build(run, capsys, expected=2)
    with pytest.raises(runfiles.RunFilesError, match="start a new run"):
        runfiles.read_json(run, "ids.json")


def test_a_database_without_the_tables_still_opens(tmp_path):
    run = new_run(repository(tmp_path, {}), skill="discover:call-graph")
    runfiles.write_json(run, "ids.json", {})
    assert not names(run) & set(TABLES)
    assert runfiles.join_run(run.target, run.run_id).run_id == run.run_id


def test_read_tables_gives_every_table_and_nothing_for_a_graph_without_one(tmp_path, capsys):
    source = "try:\n    f()\nexcept Exception:\n    pass\nf()\n"
    run, _document = graph_of(tmp_path, capsys, {"a.py": source})
    rows = runfiles.read_tables(run)
    assert rows == {table: query(run, f"SELECT * FROM {table}") for table in TABLES}
    assert rows["call_facts"] == [(1, None, "caught", 3)]
    with contextlib.closing(sqlite3.connect(str(runfiles.database_path(run)))) as db:
        db.execute("DROP TABLE callbacks")  # a graph stored before there were callbacks
    assert runfiles.join_run(run.target, run.run_id).run_id == run.run_id
    assert runfiles.read_tables(run) is None


def test_join_restores_the_copy_of_the_document(tmp_path, capsys):
    run, _document = graph_of(tmp_path, capsys, {"a.py": "def f():\n    f()\n"})
    copy = runfiles.sealed_path(run, "call-graph.json")
    before = copy.read_bytes()
    shutil.rmtree(run.directory)
    runfiles.join_run(run.target, run.run_id)
    assert copy.read_bytes() == before


def test_a_repository_without_these_languages_has_a_graph_with_no_rows(tmp_path, capsys):
    run, document = graph_of(tmp_path, capsys, {"README.md": "hello\n", "main.rs": "fn main() {}\n"})
    assert (document["languages"], document["left_out"], document["syntax_errors"]) == ({}, [], [])
    assert [query(run, f"SELECT count(*) FROM {table}") for table in TABLES] == [[(0,)]] * len(TABLES)


def test_every_file_left_out_is_named_and_the_rest_is_built(tmp_path, capsys):
    outside = tmp_path / "outside.py"
    outside.write_text("def secret():\n    pass\n", encoding="utf-8")
    target = repository(
        tmp_path,
        {
            "ok.py": "def f():\n    f()\n",
            "deep.py": "x = " + "[" * 5000 + "]" * 5000 + "\n",
            "big.go": b"package main\n" + b"//" * 1_000_000,
            "package.json": b" " * 2_000_001,
            "data.json": b" " * 2_000_001,
            "a.min.js": "f();\n",
            "broken.ts": "function f( {\n",
        },
    )
    (target / "link.py").symlink_to(outside)
    (target / "odd\nname.js").mkdir()
    (target / "odd\nname.js" / "inner.txt").write_text("", encoding="utf-8")
    (target / "gone.py").write_text("", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(target)], check=True)
    subprocess.run(["git", "-C", str(target), "add", "gone.py"], check=True)
    (target / "gone.py").unlink()
    run = new_run(target, skill="discover:call-graph")
    build(run, capsys)
    document = runfiles.read_json(run, "call-graph.json")
    assert {each["file"]: each["reason"] for each in document["left_out"]} == {
        "a.min.js": "minified",
        "big.go": "too-large",
        "deep.py": "too-deep",
        "gone.py": "unreadable",
        "link.py": "unreadable",
        "package.json": "too-large",
    }
    assert document["syntax_errors"] == ["broken.ts"]
    assert query(run, "SELECT callee, outcome FROM calls WHERE file = 'ok.py'") == [("f", "resolved")]
    assert not query(run, "SELECT 1 FROM definitions WHERE name = 'secret'")


def test_a_joined_run_whose_tree_changed_is_refused(tmp_path, capsys):
    run = new_run(repository(tmp_path, {"a.py": "f()\n"}), skill="discover:call-graph")
    assert depscan.main(["--run", run.run_id]) == 0
    capsys.readouterr()
    (run.target / "a.py").write_text("g()\n", encoding="utf-8")
    assert "has changed" in build(run, capsys, expected=2)
    assert not runfiles.is_sealed(run, "call-graph.json")


def test_a_run_at_a_ref_reads_the_commit(tmp_path, capsys):
    target = repository(tmp_path, {"a.py": "def f():\n    f()\n"})
    commit(target)
    (target / "a.py").write_text("def g():\n    g()\n", encoding="utf-8")
    run = new_run(target, skill="discover:call-graph", ref="HEAD")
    build(run, capsys)
    assert query(run, "SELECT callee FROM calls") == [("f",)]
    assert runfiles.read_json(run, "call-graph.json")["ref"] == run.ref


def test_a_commits_files_that_its_archive_leaves_out_are_named_and_not_called_external(tmp_path, capsys):
    target = repository(
        tmp_path,
        {
            "sub/.gitattributes": "gone.py export-ignore\n",
            "sub/gone.py": "def k():\n    pass\n",
            "sub/a.py": "from gone import k\nk()\n",
        },
    )
    commit(target)
    run = new_run(target / "sub", skill="discover:call-graph", ref="HEAD")
    build(run, capsys)
    assert runfiles.read_json(run, "call-graph.json")["left_out"] == [{"file": "gone.py", "reason": "unreadable"}]
    assert query(run, "SELECT outcome, reason FROM calls") == [("unresolved", "module-not-found")]


def test_a_committed_link_to_a_file_the_archive_leaves_out_is_named(tmp_path, capsys):
    target = repository(tmp_path, {".gitattributes": "gone.py export-ignore\n", "gone.py": "def k():\n    pass\n"})
    (target / "link.py").symlink_to("gone.py")
    commit(target)
    run = new_run(target, skill="discover:call-graph", ref="HEAD")
    build(run, capsys)
    assert runfiles.read_json(run, "call-graph.json")["left_out"] == [
        {"file": name, "reason": "unreadable"} for name in ("gone.py", "link.py")
    ]


def test_a_graph_over_a_limit_of_the_build_exits_2_and_stores_nothing(tmp_path, capsys, monkeypatch):
    def over(_program):
        raise engine.TooLarge("more than 5 target rows")

    monkeypatch.setattr(engine.Program, "build", over)
    run = new_run(repository(tmp_path, {"a.py": "f()\n"}), skill="discover:call-graph")
    assert build(run, capsys, expected=2) == "more than 5 target rows"
    assert not runfiles.database_path(run).exists()


@pytest.mark.parametrize("ref", [None, "HEAD"])
@pytest.mark.parametrize(("limit", "message"), [("_SECONDS", "0 seconds"), ("_BYTES", "0 GiB of memory")])
def test_a_build_over_the_watchdogs_limits_is_stopped(tmp_path, capsys, monkeypatch, limit, message, ref):
    def forever(*_args):
        while True:
            with contextlib.suppress(Exception):  # as the engine does around each file
                time.sleep(0.01)

    monkeypatch.setattr(python, "extract", forever)
    monkeypatch.setattr(watched, limit, 0)
    before = signal.getsignal(signal.SIGALRM)
    target = repository(tmp_path, {"a.py": "f()\n"})
    commit(target)
    run = new_run(target, skill="discover:call-graph", ref=ref)
    assert message in build(run, capsys, expected=2)
    assert not runfiles.database_path(run).exists()
    assert signal.getitimer(signal.ITIMER_REAL) == (0, 0) and signal.getsignal(signal.SIGALRM) == before


def test_linux_counts_the_peak_memory_in_kib(monkeypatch):
    monkeypatch.setattr(watched.sys, "platform", "linux")
    monkeypatch.setattr(watched.resource, "getrusage", lambda _who: SimpleNamespace(ru_maxrss=3 * 1024**2))
    with pytest.raises(engine.TooLarge, match="memory"), watched.watched("it"):
        time.sleep(3)


def test_the_watchdog_stops_a_parse(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(watched, "_SECONDS", 0)
    # the parser takes time quadratic in this: about 20 seconds here
    run = new_run(repository(tmp_path, {"a.go": "a:\n case " * 3300}), skill="discover:call-graph")
    started = time.monotonic()
    assert "0 seconds" in build(run, capsys, expected=2)
    assert time.monotonic() - started < 8
    assert not runfiles.database_path(run).exists()


def test_a_limit_met_while_the_parser_reads_is_still_that_limit():
    class Content:
        reads = 0

        def __getitem__(self, part):
            self.reads += 1
            if self.reads > 2:
                raise engine.TooLarge("over")
            return b"x = 1\n" * 80

    with pytest.raises(engine.TooLarge, match="over"):
        engine._parse(Parser(Language(tree_sitter_python.language())), Content())


def test_the_watchdog_is_gone_before_the_graph_is_stored(tmp_path, capsys, monkeypatch):
    seen, store = [], runfiles.write_json

    def stored(*args, **kwargs):
        seen.append(signal.getitimer(signal.ITIMER_REAL))
        return store(*args, **kwargs)

    monkeypatch.setattr(runfiles, "write_json", stored)
    build(new_run(repository(tmp_path, {"a.py": "f()\n"}), skill="discover:call-graph"), capsys)
    assert seen == [(0, 0)]


def test_a_ref_run_is_refused_when_git_cannot_list_the_commit(tmp_path, capsys):
    target = repository(tmp_path, {"a.py": "f()\n"})
    commit(target)
    run = new_run(target, skill="discover:call-graph", ref="HEAD")
    assert depscan.main(["--run", run.run_id]) == 0  # the snapshot is made while git still answers
    capsys.readouterr()
    shutil.rmtree(target / ".git")
    assert "git cannot list" in build(run, capsys, expected=2)
    assert not runfiles.is_sealed(run, "call-graph.json")


def test_the_script_pins_the_parsers_the_tests_use():
    header = re.search(r"^# /// script\n(.*?)^# ///$", (SCRIPTS / "callgraph.py").read_text(), re.M | re.S)[1]
    pinned = tomllib.loads("".join(line.removeprefix("# ") for line in header.splitlines(keepends=True)))
    dev = tomllib.loads((ROOT / "pyproject.toml").read_text())["dependency-groups"]["dev"]
    assert sorted(pinned["dependencies"]) == sorted(each for each in dev if each.startswith("tree-sitter"))
