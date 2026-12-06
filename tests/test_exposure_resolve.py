# tests/test_exposure_resolve.py
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

from exposure_fixture import (
    RECORDED_GRAPH,
    FIXTURE_FILES,
    bfs_runner,
    fake_build,
    fixture_journeys,
    fixture_journeys_md,
    fixture_synthesis,
    line_of,
    write_scan,
)
import runfiles
from stderr_json import last_error

SCRIPT = Path(__file__).resolve().parents[1] / "discover" / "scripts" / "exposure.py"


def cli(args, build=fake_build):
    import exposure

    return exposure.main(args, build=build, runner=bfs_runner, version=lambda: "0.9.123")


def listing(root):
    return sorted(str(p.relative_to(root)) for p in Path(root).rglob("*"))


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    for rel, text in FIXTURE_FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return root


@pytest.fixture
def inputs(tmp_path):
    synthesis = tmp_path / "synthesis.json"
    synthesis.write_text(json.dumps(fixture_synthesis()), encoding="utf-8")
    journeys = tmp_path / "journeys.json"
    journeys.write_text(json.dumps(fixture_journeys()), encoding="utf-8")
    return synthesis, journeys


@pytest.fixture
def run_dir(tmp_path):
    return write_scan(tmp_path / "run")


def args_for(repo, inputs, run_dir, *extra):
    synthesis, journeys = inputs
    return ["resolve", "--root", str(repo), "--synthesis", str(synthesis), "--run-dir", str(run_dir),
            "--journeys", str(journeys), *extra]  # fmt: skip


def resolution(run_dir):
    return json.loads((run_dir / "exposure.resolution.json").read_text(encoding="utf-8"))


def site(doc, dep_id, file):
    dep = next(d for d in doc["dependencies"] if d["id"] == dep_id)
    return next(s for s in dep["sites"] if s["site"].startswith(file + ":"))


@pytest.fixture
def resolved(repo, inputs, run_dir):
    assert cli(args_for(repo, inputs, run_dir)) == 0
    return resolution(run_dir)


def test_resolve_writes_the_resolution_file(resolved, run_dir, capsys):
    from exposurelib.codegraph import CALL_RELATIONS

    doc = resolved
    assert [j["node_id"] is not None for j in doc["journeys"]] == [True, True, True, True, True, False]
    assert doc["journeys"][5]["reason"] == "no_match"
    assert site(doc, "service:postgres", "docker-compose.yml")["reason"] == "not_code"
    assert site(doc, "service:postgres", "app/db.py")["node_id"] is not None
    assert doc["journey_source"] == "candidate" and doc["engine"]["relations"] == list(CALL_RELATIONS)
    assert doc["engine"]["version"] == "0.9.123" and doc["engine"]["tool"] == "graphify"
    assert doc["resolution_version"] == 1
    assert doc["target"] == "/abs/path/to/fixture-repo" and doc["ref"] is None
    assert doc["graph"] == str(run_dir / "graphify-out" / "graph.json")
    assert doc["calls_graph"] == str(run_dir / "graph.calls.json")
    assert (run_dir / "graphify-out" / "graph.json").is_file() and (run_dir / "graph.calls.json").is_file()
    assert set(doc["journeys"][0]) >= {"id", "name", "business_criticality", "entry_point", "evidence", "node_id",
                                       "resolved_by", "reason", "candidates"}  # fmt: skip
    assert doc["journeys"][0]["resolved_by"] == "heuristic"


def test_resolution_path_is_printed(repo, inputs, run_dir, capsys):
    assert cli(args_for(repo, inputs, run_dir)) == 0
    assert capsys.readouterr().out.strip() == str(run_dir / "exposure.resolution.json")


