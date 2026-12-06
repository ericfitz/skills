# tests/test_contract_refs.py
import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "discover" / "scripts" / "validate.py"
sys.path.insert(0, str(REPO / "discover" / "scripts"))

from stderr_json import last_error
from contractrefs import is_trimmed, journey_errors, kept_journey_ids, matrix_errors, persona_errors

EXAMPLES = REPO / "discover" / "references" / "contracts" / "examples"


def load(name):
    return json.loads((EXAMPLES / f"{name}.example.json").read_text())


@pytest.fixture
def P():
    return load("personas")


@pytest.fixture
def J():
    return load("journeys")


@pytest.fixture
def M():
    return load("access-matrix")


def has(errors, path, *needles):
    return any(e.startswith(path) and all(n in e for n in needles) for e in errors)


def test_baseline(P, J, M):
    assert persona_errors(P) == []
    assert journey_errors(J, P) == []
    assert journey_errors(J) == []
    assert matrix_errors(M, P, J) == []
    assert kept_journey_ids(J) == ["J1", "J2"]
    assert is_trimmed(J["candidates"][2]) and not is_trimmed(J["candidates"][0]) and not is_trimmed("x")


def test_legacy_shape(J):
    for c in J["candidates"]:
        for k in ("persona_id", "status", "trim_reason"):
            c.pop(k)
    del J["clusters"]
    assert journey_errors(J) == []


# Personas


def test_duplicate_persona(P):
    P["personas"][1]["id"] = "P1"
    assert has(persona_errors(P), "$.personas[1].id", "'P1'")


def test_persona_without_evidence(P):
    assert persona_errors(P) == []
    del P["assumptions"]
    assert has(persona_errors(P), "$.personas[3]", "'P4'")
    P["personas"][3]["user_supplied"] = True
    assert persona_errors(P) == []


def test_persona_assumption_unknown_id(P):
    P["assumptions"][0]["persona_ids"] = ["P9"]
    errs = persona_errors(P)
    assert has(errs, "$.assumptions[0].persona_ids[0]", "'P9'")
    assert has(errs, "$.personas[3]", "'P4'")


# Journeys


def test_duplicate_journey(J):
    J["candidates"][1]["id"] = "J1"
    assert has(journey_errors(J), "$.candidates[1].id", "'J1'")


def test_bad_status(J):
    J["candidates"][0]["status"] = "paused"
    assert has(journey_errors(J), "$.candidates[0].status", "'paused'")


@pytest.mark.parametrize("mode", ["null", "empty", "missing"])
def test_trimmed_needs_reason(J, mode):
    if mode == "null":
        J["candidates"][2]["trim_reason"] = None
    elif mode == "empty":
        J["candidates"][2]["trim_reason"] = ""
    else:
        del J["candidates"][2]["trim_reason"]
    assert has(journey_errors(J), "$.candidates[2].trim_reason")


def test_kept_with_reason(J):
    J["candidates"][0]["trim_reason"] = "why"
    assert has(journey_errors(J), "$.candidates[0].trim_reason")


def test_kept_depends_on_trimmed(J):
    J["candidates"][1]["depends_on"] = ["J3"]
    assert has(journey_errors(J), "$.candidates[1].depends_on", "'J3'")
    J["candidates"][1]["depends_on"] = ["J1"]
    J["candidates"][2]["depends_on"] = ["J1"]
    assert journey_errors(J) == []


def test_cluster_rules(J):
    J["clusters"].append(copy.deepcopy(J["clusters"][0]))
    errs = journey_errors(J)
    assert has(errs, "$.clusters[1].id", "'C1'")
    assert has(errs, "$.candidates[0]", "more than one cluster")


def test_cluster_unknown_member(J):
    J["clusters"][0]["journey_ids"].append("J9")
    assert has(journey_errors(J), "$.clusters[0].journey_ids[3]", "'J9'")


def test_candidate_in_no_cluster(J):
    J["clusters"][0]["journey_ids"].remove("J3")
    assert has(journey_errors(J), "$.candidates[2]", "'J3'", "no cluster")


