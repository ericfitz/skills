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
    FIXTURE_FILES,
    bfs_runner,
    fake_build,
    fixture_journeys,
    fixture_journeys_md,
    fixture_synthesis,
    line_of,
)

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
    return tmp_path / "run"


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
    yield "not_an_object", []
    yield "null", None
    yield "no_target", {k: v for k, v in good.items() if k != "target"}
    yield "target_not_string", good | {"target": 5}
    yield "ref_string", good | {"ref": "main"}
    yield "ref_missing_commit", good | {"ref": {"name": "main"}}
    yield "ref_commit_not_string", good | {"ref": {"name": "main", "commit": 7}}
    yield "no_inventory", {k: v for k, v in good.items() if k != "inventory"}
    yield (
        "category_failed",
        good | {"inventory": {"categories": {**good["inventory"]["categories"], "service": {"status": "failed"}}}},
    )


@pytest.mark.parametrize(("label", "doc"), list(_bad_synthesis_cases()), ids=lambda v: v if isinstance(v, str) else "")
def test_malformed_synthesis_is_one_named_error(label, doc, repo, inputs, run_dir, capsys):
    inputs[0].write_text(json.dumps(doc), encoding="utf-8")
    assert cli(args_for(repo, inputs, run_dir)) == 2
    err = json.loads(capsys.readouterr().err)
    assert list(err) == ["error"] and err["error"]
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
    assert "graph" in json.loads(capsys.readouterr().err)["error"]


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
    assert "error" in json.loads(result.stderr)
    assert "Traceback" not in result.stderr


def test_unknown_subcommand_is_json_usage_error():
    result = subprocess.run([sys.executable, str(SCRIPT), "bogus"], capture_output=True, text=True)
    assert result.returncode == 2 and "error" in json.loads(result.stderr)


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