def test_ambiguous_journey_lists_candidates_with_location(repo, inputs, run_dir):
    doc = fixture_journeys()
    doc["candidates"] = [doc["candidates"][0] | {"entry_point": "GET", "evidence": []}]
    inputs[1].write_text(json.dumps(doc), encoding="utf-8")
    assert cli(args_for(repo, inputs, run_dir)) == 0
    entry = resolution(run_dir)["journeys"][0]
    assert entry["node_id"] is None and entry["resolved_by"] is None and entry["reason"] == "ambiguous"
    assert [c["node_id"] for c in entry["candidates"]] == ["app_admin_export_report", "app_routes_healthz"]
    assert entry["candidates"][1]["location"] == f"app/routes.py:{line_of('app/routes.py', 'def healthz')}"
    assert all(set(c) == {"node_id", "label", "location"} for c in entry["candidates"])


def test_confirmed_source_when_journeys_md_exists(repo, inputs, run_dir):
    (repo / "docs").mkdir()
    (repo / "docs" / "journeys.md").write_text(fixture_journeys_md(), encoding="utf-8")
    assert cli(args_for(repo, inputs, run_dir)) == 0
    assert resolution(run_dir)["journey_source"] == "confirmed"


def test_nothing_is_written_under_the_scan_root(repo, inputs, run_dir):
    before = listing(repo)
    assert cli(args_for(repo, inputs, run_dir)) == 0
    assert listing(repo) == before


def test_existing_resolution_is_not_overwritten_without_force(repo, inputs, run_dir, capsys):
    assert cli(args_for(repo, inputs, run_dir)) == 0
    path = run_dir / "exposure.resolution.json"
    edited = json.loads(path.read_text(encoding="utf-8"))
    edited["journeys"][5]["node_id"] = "app_routes_healthz"
    path.write_text(json.dumps(edited), encoding="utf-8")
    kept = path.read_bytes()
    capsys.readouterr()
    assert cli(args_for(repo, inputs, run_dir)) == 2
    err = json.loads(capsys.readouterr().err)
    assert "exposure.resolution.json" in err["error"] and "--force" in err["error"]
    assert path.read_bytes() == kept
    assert cli(args_for(repo, inputs, run_dir, "--force")) == 0
    assert resolution(run_dir)["journeys"][5]["node_id"] is None


def test_missing_graphify_exits_2_with_install_hint(repo, inputs, run_dir, capsys):
    from exposurelib.codegraph import INSTALL_HINT, GraphBuildError

    def build(root, out_dir, run=None):
        raise GraphBuildError(f"graphify is not installed; {INSTALL_HINT}")

    assert cli(args_for(repo, inputs, run_dir), build=build) == 2
    assert INSTALL_HINT in json.loads(capsys.readouterr().err)["error"]
    assert not (run_dir / "exposure.resolution.json").exists()


def test_unreadable_synthesis_exits_2_naming_the_path(repo, inputs, run_dir, capsys, tmp_path):
    missing = tmp_path / "nope.json"
    assert cli(["resolve", "--root", str(repo), "--synthesis", str(missing), "--run-dir", str(run_dir),
                "--journeys", str(inputs[1])]) == 2  # fmt: skip
    assert str(missing) in json.loads(capsys.readouterr().err)["error"]


def _bad_synthesis_cases():
    good = fixture_synthesis()
    yield "not_an_object", [], "list"
    yield "null", None, "NoneType"
    yield "no_target", {k: v for k, v in good.items() if k != "target"}, "target"
    yield "target_not_string", good | {"target": 5}, "target"
    yield "ref_string", good | {"ref": "main"}, "ref"
    yield "ref_missing_commit", good | {"ref": {"name": "main"}}, "ref"
    yield "ref_commit_not_string", good | {"ref": {"name": "main", "commit": 7}}, "ref"
    yield "no_inventory", {k: v for k, v in good.items() if k != "inventory"}, "inventory"
    yield (
        "category_failed",
        good | {"inventory": {"categories": {**good["inventory"]["categories"], "service": {"status": "failed"}}}},
        "service",
    )


@pytest.mark.parametrize(
    ("label", "doc", "names"),
    list(_bad_synthesis_cases()),
)
def test_malformed_synthesis_is_one_named_error(label, doc, names, repo, inputs, run_dir, capsys):
    inputs[0].write_text(json.dumps(doc), encoding="utf-8")
    assert cli(args_for(repo, inputs, run_dir)) == 2
    err = json.loads(capsys.readouterr().err)
    assert list(err) == ["error"] and names in err["error"]
    assert not (run_dir / "exposure.resolution.json").exists()


