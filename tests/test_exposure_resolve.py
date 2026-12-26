# tests/test_exposure_resolve.py
import fcntl
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

from exposure_fixture import (
    RECORDED_GRAPH,
    FIXTURE_FILES,
    bfs_runner,
    fake_build,
    fixture_journeys,
    fixture_journeys_md,
    fixture_synthesis,
    line_of,
    make_run,
    plant,
)
from repobuilder import git_commit_all, git_init
from runfiles_fixtures import foreign
import runfiles
from stderr_json import last_error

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
def run(repo):
    return make_run(repo)


def args_for(run, *extra):
    return ["resolve", "--run", run.run_id, *extra]


def resolution(run):
    return runfiles.read_json(run, "exposure.resolution.json")


def error_of(capsys):
    return json.loads(capsys.readouterr().err)["error"]


def site(doc, dep_id, file):
    dep = next(d for d in doc["dependencies"] if d["id"] == dep_id)
    return next(s for s in dep["sites"] if s["site"].startswith(file + ":"))


@pytest.fixture
def resolved(run):
    assert cli(args_for(run)) == 0
    return resolution(run)


def test_resolve_writes_the_resolution_file(resolved, run, capsys):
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
    assert (run.directory / "graphify-out" / "graph.json").is_file()
    assert not list(run.directory.glob("graph.calls.*"))  # link derives its call-only graph in scratch
    assert set(doc["journeys"][0]) >= {"id", "name", "business_criticality", "entry_point", "evidence", "node_id",
                                       "resolved_by", "reason", "candidates"}  # fmt: skip
    assert doc["journeys"][0]["resolved_by"] == "heuristic"


def test_the_resolution_carries_no_path(resolved, run):
    assert not {"root", "graph", "calls_graph"} & set(resolved)
    assert resolved["run_id"] == run.run_id


def test_resolution_path_is_printed(run, capsys):
    assert cli(args_for(run)) == 0
    assert capsys.readouterr().out.strip() == str(run.directory / f"exposure.resolution.{run.run_id}.json")


def test_ambiguous_journey_lists_candidates_with_location(run):
    doc = fixture_journeys()
    doc["candidates"] = [doc["candidates"][0] | {"entry_point": "GET", "evidence": []}]
    runfiles.write_json(run, "journeys.json", doc, force=True)
    assert cli(args_for(run)) == 0
    entry = resolution(run)["journeys"][0]
    assert entry["node_id"] is None and entry["resolved_by"] is None and entry["reason"] == "ambiguous"
    assert [c["node_id"] for c in entry["candidates"]] == ["app_admin_export_report", "app_routes_healthz"]
    assert entry["candidates"][1]["location"] == f"app/routes.py:{line_of('app/routes.py', 'def healthz')}"
    assert all(set(c) == {"node_id", "label", "location"} for c in entry["candidates"])


def test_a_confirmed_document_wins_and_the_run_is_the_fallback(repo, capsys):
    (repo / "docs").mkdir()
    (repo / "docs" / "journeys.md").write_text(fixture_journeys_md(), encoding="utf-8")
    both = make_run(repo)  # a sealed journeys.json and a person-confirmed document: the document wins
    assert cli(args_for(both)) == 0
    assert resolution(both)["journey_source"] == "confirmed"
    only_document = make_run(repo, journeys=None)
    assert cli(args_for(only_document)) == 0
    assert resolution(only_document)["journey_source"] == "confirmed"
    (repo / "docs" / "journeys.md").unlink()
    only_run = make_run(repo)
    assert cli(args_for(only_run)) == 0
    assert resolution(only_run)["journey_source"] == "candidate"
    neither = make_run(repo, journeys=None)
    capsys.readouterr()
    assert cli(args_for(neither)) == 2
    error = error_of(capsys)
    assert "journeys.json" in error and "docs/journeys.md" in error and neither.run_id in error, error
    assert not runfiles.sealed_path(neither, "exposure.resolution.json").exists()


