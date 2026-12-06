import copy
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from chaos_fixtures import EXAMPLES, PROFILE

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "test-integration" / "scripts" / "chaos_plan.py"
PLAN_EXAMPLE = REPO / "test-integration" / "references" / "contracts" / "examples" / "chaos-plan.example.json"
SVC = "service:postgres-primary"


def run(*args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True)


def assert_json_error(proc: subprocess.CompletedProcess) -> str:
    assert proc.returncode == 2, (proc.returncode, proc.stderr[-300:])
    assert proc.stdout == ""
    lines = proc.stderr.splitlines()
    assert len(lines) == 1, proc.stderr[-300:]
    assert "Traceback" not in proc.stderr
    body = json.loads(lines[0])
    assert list(body) == ["error"] and isinstance(body["error"], str)
    return body["error"]


def inputs(tmp_path: Path, *, target: str | None = None) -> dict[str, Path]:
    """The published examples copied into tmp_path (optionally retargeted), plus a profile file."""
    paths = {}
    for key, name in (
        ("synthesis", "synthesis.example.json"),
        ("resilience", "resilience.example.json"),
        ("exposure", "exposure.example.json"),
    ):
        doc = json.loads((EXAMPLES / name).read_text(encoding="utf-8"))
        if target is not None:
            doc["target"] = target
        if key == "resilience":
            digest = hashlib.sha256(paths["synthesis"].read_bytes()).hexdigest()
            doc["inputs"]["synthesis_sha256"] = digest
        paths[key] = tmp_path / f"{key}.json"
        paths[key].write_text(json.dumps(doc), encoding="utf-8")
    paths["profile"] = tmp_path / "profile.json"
    paths["profile"].write_text(json.dumps(PROFILE), encoding="utf-8")
    return paths


def _plan_from_before_the_change(tmp_path):
    plan = json.loads(PLAN_EXAMPLE.read_text(encoding="utf-8"))
    for scenario in plan["scenarios"]:
        del scenario["journey_baseline"], scenario["restore_state"]
        scenario["findings"] = [scenario.pop("finding")]
    old = tmp_path / "old.json"
    old.write_text(json.dumps(plan), encoding="utf-8")
    return old


def test_a_plan_from_before_the_contract_change_fails_check_by_name(tmp_path):
    proc = run("check", _plan_from_before_the_change(tmp_path))
    assert proc.returncode == 1
    for name in ("journey_baseline", "restore_state", "finding"):
        assert f"missing required property '{name}'" in proc.stdout, name


def generate(paths: dict, out: Path | None, *extra) -> subprocess.CompletedProcess:
    args = ["generate"]
    for key in ("resilience", "synthesis", "exposure", "profile"):
        if key in paths:
            args += [f"--{key}", paths[key]]
    if out is not None:
        args += ["--out", out]
    return run(*args, *extra)


def outdir(tmp_path: Path) -> Path:
    path = tmp_path / "out"
    path.mkdir(exist_ok=True)
    return path


def test_generate_writes_the_plan_and_prints_a_summary(tmp_path):
    paths = inputs(tmp_path)
    out = outdir(tmp_path) / "plan.json"
    proc = generate(paths, out)
    assert proc.returncode == 0, proc.stderr
    assert proc.stderr == ""
    assert json.loads(proc.stdout) == {
        "plan": str(out.resolve()),
        "scenarios": 8,
        "by_status": {"gap": 3, "partial": 3, "not_assessable": 0, "covered": 2},
        "journey_ordering": True,
        "skipped_proposed": ["service:postgres-primary/replica_lag"],
        "unresolved_targets": 4,
        "no_injection_method": 0,
    }
    assert len(proc.stdout.splitlines()) == 1
    plan = json.loads(out.read_text(encoding="utf-8"))
    assert plan["target"] == "/abs/path/to/repo"
    assert out.read_text(encoding="utf-8").endswith("}\n")


