"""pkggraph.py sets `package_graph` in a run's draft synthesis.json (#195)."""

import itertools
import json
import shutil
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from depgraph_fixtures import build_run, call
from runfiles_fixtures import install, plant

import pkggraph
import runfiles
import validate

REPO = Path(__file__).resolve().parents[1]
FIXTURE = REPO / "tests" / "fixtures" / "pkggraph"
EXAMPLE = REPO / "discover" / "references" / "contracts" / "examples" / "synthesis.example.json"
TOPOLOGY = {"components": [{"name": "example-app", "role": "report job", "evidence": ["pyproject.toml:2"]}]}


def example_run(tmp_path, *, syft=True):
    """A run over a copy of the frozen example, holding syft.json and a claimed synthesis draft."""
    target = shutil.copytree(FIXTURE, tmp_path / "example-app")
    run = build_run(topology=TOPOLOGY, target=target)
    if syft:
        install(run, "syft.json", FIXTURE / "syft.json")
    document = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    document.pop("package_graph", None)
    document["run_id"] = run.run_id
    draft = runfiles.claim_draft(run, "synthesis.json")
    draft.write_text(json.dumps(document), encoding="utf-8")
    return run, draft, document


def test_the_frozen_example_reproduces_each_profiles_path(tmp_path):
    run, draft, _ = example_run(tmp_path)
    code, out, err = call(pkggraph, run.run_id)
    assert code == 0, err
    graph = json.loads(draft.read_text(encoding="utf-8"))["package_graph"]
    assert json.loads(out) == {
        "draft": str(draft),
        "profiles": 2,
        "nodes": len(graph["nodes"]),
        "edges": len(graph["edges"]),
        "unavailable": [],
        "unmatched": {},
        "pinned_elsewhere": {},
        "unparsed": 0,
        "files_in_no_component": 0,
        "files_in_several_components": 0,
        "unreadable_manifests": [],
        "pip_files_without_profile": [],
        "links_unlisted": {},
        "lockfiles_not_read": [],
    }
    for profile, client, codec in (
        ("requirements-dev.txt", "1.3.0", "4.6.0"),
        ("requirements-service.txt", "1.2.3", "4.5.6"),
    ):
        step = {(e["from"], e["to"]) for e in graph["edges"] if e.get("profile") in (None, profile)}
        chain = [
            "component:example-app",
            "file:src/report.py",
            f"pkg:pypi/example-client@{client}",
            f"pkg:pypi/example-codec@{codec}",
        ]
        for source, target in itertools.pairwise(chain):
            assert (source, target) in step
    nodes = {n["id"]: n for n in graph["nodes"]}
    for edge in graph["edges"]:
        assert edge["evidence"]
        assert edge["from"] in nodes and edge["to"] in nodes
        for end in (nodes[edge["from"]], nodes[edge["to"]]):
            assert end["kind"] != "package" or edge["profile"] in end["profiles"]
    assert nodes["component:example-app"]["evidence"] == ["pyproject.toml:2"]
    assert nodes["file:src/report.py"]["evidence"] == ["src/report.py"]
    assert nodes["pkg:pypi/example-codec@4.5.6"] == {
        "id": "pkg:pypi/example-codec@4.5.6",
        "kind": "package",
        "name": "example-codec",
        "version": "4.5.6",
        "profiles": ["requirements-service.txt"],
        "evidence": ["requirements-service.txt"],
    }


def test_the_rest_of_the_draft_is_unchanged_and_a_second_run_is_identical(tmp_path):
    run, draft, document = example_run(tmp_path)
    assert call(pkggraph, run.run_id)[0] == 0
    first = draft.read_bytes()
    written = json.loads(first)
    del written["package_graph"]
    assert written == document
    assert call(pkggraph, run.run_id)[0] == 0
    assert draft.read_bytes() == first


def test_the_section_validates_and_seals(tmp_path, capsys):
    run, _, _ = example_run(tmp_path)
    assert call(pkggraph, run.run_id)[0] == 0
    assert validate.main(["validate.py", "synthesis", "--run", run.run_id]) == 0, capsys.readouterr().err
    assert runfiles.read_json(run, "synthesis.json")["package_graph"]["edges"]


def test_what_the_section_misses_is_one_assumption_however_often_it_runs(tmp_path):
    run, draft, document = example_run(tmp_path)
    (run.scan_root / "src" / "more.py").write_text("import gone\n", encoding="utf-8")
    for i in range(7):
        (run.scan_root / f"service{i}.txt").write_text("client==1.0\n", encoding="utf-8")
    for _ in range(2):
        assert call(pkggraph, run.run_id)[0] == 0
    kept, mine = json.loads(draft.read_text(encoding="utf-8"))["assumptions"]
    assert [kept] == document["assumptions"]
    assert mine["claim"].startswith("package_graph: ")
    assert "(1 python)" in mine["claim"] and "service4.txt and 2 more" in mine["claim"]


