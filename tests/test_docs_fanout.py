"""discover/scripts/docs_fanout.py: plan reader batches, merge their extracts."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "discover" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ROOT / "tests"))

import runfiles
from runfiles_fixtures import new_run
from validate import validate

SCRIPT = SCRIPTS / "docs_fanout.py"
SCHEMA = json.loads((ROOT / "discover" / "references" / "contracts" / "docs.schema.json").read_text())


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True)


def ranked(n):
    return {
        "sources_available": [{"kind": "in-repo", "locator": "docs/", "capability_used": "read"}],
        "unavailable_sources": [],
        "documents": [
            {"locator": f"docs/d{i}.md", "doc_type": "spec", "title": f"Doc {i}", "last_modified": None}
            for i in range(1, n + 1)
        ],
    }


WORK_RUNS: dict[Path, runfiles.Run] = {}


def open_docs_run(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    return new_run(repo, skill="discover:docs")


def work_of(run_):
    work = runfiles.scratch(run_, "docs")
    WORK_RUNS[work] = run_
    return work


def run_id_of(work):
    return WORK_RUNS[work].run_id


def docs_path(work):
    """Where the run's docs.json lands once sealed."""
    return runfiles.sealed_path(WORK_RUNS[work], "docs.json")


def produced(work):
    """What plan wrote into the scratch directory (the ranked.json the agent wrote is not plan's)."""
    return sorted(p.name for p in work.iterdir() if p.name != "ranked.json")


def make_plan(tmp_path, n=20, *flags, ranked_doc=None, run_=None):
    run_ = run_ or open_docs_run(tmp_path)
    work = work_of(run_)
    (work / "ranked.json").write_text(json.dumps(ranked_doc if ranked_doc is not None else ranked(n)))
    return run("plan", "--run", run_.run_id, *flags), work


def load_plan(work):
    return json.loads((work / "plan.json").read_text())


def extract_for(plan, batch_index, **overrides):
    batch = plan["batches"][batch_index]
    docs = batch["documents"]
    ex = {
        "plan_id": plan["plan_id"],
        "batch_id": batch["batch_id"],
        "status": "ok",
        "failure_reason": None,
        "documents": [{"corpus_id": d["corpus_id"], "read": "full", "authority": "normative"} for d in docs],
        "requirements": [
            {
                "statement": f"The system shall do thing {d['corpus_id']}.",
                "modality": "must",
                "source_refs": [{"corpus_id": d["corpus_id"], "anchor": "s1"}],
                "confidence": "high",
            }
            for d in docs
        ],
        "journey_evidence": [],
        "glossary": [],
        "domain_invariants": [],
        "open_questions": [],
    }
    ex.update(overrides)
    return ex


def write_extract(work, plan, idx, **overrides):
    ex = extract_for(plan, idx, **overrides)
    (work / f"extract-{plan['batches'][idx]['batch_id']}.json").write_text(json.dumps(ex))
    return ex


def merge(tmp_path, work, *flags):
    return run("merge", "--run", run_id_of(work), *flags), docs_path(work)


@pytest.fixture
def two_batches(tmp_path):
    r, work = make_plan(tmp_path, 20, "--budget", "20", "--batch-size", "10")
    assert r.returncode == 0, r.stderr
    return tmp_path, work, load_plan(work)


def err(r):
    assert r.returncode == 2, (r.stdout, r.stderr)
    lines = r.stderr.strip().splitlines()
    assert len(lines) == 1
    return json.loads(lines[0])["error"]


# ---- plan ----


def test_plan_scratch_is_atomic_when_a_rename_fails(tmp_path, monkeypatch):
    import os

    import docs_fanout
    import stagedwrite

    run_ = open_docs_run(tmp_path)
    work = work_of(run_)
    (work / "ranked.json").write_text(json.dumps(ranked(20)))
    real, calls = os.replace, []

    def replace(src, dst, *a, **k):
        calls.append(Path(dst).name)
        if len(calls) == 2:
            raise OSError("disk full")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(stagedwrite.os, "replace", replace)
    with pytest.raises(OSError, match="disk full"):
        docs_fanout.main(["plan", "--run", run_.run_id, "--budget", "20", "--batch-size", "10"])
    names = sorted(p.name for p in work.iterdir())
    assert len(calls) == 2 and not [n for n in names if n.startswith(".")]  # the staged file is removed
    assert names == ["batch-B01.json", "ranked.json"]
    for name in names:
        json.loads((work / name).read_text())  # every file under a final name parses


