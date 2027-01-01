"""errorpaths.py: where a dependency's error goes, by the call graph (#204)."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import callgraph
import resilience_fixtures as fixtures
import runfiles
import watched
from depscanlib.report import build_scan
from pipeline_fixtures import elsewhere
from repobuilder import git_commit_all, git_init
from resilience_run import World
from resiliencelib import errorpaths
from resiliencelib.errorpaths import build_errors
from resiliencelib.evidence import EvidenceError
from runfiles_fixtures import install, new_run


def call(caller, line, to=None, fate=None, *, outcome=None, package=None, callee=None, at=None, reason=None, given=()):
    """A call in `caller`, which is a client call when it has a `package`; `at` is its fact's line, `given` the
    functions written as its arguments."""
    outcome = outcome or ("external" if package else "resolved")
    targets = [to] if isinstance(to, str) else to or []
    return caller, line, targets, outcome, callee, package, fate, at, reason, given


def client(caller, line, fate=None, package="lib", **more):
    return call(caller, line, fate=fate, package=package, **more)


def tables(definitions, calls):
    """`definitions`: name -> line, or name -> (line, kind, file, language). A call is in its caller's file."""
    spread = {}
    for name, given in definitions.items():
        line, kind, file, language = (*(given if isinstance(given, tuple) else (given,)), None, None, None)[:4]
        spread[name] = (line, kind or "function", file or "app.py", language or "python")
    ids = {name: number for number, name in enumerate(spread, 1)}
    rows = {"definitions": [], "calls": [], "call_targets": [], "call_facts": [], "callbacks": []}
    for name, (line, kind, file, language) in spread.items():
        rows["definitions"].append((ids[name], language, kind, name, file, line, line))
    for number, (caller, line, targets, outcome, callee, package, fate, at, reason, given) in enumerate(calls, 1):
        rows["calls"].append((number, ids[caller], spread[caller][2], line, 1, callee, outcome, reason))
        rows["callbacks"] += [(ids[function], number) for function in given]
        rows["call_targets"] += [(number, ids[target]) for target in targets]
        if package or fate:
            rows["call_facts"].append((number, package, fate, (at or line) if fate else None))
    return rows


def errors(definitions, calls, tmp_path, *dependencies, edges=(), network=()):
    """The entries for dependencies given as (id, client_library, cites); one of `lib` by default. Each is a service,
    but for the ids in `network`."""
    dependencies = dependencies or [("d", "lib", [])]
    listed = [{"id": i, "evidence": cites, "details": {"client_library": lib}} for i, lib, cites in dependencies]
    synthesis = {"inventory": {"categories": {"service": {"dependencies": listed}}}, "graph": {"edges": edges}}
    items = [{"dependency_id": i, "category": "network" if i in network else "service"} for i, _, _ in dependencies]
    worklist = {"items": items}
    return build_errors(synthesis, worklist, tables(definitions, calls), tmp_path)


def told(entry):
    """(paths as "kind step step (what it goes through)", groups as (calls, paths, rest, reason))."""
    paths = [
        " ".join([p["kind"], *(s.removeprefix("app.py:") for s in p["steps"]), *p["through"]]) for p in entry["paths"]
    ]
    return paths, [(g["calls"], len(g["paths"]), g["rest"], g["reason"]) for g in entry["groups"]]


CAUGHT = [(1, 0, "caught", None)]
CALLER = [(1, 0, "not_determined", "unclear-caller")]
HANDLING = [(1, 0, "not_determined", "unclear-handling")]
OPEN = [(1, 1, "caught", None)]

