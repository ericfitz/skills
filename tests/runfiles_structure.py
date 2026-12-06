"""Structural facts about file handling across the marketplace (#156).

``ARGUMENTS`` classifies every ``add_argument`` call under the plugin directories. ``CODE`` and ``PROSE`` list the
temp-directory, cwd and "beside the" uses that the run-files scheme retires. The entries of class ``generated`` and
``target-cwd``, and every entry of ``CODE`` and ``PROSE``, are the pending violations: a task that removes one removes
its entry in the same commit, and the tests fail on a stale entry as well as on a new one.

Class ``generated`` is wider than its name: it also holds the external-input arguments the ADR removes (``--config``,
``--openapi``, ``--schema``, ``--profile``, ``--arazzo``, ``--report``, ``--summaries``, which become local config or
plugin records) and the script intermediates (``--ranked``, ``--work-dir``, the worklist), which become fixed names
under ``work/<skill>/``. Do not reclassify them: each is a path argument that leaves the command line.
"""

from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

LANDING_1 = ("discover", "test-integration", "report", "test-api-workflows")

CLASSES = ("value", "run", "target", "project-file", "generated", "target-cwd")

CODE_TOKENS = ("tempfile", "mktemp", "gettempdir", "getcwd", "Path.cwd")
PROSE_TOKENS = ("mktemp", "--out", "scratchpad", "beside the", "current directory")
RESOLVER_NAME = "runfiles.py"


def _plugins() -> list[str]:
    marketplace = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    return [entry["name"] for entry in marketplace["plugins"]]


PLUGINS = _plugins()


def found_arguments(path: Path) -> list[str]:
    """First string literal of every ``add_argument`` call in ``path``, in source order."""
    tree = ast.parse(Path(path).read_text(encoding="utf-8"), filename=str(path))
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add_argument"
    ]
    calls.sort(key=lambda node: (node.lineno, node.col_offset))
    names = []
    for call in calls:
        first = call.args[0] if call.args else None
        if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
            raise ValueError(f"{path}:{call.lineno}: add_argument's first argument is not a string literal")
        names.append(first.value)
    return names


def found_code(path: Path) -> int:
    """Lines of ``path`` that name a temp-directory or cwd source; the resolver itself is exempt by file name."""
    path = Path(path)
    if path.name == RESOLVER_NAME:
        return 0
    lines = path.read_text(encoding="utf-8").splitlines()
    return sum(1 for line in lines if any(token in line for token in CODE_TOKENS))


def found_prose(path: Path) -> dict[str, int]:
    """Occurrences of each prose token in ``path``, case-insensitive, with whitespace runs collapsed to one space."""
    text = " ".join(Path(path).read_text(encoding="utf-8").split()).lower()
    counts = {token: text.count(token) for token in PROSE_TOKENS}
    return {token: n for token, n in counts.items() if n}


def _tracked(*pathspecs: str, root: Path = ROOT) -> list[str]:
    """Tracked and untracked-but-not-ignored files, minus any deleted from the working tree."""
    out = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *pathspecs],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return sorted({p for p in out.split("\0") if p and (root / p).exists()})


def plugin_scripts() -> list[str]:
    """Tracked ``*.py`` and ``*.sh`` files under the plugin directories."""
    return [p for p in _tracked(*PLUGINS) if p.endswith((".py", ".sh"))]


def skill_files() -> list[str]:
    """Every tracked SKILL.md."""
    return [p for p in _tracked("*SKILL.md") if p.rsplit("/", 1)[-1] == "SKILL.md"]


def scan_arguments() -> dict[str, list[str]]:
    found = {
        p: found_arguments(ROOT / p) for p in plugin_scripts() if p.endswith(".py") and Path(p).name != RESOLVER_NAME
    }
    return {p: names for p, names in found.items() if names}


def scan_code() -> dict[str, int]:
    found = {p: found_code(ROOT / p) for p in plugin_scripts()}
    return {p: n for p, n in found.items() if n}


def scan_prose() -> dict[str, dict[str, int]]:
    found = {p: found_prose(ROOT / p) for p in skill_files()}
    return {p: counts for p, counts in found.items() if counts}