def test_invalid_json_synthesis_exits_2(repo, inputs, run_dir, capsys):
    inputs[0].write_text("{not json", encoding="utf-8")
    assert cli(args_for(repo, inputs, run_dir)) == 2
    assert str(inputs[0]) in json.loads(capsys.readouterr().err)["error"]


def test_deeply_nested_synthesis_exits_2_not_a_traceback(repo, inputs, run_dir, capsys):
    inputs[0].write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
    assert cli(args_for(repo, inputs, run_dir)) == 2
    assert str(inputs[0]) in json.loads(capsys.readouterr().err)["error"]


def test_bad_journey_input_exits_2_naming_the_file(repo, inputs, run_dir, capsys):
    inputs[1].write_text(json.dumps({"candidates": [{"id": "J1"}]}), encoding="utf-8")
    assert cli(args_for(repo, inputs, run_dir)) == 2
    assert str(inputs[1]) in json.loads(capsys.readouterr().err)["error"]


def test_missing_root_exits_2_naming_it(inputs, run_dir, tmp_path, capsys):
    missing = tmp_path / "no-such-repo"
    assert cli(args_for(missing, inputs, run_dir)) == 2
    assert str(missing) in json.loads(capsys.readouterr().err)["error"]


def test_run_dir_that_is_a_file_exits_2(repo, inputs, tmp_path, capsys):
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    assert cli(args_for(repo, inputs, blocker)) == 2
    assert str(blocker) in json.loads(capsys.readouterr().err)["error"]


def test_run_dir_inside_the_scan_root_is_rejected(repo, inputs, capsys):
    assert cli(args_for(repo, inputs, repo / "run")) == 2
    assert "inside" in json.loads(capsys.readouterr().err)["error"]
    assert not (repo / "run").exists()


def test_unrecognized_graph_output_exits_2(repo, inputs, run_dir, capsys):
    def build(root, out_dir, run=None):
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "graph.json").write_text("{}", encoding="utf-8")
        return out_dir / "graph.json"

    assert cli(args_for(repo, inputs, run_dir), build=build) == 2
    assert "not a graphify graph" in json.loads(capsys.readouterr().err)["error"]


def test_version_failure_exits_2(repo, inputs, run_dir, capsys):
    import exposure
    from exposurelib.codegraph import GraphBuildError

    def version():
        raise GraphBuildError("graphify --version gave unrecognized output")

    code = exposure.main(args_for(repo, inputs, run_dir), build=fake_build, runner=bfs_runner, version=version)
    assert code == 2
    assert "unrecognized" in json.loads(capsys.readouterr().err)["error"]


def test_usage_error_is_json_on_stderr():
    result = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True)
    assert result.returncode == 2
    last_error(result.stderr, only=True)
    assert "Traceback" not in result.stderr


def test_unknown_subcommand_is_json_usage_error():
    result = subprocess.run([sys.executable, str(SCRIPT), "bogus"], capture_output=True, text=True)
    assert result.returncode == 2
    last_error(result.stderr, only=True)


def test_subprocess_missing_synthesis_is_json_error(tmp_path):
    (tmp_path / "repo").mkdir()
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "resolve", "--root", str(tmp_path / "repo"), "--synthesis", str(tmp_path / "x.json"),
         "--run-dir", str(tmp_path / "run")],
        capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )  # fmt: skip
    assert result.returncode == 2
    assert str(tmp_path / "x.json") in json.loads(result.stderr)["error"]
    assert "Traceback" not in result.stderr


# jsonio
def test_write_json_atomic_format_and_no_leftovers(tmp_path):
    from exposurelib.jsonio import write_json_atomic

    path = tmp_path / "out.json"
    write_json_atomic(path, {"b": 1, "a": [1]})
    assert path.read_text(encoding="utf-8") == '{\n  "a": [\n    1\n  ],\n  "b": 1\n}\n'
    assert [p.name for p in tmp_path.iterdir()] == ["out.json"]