CASES = {
    "a function nothing calls is a top": ({"f": 1}, [client("f", 2)], ["top 2 1"], OPEN),
    "the call's own handler": ({"f": 1}, [client("f", 2, "caught")], [], CAUGHT),
    "a caller's handler": ({"f": 1, "main": 10}, [client("f", 2), call("main", 11, "f", "caught")], [], CAUGHT),
    "up to the top": (
        {"f": 1, "g": 10, "main": 20},
        [client("f", 2), call("g", 11, "f"), call("main", 21, "g")],
        ["top 2 11 21 20"],
        OPEN,
    ),
    "a module is a top": (
        {"f": 1, "<module>": (30, "module")},
        [client("f", 2), call("<module>", 31, "f")],
        ["top 2 31 30"],
        OPEN,
    ),
    "a handler for some types at the call": (
        {"f": 1},
        [client("f", 2, "named", at=3)],
        ["handler 2 3"],
        OPEN,
    ),
    "beyond a callback and an interface": (
        {"<anonymous>": 1, "g": 10, "h": 20},
        [
            client("<anonymous>", 2),
            call("g", 11, given=["<anonymous>"]),
            call("h", 21, "g", "named", at=22, outcome="ambiguous", reason="dispatch"),
        ],
        ["handler 2 11 21 22 callback interface"],
        OPEN,
    ),
    "a method of text on an outside result is no client call": (
        {"f": 1, "g": (10, None, "a.ts", "typescript")},
        [
            client("f", 2, "caught", callee="strip", reason="no-such-name"),
            client("g", 11, "caught", callee="trim", reason="no-such-name"),
            client("f", 3, "caught", callee="strip", reason="declared"),
            client("f", 4, "caught", callee="find", reason="no-such-name"),
        ],
        [],
        [(1, 0, "caught", None)],
    ),
    "dropped at the call": ({"f": 1}, [client("f", 2, "ignored")], ["ignored 2"], OPEN),
    "stopped after the call": ({"f": 1}, [client("f", 2, "stops", at=4)], ["stops 2 4"], OPEN),
    "dropped at a caller": (
        {"f": 1, "g": 10},
        [client("f", 2), call("g", 11, "f", "ignored", at=12)],
        ["ignored 2 11 12"],
        OPEN,
    ),
    "the call's own handling is unclear": ({"f": 1}, [client("f", 2, "unclear")], [], HANDLING),
    "a caller's handling is unclear": (
        {"f": 1, "g": 10},
        [client("f", 2), call("g", 11, "f", "unclear")],
        [],
        HANDLING,
    ),
    "an ambiguous call that catches": (
        {"f": 1, "g": 10},
        [client("f", 2), call("g", 11, "f", "caught", outcome="ambiguous")],
        [],
        CAUGHT,
    ),
    "an ambiguous call that does not": (
        {"f": 1, "g": 10},
        [client("f", 2), call("g", 11, "f", outcome="ambiguous")],
        [],
        CALLER,
    ),
    "an unresolved call of the name, no top": (
        {"f": 1, "g": 10},
        [client("f", 2), call("g", 11, outcome="unresolved", callee="f")],
        [],
        CALLER,
    ),
    "of another language": (
        {"f": 1, "g": (10, None, "a.go", "go")},
        [client("f", 2), call("g", 11, outcome="unresolved", callee="f")],
        ["top 2 1"],
        OPEN,
    ),
    "of a constructor's class": (
        {"C.__init__": (1, "method"), "g": 10},
        [client("C.__init__", 2), call("g", 11, outcome="unresolved", callee="C")],
        [],
        CALLER,
    ),
    "caller before handling": (
        {"f": 1, "g": 10},
        [client("f", 2), call("g", 11, "f", "unclear"), call("g", 12, "f", outcome="ambiguous")],
        [],
        CALLER,
    ),
    "a cycle nothing enters": ({"f": 1, "g": 10}, [client("f", 2), call("f", 3, "g"), call("g", 11, "f")], [], CALLER),
    "a cycle that only catches itself": ({"f": 1}, [client("f", 2), call("f", 3, "f", "caught")], [], CALLER),
    "a cycle entered from a top": (
        {"f": 1, "g": 10, "main": 20},
        [client("f", 2), call("f", 3, "g"), call("g", 11, "f"), call("main", 21, "g")],
        ["top 2 11 21 20"],
        OPEN,
    ),
    "a caller in a test file is none": (
        {"f": 1, "t": (10, None, "tests/test_app.py")},
        [client("f", 2), call("t", 11, "f", "caught")],
        ["top 2 1"],
        OPEN,
    ),
    "the shortest way, then the first line": (
        {"f": 1, "a": 10, "b": 20, "main": 30},
        [
            client("f", 2),
            call("b", 21, "f"),
            call("a", 11, "f"),
            call("main", 33, "b"),
            call("main", 32, "a"),
        ],
        ["top 2 11 32 30"],
        OPEN,
    ),
    "a function written as an argument of a call that passes on": (
        {"<anonymous>": 1, "g": 10},
        [client("<anonymous>", 2), call("g", 11, outcome="external", given=["<anonymous>"])],
        ["top 2 11 10 callback"],
        OPEN,
    ),
    "a handler beyond a callback is never called caught": (
        {"<anonymous>": 1, "g": 10, "main": 20},
        [client("<anonymous>", 2), call("g", 11, given=["<anonymous>"]), call("main", 21, "g", "caught")],
        [],
        CALLER,
    ),
    "nor the call that the function is given to": (
        {"<anonymous>": 1, "g": 10},
        [client("<anonymous>", 2), call("g", 11, fate="caught", outcome="external", given=["<anonymous>"])],
        [],
        CALLER,
    ),
    "nor one beyond a cycle behind a callback": (
        {"<anonymous>": 1, "g": 10, "h": 20, "main": 30},
        [
            client("<anonymous>", 2),
            call("g", 11, given=["<anonymous>"]),
            call("h", 21, "g"),
            call("g", 12, "h"),
            call("main", 31, "h", "caught"),
        ],
        [],
        CALLER,
    ),
    "dropped by the call that the function is given to": (
        {"<anonymous>": 1, "g": 10},
        [client("<anonymous>", 2), call("g", 11, fate="ignored", outcome="external", given=["<anonymous>"])],
        ["ignored 2 11 callback"],
        OPEN,
    ),
    "what a longer way goes through is told too": (
        {"f": 1, "h": 40, "g": 10, "main": 20},
        [
            client("f", 2),
            client("h", 42),
            call("main", 21, "f"),
            call("main", 22, "g"),
            call("g", 11, "h", outcome="ambiguous", reason="dispatch"),
        ],
        ["top 2 21 20 interface"],
        [(2, 1, "caught", None)],
    ),
    "a call through an interface is followed": (
        {"f": 1, "g": 10},
        [client("f", 2), call("g", 11, "f", outcome="ambiguous", reason="dispatch")],
        ["top 2 11 10 interface"],
        OPEN,
    ),
    "of a subclass's base constructor": (
        {"C.__init__": (1, "method"), "g": 10},
        [client("C.__init__", 2), call("g", 11, outcome="unresolved", callee="__init__")],
        [],
        CALLER,
    ),
    "a way that is caught beside an open one": (
        {"f": 1, "a": 10, "b": 20},
        [client("f", 2), call("a", 11, "f", "caught"), call("b", 21, "f")],
        ["top 2 21 20"],
        OPEN,
    ),
}


