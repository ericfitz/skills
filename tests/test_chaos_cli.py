import copy
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import chaos_run
import runfiles
from chaos_fixtures import EXAMPLES, PROFILE
from chaos_run import example, sibling, target_repo, world
from pipeline_fixtures import elsewhere, script

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "test-integration" / "scripts" / "chaos_plan.py"
PLAN_EXAMPLE = REPO / "test-integration" / "references" / "contracts" / "examples" / "chaos-plan.example.json"
SVC = "service:postgres-primary"
OTHER_ID = "20261206T141504Z-bbbbbb"


def assert_json_error(proc) -> str:
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-300:])
    assert proc.stdout == ""
    lines = proc.stderr.splitlines()
    assert len(lines) == 1, proc.stderr[-300:]
    assert "Traceback" not in proc.stderr
    body = json.loads(lines[0])
    assert list(body) == ["error"] and isinstance(body["error"], str)
    return body["error"]


def put_plan(root: Path, document: dict, run_id: str | None = None) -> Path:
    """Place ``document`` in the target's .local/chaos under the name of ``run_id`` (default: its own)."""
    path = runfiles.project_path(root, "chaos-plan.json", run_id or document["run_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def plan_example() -> dict:
    return json.loads(PLAN_EXAMPLE.read_text(encoding="utf-8"))


def checked(tmp_path, document: dict, *extra):
    """``chaos_plan.py check`` on a target whose .local/chaos holds ``document``."""
    root = target_repo(tmp_path)
    put_plan(root, document)
    return script("test-integration", "chaos_plan.py", "check", root, *extra, cwd=elsewhere(tmp_path))


def listing(path: Path) -> set[str]:
    return {str(p.relative_to(path)) for p in path.rglob("*") if ".git" not in p.relative_to(path).parts}


def prune(run: runfiles.Run) -> None:
    """Delete the run's directory as retention would."""
    for path in run.directory.rglob("*"):
        path.chmod(0o700)
    shutil.rmtree(run.directory)


def test_a_plan_from_before_the_contract_change_fails_check_by_name(tmp_path):
    plan = plan_example()
    for scenario in plan["scenarios"]:
        del scenario["journey_baseline"], scenario["restore_state"]
        scenario["findings"] = [scenario.pop("finding")]
    proc = checked(tmp_path, plan)
    assert proc.returncode == 1
    for name in ("journey_baseline", "restore_state", "finding"):
        assert f"missing required property '{name}'" in proc.stdout, name


def test_generate_writes_the_plan_and_prints_a_summary(tmp_path):
    w = world(tmp_path)
    proc = w.generate()
    assert proc.returncode == 0, proc.stderr
    assert proc.stderr == ""
    assert json.loads(proc.stdout) == {
        "plan": str(w.plan),
        "scenarios": 8,
        "by_status": {"gap": 3, "partial": 3, "not_assessable": 0, "covered": 2},
        "journey_ordering": True,
        "skipped_proposed": ["service:postgres-primary/replica_lag"],
        "unresolved_targets": 4,
        "no_injection_method": 0,
    }
    assert len(proc.stdout.splitlines()) == 1
    plan = json.loads(w.plan.read_text(encoding="utf-8"))
    assert plan["target"] == "/abs/path/to/repo"
    assert plan["run_id"] == w.run_id
    assert w.plan.read_text(encoding="utf-8").endswith("}\n")


def test_summary_without_exposure_or_profile(tmp_path):
    w = world(tmp_path, exposure=False)
    proc = w.generate()
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["journey_ordering"] is False
    plan = json.loads(w.plan.read_text(encoding="utf-8"))
    assert plan["environment_profile"] == {
        "supplied": False,
        "name": None,
        "cloud": None,
        "addressing": [],
        "do_not_touch": [],
    }


def test_generate_without_a_target_uses_the_runs_own(tmp_path):
    w = world(tmp_path)
    proc = w.generate(with_target=False)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["plan"] == str(w.plan)


def test_a_target_other_than_the_runs_is_refused(tmp_path):
    w = world(tmp_path)
    other = elsewhere(tmp_path)
    proc = w.call("chaos_plan.py", "generate", other, "--run", w.run_id)
    message = assert_json_error(proc)
    assert w.run_id in message and str(w.root) in message
    assert not w.plan.exists()


@pytest.mark.parametrize(
    "flag", ["--resilience", "--synthesis", "--exposure", "--out", "--profile-file", "--ref", "--indent"]
)
def test_generate_takes_only_target_run_and_profile_name(tmp_path, flag):
    w = world(tmp_path)
    assert_json_error(w.generate(flag, "x.json"))
    assert not w.plan.exists()


@pytest.mark.parametrize("flag", ["--resilience", "--out", "--synthesis"])
def test_check_and_report_take_no_path_flags(tmp_path, flag):
    w = world(tmp_path)
    assert w.generate().returncode == 0
    assert_json_error(w.check(flag, "x.json"))
    assert_json_error(w.report(flag, "x.html"))


def test_generate_needs_a_run_and_check_takes_no_plan_path(tmp_path):
    w = world(tmp_path)
    assert_json_error(w.call("chaos_plan.py", "generate", w.root))
    assert w.generate().returncode == 0
    assert_json_error(w.call("chaos_plan.py", "check", w.plan))  # a file, not a target directory
    assert_json_error(w.call("chaos_report.py", w.plan))


@pytest.mark.parametrize("value", ["../x", "/abs/path", "", "latest", "20261206T141503Z-3FA9C1", "x\n"])
def test_a_run_value_that_is_a_path_in_disguise_is_refused(tmp_path, value):
    w = world(tmp_path)
    assert_json_error(w.call("chaos_plan.py", "generate", w.root, "--run", value))
    if value != "latest":
        assert_json_error(w.call("chaos_plan.py", "check", w.root, "--run", value))
        assert_json_error(w.call("chaos_report.py", w.root, "--run", value))


def test_a_resilience_of_another_run_is_rejected(tmp_path):
    """Regression for the digest: run B's resilience copied into run A used to generate a plan."""
    w = world(tmp_path)
    other = sibling(w)
    w.plant(other, "resilience.json")
    message = assert_json_error(w.generate())
    assert w.run_id in message and other.run_id in message
    assert not w.plan.exists()


def test_a_synthesis_of_another_run_is_rejected(tmp_path):
    w = world(tmp_path)
    other = sibling(w)
    w.plant(other, "synthesis.json")
    message = assert_json_error(w.generate())
    assert w.run_id in message and other.run_id in message
    assert not w.plan.exists()


def test_an_exposure_of_another_run_is_rejected(tmp_path):
    w = world(tmp_path)
    other = sibling(w)
    w.plant(other, "exposure.json")
    message = assert_json_error(w.generate())
    assert w.run_id in message and other.run_id in message
    assert not w.plan.exists()


def test_a_byte_identical_synthesis_from_another_run_is_rejected(tmp_path):
    """The digest rule accepted an identical copy; the run rule does not."""
    w = world(tmp_path)
    other = sibling(w)

    def without_id(path):
        return {k: v for k, v in json.loads(path.read_text(encoding="utf-8")).items() if k != "run_id"}

    w.plant(other, "synthesis.json")
    assert without_id(w.sealed("synthesis.json")) == without_id(runfiles.sealed_path(w.run, "synthesis.json"))
    assert json.loads(w.sealed("synthesis.json").read_text(encoding="utf-8"))["run_id"] == other.run_id
    message = assert_json_error(w.generate())
    assert w.run_id in message and other.run_id in message


def test_a_file_without_a_run_id_is_rejected(tmp_path):
    w = world(tmp_path)
    document = example("resilience.example.json")
    document.pop("run_id", None)
    w.replace_bytes("resilience.json", json.dumps(document).encode())
    message = assert_json_error(w.generate())
    assert "run_id" in message and w.run_id in message


def test_a_missing_input_is_named(tmp_path):
    w = world(tmp_path)
    w.sealed("resilience.json").unlink()
    message = assert_json_error(w.generate())
    assert "resilience" in message and w.run_id in message


def test_the_plan_is_written_under_dot_local_chaos(tmp_path):
    w = world(tmp_path)
    before = listing(w.root)
    proc = w.generate()
    assert proc.returncode == 0, proc.stderr
    added = listing(w.root) - before
    assert added == {".local", ".local/chaos", f".local/chaos/chaos-plan.{w.run_id}.json"}
    assert before <= listing(w.root)
    assert json.loads(w.plan.read_text(encoding="utf-8"))["run_id"] == w.run_id
    assert listing(w.cwd) == set()


def test_dot_local_not_ignored_is_said_not_fixed(tmp_path):
    w = world(tmp_path, ignore=False)
    assert not (w.root / ".gitignore").exists()
    proc = w.generate()
    assert proc.returncode == 0, proc.stderr
    assert ".local" in proc.stderr and "not ignored" in proc.stderr
    assert json.loads(proc.stdout)["plan"] == str(w.plan)
    assert not (w.root / ".gitignore").exists()
    ignored = world(tmp_path / "second")
    assert ignored.generate().stderr == ""


def test_check_and_report_work_after_the_run_is_pruned(tmp_path):
    w = world(tmp_path)
    assert w.generate().returncode == 0
    prune(w.run)
    assert not w.run.directory.exists()
    assert w.check().returncode == 0
    assert w.check("--run", w.run_id).returncode == 0
    done = w.report()
    assert done.returncode == 0, done.stderr
    assert (w.chaos_dir / f"chaos-plan.{w.run_id}.html").is_file()


def test_latest_is_the_newest_plan(tmp_path):
    root = target_repo(tmp_path)
    ids = ["20261206T141503Z-aaaaaa", OTHER_ID, "20261206T141505Z-cccccc"]
    good, bad = plan_example(), plan_example()
    bad["target"] = "repo"
    for index, run_id in enumerate(ids):
        put_plan(root, {**(good if index == 2 else bad), "run_id": run_id})
    cwd = elsewhere(tmp_path)
    assert script("test-integration", "chaos_plan.py", "check", root, cwd=cwd).returncode == 0
    assert script("test-integration", "chaos_plan.py", "check", root, "--run", ids[0], cwd=cwd).returncode == 1
    put_plan(root, {**bad, "run_id": "20261206T141506Z-dddddd"})
    assert script("test-integration", "chaos_plan.py", "check", root, cwd=cwd).returncode == 1


def test_a_plan_named_for_one_run_and_carrying_another_is_refused(tmp_path):
    root = target_repo(tmp_path)
    put_plan(root, plan_example(), run_id=OTHER_ID)
    proc = script("test-integration", "chaos_plan.py", "check", root, "--run", OTHER_ID, cwd=elsewhere(tmp_path))
    message = assert_json_error(proc)
    assert OTHER_ID in message and runfiles.EXAMPLE_RUN_ID in message


def test_the_executor_edits_survive_a_report_refresh(tmp_path):
    w = world(tmp_path)
    assert w.generate().returncode == 0
    assert w.report().returncode == 0
    plan = json.loads(w.plan.read_text(encoding="utf-8"))
    scenario = next(s for s in plan["scenarios"] if s["id"] == "service:postgres-primary/high_latency")
    scenario["restore_state"] = {"method": scenario["injection_methods"][0]["class"], "return_to_baseline": "pool 10"}
    scenario["result"] = {
        "outcome": "pass",
        "observed_signals": [
            {"signal": i, "observed": True, "note": "executor-saw-it"} for i in range(len(scenario["expected_signals"]))
        ],
    }
    w.plan.write_text(json.dumps(plan, indent=2), encoding="utf-8")
    edited = w.plan.read_bytes()
    assert w.check().returncode == 0
    assert w.report().returncode == 2  # an existing report needs --force
    done = w.report("--force")
    assert done.returncode == 0, done.stderr
    assert "executor-saw-it" in (w.chaos_dir / f"chaos-plan.{w.run_id}.html").read_text(encoding="utf-8")
    assert w.plan.read_bytes() == edited


@pytest.mark.parametrize("name", ["../x", "/abs.json", "x/y", "X", "", "a.json", "a b", "-x", "x\n"])
def test_a_profile_name_is_never_a_path(tmp_path, name):
    w = world(tmp_path)
    w.write_profile("staging")
    message = assert_json_error(w.generate("--profile", name))
    assert "profile name" in message or name.startswith("-")
    assert not w.plan.exists() and not w.sealed("profile.json").exists()


def test_a_named_profile_becomes_the_runs_profile(tmp_path):
    w = world(tmp_path)
    w.write_profile("staging")
    proc = w.generate("--profile", "staging")
    assert proc.returncode == 0, proc.stderr
    sealed = json.loads(w.sealed("profile.json").read_text(encoding="utf-8"))
    assert w.sealed("profile.json").name == f"profile.{w.run_id}.json"
    assert sealed == {**PROFILE, "run_id": w.run_id}
    assert json.loads(w.plan.read_text(encoding="utf-8"))["environment_profile"] == {"supplied": True, **PROFILE}
    again = w.generate("--profile", "staging", "--force")  # the run holds a profile now
    message = assert_json_error(again)
    assert "profile.json" in message and "--profile" in message


def test_the_profile_the_agent_merged_is_used(tmp_path):
    w = world(tmp_path)
    w.install("profile.json", {**PROFILE, "name": "merged"})
    proc = w.generate()
    assert proc.returncode == 0, proc.stderr
    assert json.loads(w.plan.read_text(encoding="utf-8"))["environment_profile"]["name"] == "merged"
    w.write_profile("staging")
    assert_json_error(w.generate("--profile", "staging", "--force"))


def test_an_unknown_profile_is_named(tmp_path):
    w = world(tmp_path)
    message = assert_json_error(w.generate("--profile", "nowhere"))
    assert "profile" in message and "nowhere.json" in message
    assert not w.plan.exists() and not w.sealed("profile.json").exists()


def test_a_rerun_in_one_run_is_byte_identical_and_needs_force(tmp_path):
    w = world(tmp_path)
    assert w.generate().returncode == 0
    first = w.plan.read_bytes()
    assert "--force" in assert_json_error(w.generate())
    assert w.plan.read_bytes() == first
    proc = w.generate("--force")
    assert proc.returncode == 0, proc.stderr
    assert w.plan.read_bytes() == first


def test_existing_plan_is_refused_without_force_and_results_survive(tmp_path):
    w = world(tmp_path)
    assert w.generate().returncode == 0
    plan = json.loads(w.plan.read_text(encoding="utf-8"))
    plan["scenarios"][0]["result"] = {
        "outcome": "fail",
        "observed_signals": [{"signal": 0, "observed": False, "note": "agent note"}],
    }
    w.plan.write_text(json.dumps(plan, indent=2), encoding="utf-8")
    before = w.plan.read_bytes()
    assert "--force" in assert_json_error(w.generate())
    assert w.plan.read_bytes() == before
    assert not [p for p in w.chaos_dir.iterdir() if p.name.startswith(".")]


def test_force_replaces(tmp_path):
    w = world(tmp_path)
    assert w.generate().returncode == 0
    first = w.plan.read_bytes()
    w.plan.write_text("stale", encoding="utf-8")
    proc = w.generate("--force")
    assert proc.returncode == 0, proc.stderr
    assert w.plan.read_bytes() == first


def test_no_temp_files_remain(tmp_path):
    w = world(tmp_path)
    assert w.generate().returncode == 0
    assert w.generate().returncode == 2
    assert w.generate("--force").returncode == 0
    assert w.report().returncode == 0
    assert sorted(p.name for p in w.chaos_dir.iterdir()) == [
        f"chaos-plan.{w.run_id}.html",
        f"chaos-plan.{w.run_id}.json",
    ]


def test_a_stale_temp_file_from_a_killed_run_is_ignored(tmp_path):
    w = world(tmp_path)
    w.chaos_dir.mkdir(parents=True)
    stale = w.chaos_dir / ".tmp-dead.part"
    stale.write_text("{partial", encoding="utf-8")
    assert w.generate().returncode == 0
    assert stale.read_text(encoding="utf-8") == "{partial"
    assert w.check().returncode == 0


def test_inputs_are_never_modified(tmp_path):
    w = world(tmp_path)
    profile = w.write_profile("staging")
    keys = ("resilience.json", "synthesis.json", "exposure.json")
    before = {key: w.sealed(key).read_bytes() for key in keys} | {"profile": profile.read_bytes()}
    assert w.generate("--profile", "staging").returncode == 0
    assert {key: w.sealed(key).read_bytes() for key in keys} | {"profile": profile.read_bytes()} == before


def test_accept_proposed_forms(tmp_path):
    w = world(tmp_path)

    def add_clock_skew(doc):
        extra = copy.deepcopy(doc["findings"][0])
        extra.update(failure_mode="clock_skew", id=f"{extra['dependency_id']}/clock_skew", proposed=True)
        extra.update(proposed_reason="skew matters", status="gap", handling=[])
        doc["findings"].append(extra)

    w.edit("resilience.json", add_clock_skew)

    def accepted(*flags) -> list[str]:
        proc = w.generate("--force", *flags)
        assert proc.returncode == 0, proc.stderr
        plan = json.loads(w.plan.read_text(encoding="utf-8"))
        assert json.loads(proc.stdout)["no_injection_method"] == len([s for s in plan["scenarios"] if s["proposed"]])
        return plan["inputs"]["accepted_proposed"]

    assert accepted() == []
    assert accepted("--accept-proposed", "replica_lag") == ["replica_lag"]
    assert accepted("--accept-proposed", "replica_lag,clock_skew") == ["clock_skew", "replica_lag"]
    assert accepted("--accept-proposed", "replica_lag", "--accept-proposed", "clock_skew") == [
        "clock_skew",
        "replica_lag",
    ]
    w.plan.unlink()
    for bad in ("nonexistent_mode", "unavailable", "", "replica_lag,", ",", " "):
        assert_json_error(w.generate("--accept-proposed", bad))
    assert not w.plan.exists()


def test_wrong_exposure_document_is_named(tmp_path):
    w = world(tmp_path)
    w.install("exposure.json", example("synthesis.example.json"))
    message = assert_json_error(w.generate())
    assert "synthesis.exposure.json" in message
    assert not w.plan.exists()


HOSTILE = [
    (b"", "empty"),
    (b"{", "truncated"),
    (b"\xff\xfe", "non-utf8"),
    (b"[]", "array"),
    (b"null", "null"),
    (b'"x"', "string"),
    (b"[" * 100000 + b"]" * 100000, "deep"),
    (b'{"findings": ' + b"9" * 5000 + b"}", "huge-int"),
    (b"{}", "empty-object"),
]


@pytest.mark.parametrize("key", ["resilience.json", "synthesis.json", "exposure.json"])
@pytest.mark.parametrize(("content", "label"), HOSTILE, ids=[label for _, label in HOSTILE])
def test_hostile_input_is_one_json_error(tmp_path, key, content, label):
    w = world(tmp_path)
    w.replace_bytes(key, content)
    assert_json_error(w.generate())
    assert not w.plan.exists()
    assert not [p for p in w.chaos_dir.rglob("*") if p.is_file()]


@pytest.mark.parametrize(("content", "label"), [h for h in HOSTILE if h[1] != "empty-object"])
def test_a_hostile_profile_is_one_json_error(tmp_path, content, label):
    w = world(tmp_path)
    w.write_profile("bad").write_bytes(content)
    assert_json_error(w.generate("--profile", "bad"))
    assert not w.plan.exists() and not w.sealed("profile.json").exists()


def test_a_directory_where_a_profile_is_expected_is_one_json_error(tmp_path):
    w = world(tmp_path)
    (w.chaos_dir / "profiles" / "dir.json").mkdir(parents=True)
    assert_json_error(w.generate("--profile", "dir"))


def test_empty_profile_is_valid(tmp_path):
    w = world(tmp_path)
    w.write_profile("empty", {})
    proc = w.generate("--profile", "empty")
    assert proc.returncode == 0, proc.stderr
    profile = json.loads(w.plan.read_text(encoding="utf-8"))["environment_profile"]
    assert profile == {"supplied": True, "name": None, "cloud": None, "addressing": [], "do_not_touch": []}


def test_profile_is_carried_as_given_and_never_guessed(tmp_path):
    w = world(tmp_path)
    w.write_profile("staging")
    assert w.generate("--profile", "staging").returncode == 0
    assert json.loads(w.plan.read_text(encoding="utf-8"))["environment_profile"] == {"supplied": True, **PROFILE}
    second = world(tmp_path / "second")
    assert second.generate().returncode == 0
    assert json.loads(second.plan.read_text(encoding="utf-8"))["environment_profile"]["supplied"] is False


def test_profile_with_unknown_keys_is_refused(tmp_path):
    w = world(tmp_path)
    w.write_profile("bad", {"password": "hunter2"})
    message = assert_json_error(w.generate("--profile", "bad"))
    assert "hunter2" not in message


def _id_mismatch(doc):
    doc["findings"][0]["id"] = "x"


def _mode_with_slash(doc):
    doc["findings"][0]["failure_mode"] = "a/b"
    doc["findings"][0]["id"] = f"{doc['findings'][0]['dependency_id']}/a/b"


def _covered_without_handling(doc):
    doc["findings"][0]["handling"] = []


def _bad_handling_evidence(doc):
    doc["findings"][0]["handling"][0]["evidence"] = "pool.go"


def _bad_convention_evidence(doc):
    doc["findings"][1]["remediation"][0]["expected_signal"]["conventions"][0]["evidence"] = "pool.go"


@pytest.mark.parametrize(
    "mutate",
    [_id_mismatch, _mode_with_slash, _covered_without_handling, _bad_handling_evidence, _bad_convention_evidence],
)
def test_contract_violations_in_inputs_are_input_errors(tmp_path, mutate):
    w = world(tmp_path)
    w.edit("resilience.json", mutate)
    document = json.loads(w.sealed("resilience.json").read_text(encoding="utf-8"))
    finding_id = document["findings"][1 if mutate is _bad_convention_evidence else 0]["id"]
    message = assert_json_error(w.generate())
    assert message.startswith("resilience: ")
    assert finding_id in message
    assert "internal error" not in message
    assert not w.plan.exists()


def test_usage_errors_are_json(tmp_path):
    cwd = elsewhere(tmp_path)

    def bare(*args):
        return script("test-integration", "chaos_plan.py", *args, cwd=cwd)

    assert "usage" in assert_json_error(bare())
    assert_json_error(bare("generate", "--unknown-flag"))
    assert_json_error(bare("frobnicate"))
    assert_json_error(bare("generate"))
    assert_json_error(bare("check", "a", "b"))
    assert "no chaos-plan.json" in assert_json_error(bare("check"))


def test_check_exit_codes(tmp_path):
    good = checked(tmp_path / "good", plan_example())
    assert (good.returncode, good.stdout, good.stderr) == (0, "", "")
    plan = plan_example()
    plan["scenarios"][0]["pass_criterion"]["basis"] = "target"  # a gap scenario with a target basis
    proc = checked(tmp_path / "bad", plan)
    assert proc.returncode == 1
    assert proc.stderr == ""
    assert ": basis: " in proc.stdout
    assert all(line for line in proc.stdout.splitlines())
    root = target_repo(tmp_path / "other")
    cwd = elsewhere(tmp_path / "other")
    missing = script("test-integration", "chaos_plan.py", "check", root, "--run", OTHER_ID, cwd=cwd)
    assert OTHER_ID in assert_json_error(missing)
    path = runfiles.project_path(root, "chaos-plan.json", OTHER_ID)
    path.parent.mkdir(parents=True)
    for content in (b"[1]", b"[" * 100000):
        path.write_bytes(content)
        assert_json_error(script("test-integration", "chaos_plan.py", "check", root, "--run", OTHER_ID, cwd=cwd))


def test_check_lists_every_violation_one_per_line(tmp_path):
    plan = plan_example()
    plan["target"] = "repo"
    plan["contract_version"] = "9.9.9"
    plan["run_protocol"][0]["instruction"] = "x"
    proc = checked(tmp_path, plan)
    assert proc.returncode == 1
    rules = [line.split(": ")[1] for line in proc.stdout.splitlines()]
    assert {"target", "version", "protocol"} <= set(rules)


def test_check_validates_a_generated_plan_after_a_hand_edit(tmp_path):
    w = world(tmp_path)
    assert w.generate().returncode == 0
    assert w.check().returncode == 0
    plan = json.loads(w.plan.read_text(encoding="utf-8"))
    plan["scenarios"][0]["result"] = {"outcome": "pass", "observed_signals": []}
    w.plan.write_text(json.dumps(plan), encoding="utf-8")
    proc = w.check()
    assert proc.returncode == 1 and ": result: " in proc.stdout


def test_example_is_the_generator_output(tmp_path):
    w = world(tmp_path)
    w.write_profile("staging")
    proc = w.generate("--profile", "staging")
    assert proc.returncode == 0, proc.stderr
    generated = json.loads(w.plan.read_text(encoding="utf-8"))
    assert generated.pop("run_id") == w.run_id
    expected = plan_example()
    assert expected.pop("run_id") == runfiles.EXAMPLE_RUN_ID
    assert generated == expected
    assert checked(tmp_path / "example", plan_example()).returncode == 0


def test_a_finding_in_a_not_applicable_category_is_a_named_input_error(tmp_path):
    w = world(tmp_path)
    w.edit(
        "resilience.json",
        lambda doc: doc["coverage"]["categories"].update(service={"status": "not-applicable", "confidence": None}),
    )
    message = assert_json_error(w.generate())
    assert "internal error" not in message
    assert "service:postgres-primary/" in message
    assert "'service'" in message and "'not-applicable'" in message
    assert not w.plan.exists()


def test_a_non_normalized_target_is_an_input_error(tmp_path):
    w = world(tmp_path, target="/a/../b")
    message = assert_json_error(w.generate())
    assert "internal error" not in message and "normalized" in message


def test_the_script_is_executable():
    assert SCRIPT.stat().st_mode & 0o111 == 0o111
    assert (SCRIPT.parent / "chaos_report.py").stat().st_mode & 0o111 == 0o111


@pytest.mark.parametrize("value", ["", "   "])
def test_a_blank_dependency_name_is_a_named_input_error_not_an_internal_one(tmp_path, value):
    w = world(tmp_path)
    w.edit("resilience.json", lambda doc: doc["findings"][0].update(dependency_name=value))
    message = assert_json_error(w.generate())
    assert message.startswith("resilience: $.findings[0].dependency_name")
    assert "internal error" not in message and not w.plan.exists()


def test_a_long_id_is_named_in_full_by_the_cli(tmp_path):
    w = world(tmp_path)
    long_id = "service:postgres-primary-with-a-long-name/authentication_failed"
    w.edit("resilience.json", lambda doc: doc["findings"][0].update(id=long_id, category="network"))
    message = assert_json_error(w.generate())
    assert repr(long_id) in message and "..." not in message


def test_the_generators_own_check_failure_is_an_internal_error_that_writes_nothing(tmp_path, monkeypatch):
    # the self-check in chaos_plan._generate: a plan the checker rejects is never written
    sys.path.insert(0, str(SCRIPT.parent))
    import chaos_plan
    from chaoslib.cli import ChaosError

    w = world(tmp_path)
    argv = ["generate", str(w.root), "--run", w.run_id]
    with monkeypatch.context() as patched:
        patched.setattr(chaos_plan, "check_plan", lambda plan, table: ["$: made up: $.x: not valid"])
        with pytest.raises(ChaosError, match=r"internal error: the generated plan failed its own check: .*not valid"):
            chaos_plan.main(argv)
    assert not w.plan.exists()
    assert chaos_plan.main(argv) == 0
    assert w.plan.exists()


def _generate_with_failing_plan_write(w, monkeypatch, *extra) -> int:
    sys.path.insert(0, str(SCRIPT.parent))
    import chaos_plan
    from chaoslib.cli import run_guarded

    def refuse(*args, **kwargs):
        raise OSError("disk full")

    with monkeypatch.context() as patched:
        patched.setattr(runfiles, "write_project_json", refuse)
        return run_guarded(chaos_plan.main, ["generate", str(w.root), "--run", w.run_id, *extra])


def test_a_failed_plan_write_unseals_the_profile_this_invocation_sealed(tmp_path, monkeypatch, capsys):
    w = world(tmp_path)
    w.write_profile("staging")
    assert _generate_with_failing_plan_write(w, monkeypatch, "--profile", "staging") == 2
    assert "internal error: OSError" in capsys.readouterr().err
    assert not w.sealed("profile.json").exists() and not w.plan.exists()
    again = w.generate("--profile", "staging")  # nothing was left behind: the same command now succeeds
    assert again.returncode == 0, again.stderr
    assert w.sealed("profile.json").exists() and w.plan.exists()


def test_a_failed_plan_write_keeps_the_profile_when_a_plan_already_exists(tmp_path, monkeypatch, capsys):
    # an overlapping invocation wrote the plan from the profile this one sealed: the plan embeds it, so it stays
    sys.path.insert(0, str(SCRIPT.parent))
    import chaos_plan
    from chaoslib.cli import run_guarded

    w = world(tmp_path)
    w.write_profile("staging")

    def other_wrote_the_plan(*args, **kwargs):
        w.plan.parent.mkdir(parents=True, exist_ok=True)
        w.plan.write_text("{}\n", encoding="utf-8")
        raise OSError("exists")

    with monkeypatch.context() as patched:
        patched.setattr(runfiles, "write_project_json", other_wrote_the_plan)
        argv = ["generate", str(w.root), "--run", w.run_id, "--profile", "staging"]
        assert run_guarded(chaos_plan.main, argv) == 2
    assert w.sealed("profile.json").exists()


def test_a_failing_unseal_does_not_replace_the_plan_write_error(tmp_path, monkeypatch, capsys):
    sys.path.insert(0, str(SCRIPT.parent))
    import chaos_plan
    from chaoslib.cli import run_guarded

    w = world(tmp_path)
    w.write_profile("staging")
    real_unlink = Path.unlink

    def refuse_profile(self, *args, **kwargs):
        if self.name.startswith("profile."):
            raise PermissionError("read-only")
        return real_unlink(self, *args, **kwargs)

    def refuse(*args, **kwargs):
        raise OSError("disk full")

    with monkeypatch.context() as patched:
        patched.setattr(runfiles, "write_project_json", refuse)
        patched.setattr(Path, "unlink", refuse_profile)
        assert run_guarded(chaos_plan.main, ["generate", str(w.root), "--run", w.run_id, "--profile", "staging"]) == 2
    error = capsys.readouterr().err
    assert "disk full" in error and "read-only" not in error, error


def test_a_failed_plan_write_keeps_a_profile_sealed_before_this_invocation(tmp_path, monkeypatch):
    w = world(tmp_path)
    w.write_profile("staging")
    assert w.generate("--profile", "staging").returncode == 0
    sealed = w.sealed("profile.json").read_bytes()
    assert _generate_with_failing_plan_write(w, monkeypatch, "--force") == 2
    assert w.sealed("profile.json").read_bytes() == sealed


def test_a_named_profile_file_carrying_a_run_id_is_refused(tmp_path):
    w = world(tmp_path)
    w.write_profile("stamped", {**PROFILE, "run_id": w.run_id})
    message = assert_json_error(w.generate("--profile", "stamped"))
    assert "run_id" in message and "unknown key" in message
    assert not w.plan.exists() and not w.sealed("profile.json").exists()


def test_the_examples_directory_still_holds_the_inputs():
    assert {name for _, name in chaos_run.INPUTS} <= {p.name for p in EXAMPLES.iterdir()}
    assert re.fullmatch(runfiles.RUN_ID_PATTERN, runfiles.EXAMPLE_RUN_ID)


def test_a_named_profile_that_is_a_symlink_is_refused(tmp_path):
    w = world(tmp_path)
    real = w.write_profile("real")
    link = real.parent / "staging.json"
    link.symlink_to(real)
    message = assert_json_error(w.generate("--profile", "staging"))
    assert f"{link} is a symbolic link; the run reads only regular files: point it at the file itself" in message
    assert not w.plan.exists() and not w.sealed("profile.json").exists()
