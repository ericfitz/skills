"""The chaos-plan SKILL.md prose pinned to the code, its registration, docs, and the real CLI pipeline."""

import copy
import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "test-integration" / "scripts"))

from chaos_fixtures import EXAMPLES
from stderr_json import last_error
from chaoslib.check import check_plan
from chaoslib.generate import basis_for
from chaoslib.inputs import STATUSES, read_profile
from chaoslib.methods import load_methods
from chaoslib.protocol import RUN_PROTOCOL

REPO = Path(__file__).resolve().parents[1]
PLUGIN = REPO / "test-integration"
SKILL = PLUGIN / "skills" / "chaos-plan" / "SKILL.md"
PLAN_SCRIPT = PLUGIN / "scripts" / "chaos_plan.py"
REPORT_SCRIPT = PLUGIN / "scripts" / "chaos_report.py"
PLAN_EXAMPLE = PLUGIN / "references" / "contracts" / "examples" / "chaos-plan.example.json"
README = REPO / "README.md"
ARCHITECTURE = REPO / "docs" / "ARCHITECTURE.md"
VERIFY = REPO / "scripts" / "verify-marketplace.sh"
ROOT_REF = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}(/[A-Za-z0-9_./-]+)")
FLAG = re.compile(r"(?<![\w-])--[a-z][a-z-]*")
COMMAND = re.compile(
    r"^(?: {4,}|\t)(uv run --script \$\{CLAUDE_PLUGIN_ROOT\}/scripts/\S+ .*)$"
    r"|`(uv run --script \$\{CLAUDE_PLUGIN_ROOT\}/scripts/[^`]+)`",
    re.MULTILINE,
)


def raw() -> str:
    return SKILL.read_text(encoding="utf-8")


def text() -> str:
    return re.sub(r"\s+", " ", raw())


def squash(value: str) -> str:
    return re.sub(r"\s+", " ", value)


def commands() -> list[str]:
    return [a or b for a, b in COMMAND.findall(raw())]


def parser_flags(script: Path, subcommand: str | None = None) -> set[str]:
    """Every long option the real argparse parser of a script accepts, read from its --help output."""
    args = [sys.executable, str(script)] + ([subcommand] if subcommand else []) + ["--help"]
    out = subprocess.run(args, capture_output=True, text=True, check=True).stdout
    return set(FLAG.findall(out)) - {"--help"}


def section(name: str) -> str:
    """The body of one `## name` section of SKILL.md."""
    match = re.search(rf"^## {re.escape(name)}\n(.*?)(?=^## |\Z)", raw(), re.MULTILINE | re.DOTALL)
    assert match, f"no section {name!r}"
    return match.group(1)


def run(script: Path, *args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script), *map(str, args)], capture_output=True, text=True)


# --- prose ---------------------------------------------------------------------------------------------------------


def test_frontmatter_is_strict_yaml_and_named():
    match = re.match(r"---\n(.*?)\n---\n", raw(), re.DOTALL)
    assert match
    data = yaml.safe_load(match.group(1))
    assert data["name"] == "chaos-plan"
    assert isinstance(data["description"], str) and data["description"].strip()
    assert "version" not in data
    description = squash(data["description"]).lower()
    for phrase in ("read-only", "runs nothing", "chaos-plan contract", "html report"):
        assert phrase in description, phrase


def test_the_word_is_absent():
    assert re.search(r"sub-?agent", raw(), re.IGNORECASE) is None


def test_plugin_root_references_exist_and_stay_inside():
    refs = ROOT_REF.findall(raw())
    assert refs
    for ref in refs:
        assert ".." not in ref, ref
        assert (PLUGIN / ref.lstrip("/")).exists(), ref
    for needed in (
        "/references/contracts/chaos-plan.schema.json",
        "/references/contracts/examples/chaos-plan.example.json",
        "/references/injection-methods.json",
        "/scripts/chaos_plan.py",
        "/scripts/chaos_report.py",
    ):
        assert needed in refs, needed