def test_write_json_atomic_failure_keeps_old_file_and_cleans_temp(tmp_path):
    from exposurelib.jsonio import write_json_atomic

    path = tmp_path / "out.json"
    write_json_atomic(path, {"ok": True})
    with pytest.raises(TypeError):
        write_json_atomic(path, {"bad": object()})
    assert json.loads(path.read_text(encoding="utf-8")) == {"ok": True}
    assert [p.name for p in tmp_path.iterdir()] == ["out.json"]


def test_write_json_atomic_replace_failure_keeps_old_file_and_cleans_temp(tmp_path, monkeypatch):
    from exposurelib.jsonio import write_json_atomic

    path = tmp_path / "out.json"
    write_json_atomic(path, {"ok": True})

    def deny(source, destination):
        raise PermissionError("denied")

    monkeypatch.setattr("exposurelib.jsonio.os.replace", deny)
    with pytest.raises(PermissionError):
        write_json_atomic(path, {"ok": False})
    assert json.loads(path.read_text(encoding="utf-8")) == {"ok": True}
    assert [p.name for p in tmp_path.iterdir()] == ["out.json"]


def test_read_json_names_the_path(tmp_path):
    from exposurelib.jsonio import read_json

    with pytest.raises(ValueError, match=r"missing\.json"):
        read_json(tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match=r"bad\.json"):
        read_json(bad)
    binary = tmp_path / "bin.json"
    binary.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(ValueError, match=r"bin\.json"):
        read_json(binary)
    good = tmp_path / "good.json"
    good.write_text('{"a": 1}', encoding="utf-8")
    assert read_json(good) == {"a": 1}


def _graph_with(mutate):
    doc = json.loads(RECORDED_GRAPH.read_text(encoding="utf-8"))
    mutate(doc)
    return json.dumps(doc)


def _drop(key, where):
    def mutate(doc):
        del doc[where][0][key]

    return mutate


BAD_GRAPHS = {
    "node_without_id": (_graph_with(_drop("id", "nodes")), "is not a graphify graph: node"),
    "node_id_not_string": (_graph_with(lambda d: d["nodes"][0].update(id=5)), "is not a graphify graph: node"),
    "node_label_not_string": (
        _graph_with(lambda d: d["nodes"][0].update(label=["x"])),
        "'label' is not a string",
    ),
    "non_object_node": (_graph_with(lambda d: d["nodes"].append("loose")), "is not a graphify graph: node"),
    "non_object_link": (_graph_with(lambda d: d["links"].append(7)), "is not a graphify graph: link"),
    "link_without_source": (_graph_with(_drop("source", "links")), "is not a graphify graph: link"),
    "link_without_target": (_graph_with(_drop("target", "links")), "is not a graphify graph: link"),
    "deep_nesting": ("[" * 100000 + "]" * 100000, "RecursionError"),
}


@pytest.mark.parametrize("case", sorted(BAD_GRAPHS))
def test_malformed_graph_is_one_named_error(case, repo, inputs, run_dir, capsys):
    text, names = BAD_GRAPHS[case]

    def build(root, out_dir, run=None):
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "graph.json").write_text(text, encoding="utf-8")
        return out_dir / "graph.json"

    assert cli(args_for(repo, inputs, run_dir), build=build) == 2
    err = json.loads(capsys.readouterr().err)
    assert list(err) == ["error"] and names in err["error"] and str(run_dir) in err["error"]
    assert not (run_dir / "exposure.resolution.json").exists()


def test_unexpected_exception_is_one_json_error(repo, inputs, run_dir, capsys):
    def build(root, out_dir, run=None):
        raise RuntimeError("boom")

    assert cli(args_for(repo, inputs, run_dir), build=build) == 2
    err = json.loads(capsys.readouterr().err)
    assert list(err) == ["error"] and "boom" in err["error"] and "RuntimeError" in err["error"]


def test_journeys_error_names_the_real_flag(repo, inputs, run_dir, capsys):
    args = ["resolve", "--root", str(repo), "--synthesis", str(inputs[0]), "--run-dir", str(run_dir)]
    assert cli(args) == 2
    assert "--journeys" in json.loads(capsys.readouterr().err)["error"]