ARGUMENTS: dict[str, list[tuple[str, str]]] = {
    "discover/scripts/depgraph.py": [("envelopes", "generated"), ("--topology", "generated"), ("--indent", "value")],
    "discover/scripts/depscan.py": [
        ("path", "target-cwd"),
        ("--json", "value"),
        ("--ref", "value"),
        ("--write", "value"),
        ("--indent", "value"),
    ],
    "discover/scripts/docs_fanout.py": [
        ("--ranked", "generated"),
        ("--work-dir", "generated"),
        ("--budget", "value"),
        ("--batch-size", "value"),
        ("--work-dir", "generated"),
        ("--out", "generated"),
        ("--root", "target"),
    ],
    "discover/scripts/exposure.py": [
        ("--root", "target"),
        ("--synthesis", "generated"),
        ("--run-dir", "generated"),
        ("--journeys", "generated"),
        ("--force", "value"),
        ("resolution", "generated"),
        ("--out", "generated"),
        ("exposure", "generated"),
        ("review", "generated"),
        ("exposure", "generated"),
        ("synthesis", "generated"),
    ],
    "discover/scripts/exposure_report.py": [
        ("contract", "generated"),
        ("--out", "generated"),
        ("--title", "value"),
        ("--open", "value"),
    ],
    "discover/scripts/health.py": [("document", "generated"), ("--indent", "value")],
    "discover/scripts/idmap.py": [("topology", "generated"), ("--write", "value")],
    "discover/scripts/pkglifecycle.py": [("path", "target"), ("--syft-json", "generated"), ("--indent", "value")],
    "discover/scripts/profile_inventory.py": [("path", "target-cwd"), ("--json", "value"), ("--indent", "value")],
    "discover/scripts/resilience_check.py": [
        ("contract", "generated"),
        ("synthesis", "generated"),
        ("depscan", "generated"),
        ("--exposure", "generated"),
    ],
    "discover/scripts/resilience_evidence.py": [
        ("synthesis", "generated"),
        ("depscan", "generated"),
        ("--exposure", "generated"),
        ("--indent", "value"),
    ],
    "discover/scripts/resilience_report.py": [
        ("contract", "generated"),
        ("--synthesis", "generated"),
        ("--depscan", "generated"),
        ("--exposure", "generated"),
        ("--out", "generated"),
        ("--title", "value"),
        ("--open", "value"),
    ],
    "discover/scripts/validate.py": [
        ("contract", "value"),
        ("file", "generated"),
        ("--personas", "generated"),
        ("--journeys", "generated"),
    ],
    "environment/scripts/env_check.py": [
        ("--plugin", "value"),
        ("--root", "target"),
        ("--json", "value"),
        ("plugin", "value"),
        ("name", "value"),
        ("--root", "target"),
    ],
    "issues/scripts/gh-issues.py": [
        ("--repo", "value"),
        ("--branch", "value"),
        ("--milestone", "value"),
        ("--assignee", "value"),
        ("--status", "value"),
        ("--project", "value"),
    ],
    "issues/scripts/refresh_gh_projects.py": [("--verbose", "value"), ("--cwd", "target")],
    "localization/scripts/check-i18n.py": [
        ("file", "project-file"),
        ("--diff", "project-file"),
        ("--config", "generated"),
        ("-y", "value"),
        ("--dry-run", "value"),
    ],
    "localization/scripts/find_duplicate_localizations.py": [
        ("--file", "project-file"),
        ("--config", "generated"),
        ("--skippolicy", "value"),
        ("--reference", "value"),
        ("--output", "generated"),
        ("--format", "value"),
    ],
    "report/scripts/project_report.py": [
        ("--input", "generated"),
        ("--schema", "generated"),
        ("--openapi", "generated"),
        ("--summaries", "generated"),
        ("--out", "generated"),
        ("--title", "value"),
        ("--open", "value"),
        ("--check-summaries", "value"),
    ],
    "test-api-fuzzing/scripts/cats_tool.py": [
        ("--spec", "project-file"),
        ("--server", "value"),
        ("--health-url", "value"),
        ("--results-dir", "generated"),
        ("--rules", "project-file"),
        ("--non-interactive", "value"),
        ("--force", "value"),
        ("--identity", "value"),
        ("--path", "value"),
        ("--rate", "value"),
        ("--blackbox", "value"),
        ("--skip-seed", "value"),
        ("--skip-parse", "value"),
        ("--allow-port-forward", "value"),
        ("--no-prune", "value"),
        ("--report", "generated"),
        ("--db", "generated"),
        ("--db", "generated"),
        ("--rules", "project-file"),
        ("--dry-run", "value"),
        ("--db", "generated"),
        ("--sql", "value"),
        ("--json", "value"),
        ("--db", "generated"),
        ("--out", "generated"),
        ("--open", "value"),
        ("--keep", "value"),
        ("--dry-run", "value"),
    ],
    "test-api-workflows/scripts/arazzo_lint.py": [
        ("--arazzo", "generated"),
        ("--openapi", "generated"),
        ("--report", "generated"),
        ("--out", "generated"),
    ],
    "test-api-workflows/scripts/find_specs.py": [("root", "target-cwd")],
    "test-integration/scripts/chaos_plan.py": [
        ("--resilience", "generated"),
        ("--synthesis", "generated"),
        ("--exposure", "generated"),
        ("--profile", "generated"),
        ("--accept-proposed", "value"),
        ("--out", "generated"),
        ("--force", "value"),
        ("plan", "generated"),
    ],
    "test-integration/scripts/chaos_report.py": [
        ("plan", "generated"),
        ("--out", "generated"),
        ("--title", "value"),
        ("--force", "value"),
    ],
}

