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