def test_symlinked_graph_output_into_the_scan_root_is_rejected(repo, inputs, run_dir, capsys):
    (run_dir / "graphify-out").symlink_to(repo, target_is_directory=True)
    before = listing(repo)
    assert cli(args_for(repo, inputs, run_dir)) == 2
    assert "inside" in json.loads(capsys.readouterr().err)["error"]
    assert listing(repo) == before


def test_symlinked_calls_graph_into_the_scan_root_is_rejected(repo, inputs, run_dir, capsys):
    (run_dir / "graph.calls.json").symlink_to(repo / "planted.json")
    assert cli(args_for(repo, inputs, run_dir)) == 2
    assert "inside" in json.loads(capsys.readouterr().err)["error"]
    assert not (repo / "planted.json").exists()


def test_rerun_after_a_failed_run_leftovers_succeeds(repo, inputs, run_dir):
    def broken(root, out_dir, run=None):
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "graph.json").write_text("{}", encoding="utf-8")
        return out_dir / "graph.json"

    assert cli(args_for(repo, inputs, run_dir), build=broken) == 2
    assert cli(args_for(repo, inputs, run_dir)) == 0
    assert resolution(run_dir)["journeys"][0]["node_id"] is not None


def test_force_rerun_is_byte_identical(repo, inputs, run_dir):
    assert cli(args_for(repo, inputs, run_dir)) == 0
    names = ("exposure.resolution.json", "graph.calls.json", "graphify-out/graph.json")
    first = {n: (run_dir / n).read_bytes() for n in names}
    assert cli(args_for(repo, inputs, run_dir, "--force")) == 0
    assert {n: (run_dir / n).read_bytes() for n in names} == first


def test_failed_force_rerun_after_the_build_leaves_no_stale_resolution(repo, inputs, run_dir):
    assert cli(args_for(repo, inputs, run_dir)) == 0
    path = run_dir / "exposure.resolution.json"
    assert path.exists()

    def broken(root, out_dir, run=None):
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "graph.json").write_text("{}", encoding="utf-8")  # built, but not a graphify graph
        return out_dir / "graph.json"

    assert cli(args_for(repo, inputs, run_dir, "--force"), build=broken) == 2
    assert not path.exists()  # the old resolution must not sit beside the new graph.json
    assert cli(args_for(repo, inputs, run_dir)) == 0  # and the next plain run needs no --force


def test_resolve_refuses_a_case_variant_run_dir(repo, inputs, tmp_path, capsys):
    flipped = Path(str(repo).swapcase())
    if flipped == repo or not flipped.exists():
        pytest.skip("case-sensitive filesystem")
    before = listing(repo)
    assert cli(args_for(repo, inputs, flipped / "run")) == 2
    assert "inside the scan root" in json.loads(capsys.readouterr().err)["error"]
    assert listing(repo) == before


def test_resolve_refuses_a_run_dir_inside_the_synthesis_target(repo, inputs, tmp_path, capsys):
    # a ref run: --root is a snapshot, the synthesis target is the real repository
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    synthesis_path = inputs[0]
    doc = json.loads(synthesis_path.read_text(encoding="utf-8"))
    doc["target"] = str(repo)
    synthesis_path.write_text(json.dumps(doc), encoding="utf-8")
    before = listing(repo)
    assert cli(args_for(snapshot, inputs, repo / "run")) == 2
    assert "inside the scan root" in json.loads(capsys.readouterr().err)["error"]
    assert listing(repo) == before