def test_same_cluster_listed_twice(J):
    J["clusters"][0]["journey_ids"].append("J1")
    assert has(journey_errors(J), "$.candidates[0]", "more than one cluster")


def test_empty_clusters_report_each(J):
    J["clusters"] = []
    errs = journey_errors(J)
    for i, jid in enumerate(("J1", "J2", "J3")):
        assert has(errs, f"$.candidates[{i}]", repr(jid))


def test_personas_in_scope_passed(P, J):
    J["candidates"][0]["persona_id"] = "P9"
    assert has(journey_errors(J, P), "$.candidates[0].persona_id", "'P9'")
    del J["candidates"][1]["persona_id"]
    assert has(journey_errors(J, P), "$.candidates[1].persona_id")
    del J["clusters"]
    assert has(journey_errors(J, P), "$.clusters")


def test_personas_in_scope_embedded(P, J):
    J["personas"] = P
    assert journey_errors(J) == []
    J["candidates"][0]["persona_id"] = "P9"
    assert has(journey_errors(J), "$.candidates[0].persona_id", "'P9'")
    del J["candidates"][1]["persona_id"]
    assert has(journey_errors(J), "$.candidates[1].persona_id")
    del J["clusters"]
    assert has(journey_errors(J), "$.clusters")


def test_embedded_personas_rules(P, J):
    P["personas"][1]["id"] = "P1"
    J["personas"] = P
    assert has(journey_errors(J), "$.personas", "'P1'")


def test_no_personas_in_scope_ignores_persona_id(J):
    J["candidates"][0]["persona_id"] = "P9"
    assert journey_errors(J) == []


# Matrix


def test_matrix_unknown_ids(P, J, M):
    M["cells"][0]["persona_id"] = "P9"
    M["cells"][1]["journey_id"] = "J9"
    errs = matrix_errors(M, P, J)
    assert has(errs, "$.cells[0].persona_id", "'P9'")
    assert has(errs, "$.cells[1].journey_id", "'J9'")


def test_matrix_trimmed_journey(P, J, M):
    M["cells"][0]["journey_id"] = "J3"
    assert has(matrix_errors(M, P, J), "$.cells[0].journey_id", "'J3'", "is trimmed")


def test_matrix_duplicate_and_missing(P, J, M):
    M["cells"].append(copy.deepcopy(M["cells"][0]))
    assert has(matrix_errors(M, P, J), "$.cells[8]", "duplicate", "'P1'", "'J1'")
    M["cells"].pop()
    M["cells"].pop(0)
    errs = matrix_errors(M, P, J)
    assert has(errs, "$.cells:", "missing", "'P1'", "'J1'")
    assert len([e for e in errs if "missing" in e]) == 1


def test_matrix_condition(P, J, M):
    M["cells"][1]["condition"] = None
    assert has(matrix_errors(M, P, J), "$.cells[1].condition")
    M["cells"][1]["condition"] = "x"
    M["cells"][0]["condition"] = "x"
    assert has(matrix_errors(M, P, J), "$.cells[0].condition")


@pytest.mark.parametrize(
    "idx,patch,path",
    [
        (0, {"evidence": []}, "$.cells[0].evidence"),
        (4, {"doc_evidence": []}, "$.cells[4].doc_evidence"),
        (1, {"evidence": []}, "$.cells[1].basis"),
        (1, {"doc_evidence": []}, "$.cells[1].basis"),
        (5, {"access": "allowed"}, "$.cells[5].basis"),
        (5, {"basis": "code", "evidence": ["x:1"]}, "$.cells[5].basis"),
    ],
)
def test_matrix_basis(P, J, M, idx, patch, path):
    M["cells"][idx].update(patch)
    assert has(matrix_errors(M, P, J), path)