@pytest.mark.parametrize("case", CASES)
def test_where_an_error_goes(tmp_path, case):
    definitions, calls, paths, groups = CASES[case]
    (entry,) = errors(definitions, calls, tmp_path)
    assert told(entry) == (paths, groups)


def test_ends_on_one_line_are_told_apart_by_kind_and_function(tmp_path):
    definitions = {"f": 1, "g": 1, "h": 10}
    made = [client("f", 1), client("g", 1), client("h", 11), call("h", 12, "f", "stops", at=1)]
    (entry,) = errors(definitions, made, tmp_path)
    assert [p["id"] for p in entry["paths"]] == ["d/stops:app.py:1", "d/top:app.py:1", "d/top:app.py:10"]
    (entry,) = errors({"f": 1, "g": 1}, [client("f", 1), client("g", 1)], tmp_path)
    assert [p["id"] for p in entry["paths"]] == ["d/top:app.py:1", "d/top:app.py:1:2"]


PACKAGES = {
    "the client library and what continues it": ("lib", [], ["lib", "lib/v5"], 2),
    "else the packages of the cited lines": ("Lib", ["app.py:4"], ["other"], 1),
    "a standard one that stays inside does not count": (None, ["app.py:5"], [], 0),
    "a standard one that reaches outside does": (None, ["app.py:6"], ["urllib.request"], 1),
    "no call": (None, ["app.py:99"], [], 0),
    "a Python submodule continues the client library": ("urllib", [], ["urllib.request"], 1),
}


