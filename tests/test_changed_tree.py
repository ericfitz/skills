"""A working-tree run is refused once the repository differs from what its scan read (#205)."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import runfiles
from depscanlib.report import build_scan
from depscanlib.run import prepare
from depscanlib.tree import refuse_changed_tree
from pipeline_fixtures import script
from repobuilder import git_commit_all, git_init
from resilience_run import world
from runfiles_fixtures import install, new_run

EXAMPLES = Path(__file__).resolve().parents[1] / "discover" / "references" / "contracts" / "examples"


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    (root / "b.py").write_text("y = 1\n", encoding="utf-8")
    (root / ".gitignore").write_text("ignored/\n", encoding="utf-8")
    return git_commit_all(git_init(root)).resolve()


def scanned(repo, ref=None):
    run = new_run(repo, ref=ref)
    root = prepare(run).scan_root
    install(run, "depscan.json", build_scan(root, target=run.target, ref=run.ref))
    return run


def write(path, text="z = 1\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


CHANGES = {
    "edited": lambda r: write(r / "a.py", "x = 2\n"),
    "added, untracked": lambda r: write(r / "c.py"),
    "deleted": lambda r: (r / "b.py").unlink(),
    "edited and committed": lambda r: (write(r / "a.py", "x = 2\n"), git_commit_all(r, "next")),
}


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
def test_a_changed_tree_is_refused(repo, change):
    run = scanned(repo)
    refuse_changed_tree(run)
    change(repo)
    with pytest.raises(runfiles.RunFilesError, match=f"{run.run_id}.*changed since.*start a new run"):
        refuse_changed_tree(run)


def test_committing_the_scanned_edits_changes_nothing(repo):
    write(repo / "a.py", "x = 2\n")
    run = scanned(repo)
    git_commit_all(repo, "same content")
    refuse_changed_tree(run)


def test_files_the_skills_write_and_ignored_files_do_not_count(repo):
    run = scanned(repo)
    for name in ("docs/dependencies.md", "docs/journeys.md", ".local/chaos/plan.json", "ignored/x.py"):
        write(repo / name)
    refuse_changed_tree(run)


@pytest.mark.parametrize("tracked", [True, False], ids=["submodule", "nested repository"])
def test_a_change_inside_a_nested_repository_is_refused(repo, tracked):
    write(repo / "nested" / "in.py")
    git_commit_all(git_init(repo / "nested"))
    if tracked:
        git_commit_all(repo, "a gitlink")
    run = scanned(repo)
    refuse_changed_tree(run)
    write(repo / "nested" / "in.py", "z = 2\n")
    with pytest.raises(runfiles.RunFilesError, match="changed since"):
        refuse_changed_tree(run)


def test_a_listing_git_could_not_make_is_not_called_a_change(repo, monkeypatch):
    write(repo / "ignored" / "x.py")
    run = scanned(repo)
    monkeypatch.setattr("repowalk._git_files", lambda root: None)
    with pytest.raises(runfiles.RunFilesError, match=r"git could not list.*run this again"):
        refuse_changed_tree(run)


def test_a_scan_without_a_digest_is_refused_as_an_old_one(repo):
    run = new_run(repo)
    install(run, "depscan.json", {"listing_method": "git"})
    with pytest.raises(runfiles.RunFilesError, match=r"older version.*start a new run"):
        refuse_changed_tree(run)


def test_a_forced_scan_of_changed_files_is_refused_once_a_draft_exists(repo):
    run = new_run(repo)
    force = ("depscan.py", "--run", run.run_id, "--force")
    assert script("discover", *force, cwd=repo).returncode == 0
    write(repo / "a.py", "x = 2\n")
    assert script("discover", *force, cwd=repo).returncode == 0
    runfiles.claim_draft(run, "service.json")
    assert script("discover", *force, cwd=repo).returncode == 0  # the same files
    write(repo / "a.py", "x = 3\n")
    done = script("discover", *force, cwd=repo)
    assert done.returncode == 2
    assert "service.json" in json.loads(done.stderr)["error"]


def test_a_ref_run_does_not_follow_the_working_tree(repo):
    run = scanned(repo, ref="HEAD")
    write(repo / "a.py", "x = 2\n")
    refuse_changed_tree(run)


def test_resilience_stops_but_a_sealed_contract_still_checks_and_renders(tmp_path):
    w = world(tmp_path)
    draft = w.claim(w.contract())
    write(w.root / "added.py")
    for done in (w.evidence(), w.check()):
        assert done.returncode == 2, (done.stdout, done.stderr)
        assert "changed since" in json.loads(done.stderr)["error"]
    assert draft.exists() and not w.sealed("resilience.json").exists()

    (w.root / "added.py").unlink()
    assert w.check().returncode == 0
    write(w.root / "added.py")
    assert w.check().returncode == 0
    assert w.report().returncode == 0


@pytest.mark.parametrize(("contract", "key"), [("discovery", "service.json"), ("synthesis", "synthesis.json")])
def test_validate_does_not_seal_what_derives_from_an_outdated_scan(repo, contract, key):
    run = scanned(repo)
    document = json.loads((EXAMPLES / f"{key.removesuffix('.json')}.example.json").read_text(encoding="utf-8"))
    draft = runfiles.claim_draft(run, key)
    draft.write_text(json.dumps({**document, "run_id": run.run_id}), encoding="utf-8")
    write(repo / "c.py")
    args = ("validate.py", contract, *([key] if contract == "discovery" else []), "--run", run.run_id)
    done = script("discover", *args, cwd=repo)
    assert done.returncode == 2, (done.stdout, done.stderr)
    assert "changed since" in json.loads(done.stderr)["error"]
    assert not runfiles.sealed_path(run, key).exists()

    (repo / "c.py").unlink()
    done = script("discover", *args, cwd=repo)
    assert done.returncode == 0, done.stderr
