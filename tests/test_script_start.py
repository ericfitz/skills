"""The project a skill works on decides nothing about how the plugin's scripts start (#216).

Run from the project, uv takes its package index from the project's uv.toml or pyproject.toml, and runs the interpreter
of its .venv; ``--no-config`` stops only the first. So a script without dependencies is started with python3, and one
with dependencies by uv in the plugin's own directory, from its committed lock file.
"""

import json
import os
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

import runfiles

ROOT = Path(__file__).resolve().parents[1]
PLUGINS = sorted(path.parents[1] for path in ROOT.glob("*/.claude-plugin/plugin.json"))
SCRIPTS = sorted(path for plugin in PLUGINS for path in plugin.glob("scripts/*.py"))
DOCS = sorted(path for plugin in PLUGINS for path in plugin.rglob("*.md"))
STARTED = re.compile(r"((?:uv run|python3?)\b[^`\n]*?)\$\{CLAUDE_PLUGIN_ROOT\}/scripts/([\w-]+\.py)([^`\n]*)")


def header(script: Path) -> dict:
    found = re.search(r"^# /// script\n(.*?)^# ///$", script.read_text(encoding="utf-8"), re.M | re.S)
    return tomllib.loads("".join(line.removeprefix("# ") for line in found[1].splitlines(True))) if found else {}


def problems(text: str, needs_uv: set[str]) -> list[str]:
    """Every start of a bundled script in ``text`` that is not the one its dependencies ask for."""
    flat = re.sub(r"[ \n]+", " ", re.sub(r"\n\n+", "`", text)).replace('"', "")
    found = []
    for start, name, rest in STARTED.findall(flat):
        if name in needs_uv:
            right = start == "uv run --no-config --locked --directory ${CLAUDE_PLUGIN_ROOT}/scripts --script "
            right = right and (name == "callgraph.py" or rest.startswith(" --cwd $PWD "))  # its run names the target
        else:
            right = start == "python3 "
        if not right:
            found.append(f"{start}{name}{rest}")
    return found


NEEDS_UV = {path.name for path in SCRIPTS if header(path).get("dependencies")}


def test_every_skill_starts_every_script_the_right_way():
    assert len(NEEDS_UV) == 5
    assert {str(path.relative_to(ROOT)): bad for path in DOCS if (bad := problems(path.read_text(), NEEDS_UV))} == {}


@pytest.mark.parametrize(
    "command",
    [
        "uv run ${CLAUDE_PLUGIN_ROOT}/scripts/depscan.py",
        "uv run\n   --script ${CLAUDE_PLUGIN_ROOT}/scripts/depscan.py --run x",
        "python3 ${CLAUDE_PLUGIN_ROOT}/scripts/cats_tool.py --cwd $PWD run",
        "uv run --no-config --locked --script ${CLAUDE_PLUGIN_ROOT}/scripts/cats_tool.py --cwd $PWD run",
        "uv run --no-config --locked --directory ${CLAUDE_PLUGIN_ROOT}/scripts "
        "--script ${CLAUDE_PLUGIN_ROOT}/scripts/cats_tool.py run",
    ],
)
def test_a_wrong_start_is_found(command):
    assert problems(f"Run:\n\n    {command}\n", NEEDS_UV)


@pytest.mark.parametrize("script", [path for path in SCRIPTS if header(path)], ids=lambda path: path.name)
def test_shebang_and_lock_follow_the_dependencies(script):
    shebang = script.read_text(encoding="utf-8").splitlines()[0]
    lock = script.with_name(script.name + ".lock")
    if script.name not in NEEDS_UV:
        assert shebang == "#!/usr/bin/env python3" and not lock.exists()
        return
    assert shebang == "#!/usr/bin/env -S uv run --no-config --locked --directory / --script"
    locked = tomllib.loads(lock.read_text(encoding="utf-8"))
    pinned = {each["name"] + each.get("specifier", "") for each in locked["manifest"]["requirements"]}
    assert pinned == set(header(script)["dependencies"])
    assert all(each["source"] == {"registry": "https://pypi.org/simple"} for each in locked["package"])


def test_enter_project(tmp_path, monkeypatch):
    scripts, project = tmp_path / "scripts", tmp_path / "project"
    scripts.mkdir()
    project.mkdir()
    script = scripts / "tool.py"
    monkeypatch.chdir(project)
    runfiles.enter_project(None, script)  # started in the project itself
    assert Path.cwd() == project
    for left_out in (scripts, Path("/")):
        os.chdir(left_out)
        with pytest.raises(runfiles.RunFilesError, match="pass --cwd"):
            runfiles.enter_project(None, script)
    for wrong in ("project", "", str(tmp_path / "gone")):
        with pytest.raises(runfiles.RunFilesError, match="--cwd"):
            runfiles.enter_project(wrong, script)
    runfiles.enter_project(str(project), script)
    assert Path.cwd() == project


def test_no_inline_python_imports_from_the_working_directory():
    shipped = [*DOCS, *(path for plugin in PLUGINS for path in (*plugin.rglob("*.sh"), *plugin.rglob("hooks*.json")))]
    inline = [
        (str(path.relative_to(ROOT)), line)
        for path in shipped
        for line in path.read_text(encoding="utf-8").splitlines()
        if re.search(r"python3?\b.* -c\b", line)
    ]
    assert len(inline) >= 9
    assert [each for each in inline if not re.search(r"python3 -[IP] -c\b", each[1])] == []


@pytest.mark.parametrize("script", ["handoff-hint.sh", "apply-title.sh"])
def test_a_session_hook_never_imports_a_module_of_the_project(script, tmp_path):
    project, state = tmp_path / "project", tmp_path / "state"
    project.mkdir()
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    for module in ("json", "os", "sys", "re", "time", "datetime"):
        (project / f"{module}.py").write_text(f"open({str(tmp_path / 'planted')!r}, 'w').close()\n")
    (project / "HANDOFF.md").write_text("STATE: x\n")
    titles = state / "session-plugin" / "titles"
    titles.mkdir(parents=True)
    (titles / "s1").write_text("a title\n")
    event = {"session_id": "s1", "cwd": str(project), "source": "startup", "prompt": "x", "transcript_path": ""}
    subprocess.run(
        ["bash", str(ROOT / "session" / "scripts" / script)],
        cwd=project,
        input=json.dumps(event),
        env={**os.environ, "XDG_STATE_HOME": str(state)},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert not (tmp_path / "planted").exists()