def test_plan_batches_and_deferred(tmp_path):
    doc = ranked(23)
    doc["documents"][22]["why"] = "old changelog"
    r, work = make_plan(tmp_path, 0, "--budget", "20", "--batch-size", "10", ranked_doc=doc)
    assert r.returncode == 0, r.stderr
    plan = load_plan(work)
    assert [b["batch_id"] for b in plan["batches"]] == ["B01", "B02"]
    docs = [d for b in plan["batches"] for d in b["documents"]]
    assert [d["corpus_id"] for d in docs] == [f"D{i}" for i in range(1, 21)]
    assert [d["rank"] for d in docs] == list(range(1, 21))
    assert [d["rank"] for d in plan["deferred"]] == [21, 22, 23]
    assert plan["deferred"][0]["why_deferred"] == "below the 20-document read budget"
    assert plan["deferred"][2]["why_deferred"] == "below the 20-document read budget; old changelog"
    assert plan["found"] == 23
    summary = json.loads(r.stdout)
    assert summary["found"] == 23 and summary["budgeted"] == 20 and summary["deferred"] == 3
    assert summary["plan_id"] == plan["plan_id"]
    assert [b["batch_id"] for b in summary["batches"]] == ["B01", "B02"]


def test_plan_defaults_manifests_and_absolute_paths(tmp_path):
    r, work = make_plan(tmp_path, 3)
    assert r.returncode == 0, r.stderr
    plan = load_plan(work)
    assert plan["budget"] == 150 and plan["batch_size"] == 10
    assert re.fullmatch(r"[0-9a-f]{32}", plan["plan_id"])
    b = plan["batches"][0]
    for p in (b["manifest"], b["extract"], json.loads(r.stdout)["plan"]):
        assert Path(p).is_absolute()
    manifest = json.loads(Path(b["manifest"]).read_text())
    assert manifest["plan_id"] == plan["plan_id"] and manifest["batch_id"] == "B01"
    assert manifest["extract"] == b["extract"] and len(manifest["documents"]) == 3
    assert Path(b["manifest"]).name == "batch-B01.json" and Path(b["extract"]).name == "extract-B01.json"


def test_plan_ids_differ(tmp_path):
    _, w1 = make_plan(tmp_path, 2)
    p1 = load_plan(w1)["plan_id"]
    _, w2 = make_plan(tmp_path, 2)
    assert load_plan(w2)["plan_id"] != p1


def test_plan_without_ranked_names_the_file(tmp_path):
    work = work_of(open_docs_run(tmp_path))
    assert "ranked.json" in err(run("plan", "--run", run_id_of(work)))
    assert produced(work) == []


def test_plan_and_merge_need_a_real_run(tmp_path):
    open_docs_run(tmp_path)
    assert "nope" in err(run("plan", "--run", "nope"))
    assert "20261206T141503Z-aaaaaa" in err(run("merge", "--run", "20261206T141503Z-aaaaaa"))


@pytest.mark.parametrize("leftover", ["plan.json", "batch-B01.json", "extract-B01.json"])
def test_plan_refuses_leftovers(tmp_path, leftover):
    run_ = open_docs_run(tmp_path)
    work = work_of(run_)
    (work / leftover).write_text("{}")
    r, _ = make_plan(tmp_path, 2, run_=run_)
    assert leftover in err(r) and "start a new run" in err(r)
    assert produced(work) == [leftover]


def test_plan_duplicate_locator(tmp_path):
    doc = ranked(3)
    doc["documents"][2]["locator"] = doc["documents"][0]["locator"]
    r, work = make_plan(tmp_path, 0, ranked_doc=doc)
    assert "docs/d1.md" in err(r)
    assert produced(work) == []


def mutate(**doc_overrides):
    d = ranked(2)
    d["documents"][1].update(doc_overrides)
    return d


@pytest.mark.parametrize(
    "bad",
    [
        mutate(doc_type="novel"),
        mutate(locator=""),
        mutate(title=5),
        mutate(last_modified=3),
        mutate(why=7),
    ],
)
def test_plan_rejects_bad_entries(tmp_path, bad):
    r, work = make_plan(tmp_path, 0, ranked_doc=bad)
    assert err(r)
    assert produced(work) == []