PHRASES = (
    "One scenario per dependency and failure mode; its id is `<dependency-id>/<mode>`, and it carries the one finding "
    "it was generated from in `finding`, whose status is the scenario's status.",
    "`covered` scenarios have `basis: target`: the handling exists today, so every expected signal must be observed.",
    "`partial`, `gap` and `not_assessable` scenarios have `basis: current`: record what is observed; signals whose "
    "`source` is `remediation` are target state, and the scenario is run again after remediation.",
    "Scenarios are ordered by journey criticality, then by status (`gap` first, `covered` last), then by whether a "
    "`reachable` link exists at that criticality (proven first), then id. A journey with no link for a dependency, a "
    "`not_reached` link and an `unresolved` link all count as possibly exposed and never lower a scenario's "
    "criticality, but none counts as proven, so at equal criticality and status a scenario with a `reachable` link "
    "ranks before one with only possible links; a dependency outside the exposure analysis counts as possibly "
    "exposed to every journey and is never proven.",
    "A target has `file:line` evidence, or `unresolved: true` with a reason and null evidence; every unresolved "
    "target is named in `assumptions[]`.",
    "Each injection method has a `reversible` flag; `false` means the action cannot be undone and needs the user's "
    "explicit confirmation.",
    "`result.outcome` is `pass` when every expected signal was observed, `not_observed` when at least one was not "
    "seen, and `fail` when behavior contradicted an expected signal.",
    "by name",
    "never fill a field from the repository",
    "never write a secret value",
    "exits 2",
    "exits 1",
    "`check` exits 1 with one error per line on stdout; exit 0 means the plan is valid.",
    'prints one `{"error": ...}` JSON object on stderr and exits 2',
    "Only for mode names the user explicitly accepts",
    "Never accept one on the user's behalf",
    "A profile never replaces the user's explicit statement that this is a test environment",
    "take the `exposure.json` path it reports and pass that file as `--exposure`",
    "omit `--exposure` and say journey ordering is unavailable",
    "`coverage.categories[*].status`",
    "`by_status.not_assessable` count in the generator's summary line (step 5), not a field of the plan",
    "The result is filled in place in `chaos-plan.json`",
    "the report needs `--force` to be refreshed",
    "zero-based index into expected_signals",
    "`not_observed` needs at least one `observed: false`",
    "--force",
    "synthesis.exposure.json",
    "runfiles.py open [path] [--ref <branch>] --skill test-integration:chaos-plan",
    "executes nothing",
    "never as nothing to test",
)


@pytest.mark.parametrize("phrase", PHRASES)
def test_required_phrases(phrase):
    assert squash(phrase) in text()


def test_protocol_steps_in_the_skill_are_the_ones_in_the_plan():
    body = section("The run protocol")
    titles = re.findall(r"^\d\. \*\*(.+?)\*\*", body, re.MULTILINE)
    assert titles == [step["title"] for step in RUN_PROTOCOL]
    assert [int(n) for n in re.findall(r"^(\d)\. \*\*", body, re.MULTILINE)] == [s["step"] for s in RUN_PROTOCOL]
    bodies = re.split(r"^\d\. \*\*.+?\*\*", body, flags=re.M)[1:]
    step_text = {t: squash(b) for t, b in zip(titles, bodies, strict=True)}
    # step 1: nothing is started before an explicit test-environment statement and the identification was shown
    first = step_text["Identify the environment"].lower()
    for phrase in ("does not start any fault", "explicitly", "test environment", "account", "region", "cluster"):
        assert phrase in first, phrase
    assert "test environment" in RUN_PROTOCOL[0]["instruction"]
    # the code's protocol and the prose agree on the stop and confirm rules
    assert "stop and tell the user" in step_text["Restore and verify"].lower()
    assert "stop and tell the user" in RUN_PROTOCOL[4]["instruction"]
    last = step_text["Irreversible actions need confirmation"].lower()
    assert "drop" in last and "confirmation" in last and "`reversible` is false" in last
    assert "one scenario only" in step_text["One fault at a time"].lower()
    assert (
        "proposes a method" in step_text["One fault at a time"] and "propose a method" in RUN_PROTOCOL[2]["instruction"]
    )
    assert "restore_state" in step_text["Baseline"] and "restore_state" in RUN_PROTOCOL[1]["instruction"]
    assert "restore_state" in step_text["Restore and verify"] and "restore_state" in RUN_PROTOCOL[4]["instruction"]
    assert "baseline" in raw().lower()


def test_profile_keys_in_the_skill_match_the_reader():
    body = section("Procedure")
    step4 = re.search(r"^4\. .*?(?=^5\. )", body, re.MULTILINE | re.DOTALL)
    assert step4
    keys = re.findall(r"^\s+- `(\w+)` \(", step4.group(0), re.MULTILINE)
    assert keys == ["name", "cloud", "addressing", "do_not_touch"]
    profile = {
        "name": "staging-chaos",
        "cloud": "aws",
        "addressing": [{"name": "region", "value": "us-east-1"}],
        "do_not_touch": [{"resource": "billing database", "reason": None}],
    }
    assert set(profile) == set(keys)
    read = read_profile(profile)
    assert read["name"] == "staging-chaos" and read["do_not_touch"][0]["reason"] is None
    with pytest.raises(Exception, match="unknown key"):
        read_profile({**profile, "password_name": "x"})
    flat = squash(step4.group(0))
    assert '{"name": ..., "value": ...}' in flat and '{"resource": ..., "reason": ...}' in flat
    assert "`reason` may be null" in flat


