# tests/test_exposure_gate.py
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

from exposure_fixture import (
    FIXTURE_FILES,
    WIDE_FILES,
    bfs_runner,
    fake_build,
    fake_build_wide,
    fixture_gate,
    line_of,
    wide_gate,
)
from exposure_gate import (
    CANDIDATES,
    GATES,
    GateInputError,
    _check,
    _contains,
    check_expect_text,
    choose,
    main,
    measure,
    validate_gate,
    verdict,
)
from exposurelib.codegraph import CALL_RELATIONS, build_graph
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


@pytest.mark.skipif(shutil.which("graphify") is None, reason="graphify not installed")
def test_live_graphify_agrees_with_bfs_runner_on_the_fixture(repo, tmp_path):
    live = measure(repo, fixture_gate(), tmp_path / "live", build=build_graph, runner=graphify_path)
    ref = measure(repo, fixture_gate(), tmp_path / "ref", build=fake_build, runner=bfs_runner)
    assert live["calls"] == ref["calls"] and live["raw"] == ref["raw"]


@pytest.mark.skipif(shutil.which("graphify") is None, reason="graphify not installed")
def test_live_graphify_agrees_with_bfs_runner_on_the_wide_fixture(tmp_path):
    repo = build_repo(tmp_path / "repo", WIDE_FILES)
    for name in CANDIDATES:
        relations = CANDIDATES[name]
        live = measure(repo, wide_gate(), tmp_path / f"live-{name}", build=build_graph, relations=relations)
        ref = measure(
            repo, wide_gate(), tmp_path / f"ref-{name}", build=fake_build_wide, runner=bfs_runner, relations=relations
        )
        assert live["calls"] == ref["calls"] and live["raw"] == ref["raw"], name


def test_no_negative_pairs_is_not_a_pass():
    assert verdict(_result(false=(0, 0)))["threshold_4"] is False


def test_gate_input_expecting_resolution_without_a_node_exits_2(repo, tmp_path, capsys):
    gate = fixture_gate()
    gate["journeys"][0].update(expect_resolved=True, expect_node=None)
    bad = tmp_path / "gate.json"
    bad.write_text(json.dumps(gate), encoding="utf-8")
    out = tmp_path / "result.json"
    assert main(["run", "--root", str(repo), "--input", str(bad), "--out", str(out)]) == 2
    assert "expect_resolved is true but expect_node is null" in json.loads(capsys.readouterr().err)["error"]
    assert not out.exists()


def test_expect_text_is_matched_on_word_boundaries(tmp_path):
    (tmp_path / "m.py").write_text("def main_loop():\n    subprocess.run([])\n", encoding="utf-8")
    offenders: list[str] = []
    _check(tmp_path, "m.py:1", "def main", offenders)  # "def main_loop" is not "def main"
    _check(tmp_path, "m.py:2", "subprocess.", offenders)  # a needle ending in punctuation still matches
    assert offenders == ["m.py:1 does not contain def main"]


def _drop(path, key):
    def mutate(gate):
        del _at(gate, path)[key]

    return mutate


def _set(path, key, value):
    def mutate(gate):
        _at(gate, path)[key] = value

    return mutate


def _at(gate, path):
    for step in path:
        gate = gate[step]
    return gate


J, D, S = ("journeys", 0), ("dependencies", 0), ("dependencies", 0, "sites", 0)
BAD_NODE = {"file": "a.py"}
REJECTIONS = [
    *[(f"{k} missing", _drop((), k), f"{k} must be a list") for k in ("journeys", "dependencies", "reachable")],
    *[(f"{k} not a list", _set((), k, {}), f"{k} must be a list") for k in ("journeys", "dependencies", "reachable")],
    *[
        (f"journey missing {k}", _drop(J, k), f"missing {k}")
        for k in ("id", "entry_point", "evidence", "expect_resolved", "expect_node")
    ],
    ("journey evidence not a list", _set(J, "evidence", "x"), "evidence must be a list"),
    ("journey expect_node malformed", _set(J, "expect_node", BAD_NODE), "expect_node must be null or an object"),
    ("journey expect_node not an object", _set(J, "expect_node", "x"), "expect_node must be null or an object"),
    ("dependency missing id", _drop(D, "id"), "needs id and a sites list"),
    ("dependency sites not a list", _set(D, "sites", {}), "needs id and a sites list"),
    ("site missing site", _drop(S, "site"), "each site needs site and expect_node"),
    ("site missing expect_node", _drop(S, "expect_node"), "each site needs site and expect_node"),
    ("site expect_node malformed", _set(S, "expect_node", BAD_NODE), "expect_node must be null or an object"),
]


