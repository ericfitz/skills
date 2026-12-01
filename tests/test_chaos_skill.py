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
    "One scenario per dependency and failure mode; its id is `<dependency-id>/<mode>` and its status is the worst of "
    "its findings: `gap`, then `partial`, then `not_assessable`, then `covered`.",
    "`covered` scenarios have `basis: target`: the handling exists today, so every expected signal must be observed.",
    "`partial`, `gap` and `not_assessable` scenarios have `basis: current`: record what is observed; signals whose "
    "`source` is `remediation` are target state, and the scenario is run again after remediation.",
    "Scenarios are ordered by journey criticality, then status, then id. A `not_reached` or `unresolved` link counts "
    "as possibly exposed and never ranks a scenario lower; a dependency outside the exposure analysis counts as "
    "possibly exposed to every journey.",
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
    "--force",
    "synthesis.exposure.json",
    "mktemp -d",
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
    assert "--ref" in skill_flags and "--ref" not in generate | report
    assert skill_flags - {"--ref"} <= generate
    for command in commands():
        used = set(FLAG.findall(command)) - {"--script"}
        script = re.search(r"scripts/(\w+\.py)", command).group(1)
        allowed = report if script == "chaos_report.py" else generate if " generate " in command else set()
        assert used <= allowed, (command, used - allowed)
        assert "--ref" not in command
    every = set(FLAG.findall(raw())) - {"--script", "--ref"}
    assert every <= generate | report | {"--synthesis"}, every - (generate | report)
    assert re.search(r"--accept-proposed <mode>\[,<mode>\.\.\.\]", raw())


def test_semantics_in_the_skill_match_the_generator():
    flat = text()
    order = re.search(r"worst of its findings: ((?:`\w+`(?:, then )?)+)", flat)
    assert order and re.findall(r"`(\w+)`", order.group(1)) == list(STATUSES)
    stated = {}
    for names, basis in re.findall(r"((?:`\w+`(?:,| and)? ?)+) scenarios have `basis: (\w+)`", flat):
        for status in re.findall(r"`(\w+)`", names):
            stated[status] = basis
    assert stated == {status: basis_for(status) for status in STATUSES}
    assert basis_for("covered") == "target" and basis_for("gap") == "current"


def test_outcome_sentence_agrees_with_the_checker():
    table = load_methods()
    plan = json.loads(PLAN_EXAMPLE.read_text(encoding="utf-8"))
    assert check_plan(plan, table) == []
    scenario = plan["scenarios"][0]
    assert len(scenario["expected_signals"]) == 2

    def judged(outcome, observed):
        doc = copy.deepcopy(plan)
        doc["scenarios"][0]["result"] = {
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
    """A not_reached or unresolved link still ranks the scenario at that journey's criticality (never lower)."""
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
    for placeholder, value in (
        ("<resilience.json>", EXAMPLES / "resilience.example.json"),
        ("<synthesis.json>", EXAMPLES / "synthesis.example.json"),
        ("<exposure.json>", EXAMPLES / "exposure.example.json"),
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


def test_commands_in_the_skill_run_end_to_end(tmp_path):
    found = commands()
    assert [re.search(r"scripts/(\w+\.py)( generate| check)?", c).groups() for c in found] == [
        ("chaos_plan.py", " generate"),
        ("chaos_plan.py", " check"),
        ("chaos_report.py", None),
    ]
    assert "mkdir -p <work_dir>" in raw()
    for command in found:
        if "generate" in command or "chaos_report" in command:
            assert "--out <work_dir>/" in command, command
    _documented_profile(tmp_path)
    for command in found:
        argv = _expand(command, tmp_path)
        proc = subprocess.run(argv, capture_output=True, text=True)
        assert proc.returncode == 0, (command, proc.stdout, proc.stderr)
    assert (tmp_path / "chaos-plan.json").is_file() and (tmp_path / "chaos-plan.html").is_file()
    again = [c for c in found if "generate" in c or "chaos_report" in c]
    for command in again:
        refused = subprocess.run(_expand(command, tmp_path), capture_output=True, text=True)
        assert refused.returncode == 2 and "--force" in refused.stderr, command
        forced = subprocess.run(_expand(command + " --force", tmp_path), capture_output=True, text=True)
        assert forced.returncode == 0, (command, forced.stderr)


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
        assert refused.returncode == 2 and "--force" in json.loads(refused.stderr)["error"]
        # a hand edit that breaks a rule is caught by check (exit 1, one error per line) and by the report
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        plan["scenarios"][0]["result"] = {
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
        body = bad.stderr.splitlines()
        assert len(body) == 1 and list(json.loads(body[0])) == ["error"]
        missing = run(PLAN_SCRIPT, "generate", "--resilience", tmp_path / "nope.json", "--synthesis", tmp_path / "x")
        assert missing.returncode == 2 and len(missing.stderr.splitlines()) == 1
        assert "Traceback" not in missing.stderr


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
    assert [t["name"] for t in doc["tools"]] == ["uv"]
    tool = doc["tools"][0]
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