def test_summary_without_exposure_or_profile(tmp_path):
    paths = inputs(tmp_path)
    del paths["exposure"], paths["profile"]
    proc = generate(paths, outdir(tmp_path) / "plan.json")
    assert proc.returncode == 0, proc.stderr
    summary = json.loads(proc.stdout)
    assert summary["journey_ordering"] is False
    plan = json.loads((outdir(tmp_path) / "plan.json").read_text(encoding="utf-8"))
    assert plan["environment_profile"] == {
        "supplied": False,
        "name": None,
        "cloud": None,
        "addressing": [],
        "do_not_touch": [],
    }


def test_default_out_is_beside_the_resilience_file(tmp_path):
    paths = inputs(tmp_path)
    proc = generate(paths, None)
    assert proc.returncode == 0, proc.stderr
    expected = tmp_path.resolve() / "chaos-plan.json"
    assert json.loads(proc.stdout)["plan"] == str(expected)
    assert expected.is_file()


def test_generate_twice_is_byte_identical(tmp_path):
    paths = inputs(tmp_path)
    a, b = outdir(tmp_path) / "a.json", outdir(tmp_path) / "b.json"
    assert generate(paths, a).returncode == 0
    assert generate(paths, b).returncode == 0
    assert a.read_bytes() == b.read_bytes()


def test_existing_plan_is_refused_without_force_and_results_survive(tmp_path):
    paths = inputs(tmp_path)
    out = outdir(tmp_path) / "plan.json"
    assert generate(paths, out).returncode == 0
    plan = json.loads(out.read_text(encoding="utf-8"))
    plan["scenarios"][0]["result"] = {
        "outcome": "fail",
        "observed_signals": [{"signal": 0, "observed": False, "note": "agent note"}],
    }
    out.write_text(json.dumps(plan, indent=2), encoding="utf-8")
    before = out.read_bytes()
    message = assert_json_error(generate(paths, out))
    assert "--force" in message
    assert out.read_bytes() == before
    assert not list(out.parent.glob(".*.tmp"))


def test_force_replaces(tmp_path):
    paths = inputs(tmp_path)
    out = outdir(tmp_path) / "plan.json"
    assert generate(paths, out).returncode == 0
    first = out.read_bytes()
    out.write_text("stale", encoding="utf-8")
    proc = generate(paths, out, "--force")
    assert proc.returncode == 0, proc.stderr
    assert out.read_bytes() == first
    assert not list(out.parent.glob(".*.tmp"))


def test_out_inside_target_is_refused(tmp_path):
    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    paths = inputs(tmp_path, target=str(repo))
    out = repo / "docs" / "plan.json"
    message = assert_json_error(generate(paths, out))
    assert "inside the target" in message
    assert list(repo.rglob("*")) == [repo / "docs"]