def test_nothing_is_written_under_the_scan_root(repo, run):
    before = listing(repo)
    assert cli(args_for(run)) == 0
    assert listing(repo) == before


def test_nothing_is_written_under_the_scan_root_of_a_ref_run(tmp_path):
    root = tmp_path / "gitrepo"
    for rel, text in FIXTURE_FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    git_commit_all(git_init(root))
    ref_run = make_run(root, open_ref="HEAD")
    assert ref_run.scan_root != root
    before, snapshot = listing(root), listing(ref_run.scan_root)
    assert cli(args_for(ref_run)) == 0
    assert listing(root) == before and listing(ref_run.scan_root) == snapshot


def test_existing_resolution_is_not_overwritten_without_force(run, capsys):
    assert cli(args_for(run)) == 0
    path = runfiles.sealed_path(run, "exposure.resolution.json")
    edited = json.loads(path.read_text(encoding="utf-8"))
    edited["journeys"][5]["node_id"] = "app_routes_healthz"
    path.write_text(json.dumps(edited), encoding="utf-8")
    kept = path.read_bytes()
    capsys.readouterr()
    assert cli(args_for(run)) == 2
    error = error_of(capsys)
    assert "exposure.resolution." in error and "--force" in error
    assert path.read_bytes() == kept
    assert cli(args_for(run, "--force")) == 0
    assert resolution(run)["journeys"][5]["node_id"] is None


def test_missing_graphify_exits_2_with_install_hint(run, capsys):
    from exposurelib.codegraph import INSTALL_HINT, GraphBuildError

    def build(root, out_dir, run=None):
        raise GraphBuildError(f"graphify is not installed; {INSTALL_HINT}")

    assert cli(args_for(run), build=build) == 2
    assert INSTALL_HINT in error_of(capsys)
    assert not runfiles.sealed_path(run, "exposure.resolution.json").exists()


def test_a_run_without_a_synthesis_is_refused_naming_it(repo, capsys):
    bare = make_run(repo)
    runfiles.sealed_path(bare, "synthesis.json").unlink()
    assert cli(args_for(bare)) == 2
    error = error_of(capsys)
    assert "synthesis" in error and bare.run_id in error, error


def _bad_synthesis_cases():
    good = fixture_synthesis()
    yield "no_target", {k: v for k, v in good.items() if k != "target"}, "target"
    yield "target_not_string", good | {"target": 5}, "target"
    yield "ref_string", good | {"ref": "main"}, "ref"
    yield "ref_missing_commit", good | {"ref": {"name": "main"}}, "ref"
    yield "ref_commit_not_string", good | {"ref": {"name": "main", "commit": 7}}, "ref"
    yield "no_inventory", {k: v for k, v in good.items() if k != "inventory"}, "inventory"
    yield (
        "category_failed",
        good | {"inventory": {"categories": {**good["inventory"]["categories"], "service": {"status": "failed"}}}},
        "service",
    )


@pytest.mark.parametrize(
    ("label", "doc", "names"),
    list(_bad_synthesis_cases()),
)
def test_malformed_synthesis_is_one_named_error(label, doc, names, run, capsys):
    runfiles.write_json(run, "synthesis.json", doc, force=True)
    assert cli(args_for(run)) == 2
    err = json.loads(capsys.readouterr().err)
    assert list(err) == ["error"] and names in err["error"]
    assert not runfiles.sealed_path(run, "exposure.resolution.json").exists()


@pytest.mark.parametrize(
    "text", ["{not json", "[]", "null", "[" * 100000 + "]" * 100000], ids=["bad-json", "list", "null", "deep"]
)
def test_an_unusable_synthesis_exits_2_naming_the_file(text, run, capsys):
    plant(run, "synthesis.json", text)
    assert cli(args_for(run)) == 2
    error = error_of(capsys)
    assert "synthesis." in error and "Traceback" not in error, error[:200]


def test_bad_journey_input_exits_2_naming_the_file(run, capsys):
    runfiles.write_json(run, "journeys.json", {"candidates": [{"id": "J1"}]}, force=True)
    assert cli(args_for(run)) == 2
    assert "journeys.json" in error_of(capsys)