@pytest.mark.parametrize(("label", "mutate", "message"), REJECTIONS, ids=[r[0] for r in REJECTIONS])
def test_validate_gate_rejects(label, mutate, message):
    gate = fixture_gate()
    mutate(gate)
    with pytest.raises(GateInputError, match=message):
        validate_gate(gate)


def test_validate_gate_rejects_non_objects():
    for bad in ([], "x", None):
        with pytest.raises(GateInputError, match="top level must be an object"):
            validate_gate(bad)
    for key, msg in (("journeys", "journey: must be an object"), ("dependencies", "dependency: must be an object")):
        gate = fixture_gate()
        gate[key] = ["x"]
        with pytest.raises(GateInputError, match=msg):
            validate_gate(gate)
    gate = fixture_gate()
    gate["dependencies"][0]["sites"] = ["x"]
    with pytest.raises(GateInputError, match="each site needs site and expect_node"):
        validate_gate(gate)


def test_validate_gate_accepts_the_fixture_gate():
    validate_gate(fixture_gate())


def _wide(tmp_path, name):
    repo = build_repo(tmp_path / name / "repo", WIDE_FILES)
    return measure(
        repo,
        wide_gate(),
        tmp_path / name / "work",
        build=fake_build_wide,
        runner=bfs_runner,
        relations=CANDIDATES[name],
    )


def test_measure_records_the_relations_and_the_links_kept_by_confidence(tmp_path):
    r = _wide(tmp_path, "calls_only")
    assert r["relations"] == ["calls", "indirect_call"]
    assert set(r["links_kept"]) <= {"calls", "indirect_call"}
    assert all(set(by) <= {"EXTRACTED", "INFERRED", "AMBIGUOUS"} for by in r["links_kept"].values())
    assert all("confidence" in pair for pair in r["pairs"])


def test_the_wide_fixture_tells_the_candidates_apart(tmp_path):
    false_reachable = {name: _wide(tmp_path, name)["calls"]["false_reachable"][0] for name in CANDIDATES}
    assert false_reachable["current"] > false_reachable["calls_only"]


def _row(passes, false, reached):
    return {"verdict": {"pass": passes}, "calls": {"false_reachable": [false, 40], "overall_recall": [reached, 7]}}


def _all_gates(row):
    return dict.fromkeys(GATES, row)


def test_choose_follows_the_fixed_rule():
    failing, clean, noisy, weak = _row(False, 0, 7), _row(True, 0, 7), _row(True, 1, 7), _row(True, 0, 5)
    assert choose({name: _all_gates(failing) for name in CANDIDATES}) is None
    one_gate_fails = {**_all_gates(clean), "repo": failing}
    assert (
        choose({"current": one_gate_fails, "calls_only": _all_gates(noisy), "constructor": _all_gates(failing)})
        == "calls_only"
    )
    assert (
        choose({"current": _all_gates(noisy), "calls_only": _all_gates(weak), "constructor": _all_gates(clean)})
        == "constructor"
    )
    assert (
        choose({"current": _all_gates(clean), "calls_only": _all_gates(clean), "constructor": _all_gates(clean)})
        == "calls_only"
    )


RESULTS = (
    Path(__file__).resolve().parents[1] / "docs" / "superpowers" / "decisions" / "data" / "2026-12-01-exposure-gate"
)


def test_the_relations_followed_are_the_measured_choice(tmp_path):
    summary = json.loads((RESULTS / "summary.json").read_text(encoding="utf-8"))
    assert tuple(CALL_RELATIONS) == CANDIDATES[summary["chosen"]]
    repo = build_repo(tmp_path / "repo", WIDE_FILES)
    result = measure(repo, wide_gate(), tmp_path / "work", build=fake_build_wide, runner=bfs_runner)
    assert verdict(result)["pass"] is True


def test_compare_names_the_repo_gate_by_a_stable_label_not_the_checkout(tmp_path, monkeypatch):
    import exposure_gate

    checkout = build_repo(tmp_path / "skills-wt-checkout-name", WIDE_FILES)
    plain = build_repo(tmp_path / "repo", WIDE_FILES)
    real = exposure_gate.measure
    monkeypatch.setattr(
        exposure_gate,
        "_gate_inputs",
        lambda tmp: {
            "base": (plain, wide_gate()),
            "wide": (plain, wide_gate()),
            "repo": (checkout, wide_gate()),
        },
    )
    monkeypatch.setattr(
        exposure_gate,
        "measure",
        lambda root, gate, work, relations: real(
            root, gate, work, build=fake_build_wide, runner=bfs_runner, relations=relations
        ),
    )
    out = tmp_path / "out"
    exposure_gate.compare(out)
    files = sorted(out.glob("*.json"))
    assert len(files) == 10
    assert all("checkout-name" not in f.read_text(encoding="utf-8") for f in files)
    assert json.loads((out / "repo-constructor.json").read_text(encoding="utf-8"))["repo"] == "skills"