def test_out_inside_target_through_a_symlink_is_refused(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    link = tmp_path / "link"
    link.symlink_to(repo, target_is_directory=True)
    paths = inputs(tmp_path, target=str(repo))
    assert_json_error(generate(paths, link / "plan.json"))
    assert list(repo.iterdir()) == []


def test_out_must_not_overwrite_an_input(tmp_path):
    paths = inputs(tmp_path)
    before = paths["resilience"].read_bytes()
    message = assert_json_error(generate(paths, paths["resilience"], "--force"))
    assert message.startswith(f"{paths['resilience'].resolve()}: output would overwrite input")
    assert "NUL" not in message
    assert paths["resilience"].read_bytes() == before


def test_out_must_be_json_and_parent_must_exist(tmp_path):
    paths = inputs(tmp_path)
    bad = outdir(tmp_path) / "plan.txt"
    message = assert_json_error(generate(paths, bad))
    assert message.startswith(f"{bad}: output must end in .json") and "NUL" not in message
    missing = tmp_path / "missing" / "plan.json"
    message = assert_json_error(generate(paths, missing))
    assert message.startswith(f"{missing}: parent directory does not exist") and "NUL" not in message
    message = assert_json_error(generate(paths, outdir(tmp_path)))
    assert "NUL" not in message and "output must end in .json" in message
    assert not list(tmp_path.rglob("*.tmp"))


def test_mismatched_inputs_are_refused_and_nothing_is_written(tmp_path):
    paths = inputs(tmp_path)
    doc = json.loads(paths["synthesis"].read_text(encoding="utf-8"))
    doc["target"] = "/some/other/repo"
    paths["synthesis"].write_text(json.dumps(doc), encoding="utf-8")
    out = outdir(tmp_path) / "plan.json"
    message = assert_json_error(generate(paths, out))
    assert "target differs" in message
    assert list(outdir(tmp_path).iterdir()) == []


def test_accept_proposed_forms(tmp_path):
    paths = inputs(tmp_path)
    resilience = json.loads(paths["resilience"].read_text(encoding="utf-8"))
    extra = copy.deepcopy(resilience["findings"][0])
    extra.update(failure_mode="clock_skew", id=f"{extra['dependency_id']}/clock_skew", proposed=True)
    extra["proposed_reason"] = "skew matters"
    extra["status"] = "gap"
    extra["handling"] = []
    resilience["findings"].append(extra)
    paths["resilience"].write_text(json.dumps(resilience), encoding="utf-8")

    def accepted(*flags) -> list[str]:
        out = outdir(tmp_path) / "plan.json"
        out.unlink(missing_ok=True)
        proc = generate(paths, out, *flags)
        assert proc.returncode == 0, proc.stderr
        assert json.loads(proc.stdout)["no_injection_method"] == len(
            [s for s in json.loads(out.read_text(encoding="utf-8"))["scenarios"] if s["proposed"]]
        )
        return json.loads(out.read_text(encoding="utf-8"))["inputs"]["accepted_proposed"]

    assert accepted() == []
    assert accepted("--accept-proposed", "replica_lag") == ["replica_lag"]
    assert accepted("--accept-proposed", "replica_lag,clock_skew") == ["clock_skew", "replica_lag"]
    assert accepted("--accept-proposed", "replica_lag", "--accept-proposed", "clock_skew") == [
        "clock_skew",
        "replica_lag",
    ]
    out = outdir(tmp_path) / "plan.json"
    out.unlink()
    for bad in ("nonexistent_mode", "unavailable", "", "replica_lag,", ",", " "):
        assert_json_error(generate(paths, out, "--accept-proposed", bad))
    assert not out.exists()


def test_wrong_exposure_document_is_named(tmp_path):
    paths = inputs(tmp_path)
    paths["exposure"] = EXAMPLES / "synthesis.example.json"
    out = outdir(tmp_path) / "plan.json"
    message = assert_json_error(generate(paths, out))
    assert "synthesis.exposure.json" in message
    assert not out.exists()


@pytest.mark.parametrize("argument", ["--resilience", "--synthesis", "--exposure", "--profile"])
@pytest.mark.parametrize(
    "content",
    [
        None,
        b"",
        b"{",
        b"\xff\xfe",
        b"[]",
        b"null",
        b'"x"',
        b"[" * 100000 + b"]" * 100000,
        b'{"findings": ' + b"9" * 5000 + b"}",
        b"{}",
    ],
    ids=["missing", "empty", "truncated", "non-utf8", "array", "null", "string", "deep", "huge-int", "empty-object"],
)
def test_hostile_input_is_one_json_error(tmp_path, argument, content):
    if argument == "--profile" and content == b"{}":
        pytest.skip("an empty profile is valid; see test_empty_profile_is_valid")
    paths = inputs(tmp_path)
    key = argument[2:]
    if content is None:
        paths[key] = tmp_path / "does-not-exist.json"
    else:
        paths[key].write_bytes(content)
    out = outdir(tmp_path) / "plan.json"
    assert_json_error(generate(paths, out))
    assert not out.exists()
    assert list(tmp_path.rglob("*.tmp")) == []


def test_a_directory_where_a_file_is_expected_is_one_json_error(tmp_path):
    paths = inputs(tmp_path)
    paths["profile"] = tmp_path
    assert_json_error(generate(paths, outdir(tmp_path) / "plan.json"))


def test_empty_profile_is_valid(tmp_path):
    paths = inputs(tmp_path)
    paths["profile"].write_text("{}", encoding="utf-8")
    out = outdir(tmp_path) / "plan.json"
    proc = generate(paths, out)
    assert proc.returncode == 0, proc.stderr
    profile = json.loads(out.read_text(encoding="utf-8"))["environment_profile"]
    assert profile == {"supplied": True, "name": None, "cloud": None, "addressing": [], "do_not_touch": []}


def test_profile_is_carried_as_given_and_never_guessed(tmp_path):
    paths = inputs(tmp_path)
    out = outdir(tmp_path) / "plan.json"
    assert generate(paths, out).returncode == 0
    profile = json.loads(out.read_text(encoding="utf-8"))["environment_profile"]
    assert profile == {"supplied": True, **PROFILE}
    del paths["profile"]
    out2 = outdir(tmp_path) / "plan2.json"
    assert generate(paths, out2).returncode == 0
    assert json.loads(out2.read_text(encoding="utf-8"))["environment_profile"]["supplied"] is False


def test_profile_with_unknown_keys_is_refused(tmp_path):
    paths = inputs(tmp_path)
    paths["profile"].write_text(json.dumps({"password": "hunter2"}), encoding="utf-8")
    message = assert_json_error(generate(paths, outdir(tmp_path) / "plan.json"))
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
    paths = inputs(tmp_path)
    doc = json.loads(paths["resilience"].read_text(encoding="utf-8"))
    mutate(doc)
    index = 1 if mutate is _bad_convention_evidence else 0
    finding_id = doc["findings"][index]["id"]
    paths["resilience"].write_text(json.dumps(doc), encoding="utf-8")
    out = outdir(tmp_path) / "plan.json"
    message = assert_json_error(generate(paths, out))
    assert message.startswith("resilience: ")
    assert finding_id in message
    assert "internal error" not in message
    assert not out.exists()


def test_usage_errors_are_json(tmp_path):
    assert "usage" in assert_json_error(run())
    assert_json_error(run("generate", "--unknown-flag"))
    assert_json_error(run("frobnicate"))
    assert_json_error(run("generate"))
    assert_json_error(run("check"))
    assert_json_error(run("check", "a.json", "b.json"))


def test_check_exit_codes(tmp_path):
    good = run("check", PLAN_EXAMPLE)
    assert (good.returncode, good.stdout, good.stderr) == (0, "", "")
    plan = json.loads(PLAN_EXAMPLE.read_text(encoding="utf-8"))
    plan["scenarios"][0]["pass_criterion"]["basis"] = "target"  # a gap scenario with a target basis
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(plan), encoding="utf-8")
    proc = run("check", bad)
    assert proc.returncode == 1
    assert proc.stderr == ""
    assert ": basis: " in proc.stdout
    assert all(line for line in proc.stdout.splitlines())
    assert_json_error(run("check", tmp_path / "missing.json"))
    notjson = tmp_path / "x.json"
    notjson.write_text("[1]", encoding="utf-8")
    assert_json_error(run("check", notjson))
    notjson.write_bytes(b"[" * 100000)
    assert_json_error(run("check", notjson))