@pytest.mark.parametrize("key", ["locator", "doc_type", "title", "last_modified"])
def test_plan_rejects_missing_entry_key(tmp_path, key):
    d = ranked(2)
    del d["documents"][0][key]
    r, _ = make_plan(tmp_path, 0, ranked_doc=d)
    assert err(r)


@pytest.mark.parametrize("key", ["sources_available", "unavailable_sources", "documents"])
def test_plan_rejects_missing_top_key(tmp_path, key):
    d = ranked(2)
    del d[key]
    r, _ = make_plan(tmp_path, 0, ranked_doc=d)
    assert key in err(r)


@pytest.mark.parametrize("flags", [("--budget", "0"), ("--batch-size", "0"), ("--batch-size", "51")])
def test_plan_rejects_bad_numbers(tmp_path, flags):
    r, work = make_plan(tmp_path, 2, *flags)
    assert err(r)
    assert produced(work) == []


def test_plan_rejects_non_json_and_non_list(tmp_path):
    work = work_of(open_docs_run(tmp_path))
    (work / "ranked.json").write_text("not json")
    assert err(run("plan", "--run", run_id_of(work)))
    d = ranked(2)
    d["documents"] = {"a": 1}
    r, work = make_plan(tmp_path, 0, ranked_doc=d)
    assert "documents" in err(r)
    assert produced(work) == []


# ---- merge: happy path and dedupe ----


def full_merge(two_batches):
    tmp_path, work, plan = two_batches
    write_extract(work, plan, 0)
    write_extract(work, plan, 1)
    r, out = merge(tmp_path, work)
    assert r.returncode == 0, r.stderr
    return r, json.loads(out.read_text())


def test_merge_happy_path(two_batches):
    r, doc = full_merge(two_batches)
    assert validate(doc, SCHEMA) == []
    assert [c["id"] for c in doc["corpus"]] == [f"D{i}" for i in range(1, 21)]
    assert [q["id"] for q in doc["requirements"]] == [f"R{i}" for i in range(1, 21)]
    assert doc["requirements"][0]["source_refs"][0]["corpus_id"] == "D1"
    assert doc["coverage_confidence"] == "high" and doc["deferred"] == []
    summary = json.loads(r.stdout)
    assert set(summary) == {
        "out",
        "found",
        "read",
        "deferred",
        "below_budget",
        "failed_batches",
        "failed_documents",
        "requirements",
        "journey_evidence",
        "glossary",
        "coverage_confidence",
    }
    assert summary["found"] == 20 and summary["read"] == 20 and summary["requirements"] == 20
    assert summary["failed_batches"] == [] and summary["failed_documents"] == 0


def req(statement, modality, doc, **kw):
    return {
        "statement": statement,
        "modality": modality,
        "source_refs": [{"corpus_id": doc, "anchor": "a-" + doc}],
        "confidence": kw.pop("confidence", "high"),
        **kw,
    }


def merge_with(two_batches, b1=None, b2=None):
    tmp_path, work, plan = two_batches
    write_extract(work, plan, 0, **(b1 or {}))
    write_extract(work, plan, 1, **(b2 or {}))
    r, out = merge(tmp_path, work)
    assert r.returncode == 0, r.stderr
    doc = json.loads(out.read_text())
    assert validate(doc, SCHEMA) == []
    return doc


def gref(doc):
    return [{"corpus_id": doc, "anchor": "g"}]


def test_dedupe_requirements(two_batches):
    doc = merge_with(
        two_batches,
        {
            "requirements": [
                req("Users must log in.", "must", "D1", actors=["user"], acceptance_criteria=["a"], confidence="low")
            ]
        },
        {
            "requirements": [
                req("  users MUST   log in ", "must", "D11", actors=["admin", "user"], acceptance_criteria=["b"]),
                req("Users must log in.", "should", "D12"),
            ]
        },
    )
    reqs = doc["requirements"]
    assert len(reqs) == 2
    merged = reqs[0]
    assert merged["statement"] == "Users must log in."
    assert [s["corpus_id"] for s in merged["source_refs"]] == ["D1", "D11"]
    assert merged["actors"] == ["user", "admin"]
    assert merged["acceptance_criteria"] == ["a", "b"]
    assert merged["confidence"] == "high"
    assert reqs[1]["modality"] == "should"