K = ("reachable", 0)
NEW_REJECTIONS = [
    ("expect_resolved not a bool", _set(J, "expect_resolved", "yes"), "expect_resolved must be true or false"),
    ("journey expect_text not a string", _set(J, "expect_text", 5), "expect_text must be absent, null or a non"),
    ("journey expect_text empty", _set(J, "expect_text", ""), "expect_text must be absent, null or a non"),
    ("site expect_text not a string", _set(S, "expect_text", ["x"]), "expect_text must be absent, null or a non"),
    ("site expect_text blank", _set(S, "expect_text", "  "), "expect_text must be absent, null or a non"),
    ("reachable item not an object", _set((), "reachable", ["x"]), "each item needs string journey"),
    ("reachable journey not a string", _set(K, "journey", 3), "each item needs string journey"),
    ("reachable dependency missing", _drop(K, "dependency"), "each item needs string journey"),
    ("reachable blind_spot missing", _drop(K, "blind_spot"), "each item needs string journey"),
    ("expect_node without file", _set(J, "expect_node", {"name": "x"}), "expect_node must be null or an object"),
    ("expect_node without name", _set(J, "expect_node", {"file": "x"}), "expect_node must be null or an object"),
]


@pytest.mark.parametrize(("label", "mutate", "message"), NEW_REJECTIONS, ids=[r[0] for r in NEW_REJECTIONS])
def test_validate_gate_rejects_more(label, mutate, message):
    gate = fixture_gate()
    mutate(gate)
    with pytest.raises(GateInputError, match=message):
        validate_gate(gate)


def test_bad_expect_text_exits_2_not_a_traceback(repo, tmp_path, capsys):
    gate = fixture_gate()
    gate["journeys"][0]["expect_text"] = 5
    path = tmp_path / "gate.json"
    path.write_text(json.dumps(gate), encoding="utf-8")
    assert main(["run", "--root", str(repo), "--input", str(path), "--out", str(tmp_path / "r.json")]) == 2
    assert "expect_text" in capsys.readouterr().err


def test_an_empty_needle_matches_nothing_instead_of_raising():
    assert _contains("anything", "") is False


def test_the_labeled_repo_gate_input_matches_the_tree():
    root = Path(__file__).resolve().parents[1]
    gate = json.loads((root / "tests" / "fixtures" / "exposure" / "gate_skills.json").read_text(encoding="utf-8"))
    validate_gate(gate)
    assert check_expect_text(root, gate) == []


def test_every_repo_gate_journey_carries_one_non_code_distractor():
    root = Path(__file__).resolve().parents[1]
    gate = json.loads((root / "tests" / "fixtures" / "exposure" / "gate_skills.json").read_text(encoding="utf-8"))
    for journey in gate["journeys"]:
        file = journey["expect_node"]["file"]
        parsed = []
        for entry in journey["evidence"]:
            match = re.fullmatch(r"(.+):(\d+)", entry)
            assert match, f"{journey['id']}: evidence {entry!r} is not path:line"
            parsed.append((match.group(1), match.group(2)))
        others = [(path, line) for path, line in parsed if path != file]
        assert len(others) == 1, journey["id"]
        # The distractor is the literal README.md:88 pinned in tests/exposure_gate.py, a Markdown file that exists.
        assert others[0] == ("README.md", "88"), (journey["id"], others[0])
        assert (root / others[0][0]).is_file(), journey["id"]


def test_measure_never_records_the_checkout_name(repo, tmp_path):
    named = build_repo(tmp_path / "skills-wt-checkout-name", FIXTURE_FILES)
    r = measure(named, fixture_gate(), tmp_path / "work", build=fake_build, runner=bfs_runner)
    assert r["repo"] == "unlabeled"


def test_choose_refuses_a_candidate_missing_a_gate():
    clean = _row(True, 0, 7)
    partial = {g: clean for g in GATES if g != "repo"}
    assert choose({"current": partial}) is None
    assert choose({"current": partial, "calls_only": _all_gates(clean)}) == "calls_only"
    assert choose({"current": {}}) is None