def test_matrix_conflict(P, J, M):
    c = M["cells"][3]["doc_code_conflict"]
    c["docs_say"] = "allowed"
    assert has(matrix_errors(M, P, J), "$.cells[3].doc_code_conflict", "differ")
    c["docs_say"] = "allowed"
    c["code_says"] = "denied"
    errs = matrix_errors(M, P, J)
    assert has(errs, "$.cells[3].doc_code_conflict", "must equal code_says")
    assert not has(errs, "$.cells[3].doc_code_conflict", "differ")
    c["docs_say"] = "denied"
    c["code_says"] = "allowed"
    M["cells"][3]["basis"] = "code"
    assert has(matrix_errors(M, P, J), "$.cells[3].doc_code_conflict", "code_and_docs")


def test_matrix_assumptions(P, J, M):
    assert M["assumptions"][0]["persona_id"] == "P4"
    M["assumptions"].append({"claim": "c", "why_unconfirmed": "w", "persona_id": "P9"})
    M["assumptions"].append({"claim": "c", "why_unconfirmed": "w", "journey_id": "J9"})
    M["assumptions"].append({"claim": "c", "why_unconfirmed": "w", "persona_id": None, "journey_id": None})
    errs = matrix_errors(M, P, J)
    assert has(errs, "$.assumptions[1].persona_id", "'P9'")
    assert has(errs, "$.assumptions[2].journey_id", "'J9'")
    assert len(errs) == 2


def test_matrix_without_personas(J, M):
    assert matrix_errors(M, None, J) == []
    M["cells"][0]["persona_id"] = "P9"
    M["assumptions"][0]["persona_id"] = "P9"
    assert matrix_errors(M, None, J) == []
    M["cells"].pop(1)
    assert matrix_errors(M, None, J) == []


def test_matrix_without_personas_other_rules(J, M):
    M["cells"][0]["journey_id"] = "J9"
    assert has(matrix_errors(M, None, J), "$.cells[0].journey_id", "'J9'")
    M["cells"][0]["journey_id"] = "J3"
    assert has(matrix_errors(M, None, J), "$.cells[0].journey_id", "is trimmed")
    M["cells"][0]["journey_id"] = "J1"
    M["cells"].append(copy.deepcopy(M["cells"][0]))
    assert has(matrix_errors(M, None, J), "$.cells[8]", "duplicate")
    M["cells"].pop()
    M["cells"][1]["condition"] = None
    assert has(matrix_errors(M, None, J), "$.cells[1].condition")


# Malformed shapes never raise


def _bad_docs():
    return [
        [],
        None,
        "x",
        {"candidates": {}},
        {"candidates": [7]},
        {"clusters": "x"},
        {"cells": [None]},
        {"personas": [{"id": 7}], "candidates": [{"id": 7}], "cells": [{"persona_id": 7, "journey_id": 7}]},
    ]


@pytest.mark.parametrize("doc", _bad_docs(), ids=lambda d: repr(d)[:40])
@pytest.mark.parametrize("which", ["personas", "journeys", "matrix"])
def test_malformed_never_raises(P, J, M, which, doc):
    if which == "personas":
        errs = persona_errors(doc)
    elif which == "journeys":
        errs = journey_errors(doc, P)
    else:
        errs = matrix_errors(doc, P, J)
    assert errs and all(isinstance(e, str) for e in errs)


def test_malformed_specific_paths(P, J, M):
    assert has(journey_errors({**J, "clusters": "x"}, P), "$.clusters:", "expected array")
    assert has(matrix_errors({**M, "cells": [None]}, P, J), "$.cells[0]:", "expected object")


def test_non_string_persona_id(P, J):
    J["candidates"][0]["persona_id"] = 7
    assert has(journey_errors(J, P), "$.candidates[0].persona_id", "expected string")


def test_non_string_assumption_ids(P, J, M):
    M["assumptions"][0]["persona_id"] = 7
    M["assumptions"][0]["journey_id"] = ["J1"]
    errs = matrix_errors(M, P, J)
    assert has(errs, "$.assumptions[0].persona_id", "expected string")
    assert has(errs, "$.assumptions[0].journey_id", "expected string")


def test_malformed_context_never_raises(M):
    for bad in ([], None, "x", {"candidates": "x"}, {"personas": "x"}):
        assert isinstance(matrix_errors(M, bad, bad), list)
        assert isinstance(journey_errors({"candidates": [{"id": "J1", "persona_id": "P1"}], "clusters": []}, bad), list)