def test_check_lists_every_violation_one_per_line(tmp_path):
    plan = json.loads(PLAN_EXAMPLE.read_text(encoding="utf-8"))
    plan["target"] = "repo"
    plan["contract_version"] = "9.9.9"
    plan["run_protocol"][0]["instruction"] = "x"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(plan), encoding="utf-8")
    proc = run("check", bad)
    assert proc.returncode == 1
    rules = [line.split(": ")[1] for line in proc.stdout.splitlines()]
    assert {"target", "version", "protocol"} <= set(rules)


def test_check_validates_a_generated_plan_after_a_hand_edit(tmp_path):
    paths = inputs(tmp_path)
    out = outdir(tmp_path) / "plan.json"
    assert generate(paths, out).returncode == 0
    assert run("check", out).returncode == 0
    plan = json.loads(out.read_text(encoding="utf-8"))
    plan["scenarios"][0]["result"] = {"outcome": "pass", "observed_signals": []}
    out.write_text(json.dumps(plan), encoding="utf-8")
    proc = run("check", out)
    assert proc.returncode == 1 and ": result: " in proc.stdout


def test_no_temp_files_remain(tmp_path):
    paths = inputs(tmp_path)
    out = outdir(tmp_path) / "plan.json"
    assert generate(paths, out).returncode == 0
    assert generate(paths, out).returncode == 2
    assert generate(paths, out, "--force").returncode == 0
    assert [p.name for p in outdir(tmp_path).iterdir()] == ["plan.json"]