def test_flags_in_the_skill_are_the_ones_the_parsers_accept():
    generate = parser_flags(PLAN_SCRIPT, "generate")
    report = parser_flags(REPORT_SCRIPT)
    assert {
        "--resilience",
        "--synthesis",
        "--exposure",
        "--profile",
        "--accept-proposed",
        "--out",
        "--force",
    } <= generate
    assert {"--out", "--force"} <= report
    usage = re.search(r"^## Usage\n(.*?)^## ", raw(), re.MULTILINE | re.DOTALL).group(1)
    skill_flags = set(FLAG.findall(usage))
    # --ref belongs to the skill (it is forwarded to the discover skills), every other flag is the generator's
    assert {"--ref", "--run"} <= skill_flags and not {"--ref", "--run"} & (generate | report)
    assert skill_flags - {"--ref", "--run", "--skill"} <= generate
    for command in commands():
        used = set(FLAG.findall(command)) - {"--script"}
        script = re.search(r"scripts/(\w+\.py)", command).group(1)
        allowed = report if script == "chaos_report.py" else generate if " generate " in command else set()
        assert used <= allowed, (command, used - allowed)
        assert not {"--ref", "--run", "--skill"} & set(FLAG.findall(command))
    every = set(FLAG.findall(raw())) - {"--script", "--ref", "--run", "--skill"}
    assert every <= generate | report | {"--synthesis"}, every - (generate | report)
    assert re.search(r"--accept-proposed <mode>\[,<mode>\.\.\.\]", raw())


def test_semantics_in_the_skill_match_the_generator():
    flat = text()
    assert "worst of its findings" not in flat and "`finding`, whose status is the scenario's status" in flat
    order = re.search(r"by status \(`(\w+)` first, `(\w+)` last\)", flat)
    assert order and order.groups() == (STATUSES[0], STATUSES[-1])
    stated = {}
    for names, basis in re.findall(r"((?:`\w+`(?:,| and)? ?)+) scenarios have `basis: (\w+)`", flat):
        for status in re.findall(r"`(\w+)`", names):
            stated[status] = basis
    assert stated == {status: basis_for(status) for status in STATUSES}
    assert basis_for("covered") == "target" and basis_for("gap") == "current"


RESTORE = {"method": "inject_error_response", "return_to_baseline": "remove the injected error response"}


def _two_signal_index(plan) -> int:
    """Index of the first scenario with exactly two expected signals (the example's order puts one-signal first)."""
    return next(i for i, sc in enumerate(plan["scenarios"]) if len(sc["expected_signals"]) == 2)


def test_outcome_sentence_agrees_with_the_checker():
    table = load_methods()
    plan = json.loads(PLAN_EXAMPLE.read_text(encoding="utf-8"))
    assert check_plan(plan, table) == []
    at = _two_signal_index(plan)

    def judged(outcome, observed):
        doc = copy.deepcopy(plan)
        doc["scenarios"][at]["restore_state"] = RESTORE
        doc["scenarios"][at]["result"] = {
            "outcome": outcome,
            "observed_signals": [{"signal": i, "observed": v, "note": None} for i, v in enumerate(observed)],
        }
        return check_plan(doc, table)

    assert judged("pass", [True, True]) == []
    assert any("every signal observed" in e for e in judged("pass", [True, False]))  # pass with an unseen signal
    assert judged("not_observed", [True, False]) == []
    assert any("observed false" in e for e in judged("not_observed", [True, True]))
    assert judged("fail", [True, False]) == []  # contradicted behavior is the executing agent's call
    assert "fail" in text() and "contradicted an expected signal" in text()


def test_exposure_statuses_never_read_as_safe():
    """A not_reached or unresolved link keeps the scenario at that journey's criticality (it is possibly exposed, never safe)."""
    from chaoslib.generate import build_plan
    from chaoslib.inputs import read_exposure, read_resilience, read_synthesis

    def doc(name):
        return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))

    exposure = doc("exposure.example.json")
    for link in exposure["links"]:
        if link["dependency_id"] == "service:postgres-primary" and link["journey_id"] == "J1":
            link["status"], link["review"], link["review_note"] = "not_reached", "corroborated", "no route"
            link["unresolved"] = None
    plan = build_plan(
        read_resilience(doc("resilience.example.json")),
        read_synthesis(doc("synthesis.example.json")),
        read_exposure(exposure),
        None,
        load_methods(),
        [],
    )
    by_id = {s["id"]: s for s in plan["scenarios"]}
    pg = by_id["service:postgres-primary/error_response"]
    j1 = next(j for j in pg["exposed_journeys"] if j["journey_id"] == "J1")
    assert j1["link_status"] == "not_reached"  # kept as possibly exposed
    assert pg["priority"]["criticality"] == "critical"  # corroborated review does not demote it
    outside = by_id["network:postgres-5432/unreachable"]
    assert outside["exposure_basis"] == "not_analyzed" and outside["priority"]["criticality"] == "critical"
    flat = text()
    for phrase in ("possibly exposed", "never safe", "corroborated", "uncorroborated"):
        assert phrase in flat, phrase