def test_malformed_ids_in_sub_entries(P, J, M):
    J["candidates"][0]["id"] = 7
    J["candidates"][1]["depends_on"] = [7, ["x"]]
    J["clusters"][0]["journey_ids"] = [7, {}, "J2"]
    assert has(journey_errors(J, P), "$.candidates[0].id", "expected string")
    M["cells"][0]["persona_id"] = ["P1"]
    M["assumptions"][0]["journey_id"] = 7
    assert matrix_errors(M, P, load("journeys"))


# Missing versus wrong type (#145)


def at(errors, path):
    """Every error recorded at exactly this path."""
    return [e for e in errors if e.startswith(f"{path}: ")]


def test_missing_required_list_reads_missing(P, J, M):
    del P["personas"]
    assert at(persona_errors(P), "$.personas") == ["$.personas: missing"]
    del J["clusters"][0]["journey_ids"]
    assert at(journey_errors(J), "$.clusters[0].journey_ids") == ["$.clusters[0].journey_ids: missing"]
    del M["cells"]
    assert at(matrix_errors(M, load("personas"), load("journeys")), "$.cells") == ["$.cells: missing"]


def test_missing_candidates_reads_missing(J):
    del J["candidates"]
    assert at(journey_errors(J), "$.candidates") == ["$.candidates: missing"]


def test_wrong_type_list_still_reads_expected_array(P, J, M):
    P["personas"] = None
    assert at(persona_errors(P), "$.personas") == ["$.personas: expected array"]
    J["clusters"][0]["journey_ids"] = "J1"
    assert at(journey_errors(J), "$.clusters[0].journey_ids") == ["$.clusters[0].journey_ids: expected array"]
    M["cells"] = "x"
    assert at(matrix_errors(M, load("personas"), load("journeys")), "$.cells") == ["$.cells: expected array"]


def test_wrong_type_candidates_still_reads_expected_array(J):
    J["candidates"] = {}
    assert at(journey_errors(J), "$.candidates") == ["$.candidates: expected array"]


def test_missing_required_id_reads_missing(P, J, M):
    del P["personas"][0]["id"]
    assert at(persona_errors(P), "$.personas[0].id") == ["$.personas[0].id: missing"]
    kept = load("journeys")
    del J["candidates"][0]["id"]
    del J["clusters"][0]["id"]
    errs = journey_errors(J)
    assert at(errs, "$.candidates[0].id") == ["$.candidates[0].id: missing"]
    assert at(errs, "$.clusters[0].id") == ["$.clusters[0].id: missing"]
    del M["cells"][0]["persona_id"]
    del M["cells"][1]["journey_id"]
    errs = matrix_errors(M, load("personas"), kept)
    assert at(errs, "$.cells[0].persona_id") == ["$.cells[0].persona_id: missing"]
    assert at(errs, "$.cells[1].journey_id") == ["$.cells[1].journey_id: missing"]


def test_wrong_type_id_still_reads_expected_string(P, J, M):
    P["personas"][0]["id"] = None
    assert at(persona_errors(P), "$.personas[0].id") == ["$.personas[0].id: expected string"]
    kept = load("journeys")
    J["candidates"][0]["id"] = 7
    J["clusters"][0]["id"] = ["C1"]
    errs = journey_errors(J)
    assert at(errs, "$.candidates[0].id") == ["$.candidates[0].id: expected string"]
    assert at(errs, "$.clusters[0].id") == ["$.clusters[0].id: expected string"]
    M["cells"][0]["persona_id"] = 7
    M["cells"][1]["journey_id"] = None
    errs = matrix_errors(M, load("personas"), kept)
    assert at(errs, "$.cells[0].persona_id") == ["$.cells[0].persona_id: expected string"]
    assert at(errs, "$.cells[1].journey_id") == ["$.cells[1].journey_id: expected string"]


# CLI


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True)


def write(tmp_path, name, doc):
    p = tmp_path / name
    p.write_text(json.dumps(doc))
    return p


def ex(name):
    return EXAMPLES / f"{name}.example.json"


