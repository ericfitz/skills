"""The report plugin's registration, its two skills and the discover skills that offer their schema path."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import runfiles

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "report" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import project_report as cli
from run_report_fixtures import FULL, copy_full, new_run
from test_local_dir_rule import SNIPPET

PROJECT = REPO / "report" / "skills" / "project" / "SKILL.md"
PROFILE = REPO / "report" / "skills" / "profile" / "SKILL.md"
EIGHT = [
    ("stack", "stack"),
    ("docs", "docs"),
    ("personas", "personas"),
    ("journeys", "journeys"),
    ("access-matrix", "access-matrix"),
    ("topology", "topology"),
    ("synthesize", "synthesis"),
    ("resilience", "resilience"),
]


def flat(path):
    return " ".join(path.read_text(encoding="utf-8").split())


def test_plugin_is_registered():
    plugin = json.loads((REPO / "report" / ".claude-plugin" / "plugin.json").read_text())
    assert plugin["name"] == "report" and plugin["version"] == "0.3.1"
    market = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text())
    entry = next(p for p in market["plugins"] if p["name"] == "report")
    assert entry["category"] == "development" and entry["source"] == "./report"
    assert entry["description"] == plugin["description"]
    verify = (REPO / "scripts" / "verify-marketplace.sh").read_text()
    assert '"report:development:profile,project"' in verify
    assert '"report/scripts/project_report.py"' in verify
    readme = (REPO / "README.md").read_text()
    assert "Twelve plugins" in readme and "### report" in readme


def test_requirements_declare_uv_as_required():
    req = json.loads((REPO / "report" / "requirements.json").read_text())
    assert req["plugin"] == "report"
    tool, git, jq = req["tools"]
    assert git["name"] == "git" and git["required"] is False
    assert jq["name"] == "jq" and jq["required"] is False
    assert tool["name"] == "uv" and tool["required"] is True and tool["probe"] == ["uv", "--version"]
    discover = json.loads((REPO / "discover" / "requirements.json").read_text())
    uv = next(t for t in discover["tools"] if t["name"] == "uv")
    assert tool["install"] == uv["install"]


def test_project_flags_are_the_ones_the_parser_accepts():
    help_text = subprocess.run(
        [sys.executable, str(REPO / "report" / "scripts" / "project_report.py"), "--help"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    accepted = set(re.findall(r"--[a-z][a-z-]*", help_text)) | {
        *("--no-open", "--kind"),
        *("--no-config", "--locked", "--directory", "--script"),  # uv's own
    }
    used = set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", PROJECT.read_text(encoding="utf-8")))
    assert used and used <= accepted, used - accepted
    for removed in ("--input", "--schema", "--openapi", "--summaries", "--out"):
        assert removed not in used and removed not in help_text.split("Exit codes")[0], removed
    for command in re.findall(r"project_report\.py\"?(.*)", PROJECT.read_text(encoding="utf-8")):
        assert "--run <run_id>" in command, command


def test_project_never_searches_and_names_the_fallback():
    text = flat(PROJECT)
    for needle in (
        "**No-subagent fallback:**",
        "Never search",
        "smallest fast model tier",
        "Haiku",
        "GPT Luna",
        "Gemini Hydrogen",
        "--check-summaries",
        "not validated",
    ):
        assert needle in text, needle


def skill_command(heading):
    body = PROJECT.read_text(encoding="utf-8").split(heading, 1)[1]
    return next(line.strip() for line in body.splitlines() if "project_report.py" in line)


def expand(command, run):
    """Fill the skill's command line for ``run``: every placeholder and optional part resolved."""
    command = command.replace("[path]", str(run.target)).replace("<run_id>", run.run_id)
    command = command.replace("[--title <text>]", "--title Example").replace("[--open]", "")
    _start, argv = command.split('project_report.py" ')  # test_script_start.py checks what starts it
    argv = argv.replace('"$PWD"', str(run.target)).split()
    assert not any("<" in token or "[" in token for token in argv), argv
    assert "--open" not in argv, "the Render command must write [--open] in brackets"
    return argv


