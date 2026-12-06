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
OPENAPI_TOOLS = ["uv", "rg", "vacuum", "redocly", "spectral", "git"]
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


def test_itest_hands_its_scenarios_with_its_own_schema():
    step = section(HOOKS["integration-test-plan"], "9. **Run report.**", "## Rules")
    assert "`<run_dir>/scenarios.json`" not in step
    assert "`runfiles.py path [path] --run <run_id> scenarios.json`" in " ".join(step.split())
    assert "scenario.schema.json" in step
    assert "`journeys.md`" in step and "docs/journeys.md" not in step
    for name in ("stack", "topology", "docs"):  # run files: the path comes from the resolver, never composed
        assert f"`runfiles.py path [path] --run <run_id> {name}.json`" in " ".join(step.split()), name
    for name in ("stack", "topology", "docs", "personas", "journeys"):
        assert f"`<run_dir>/{name}.json`" not in step, name
        assert f"`{name}.json`" in step, name
    assert "these nine steps" in flat(HOOKS["integration-test-plan"])


def test_chaos_hook_has_no_foreign_flags():
    text = HOOKS["chaos-plan"].read_text(encoding="utf-8")
    for flag in ("--input", "--schema", "--openapi"):
        assert flag not in text
    assert re.search(r"sub-?agent", text, re.IGNORECASE) is None
    step = section(HOOKS["chaos-plan"], "10. **Run report.**", "\n## ")
    assert "chaos-plan.schema.json" in step and "--run <run_id>" in step and "chaos-plan.json" in step


def test_arazzo_hands_the_openapi_spec_and_shortcut_is_untouched():
    text = HOOKS["arazzo"].read_text(encoding="utf-8")
    assert "openapi_spec" in section(HOOKS["arazzo"], "## Run report", "## Rules")
    assert re.search(r"sub-?agent", text, re.IGNORECASE) is None
    shortcut = OPENAPI / "skills/api-workflows/SKILL.md"
    assert "report:project" not in shortcut.read_text(encoding="utf-8")


def test_requirements_are_unchanged():
    itest = json.loads((ITEST / "requirements.json").read_text(encoding="utf-8"))
    assert [t["name"] for t in itest["tools"]] == ["uv", "git"]
    openapi = json.loads((OPENAPI / "requirements.json").read_text(encoding="utf-8"))
    assert [t["name"] for t in openapi["tools"]] == OPENAPI_TOOLS


def test_architecture_has_three_optional_edges():
    text = (REPO / "docs/ARCHITECTURE.md").read_text(encoding="utf-8")
    for node in ("i_design", "i_chaos", "o_arazzo"):
        assert f'{node} -. "run-end report, optional" .-> r_project' in text


def test_versions():
    want = {"report": "0.1.0", "discover": "2.0.0", "test-integration": "1.4.0", "test-api-workflows": "0.3.0"}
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
    assert "Phases 1 to 3" in itest
    steps = section(HOOKS["chaos-plan"], "2. **Run and inputs.**", "4. **Environment profile.**")
    for skill in ("synthesize", "resilience", "exposure"):
        assert re.search(rf"`discover:{skill}`[^.;]{{0,80}}schema path", steps), skill