@pytest.mark.parametrize("case", PACKAGES)
def test_the_client_packages_of_a_dependency(tmp_path, case):
    library, cites, packages, calls = PACKAGES[case]
    named = ["lib", "lib/v5", "other", "json", "urllib.request", "library"]
    made = [client("f", line, "caught", package) for line, package in enumerate(named, 2)]
    (entry,) = errors({"f": 1}, made, tmp_path, ("d", library, cites))
    expected = [(calls, 0, "caught", None)] if calls else [(0, 0, "not_determined", "no-client-call")]
    assert (entry["packages"], told(entry)[1]) == (packages, expected)


def test_a_shared_package_is_tied_by_the_file_one_dependency_alone_cites(tmp_path):
    definitions = {name: (1, None, f"{name}.py") for name in ("one", "both", "none")}
    made = [client(name, 2) for name in definitions]
    first, second = errors(
        definitions, made, tmp_path, ("a", "lib", ["one.py:9", "both.py:9"]), ("b", "lib", ["both.py:9"])
    )
    assert told(first) == (
        ["top one.py:2 one.py:1"],
        [(2, 0, "not_determined", "shared-package"), (1, 1, "caught", None)],
    )
    assert told(second) == ([], [(2, 0, "not_determined", "shared-package")])


def test_a_service_owns_the_calls_over_the_records_that_relate_to_it(tmp_path):
    def entries(*edges, **libraries):
        """Each of `libraries` is a dependency, its category its name without the digit."""
        categories = {}
        for name, library in libraries.items():
            record = {"id": name, "evidence": [], "details": {"client_library": library}}
            categories.setdefault(name.rstrip("12"), {"dependencies": []})["dependencies"].append(record)
        graph = {"edges": [dict(zip(("from", "to", "kind"), edge, strict=True)) for edge in edges]}
        synthesis = {"inventory": {"categories": categories}, "graph": graph}
        worklist = {"items": [{"dependency_id": name, "category": name.rstrip("12")} for name in libraries]}
        made = [client("f", 2), client("f", 3, "caught", "lib/v5")]
        found = build_errors(synthesis, worklist, tables({"f": 1}, made), tmp_path)
        return {
            e["dependency_id"]: (e["packages"], sum(g["calls"] for g in e["groups"]), e.get("counted_at"))
            for e in found
            if all(g["reason"] != "shared-package" for g in e["groups"])
        }

    both, left = ["lib", "lib/v5"], ([], 0, ["service"])
    related = [(name, "service", "relates_to") for name in ("network", "security", "config")]
    assert entries(*related, service="lib", network="lib", security="lib", config="lib") == {
        "service": (both, 2, None),
        "network": left,
        "security": left,
        "config": left,
    }
    # a package the service does not have stays the record's
    assert entries(related[0], service="lib/v5", network="lib") == {
        "service": (["lib/v5"], 1, None),
        "network": (["lib"], 1, ["service"]),
    }
    # two services stay shared, and the record of both names both
    of_both = [("network", "service1", "relates_to"), ("network", "service2", "relates_to")]
    assert entries(*of_both, service1="lib", service2="lib", network="lib") == {
        "network": ([], 0, ["service1", "service2"])
    }
    # the service may name the record instead
    assert entries(("service", "network", "relates_to"), service="lib", network="lib")["network"] == left
    # no edge, one of another kind, one between services, one of another category
    for edges in ([], [("network", "service", "depends_on")]):
        assert entries(*edges, service="lib", network="lib") == {}
    assert entries(("service1", "service2", "relates_to"), service1="lib", service2="lib") == {}
    assert entries(("platform", "service", "relates_to"), service="lib", platform="lib") == {}