def test_a_run_that_does_not_exist_exits_2_naming_it(run, capsys):
    assert cli(["resolve", "--run", "20261206T141503Z-3fa9c1"]) == 2
    assert "20261206T141503Z-3fa9c1" in error_of(capsys)


@pytest.mark.parametrize("value", ["../x", "/abs/path", "", "20261206T141503Z-3FA9C1", "latest"])
def test_a_run_value_that_is_a_path_in_disguise_is_refused(value, capsys):
    assert cli(["resolve", "--run", value]) == 2
    assert "run" in error_of(capsys)


@pytest.mark.parametrize(
    "extra",
    [
        ["--root", "x"],
        ["--synthesis", "x.json"],
        ["--run-dir", "x"],
        ["--journeys", "x.json"],
        ["x.json"],
    ],
)
def test_resolve_takes_only_the_run(extra, run, capsys):
    before = listing(run.directory)
    with pytest.raises(SystemExit) as stop:
        cli(args_for(run, *extra))
    assert stop.value.code == 2
    assert "usage" in error_of(capsys)
    assert listing(run.directory) == before


@pytest.mark.parametrize(
    "args",
    [["link", "x.json"], ["link", "--out", "x.json"], ["review", "a.json", "b.json"], ["enrich", "e.json", "s.json"]],
)
def test_the_other_stages_take_no_path_either(args, run, capsys):
    with pytest.raises(SystemExit) as stop:
        cli([*args, "--run", run.run_id])
    assert stop.value.code == 2


def test_a_handed_synthesis_is_not_read_in_place(run, tmp_path, capsys):
    handed = tmp_path / "handed.json"
    handed.write_text(json.dumps(fixture_synthesis()), encoding="utf-8")
    with pytest.raises(SystemExit) as stop:
        cli(["resolve", str(handed), "--run", run.run_id])
    assert stop.value.code == 2
    assert not runfiles.sealed_path(run, "exposure.resolution.json").exists()


def test_unrecognized_graph_output_exits_2(run, capsys):
    def build(root, out_dir, run=None):
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "graph.json").write_text("{}", encoding="utf-8")
        return out_dir / "graph.json"

    assert cli(args_for(run), build=build) == 2
    assert "not a graphify graph" in error_of(capsys)


def test_version_failure_exits_2(run, capsys):
    import exposure
    from exposurelib.codegraph import GraphBuildError

    def version():
        raise GraphBuildError("graphify --version gave unrecognized output")

    code = exposure.main(args_for(run), build=fake_build, runner=bfs_runner, version=version)
    assert code == 2
    assert "unrecognized" in error_of(capsys)


def test_usage_error_is_json_on_stderr():
    result = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True)
    assert result.returncode == 2
    last_error(result.stderr, only=True)
    assert "Traceback" not in result.stderr


def test_unknown_subcommand_is_json_usage_error():
    result = subprocess.run([sys.executable, str(SCRIPT), "bogus"], capture_output=True, text=True)
    assert result.returncode == 2
    last_error(result.stderr, only=True)


def test_subprocess_missing_run_is_json_error():
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "resolve", "--run", "20261206T141503Z-3fa9c1"],
        capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )  # fmt: skip
    assert result.returncode == 2
    assert "start a new run" in json.loads(result.stderr)["error"]
    assert "Traceback" not in result.stderr


def _graph_with(mutate):
    doc = json.loads(RECORDED_GRAPH.read_text(encoding="utf-8"))
    mutate(doc)
    return json.dumps(doc)


def _drop(key, where):
    def mutate(doc):
        del doc[where][0][key]

    return mutate


