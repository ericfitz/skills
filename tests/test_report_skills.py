"""The report plugin's registration, its two skills and the discover hooks that hand over schema paths."""

import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "report" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import project_report as cli
from run_report_fixtures import SIDE_FILES, copy_full, pairs

PROJECT = REPO / "report" / "skills" / "project" / "SKILL.md"
PROFILE = REPO / "report" / "skills" / "profile" / "SKILL.md"
NINE = [
    ("stack", "stack"),
    ("docs", "docs"),
    ("personas", "personas"),
    ("journeys", "journeys"),
    ("access-matrix", "access-matrix"),
    ("topology", "topology"),
    ("synthesize", "synthesis"),
    ("exposure", "exposure"),
    ("resilience", "resilience"),
]


def flat(path):
    return " ".join(path.read_text(encoding="utf-8").split())


def test_plugin_is_registered():
    plugin = json.loads((REPO / "report" / ".claude-plugin" / "plugin.json").read_text())
    assert plugin["name"] == "report" and plugin["version"] == "0.1.0"
    market = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text())
    entry = next(p for p in market["plugins"] if p["name"] == "report")
    assert entry["category"] == "development" and entry["source"] == "./report"
    assert entry["description"] == plugin["description"]
    verify = (REPO / "scripts" / "verify-marketplace.sh").read_text()
    assert '"report:development:profile,project"' in verify
    assert '"report/scripts/project_report.py"' in verify
    readme = (REPO / "README.md").read_text()
    assert "Eleven plugins" in readme and "### report" in readme


def test_requirements_declare_uv_as_required():
    req = json.loads((REPO / "report" / "requirements.json").read_text())
    assert req["plugin"] == "report"
    tool, git = req["tools"]
    assert git["name"] == "git" and git["required"] is False
    assert tool["name"] == "uv" and tool["required"] is True and tool["probe"] == ["uv", "--version"]
    discover = json.loads((REPO / "discover" / "requirements.json").read_text())
    uv = next(t for t in discover["tools"] if t["name"] == "uv")
    assert tool["install"] == uv["install"]


