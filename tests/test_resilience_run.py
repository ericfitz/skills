"""The resilience scripts work by run id (#156): the three CLIs, the pairing of their inputs, the run-only scan."""

import contextlib
import json
import re
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import callgraph
import resilience_fixtures as fixtures
import runfiles
from pipeline_fixtures import script
from depscanlib.report import build_scan
from depscanlib.run import prepare
from resilience_run import World, digest, world
from runfiles_fixtures import install, new_run, plant

REPO = Path(__file__).resolve().parents[1]
EXAMPLES = REPO / "discover" / "references" / "contracts" / "examples"
SCRIPTS = ("resilience_evidence.py", "resilience_check.py", "resilience_report.py")


def error_of(done):
    assert done.returncode == 2, (done.stdout, done.stderr)
    return json.loads(done.stderr)["error"]


@pytest.mark.parametrize("name", SCRIPTS)
@pytest.mark.parametrize(
    "extra",
    [
        ["some.json"],
        ["--synthesis", "s.json"],
        ["--depscan", "d.json"],
        ["--exposure", "e.json"],
        ["--out", "o.html"],
    ],
)
def test_the_three_scripts_take_only_the_run(tmp_path, name, extra):
    w = world(tmp_path)
    done = w.call(name, "--run", w.run_id, *extra)
    assert done.returncode == 2, done.stderr
    assert "error" in json.loads(done.stderr)
    assert not [p for p in w.run.directory.iterdir() if p.name.startswith("resilience.")]


@pytest.mark.parametrize("name", SCRIPTS)
def test_the_run_is_required(tmp_path, name):
    w = world(tmp_path)
    assert w.call(name).returncode == 2


def test_the_worklist_is_written_to_the_skills_scratch_and_its_path_printed(tmp_path):
    w = world(tmp_path)
    done = w.evidence()
    assert done.returncode == 0, done.stderr
    expected = runfiles.scratch(w.run, "resilience") / "worklist.json"
    assert done.stdout.strip() == str(expected)
    worklist = json.loads(expected.read_text(encoding="utf-8"))
    assert "scan_root" not in worklist
    assert {i["id"] for i in worklist["items"]}
    assert "synthesis_sha256" not in worklist["inputs"]
    again = w.evidence("--indent", "0")  # a second run in the run replaces the scratch file
    assert again.returncode == 0, again.stderr
    assert json.loads(expected.read_text(encoding="utf-8")) == worklist
    assert "\n  " not in expected.read_text(encoding="utf-8")
    assert not list(expected.parent.glob("*.tmp"))


def test_a_failed_evidence_run_leaves_no_stale_worklist(tmp_path):
    w = world(tmp_path)
    assert w.evidence().returncode == 0
    path = runfiles.scratch(w.run, "resilience") / "worklist.json"
    scan = json.loads(w.sealed("depscan.json").read_text(encoding="utf-8"))
    del scan["findings"]["alarm_defs"]
    w.replace("depscan.json", scan)
    assert "predates" in error_of(w.evidence())
    assert not path.exists()


def test_a_synthesis_of_another_run_is_rejected(tmp_path):
    """Regression: a second run of the same target and ref used to pair by target and ref and was accepted."""
    w = world(tmp_path / "a")
    other = new_run(w.root, skill="discover:resilience")
    install(other, "synthesis.json", fixtures.synthesis(w.root))
    w.plant(other, "synthesis.json")
    message = error_of(w.evidence())
    assert w.run_id in message and other.run_id in message
    w.claim(w.contract())
    message = error_of(w.check())
    assert w.run_id in message and other.run_id in message
    assert w.draft("resilience.json").is_file() and not w.sealed("resilience.json").exists()


def test_a_scan_of_another_run_is_rejected(tmp_path):
    w = world(tmp_path)
    other = new_run(w.root, skill="discover:resilience")
    install(other, "depscan.json", json.loads(w.sealed("depscan.json").read_text(encoding="utf-8")))
    w.plant(other, "depscan.json")
    message = error_of(w.evidence())
    assert w.run_id in message and other.run_id in message
    w.claim(w.contract())
    message = error_of(w.check())
    assert w.run_id in message and other.run_id in message


def test_the_scans_scan_root_is_the_runs_not_a_field_of_the_scan(tmp_path):
    """The checker counts lines under the run's scan root; a scan naming some other root changes nothing."""
    w = world(tmp_path)
    scan = json.loads(w.sealed("depscan.json").read_text(encoding="utf-8"))
    scan["scan_root"] = str(tmp_path / "elsewhere-root")
    w.replace("depscan.json", scan)
    w.claim(w.contract())
    done = w.check()
    assert done.returncode == 0, (done.stdout, done.stderr)


