"""The whole chain, one stage per task, against the real scripts (#156).

Each stage runs from a working directory that is neither the target nor the run root, and then nothing may have
been written under either. Stages are added as the conversion proceeds; the second-run pass comes last.
"""

import contextlib
import json
import shutil
from pathlib import Path

import pytest
from pipeline_fixtures import REPO, elsewhere, open_run, script, target

import runfiles
from runfiles_fixtures import foreign, plant


def listing(path):
    """Every path under ``path``."""
    return sorted(str(p.relative_to(path)) for p in path.rglob("*"))


def target_listing(repo):
    """The target's paths except the run database's, which the first stored document adds."""
    return [p for p in listing(repo) if p != ".local" and Path(p).parts[:2] != (".local", "runs")]


def test_stage_scan(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = target_listing(repo)
    run = open_run(repo, cwd)
    done = script("discover", "depscan.py", "--run", run["run_id"], cwd=cwd)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == f"{run['directory']}/depscan.{run['run_id']}.json"
    assert listing(cwd) == []
    assert target_listing(repo) == before


EXAMPLES = REPO / "discover" / "references" / "contracts" / "examples"
ENVELOPES = ("service", "package", "config", "security", "platform", "network")
SYFT = {"artifacts": [{"id": "a1", "name": "pyyaml"}], "artifactRelationships": []}


def draft_as(repo, cwd, run_id, key, document):
    """``runfiles.py draft`` for ``key``, then the document (stamped with the run's id unless it is a tool format)."""
    done = script("discover", "runfiles.py", "draft", repo, "--run", run_id, key, cwd=cwd)
    assert done.returncode == 0, done.stderr
    path = Path(done.stdout.strip())
    if key != "syft.json":
        document = {**document, "run_id": run_id}
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def example(name):
    return json.loads((EXAMPLES / f"{name}.example.json").read_text(encoding="utf-8"))


def seal(repo, cwd, run_id, key):
    """Seal the draft of ``key`` with the command its row names."""
    if runfiles.TABLE[key].sealed_by == "validate.py":
        done = script("discover", "validate.py", runfiles.TABLE[key].schema, "--run", run_id, cwd=cwd)
    else:
        done = script("discover", "runfiles.py", "seal", repo, "--run", run_id, key, cwd=cwd)
    assert done.returncode == 0, done.stderr
    return Path(done.stdout.strip())


def test_stage_inventory(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = target_listing(repo)
    run = open_run(repo, cwd)
    run_id, directory = run["run_id"], Path(run["directory"])
    assert script("discover", "depscan.py", "--run", run_id, cwd=cwd).returncode == 0
    for key, name in (("stack.json", "stack"), ("topology.json", "topology")):
        draft_as(repo, cwd, run_id, key, example(name))
        seal(repo, cwd, run_id, key)
    draft_as(repo, cwd, run_id, "syft.json", SYFT)
    seal(repo, cwd, run_id, "syft.json")
    ids = script("discover", "idmap.py", "--run", run_id, cwd=cwd)
    assert ids.returncode == 0, ids.stderr
    assert ids.stdout.strip() == f"{directory}/ids.{run_id}.json"
    lifecycle = script("discover", "pkglifecycle.py", "--run", run_id, cwd=cwd)
    assert lifecycle.returncode == 0, lifecycle.stderr
    assert json.loads(lifecycle.stdout)["lifecycle"] == {"a1": "run"}
    for stem in ENVELOPES:
        draft_as(repo, cwd, run_id, f"{stem}.json", example(stem))
        done = script("discover", "validate.py", "discovery", "--run", run_id, f"{stem}.json", cwd=cwd)
        assert done.returncode == 0, done.stderr
        assert done.stdout.strip() == f"{directory}/{stem}.{run_id}.json"
    names = sorted(p.name for p in directory.iterdir())
    for key in ("depscan", "stack", "topology", "syft", "ids", *ENVELOPES):
        assert f"{key}.{run_id}.json" in names, key
    assert not [n for n in names if ".draft." in n]
    assert listing(cwd) == []
    assert target_listing(repo) == before


def test_an_envelope_of_another_run_is_rejected(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    mine, theirs = open_run(repo, cwd), open_run(repo, cwd)
    draft_as(repo, cwd, theirs["run_id"], "service.json", example("service"))
    assert (
        script("discover", "validate.py", "discovery", "--run", theirs["run_id"], "service.json", cwd=cwd).returncode
        == 0
    )
    foreign(runfiles.load_run(mine["run_id"]), runfiles.load_run(theirs["run_id"]), "service.json")
    done = script("discover", "validate.py", "discovery", "--run", mine["run_id"], "service.json", cwd=cwd)
    assert done.returncode == 2, done.stderr
    message = json.loads(done.stderr)["error"]
    assert mine["run_id"] in message and theirs["run_id"] in message


def _stage_profile(repo, cwd, run_id):
    """Stack, topology, docs, personas, journeys and access-matrix, each drafted from its recorded contract."""
    for key, name in (("stack.json", "stack"), ("topology.json", "topology"), ("docs.json", "docs")):
        draft_as(repo, cwd, run_id, key, example(name))
        seal(repo, cwd, run_id, key)
    for stem in ("personas", "journeys", "access-matrix"):
        draft_as(repo, cwd, run_id, f"{stem}.json", example(stem))
        done = script("discover", "validate.py", stem, "--run", run_id, cwd=cwd)
        assert done.returncode == 0, done.stderr
        yield stem, done


def test_stage_profile(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = target_listing(repo)
    run = open_run(repo, cwd)
    run_id, directory = run["run_id"], Path(run["directory"])
    for stem, done in _stage_profile(repo, cwd, run_id):
        assert done.stdout.strip() == f"{directory}/{stem}.{run_id}.json"
    names = sorted(p.name for p in directory.iterdir())
    for stem in ("stack", "topology", "docs", "personas", "journeys", "access-matrix"):
        assert f"{stem}.{run_id}.json" in names, stem
    assert not [n for n in names if ".draft." in n]
    assert listing(cwd) == []
    assert target_listing(repo) == before


def test_stage_docs_fanout_writes_the_runs_docs(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = target_listing(repo)
    run = open_run(repo, cwd)
    run_id, directory = run["run_id"], Path(run["directory"])
    work = script("discover", "runfiles.py", "scratch", repo, "--run", run_id, "--skill", "discover:docs", cwd=cwd)
    assert work.returncode == 0, work.stderr
    ranked = {"sources_available": [], "unavailable_sources": [], "documents": []}
    (Path(work.stdout.strip()) / "ranked.json").write_text(json.dumps(ranked))
    planned = script("discover", "docs_fanout.py", "plan", "--run", run_id, cwd=cwd)
    assert planned.returncode == 0, planned.stderr
    merged = script("discover", "docs_fanout.py", "merge", "--run", run_id, cwd=cwd)
    assert merged.returncode == 0, merged.stderr
    assert json.loads(merged.stdout)["out"] == f"{directory}/docs.{run_id}.json"
    assert json.loads((directory / f"docs.{run_id}.json").read_text())["run_id"] == run_id
    again = script("discover", "docs_fanout.py", "merge", "--run", run_id, cwd=cwd)
    assert again.returncode == 2 and run_id in json.loads(again.stderr)["error"]
    assert listing(cwd) == []
    assert target_listing(repo) == before


def test_a_companion_of_another_run_is_rejected_in_the_chain(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    mine, theirs = open_run(repo, cwd), open_run(repo, cwd)
    list(_stage_profile(repo, cwd, theirs["run_id"]))
    for stem in ("personas", "journeys"):
        draft_as(repo, cwd, mine["run_id"], f"{stem}.json", example(stem))
        done = script("discover", "validate.py", stem, "--run", mine["run_id"], cwd=cwd)
        assert done.returncode == 0, done.stderr
    foreign(runfiles.load_run(mine["run_id"]), runfiles.load_run(theirs["run_id"]), "personas.json")
    draft_as(repo, cwd, mine["run_id"], "access-matrix.json", example("access-matrix"))
    done = script("discover", "validate.py", "access-matrix", "--run", mine["run_id"], cwd=cwd)
    assert done.returncode == 2, done.stderr
    message = json.loads(done.stderr)["error"]
    assert mine["run_id"] in message and theirs["run_id"] in message


def _inventory(repo, cwd, run_id):
    """Everything synthesize reads: the scan, stack, topology, syft, ids and the six envelopes."""
    assert script("discover", "depscan.py", "--run", run_id, cwd=cwd).returncode == 0
    for key, name in (("stack.json", "stack"), ("topology.json", "topology")):
        draft_as(repo, cwd, run_id, key, example(name))
        seal(repo, cwd, run_id, key)
    draft_as(repo, cwd, run_id, "syft.json", SYFT)
    seal(repo, cwd, run_id, "syft.json")
    image = {"ref": "demo:1", "digest": "sha256:" + "a" * 64, "packages": []}
    runfiles.write_json(runfiles.load_run(run_id), "syft-image.json", image)  # imagescan.py needs syft
    assert script("discover", "idmap.py", "--run", run_id, cwd=cwd).returncode == 0
    for stem in ENVELOPES:
        draft_as(repo, cwd, run_id, f"{stem}.json", example(stem))
        done = script("discover", "validate.py", "discovery", "--run", run_id, f"{stem}.json", cwd=cwd)
        assert done.returncode == 0, done.stderr


def _dependencies_document(run_id):
    """What dependency-report writes: the title, then the provenance line that opens with ``Run <run_id>``."""
    return f"# Dependencies\n\nRun {run_id}. Target example, ref main.\n"


def _synthesize(repo, cwd, run):
    run_id, directory = run["run_id"], Path(run["directory"])
    _inventory(repo, cwd, run_id)
    graph = script("discover", "depgraph.py", "--run", run_id, cwd=cwd)
    assert graph.returncode == 0, graph.stderr
    assert graph.stdout.strip() == f"{directory}/work/synthesize/depgraph.json"
    health = script("discover", "health.py", "--run", run_id, cwd=cwd)
    assert health.returncode == 0, health.stderr
    assert health.stdout.strip() == f"{directory}/work/synthesize/health.json"
    draft_as(repo, cwd, run_id, "synthesis.json", example("synthesis"))
    done = script("discover", "validate.py", "synthesis", "--run", run_id, cwd=cwd)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == f"{directory}/synthesis.{run_id}.json"
    return directory


def test_stage_synthesis(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = target_listing(repo)
    run = open_run(repo, cwd)
    run_id = run["run_id"]
    directory = _synthesize(repo, cwd, run)
    assert not [p.name for p in directory.iterdir() if ".draft." in p.name]
    # the report is a rendering of the sealed synthesis: sealed in the run, published to docs/ for a working tree
    claimed = script("discover", "runfiles.py", "draft", repo, "--run", run_id, "dependencies.md", cwd=cwd)
    Path(claimed.stdout.strip()).write_text(_dependencies_document(run_id))
    seal(repo, cwd, run_id, "dependencies.md")
    published = script("discover", "runfiles.py", "publish", repo, "--run", run_id, "dependencies.md", cwd=cwd)
    assert published.returncode == 0, published.stderr
    assert published.stdout.strip() == str(repo / "docs" / "dependencies.md")
    assert listing(cwd) == []
    (repo / "docs" / "dependencies.md").unlink()
    (repo / "docs").rmdir()
    assert target_listing(repo) == before


def test_stage_synthesis_a_ref_run_publishes_nothing(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = target_listing(repo)
    run = open_run(repo, cwd, "--ref", "HEAD")
    run_id = run["run_id"]
    directory = _synthesize(repo, cwd, run)
    done = script("discover", "runfiles.py", "draft", repo, "--run", run_id, "dependencies.md", cwd=cwd)
    Path(done.stdout.strip()).write_text(_dependencies_document(run_id))
    seal(repo, cwd, run_id, "dependencies.md")
    assert (directory / f"dependencies.{run_id}.md").is_file()
    published = script("discover", "runfiles.py", "publish", repo, "--run", run_id, "dependencies.md", cwd=cwd)
    assert published.returncode == 0, published.stderr
    assert published.stdout.strip() == ""
    assert target_listing(repo) == before
    assert listing(cwd) == []


def test_a_foreign_envelope_stops_the_chain_at_depgraph(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    mine, theirs = open_run(repo, cwd), open_run(repo, cwd)
    _inventory(repo, cwd, theirs["run_id"])
    _inventory(repo, cwd, mine["run_id"])
    foreign(runfiles.load_run(mine["run_id"]), runfiles.load_run(theirs["run_id"]), "service.json")
    done = script("discover", "depgraph.py", "--run", mine["run_id"], cwd=cwd)
    assert done.returncode == 2, done.stderr
    message = json.loads(done.stderr)["error"]
    assert mine["run_id"] in message and theirs["run_id"] in message


def _resilience_inputs(repo, cwd, run):
    """A synthesized run: resilience reads its synthesis and scan, nothing else."""
    return _synthesize(repo, cwd, run)


def _worklist(repo, cwd, run_id):
    done = script("discover", "resilience_evidence.py", "--run", run_id, cwd=cwd)
    assert done.returncode == 0, done.stderr
    return done, json.loads(Path(done.stdout.strip()).read_text(encoding="utf-8"))


def test_stage_resilience(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = target_listing(repo)
    run = open_run(repo, cwd, skill="discover:resilience")
    run_id = run["run_id"]
    directory = _resilience_inputs(repo, cwd, run)
    done, worklist = _worklist(repo, cwd, run_id)
    assert done.stdout.strip() == f"{directory}/work/resilience/worklist.json"
    assert "scan_root" not in worklist
    recorded = {**example("resilience"), "target": worklist["target"], "ref": worklist["ref"]}
    del recorded["errors"]  # this run has no call graph
    recorded["inputs"] = worklist["inputs"]
    draft_as(repo, cwd, run_id, "resilience.json", recorded)
    check = script("discover", "resilience_check.py", "--run", run_id, cwd=cwd)
    assert check.returncode == 0, check.stdout + check.stderr
    assert check.stdout.strip() == f"{directory}/resilience.{run_id}.json"
    report = script("discover", "resilience_report.py", "--run", run_id, cwd=cwd)
    assert report.returncode == 0, report.stderr
    page = directory / f"resilience.{run_id}.html"
    assert report.stdout.splitlines()[0] == f"Report saved: {page}"
    assert run_id in page.read_text(encoding="utf-8")
    names = sorted(p.name for p in directory.iterdir())
    assert f"resilience.{run_id}.json" in names
    assert not [n for n in names if ".draft." in n or n.endswith(".tmp")]
    assert listing(repo / ".local" / "runs") == [f"run.{run_id}.db"]  # no journal or temporary file is left
    assert listing(cwd) == []
    assert target_listing(repo) == before  # nothing in the target, docs/ included


def test_a_run_whose_directory_is_gone_is_joined_by_latest_and_renders_the_same_page(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    run = open_run(repo, cwd)
    run_id = run["run_id"]
    directory = _chaos_inputs(repo, cwd, run)  # a sealed synthesis and resilience
    page = directory / f"dependencies.{run_id}.html"

    def render():
        done = script("discover", "dependency_report.py", "--run", run_id, cwd=cwd)
        assert done.returncode == 0, done.stderr
        return page.read_bytes()

    first = render()
    shutil.rmtree(directory)
    done = script("discover", "runfiles.py", "join", repo, "--run", "latest", cwd=cwd)
    assert done.returncode == 0, done.stderr
    joined = json.loads(done.stdout)
    assert (joined["run_id"], joined["database"]) == (run_id, str(repo / ".local" / "runs" / f"run.{run_id}.db"))
    assert render() == first


def test_a_synthesis_of_another_run_stops_the_chain_at_resilience(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    mine = open_run(repo, cwd, skill="discover:resilience")
    theirs = open_run(repo, cwd, skill="discover:resilience")
    _resilience_inputs(repo, cwd, theirs)
    _resilience_inputs(repo, cwd, mine)
    foreign(runfiles.load_run(mine["run_id"]), runfiles.load_run(theirs["run_id"]), "synthesis.json")
    done = script("discover", "resilience_evidence.py", "--run", mine["run_id"], cwd=cwd)
    assert done.returncode == 2, done.stderr
    message = json.loads(done.stderr)["error"]
    assert mine["run_id"] in message and theirs["run_id"] in message
    assert not (Path(mine["directory"]) / "work" / "resilience" / "worklist.json").exists()


def _chaos_inputs(repo, cwd, run):
    """A synthesized run whose resilience contract is sealed: chaos-plan reads both, nothing else."""
    run_id = run["run_id"]
    directory = _synthesize(repo, cwd, run)
    _, worklist = _worklist(repo, cwd, run_id)
    recorded = {**example("resilience"), "target": worklist["target"], "ref": worklist["ref"]}
    del recorded["errors"]  # this run has no call graph
    recorded["inputs"] = worklist["inputs"]
    draft_as(repo, cwd, run_id, "resilience.json", recorded)
    check = script("discover", "resilience_check.py", "--run", run_id, cwd=cwd)
    assert check.returncode == 0, check.stdout + check.stderr
    return directory


def test_stage_chaos(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = target_listing(repo)
    run = open_run(repo, cwd, skill="test-integration:chaos-plan")
    run_id = run["run_id"]
    _chaos_inputs(repo, cwd, run)
    generated = script("test-integration", "chaos_plan.py", "generate", repo, "--run", run_id, cwd=cwd)
    assert generated.returncode == 0, generated.stderr
    plan = repo / ".local" / "chaos" / f"chaos-plan.{run_id}.json"
    assert json.loads(generated.stdout)["plan"] == str(plan)
    assert json.loads(plan.read_text(encoding="utf-8"))["run_id"] == run_id
    assert script("test-integration", "chaos_plan.py", "check", repo, "--run", run_id, cwd=cwd).returncode == 0
    report = script("test-integration", "chaos_report.py", repo, cwd=cwd)
    assert report.returncode == 0, report.stderr
    page = repo / ".local" / "chaos" / f"chaos-plan.{run_id}.html"
    assert report.stdout.strip() == f"Report saved: {page}"
    assert page.read_text(encoding="utf-8").startswith("<!doctype html>")
    assert listing(cwd) == []
    assert sorted(set(target_listing(repo)) - set(before)) == [
        ".local/chaos",
        f".local/chaos/chaos-plan.{run_id}.html",
        f".local/chaos/chaos-plan.{run_id}.json",
    ]


def test_a_resilience_of_another_run_stops_the_chain_at_chaos_plan(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    mine = open_run(repo, cwd, skill="test-integration:chaos-plan")
    theirs = open_run(repo, cwd, skill="test-integration:chaos-plan")
    _chaos_inputs(repo, cwd, theirs)
    _chaos_inputs(repo, cwd, mine)
    foreign(runfiles.load_run(mine["run_id"]), runfiles.load_run(theirs["run_id"]), "resilience.json")
    done = script("test-integration", "chaos_plan.py", "generate", repo, "--run", mine["run_id"], cwd=cwd)
    assert done.returncode == 2, done.stderr
    message = json.loads(done.stderr)["error"]
    assert mine["run_id"] in message and theirs["run_id"] in message
    assert not (repo / ".local" / "chaos").exists()


ITEST_EXAMPLES = REPO / "test-integration" / "references" / "contracts" / "examples"


def _itest_seal(repo, cwd, run_id, key, text):
    """The test-integration copy of the resolver: draft ``key``, write ``text`` to the draft, seal it."""
    done = script("test-integration", "runfiles.py", "draft", repo, "--run", run_id, key, cwd=cwd)
    assert done.returncode == 0, done.stderr
    Path(done.stdout.strip()).write_text(text, encoding="utf-8")
    sealed = script("test-integration", "runfiles.py", "seal", repo, "--run", run_id, key, cwd=cwd)
    assert sealed.returncode == 0, sealed.stderr
    return Path(sealed.stdout.strip())


def _itest_validate(repo, cwd, run_id, stem, text=None):
    """Draft ``stem`` (its schema's example, else ``text``) and seal it with the plugin's checker."""
    if text is None:
        name = "scenario" if stem == "scenarios" else stem
        document = json.loads((ITEST_EXAMPLES / f"{name}.example.json").read_text(encoding="utf-8"))
        text = json.dumps({**document, "run_id": run_id})
    done = script("test-integration", "runfiles.py", "draft", repo, "--run", run_id, f"{stem}.json", cwd=cwd)
    assert done.returncode == 0, done.stderr
    Path(done.stdout.strip()).write_text(text, encoding="utf-8")
    return script("test-integration", "validate_contract.py", f"{stem}.json", "--run", run_id, cwd=cwd)


def _itest_contract(repo, cwd, run_id, stem):
    done = _itest_validate(repo, cwd, run_id, stem)
    assert done.returncode == 0, done.stderr
    return Path(done.stdout.strip())


@pytest.mark.parametrize("stem", ["conventions", "critique", "state", "scenarios"])
def test_a_test_integration_contract_that_breaks_its_schema_stays_a_draft(tmp_path, stem):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    run_id = open_run(repo, cwd, skill="test-integration:integration-test-plan")["run_id"]
    done = _itest_validate(repo, cwd, run_id, stem, json.dumps({"run_id": run_id}))
    assert done.returncode == 1 and not done.stdout, done.stderr
    assert "$: missing required property 'contract_version'" in json.loads(done.stderr)["errors"]
    run = runfiles.load_run(run_id)
    assert runfiles.draft_path(run, f"{stem}.json").exists() and not runfiles.is_sealed(run, f"{stem}.json")


def _journeys_document(run_id):
    return f"# Journeys\n\nRun {run_id}. Generated against commit abc1234.\n\n## Personas\n\n- operator\n"


def _publish_journeys(repo, cwd, run_id):
    return script("test-integration", "runfiles.py", "publish", repo, "--run", run_id, "journeys.md", cwd=cwd)


def test_publish_unchanged_document_prints_nothing_and_says_why_on_standard_error(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    first = open_run(repo, cwd, skill="test-integration:integration-test-plan")
    _itest_seal(repo, cwd, first["run_id"], "journeys.md", _journeys_document(first["run_id"]))
    assert _publish_journeys(repo, cwd, first["run_id"]).returncode == 0
    again = open_run(repo, cwd, skill="test-integration:integration-test-plan")
    _itest_seal(repo, cwd, again["run_id"], "journeys.md", _journeys_document(again["run_id"]))
    second = _publish_journeys(repo, cwd, again["run_id"])
    assert second.returncode == 0, second.stderr
    assert second.stdout == ""
    assert json.loads(second.stderr) == {"note": "not published: the document differs only in its run id"}


def test_publish_a_document_that_changes_another_runs_id_is_published(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    first = open_run(repo, cwd, skill="test-integration:integration-test-plan")
    other = "20200101T000000Z-aaaaaa"
    _itest_seal(repo, cwd, first["run_id"], "journeys.md", _journeys_document(first["run_id"]) + f"See run {other}.\n")
    assert _publish_journeys(repo, cwd, first["run_id"]).returncode == 0
    again = open_run(repo, cwd, skill="test-integration:integration-test-plan")
    changed = _journeys_document(again["run_id"]) + "See run 20210202T000000Z-bbbbbb.\n"
    _itest_seal(repo, cwd, again["run_id"], "journeys.md", changed)
    second = _publish_journeys(repo, cwd, again["run_id"])
    assert second.returncode == 0, second.stderr
    assert second.stdout.strip() == str(repo / "docs" / "journeys.md")
    assert second.stderr == ""
    assert (repo / "docs" / "journeys.md").read_text(encoding="utf-8") == changed


def test_publish_a_ref_run_says_the_run_is_for_a_ref(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    run = open_run(repo, cwd, "--ref", "HEAD", skill="test-integration:integration-test-plan")
    _itest_seal(repo, cwd, run["run_id"], "journeys.md", _journeys_document(run["run_id"]))
    done = _publish_journeys(repo, cwd, run["run_id"])
    assert done.returncode == 0, done.stderr
    assert done.stdout == ""
    note = json.loads(done.stderr)
    assert note == {"note": "not published: the run is for a ref, not the working tree"}


def test_stage_test_plan(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = target_listing(repo)
    run = open_run(repo, cwd, skill="test-integration:integration-test-plan")
    run_id, directory = run["run_id"], Path(run["directory"])
    for stem in ("conventions", "critique", "state", "scenarios"):
        sealed = _itest_contract(repo, cwd, run_id, stem)
        assert sealed == directory / f"{stem}.{run_id}.json"
        found = script("test-integration", "runfiles.py", "path", repo, "--run", run_id, f"{stem}.json", cwd=cwd)
        assert found.stdout.strip() == str(sealed)
    _itest_seal(repo, cwd, run_id, "journeys.md", _journeys_document(run_id))
    assert not (repo / "docs" / "journeys.md").exists()  # sealing publishes nothing
    done = script("test-integration", "runfiles.py", "publish", repo, "--run", run_id, "journeys.md", cwd=cwd)
    assert done.returncode == 0, done.stderr
    published = repo / "docs" / "journeys.md"
    assert published.read_text(encoding="utf-8") == _journeys_document(run_id)
    mtime = published.stat().st_mtime_ns
    # a second run whose document differs only in its run id leaves the published file untouched
    again = open_run(repo, cwd, skill="test-integration:integration-test-plan")
    _itest_seal(repo, cwd, again["run_id"], "journeys.md", _journeys_document(again["run_id"]))
    second = script(
        "test-integration", "runfiles.py", "publish", repo, "--run", again["run_id"], "journeys.md", cwd=cwd
    )
    assert second.returncode == 0, second.stderr
    assert second.stdout.strip() == ""
    assert published.read_text(encoding="utf-8") == _journeys_document(run_id)
    assert published.stat().st_mtime_ns == mtime
    assert listing(cwd) == []
    assert sorted(set(target_listing(repo)) - set(before)) == ["docs", "docs/journeys.md"]


def _report_inputs(repo, cwd, run_id):
    """A run holding the stack, topology and docs contracts and the scenarios plan."""
    for key, name in (("stack.json", "stack"), ("topology.json", "topology"), ("docs.json", "docs")):
        draft_as(repo, cwd, run_id, key, example(name))
        seal(repo, cwd, run_id, key)
    _itest_contract(repo, cwd, run_id, "scenarios")


def test_stage_report(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = target_listing(repo)
    run = open_run(repo, cwd, skill="report:project")
    run_id, directory = run["run_id"], Path(run["directory"])
    _report_inputs(repo, cwd, run_id)
    report = script("report", "project_report.py", repo, "--run", run_id, cwd=cwd)
    assert report.returncode == 0, report.stderr
    page = directory / f"run-report.{run_id}.html"
    assert report.stdout.splitlines()[0] == f"Report saved: {page}"
    text = page.read_text(encoding="utf-8")
    assert text.lower().startswith("<!doctype html>") and run_id in text
    again = script("report", "project_report.py", repo, "--run", "latest", cwd=cwd)  # replaced in place
    assert again.returncode == 0, again.stderr
    assert sorted(p.name for p in directory.glob("run-report.*")) == [page.name]
    assert listing(cwd) == []
    assert target_listing(repo) == before


def test_a_contract_of_another_run_stops_the_chain_at_the_report(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    mine = open_run(repo, cwd, skill="report:project")
    theirs = open_run(repo, cwd, skill="report:project")
    _report_inputs(repo, cwd, theirs["run_id"])
    _report_inputs(repo, cwd, mine["run_id"])
    foreign(runfiles.load_run(mine["run_id"]), runfiles.load_run(theirs["run_id"]), "stack.json")
    done = script("report", "project_report.py", repo, "--run", mine["run_id"], cwd=cwd)
    assert done.returncode == 2, done.stderr
    message = json.loads(done.stderr)["error"]
    assert mine["run_id"] in message and theirs["run_id"] in message
    assert not list(Path(mine["directory"]).glob("run-report.*"))


def test_stage_arazzo_lint(tmp_path):
    fixtures = REPO / "tests" / "fixtures" / "arazzo_auth_lint"
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    (repo / "openapi.yaml").write_text((fixtures / "openapi.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    (repo / "mixed.arazzo.yaml").write_text((fixtures / "mixed.arazzo.yaml").read_text(encoding="utf-8"), "utf-8")
    config = repo / ".local" / "openapi"
    config.mkdir(parents=True)
    (config / "config.yaml").write_text(
        "openapi_spec: openapi.yaml\narazzo_spec: mixed.arazzo.yaml\n", encoding="utf-8"
    )
    before = target_listing(repo)
    run = open_run(repo, cwd, skill="test-api-workflows:arazzo")
    run_id, directory = run["run_id"], Path(run["directory"])
    done = script("test-api-workflows", "runfiles.py", "draft", repo, "--run", run_id, "arazzo.vacuum.json", cwd=cwd)
    assert done.returncode == 0, done.stderr
    Path(done.stdout.strip()).write_text((fixtures / "mixed.vacuum.json").read_text(encoding="utf-8"), encoding="utf-8")
    sealed = script("test-api-workflows", "runfiles.py", "seal", repo, "--run", run_id, "arazzo.vacuum.json", cwd=cwd)
    assert sealed.returncode == 0, sealed.stderr
    lint = script("test-api-workflows", "arazzo_lint.py", repo, "--run", run_id, cwd=cwd)
    assert lint.returncode == 1, lint.stderr  # findings other than the known noise remain
    summary = json.loads(lint.stdout)
    assert summary["known_noise"]["count"] == 3 and summary["findings_file"] == str(
        directory / f"arazzo.lint.{run_id}.json"
    )
    assert json.loads(Path(summary["findings_file"]).read_text(encoding="utf-8"))["run_id"] == run_id
    again = script("test-api-workflows", "arazzo_lint.py", repo, "--run", run_id, cwd=cwd)
    assert again.returncode == 2 and "--force" in json.loads(again.stderr)["error"]
    forced = script("test-api-workflows", "arazzo_lint.py", repo, "--run", run_id, "--force", cwd=cwd)
    assert forced.returncode == 1, forced.stderr
    assert listing(cwd) == []
    assert target_listing(repo) == before  # the findings live in the run, not in the repository


# ---------- the whole chain ----------


def _run_whole_chain(repo, cwd, run, *, publish=True):
    """Every stage in skill order for one run, each with only the target, ``--run`` and value flags; returns stages."""
    run_id, directory = run["run_id"], Path(run["directory"])
    stages = []

    def stage(name, done):
        assert done.returncode == 0, f"{name}: {done.stderr or done.stdout}"
        stages.append(name)

    _synthesize(repo, cwd, run)  # depscan, stack, topology, syft, idmap, six envelopes, depgraph, health, synthesis
    stages += ["depscan", "inventory", "depgraph", "health", "validate and seal"]
    for stem in ("personas", "journeys"):
        draft_as(repo, cwd, run_id, f"{stem}.json", example(stem))
        stage(stem, script("discover", "validate.py", stem, "--run", run_id, cwd=cwd))
    draft_as(repo, cwd, run_id, "access-matrix.json", example("access-matrix"))
    stage("access-matrix", script("discover", "validate.py", "access-matrix", "--run", run_id, cwd=cwd))
    _, worklist = _worklist(repo, cwd, run_id)
    stages.append("resilience evidence")
    recorded = {**example("resilience"), "target": worklist["target"], "ref": worklist["ref"]}
    del recorded["errors"]  # this run has no call graph
    recorded["inputs"] = worklist["inputs"]
    draft_as(repo, cwd, run_id, "resilience.json", recorded)
    stage("resilience check", script("discover", "resilience_check.py", "--run", run_id, cwd=cwd))
    stage("resilience report", script("discover", "resilience_report.py", "--run", run_id, cwd=cwd))
    claimed = script("discover", "runfiles.py", "draft", repo, "--run", run_id, "dependencies.md", cwd=cwd)
    Path(claimed.stdout.strip()).write_text(_dependencies_document(run_id), encoding="utf-8")
    seal(repo, cwd, run_id, "dependencies.md")
    if publish:
        stage(
            "dependency report",
            script("discover", "runfiles.py", "publish", repo, "--run", run_id, "dependencies.md", cwd=cwd),
        )
    draft_as(repo, cwd, run_id, "profile.json", {"name": "local"})
    seal(repo, cwd, run_id, "profile.json")
    stage("chaos generate", script("test-integration", "chaos_plan.py", "generate", repo, "--run", run_id, cwd=cwd))
    stage("chaos check", script("test-integration", "chaos_plan.py", "check", repo, "--run", run_id, cwd=cwd))
    stage("chaos report", script("test-integration", "chaos_report.py", repo, "--run", run_id, cwd=cwd))
    draft_as(repo, cwd, run_id, "docs.json", example("docs"))
    seal(repo, cwd, run_id, "docs.json")
    _itest_contract(repo, cwd, run_id, "scenarios")
    stage("project report", script("report", "project_report.py", repo, "--run", run_id, cwd=cwd))
    assert (directory / f"run-report.{run_id}.html").is_file()
    summaries = REPO / "report" / "references" / "contracts" / "examples" / "summaries.example.json"
    draft_as(repo, cwd, run_id, "summaries.json", json.loads(summaries.read_text(encoding="utf-8")))
    stage("check summaries", script("report", "project_report.py", repo, "--run", run_id, "--check-summaries", cwd=cwd))
    return stages


def test_the_chain_runs_with_only_target_and_run(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = target_listing(repo)
    run = open_run(repo, cwd)
    stages = _run_whole_chain(repo, cwd, run)
    assert len(stages) >= 17
    assert listing(cwd) == []
    gained = sorted(set(target_listing(repo)) - set(before))
    run_id = run["run_id"]
    assert gained == [
        ".local/chaos",
        f".local/chaos/chaos-plan.{run_id}.html",
        f".local/chaos/chaos-plan.{run_id}.json",
        "docs",
        "docs/dependencies.md",
    ]
    assert not [p.name for p in Path(run["directory"]).iterdir() if ".draft." in p.name]


ENVELOPE_KEYS = tuple(f"{stem}.json" for stem in ("service", "package", "config", "security", "platform", "network"))
SYNTH = ("synthesis.json", "depscan.json")

# Every reader of a run_id-bearing file: (plugin, script and arguments, the keys it reads). RUN and TARGET are
# filled in. A key only has to appear in the readers' source or the table below; the completeness tests keep the
# declaration and the code from drifting apart.
CONSUMERS = [
    ("discover", ["callgraph.py", "--run", "RUN"], ("depscan.json",)),
    ("discover", ["validate.py", "personas", "--run", "RUN"], ("personas.json",)),
    ("discover", ["validate.py", "journeys", "--run", "RUN"], ("personas.json", "journeys.json")),
    (
        "discover",
        ["validate.py", "access-matrix", "--run", "RUN"],
        ("personas.json", "journeys.json", "access-matrix.json"),
    ),
    ("discover", ["validate.py", "synthesis", "--run", "RUN"], ("synthesis.json",)),
    ("discover", ["validate.py", "stack", "--run", "RUN"], ("stack.json",)),
    ("discover", ["validate.py", "topology", "--run", "RUN"], ("topology.json",)),
    ("discover", ["validate.py", "docs", "--run", "RUN"], ("docs.json",)),
    *(("discover", ["validate.py", "discovery", "--run", "RUN", key], (key,)) for key in ENVELOPE_KEYS),
    ("discover", ["depgraph.py", "--run", "RUN"], (*ENVELOPE_KEYS, "topology.json", "ids.json")),
    ("discover", ["idmap.py", "--run", "RUN", "--force"], ("topology.json",)),
    ("discover", ["pkggraph.py", "--run", "RUN"], ("topology.json", "ids.json", "syft-image.json")),
    ("discover", ["resilience_evidence.py", "--run", "RUN"], SYNTH),
    ("discover", ["errorpaths.py", "--run", "RUN"], SYNTH),
    ("discover", ["resilience_check.py", "--run", "RUN"], ("resilience.json", *SYNTH)),
    ("discover", ["resilience_report.py", "--run", "RUN"], ("resilience.json",)),
    ("discover", ["dependency_report.py", "--run", "RUN"], ("synthesis.json", "resilience.json")),
    (
        "test-integration",
        ["chaos_plan.py", "generate", "TARGET", "--run", "RUN", "--force"],
        ("resilience.json", "synthesis.json", "profile.json"),
    ),
    ("test-integration", ["chaos_plan.py", "check", "TARGET", "--run", "RUN"], ("chaos-plan.json",)),
    ("test-integration", ["chaos_report.py", "TARGET", "--run", "RUN", "--force"], ("chaos-plan.json",)),
    (
        "report",
        ["project_report.py", "TARGET", "--run", "RUN"],
        (
            "stack.json",
            "topology.json",
            "docs.json",
            "scenarios.json",
            "personas.json",
            "access-matrix.json",
            "journeys.json",
            "synthesis.json",
            "resilience.json",
            *ENVELOPE_KEYS,
            "chaos-plan.json",
            "summaries.json",
        ),
    ),
]
PAIRS = [(plugin, args, key) for plugin, args, keys in CONSUMERS for key in keys]

# Run-scoped JSON keys no script reads, each with the reason; the rest must be read by a declared consumer.
NOT_READ_BY_A_SCRIPT = {
    "call-graph.json": "written by callgraph.py; the agent reads the copy and queries the database",
    "conventions.json": "read by the agent through `runfiles.py path`, never by a script",
    "critique.json": "read by the agent through `runfiles.py path`, never by a script",
    "state.json": "read by the agent through `runfiles.py path`, never by a script",
    "arazzo.lint.json": "written by arazzo_lint.py and read by the agent only",
}
# Keys that appear as a literal in a script's source without the script reading that run file (it writes it).
NOT_A_READ = {
    ("discover/scripts/callgraph.py", "call-graph.json"): "callgraph.py writes it",
    ("discover/scripts/callgraph.py", "package.json"): "the npm manifest name, not the run's envelope",
    ("discover/scripts/errorpaths.py", "call-graph.json"): "only asks whether it is sealed, to word the refusal",
    ("discover/scripts/resilience_check.py", "call-graph.json"): "only asks whether it is sealed, to word the refusal",
    ("discover/scripts/resilience_report.py", "call-graph.json"): "only asks whether it is sealed, to word the refusal",
    ("discover/scripts/pkglifecycle.py", "package.json"): "the npm manifest name, not the run's envelope",
    ("discover/scripts/idmap.py", "ids.json"): "idmap.py writes it",
    ("discover/scripts/pkggraph.py", "package.json"): "the npm manifest name, not the run's envelope",
    ("discover/scripts/pkggraph.py", "synthesis.json"): "the draft it edits; the sealed file is never read",
    ("discover/scripts/docs_fanout.py", "docs.json"): "docs_fanout.py writes it",
    ("test-api-workflows/scripts/arazzo_lint.py", "arazzo.lint.json"): "arazzo_lint.py writes it",
    ("discover/scripts/validate.py", "depscan.json"): "names a derivation; depscanlib/tree.py reads it, only to seal",
}
READER_SOURCES = {
    "discover/scripts/callgraph.py": ["discover/scripts/callgraph.py"],
    "discover/scripts/validate.py": ["discover/scripts/validate.py"],
    "discover/scripts/depgraph.py": ["discover/scripts/depgraph.py", "discover/scripts/depgraphlib"],
    "discover/scripts/idmap.py": ["discover/scripts/idmap.py"],
    "discover/scripts/pkggraph.py": ["discover/scripts/pkggraph.py", "discover/scripts/pkggraphlib"],
    "discover/scripts/resilience_evidence.py": [
        "discover/scripts/resilience_evidence.py",
        "discover/scripts/resiliencelib",
    ],
    "discover/scripts/errorpaths.py": [
        "discover/scripts/errorpaths.py",
        "discover/scripts/resiliencelib/errorpaths.py",
    ],
    "discover/scripts/resilience_check.py": ["discover/scripts/resilience_check.py"],
    "discover/scripts/resilience_report.py": ["discover/scripts/resilience_report.py"],
    "discover/scripts/dependency_report.py": ["discover/scripts/dependency_report.py"],
    "test-integration/scripts/chaos_plan.py": [
        "test-integration/scripts/chaos_plan.py",
        "test-integration/scripts/chaoslib",
    ],
    "test-integration/scripts/chaos_report.py": ["test-integration/scripts/chaos_report.py"],
    "report/scripts/project_report.py": ["report/scripts/project_report.py", "report/scripts/runreport"],
    "discover/scripts/pkglifecycle.py": ["discover/scripts/pkglifecycle.py"],
    "discover/scripts/health.py": ["discover/scripts/health.py"],
    "discover/scripts/docs_fanout.py": ["discover/scripts/docs_fanout.py"],
    "test-api-workflows/scripts/arazzo_lint.py": ["test-api-workflows/scripts/arazzo_lint.py"],
}


def script_path(plugin, args):
    """The repository-relative path of the script a CONSUMERS row runs."""
    return f"{plugin}/scripts/{args[0]}"


def _json_keys():
    import sys

    sys.path.insert(0, str(REPO / "discover" / "scripts"))
    import runfiles

    return {key for key, row in runfiles.TABLE.items() if key.endswith(".json") and row.kind != "tool"}


def _literals(paths):
    import ast

    keys = _json_keys()
    found = set()
    for name in paths:
        path = REPO / name
        for source in [path] if path.is_file() else sorted(path.rglob("*.py")):
            for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Constant) and node.value in keys:
                    found.add(node.value)
    return found


def test_the_consumer_table_is_complete():
    keys = _json_keys()
    declared = {key for _, _, ks in CONSUMERS for key in ks}
    assert declared <= keys, f"keys that are not run-scoped JSON files: {sorted(declared - keys)}"
    assert not (keys - declared) - set(NOT_READ_BY_A_SCRIPT), f"read by nobody: {sorted(keys - declared)}"
    assert not set(NOT_READ_BY_A_SCRIPT) & declared, "an exempt key is declared"
    by_script = {}
    for plugin, args, ks in CONSUMERS:
        by_script.setdefault(script_path(plugin, args), set()).update(ks)
    assert set(READER_SOURCES) >= set(by_script)
    for script_name, paths in READER_SOURCES.items():
        extra = {
            key for key in _literals(paths) - by_script.get(script_name, set()) if (script_name, key) not in NOT_A_READ
        }
        assert not extra, f"{script_name} names run files the table does not list: {sorted(extra)}"
    for script_name in READER_SOURCES:
        assert (REPO / script_name).is_file(), f"READER_SOURCES names a script that is gone: {script_name}"


# Scripts that import runfiles yet read no run_id-bearing JSON file, each with what it does instead (checked by
# reading the script). A script that reads one belongs in CONSUMERS.
NO_RUN_FILE_READS = {
    "test-integration/scripts/validate_contract.py": "reads only the draft it seals; check_document refuses one of another run",
    "discover/scripts/depscan.py": "writes depscan.json and scans the target; reads no run file",
    "discover/scripts/profile_inventory.py": "scans the target (runfiles.cli_target) and prints; opens no run",
    "test-api-workflows/scripts/find_specs.py": "scans the target for OpenAPI documents; opens no run",
    "test-api-fuzzing/scripts/cats_tool.py": "writes the run's cats-results.db and report; the database is a tool-format file with no run_id",
    "dependencies/scripts/bump.py": "resolves the target root only (runfiles.cli_target); opens no run",
    "localization/scripts/check-i18n.py": "copies the original files into the run's scratch directory; reads no run file",
    "localization/scripts/find_duplicate_localizations.py": "writes the run's dedupe plan; reads no run file",
    "localization/scripts/i18n_files.py": "library module: opens or joins a run and copies into scratch; reads no run file",
    "discover/scripts/imagescan.py": "writes the run's syft-image.json from syft's output; reads no run file",
    "discover/scripts/health.py": "reads depgraph.py's scratch file (depgraph.json), which is no run_id-bearing run file",
    "discover/scripts/docs_fanout.py": "reads and writes its own scratch directory and writes docs.json; reads no run file",
    "discover/scripts/pkglifecycle.py": "reads syft.json, a tool-format file with no run_id (the pinned syft gap below)",
    "test-api-workflows/scripts/arazzo_lint.py": "reads arazzo.vacuum.json, a tool-format file with no run_id, and writes its findings",
    "scripts/verify-marketplace.sh": "checks that each plugin's runfiles.py exists (byte-identity is gen_runfiles.py --check); opens no run",
}


# Library modules (not entry scripts) that reach the resolver, directly or through a sibling module: path -> "owner:
# why". A new module that uses the resolver fails until it is listed; the owner is the entry script it serves.
LIBRARY_MODULES = {
    "dependencies/scripts/bumplib/categorize.py": "dependencies/scripts/bump.py: reaches the resolver through a sibling module",
    "dependencies/scripts/bumplib/ecosystems/go.py": "dependencies/scripts/bump.py: reaches the resolver through a sibling module",
    "dependencies/scripts/bumplib/ecosystems/node.py": "dependencies/scripts/bump.py: reaches the resolver through a sibling module",
    "dependencies/scripts/bumplib/ecosystems/python.py": "dependencies/scripts/bump.py: uses the resolver directly",
    "dependencies/scripts/bumplib/orchestrate.py": "dependencies/scripts/bump.py: reaches the resolver through a sibling module",
    "dependencies/scripts/bumplib/projects.py": "dependencies/scripts/bump.py: uses the resolver directly",
    "discover/scripts/depscanlib/report.py": "discover/scripts/depscan.py: reaches the resolver through a sibling module",
    "discover/scripts/depscanlib/run.py": "discover/scripts/depscan.py: uses the resolver directly",
    "discover/scripts/depscanlib/tree.py": "discover/scripts/validate.py: uses the resolver directly",
    "discover/scripts/reportlib/inputs.py": "discover/scripts/dependency_report.py: reaches the resolver through a sibling module (import validate)",
    "discover/scripts/resiliencelib/check.py": "discover/scripts/resilience_check.py: reaches the resolver through a sibling module (import validate)",
    "discover/scripts/resiliencelib/errorpaths.py": "discover/scripts/errorpaths.py: reaches the resolver through a sibling module",
    "discover/scripts/resiliencelib/evidence.py": "discover/scripts/resilience_evidence.py: uses the resolver directly",
    "discover/scripts/resiliencelib/render.py": "discover/scripts/resilience_report.py: reaches the resolver through a sibling module",
    "discover/scripts/resiliencelib/scratch.py": "discover/scripts/resilience_evidence.py: uses the resolver directly",
    "report/scripts/runreport/apis.py": "report/scripts/project_report.py: reaches the resolver through a sibling module",
    "report/scripts/runreport/findings.py": "report/scripts/project_report.py: reaches the resolver through a sibling module",
    "report/scripts/runreport/frame.py": "report/scripts/project_report.py: reaches the resolver through a sibling module",
    "report/scripts/runreport/inputs.py": "report/scripts/project_report.py: uses the resolver directly",
    "report/scripts/runreport/journeys.py": "report/scripts/project_report.py: reaches the resolver through a sibling module",
    "report/scripts/runreport/model.py": "report/scripts/project_report.py: reaches the resolver through a sibling module",
    "report/scripts/runreport/people.py": "report/scripts/project_report.py: reaches the resolver through a sibling module",
    "report/scripts/runreport/plans.py": "report/scripts/project_report.py: reaches the resolver through a sibling module",
    "report/scripts/runreport/render.py": "report/scripts/project_report.py: reaches the resolver through a sibling module",
    "report/scripts/runreport/runinputs.py": "report/scripts/project_report.py: uses the resolver directly",
    "report/scripts/runreport/summaries.py": "report/scripts/project_report.py: uses the resolver directly",
    "report/scripts/runreport/system.py": "report/scripts/project_report.py: reaches the resolver through a sibling module",
    "test-api-fuzzing/scripts/catslib/classify.py": "test-api-fuzzing/scripts/cats_tool.py: reaches the resolver through a sibling module",
    "test-api-fuzzing/scripts/catslib/parse.py": "test-api-fuzzing/scripts/cats_tool.py: reaches the resolver through a sibling module",
    "test-api-fuzzing/scripts/catslib/report.py": "test-api-fuzzing/scripts/cats_tool.py: reaches the resolver through a sibling module",
    "test-api-fuzzing/scripts/catslib/config.py": "test-api-fuzzing/scripts/cats_tool.py: uses the resolver directly",
    "test-api-fuzzing/scripts/catslib/results.py": "test-api-fuzzing/scripts/cats_tool.py: uses the resolver directly",
    "test-api-fuzzing/scripts/catslib/runner.py": "test-api-fuzzing/scripts/cats_tool.py: uses the resolver directly",
    "test-integration/scripts/chaoslib/check.py": "test-integration/scripts/chaos_plan.py: reaches the resolver through a sibling module",
    "test-integration/scripts/chaoslib/cli.py": "test-integration/scripts/chaos_plan.py: uses the resolver directly",
    "test-integration/scripts/chaoslib/generate.py": "test-integration/scripts/chaos_plan.py: reaches the resolver through a sibling module",
    "test-integration/scripts/chaoslib/inputs.py": "test-integration/scripts/chaos_plan.py: reaches the resolver through a sibling module",
}


def _generator_plugins() -> tuple[str, ...]:
    import importlib.util

    spec = importlib.util.spec_from_file_location("gen_runfiles_for_scan", REPO / "scripts" / "gen_runfiles.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.PLUGINS


# Scripts the scan skips, by exact repository-relative path: the canonical resolver, each generated copy (the
# generator's own plugin list) and the generator. A same-named file elsewhere is scanned.
SCAN_EXEMPT_PATHS = frozenset(
    {"scripts/runfiles.py", "scripts/gen_runfiles.py", *(f"{p}/scripts/runfiles.py" for p in _generator_plugins())}
)


def _runfiles_importers(paths=None, root=REPO):
    """Repository-relative paths of tracked scripts under the plugins and ``scripts/`` that reach the resolver
    (see ``uses_runfiles``), minus the resolver's copies and its generator. ``paths`` and ``root`` let a test
    scan a planted tree."""
    from runfiles_structure import runfiles_scan_scripts, uses_runfiles

    scan = runfiles_scan_scripts() if paths is None else paths
    return [p for p in scan if p not in SCAN_EXEMPT_PATHS and uses_runfiles(root / p, root)]


def _declared_by_command():
    """CONSUMERS keyed on (script path, subcommand): the subcommand is the first non-option argument when the
    script has subparsers, else None."""
    from runfiles_structure import subparser_names

    declared = {}
    for plugin, args, ks in CONSUMERS:
        path = script_path(plugin, args)
        subcommand = None
        if subparser_names(REPO / path):
            subcommand = next((a for a in args[1:] if not a.startswith("-")), None)
        declared.setdefault((path, subcommand), set()).update(ks)
    return declared


def test_every_script_that_uses_runfiles_is_a_consumer_or_exempt_with_a_reason():
    from runfiles_structure import entry_scripts, subparser_names

    importers = _runfiles_importers()
    entry = set(entry_scripts(importers))
    consumers = {script_path(plugin, args) for plugin, args, _ in CONSUMERS}
    exempt = set(NO_RUN_FILE_READS)
    assert not consumers & exempt, f"both a consumer and exempt: {sorted(consumers & exempt)}"
    assert entry - exempt == consumers & entry, (
        f"uses runfiles, neither declared nor exempt: {sorted(entry - exempt - consumers)}"
    )
    assert consumers <= entry, f"declared but does not use runfiles: {sorted(consumers - entry)}"
    assert exempt <= entry, f"exempt but does not use runfiles: {sorted(exempt - entry)}"
    # a library module is listed with the entry script it serves
    libraries = set(importers) - entry
    assert libraries == set(LIBRARY_MODULES), (
        f"library modules using runfiles but not listed: {sorted(libraries - set(LIBRARY_MODULES))}; "
        f"listed but not using it: {sorted(set(LIBRARY_MODULES) - libraries)}"
    )
    for module, row in LIBRARY_MODULES.items():
        owner, _, why = row.partition(": ")
        assert owner in entry and why, f"{module}: the row must read '<entry script>: <why>' and name a live entry"
    # subcommands: the declared ones are the subparsers the script defines, both ways
    declared = _declared_by_command()
    for name in consumers & entry:
        commands = set(subparser_names(REPO / name))
        have = {sub for (script_name, sub) in declared if script_name == name}
        assert have == (commands or {None}), (
            f"{name}: declared subcommands {sorted(map(str, have))}, defined {sorted(commands)}"
        )


def test_the_syft_gap_is_pinned(tmp_path):
    """syft.json is syft's own format: it carries no run_id, so a copy from another run is read without complaint."""
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    mine, theirs = open_run(repo, cwd), open_run(repo, cwd)
    for run in (mine, theirs):
        draft_as(repo, cwd, run["run_id"], "syft.json", SYFT)
        seal(repo, cwd, run["run_id"], "syft.json")
    planted = Path(mine["directory"]) / f"syft.{mine['run_id']}.json"
    shutil.copyfile(Path(theirs["directory"]) / f"syft.{theirs['run_id']}.json", planted)
    done = script("discover", "pkglifecycle.py", "--run", mine["run_id"], cwd=cwd)
    assert done.returncode == 0, done.stderr  # a gap, by design: tool-format files pair by name only


def _argv(args, repo, run_id):
    return [str(repo) if word == "TARGET" else run_id if word == "RUN" else word for word in args]


def _file_of(repo, run, key):
    stem, _, ext = key.rpartition(".")
    if key == "chaos-plan.json":
        return repo / ".local" / "chaos" / f"chaos-plan.{run['run_id']}.json"
    return Path(run["directory"]) / f"{stem}.{run['run_id']}.{ext}"


@contextlib.contextmanager
def _overwritten(repo, run, key, change):
    """``change(bytes)`` of the input ``key`` of ``run`` in place of it: in the database for a stored key."""
    row = runfiles.TABLE[key]
    if runfiles.is_stored(row):
        loaded = runfiles.load_run(run["run_id"])
        kept = runfiles.read_sealed_bytes(loaded, key)
        plant(loaded, key, json.loads(change(kept)))
        try:
            yield
        finally:
            plant(loaded, key, json.loads(kept))
        return
    path = _file_of(repo, run, key)
    kept, mode = path.read_bytes(), path.stat().st_mode & 0o777
    path.chmod(0o600)
    path.write_bytes(change(kept))
    try:
        yield
    finally:
        path.write_bytes(kept)
        path.chmod(mode)


def test_each_consumer_rejects_a_file_of_a_second_run(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    mine, theirs = open_run(repo, cwd), open_run(repo, cwd)
    _run_whole_chain(repo, cwd, mine, publish=False)
    _run_whole_chain(repo, cwd, theirs, publish=False)
    wrong = []
    for plugin, args, key in PAIRS:
        with _overwritten(repo, mine, key, lambda _kept, key=key: _file_of(repo, theirs, key).read_bytes()):
            done = script(plugin, *_argv(args, repo, mine["run_id"]), cwd=cwd)
            try:
                message = json.loads(done.stderr)["error"]
            except (ValueError, KeyError, TypeError):
                message = done.stderr
            if done.returncode not in (1, 2) or mine["run_id"] not in message or theirs["run_id"] not in message:
                wrong.append((args[0], key, done.returncode, message[:200]))
    assert not wrong, wrong


def test_validate_rejects_a_draft_of_a_second_run(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    mine, theirs = open_run(repo, cwd), open_run(repo, cwd)
    _run_whole_chain(repo, cwd, theirs, publish=False)
    wrong = []
    for contract, key in (
        ("personas", "personas.json"),
        ("synthesis", "synthesis.json"),
        ("discovery", "service.json"),
    ):
        claimed = script("discover", "runfiles.py", "draft", repo, "--run", mine["run_id"], key, cwd=cwd)
        Path(claimed.stdout.strip()).write_bytes(_file_of(repo, theirs, key).read_bytes())
        extra = [key] if contract == "discovery" else []
        done = script("discover", "validate.py", contract, "--run", mine["run_id"], *extra, cwd=cwd)
        message = done.stderr
        if done.returncode != 2 or mine["run_id"] not in message or theirs["run_id"] not in message:
            wrong.append((contract, done.returncode, message[:200]))
    assert not wrong, wrong


def test_a_failed_runs_leftovers_are_never_picked_up(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    good = open_run(repo, cwd)
    _run_whole_chain(repo, cwd, good, publish=False)
    bad = open_run(repo, cwd)  # newer than the good run, and it failed
    bad_id = bad["run_id"]
    for key in ("synthesis.json", "resilience.json"):
        stale = script("discover", "runfiles.py", "draft", repo, "--run", bad_id, key, cwd=cwd)
        assert stale.returncode == 0, stale.stderr
        Path(stale.stdout.strip()).write_text('{"run_id": "' + bad_id + '", "targ', encoding="utf-8")
    for need in (["synthesis.json"], ["synthesis.json", "resilience.json"], ["stack.json", "scenarios.json"]):
        args = [word for key in need for word in ("--need", key)]
        joined = script("discover", "runfiles.py", "join", repo, "--run", "latest", *args, cwd=cwd)
        assert joined.returncode == 0, joined.stderr
        assert json.loads(joined.stdout)["run_id"] == good["run_id"], need
    byid = script("discover", "runfiles.py", "join", repo, "--run", bad_id, cwd=cwd)
    assert json.loads(byid.stdout)["run_id"] == bad_id
    for argv in (
        ["validate.py", "synthesis", "--run", "RUN"],
        ["runfiles.py", "seal", "TARGET", "--run", "RUN", "resilience.json"],
        ["resilience_check.py", "--run", "RUN"],
    ):
        done = script("discover", *_argv(argv, repo, bad_id), cwd=cwd)
        assert done.returncode == 2, (argv, done.stderr)
        error = json.loads(done.stderr)["error"]  # one JSON object, nothing else on stderr
        assert bad_id in error, (argv, error)
    for key in ("synthesis", "resilience"):
        assert not (Path(bad["directory"]) / f"{key}.{bad_id}.json").exists()


def test_a_truncated_sealed_file_is_refused_by_its_reader_with_one_json_error(tmp_path):
    # a stored document cannot be torn: its tables hold whole rows
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    run = open_run(repo, cwd)
    _run_whole_chain(repo, cwd, run, publish=False)
    wrong = []
    torn_pairs = [pair for pair in PAIRS if not runfiles.is_stored(runfiles.TABLE[pair[2]])]
    assert torn_pairs
    for plugin, args, key in torn_pairs:
        torn = _file_of(repo, run, key)
        with _overwritten(repo, run, key, lambda kept: kept[: len(kept) // 2]):
            done = script(plugin, *_argv(args, repo, run["run_id"]), cwd=cwd)
            try:
                error = json.loads(done.stderr)["error"]
            except (ValueError, KeyError, TypeError):
                error = None
            if done.returncode not in (1, 2) or error is None or torn.name not in error:
                wrong.append((args[0], key, done.returncode, (error or done.stderr)[:160]))
    assert not wrong, wrong


def test_the_scan_exempts_the_resolver_by_exact_path_not_by_name():
    assert {"scripts/runfiles.py", "scripts/gen_runfiles.py", "discover/scripts/runfiles.py"} <= SCAN_EXEMPT_PATHS
    assert "discover/scripts/helpers/runfiles.py" not in SCAN_EXEMPT_PATHS
    assert "discover/scripts/gen_runfiles.py" not in SCAN_EXEMPT_PATHS


def test_the_scan_exemption_does_not_spare_a_same_named_file_elsewhere(tmp_path):
    exempt = "discover/scripts/runfiles.py"
    elsewhere = "discover/scripts/helpers/runfiles.py"
    other_plugin = "other/scripts/runfiles.py"
    for rel in (exempt, elsewhere, other_plugin):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("import runfiles\n", encoding="utf-8")
    found = _runfiles_importers([exempt, elsewhere, other_plugin], tmp_path)
    assert found == [elsewhere, other_plugin]