def test_a_stale_temp_file_from_a_killed_run_is_ignored(tmp_path):
    paths = inputs(tmp_path)
    out = outdir(tmp_path) / "plan.json"
    stale = outdir(tmp_path) / ".plan.json.deadbeef0000.tmp"
    stale.write_text("{partial", encoding="utf-8")
    assert generate(paths, out).returncode == 0
    assert stale.read_text(encoding="utf-8") == "{partial"
    assert run("check", out).returncode == 0


def test_inputs_are_never_modified(tmp_path):
    paths = inputs(tmp_path)
    before = {key: path.read_bytes() for key, path in paths.items()}
    assert generate(paths, outdir(tmp_path) / "plan.json").returncode == 0
    assert {key: path.read_bytes() for key, path in paths.items()} == before


def test_relative_input_paths_store_absolute_paths(tmp_path, monkeypatch):
    paths = inputs(tmp_path)
    proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "generate",
            "--resilience",
            "resilience.json",
            "--synthesis",
            "synthesis.json",
            "--out",
            "plan.json",
        ],
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["plan"] == str(tmp_path.resolve() / "plan.json")
    assert json.loads((tmp_path / "plan.json").read_text(encoding="utf-8"))["target"] == "/abs/path/to/repo"
    assert paths["resilience"].exists()


def test_example_is_the_generator_output(tmp_path):
    profile = tmp_path / "profile.json"
    profile.write_text(json.dumps(PROFILE), encoding="utf-8")
    out = outdir(tmp_path) / "plan.json"
    proc = run(
        "generate",
        "--resilience",
        EXAMPLES / "resilience.example.json",
        "--synthesis",
        EXAMPLES / "synthesis.example.json",
        "--exposure",
        EXAMPLES / "exposure.example.json",
        "--profile",
        profile,
        "--out",
        out,
    )
    assert proc.returncode == 0, proc.stderr
    # the generator writes no run_id yet (#156); the example carries the one example id on a line of its own
    example = re.sub(rb'  "run_id": "[^"]*",\n', b"", PLAN_EXAMPLE.read_bytes(), count=1)
    assert out.read_bytes() == example
    assert run("check", PLAN_EXAMPLE).returncode == 0


def test_a_finding_in_a_not_applicable_category_is_a_named_input_error(tmp_path):
    paths = inputs(tmp_path)
    doc = json.loads(paths["resilience"].read_text(encoding="utf-8"))
    doc["coverage"]["categories"]["service"] = {"status": "not-applicable", "confidence": None}
    paths["resilience"].write_text(json.dumps(doc), encoding="utf-8")
    out = outdir(tmp_path) / "plan.json"
    message = assert_json_error(generate(paths, out))
    assert "internal error" not in message
    assert "service:postgres-primary/" in message
    assert "'service'" in message and "'not-applicable'" in message
    assert not out.exists()


def test_a_non_normalized_target_is_an_input_error(tmp_path):
    paths = inputs(tmp_path, target="/a/../b")
    message = assert_json_error(generate(paths, outdir(tmp_path) / "plan.json"))
    assert "internal error" not in message and "normalized" in message


def test_the_script_is_executable():
    assert SCRIPT.stat().st_mode & 0o111 == 0o111


