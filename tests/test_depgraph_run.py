"""depgraph.py and health.py work on a run: envelopes are paired by run id, not by target and ref (#156)."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from depgraph_fixtures import build_run, call, graph_path, run_depgraph, run_health
from runfiles_fixtures import foreign, install, new_run, plant

import depgraph
import health
import idmap
import runfiles
from depgraphlib import merge

REPO = Path(__file__).resolve().parents[1]
EXAMPLES = REPO / "discover" / "references" / "contracts" / "examples"
ENVELOPES = ("service", "package", "config", "security", "platform", "network")


def example(name):
    return json.loads((EXAMPLES / f"{name}.example.json").read_text(encoding="utf-8"))


def six():
    return [example(name) for name in ENVELOPES]


def test_depgraph_reads_only_the_runs_envelopes(tmp_path):
    topology = example("topology")
    run = build_run(six(), topology, target=tmp_path)
    code, document, err = run_depgraph(run)
    assert code == 0, err
    assert document["target"] == str(run.target)
    assert "ref" not in document
    assert sorted(document["inventory"]["categories"]) == sorted(ENVELOPES)
    assert [c["name"] for c in document["components"]] == [c["name"] for c in topology["components"]]
    assert graph_path(run).parent == run.directory / "work" / "synthesize"


def test_depgraph_merges_the_envelopes_that_are_present():
    run = build_run([example("service")], example("topology"))
    code, document, err = run_depgraph(run)
    assert code == 0, err
    assert list(document["inventory"]["categories"]) == ["service"]


def test_depgraph_takes_target_and_ref_from_the_manifest(tmp_path):
    from repobuilder import git_commit_all, git_init

    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.txt").write_text("x")
    git_init(root)
    git_commit_all(root)
    run = runfiles.open_run(root, skill="discover:synthesize", ref="HEAD")
    install(run, "topology.json", {"components": []})
    install(run, "ids.json", idmap.build_document({"components": []}))
    install(run, "service.json", example("service"))
    code, document, err = run_depgraph(run)
    assert code == 0, err
    assert document["target"] == str(run.target)
    assert document["ref"] == run.ref and set(run.ref) == {"name", "commit"}


def test_an_envelope_of_another_run_is_rejected(tmp_path):
    """Regression: given run B's service.json under run A's name, depgraph merged it when target and ref agreed."""
    target = tmp_path / "target"
    target.mkdir()
    mine = build_run(six(), example("topology"), target=target)
    theirs = new_run(target)
    install(theirs, "service.json", example("service"))
    foreign(mine, theirs, "service.json")
    code, document, err = run_depgraph(mine)
    assert code == 2 and document is None
    message = json.loads(err)["error"]
    assert mine.run_id in message and theirs.run_id in message


def test_an_envelope_for_another_target_needs_no_separate_check(tmp_path):
    """The old mixed-provenance case, built as two runs: rejected by id, with no target comparison."""
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir(), second.mkdir()
    mine = build_run(six(), example("topology"), target=first)
    theirs = new_run(second)
    install(theirs, "network.json", example("network"))
    foreign(mine, theirs, "network.json")
    code, _, err = run_depgraph(mine)
    assert code == 2
    message = json.loads(err)["error"]
    assert mine.run_id in message and theirs.run_id in message
    assert "target/ref" not in message
    assert not hasattr(merge, "MixedProvenanceError")


def test_an_envelope_without_a_run_id_is_rejected():
    run = build_run(six(), example("topology"))
    path = runfiles.sealed_path(run, "config.json")
    document = json.loads(path.read_text(encoding="utf-8"))
    del document["run_id"]
    plant(run, "config.json", json.dumps(document))
    code, _, err = run_depgraph(run)
    assert code == 2 and "config" in json.loads(err)["error"] and "run_id" in json.loads(err)["error"]


@pytest.mark.parametrize("key", ["topology.json", "ids.json"])
def test_a_missing_required_file_is_named(key):
    run = build_run(six(), example("topology"))
    plant(run, key, None)
    code, _, err = run_depgraph(run)
    assert code == 2
    message = json.loads(err)["error"]
    assert key.split(".")[0] in message and run.run_id in message


def test_ids_that_omit_a_component_are_refused():
    run = build_run(six(), example("topology"), ids={"components": [], "services": [], "skipped": []})
    code, _, err = run_depgraph(run)
    assert code == 2 and "ids.json" in json.loads(err)["error"]


def test_the_ids_in_ids_json_name_the_component_nodes():
    topology = {"components": [{"name": "api server"}]}
    ids = {"components": [{"id": "component:renamed", "name": "api server"}], "services": [], "skipped": []}
    run = build_run([example("service")], topology, ids=ids)
    code, document, err = run_depgraph(run)
    assert code == 0, err
    assert [c["id"] for c in document["components"]] == ["component:renamed"]


@pytest.mark.parametrize("flags", [["x.json"], ["--topology", "t.json"], ["--out", "o.json"]])
def test_the_old_path_arguments_are_gone(flags):
    code, _, err = call(depgraph, "20261206T141503Z-3fa9c1", *flags)
    assert code == 2 and "error" in json.loads(err)


def test_depgraph_twice_replaces_the_scratch_graph():
    run = build_run(six(), example("topology"))
    assert run_depgraph(run)[0] == 0
    first = graph_path(run).read_bytes()
    assert run_depgraph(run)[0] == 0
    assert graph_path(run).read_bytes() == first


def test_scratch_is_not_frozen_but_ids_are():
    run = build_run(six(), example("topology"))
    install(run, "synthesis.json", {"contract_version": "1.1.0"})
    assert run_depgraph(run)[0] == 0
    code, _, err = call(idmap, run.run_id, "--force")
    assert code == 2
    assert "synthesis.json" in json.loads(err)["error"]


def test_health_writes_beside_the_graph_and_prints_its_path():
    run = build_run(six(), example("topology"))
    run_depgraph(run)
    code, out, err = call(health, run.run_id)
    assert code == 0, err
    assert Path(out.strip()) == graph_path(run).parent / "health.json"
    assert run_health(run)[0] == 0


def test_a_run_with_no_sealed_envelope_is_refused():
    run = build_run([], example("topology"))
    code, document, err = run_depgraph(run)
    assert code == 2 and document is None
    message = json.loads(err)["error"]
    assert run.run_id in message
    for key in ENVELOPES:
        assert f"{key}.json" in message
    assert not graph_path(run).exists()


def test_a_claimed_but_unsealed_envelope_is_refused_not_skipped():
    run = build_run([example("service")], example("topology"))
    runfiles.claim_draft(run, "network.json")
    code, _, err = run_depgraph(run)
    assert code == 2
    message = json.loads(err)["error"]
    assert "network.json" in message and "service.json" not in message and run.run_id in message


def test_a_failed_rerun_removes_the_previous_graph_and_health():
    run = build_run(six(), example("topology"))
    assert run_depgraph(run)[0] == 0 and run_health(run)[0] == 0
    path = runfiles.sealed_path(run, "service.json")
    document = json.loads(path.read_text(encoding="utf-8"))
    document["categories"]["service"]["dependencies"] = ["just-a-string"]
    plant(run, "service.json", json.dumps(document))
    assert run_depgraph(run)[0] == 2
    assert not graph_path(run).exists()
    assert not (graph_path(run).parent / "health.json").exists()
    code, _, err = run_health(run)
    assert code == 2 and "depgraph.py --run" in json.loads(err)["error"]


def test_a_failed_graph_replace_leaves_no_partial_file_or_staged_leftover(monkeypatch):
    from types import SimpleNamespace

    import stagedwrite

    run = build_run(six(), example("topology"))

    def refuse(src, dst, *args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(stagedwrite, "os", SimpleNamespace(replace=refuse))  # only the helper's replace
    code, _, err = run_depgraph(run)
    assert code == 2 and "disk full" in err
    assert not graph_path(run).exists()
    assert not [p.name for p in graph_path(run).parent.iterdir() if p.name.startswith(".")]


def test_a_failed_health_replace_leaves_the_earlier_health_intact(monkeypatch):
    from types import SimpleNamespace

    import stagedwrite

    run = build_run(six(), example("topology"))
    assert run_depgraph(run)[0] == 0 and run_health(run)[0] == 0
    health_path = graph_path(run).parent / "health.json"
    earlier = health_path.read_bytes()

    def refuse(src, dst, *args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(stagedwrite, "os", SimpleNamespace(replace=refuse))  # only the helper's replace
    code, _, err = run_health(run)
    assert code == 2 and "disk full" in json.loads(err)["error"]
    assert health_path.read_bytes() == earlier
    assert not [p.name for p in health_path.parent.iterdir() if p.name.startswith(".")]


@pytest.mark.parametrize("state", ["stored", "never stored"])
def test_an_envelope_with_an_unsealed_draft_is_not_merged(state):
    run = build_run([example("service"), example("network")], example("topology"))
    if state == "stored":
        runfiles.revise(run, "network.json")
    else:
        plant(run, "network.json", None)
        runfiles.claim_draft(run, "network.json")
    code, document, err = run_depgraph(run)
    assert code == 2 and document is None
    message = json.loads(err)["error"]
    assert "network.json" in message and "service.json" not in message


def test_an_unfinished_revision_is_to_be_sealed_or_deleted():
    run = build_run([example("service")], example("topology"))
    draft = runfiles.revise(run, "service.json")
    code, _, err = run_depgraph(run)
    message = json.loads(err)["error"]
    assert code == 2 and f"delete {draft.name} to drop the change" in message
    assert "start a new run" not in message