def test_check_seals_a_passing_contract_and_only_then(tmp_path):
    w = world(tmp_path)
    contract = w.contract()
    draft = w.claim(contract)
    done = w.check()
    assert (done.returncode, done.stderr) == (0, ""), done.stdout
    assert done.stdout.strip() == str(w.sealed("resilience.json"))
    assert not draft.exists()
    assert json.loads(w.sealed("resilience.json").read_text(encoding="utf-8"))["run_id"] == w.run_id
    again = w.check()  # a sealed contract is re-checked in place, nothing is printed
    assert (again.returncode, again.stdout) == (0, "")

    bad = world(tmp_path / "bad")
    broken = bad.contract()
    broken["findings"].pop(0)
    draft = bad.claim(broken)
    done = bad.check()
    assert done.returncode == 1, done.stderr
    assert re.search(r"completeness", done.stdout)
    assert draft.is_file() and not bad.sealed("resilience.json").exists()


def test_check_without_a_draft_or_sealed_contract_exits_2(tmp_path):
    w = world(tmp_path)
    message = error_of(w.check())
    assert w.run_id in message and "resilience.json" in message


def test_check_rejects_a_draft_of_another_run(tmp_path):
    w = world(tmp_path)
    other = new_run(w.root, skill="discover:resilience")
    path = runfiles.claim_draft(w.run, "resilience.json")
    path.write_text(json.dumps({**w.contract(), "run_id": other.run_id}), encoding="utf-8")
    message = error_of(w.check())
    assert w.run_id in message and other.run_id in message
    assert path.is_file()


def test_the_report_prints_the_run_id_and_no_file_digest(tmp_path):
    w = world(tmp_path)
    w.claim(w.contract())
    assert w.check().returncode == 0
    done = w.report()
    assert done.returncode == 0, done.stderr
    html = (w.run.directory / f"resilience.{w.run_id}.html").read_text(encoding="utf-8")
    assert w.run_id in html
    assert not re.search(r"SHA-256 <code>[0-9a-f]{64}", html)
    assert digest(w.sealed("resilience.json")) not in html
    assert "sha256-" in html  # the CSP sources remain
    assert f"Report saved: {w.run.directory}/resilience.{w.run_id}.html" in done.stdout
    assert w.report().returncode == 0  # a second report replaces the first


def test_the_report_refuses_a_contract_that_fails_the_checker_and_keeps_the_old_report(tmp_path):
    w = world(tmp_path)
    w.claim(w.contract())
    assert w.check().returncode == 0
    assert w.report().returncode == 0
    page = w.run.directory / f"resilience.{w.run_id}.html"
    before = page.read_bytes()
    sealed = w.sealed("resilience.json")
    broken = json.loads(sealed.read_text(encoding="utf-8"))
    covered = next(f for f in broken["findings"] if f["status"] == "covered")
    covered["status"] = "gap"
    plant(w.run, "resilience.json", json.dumps(broken))
    message = error_of(w.report())
    assert "fails resilience_check.py" in message
    assert page.read_bytes() == before


def test_the_report_needs_a_sealed_contract(tmp_path):
    w = world(tmp_path)
    w.claim(w.contract())
    message = error_of(w.report())
    assert "resilience_check.py" in message and w.run_id in message
    assert not (w.run.directory / f"resilience.{w.run_id}.html").exists()


def test_no_report_is_written_into_the_target(tmp_path):
    w = world(tmp_path)
    (w.root / "docs").mkdir()
    before = sorted(p.name for p in w.root.rglob("*"))
    w.claim(w.contract())
    assert w.check().returncode == 0
    assert w.report().returncode == 0
    assert not (w.root / "docs" / "resilience.html").exists()
    assert sorted(p.name for p in w.root.rglob("*")) == before
    assert not list(w.cwd.iterdir())


def test_the_scan_carries_no_path(tmp_path):
    w = world(tmp_path)
    fresh = script("discover", "depscan.py", w.root, cwd=w.cwd)
    assert fresh.returncode == 0, fresh.stderr
    assert "run_dir" not in json.loads(fresh.stdout) and "scan_root" not in json.loads(fresh.stdout)
    run_scan = new_run(w.root, skill="discover:resilience")
    done = script("discover", "depscan.py", "--run", run_scan.run_id, cwd=w.cwd)
    assert done.returncode == 0, done.stderr
    written = json.loads(Path(done.stdout.strip()).read_text(encoding="utf-8"))
    assert "run_dir" not in written and "scan_root" not in written
    assert written["run_id"] == run_scan.run_id