def test_dedupe_glossary_same_definition(two_batches):
    doc = merge_with(
        two_batches,
        {"glossary": [{"term": "Order", "definition": "A purchase.", "source_refs": gref("D1")}]},
        {"glossary": [{"term": "order", "definition": "A purchase.", "source_refs": gref("D11")}]},
    )
    assert len(doc["glossary"]) == 1
    assert [s["corpus_id"] for s in doc["glossary"][0]["source_refs"]] == ["D1", "D11"]
    assert doc["open_questions"] == []


def test_dedupe_glossary_conflicting_definition(two_batches):
    doc = merge_with(
        two_batches,
        {"glossary": [{"term": "Order", "definition": "A purchase.", "source_refs": gref("D1")}]},
        {"glossary": [{"term": "order", "definition": "A sort key.", "source_refs": gref("D11")}]},
    )
    assert len(doc["glossary"]) == 1
    assert doc["glossary"][0]["definition"] == "A purchase."
    assert len(doc["open_questions"]) == 1
    line = doc["open_questions"][0]
    assert "Order" in line and "D1" in line and "D11" in line


def test_repeated_invariant_and_evidence_once(two_batches):
    ev = {"narrative": "User signs up.", "source_refs": gref("D1")}
    ev2 = {"narrative": "user signs up", "source_refs": gref("D11")}
    doc = merge_with(
        two_batches,
        {"domain_invariants": ["Totals never negative."], "journey_evidence": [ev], "open_questions": ["Why?"]},
        {"domain_invariants": ["totals never negative"], "journey_evidence": [ev2], "open_questions": ["why?"]},
    )
    assert doc["domain_invariants"] == ["Totals never negative."]
    assert doc["open_questions"] == ["Why?"]
    assert len(doc["journey_evidence"]) == 1
    assert [s["corpus_id"] for s in doc["journey_evidence"][0]["source_refs"]] == ["D1", "D11"]


# ---- merge: failures ----


def _b2_failures():
    def missing(tmp_path, work, plan):
        pass

    def not_json(tmp_path, work, plan):
        (work / "extract-B02.json").write_text("{nope")

    def other_plan(tmp_path, work, plan):
        write_extract(work, plan, 1, plan_id="0" * 32)

    def failed(tmp_path, work, plan):
        write_extract(work, plan, 1, status="failed", failure_reason="ran out of context")

    def invalid(tmp_path, work, plan):
        write_extract(work, plan, 1, requirements=[{"statement": "x"}])

    def outside(tmp_path, work, plan):
        ex = extract_for(plan, 1)
        ex["documents"].append({"corpus_id": "D1", "read": "full", "authority": "normative"})
        (work / "extract-B02.json").write_text(json.dumps(ex))

    def unread(tmp_path, work, plan):
        ex = extract_for(plan, 1)
        ex["documents"] = ex["documents"][1:]
        ex["requirements"] = [req("Cites unread.", "must", "D11")]
        (work / "extract-B02.json").write_text(json.dumps(ex))

    def empty_req_refs(tmp_path, work, plan):
        bad = req("No refs.", "must", "D11")
        bad["source_refs"] = []
        write_extract(work, plan, 1, requirements=[bad])

    def empty_evidence_refs(tmp_path, work, plan):
        write_extract(work, plan, 1, journey_evidence=[{"narrative": "A user logs in.", "source_refs": []}])

    def unreadable(tmp_path, work, plan):
        write_extract(work, plan, 1)
        (work / "extract-B02.json").chmod(0)

    return [
        ("extract file missing", missing),
        ("extract is not valid JSON", not_json),
        ("extract does not match this plan", other_plan),
        ("reader reported failure: ran out of context", failed),
        ("extract is invalid: ", invalid),
        ("extract cites a document outside its batch: D1", outside),
        ("extract cites a document it did not read: D11", unread),
        ("extract is invalid: requirements item has empty source_refs", empty_req_refs),
        ("extract is invalid: journey_evidence item has empty source_refs", empty_evidence_refs),
        ("extract file unreadable: ", unreadable),
    ]