BAD_GRAPHS = {
    "node_without_id": (_graph_with(_drop("id", "nodes")), "is not a graphify graph: node"),
    "node_id_not_string": (_graph_with(lambda d: d["nodes"][0].update(id=5)), "is not a graphify graph: node"),
    "node_label_not_string": (
        _graph_with(lambda d: d["nodes"][0].update(label=["x"])),
        "'label' is not a string",
    ),
    "non_object_node": (_graph_with(lambda d: d["nodes"].append("loose")), "is not a graphify graph: node"),
    "non_object_link": (_graph_with(lambda d: d["links"].append(7)), "is not a graphify graph: link"),
    "link_without_source": (_graph_with(_drop("source", "links")), "is not a graphify graph: link"),
    "link_without_target": (_graph_with(_drop("target", "links")), "is not a graphify graph: link"),
    "deep_nesting": ("[" * 100000 + "]" * 100000, "RecursionError"),
}


@pytest.mark.parametrize("case", sorted(BAD_GRAPHS))
def test_malformed_graph_is_one_named_error(case, run, capsys):
    text, names = BAD_GRAPHS[case]

    def build(root, out_dir, run=None):
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "graph.json").write_text(text, encoding="utf-8")
        return out_dir / "graph.json"

    assert cli(args_for(run), build=build) == 2
    err = json.loads(capsys.readouterr().err)
    assert list(err) == ["error"] and names in err["error"] and str(run.directory) in err["error"]
    assert not runfiles.sealed_path(run, "exposure.resolution.json").exists()


def test_unexpected_exception_is_one_json_error(run, capsys):
    def build(root, out_dir, run=None):
        raise RuntimeError("boom")

    assert cli(args_for(run), build=build) == 2
    err = json.loads(capsys.readouterr().err)
    assert list(err) == ["error"] and "boom" in err["error"] and "RuntimeError" in err["error"]


def test_symlinked_graph_output_into_the_scan_root_is_rejected(repo, run, capsys):
    (run.directory / "graphify-out").symlink_to(repo, target_is_directory=True)
    before = listing(repo)
    assert cli(args_for(run)) == 2
    assert "inside" in error_of(capsys)
    assert listing(repo) == before


def test_rerun_after_a_failed_run_leftovers_succeeds(run):
    def broken(root, out_dir, run=None):
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "graph.json").write_text("{}", encoding="utf-8")
        return out_dir / "graph.json"

    assert cli(args_for(run), build=broken) == 2
    assert cli(args_for(run)) == 0
    assert resolution(run)["journeys"][0]["node_id"] is not None


def test_a_rerun_in_one_run_is_byte_identical(run):
    assert cli(args_for(run)) == 0
    assert cli(["link", "--run", run.run_id]) == 0
    names = ("exposure.resolution.json",)
    graph = run.directory / "graphify-out" / "graph.json"
    first = {n: runfiles.sealed_path(run, n).read_bytes() for n in names} | {"graph": graph.read_bytes()}
    exposure_first = runfiles.sealed_path(run, "exposure.json").read_bytes()
    assert cli(["link", "--run", run.run_id]) == 0
    assert runfiles.sealed_path(run, "exposure.json").read_bytes() == exposure_first
    # exposure.json was derived from the resolution, so a resolve --force is refused until a new run
    assert cli(args_for(run, "--force")) == 2
    assert {n: runfiles.sealed_path(run, n).read_bytes() for n in names} | {"graph": graph.read_bytes()} == first


def test_resolve_force_twice_is_byte_identical(run):
    assert cli(args_for(run)) == 0
    names = ("exposure.resolution.json",)
    first = {n: runfiles.sealed_path(run, n).read_bytes() for n in names}
    graph = run.directory / "graphify-out" / "graph.json"
    first_graph = graph.read_bytes()
    assert cli(args_for(run, "--force")) == 0
    assert cli(args_for(run, "--force")) == 0
    assert {n: runfiles.sealed_path(run, n).read_bytes() for n in names} == first
    assert graph.read_bytes() == first_graph


def test_failed_force_rerun_after_the_build_leaves_no_stale_resolution(run):
    assert cli(args_for(run)) == 0
    path = runfiles.sealed_path(run, "exposure.resolution.json")
    assert path.exists()

    def broken(root, out_dir, run=None):
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "graph.json").write_text("{}", encoding="utf-8")  # built, but not a graphify graph
        return out_dir / "graph.json"

    assert cli(args_for(run, "--force"), build=broken) == 2
    assert not path.exists()  # the old resolution must not sit beside the new graph.json
    assert cli(args_for(run)) == 0  # and the next plain run needs no --force