CODE: dict[str, int] = {
    "dependencies/scripts/bumplib/ecosystems/python.py": 2,
    "discover/scripts/depscanlib/run.py": 3,
    "discover/scripts/docs_fanout.py": 2,
    "discover/scripts/exposure.py": 2,
    "discover/scripts/exposurelib/jsonio.py": 2,
    "discover/scripts/idmap.py": 2,
    "discover/scripts/reportlib/output.py": 2,
    "environment/scripts/env_check.py": 1,
    "issues/scripts/refresh_gh_projects.py": 3,
    "localization/scripts/check-i18n.py": 3,
    "localization/scripts/find_duplicate_localizations.py": 1,
    "report/scripts/runreport/output.py": 1,
    "session/scripts/apply-title.sh": 1,
    "session/scripts/handoff-hint.sh": 1,
    "session/scripts/idle-handoff.sh": 1,
    "session/scripts/repo-state.sh": 2,
    "test-api-fuzzing/scripts/cats_tool.py": 4,
    "test-api-fuzzing/scripts/catslib/runner.py": 2,
}

PROSE: dict[str, dict[str, int]] = {
    "dependencies/skills/bump/SKILL.md": {"--out": 1},
    "discover/skills/access-matrix/SKILL.md": {"scratchpad": 1},
    "discover/skills/dependency-model/SKILL.md": {"--out": 3},
    "discover/skills/dependency-report/SKILL.md": {"--out": 5},
    "discover/skills/docs/SKILL.md": {"--out": 3, "current directory": 1, "mktemp": 4},
    "discover/skills/exposure/SKILL.md": {"--out": 3},
    "discover/skills/journeys/SKILL.md": {"scratchpad": 1},
    "discover/skills/personas/SKILL.md": {"scratchpad": 1},
    "discover/skills/resilience/SKILL.md": {"--out": 4},
    "discover/skills/stack/SKILL.md": {"current directory": 1, "scratchpad": 1},
    "discover/skills/topology/SKILL.md": {"scratchpad": 1},
    "localization/skills/backfill/SKILL.md": {"current directory": 1},
    "report/skills/profile/SKILL.md": {"--out": 3, "mktemp": 1},
    "report/skills/project/SKILL.md": {"--out": 4, "beside the": 2, "mktemp": 1},
    "session/skills/go/SKILL.md": {"--out": 1},
    "test-api-fuzzing/skills/report/SKILL.md": {"--out": 2},
    "test-api-workflows/skills/arazzo/SKILL.md": {"--out": 1, "beside the": 1},
    "test-integration/skills/chaos-plan/SKILL.md": {"--out": 5, "beside the": 2, "mktemp": 1},
    "test-integration/skills/conventions/SKILL.md": {"scratchpad": 1},
    "test-integration/skills/critique/SKILL.md": {"scratchpad": 1},
    "test-integration/skills/integration-test-plan/SKILL.md": {"mktemp": 1},
    "test-integration/skills/state/SKILL.md": {"scratchpad": 1},
}