def test_a_ref_run_reads_its_snapshot_not_the_target(tmp_path):
    """The scan root is the run's (the commit's snapshot); the target's working tree is never consulted."""
    w = world(tmp_path)
    ref_run = new_run(w.root, skill="discover:resilience", ref="HEAD")
    assert ref_run.scan_root != w.root
    install(ref_run, "depscan.json", build_scan(prepare(ref_run).scan_root, target=ref_run.target, ref=ref_run.ref))
    install(ref_run, "synthesis.json", fixtures.synthesis(w.root))
    other = World(ref_run, w.root, w.cwd)
    contract = other.contract()
    contract["ref"] = ref_run.ref
    other.claim(contract)
    (w.root / "internal" / "db" / "pool.go").write_text("package db\n", encoding="utf-8")  # dirty the working tree
    done = other.check()
    assert (done.returncode, done.stderr) == (0, ""), done.stdout
    assert done.stdout.strip() == str(other.sealed("resilience.json"))


def test_a_draft_needs_the_error_paths_of_the_runs_graph_and_a_contract_sealed_before_it_does_not(tmp_path):
    w = world(tmp_path)
    w.claim(w.contract())
    assert w.check().returncode == 0
    assert callgraph.main(["--run", w.run_id]) == 0
    assert w.check().returncode == 0
    draft = runfiles.revise(w.run, "resilience.json")
    document = json.loads(draft.read_text(encoding="utf-8"))
    document["assumptions"].append({"claim": "c", "why_unconfirmed": "w"})
    draft.write_text(json.dumps(document), encoding="utf-8")
    done = w.check()
    assert done.returncode == 1 and "errors is required" in done.stdout, (done.stdout, done.stderr)
    listed = w.call("errorpaths.py", "--run", w.run_id)
    assert listed.returncode == 0, listed.stderr
    document["errors"] = json.loads(Path(listed.stdout.strip()).read_text(encoding="utf-8"))
    draft.write_text(json.dumps(document), encoding="utf-8")
    done = w.check()
    assert done.returncode == 0, (done.stdout, done.stderr)
    assert w.report().returncode == 0
    with contextlib.closing(sqlite3.connect(runfiles.database_path(w.run))) as db, db:
        db.execute("UPDATE definitions SET language = 'cobol'")
    assert "start a new run" in error_of(w.check())
    assert "start a new run" in error_of(w.report())


def test_a_scan_that_still_names_a_path_is_not_needed_by_any_script(tmp_path):
    scripts = REPO / "discover" / "scripts"
    for path in scripts.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert 'scan["scan_root"]' not in text and 'scan["run_dir"]' not in text, path


@pytest.mark.parametrize(
    "args",
    [
        ["discovery", "service.example.json"],
        ["personas", "--personas", "personas.example.json"],
        ["journeys", "--journeys", "journeys.example.json"],
        ["journeys", "journeys.example.json", "--personas", "personas.example.json"],
    ],
)
def test_validate_has_one_form(tmp_path, args):
    w = world(tmp_path)
    args = [str(EXAMPLES / a) if a.endswith(".example.json") else a for a in args]
    done = script("discover", "validate.py", *args, cwd=w.cwd)
    assert done.returncode == 2, (done.stdout, done.stderr)
    assert "error" in json.loads(done.stderr)
    assert "--run" in json.loads(done.stderr)["error"] or "unrecognized" in json.loads(done.stderr)["error"]


def test_validate_names_the_run_form_when_given_a_file(tmp_path):
    w = world(tmp_path)
    done = script("discover", "validate.py", "synthesis", str(EXAMPLES / "synthesis.example.json"), cwd=w.cwd)
    assert done.returncode == 2
    assert "--run" in json.loads(done.stderr)["error"]


@pytest.mark.parametrize("stem", sorted(p.name.removesuffix(".example.json") for p in EXAMPLES.glob("*.example.json")))
def test_every_example_still_validates_through_the_library(stem):
    import validate

    schema_name = "discovery" if stem in ("service", "package", "config", "security", "platform", "network") else stem
    schema_file = validate.CONTRACTS / f"{schema_name}.schema.json"
    assert schema_file.is_file(), f"{stem} has an example and no schema"
    document = json.loads((EXAMPLES / f"{stem}.example.json").read_text(encoding="utf-8"))
    schema = json.loads(schema_file.read_text(encoding="utf-8"))
    assert validate.validate(document, schema, base_dir=validate.CONTRACTS) == []


def test_no_digest_remains(tmp_path):
    """The SHA-256 pairing of the synthesis file (#154) is gone: schema, example, a fresh worklist and every plugin."""
    schema = (REPO / "discover" / "references" / "contracts" / "resilience.schema.json").read_text(encoding="utf-8")
    assert "synthesis_sha256" not in schema
    assert "synthesis_sha256" not in (EXAMPLES / "resilience.example.json").read_text(encoding="utf-8")
    assert "synthesis_sha256" not in json.dumps(world(tmp_path).worklist())
    offenders = []
    for plugin in ("discover", "test-integration", "report", "test-api-workflows"):
        for path in sorted((REPO / plugin).rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
                continue
            if "synthesis_sha256" in path.read_text(encoding="utf-8", errors="replace"):
                offenders.append(str(path.relative_to(REPO)))
    assert not offenders, offenders