def test_resolve_anchors_a_relative_target_at_the_synthesis_file_not_the_cwd(
    repo, inputs, tmp_path, capsys, monkeypatch
):
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    synthesis_path = inputs[0]
    doc = json.loads(synthesis_path.read_text(encoding="utf-8"))
    doc["target"] = os.path.relpath(repo, synthesis_path.parent)  # relative, and not what the cwd would give
    synthesis_path.write_text(json.dumps(doc), encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    before = listing(repo)
    assert cli(args_for(snapshot, inputs, repo / "run")) == 2
    assert "inside the scan root" in json.loads(capsys.readouterr().err)["error"]
    assert listing(repo) == before


MAIN = {"name": "main", "commit": "a" * 40}


def _synthesis_at(inputs, ref):
    doc = fixture_synthesis()
    if ref is not None:
        doc["ref"] = ref
    inputs[0].write_text(json.dumps(doc), encoding="utf-8")


@pytest.mark.parametrize(
    "scan_ref,synthesis_ref,names",
    [
        (None, MAIN, ["the working tree", "a" * 40]),
        (MAIN, None, ["the working tree", "a" * 40]),
        (MAIN, {"name": "main", "commit": "b" * 40}, ["a" * 40, "b" * 40]),
    ],
)
def test_synthesis_for_another_ref_than_the_scan_is_refused(
    scan_ref, synthesis_ref, names, repo, inputs, tmp_path, capsys
):
    run_dir = write_scan(tmp_path / "run", scan_ref)
    _synthesis_at(inputs, synthesis_ref)
    before = listing(run_dir)
    assert cli(args_for(repo, inputs, run_dir)) == 2
    error = json.loads(capsys.readouterr().err)["error"]
    assert all(name in error for name in names), error
    assert "re-run discover:synthesize on the current ref" in error
    assert listing(run_dir) == before  # a refused run writes nothing


def test_same_commit_under_another_ref_name_is_accepted(repo, inputs, tmp_path):
    run_dir = write_scan(tmp_path / "run", MAIN)
    _synthesis_at(inputs, {"name": "HEAD", "commit": "a" * 40})
    assert cli(args_for(repo, inputs, run_dir)) == 0


def test_exposure_finds_the_scan_through_the_resolver(repo, inputs, run_dir):
    assert next(run_dir.glob("depscan.*.json")).is_file()
    assert cli(args_for(repo, inputs, run_dir)) == 0


def test_a_directory_that_is_not_a_run_is_refused_with_the_remedy(repo, inputs, tmp_path, capsys):
    missing, empty = tmp_path / "missing", tmp_path / "empty"
    empty.mkdir()
    for not_a_run in (missing, empty):
        assert cli(args_for(repo, inputs, not_a_run)) == 2
        error = json.loads(capsys.readouterr().err)["error"]
        assert str(not_a_run) in error and "runfiles.py open" in error, error
    assert not missing.exists()
    assert list(empty.iterdir()) == []


def test_a_run_without_a_scan_is_refused(repo, inputs, tmp_path, capsys):
    run = runfiles.open_run(tmp_path, skill="discover:synthesize")
    assert cli(args_for(repo, inputs, run.directory)) == 2
    error = json.loads(capsys.readouterr().err)["error"]
    assert "depscan" in error and run.run_id in error, error


def test_a_scan_of_another_run_under_this_runs_name_is_refused(repo, inputs, tmp_path, capsys):
    mine, theirs = write_scan(tmp_path / "mine"), write_scan(tmp_path / "theirs")
    (mine / next(mine.glob("depscan.*.json")).name).write_bytes(next(theirs.glob("depscan.*.json")).read_bytes())
    assert cli(args_for(repo, inputs, mine)) == 2
    error = json.loads(capsys.readouterr().err)["error"]
    assert mine.name in error and theirs.name in error, error


@pytest.mark.parametrize("text", ["{", "[]", "{}", '{"ref": "main"}', '{"ref": {"name": "main"}}'])
def test_unusable_scan_is_refused_and_never_read_as_the_working_tree(text, repo, inputs, tmp_path, capsys):
    run_dir = write_scan(tmp_path / "run")
    scan = next(run_dir.glob("depscan.*.json"))
    try:
        document = json.loads(text)
    except ValueError:
        scan.write_text(text, encoding="utf-8")
    else:
        stamped = {**document, "run_id": run_dir.name} if isinstance(document, dict) else document
        scan.write_text(json.dumps(stamped), encoding="utf-8")
    assert cli(args_for(repo, inputs, run_dir)) == 2
    error = json.loads(capsys.readouterr().err)["error"]
    assert scan.name in error, error
    assert not (run_dir / "exposure.resolution.json").exists()