@pytest.mark.parametrize("heading", ["## Check", "## Render"])
def test_project_command_parses_with_the_real_parser(heading, tmp_path, monkeypatch):
    target = tmp_path / "project"
    target.mkdir()
    monkeypatch.chdir(tmp_path)  # --cwd leaves it: this restores it afterwards
    run = copy_full(new_run(target))
    if heading == "## Check":
        document = {**json.loads((FULL / "summaries.json").read_text(encoding="utf-8")), "run_id": run.run_id}
        runfiles.claim_draft(run, "summaries.json").write_text(json.dumps(document), encoding="utf-8")
    argv = expand(skill_command(heading), run)
    assert cli.main(argv) == 0
    assert (heading == "## Render") is runfiles.sealed_path(run, "run-report.html").exists()
    assert (heading == "## Check") is runfiles.sealed_path(run, "summaries.json").exists()


def test_project_skill_states_exit_codes_and_summaries_rules():
    text = flat(PROJECT)
    inputs = text.split("## Inputs", 1)[1].split("## Output location", 1)[0]
    assert "another run's id is an error" in inputs and ".local/openapi/config.yaml" in inputs
    summaries = text.split("## Summaries", 1)[1].split("## Check", 1)[0]
    check = text.split("## Check", 1)[1].split("## Render", 1)[0]
    render = text.split("## Render", 1)[1].split("## Reply", 1)[0]
    assert "Source notes" in inputs
    for needle in ("nothing else", "runfiles.py draft [path] --run <run_id> summaries.json", '"run_id": "<run_id>"'):
        assert needle in summaries, needle
    assert "Exit 1" in check and "Exit 2" in check
    assert "[--open]" in render and "RUN_REPORT_TRACEBACK" in render


def test_readme_does_not_say_schema_paths_are_saved():
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    section = readme.split("### report", 1)[1].split("\n### ", 1)[0]
    assert "and their schema paths" not in section
    assert "schema path" not in section


WRAPPED = [
    ("discover/skills/dependency-model/SKILL.md", 92),
    ("discover/skills/resilience/SKILL.md", 80),
    ("report/skills/profile/SKILL.md", 80),
    ("test-integration/skills/integration-test-plan/SKILL.md", 92),
    ("test-integration/skills/chaos-plan/SKILL.md", 120),
    ("test-api-workflows/skills/arazzo/SKILL.md", 80),
    ("test-api-workflows/skills/init/SKILL.md", 80),
]


SNIPPET_LINES = {line.strip() for line in SNIPPET.splitlines() if line.strip()}


def too_long(lines: list[str], start: int, width: int) -> list[int]:
    """One-based numbers of the prose lines past ``width``; tables, literal command lines and the pinned
    `.local/` lookup snippet's own lines (byte-pinned by test_local_dir_rule) are exempt."""
    found = []
    for number in range(start, len(lines)):
        line = lines[number]
        stripped = line.strip()
        if line.startswith("|"):
            continue
        if line.startswith("    ") and (
            re.match(r"/[a-z0-9-]+:[a-z0-9-]+(?=\s|$)", stripped)
            or stripped.startswith(("uv run", "python3 ${CLAUDE_PLUGIN_ROOT}/", "arazzo_spec:"))
        ):
            continue
        if line.startswith("    ") and stripped in SNIPPET_LINES:
            continue
        if len(line) > width:
            found.append(number + 1)
    return found


@pytest.mark.parametrize("name,width", WRAPPED)
def test_skill_prose_lines_fit_their_wrap_width(name, width):
    lines = (REPO / name).read_text(encoding="utf-8").splitlines()
    start = lines.index("---", 1) + 1
    assert not [f"{name}:{n} ({len(lines[n - 1])})" for n in too_long(lines, start, width)]