# --- the real commands ---------------------------------------------------------------------------------------------


def _expand(command: str, work: Path) -> list[str]:
    command = command.replace("[,<mode>...]", "").replace("<mode>", "replica_lag")
    for placeholder, value in (
        ("<resilience.json>", EXAMPLES / "resilience.example.json"),
        ("<synthesis.json>", EXAMPLES / "synthesis.example.json"),
        ("<exposure.json>", EXAMPLES / "exposure.example.json"),
        ("<profile_file>", work / "profile.json"),
        ("<plan_path>", work / "chaos-plan.json"),
        ("<plan_dir>", work),
        ("<work_dir>", work),
    ):
        command = command.replace(placeholder, str(value))
    command = command.replace("[", "").replace("]", "")
    command = command.replace("${CLAUDE_PLUGIN_ROOT}", str(PLUGIN))
    argv = shlex.split(command)
    assert argv[:3] == ["uv", "run", "--script"], argv
    return [sys.executable, *argv[3:]]


def _documented_profile(work: Path) -> None:
    (work / "profile.json").write_text(
        json.dumps(
            {
                "name": "staging-chaos",
                "cloud": "aws",
                "addressing": [{"name": "region", "value": "us-east-1"}],
                "do_not_touch": [{"resource": "billing database", "reason": None}],
            }
        ),
        encoding="utf-8",
    )


KINDS = [
    ("chaos_plan.py", " generate"),
    ("chaos_plan.py", " generate"),
    ("chaos_plan.py", " check"),
    ("chaos_report.py", None),
]


def test_commands_in_the_skill_parse_with_the_real_parsers(tmp_path):
    from chaos_plan import _parser as plan_parser
    from chaos_report import _parser as report_parser

    found = commands()
    assert [re.search(r"scripts/(\w+\.py)( generate| check)?", c).groups() for c in found] == KINDS
    for command in found:
        argv = _expand(command, tmp_path)[2:]
        if "chaos_report.py" in command:
            args = report_parser().parse_args(argv[0:])
            assert args.plan == str(tmp_path / "chaos-plan.json")
            assert args.out == str(tmp_path / "chaos-plan.html")
        else:
            args = plan_parser().parse_args(argv)
            if args.command == "generate":
                assert args.out == str(tmp_path / "chaos-plan.json") and args.profile and args.exposure
                assert (args.accept_proposed == ["replica_lag"]) == ("--accept-proposed" in command)
                assert args.force == ("--force" in command)
            else:
                assert args.plan == str(tmp_path / "chaos-plan.json")


def test_commands_in_the_skill_run_end_to_end(tmp_path):
    found = commands()
    assert [re.search(r"scripts/(\w+\.py)( generate| check)?", c).groups() for c in found] == KINDS
    assert "`<work_dir>` below is that `directory`" in text()
    for command in found:
        if "generate" in command:
            assert "--out <plan_path>" in command, command
        if "chaos_report" in command:
            assert "--out <plan_dir>/chaos-plan.html" in command, command
    # the proposed-modes command replaces the plan, so it carries --force; the first generate does not
    assert ["--force" in c for c in found[:2]] == [False, True]
    _documented_profile(tmp_path)
    for command in found:
        argv = _expand(command, tmp_path)
        proc = subprocess.run(argv, capture_output=True, text=True)
        assert proc.returncode == 0, (command, proc.stdout, proc.stderr)
    assert (tmp_path / "chaos-plan.json").is_file() and (tmp_path / "chaos-plan.html").is_file()
    plan = json.loads((tmp_path / "chaos-plan.json").read_text(encoding="utf-8"))
    assert any(s["proposed"] and s["no_injection_method"] for s in plan["scenarios"])  # the accepted mode
    refused = subprocess.run(_expand(found[0], tmp_path), capture_output=True, text=True)
    assert refused.returncode == 2 and "--force" in refused.stderr
    forced = subprocess.run(_expand(found[0] + " --force", tmp_path), capture_output=True, text=True)
    assert forced.returncode == 0, forced.stderr
    refused = subprocess.run(_expand(found[3], tmp_path), capture_output=True, text=True)
    assert refused.returncode == 2 and "--force" in refused.stderr
    forced = subprocess.run(_expand(found[3] + " --force", tmp_path), capture_output=True, text=True)
    assert forced.returncode == 0, forced.stderr