@pytest.mark.parametrize("reason,setup", _b2_failures(), ids=[r for r, _ in _b2_failures()])
def test_batch_failure(two_batches, reason, setup):
    tmp_path, work, plan = two_batches
    write_extract(work, plan, 0)
    setup(tmp_path, work, plan)
    try:
        r, out = merge(tmp_path, work)
    finally:
        leftover = work / "extract-B02.json"
        if leftover.exists():
            leftover.chmod(0o644)
    assert r.returncode == 0, r.stderr
    doc = json.loads(out.read_text())
    assert validate(doc, SCHEMA) == []
    b2 = {d["locator"] for d in plan["batches"][1]["documents"]}
    deferred = {d["locator"]: d["why_deferred"] for d in doc["deferred"]}
    assert set(deferred) == b2
    for why in deferred.values():
        assert why.startswith("batch B02: ") and reason in why
    assert not b2 & {c["locator"] for c in doc["corpus"]}
    assert len(doc["corpus"]) == 10 and len(doc["requirements"]) == 10
    assert doc["coverage_confidence"] == "partial"
    summary = json.loads(r.stdout)
    assert summary["failed_batches"] == ["B02"] and summary["failed_documents"] == 10


def test_per_document_outcomes(two_batches):
    tmp_path, work, plan = two_batches
    write_extract(work, plan, 0)
    ex = extract_for(plan, 1)
    ex["documents"][0] = {"corpus_id": "D11", "read": "failed", "failure_reason": "binary file"}
    del ex["documents"][1]  # D12 unreported
    ex["requirements"] = [q for q in ex["requirements"] if q["source_refs"][0]["corpus_id"] not in ("D11", "D12")]
    (work / "extract-B02.json").write_text(json.dumps(ex))
    r, out = merge(tmp_path, work)
    assert r.returncode == 0, r.stderr
    doc = json.loads(out.read_text())
    deferred = {d["locator"]: d["why_deferred"] for d in doc["deferred"]}
    assert deferred["docs/d11.md"] == "reader could not read the document: binary file"
    assert deferred["docs/d12.md"] == "not reported by its batch reader"
    ids = {c["id"] for c in doc["corpus"]}
    assert "D13" in ids and "D11" not in ids and "D12" not in ids
    assert json.loads(r.stdout)["failed_documents"] == 2
    assert json.loads(r.stdout)["failed_batches"] == []


def test_read_document_needs_authority(two_batches):
    tmp_path, work, plan = two_batches
    write_extract(work, plan, 0)
    ex = extract_for(plan, 1)
    del ex["documents"][0]["authority"]
    (work / "extract-B02.json").write_text(json.dumps(ex))
    _, out = merge(tmp_path, work)
    doc = json.loads(out.read_text())
    assert all("batch B02: extract is invalid" in d["why_deferred"] for d in doc["deferred"])


def test_leftover_extracts(two_batches):
    tmp_path, work, plan = two_batches
    write_extract(work, plan, 0)
    write_extract(work, plan, 1)
    (work / "extract-B09.json").write_text(json.dumps(extract_for(plan, 1, batch_id="B09")))
    r, out = merge(tmp_path, work)
    assert r.returncode == 0
    doc = json.loads(out.read_text())
    assert doc["deferred"] == [] and json.loads(r.stdout)["failed_batches"] == []


def test_coverage_low_when_no_documents(tmp_path):
    r, work = make_plan(tmp_path, 0, ranked_doc=ranked(0))
    assert r.returncode == 0, r.stderr
    r, out = merge(tmp_path, work)
    assert json.loads(out.read_text())["coverage_confidence"] == "low"


def test_coverage_partial_for_unavailable_source(tmp_path):
    d = ranked(2)
    d["unavailable_sources"] = [{"locator": "wiki", "reason": "no auth", "suggested_remedy": "log in"}]
    _, work = make_plan(tmp_path, 0, ranked_doc=d)
    write_extract(work, load_plan(work), 0)
    _, out = merge(tmp_path, work)
    assert json.loads(out.read_text())["coverage_confidence"] == "partial"


def test_below_budget_is_partial(tmp_path):
    r, work = make_plan(tmp_path, 5, "--budget", "3")
    write_extract(work, load_plan(work), 0)
    r, out = merge(tmp_path, work)
    doc = json.loads(out.read_text())
    assert doc["coverage_confidence"] == "partial" and len(doc["deferred"]) == 2
    assert json.loads(r.stdout)["below_budget"] == 2


# ---- merge refusals and determinism ----


def test_no_plan_writes_nothing(tmp_path):
    work = work_of(open_docs_run(tmp_path))
    assert "plan.json" in err(run("merge", "--run", run_id_of(work)))
    assert not docs_path(work).exists()


