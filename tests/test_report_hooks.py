"""Run-end report hooks: optional, by name, and the plugin versions they ship with."""

import json
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
ITEST = REPO / "test-integration"
OPENAPI = REPO / "test-api-workflows"
HOOKS = {
    "integration-test-plan": ITEST / "skills/integration-test-plan/SKILL.md",
    "chaos-plan": ITEST / "skills/chaos-plan/SKILL.md",
    "arazzo": OPENAPI / "skills/arazzo/SKILL.md",
}
OPENAPI_TOOLS = ["uv", "python3", "rg", "vacuum", "redocly", "spectral", "git"]
SKIPPED = "The run report was skipped: the `report` plugin is not installed."


def flat(path: Path) -> str:
    return re.sub(r"\s+", " ", path.read_text(encoding="utf-8"))


def section(path: Path, start: str, end: str) -> str:
    text = path.read_text(encoding="utf-8")
    head = text.index(start)
    tail = text.find(end, head + len(start))
    return re.sub(r"\s+", " ", text[head : tail if tail != -1 else len(text)])


@pytest.mark.parametrize("name", HOOKS)
def test_hook_is_optional_and_by_name(name):
    text = flat(HOOKS[name])
    assert "`report:project`" in text
    assert SKIPPED in text
    assert "report/scripts" not in text
    assert "project_report.py" not in text


def test_itest_hands_the_run_and_no_file():
    step = section(HOOKS["integration-test-plan"], "9. **Run report.**", "## Rules")
    assert "`[path] --run <run_id>`" in step and "no file" in step
    for stale in ("`<run_dir>/", "runfiles.py path", "schema path", "--input", "--schema"):
        assert stale not in step, stale
    assert "`journeys.md`" not in step and "docs/journeys.md" in step
    assert "these nine steps" in flat(HOOKS["integration-test-plan"])


def test_chaos_hook_has_no_foreign_flags():
    text = HOOKS["chaos-plan"].read_text(encoding="utf-8")
    for flag in ("--input", "--schema", "--openapi"):
        assert flag not in text
    assert re.search(r"sub-?agent", text, re.IGNORECASE) is None
    step = section(HOOKS["chaos-plan"], "9. **Run report.**", "\n## ")
    assert "`[path] --run <run_id>`" in step and "no file" in step and ".local/chaos/" in step
    assert "schema" not in step.replace("their schemas", "")


def test_arazzo_hands_the_openapi_spec_and_shortcut_is_untouched():
    text = HOOKS["arazzo"].read_text(encoding="utf-8")
    assert "openapi_spec" in section(HOOKS["arazzo"], "## Run report", "## Rules")
    assert re.search(r"sub-?agent", text, re.IGNORECASE) is None
    shortcut = OPENAPI / "skills/api-workflows/SKILL.md"
    assert "report:project" not in shortcut.read_text(encoding="utf-8")


def test_requirements_name_the_expected_tools():
    itest = json.loads((ITEST / "requirements.json").read_text(encoding="utf-8"))
    assert [t["name"] for t in itest["tools"]] == ["python3", "git"]
    openapi = json.loads((OPENAPI / "requirements.json").read_text(encoding="utf-8"))
    assert [t["name"] for t in openapi["tools"]] == OPENAPI_TOOLS


def test_architecture_has_three_optional_edges():
    text = (REPO / "docs/ARCHITECTURE.md").read_text(encoding="utf-8")
    for node in ("i_design", "i_chaos", "o_arazzo"):
        assert f'{node} -. "run-end report, optional" .-> r_project' in text


def test_versions():
    want = {"report": "0.3.0", "discover": "2.3.0", "test-integration": "1.6.0", "test-api-workflows": "0.5.0"}
    for plugin, version in want.items():
        for manifest in (".claude-plugin", ".codex-plugin"):
            assert (
                json.loads((REPO / plugin / manifest / "plugin.json").read_text(encoding="utf-8"))["version"] == version
            )


def test_discover_skills_are_asked_for_their_schema_path():
    itest = flat(HOOKS["integration-test-plan"])
    assert "`discover:stack` for the target path, and ask it for its schema path" in itest
    assert "and ask it for its schema path" in itest.split("Phase 2")[1].split("Phase 3")[0]
    assert "ask each discover skill it invokes for its schema path" in itest
    steps = section(HOOKS["chaos-plan"], "2. **Run and inputs.**", "3. **Environment profile.**")
    for skill in ("synthesize", "resilience"):
        assert re.search(rf"`discover:{skill}`[^.;]{{0,80}}schema path", steps), skill