def test_a_service_takes_over_the_files_of_the_records_whose_calls_it_counts(tmp_path):
    definitions = {"f": (1, None, "port.py"), "g": (1, None, "two.py")}
    made = [client("f", 2, package="lib/v5"), client("f", 3), client("g", 2)]
    dependencies = ("one", "lib", []), ("port", "lib/v5", ["port.py:9"]), ("two", "lib", ["two.py:9"])
    edge = {"from": "port", "to": "one", "kind": "relates_to"}
    one, port, two = errors(definitions, made, tmp_path, *dependencies, edges=[edge], network=["port"])
    # only for the package it took over: the call of `lib` in port.py stays shared
    shared = (1, 0, "not_determined", "shared-package")
    assert told(one) == (["top port.py:2 port.py:1"], [shared, (1, 1, "caught", None)])
    assert told(two) == (["top two.py:2 two.py:1"], [shared, (1, 1, "caught", None)])
    assert told(port) == ([], [])


def test_copies_of_a_file_share_their_paths(tmp_path):
    for name in ("one.py", "two.py"):
        (tmp_path / name).write_text("same")
    (tmp_path / "other.py").write_text("different")
    definitions = {name: (1, None, f"{name}.py") for name in ("one", "two", "other")}
    made = [client("one", 2), client("two", 2), client("two", 3), client("other", 2)]
    (entry,) = errors(definitions, made, tmp_path)
    assert told(entry) == (
        ["top one.py:2 one.py:1", "top other.py:2 other.py:1"],
        [(3, 1, "caught", None), (1, 1, "caught", None)],
    )
    # the one shown is of a copy whose calls the dependency has
    (entry,) = errors(definitions, made[1:], tmp_path)
    assert told(entry)[0] == ["top other.py:2 other.py:1", "top two.py:2 two.py:1"]


def test_following_the_errors_is_stopped_when_it_takes_too_long(tmp_path, monkeypatch):
    def forever(*_args):
        while True:
            time.sleep(0.01)

    monkeypatch.setattr(errorpaths, "_Graph", forever)
    monkeypatch.setattr(watched, "_SECONDS", 0)
    with pytest.raises(EvidenceError, match="following the errors ran longer than 0 seconds"):
        errors({"f": 1}, [client("f", 2)], tmp_path)


def test_paths_are_limited_per_dependency_and_per_run_by_the_calls_they_stand_for(tmp_path):
    definitions = {f"f{n:03}": 10 * n + 10 for n in range(151)}
    made = [client(name, line + 1) for name, line in definitions.items()]
    made.append(client("f150", 1512))  # two calls reach the last one, so it is kept
    (entry,) = errors(definitions, made, tmp_path)
    assert len(entry["paths"]) == 150
    assert "d/top:app.py:1510" in {path["id"] for path in entry["paths"]}
    assert (1, 0, "not_determined", "limit") in told(entry)[1]

    libraries = [(f"d{n:02}", f"lib{n}", []) for n in range(11)]
    made = [client(name, line + 1, package=f"lib{n}") for n in range(11) for name, line in definitions.items()]
    entries = errors(definitions, made, tmp_path, *libraries)
    assert sum(len(e["paths"]) for e in entries) == 200
    assert told(entries[-1]) == ([], [(151, 0, "not_determined", "limit")])


def test_handlers_do_not_push_what_can_be_uncaught_past_the_limits(tmp_path):
    definitions = {f"f{n:03}": 10 * n + 10 for n in range(151)}
    libraries = [(f"d{n:02}", f"lib{n}", []) for n in range(11)]
    made = []
    for n in range(11):  # 150 handlers with two calls each, then a top with one
        for name, line in list(definitions.items())[:150]:
            made += 2 * [client(name, line + 1, "named", f"lib{n}", at=line + 2)]
        made.append(client("f150", 1511, package=f"lib{n}"))
    entries = errors(definitions, made, tmp_path, *libraries)
    kinds = [path["kind"] for entry in entries for path in entry["paths"]]
    assert (kinds.count("top"), kinds.count("handler")) == (11, 189)