def errors(result):
    assert result.stdout == ""
    return json.loads(result.stderr)["errors"]


def usage_error(result):
    assert result.returncode == 2 and result.stdout == ""
    return last_error(result.stderr, only=True)["error"]


def test_cli_examples_valid():
    for args in (
        ("personas", ex("personas")),
        ("journeys", ex("journeys"), "--personas", ex("personas")),
        ("access-matrix", ex("access-matrix"), "--personas", ex("personas"), "--journeys", ex("journeys")),
    ):
        r = run(*args)
        assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_cli_journeys_without_personas_flag():
    r = run("journeys", ex("journeys"))
    assert r.returncode == 1
    assert any("pass --personas" in e for e in errors(r))


def test_cli_journeys_unknown_persona(tmp_path, J):
    J["candidates"][0]["persona_id"] = "P9"
    r = run("journeys", write(tmp_path, "j.json", J), "--personas", ex("personas"))
    assert r.returncode == 1
    assert any("'P9'" in e for e in errors(r))


def test_cli_journeys_legacy_valid(tmp_path, J):
    for c in J["candidates"]:
        for k in ("persona_id", "status", "trim_reason"):
            c.pop(k)
    del J["clusters"]
    assert run("journeys", write(tmp_path, "j.json", J)).returncode == 0


def test_cli_matrix_unknown_journey(tmp_path, M):
    M["cells"][0]["journey_id"] = "J9"
    r = run("access-matrix", write(tmp_path, "m.json", M), "--personas", ex("personas"), "--journeys", ex("journeys"))
    assert r.returncode == 1
    assert any("'J9'" in e for e in errors(r))


def test_cli_matrix_requires_both_flags():
    assert "usage" in usage_error(run("access-matrix", ex("access-matrix"), "--personas", ex("personas")))
    assert "usage" in usage_error(run("access-matrix", ex("access-matrix"), "--journeys", ex("journeys")))


def test_cli_flag_misuse(tmp_path):
    x = write(tmp_path, "x.json", {})
    usage_error(run("personas", ex("personas"), "--personas", x))
    usage_error(run("personas", ex("personas"), "--journeys", x))
    usage_error(run("synthesis", ex("synthesis"), "--personas", x))
    usage_error(run("journeys", ex("journeys"), "--journeys", x))


def test_cli_personas_flag_with_embedded(tmp_path, J, P):
    J["personas"] = P
    usage_error(run("journeys", write(tmp_path, "j.json", J), "--personas", ex("personas")))


def test_cli_embedded_personas(tmp_path, J, P):
    J["personas"] = P
    assert run("journeys", write(tmp_path, "j.json", J)).returncode == 0
    P["personas"][0]["kind"] = "robot"
    r = run("journeys", write(tmp_path, "j2.json", J))
    assert r.returncode == 1
    assert any(e.startswith("$.personas") and "robot" in e for e in errors(r))


def test_cli_missing_supplied_file(tmp_path):
    msg = usage_error(run("journeys", ex("journeys"), "--personas", tmp_path / "nope.json"))
    assert "cannot read" in msg


def test_cli_invalid_supplied_file(tmp_path, J):
    del J["candidates"]
    r = run(
        "access-matrix", ex("access-matrix"), "--personas", ex("personas"), "--journeys", write(tmp_path, "j.json", J)
    )
    assert r.returncode == 1
    errs = errors(r)
    assert errs and all(e.startswith("--journeys: ") for e in errs)


def test_cli_invalid_personas_file_prefixed(tmp_path, P):
    P["personas"][0]["kind"] = "robot"
    r = run(
        "access-matrix", ex("access-matrix"), "--personas", write(tmp_path, "p.json", P), "--journeys", ex("journeys")
    )
    assert r.returncode == 1
    assert all(e.startswith("--personas: ") for e in errors(r))


def test_cli_personas_reference_rules(tmp_path, P):
    P["assumptions"][0]["persona_ids"] = ["P9"]
    r = run("personas", write(tmp_path, "p.json", P))
    assert r.returncode == 1
    assert any("'P9'" in e for e in errors(r))