def test_the_width_exemption_is_narrow():
    pad = "x" * 100
    lines = [
        f"    /tmp/x {pad}",
        f"    openapi_spec: {pad}",
        f"    /report:project [path] {pad}",
        f"    uv run {pad}",
        f"    python3 ${{CLAUDE_PLUGIN_ROOT}}/{pad}",
        f"    python3 {pad}",
        f"    arazzo_spec: {pad}",
        f"    /report:project.not-a-skill {pad}",  # the usage form ends at whitespace; a longer token is prose
    ]
    assert too_long(lines, 0, 80) == [1, 2, 6, 8]


def test_the_snippet_exemption_is_exact_lines_only():
    long_snippet = max(SNIPPET_LINES, key=len)
    lines = [f"      {long_snippet}", f"      {long_snippet} and more prose {'x' * 20}", f"{long_snippet}"]
    assert too_long(lines, 0, 80) == [2, 3]


def test_profile_preflights_discover_and_hands_only_the_run():
    text = flat(PROFILE)
    for needle in (
        "discover plugin",
        "runfiles.py open [path] --skill report:profile",
        "`report:project`",
    ):
        assert needle in text, needle
    assert "subagent" not in text.lower() and "schema path" not in text and "--input" not in text
    assert text.index("Install the discover plugin") < text.index("`discover:stack` with")


@pytest.mark.parametrize("skill,schema", EIGHT)
def test_discover_skills_offer_their_schema_path(skill, schema):
    sentence = (
        "When the invoking skill asks for this contract's schema, also reply with the absolute path of "
        f"`${{CLAUDE_PLUGIN_ROOT}}/references/contracts/{schema}.schema.json`."
    )
    assert sentence in flat(REPO / "discover" / "skills" / skill / "SKILL.md")


def test_architecture_names_the_report_plugin():
    text = (REPO / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "subgraph report[" in text
    assert 'r_profile -- "run id" --> r_project' in text
    assert 'o_init -. ".local/openapi/config.yaml" .-> r_project' in text
    assert "### report" in text


def test_discover_no_longer_ships_the_retired_skills_or_script():
    for path in (
        "discover/skills/project-report",
        "discover/skills/project-profile",
        "discover/scripts/profile_report.py",
        "discover/scripts/reportlib/render.py",
    ):
        assert not (REPO / path).exists(), path
    text = (REPO / "discover" / "scripts" / "reportlib" / "inputs.py").read_text(encoding="utf-8")
    assert "load_profile" not in text and "contractrefs" not in text and "def read_artifact" in text


def test_no_doc_or_manifest_names_the_retired_skills():
    for path in (
        "README.md",
        "docs/ARCHITECTURE.md",
        ".claude-plugin/marketplace.json",
        "discover/.claude-plugin/plugin.json",
        "discover/requirements.json",
        "scripts/verify-marketplace.sh",
    ):
        text = (REPO / path).read_text(encoding="utf-8")
        assert "project-report" not in text and "project-profile" not in text, path
    assert "`profile:report` is now `report:project`" in (REPO / "README.md").read_text(encoding="utf-8")


def _section(text, heading):
    start = text.index(heading)
    end = text.find("\n## ", start + len(heading))
    return text[start : end if end != -1 else len(text)]


def test_the_rewritten_lines_fit_their_wrap_width():
    """The run-file prose of #156 task 8 keeps its neighbors' wrap width (92): topology's Output location and the
    last step of each of the six discovery skills (the #155 leftover)."""
    problems = []
    topology = (REPO / "discover/skills/topology/SKILL.md").read_text(encoding="utf-8")
    for line in _section(topology, "## Output location").splitlines():
        if len(line) > 92:
            problems.append(f"topology Output location ({len(line)}): {line[:40]}")
    for name in ("service", "package", "config", "security", "platform", "network"):
        text = (REPO / "discover/skills" / name / "SKILL.md").read_text(encoding="utf-8")
        step = re.search(r"\n\d+\. Draft, validate and seal the envelope.*?(?=\n\n## Rules)", text, re.S)
        assert step, f"{name}: the last step is not the draft, validate and seal step"
        for line in step.group(0).strip().splitlines():
            if len(line) > 92:
                problems.append(f"{name} last step ({len(line)}): {line[:40]}")
    assert not problems, problems