def test_invalid_plan_sources_write_nothing(tmp_path):
    r, work = make_plan(tmp_path, 0, ranked_doc=ranked(2))
    plan = load_plan(work)
    plan["sources_available"] = [{"kind": "bogus"}]
    (work / "plan.json").write_text(json.dumps(plan))
    write_extract(work, plan, 0)
    r, out = merge(tmp_path, work)
    assert err(r).startswith("plan.json is invalid: ")
    assert not out.exists()


@pytest.mark.parametrize(
    "flags",
    [
        ("plan", "--ranked", "r.json"),
        ("plan", "--work-dir", "w"),
        ("plan", "--out", "o.json"),
        ("plan", "--root", "r"),
        ("merge", "--work-dir", "w"),
        ("merge", "--out", "o.json"),
        ("merge", "--root", "r"),
        ("merge", "--ranked", "r.json"),
    ],
)
def test_plan_and_merge_take_only_the_run(two_batches, flags):
    _, work, _ = two_batches
    r = run(flags[0], "--run", run_id_of(work), *flags[1:])
    assert err(r)
    assert not docs_path(work).exists()


@pytest.mark.parametrize("verb", ["plan", "merge"])
def test_run_is_required(verb):
    assert err(run(verb))


def test_merge_writes_the_runs_docs_contract(two_batches):
    tmp_path, work, plan = two_batches
    write_extract(work, plan, 0)
    write_extract(work, plan, 1)
    r, out = merge(tmp_path, work)
    assert r.returncode == 0, r.stderr
    run_id = run_id_of(work)
    assert out.name == f"docs.{run_id}.json" and out.parent == work.parent.parent
    assert json.loads(r.stdout)["out"] == str(out)
    doc = json.loads(out.read_text())
    assert doc["run_id"] == run_id
    assert validate(doc, SCHEMA) == []


def test_a_rerun_in_one_run_is_byte_identical_and_needs_force(two_batches):
    tmp_path, work, plan = two_batches
    write_extract(work, plan, 0)
    write_extract(work, plan, 1)
    r, out = merge(tmp_path, work)
    assert r.returncode == 0, r.stderr
    first = out.read_bytes()
    again, _ = merge(tmp_path, work)
    assert "docs." in err(again) and "start a new run" in err(again)
    assert out.read_bytes() == first
    forced, _ = merge(tmp_path, work, "--force")
    assert forced.returncode == 0, forced.stderr
    assert out.read_bytes() == first


# ---- review fixes ----


@pytest.mark.parametrize(
    "mangle",
    [
        lambda p: [1],
        lambda p: {"plan_id": "x"},
        lambda p: {k: v for k, v in p.items() if k != "batches"},
        lambda p: {**p, "batches": "nope"},
        lambda p: {**p, "batches": [1]},
        lambda p: {**p, "plan_id": 5},
        lambda p: {**p, "found": "many"},
        lambda p: {**p, "deferred": {}},
        lambda p: {**p, "batches": [{**p["batches"][0], "documents": [{"corpus_id": "D1"}]}]},
    ],
)
def test_merge_rejects_malformed_plan(two_batches, mangle):
    tmp_path, work, plan = two_batches
    (work / "plan.json").write_text(json.dumps(mangle(plan)))
    r, out = merge(tmp_path, work)
    assert err(r).startswith("plan.json is invalid: ")
    assert not out.exists()


@pytest.mark.parametrize("extra", [{}, {"failure_reason": None}])
def test_failed_status_without_reason(two_batches, extra):
    tmp_path, work, plan = two_batches
    write_extract(work, plan, 0)
    ex = extract_for(plan, 1, status="failed")
    ex.pop("failure_reason")
    ex.update(extra)
    (work / "extract-B02.json").write_text(json.dumps(ex))
    _, out = merge(tmp_path, work)
    why = json.loads(out.read_text())["deferred"][0]["why_deferred"]
    assert why == "batch B02: reader reported failure: no reason given"


def test_glossary_conflict_names_best_ranked_refs(two_batches):
    doc = merge_with(
        two_batches,
        {"glossary": [{"term": "Order", "definition": "A purchase.", "source_refs": gref("D3")}]},
        {"glossary": [{"term": "order", "definition": "A sort key.", "source_refs": gref("D15") + gref("D11")}]},
    )
    line = doc["open_questions"][0]
    assert "D3" in line and "D11" in line and "D15" not in line


