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
from run_report_fixtures import copy_full, pairs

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
    (tool,) = req["tools"]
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
    assert used and used <= accepted, used - accepted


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


@pytest.mark.parametrize("heading", ["## Check", "## Render"])
def test_project_command_parses_with_the_real_parser(heading, tmp_path):
    full = copy_full(tmp_path / "in")
    ((stack, schema),) = pairs(full, ["stack.json"])
    out = tmp_path / "run-report.html"
    summaries = tmp_path / "summaries.json"
    summaries.write_text((full / "summaries.json").read_text(encoding="utf-8"), encoding="utf-8")
    command = skill_command(heading)
    # Bracketed parts are optional: drop them, then supply the schema and summaries by hand.
    required = re.sub(r"\[[^\]]*\]\.*", "", command)
    values = {"<file>": str(stack), "<file.html>": str(out), "<summaries.json>": str(summaries)}
    tokens = [values.get(tok, tok) for tok in shlex.split(required)]
    assert tokens[:4] == ["uv", "run", "--script", "${CLAUDE_PLUGIN_ROOT}/scripts/project_report.py"]
    argv = [tok for tok in tokens[4:] if tok != "--open"]
    argv += ["--schema", str(schema), "--summaries", str(summaries)]
    if "--check-summaries" not in argv:
        argv += ["--out", str(out)] if "--out" not in argv else []
    assert not any(tok.startswith("<") for tok in argv), argv
    assert cli.main(argv) == 0


def test_profile_preflights_discover_and_hands_schema_paths():
    text = flat(PROFILE)
    for needle in ("discover plugin", "schema path", "report-profile-XXXXXX", "`report:project`"):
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