def test_project_flags_are_the_ones_the_parser_accepts():
    help_text = subprocess.run(
        ["uv", "run", "--script", str(REPO / "report" / "scripts" / "project_report.py"), "--help"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    accepted = set(re.findall(r"--[a-z][a-z-]*", help_text)) | {"--no-open", "--script"}
    used = set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", PROJECT.read_text(encoding="utf-8")))
    # --run is the skill's own flag: allowed on the Usage line and in the run-resolution prose, not in a script command
    assert used and used - {"--run"} <= accepted, used - {"--run"} - accepted
    for command in re.findall(r"project_report\.py\"?(.*)", PROJECT.read_text(encoding="utf-8")):
        assert "--run" not in command, command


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


GROUP = "--input <file> [--schema <schema>]..."


def expand(command, inputs, openapi, summaries, out):
    """Fill the skill's command line: one --input group per input, and every optional part resolved."""
    assert GROUP in command, command
    filled = " ".join(
        f"--input {shlex.quote(str(path))}" + (f" --schema {shlex.quote(str(schema))}" if schema else "")
        for path, schema in inputs
    )
    command = command.replace(GROUP, filled)
    command = command.replace("[--openapi <file>]", f"--openapi {shlex.quote(str(openapi))}" if openapi else "")
    command = command.replace("[--summaries <summaries.json>]", "--summaries <summaries.json>")
    command = command.replace("<summaries.json>", shlex.quote(str(summaries)))
    command = command.replace("<file.html>", shlex.quote(str(out)))
    command = command.replace("[--title <text>]", "--title Example").replace("[--open]", "")
    tokens = shlex.split(command)
    assert tokens[:4] == ["uv", "run", "--script", "${CLAUDE_PLUGIN_ROOT}/scripts/project_report.py"]
    argv = tokens[4:]
    assert not any("<" in token or "[" in token for token in argv), argv
    assert "--open" not in argv, "the Render command must write [--open] in brackets"
    return argv


SHAPES = {
    "one-input-with-schema": (["stack.json"], False),
    "two-inputs-and-openapi": (["stack.json", "shop.arazzo.yaml"], True),
    "every-input-and-openapi": (None, True),
}


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("heading", ["## Check", "## Render"])
def test_project_command_parses_with_the_real_parser(heading, shape, tmp_path):
    names, with_openapi = SHAPES[shape]
    full = copy_full(tmp_path / "in")
    inputs = pairs(full, names)
    if shape == "two-inputs-and-openapi":
        inputs = [(path, schema if path.name == "stack.json" else None) for path, schema in inputs]
    # Derived from the directory listing, not from `pairs`, so "every input" is not compared with itself.
    expected_inputs = len(names) if names else len([p for p in full.iterdir() if p.name not in SIDE_FILES])
    assert len(inputs) == expected_inputs
    out = tmp_path / "run-report.html"
    summaries = tmp_path / "summaries.json"
    summaries.write_text((full / "summaries.json").read_text(encoding="utf-8"), encoding="utf-8")
    openapi = full / "openapi.json" if with_openapi else None
    argv = expand(skill_command(heading), inputs, openapi, summaries, out)
    assert argv.count("--input") == expected_inputs
    assert cli.main(argv) == 0
    if heading == "## Render":
        assert out.exists()


def test_project_skill_states_exit_codes_and_summaries_rules():
    text = flat(PROJECT)
    inputs = text.split("## Inputs", 1)[1].split("## Output location", 1)[0]
    summaries = text.split("## Summaries", 1)[1].split("## Check", 1)[0]
    check = text.split("## Check", 1)[1].split("## Render", 1)[0]
    render = text.split("## Render", 1)[1].split("## Reply", 1)[0]
    assert "Source notes" in inputs
    for needle in ("nothing else", "overwrites", ".summaries.json"):
        assert needle in summaries, needle
    assert "Exit 1" in check and "Exit 2" in check
    assert "[--open]" in render and "RUN_REPORT_TRACEBACK" in render


def test_readme_does_not_say_schema_paths_are_saved():
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    section = readme.split("### report", 1)[1].split("\n### ", 1)[0]
    assert "and their schema paths" not in section
    assert "schema path each skill reported" in section


WRAPPED = [
    ("discover/skills/dependency-model/SKILL.md", 92),
    ("discover/skills/resilience/SKILL.md", 80),
    ("report/skills/profile/SKILL.md", 80),
    ("test-integration/skills/integration-test-plan/SKILL.md", 92),
    ("test-integration/skills/chaos-plan/SKILL.md", 120),
    ("test-api-workflows/skills/arazzo/SKILL.md", 80),
    ("test-api-workflows/skills/init/SKILL.md", 80),
]


@pytest.mark.parametrize("name,width", WRAPPED)
def test_skill_prose_lines_fit_their_wrap_width(name, width):
    lines = (REPO / name).read_text(encoding="utf-8").splitlines()
    start = lines.index("---", 1) + 1
    too_long = []
    for number in range(start, len(lines)):
        line = lines[number]
        stripped = line.strip()
        if line.startswith("|"):
            continue
        if line.startswith("    ") and (stripped.startswith(("uv run", "/", "openapi_spec:", "arazzo_spec:"))):
            continue
        if len(line) > width:
            too_long.append(f"{name}:{number + 1} ({len(line)})")
    assert not too_long, too_long


def test_profile_preflights_discover_and_hands_schema_paths():
    text = flat(PROFILE)
    for needle in (
        "discover plugin",
        "schema path",
        "runfiles.py open [path] --skill report:profile",
        "`report:project`",
    ):
        assert needle in text, needle
    assert "subagent" not in text.lower()
    assert text.index("Install the discover plugin") < text.index("`discover:stack` with")


@pytest.mark.parametrize("skill,schema", NINE)
def test_discover_skills_offer_their_schema_path(skill, schema):
    sentence = (
        "When the invoking skill asks for this contract's schema, also reply with the absolute path of "
        f"`${{CLAUDE_PLUGIN_ROOT}}/references/contracts/{schema}.schema.json`."
    )
    assert sentence in flat(REPO / "discover" / "skills" / skill / "SKILL.md")


def test_architecture_names_the_report_plugin():
    text = (REPO / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "subgraph report[" in text
    assert 'r_profile -- "saved contracts and schema paths" --> r_project' in text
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