@pytest.mark.parametrize(
    "table,row",
    [
        ("definitions", (9, "rust", "function", "f", "app.py", 1, 1)),
        ("definitions", (9, "python", "function", "f", "app.py", "1", 1)),
        ("definitions", (9, "python", "function", "f", "../secret", 1, 1)),
        ("calls", (9, 1, "../secret", 1, 1, None, "external", None)),
        ("calls", (9, 1, "app.py", 1, 1, None, "maybe", None)),
        ("call_targets", (1, 99)),
        ("call_facts", (9, "lib", "swallowed", 1)),
        ("call_facts", (9, "lib", "caught", None)),
        ("callbacks", (99, 1)),
    ],
)
def test_a_graph_with_a_wrong_cell_is_refused(tmp_path, table, row):
    rows = tables({"f": 1}, [client("f", 2)])
    rows[table].append(row)
    with pytest.raises(EvidenceError, match="start a new run"):
        build_errors({"inventory": {"categories": {}}, "graph": {"edges": []}}, {"items": []}, rows, tmp_path)


SOURCE = """import requests


def fetch():
    return requests.get("http://orders")


def handle():
    fetch()


def safe():
    try:
        requests.post("http://orders")
    except Exception:
        pass
"""


def world(tmp_path) -> World:
    """A run of a small repository whose one service dependency is `requests`, with its scan and synthesis."""
    root = git_init(tmp_path / "target")
    (root / "app.py").write_text(SOURCE, encoding="utf-8")
    git_commit_all(root)
    root = root.resolve()
    run = new_run(root, skill="discover:resilience")
    document = fixtures.synthesis(root)
    categories = document["inventory"]["categories"]
    service = categories["service"]["dependencies"][0]
    service["evidence"] = ["app.py:5"]
    service["details"] |= {"client_library": "requests", "used_by": []}
    service["resilience"] = dict.fromkeys(("timeout", "retry", "fallback", "health_check")) | {"on_path": ["request"]}
    document["inventory"]["categories"] = {"service": categories["service"]}
    document["health"] = []
    install(run, "depscan.json", build_scan(run.scan_root, target=run.target))
    install(run, "synthesis.json", document)
    return World(run, root, elsewhere(tmp_path))


def test_the_cli_writes_the_open_paths_of_a_built_graph(tmp_path):
    w = world(tmp_path)
    assert callgraph.main(["--run", w.run_id]) == 0
    done = w.call("errorpaths.py", "--run", w.run_id)
    assert done.returncode == 0, done.stderr
    written = Path(done.stdout.strip())
    assert written == runfiles.scratch(w.run, "resilience") / "errors.json"
    first = written.read_bytes()
    (entry,) = json.loads(first)
    assert entry["packages"] == ["requests"]
    assert entry["paths"] == [
        {
            "id": "service:postgres-primary/top:app.py:8",
            "kind": "top",
            "through": [],
            "steps": ["app.py:5", "app.py:9", "app.py:8"],
        }
    ]
    assert told(entry)[1] == [(1, 0, "caught", None), (1, 1, "caught", None)]
    assert w.call("errorpaths.py", "--run", w.run_id).returncode == 0
    assert written.read_bytes() == first


@pytest.mark.parametrize(
    "built,expected", [(False, "run discover:call-graph"), (True, "of an earlier version; start a new run")]
)
def test_the_cli_refuses_a_run_without_a_usable_graph_and_leaves_nothing(tmp_path, built, expected):
    w = world(tmp_path)
    stale = runfiles.scratch(w.run, "resilience") / "errors.json"
    stale.write_text("[]", encoding="utf-8")
    if built:
        assert callgraph.main(["--run", w.run_id]) == 0
        with contextlib.closing(sqlite3.connect(runfiles.database_path(w.run))) as db, db:
            db.execute("DROP TABLE callbacks")
    done = w.call("errorpaths.py", "--run", w.run_id)
    assert done.returncode == 2, (done.stdout, done.stderr)
    assert expected in json.loads(done.stderr)["error"]
    assert not stale.exists()