def test_glossary_conflict_same_document(two_batches):
    doc = merge_with(
        two_batches,
        {
            "glossary": [
                {"term": "Order", "definition": "A purchase.", "source_refs": gref("D3")},
                {"term": "order", "definition": "A sort key.", "source_refs": [{"corpus_id": "D3", "anchor": "h"}]},
            ]
        },
    )
    assert "D3 and D3" not in doc["open_questions"][0]
    assert "D3" in doc["open_questions"][0]


def test_duplicate_corpus_id_rejected(two_batches):
    tmp_path, work, plan = two_batches
    write_extract(work, plan, 0)
    ex = extract_for(plan, 1)
    ex["documents"].append({"corpus_id": "D11", "read": "failed", "failure_reason": "x"})
    (work / "extract-B02.json").write_text(json.dumps(ex))
    _, out = merge(tmp_path, work)
    deferred = json.loads(out.read_text())["deferred"]
    assert len(deferred) == 10
    assert all("batch B02: extract is invalid: duplicate corpus_id D11" in d["why_deferred"] for d in deferred)


def test_missing_authority_full_reason(two_batches):
    tmp_path, work, plan = two_batches
    write_extract(work, plan, 0)
    ex = extract_for(plan, 1)
    del ex["documents"][0]["authority"]
    (work / "extract-B02.json").write_text(json.dumps(ex))
    _, out = merge(tmp_path, work)
    why = json.loads(out.read_text())["deferred"][0]["why_deferred"]
    assert why == "batch B02: extract is invalid: document D11 was read but has no authority"


def test_anchors_union_and_staleness_kept(two_batches):
    tmp_path, work, plan = two_batches
    stale = {"last_modified": "2020-01-01", "version_refs": ["v1"], "stated_status": "draft"}
    a1 = req("Users must log in.", "must", "D1", staleness=stale)
    a2 = {**req("users must log in", "must", "D1"), "source_refs": [{"corpus_id": "D1", "anchor": "other"}]}
    a3 = {**req("Users must log in", "must", "D11"), "staleness": {"last_modified": "2024-01-01"}}
    write_extract(work, plan, 0, requirements=[a1, a2])
    write_extract(work, plan, 1, requirements=[a3])
    _, out = merge(tmp_path, work)
    merged = json.loads(out.read_text())["requirements"][0]
    assert merged["staleness"] == stale
    assert merged["source_refs"] == [
        {"corpus_id": "D1", "anchor": "a-D1"},
        {"corpus_id": "D1", "anchor": "other"},
        {"corpus_id": "D11", "anchor": "a-D11"},
    ]


def test_merge_refuses_invalid_merged_contract_and_writes_nothing(two_batches, monkeypatch, capsys):
    import argparse

    import docs_fanout

    _, work, _plan = two_batches
    monkeypatch.setattr(docs_fanout, "build_contract", lambda plan, schema: ({"corpus": "not a list"}, {}))
    args = argparse.Namespace(run=run_id_of(work), force=False)
    assert docs_fanout.cmd_merge(args) == 2
    assert json.loads(capsys.readouterr().err)["error"].startswith("merged contract is invalid: ")
    assert not docs_path(work).exists()


@pytest.mark.parametrize(
    ("mangle", "text"),
    [
        (
            lambda p: {**p, "batches": [p["batches"][0], {**p["batches"][1], "batch_id": p["batches"][0]["batch_id"]}]},
            "batch_id",
        ),
        (
            lambda p: {
                **p,
                "batches": [
                    p["batches"][0],
                    {**p["batches"][1], "documents": [{**p["batches"][1]["documents"][0], "corpus_id": "D1"}]},
                ],
            },
            "corpus_id",
        ),
    ],
)
def test_merge_rejects_duplicate_plan_ids(two_batches, mangle, text):
    tmp_path, work, plan = two_batches
    (work / "plan.json").write_text(json.dumps(mangle(plan)))
    r, out = merge(tmp_path, work)
    message = err(r)
    assert message.startswith("plan.json is invalid: ") and f"duplicate {text}" in message
    assert not out.exists()


def test_unreadable_plan_is_a_json_error(two_batches):
    tmp_path, work, _ = two_batches
    (work / "plan.json").chmod(0)
    try:
        r, _ = merge(tmp_path, work)
    finally:
        (work / "plan.json").chmod(0o644)
    assert err(r).startswith(f"{work / 'plan.json'} is unreadable: ")
    assert "Traceback" not in r.stderr