def test_cli_empty_flag_values_are_not_ignored(tmp_path):
    assert "usage" in usage_error(run("personas", ex("personas"), "--personas", ""))
    assert "usage" in usage_error(run("journeys", ex("journeys"), "--journeys", ""))
    assert "cannot read" in usage_error(run("journeys", ex("journeys"), "--personas", ""))
    assert "cannot read" in usage_error(
        run("access-matrix", ex("access-matrix"), "--personas", "", "--journeys", ex("journeys"))
    )


@pytest.mark.parametrize("contract", ["journeys", "access-matrix"])
def test_cli_personas_file_runs_persona_rules(tmp_path, P, contract):
    P["personas"][0]["evidence"] = []
    P["assumptions"] = []
    P["personas"].append(dict(P["personas"][0]))
    f = write(tmp_path, "p.json", P)
    if contract == "journeys":
        r = run("journeys", ex("journeys"), "--personas", f)
    else:
        r = run("access-matrix", ex("access-matrix"), "--personas", f, "--journeys", ex("journeys"))
    assert r.returncode == 1
    errs = errors(r)
    assert errs and all(e.startswith("--personas: ") for e in errs)
    assert any("evidence" in e for e in errs) and any("duplicate" in e.lower() for e in errs)


# CLI, --run: the companions come from the run


sys.path.insert(0, str(REPO / "tests"))

import runfiles
from runfiles_fixtures import foreign, install, new_run


def run_validate(run_, contract, *flags):
    return run(contract, "--run", run_.run_id, *flags)


def draft(run_, key, doc):
    path = runfiles.claim_draft(run_, key)
    path.write_text(json.dumps({**doc, "run_id": run_.run_id}))
    return path


def sealed_run(tmp_path, *stems):
    """A run holding the sealed examples of ``stems``."""
    target = tmp_path / "repo"
    target.mkdir(exist_ok=True)
    run_ = new_run(target, skill="discover:access-matrix")
    for stem in stems:
        install(run_, f"{stem}.json", ex(stem))
    return run_


def test_access_matrix_reads_its_companions_from_the_run(tmp_path, M):
    run_ = sealed_run(tmp_path, "personas", "journeys")
    draft(run_, "access-matrix.json", M)
    r = run_validate(run_, "access-matrix")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == str(runfiles.sealed_path(run_, "access-matrix.json"))
    assert run_validate(run_, "access-matrix").returncode == 0  # re-validated in place
    runfiles.sealed_path(run_, "journeys.json").unlink()
    message = usage_error(run_validate(run_, "access-matrix"))
    assert "journeys.json" in message and run_.run_id in message


def test_access_matrix_needs_a_sealed_companion_not_a_draft(tmp_path, M):
    run_ = sealed_run(tmp_path, "personas")
    draft(run_, "access-matrix.json", M)
    draft(run_, "journeys.json", load("journeys"))
    assert "journeys.json" in usage_error(run_validate(run_, "access-matrix"))
    assert runfiles.draft_path(run_, "access-matrix.json").is_file()  # nothing was sealed


def test_a_companion_of_another_run_is_rejected(tmp_path, M):
    mine = sealed_run(tmp_path, "personas", "journeys")
    theirs = sealed_run(tmp_path, "personas")
    foreign(mine, theirs, "personas.json")
    draft(mine, "access-matrix.json", M)
    message = usage_error(run_validate(mine, "access-matrix"))
    assert mine.run_id in message and theirs.run_id in message
    assert not runfiles.sealed_path(mine, "access-matrix.json").exists()


def test_journeys_reads_the_runs_sealed_personas(tmp_path, J):
    run_ = sealed_run(tmp_path, "personas")
    draft(run_, "journeys.json", J)
    r = run_validate(run_, "journeys")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == str(runfiles.sealed_path(run_, "journeys.json"))


def test_journeys_without_sealed_personas_cannot_resolve_persona_ids(tmp_path, J):
    run_ = sealed_run(tmp_path)
    draft(run_, "journeys.json", J)
    r = run_validate(run_, "journeys")
    assert r.returncode == 1
    assert any("seal personas.json in the run" in e for e in errors(r))
    assert not runfiles.sealed_path(run_, "journeys.json").exists()


