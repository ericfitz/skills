# tests/test_exposure_gate.py
import json
import shutil
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

from exposure_fixture import FIXTURE_FILES, RECORDED_GRAPH, bfs_runner, fake_build, fixture_gate, line_of
from exposure_gate import check_expect_text, main, measure, sem_site_disagreements, verdict
from exposurelib.codegraph import build_graph, load_graph
from exposurelib.pathquery import graphify_path
from repobuilder import build_repo

PILOT_CALLS = {"static_recall": [5, 5], "overall_recall": [5, 7], "false_reachable": [0, 13]}


@pytest.fixture
def repo(tmp_path):
    return build_repo(tmp_path / "repo", FIXTURE_FILES)


def test_fixture_measure_matches_the_pilot(repo, tmp_path):
    r = measure(repo, fixture_gate(), tmp_path / "work", build=fake_build, runner=bfs_runner)
    assert r["calls"] == PILOT_CALLS
    assert r["raw"]["false_reachable"] == [5, 13] and r["wrong_entries"] == 0
    assert r["raw"]["overall_recall"] == [6, 7]
    assert r["entries"] == [5, 5] and r["sites"] == [4, 4]


def test_fixture_verdict_lines(repo, tmp_path):
    r = measure(repo, fixture_gate(), tmp_path / "work", build=fake_build, runner=bfs_runner)
    v = verdict(r)
    assert v == {
        "threshold_1": True,
        "threshold_2": True,
        "threshold_3": True,
        "threshold_4": True,
        "threshold_5": True,
        "pass": True,
    }


def _result(sites=(9, 10), entries=(6, 10), wrong=0, static=(9, 10), false=(0, 20), overall=(6, 10)):
    return {
        "sites": list(sites),
        "entries": list(entries),
        "wrong_entries": wrong,
        "calls": {"static_recall": list(static), "overall_recall": list(overall), "false_reachable": list(false)},
    }


def test_verdict_boundaries():
    assert verdict(_result())["pass"] is True
    assert verdict(_result(sites=(899, 1000)))["threshold_1"] is False
    assert verdict(_result(sites=(900, 1000)))["threshold_1"] is True
    assert verdict(_result(entries=(10, 10), wrong=1))["threshold_2"] is False
    assert verdict(_result(entries=(59, 100)))["threshold_2"] is False
    assert verdict(_result(static=(899, 1000)))["threshold_3"] is False
    assert verdict(_result(false=(1, 20)))["threshold_4"] is True
    assert verdict(_result(false=(2, 20)))["threshold_4"] is False
    assert verdict(_result(overall=(59, 100)))["threshold_5"] is False
    assert verdict(_result(sites=(0, 0)))["threshold_1"] is False  # nothing measured is not a pass


def test_stale_gate_input_fails_fast(repo, tmp_path, capsys):
    gate = fixture_gate()
    gate["dependencies"][0]["sites"][1]["expect_text"] = "no such text"
    gate_file = tmp_path / "gate.json"
    gate_file.write_text(json.dumps(gate))
    out = tmp_path / "out.json"
    code = main(["run", "--root", str(repo), "--input", str(gate_file), "--out", str(out)])
    err = capsys.readouterr().err
    assert code == 2 and "app/db.py:" in err and "does not contain no such text" in err
    assert not out.exists()


def test_check_expect_text_covers_journey_evidence_and_sites(repo):
    gate = fixture_gate()
    ok = line_of("cli.py", "set_defaults")
    gate["journeys"][4]["expect_text"] = "set_defaults"
    assert check_expect_text(repo, gate) == []
    gate["journeys"][4]["expect_text"] = "nope"
    assert check_expect_text(repo, gate) == [f"cli.py:{ok} does not contain nope"]
    gate["journeys"][4]["expect_text"] = None
    gate["dependencies"][1]["sites"][0]["expect_text"] = "redis"
    gate["dependencies"][1]["sites"][0]["site"] = "app/cache.py:999"
    assert check_expect_text(repo, gate) == ["app/cache.py:999 does not contain redis"]


def _sem_run(entities):
    def run(argv, **kwargs):
        assert argv[:3] == ["sem", "graph", "--json"]
        return type("R", (), {"returncode": 0, "stdout": json.dumps({"entities": entities}), "stderr": ""})()

    return run


def _entity(name, file, start, end, kind="function"):
    return {"name": name, "entityType": kind, "filePath": file, "startLine": start, "endLine": end}


def test_sem_module_level_site_agrees_with_the_file_node(repo):
    graph = load_graph(RECORDED_GRAPH)
    site = f"app/metrics.py:{line_of('app/metrics.py', 'StatsClient')}"
    run = _sem_run([_entity("incr", "app/metrics.py", 6, 7)])
    assert sem_site_disagreements(repo, graph, [site], run=run) == {"measured": True, "sites": 1, "disagreements": 0}


def test_sem_different_enclosing_name_is_a_disagreement(repo):
    graph = load_graph(RECORDED_GRAPH)
    site = f"app/db.py:{line_of('app/db.py', 'psycopg.connect')}"
    run = _sem_run([_entity("other", "app/db.py", 5, 8)])
    assert sem_site_disagreements(repo, graph, [site], run=run) == {"measured": True, "sites": 1, "disagreements": 1}


def test_sem_same_name_agrees_and_not_code_sites_are_skipped(repo):
    graph = load_graph(RECORDED_GRAPH)
    sites = [f"app/db.py:{line_of('app/db.py', 'psycopg.connect')}", "docker-compose.yml:3"]
    run = _sem_run([_entity("connect", "app/db.py", 6, 7)])
    assert sem_site_disagreements(repo, graph, sites, run=run) == {"measured": True, "sites": 1, "disagreements": 0}


def test_sem_absent_is_not_measured(repo):
    def run(*a, **k):
        raise FileNotFoundError("sem")

    graph = load_graph(RECORDED_GRAPH)
    assert sem_site_disagreements(repo, graph, ["app/db.py:7"], run=run)["measured"] is False


@pytest.mark.skipif(shutil.which("graphify") is None, reason="graphify not installed")
def test_live_graphify_agrees_with_bfs_runner_on_the_fixture(repo, tmp_path):
    live = measure(repo, fixture_gate(), tmp_path / "live", build=build_graph, runner=graphify_path)
    ref = measure(repo, fixture_gate(), tmp_path / "ref", build=fake_build, runner=bfs_runner)
    assert live["calls"] == ref["calls"] and live["raw"] == ref["raw"]