def test_a_refused_run_writes_nothing(repo, capsys):
    bare = make_run(repo, journeys=None)  # neither a sealed journeys.json nor docs/journeys.md
    before = listing(bare.directory.parent)
    assert cli(args_for(bare)) == 2
    assert listing(bare.directory.parent) == before


def test_a_synthesis_of_another_run_is_rejected(tmp_path, repo, capsys):
    """Regression for the removed scan-ref check: a synthesis for another commit copied into this run."""
    git_commit_all(git_init(repo))
    mine = make_run(repo)
    other_synthesis = fixture_synthesis() | {"ref": {"name": "main", "commit": "b" * 40}}
    theirs = make_run(repo, synthesis=other_synthesis)
    foreign(mine, theirs, "synthesis.json")
    before = listing(mine.directory)
    assert cli(args_for(mine)) == 2
    error = error_of(capsys)
    assert mine.run_id in error and theirs.run_id in error, error
    assert listing(mine.directory) == before


def test_a_synthesis_of_another_run_at_the_same_commit_is_rejected(repo, capsys):
    git_commit_all(git_init(repo))
    mine, theirs = make_run(repo), make_run(repo)
    assert mine.ref == theirs.ref
    foreign(mine, theirs, "synthesis.json")
    assert cli(args_for(mine)) == 2
    error = error_of(capsys)
    assert mine.run_id in error and theirs.run_id in error, error


def test_a_scan_of_another_run_under_this_runs_name_is_refused(repo, capsys):
    mine, theirs = make_run(repo), make_run(repo)
    foreign(mine, theirs, "depscan.json")
    assert cli(args_for(mine)) == 2
    error = error_of(capsys)
    assert mine.run_id in error and theirs.run_id in error, error
    assert not runfiles.sealed_path(mine, "exposure.resolution.json").exists()


def test_a_run_without_a_scan_is_refused(repo, capsys):
    bare = make_run(repo)
    runfiles.sealed_path(bare, "depscan.json").unlink()
    assert cli(args_for(bare)) == 2
    error = error_of(capsys)
    assert "depscan" in error and bare.run_id in error, error


def test_a_journeys_file_of_another_run_is_refused(repo, capsys):
    mine, theirs = make_run(repo), make_run(repo)
    foreign(mine, theirs, "journeys.json")
    assert cli(args_for(mine)) == 2
    error = error_of(capsys)
    assert mine.run_id in error and theirs.run_id in error, error


def test_the_same_commit_under_another_ref_name_joins_the_run(tmp_path):
    root = tmp_path / "gitrepo"
    root.mkdir()
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    git_commit_all(git_init(root))
    subprocess.run(["git", "-C", str(root), "branch", "-M", "main"], check=True)
    opened = runfiles.open_run(root, skill="discover:exposure", ref="main")
    joined = runfiles.join_run(root, "latest", ref="HEAD")
    assert joined.run_id == opened.run_id and joined.ref["commit"] == opened.ref["commit"]
    assert "_require_scan_ref" not in SCRIPT.read_text(encoding="utf-8")


def test_a_repository_changed_since_the_scan_is_refused(repo, run, capsys):
    (repo / "added.py").write_text("x = 1\n", encoding="utf-8")
    assert cli(args_for(run)) == 2
    assert "changed since" in error_of(capsys)
    assert not runfiles.sealed_path(run, "exposure.resolution.json").exists()


@pytest.mark.parametrize("text", ["{", "[]", "null", "[" * 100000 + "]" * 100000])
def test_unusable_scan_is_refused_and_never_read_as_the_working_tree(text, run, capsys):
    scan = plant(run, "depscan.json", text)
    assert cli(args_for(run)) == 2
    error = error_of(capsys)
    assert scan.name in error, error
    assert not runfiles.sealed_path(run, "exposure.resolution.json").exists()