def test_journeys_with_unknown_persona_and_a_bad_sealed_personas_are_named(tmp_path, J, P):
    run_ = sealed_run(tmp_path, "personas")
    J["candidates"][0]["persona_id"] = "P9"
    draft(run_, "journeys.json", J)
    assert any("'P9'" in e for e in errors(run_validate(run_, "journeys")))
    broken = sealed_run(tmp_path, "personas")
    P["personas"].append(dict(P["personas"][0]))
    install(broken, "personas.json", P)
    draft(broken, "journeys.json", load("journeys"))
    errs = errors(run_validate(broken, "journeys"))
    assert errs and any(e.startswith("personas.json: ") and "duplicate" in e.lower() for e in errs)


def test_journeys_that_embed_personas_ignore_the_runs_file(tmp_path, J, P):
    run_ = sealed_run(tmp_path)
    draft(run_, "journeys.json", {**J, "personas": P})
    assert run_validate(run_, "journeys").returncode == 0


def test_journeys_validation_rejects_another_runs_personas(tmp_path, J):
    mine = sealed_run(tmp_path)
    theirs = sealed_run(tmp_path, "personas")
    foreign(mine, theirs, "personas.json")
    draft(mine, "journeys.json", J)
    message = usage_error(run_validate(mine, "journeys"))
    assert mine.run_id in message and theirs.run_id in message
    assert not runfiles.sealed_path(mine, "journeys.json").exists()


def test_journeys_that_embed_personas_still_reject_another_runs_personas(tmp_path, J, P):
    mine = sealed_run(tmp_path)
    theirs = sealed_run(tmp_path, "personas")
    foreign(mine, theirs, "personas.json")
    draft(mine, "journeys.json", {**J, "personas": P})
    message = usage_error(run_validate(mine, "journeys"))
    assert mine.run_id in message and theirs.run_id in message
    assert not runfiles.sealed_path(mine, "journeys.json").exists()


def test_embedded_personas_must_equal_the_runs_sealed_personas(tmp_path, J, P):
    """One source of truth per run: embedded personas that differ from the sealed personas.json are refused."""
    run_ = sealed_run(tmp_path, "personas")
    changed = json.loads(json.dumps(P))
    changed["personas"][0]["name"] = "Someone Else"
    draft(run_, "journeys.json", {**J, "personas": changed})
    message = usage_error(run_validate(run_, "journeys"))
    assert "personas" in message and changed["personas"][0]["id"] in message
    assert not runfiles.sealed_path(run_, "journeys.json").exists()
    assert runfiles.draft_path(run_, "journeys.json").is_file()


def test_embedded_personas_equal_to_the_sealed_ones_pass(tmp_path, J, P):
    run_ = sealed_run(tmp_path, "personas")
    draft(run_, "journeys.json", {**J, "personas": P})
    r = run_validate(run_, "journeys")
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("flag", ["--personas", "--journeys"])
@pytest.mark.parametrize("contract", ["journeys", "access-matrix"])
def test_the_companion_flags_belong_to_the_path_form(tmp_path, contract, flag):
    run_ = sealed_run(tmp_path, "personas", "journeys")
    message = usage_error(run_validate(run_, contract, flag, ex("personas")))
    assert "path form" in message and flag in message


def test_personas_difference_names_top_level_keys_and_order_only_changes():
    import validate

    base = {"personas": [{"id": "P1"}, {"id": "P2"}], "assumptions": [], "run_id": "a"}
    assert validate._personas_difference(base, {**base, "run_id": "b"}) == ""
    changed = validate._personas_difference({**base, "assumptions": ["x"]}, base)
    assert changed == "top-level 'assumptions' differs"
    reordered = {**base, "personas": list(reversed(base["personas"]))}
    assert validate._personas_difference(reordered, base) == "the documents differ"
    added = {**base, "personas": [*base["personas"], {"id": "P3"}]}
    assert validate._personas_difference(added, base) == "persona P3 is not in personas.json"