def test_an_unread_lockfile_and_an_unlisted_link_are_in_the_assumption(tmp_path):
    run, draft, _ = example_run(tmp_path)
    lock = {"lockfileVersion": 3, "packages": {"node_modules/a": {"version": "1", "dependencies": {"b": "1"}}}}
    lock["packages"]["node_modules/b"] = {"version": "1"}
    for directory, text in (("web", json.dumps(lock)), ("old", "{")):
        (run.scan_root / directory).mkdir()
        (run.scan_root / directory / "package-lock.json").write_text(text, encoding="utf-8")
    syft = runfiles.read_json(run, "syft.json")
    locations = [{"path": f"/{d}/package-lock.json"} for d in ("web", "old")]
    syft["artifacts"].append(
        {"id": "a", "type": "npm", "name": "a", "version": "1", "purl": "pkg:npm/a@1", "locations": locations}
    )
    install(run, "syft.json", syft)

    code, out, err = call(pkggraph, run.run_id)
    assert code == 0, err
    summary = json.loads(out)
    assert summary["links_unlisted"] == {"web/package-lock.json": 1}
    assert summary["lockfiles_not_read"] == ["old/package-lock.json"]
    claim = json.loads(draft.read_text(encoding="utf-8"))["assumptions"][-1]["claim"]
    assert "links to packages that syft does not list: 1" in claim
    assert "could not be read: old/package-lock.json" in claim


def test_an_edge_to_an_unknown_node_or_profile_does_not_seal(tmp_path, capsys):
    run, draft, _ = example_run(tmp_path)
    assert call(pkggraph, run.run_id)[0] == 0
    document = json.loads(draft.read_text(encoding="utf-8"))
    edges = document["package_graph"]["edges"]
    edges[:] = [e for e in edges if e["kind"] == "imports"][:1]
    edges.append({**edges[0], "to": "pkg:pypi/absent@1", "profile": "absent.txt"})
    edges.append({k: v for k, v in edges[0].items() if k != "profile"})
    draft.write_text(json.dumps(document), encoding="utf-8")
    assert validate.main(["validate.py", "synthesis", "--run", run.run_id]) == 1
    errors = json.loads(capsys.readouterr().err)["errors"]
    assert [e.split(":")[0] for e in errors] == [
        "$.package_graph.edges[1].to",
        "$.package_graph.edges[1].profile",
        "$.package_graph.edges[2].profile",
    ]


def test_no_syft_json_writes_only_the_assumption_and_exits_0(tmp_path):
    run, draft, document = example_run(tmp_path, syft=False)
    install(run, "package.json", {"categories": {"package": {"status": "failed"}}})
    code, out, err = call(pkggraph, run.run_id)
    assert (code, out) == (0, "")
    assert "syft.json" in err
    written = json.loads(draft.read_text(encoding="utf-8"))
    assert "package scan failed" in written["assumptions"].pop()["claim"]
    assert written == document


def test_a_scan_whose_output_went_with_the_run_directory_exits_2(tmp_path):
    run, draft, _ = example_run(tmp_path, syft=False)
    install(run, "package.json", {"categories": {"package": {"status": "discovered"}}})
    before = draft.read_bytes()
    code, out, err = call(pkggraph, run.run_id)
    assert (code, out) == (2, "")
    assert "start a new run" in json.loads(err)["error"]
    assert draft.read_bytes() == before


@pytest.mark.parametrize("syft", [True, False])
def test_the_scanned_image_follows_syft_image_json(tmp_path, syft):
    run, draft, _ = example_run(tmp_path, syft=syft)
    image = {"ref": "demo:1", "digest": "sha256:" + "a" * 64}
    install(run, "syft-image.json", {**image, "packages": []})
    assert call(pkggraph, run.run_id)[0] == 0
    assert json.loads(draft.read_text(encoding="utf-8"))["scanned_image"] == image
    plant(run, "syft-image.json", None)  # a rerun without it removes the field
    assert call(pkggraph, run.run_id)[0] == 0
    assert "scanned_image" not in json.loads(draft.read_text(encoding="utf-8"))
    install(run, "syft-image.json", {**image, "packages": []})
    assert call(pkggraph, run.run_id)[0] == 0
    assert validate.main(["validate.py", "synthesis", "--run", run.run_id]) == 0


def test_a_sealed_synthesis_exits_2_and_is_unchanged(tmp_path):
    run, _, _ = example_run(tmp_path)
    sealed = runfiles.seal(run, "synthesis.json", validated_by="validate.py")
    before = sealed.read_bytes()
    code, out, err = call(pkggraph, run.run_id)
    assert (code, out) == (2, "")
    assert "no draft" in json.loads(err)["error"]
    assert sealed.read_bytes() == before
