"""The whole chain, one stage per task, against the real scripts (#156).

Each stage runs from a working directory that is neither the target nor the run root, and then nothing may have
been written under either. Stages are added as the conversion proceeds; the second-run pass comes last.
"""

import json
import shutil
from pathlib import Path

from pipeline_fixtures import REPO, elsewhere, open_run, script, target


def listing(path):
    return sorted(str(p.relative_to(path)) for p in path.rglob("*"))


def test_stage_scan(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = listing(repo)
    run = open_run(repo, cwd)
    done = script("discover", "depscan.py", "--run", run["run_id"], cwd=cwd)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == f"{run['directory']}/depscan.{run['run_id']}.json"
    assert listing(cwd) == []
    assert listing(repo) == before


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
    done = script("discover", "runfiles.py", "seal", repo, "--run", run_id, key, cwd=cwd)
    assert done.returncode == 0, done.stderr
    return Path(done.stdout.strip())


def test_stage_inventory(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = listing(repo)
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
    assert listing(repo) == before


def test_an_envelope_of_another_run_is_rejected(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    mine, theirs = open_run(repo, cwd), open_run(repo, cwd)
    draft_as(repo, cwd, theirs["run_id"], "service.json", example("service"))
    assert (
        script("discover", "validate.py", "discovery", "--run", theirs["run_id"], "service.json", cwd=cwd).returncode
        == 0
    )
    planted = Path(mine["directory"]) / f"service.{mine['run_id']}.json"
    shutil.copyfile(Path(theirs["directory"]) / f"service.{theirs['run_id']}.json", planted)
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
    before = listing(repo)
    run = open_run(repo, cwd)
    run_id, directory = run["run_id"], Path(run["directory"])
    for stem, done in _stage_profile(repo, cwd, run_id):
        assert done.stdout.strip() == f"{directory}/{stem}.{run_id}.json"
    names = sorted(p.name for p in directory.iterdir())
    for stem in ("stack", "topology", "docs", "personas", "journeys", "access-matrix"):
        assert f"{stem}.{run_id}.json" in names, stem
    assert not [n for n in names if ".draft." in n]
    assert listing(cwd) == []
    assert listing(repo) == before


def test_stage_docs_fanout_writes_the_runs_docs(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = listing(repo)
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
    assert listing(repo) == before


def test_a_companion_of_another_run_is_rejected_in_the_chain(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    mine, theirs = open_run(repo, cwd), open_run(repo, cwd)
    list(_stage_profile(repo, cwd, theirs["run_id"]))
    for stem in ("personas", "journeys"):
        draft_as(repo, cwd, mine["run_id"], f"{stem}.json", example(stem))
        done = script("discover", "validate.py", stem, "--run", mine["run_id"], cwd=cwd)
        assert done.returncode == 0, done.stderr
    planted = Path(mine["directory"]) / f"personas.{mine['run_id']}.json"
    shutil.copyfile(Path(theirs["directory"]) / f"personas.{theirs['run_id']}.json", planted)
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
    assert script("discover", "idmap.py", "--run", run_id, cwd=cwd).returncode == 0
    for stem in ENVELOPES:
        draft_as(repo, cwd, run_id, f"{stem}.json", example(stem))
        done = script("discover", "validate.py", "discovery", "--run", run_id, f"{stem}.json", cwd=cwd)
        assert done.returncode == 0, done.stderr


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
    before = listing(repo)
    run = open_run(repo, cwd)
    run_id = run["run_id"]
    directory = _synthesize(repo, cwd, run)
    assert not [p.name for p in directory.iterdir() if ".draft." in p.name]
    # the report is a rendering of the sealed synthesis: sealed in the run, published to docs/ for a working tree
    claimed = script("discover", "runfiles.py", "draft", repo, "--run", run_id, "dependencies.md", cwd=cwd)
    Path(claimed.stdout.strip()).write_text(f"<!-- run {run_id} -->\n# Dependencies\n")
    seal(repo, cwd, run_id, "dependencies.md")
    published = script("discover", "runfiles.py", "publish", repo, "--run", run_id, "dependencies.md", cwd=cwd)
    assert published.returncode == 0, published.stderr
    assert published.stdout.strip() == str(repo / "docs" / "dependencies.md")
    assert listing(cwd) == []
    (repo / "docs" / "dependencies.md").unlink()
    (repo / "docs").rmdir()
    assert listing(repo) == before


def test_stage_synthesis_a_ref_run_publishes_nothing(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = listing(repo)
    run = open_run(repo, cwd, "--ref", "HEAD")
    run_id = run["run_id"]
    directory = _synthesize(repo, cwd, run)
    done = script("discover", "runfiles.py", "draft", repo, "--run", run_id, "dependencies.md", cwd=cwd)
    Path(done.stdout.strip()).write_text(f"<!-- run {run_id} -->\n# Dependencies\n")
    seal(repo, cwd, run_id, "dependencies.md")
    assert (directory / f"dependencies.{run_id}.md").is_file()
    published = script("discover", "runfiles.py", "publish", repo, "--run", run_id, "dependencies.md", cwd=cwd)
    assert published.returncode == 0, published.stderr
    assert published.stdout.strip() == ""
    assert listing(repo) == before
    assert listing(cwd) == []


def test_a_foreign_envelope_stops_the_chain_at_depgraph(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    mine, theirs = open_run(repo, cwd), open_run(repo, cwd)
    _inventory(repo, cwd, theirs["run_id"])
    _inventory(repo, cwd, mine["run_id"])
    planted = Path(mine["directory"]) / f"service.{mine['run_id']}.json"
    shutil.copyfile(Path(theirs["directory"]) / f"service.{theirs['run_id']}.json", planted)
    done = script("discover", "depgraph.py", "--run", mine["run_id"], cwd=cwd)
    assert done.returncode == 2, done.stderr
    message = json.loads(done.stderr)["error"]
    assert mine["run_id"] in message and theirs["run_id"] in message


def _exposure_inputs(repo, cwd, run):
    """A synthesized run that also holds the journeys contract `exposure.py resolve` reads."""
    directory = _synthesize(repo, cwd, run)
    for stem in ("personas", "journeys"):  # the journeys contract names personas, which must be sealed first
        draft_as(repo, cwd, run["run_id"], f"{stem}.json", example(stem))
        done = script("discover", "validate.py", stem, "--run", run["run_id"], cwd=cwd)
        assert done.returncode == 0, done.stderr
    return directory


def test_stage_exposure(tmp_path, monkeypatch):
    import sys

    sys.path.insert(0, str(REPO / "discover" / "scripts"))
    import exposure
    from exposure_fixture import bfs_runner, fake_build

    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = listing(repo)
    run = open_run(repo, cwd, skill="discover:exposure")
    run_id = run["run_id"]
    directory = _exposure_inputs(repo, cwd, run)
    monkeypatch.chdir(cwd)
    code = exposure.main(["resolve", "--run", run_id], build=fake_build, runner=bfs_runner, version=lambda: "0.9.123")
    assert code == 0
    link = script("discover", "exposure.py", "link", "--run", run_id, cwd=cwd)
    assert link.returncode == 0, link.stderr
    assert link.stdout.strip() == f"{directory}/exposure.{run_id}.json"
    draft_as(repo, cwd, run_id, "exposure.review.json", {"reviews": []})
    seal(repo, cwd, run_id, "exposure.review.json")
    for stage in ("review", "enrich"):
        done = script("discover", "exposure.py", stage, "--run", run_id, cwd=cwd)
        assert done.returncode == 0, done.stderr
    done = script("discover", "validate.py", "exposure", "--run", run_id, cwd=cwd)
    assert done.returncode == 0, done.stderr
    report = script("discover", "exposure_report.py", "--run", run_id, cwd=cwd)
    assert report.returncode == 0, report.stderr
    names = sorted(p.name for p in directory.iterdir())
    for stem, ext in (
        ("exposure.resolution", "json"),
        ("exposure", "json"),
        ("exposure.review", "json"),
        ("synthesis.exposure", "json"),
        ("exposure", "html"),
    ):
        assert f"{stem}.{run_id}.{ext}" in names, stem
    assert run_id in (directory / f"exposure.{run_id}.html").read_text(encoding="utf-8")
    assert not [n for n in names if ".draft." in n or n.endswith(".tmp")]
    assert listing(cwd) == []
    assert listing(repo) == before


def test_a_synthesis_of_another_run_stops_the_chain_at_exposure(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    mine, theirs = open_run(repo, cwd, skill="discover:exposure"), open_run(repo, cwd, skill="discover:exposure")
    _exposure_inputs(repo, cwd, theirs)
    _exposure_inputs(repo, cwd, mine)
    planted = Path(mine["directory"]) / f"synthesis.{mine['run_id']}.json"
    planted.chmod(0o600)
    shutil.copyfile(Path(theirs["directory"]) / f"synthesis.{theirs['run_id']}.json", planted)
    done = script("discover", "exposure.py", "resolve", "--run", mine["run_id"], cwd=cwd)
    assert done.returncode == 2, done.stderr
    message = json.loads(done.stderr)["error"]
    assert mine["run_id"] in message and theirs["run_id"] in message
    assert not (Path(mine["directory"]) / f"exposure.resolution.{mine['run_id']}.json").exists()


def _resilience_inputs(repo, cwd, run):
    """A synthesized run: resilience reads its synthesis and scan, nothing else."""
    return _synthesize(repo, cwd, run)


def _worklist(repo, cwd, run_id):
    done = script("discover", "resilience_evidence.py", "--run", run_id, cwd=cwd)
    assert done.returncode == 0, done.stderr
    return done, json.loads(Path(done.stdout.strip()).read_text(encoding="utf-8"))


def test_stage_resilience(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = listing(repo)
    run = open_run(repo, cwd, skill="discover:resilience")
    run_id = run["run_id"]
    directory = _resilience_inputs(repo, cwd, run)
    done, worklist = _worklist(repo, cwd, run_id)
    assert done.stdout.strip() == f"{directory}/work/resilience/worklist.json"
    assert "scan_root" not in worklist
    recorded = {**example("resilience"), "target": worklist["target"], "ref": worklist["ref"]}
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
    assert listing(cwd) == []
    assert listing(repo) == before  # nothing in the target, docs/ included


def test_a_synthesis_of_another_run_stops_the_chain_at_resilience(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    mine = open_run(repo, cwd, skill="discover:resilience")
    theirs = open_run(repo, cwd, skill="discover:resilience")
    _resilience_inputs(repo, cwd, theirs)
    _resilience_inputs(repo, cwd, mine)
    planted = Path(mine["directory"]) / f"synthesis.{mine['run_id']}.json"
    planted.chmod(0o600)
    shutil.copyfile(Path(theirs["directory"]) / f"synthesis.{theirs['run_id']}.json", planted)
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
    recorded["inputs"] = worklist["inputs"]
    draft_as(repo, cwd, run_id, "resilience.json", recorded)
    check = script("discover", "resilience_check.py", "--run", run_id, cwd=cwd)
    assert check.returncode == 0, check.stdout + check.stderr
    return directory


def test_stage_chaos(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = listing(repo)
    run = open_run(repo, cwd, skill="test-integration:chaos-plan")
    run_id = run["run_id"]
    _chaos_inputs(repo, cwd, run)
    generated = script("test-integration", "chaos_plan.py", "generate", repo, "--run", run_id, cwd=cwd)
    assert generated.returncode == 0, generated.stderr
    plan = repo / ".local" / "chaos" / f"chaos-plan.{run_id}.json"
    assert json.loads(generated.stdout)["plan"] == str(plan)
    assert json.loads(plan.read_text(encoding="utf-8"))["run_id"] == run_id
    assert script("test-integration", "chaos_plan.py", "check", repo, cwd=cwd).returncode == 0
    report = script("test-integration", "chaos_report.py", repo, cwd=cwd)
    assert report.returncode == 0, report.stderr
    page = repo / ".local" / "chaos" / f"chaos-plan.{run_id}.html"
    assert report.stdout.strip() == f"Report saved: {page}"
    assert page.read_text(encoding="utf-8").startswith("<!doctype html>")
    assert listing(cwd) == []
    assert sorted(set(listing(repo)) - set(before)) == [
        ".local",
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
    planted = Path(mine["directory"]) / f"resilience.{mine['run_id']}.json"
    planted.chmod(0o600)
    shutil.copyfile(Path(theirs["directory"]) / f"resilience.{theirs['run_id']}.json", planted)
    done = script("test-integration", "chaos_plan.py", "generate", repo, "--run", mine["run_id"], cwd=cwd)
    assert done.returncode == 2, done.stderr
    message = json.loads(done.stderr)["error"]
    assert mine["run_id"] in message and theirs["run_id"] in message
    assert not (repo / ".local").exists()


ITEST_EXAMPLES = REPO / "test-integration" / "references" / "contracts" / "examples"


def _itest_seal(repo, cwd, run_id, key, text):
    """The test-integration copy of the resolver: draft ``key``, write ``text`` to the draft, seal it."""
    done = script("test-integration", "runfiles.py", "draft", repo, "--run", run_id, key, cwd=cwd)
    assert done.returncode == 0, done.stderr
    Path(done.stdout.strip()).write_text(text, encoding="utf-8")
    sealed = script("test-integration", "runfiles.py", "seal", repo, "--run", run_id, key, cwd=cwd)
    assert sealed.returncode == 0, sealed.stderr
    return Path(sealed.stdout.strip())


def _itest_contract(repo, cwd, run_id, stem):
    name = "scenario" if stem == "scenarios" else stem
    document = json.loads((ITEST_EXAMPLES / f"{name}.example.json").read_text(encoding="utf-8"))
    return _itest_seal(repo, cwd, run_id, f"{stem}.json", json.dumps({**document, "run_id": run_id}))


def _journeys_document(run_id):
    return f"# Journeys\n\nRun {run_id}. Generated against commit abc1234.\n\n## Personas\n\n- operator\n"


def test_stage_test_plan(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = listing(repo)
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
    assert sorted(set(listing(repo)) - set(before)) == ["docs", "docs/journeys.md"]


def _report_inputs(repo, cwd, run_id):
    """A run holding the stack, topology and docs contracts and the scenarios plan."""
    for key, name in (("stack.json", "stack"), ("topology.json", "topology"), ("docs.json", "docs")):
        draft_as(repo, cwd, run_id, key, example(name))
        seal(repo, cwd, run_id, key)
    _itest_contract(repo, cwd, run_id, "scenarios")


def test_stage_report(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    before = listing(repo)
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
    assert listing(repo) == before


def test_a_contract_of_another_run_stops_the_chain_at_the_report(tmp_path):
    repo, cwd = target(tmp_path), elsewhere(tmp_path)
    mine = open_run(repo, cwd, skill="report:project")
    theirs = open_run(repo, cwd, skill="report:project")
    _report_inputs(repo, cwd, theirs["run_id"])
    _report_inputs(repo, cwd, mine["run_id"])
    planted = Path(mine["directory"]) / f"stack.{mine['run_id']}.json"
    planted.chmod(0o600)
    shutil.copyfile(Path(theirs["directory"]) / f"stack.{theirs['run_id']}.json", planted)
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
    before = listing(repo)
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
    assert listing(repo) == before  # the findings live in the run, not in the repository