def _lock(run):
    return runfiles.scratch(run, "exposure") / "resolve.lock"


def _hold(path):
    """A descriptor holding the flock the way a running resolve does."""
    descriptor = os.open(path, os.O_CREAT | os.O_WRONLY, 0o600)
    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return descriptor


def _can_lock(path) -> bool:
    descriptor = os.open(path, os.O_WRONLY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(descriptor)
    return True


def test_a_second_resolve_in_a_run_is_refused_while_the_lock_is_held(run, capsys):
    lock = _lock(run)
    held = _hold(lock)
    built = []

    def build(root, out_dir, run=None):
        built.append(out_dir)
        raise AssertionError("no graph may be built")

    try:
        assert cli(args_for(run), build=build) == 2
        message = error_of(capsys)
        assert run.run_id in message and "another resolve is running" in message
        assert not built and lock.exists()  # the refused call leaves the other resolve's lock alone
        assert not _can_lock(lock)  # and still held
        assert not runfiles.sealed_path(run, "exposure.resolution.json").exists()
    finally:
        os.close(held)


def test_a_lock_file_nobody_holds_does_not_refuse_a_resolve(run):
    _lock(run).write_text("", encoding="utf-8")  # the file a finished or killed resolve leaves
    assert cli(args_for(run)) == 0


def test_the_lock_is_released_after_a_successful_resolve(run):
    assert cli(args_for(run)) == 0
    assert _lock(run).exists() and _can_lock(_lock(run))  # the file stays; the lock does not


def test_the_lock_is_released_after_a_resolve_that_fails_in_the_graph_build(run):
    def build(root, out_dir, run=None):
        raise RuntimeError("boom")

    assert cli(args_for(run), build=build) == 2
    assert _can_lock(_lock(run))
    assert cli(args_for(run)) == 0  # the run is usable again: the lock never outlives a failure


HOLDER = """
import fcntl, os, sys, time
descriptor = os.open(sys.argv[1], os.O_CREAT | os.O_WRONLY, 0o600)
fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
print("held", flush=True)
time.sleep(600)
"""


def test_a_resolve_killed_while_holding_the_lock_leaves_the_run_usable(run, capsys):
    holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(_lock(run))], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"  # the child holds the lock now
        assert cli(args_for(run)) == 2  # refused while it lives
        assert "another resolve is running" in error_of(capsys)
        holder.send_signal(signal.SIGKILL)
        holder.wait(timeout=30)
    finally:
        if holder.poll() is None:
            holder.kill()
            holder.wait()
        holder.stdout.close()
    assert _lock(run).exists()  # SIGKILL ran no cleanup
    assert cli(args_for(run)) == 0  # and the next resolve succeeds


def test_the_lock_file_has_mode_0600_and_is_held_during_the_build(run):
    seen = {}

    def build(root, out_dir, run=None):
        seen["mode"] = _lock(opened).stat().st_mode & 0o777
        seen["held"] = not _can_lock(_lock(opened))
        return fake_build(root, out_dir)

    opened = run
    assert cli(args_for(run), build=build) == 0
    assert seen == {"mode": 0o600, "held": True}


def test_an_existing_resolution_is_refused_before_the_lock_is_taken(run, capsys):
    assert cli(args_for(run)) == 0
    _lock(run).unlink()
    assert cli(args_for(run)) == 2
    assert "--force" in error_of(capsys)
    assert not _lock(run).exists()  # the cheap pre-check refused first: no lock file was created


def test_a_resolve_started_during_another_resolves_build_is_refused(run, capsys):
    inner = {}

    def build(root, out_dir, run=None):
        inner["code"] = cli(args_for(opened))  # a second resolve in the same run while this one builds
        inner["error"] = error_of(capsys)
        return fake_build(root, out_dir)

    opened = run
    assert cli(args_for(run), build=build) == 0
    assert inner["code"] == 2 and "another resolve is running" in inner["error"]