@pytest.mark.parametrize("value", ["", "   "])
def test_a_blank_dependency_name_is_a_named_input_error_not_an_internal_one(tmp_path, value):
    paths = inputs(tmp_path)
    doc = json.loads(paths["resilience"].read_text(encoding="utf-8"))
    doc["findings"][0]["dependency_name"] = value
    paths["resilience"].write_text(json.dumps(doc), encoding="utf-8")
    out = outdir(tmp_path) / "plan.json"
    message = assert_json_error(generate(paths, out))
    assert message.startswith("resilience: $.findings[0].dependency_name")
    assert "internal error" not in message and not out.exists()


def test_a_long_id_is_named_in_full_by_the_cli(tmp_path):
    paths = inputs(tmp_path)
    long_id = "service:postgres-primary-with-a-long-name/authentication_failed"
    doc = json.loads(paths["resilience"].read_text(encoding="utf-8"))
    doc["findings"][0].update(id=long_id, category="network")  # prefix is service: a generator input error
    paths["resilience"].write_text(json.dumps(doc), encoding="utf-8")
    message = assert_json_error(generate(paths, outdir(tmp_path) / "plan.json"))
    assert repr(long_id) in message and "..." not in message


def test_the_generators_own_check_failure_is_an_internal_error_that_writes_nothing(tmp_path, monkeypatch):
    # the self-check in chaos_plan._generate: a plan the checker rejects is never written
    sys.path.insert(0, str(SCRIPT.parent))
    import chaos_plan
    from chaoslib.cli import ChaosError

    monkeypatch.setattr(chaos_plan, "check_plan", lambda plan, table: ["$: made up: $.x: not valid"])
    paths = inputs(tmp_path)
    out = outdir(tmp_path) / "plan.json"
    with pytest.raises(ChaosError, match=r"internal error: the generated plan failed its own check: .*not valid"):
        chaos_plan.main(
            [
                "generate",
                "--resilience",
                str(paths["resilience"]),
                "--synthesis",
                str(paths["synthesis"]),
                "--out",
                str(out),
            ]
        )
    assert not out.exists()
    monkeypatch.undo()
    assert (
        chaos_plan.main(
            [
                "generate",
                "--resilience",
                str(paths["resilience"]),
                "--synthesis",
                str(paths["synthesis"]),
                "--out",
                str(out),
            ]
        )
        == 0
    )
    assert out.exists()


def test_a_synthesis_other_than_the_one_resilience_analyzed_is_refused(tmp_path):
    """#154: same target, both working-tree, but not the file resilience read."""
    paths = inputs(tmp_path)
    doc = json.loads(paths["synthesis"].read_text(encoding="utf-8"))
    doc["inventory"]["categories"]["service"]["dependencies"].pop()
    paths["synthesis"].write_text(json.dumps(doc), encoding="utf-8")
    message = assert_json_error(generate(paths, outdir(tmp_path) / "plan.json"))
    assert "synthesis differs" in message
    assert str(paths["resilience"]) in message and str(paths["synthesis"]) in message
    assert list(outdir(tmp_path).iterdir()) == []


def test_a_resilience_file_without_the_synthesis_digest_is_refused(tmp_path):
    paths = inputs(tmp_path)
    doc = json.loads(paths["resilience"].read_text(encoding="utf-8"))
    del doc["inputs"]["synthesis_sha256"]
    paths["resilience"].write_text(json.dumps(doc), encoding="utf-8")
    message = assert_json_error(generate(paths, outdir(tmp_path) / "plan.json"))
    assert "$.inputs.synthesis_sha256" in message and "re-run discover:resilience" in message
    assert list(outdir(tmp_path).iterdir()) == []


def test_a_byte_identical_copy_of_the_synthesis_is_accepted_and_a_reserialized_one_is_not(tmp_path):
    paths = inputs(tmp_path)
    copies = tmp_path / "elsewhere"
    copies.mkdir()
    copied = copies / "synthesis.json"
    shutil.copyfile(paths["synthesis"], copied)
    proc = generate(dict(paths, synthesis=copied), outdir(tmp_path) / "plan.json")
    assert proc.returncode == 0, proc.stderr[-300:]
    doc = json.loads(copied.read_text(encoding="utf-8"))
    copied.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    assert_json_error(generate(dict(paths, synthesis=copied), outdir(tmp_path) / "plan2.json"))