def test_documented_omission_variant_runs(tmp_path):
    """Step 5: without an exposure file and without a profile, drop those two optional arguments."""
    command = commands()[0]
    for optional in ("[--exposure <exposure.json>] ", "[--profile <profile_file>] "):
        assert optional in command
        command = command.replace(optional, "")
    proc = subprocess.run(_expand(command, tmp_path), capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    summary = json.loads(proc.stdout)
    assert summary["journey_ordering"] is False
    plan = json.loads((tmp_path / "chaos-plan.json").read_text(encoding="utf-8"))
    assert plan["environment_profile"]["supplied"] is False
    assert run(PLAN_SCRIPT, "check", tmp_path / "chaos-plan.json").returncode == 0
    assert run(REPORT_SCRIPT, tmp_path / "chaos-plan.json", "--out", tmp_path / "chaos-plan.html").returncode == 0


class TestPipeline:
    def _generate(self, work: Path, *extra):
        _documented_profile(work)
        return run(
            PLAN_SCRIPT,
            "generate",
            "--resilience",
            EXAMPLES / "resilience.example.json",
            "--synthesis",
            EXAMPLES / "synthesis.example.json",
            "--exposure",
            EXAMPLES / "exposure.example.json",
            "--profile",
            work / "profile.json",
            "--out",
            work / "chaos-plan.json",
            *extra,
        )

    def test_generate_check_report_and_a_hand_edit_caught(self, tmp_path):
        proc = self._generate(tmp_path)
        assert proc.returncode == 0, proc.stderr
        summary = json.loads(proc.stdout)
        assert summary["plan"] == str(tmp_path.resolve() / "chaos-plan.json")
        assert summary["journey_ordering"] is True and summary["scenarios"] == 8
        plan_path = tmp_path / "chaos-plan.json"
        assert run(PLAN_SCRIPT, "check", plan_path).returncode == 0
        report = run(REPORT_SCRIPT, plan_path, "--out", tmp_path / "chaos-plan.html")
        assert report.returncode == 0, report.stderr
        html = (tmp_path / "chaos-plan.html").read_text(encoding="utf-8")
        assert "service:postgres-primary/error_response" in html
        # a second generate never replaces a plan that may hold results
        refused = self._generate(tmp_path)
        assert refused.returncode == 2 and "--force" in last_error(refused.stderr, only=True)["error"]
        # a hand edit that breaks a rule is caught by check (exit 1, one error per line) and by the report
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        plan["scenarios"][_two_signal_index(plan)]["result"] = {
            "outcome": "pass",
            "observed_signals": [{"signal": 0, "observed": True, "note": None}],
        }
        plan_path.write_text(json.dumps(plan), encoding="utf-8")
        broken = run(PLAN_SCRIPT, "check", plan_path)
        assert broken.returncode == 1 and broken.stderr == ""
        assert broken.stdout.strip() and "pass needs exactly one entry per expected signal" in broken.stdout
        assert run(REPORT_SCRIPT, plan_path, "--out", tmp_path / "other.html").returncode == 2

    def test_accept_proposed_and_failures_are_one_json_error(self, tmp_path):
        bad = self._generate(tmp_path, "--accept-proposed", "not_a_mode")
        assert bad.returncode == 2 and bad.stdout == ""
        assert list(last_error(bad.stderr, only=True)) == ["error"]
        missing = run(PLAN_SCRIPT, "generate", "--resilience", tmp_path / "nope.json", "--synthesis", tmp_path / "x")
        assert missing.returncode == 2 and last_error(missing.stderr, only=True)
        assert "Traceback" not in missing.stderr


# --- meaning pins: sentences parsed, not tokens -------------------------------------------------------------------


def _scenario(sid, status, criticality, links):
    return {
        "id": sid,
        "status": status,
        "priority": {"criticality": criticality},
        "exposed_journeys": [{"business_criticality": c, "link_status": ls} for c, ls in links],
    }


def test_ordering_sentence_describes_the_real_sort_key():
    from chaoslib.generate import sort_key

    proven_covered = _scenario("a/covered", "covered", "high", [("high", "reachable")])
    unproven_gap = _scenario("b/gap", "gap", "high", [("high", "not_reached"), ("high", "unresolved")])
    no_link_gap = _scenario("c/gap", "gap", "high", [])
    higher = _scenario("z/covered", "covered", "critical", [("critical", "unresolved")])
    ranked = [s["id"] for s in sorted([no_link_gap, unproven_gap, proven_covered, higher], key=sort_key)]
    # criticality first (an unresolved link keeps critical on top), then status beats proof, then proof, then id
    assert ranked == ["z/covered", "b/gap", "c/gap", "a/covered"]
    flat = text()
    order = re.search(r"Scenarios are ordered by (.*?)\. A journey with no link", flat).group(1)
    positions = [
        order.index(x)
        for x in ("journey criticality", "by status", "`reachable` link exists", "(proven first)", "then id")
    ]
    assert positions == sorted(positions)
    assert "none counts as proven" in flat
    assert "ranks before one with only possible links" in flat


def test_review_values_are_not_swapped():
    flat = text()
    body = re.search(r"`corroborated` means (.*?)\(the code may", flat).group(1)
    first, second = body.split(", and `uncorroborated` means ")
    assert "agrees there is no route" in first and "not confirmed" not in first
    assert "that was not confirmed" in second and "no route" not in second


def test_proposed_modes_are_never_accepted_for_the_user():
    body = re.search(r"6\. \*\*Proposed modes\.\*\*(.*?)7\. \*\*Check", raw(), re.DOTALL).group(1)
    flat = squash(body)
    assert "Only for mode names the user explicitly accepts" in flat
    assert "Never accept one on the user's behalf" in flat
    for loophole in ("when likely", "if likely", "by default", "on the user's behalf when"):
        assert loophole not in flat
    assert "--force" in flat and "--accept-proposed" in flat


def test_exposure_argument_is_never_the_synthesis_copy():
    for match in re.finditer(r"synthesis\.exposure\.json", raw()):
        assert raw()[: match.start()].endswith("not `"), raw()[match.start() - 60 : match.end()]
    step3 = squash(re.search(r"3\. \*\*Exposure\.\*\*(.*?)4\. \*\*Environment", raw(), re.DOTALL).group(1))
    assert "the exposure contract `exposure.json`, not `synthesis.exposure.json`" in step3


def test_check_exit_codes_in_the_skill_are_the_real_ones(tmp_path):
    flat = text()
    assert "`check` exits 1 with one error per line on stdout; exit 0 means the plan is valid." in flat
    assert re.search(r"on stderr and exits 2: fix the cause", flat)
    plan = tmp_path / "plan.json"
    doc = json.loads(PLAN_EXAMPLE.read_text(encoding="utf-8"))
    plan.write_text(json.dumps(doc), encoding="utf-8")
    assert run(PLAN_SCRIPT, "check", plan).returncode == 0
    doc["scenarios"][0]["priority"]["rank"] = 7
    plan.write_text(json.dumps(doc), encoding="utf-8")
    broken = run(PLAN_SCRIPT, "check", plan)
    assert broken.returncode == 1 and broken.stdout.strip() and broken.stderr == ""
    assert run(PLAN_SCRIPT, "check", tmp_path / "missing.json").returncode == 2


def test_result_record_rules_in_the_skill_match_the_checker():
    table = load_methods()
    plan = json.loads(PLAN_EXAMPLE.read_text(encoding="utf-8"))

    at = _two_signal_index(plan)

    def errors(outcome, entries):
        doc = copy.deepcopy(plan)
        doc["scenarios"][at]["restore_state"] = RESTORE
        doc["scenarios"][at]["result"] = {
            "outcome": outcome,
            "observed_signals": [{"signal": i, "observed": v, "note": None} for i, v in entries],
        }
        return check_plan(doc, table)

    count = len(plan["scenarios"][at]["expected_signals"])
    assert errors("pass", [(0, True), (1, True)]) == []  # zero-based: 0 is the first signal
    assert errors("pass", [(1, True), (2, True)])  # a one-based reading is rejected (index 2 is out of range)
    assert any("outside expected_signals" in e for e in errors("fail", [(count, True)]))
    assert errors("not_observed", [(0, False), (1, False)]) == []  # not every signal needs to be unobserved
    assert errors("not_observed", [(0, True), (1, False)]) == []
    assert errors("not_observed", [(0, True), (1, True)])  # at least one observed false is required
    flat = text()
    assert "zero-based index into expected_signals" in flat
    assert "`not_observed` needs at least one `observed: false`" in flat
    assert "`pass` needs every signal observed and one entry for each" in flat


def test_protocol_ids_in_the_skill_are_the_plan_ids():
    body = section("The run protocol")
    ids = re.findall(r"^\d\. \*\*.+?\*\* \(`(\w+)`\)", body, re.MULTILINE)
    assert ids == [step["id"] for step in RUN_PROTOCOL]


def test_profile_file_never_replaces_the_test_environment_statement():
    step4 = squash(re.search(r"4\. \*\*Environment profile\.\*\*(.*?)5\. \*\*Generate", raw(), re.DOTALL).group(1))
    assert "start from that file" in step4 and "still ask the questions the file leaves empty" in step4
    assert "never replaces the user's explicit statement that this is a test environment" in step4
    assert "never change the user's file" in step4


# --- registration, requirements, docs ----------------------------------------------------------------------------


def test_skill_is_registered():
    verify = VERIFY.read_text(encoding="utf-8")
    entry = re.search(r'"test-integration:development:([^"]+)"', verify)
    assert entry
    assert entry.group(1).split(",") == ["chaos-plan", "conventions", "critique", "integration-test-plan", "state"]
    assert sorted(p.parent.name for p in (PLUGIN / "skills").glob("*/SKILL.md")) == entry.group(1).split(",")
    scripts = re.search(r"declare -a SCRIPTS=\((.*?)\n\)", verify, re.DOTALL).group(1)
    for name in ("chaos_plan.py", "chaos_report.py"):
        assert f'"test-integration/scripts/{name}"' in scripts


def test_requirements_declare_uv_as_optional():
    doc = json.loads((PLUGIN / "requirements.json").read_text(encoding="utf-8"))
    assert doc["requirements_version"] == "1.0.0" and doc["plugin"] == "test-integration"
    assert [t["name"] for t in doc["tools"]] == ["uv", "git"]
    tool = doc["tools"][0]
    assert doc["tools"][1]["required"] is False
    assert tool["required"] is False and tool["probe"] == ["uv", "--version"]
    assert "chaos-plan" in tool["why"] and "python3" in tool["why"]
    discover = json.loads((REPO / "discover" / "requirements.json").read_text(encoding="utf-8"))
    assert tool["install"] == next(t for t in discover["tools"] if t["name"] == "uv")["install"]


def _doc_lines():
    readme = README.read_text(encoding="utf-8")
    start = readme.index("### test-integration")
    block = readme[start : readme.index("\n### ", start + 5)]
    bullet = next(line for line in block.splitlines() if line.startswith("- **chaos-plan**"))
    architecture = ARCHITECTURE.read_text(encoding="utf-8")
    rows = [line for line in architecture.splitlines() if line.startswith("| `chaos-plan` |")]
    entry = [line for line in architecture.splitlines() if line.startswith("| Plan failure testing of dependencies")]
    return block, bullet, architecture, rows, entry


def test_docs_mention_the_skill():
    block, bullet, architecture, rows, entry = _doc_lines()
    assert "chaos-plan.schema.json" in block and "runs nothing" in bullet.lower()
    assert 'i_chaos["chaos-plan"]' in architecture
    for edge in (
        'x_res -- "resilience" --> i_chaos',
        'x_synth -- "synthesis" --> i_chaos',
        'x_expo -. "exposure, optional" .-> i_chaos',
    ):
        assert edge in architecture, edge
    assert len(rows) == 1 and len(entry) == 1
    assert "is the only orchestrator in the marketplace that spans plugins" not in squash(architecture)
    spans = squash(architecture)
    assert "`test-integration:chaos-plan`" in spans and "`test-integration:integration-test-plan`" in spans
    assert "/test-integration:chaos-plan" in entry[0]
    # "It runs the two gates ..." describes integration-test-plan, so its paragraph must not be about chaos-plan
    paragraph = next(p for p in architecture.split("\n\n") if "It runs" in p and "the two gates" in squash(p))
    assert "chaos-plan" not in paragraph and "integration-test-plan" in paragraph
    assert paragraph.lstrip().startswith("`test-integration:integration-test-plan`")


def test_docs_claims_match_source():
    _, bullet, architecture, rows, entry = _doc_lines()
    claimed = "\n".join([bullet, *rows, *entry])
    accepted = parser_flags(PLAN_SCRIPT, "generate") | parser_flags(REPORT_SCRIPT) | {"--ref"}
    for flag in set(FLAG.findall(claimed)):
        assert flag in accepted, flag
    produced = {"chaos-plan.json", "chaos-plan.html", "resilience.json", "exposure.json", "synthesis.json"}
    for token in re.findall(r"`([\w./-]+\.(?:json|py|html|md))`", claimed):
        if token in produced:
            continue
        assert (PLUGIN / token).exists() or (REPO / token).exists(), token
    assert "chaos-plan.json" in claimed and "chaos-plan.html" in claimed
    # consumption is by saved contract file or skill name, never a reach into another plugin's directory
    for line in (bullet, *rows, *entry):
        assert re.search(r"discover/(scripts|references|skills)", line) is None, line
    assert "synthesis.exposure.json" not in "".join(rows)
    assert ".local" not in claimed
    # the generator's default output name is the one the docs state
    from chaos_plan import DEFAULT_NAME as plan_name
    from chaos_report import DEFAULT_NAME as report_name

    assert (plan_name, report_name) == ("chaos-plan.json", "chaos-plan.html")
    assert "beside the resilience file" in squash(architecture)


def test_profile_file_is_the_merged_profile_when_step_four_wrote_one():
    flat = text()
    definition = re.search(r"`<profile_file>` is the profile that step 4 ends with: (.*?)\. ", flat).group(1)
    # the merged <work_dir>/profile.json wins over the --profile value
    assert definition.index("`<work_dir>/profile.json` when step 4 wrote one") < definition.index(
        "the `--profile` value"
    )
    step4 = squash(re.search(r"4\. \*\*Environment profile\.\*\*(.*?)5\. \*\*Generate", raw(), re.DOTALL).group(1))
    assert "`<profile_file>` is then that new file, and the user's original is not passed to the generator" in step4


def test_no_injection_method_scenarios_need_a_proposed_method_and_confirmation():
    flat = text()
    assert "`no_injection_method` lists none and has no restore procedure" in flat
    assert (
        "the executing agent proposes a method (including how it will be restored) and gets the user's explicit "
        "confirmation before injecting"
    ) in flat


def test_the_restore_record_is_filled_during_the_baseline_step_before_any_injection():
    flat = text()
    assert "Filling the restore record" in flat and "Beyond the six steps" not in flat
    assert "During step 2, before any injection, the executing agent sets it to" in flat
    assert '`{"method": ..., "return_to_baseline": ...}`' in flat
    assert "Never a credential or secret value" in flat
    assert "if it was not recorded, the executing agent stops and asks the user" in flat
    assert "A result needs the restore record" in flat
    assert "edit a plan only to fill `restore_state` and `result`" in flat


def test_the_old_plan_consequence_is_stated():
    flat = text()
    assert "fails `check` (exit 1, naming `journey_baseline`, `restore_state` and `finding`)" in flat
    assert "refused by the report (exit 2)" in flat and "`generate ... --force`" in flat
    assert "keep it as a record" in flat


def test_unresolved_means_an_end_could_not_be_found_in_the_graph():
    flat = text()
    assert "an end of the pair (the journey's entry or the dependency) could not be found in the code graph" in flat
    assert "could not be queried" not in flat


def test_architecture_does_not_claim_the_output_is_always_beside_the_resilience_file():
    row = next(
        line for line in ARCHITECTURE.read_text(encoding="utf-8").splitlines() if line.startswith("| `chaos-plan`")
    )
    flat = squash(row)
    assert "written to the run's directory, which the skill reports" in flat
    assert "beside the resilience file only" not in flat and "`mktemp -d`" not in flat
    assert "written beside the resilience file |" not in flat


def test_step_two_takes_the_synthesis_path_that_synthesize_reports():
    step2 = text().split("2. **Work dir and inputs.**", 1)[1].split("3. **Exposure.**", 1)[0]
    for phrase in (
        "when none was given, invoke `discover:synthesize` by name",
        "it seals its contract as `synthesis.json` in the run and replies with the run id, that path and a summary",
        "take the path it reports as the synthesis file and never rewrite the contract from the reply",
        "with `--run <run_id>`, the target and `--synthesis <synthesis.json>` and take the `resilience.json` path it reports",
    ):
        assert phrase in step2, phrase
    assert "file-writing tool" not in step2
    assert "<work_dir>/synthesis.json" not in raw()
    step3 = text().split("3. **Exposure.**", 1)[1].split("4. **Environment profile.**", 1)[0]
    assert (
        "hand it `--run <run_id>`: it reads that run's sealed `synthesis.json`, so that it does not run `discover:synthesize` again"
        in step3
    )


def test_step_two_says_the_pair_is_checked_by_digest():
    step2 = text().split("2. **Work dir and inputs.**", 1)[1].split("3. **Exposure.**", 1)[0]
    for phrase in (
        "The pair is checked by digest, not by location",
        "`inputs.synthesis_sha256`",
        "never edit the digest",
        "ask the user for the synthesis.json that `discover:resilience` analyzed",
        "Only if the user agrees",
    ):
        assert phrase in squash(step2), phrase
    flat = squash(step2)
    assert "the fresh file" in flat
    assert (
        "When no `--resilience` was given, first get the synthesis file: use the one given with `--synthesis`" in flat
    )
    assert "stop without generating a plan and say why" in flat
    # Order: lookup clauses come before the digest sentence.
    assert flat.index("is looked for in the run as its sealed `synthesis.json`") < flat.index(
        "The pair is checked by digest"
    )
    # With --resilience and no synthesis file, synthesize is not the fallback.
    assert "When the synthesis file is still missing, invoke `discover:synthesize`" not in flat
    assert "`chaos-plan` refuses a pair whose synthesis file is not that file" in squash(
        ARCHITECTURE.read_text(encoding="utf-8")
    )
