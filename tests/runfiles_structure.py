"""Structural facts about file handling across the marketplace (#156).

``ARGUMENTS`` classifies every ``add_argument`` call under the plugin directories. ``scan_code`` and ``scan_prose``
find the temp-directory, cwd and "beside the" uses that the run-files scheme retires; the tests require both to find
nothing, so no table of pending violations exists. The scans are token scans: a path read from ``sys.argv`` by hand,
a relative-path write, or ``PWD`` (which the session scripts use legitimately) is not caught, and only ``*.py`` and
``*.sh`` scripts are scanned. The classes are ``value``, ``run``, ``target`` and
``project-file``: a path argument that leaves the command line has no class to be filed under.
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

LANDING_1 = ("discover", "test-integration", "report", "test-api-workflows")
LANDING_2 = ("test-api-fuzzing",)
LANDING_3 = ("localization", "environment", "dependencies", "issues", "session", "git")

CLASSES = ("value", "run", "target", "project-file")

CODE_TOKENS = (
    "tempfile",
    "mktemp",
    "gettempdir",
    "getcwd",
    "Path.cwd",
    "/tmp",
    "TMPDIR",
    'Path(".")',
    "Path('.')",
    "Path()",
    "os.curdir",
)
PROSE_TOKENS = ("mktemp", "--out", "scratchpad", "beside the", "current directory", "/tmp/", "$tmpdir", "-o <path>")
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


def found_argv(path: Path) -> bool:
    """True when ``path`` reads ``sys.argv`` (an attribute access on ``sys`` or an ``import sys as s`` alias, or
    ``from sys import argv``)."""
    tree = ast.parse(Path(path).read_text(encoding="utf-8"), filename=str(path))
    modules = {"sys"} | {
        a.asname for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names if a.name == "sys" and a.asname
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "argv" and isinstance(node.value, ast.Name):
            if node.value.id in modules:
                return True
        elif isinstance(node, ast.ImportFrom) and node.module == "sys" and any(a.name == "argv" for a in node.names):
            return True
    return False


def _is_runfiles_call(node: ast.AST) -> bool:
    """``importlib.import_module("runfiles")``, ``import_module("runfiles")`` or ``__import__("runfiles")``."""
    if not isinstance(node, ast.Call):
        return False
    if node.args:
        first = node.args[0]
    else:
        named = [k.value for k in node.keywords if k.arg == "name"]
        if not named:
            return False
        first = named[0]
    if not (isinstance(first, ast.Constant) and first.value == "runfiles"):
        return False
    func = node.func
    if isinstance(func, ast.Name):
        return func.id in ("import_module", "__import__")
    return isinstance(func, ast.Attribute) and func.attr == "import_module"


def _imported_modules(path: Path, tree: ast.AST) -> list[tuple[int, list[str]]]:
    """One ``(relative level, dotted name parts)`` per module ``path`` may import; a ``from pkg import name`` also
    yields ``pkg.name`` because ``name`` may itself be a module."""
    found: list[tuple[int, list[str]]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((0, a.name.split(".")) for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module.split(".") if node.module else []
            found.append((node.level, base))
            found.extend((node.level, [*base, a.name]) for a in node.names if a.name != "*")
    return found


def _module_files(path: Path, level: int, parts: list[str], root: Path) -> list[Path]:
    """The files a module reference could name: relative to ``path``'s directory for a relative import, else to
    that directory and each ancestor below ``root`` (a script's directory is on ``sys.path``)."""
    if not parts:
        return []
    if level:
        ups = path.parent.parents
        bases = [path.parent] if level == 1 else ups[level - 2 : level - 1]
    else:
        bases = [d for d in path.parent.parents if d != root and root in d.parents] + [path.parent]
    out = []
    for base in bases:
        target = base.joinpath(*parts) if parts else base
        out += [target.with_suffix(".py"), target / "__init__.py"]
    return [f for f in out if f.is_file()]


def uses_runfiles(path: Path, root: Path = ROOT, _seen: set[Path] | None = None) -> bool:
    """True when ``path`` reaches the resolver: ``import runfiles``, ``from runfiles import``, a relative import of
    it, ``importlib.import_module("runfiles")`` or ``__import__("runfiles")`` with a literal (positional or ``name=``);
    a Python module of the same tree that itself does (followed with a visited set, so an import cycle ends); or a
    ``.sh`` with a non-comment line that names ``runfiles.py``. A mention in a string or a comment is not a use."""
    path = Path(path).resolve()
    root = Path(root).resolve()
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".sh":
        return any("runfiles.py" in line for line in text.splitlines() if not line.lstrip().startswith("#"))
    seen = set() if _seen is None else _seen
    if path in seen:
        return False
    seen.add(path)
    tree = ast.parse(text, filename=str(path))
    if any(_is_runfiles_call(node) for node in ast.walk(tree)):
        return True
    for level, parts in _imported_modules(path, tree):
        if parts and (parts[-1] == "runfiles" or parts[0] == "runfiles"):
            return True
        for module in _module_files(path, level, parts, root):
            if module.name != "runfiles.py" and uses_runfiles(module, root, seen):
                return True
    return False


def subparser_names(path: Path) -> list[str]:
    """First string literal of every ``add_parser`` call in ``path``, in source order; a call whose first argument
    is not a literal raises ``ValueError`` naming the file and line."""
    tree = ast.parse(Path(path).read_text(encoding="utf-8"), filename=str(path))
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add_parser"
    ]
    calls.sort(key=lambda node: (node.lineno, node.col_offset))
    names = []
    for call in calls:
        first = call.args[0] if call.args else None
        if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
            raise ValueError(f"{path}:{call.lineno}: add_parser's first argument is not a string literal")
        names.append(first.value)
    return names


def diff_arguments(found: dict[str, list[str]], table: dict[str, list[tuple[str, str]]]) -> list[str]:
    """One line per script whose found arguments differ from the table's, in order; empty when they match."""
    problems = []
    for path in sorted(set(found) | set(table)):
        have = found.get(path, [])
        want = [name for name, _ in table.get(path, [])]
        if have != want:
            added = [n for n in have if n not in want]
            removed = [n for n in want if n not in have]
            problems.append(f"{path}: new {added}, gone {removed}, found {have}, table {want}")
    return problems


def found_code(path: Path) -> int:
    """Lines of ``path`` that name a temp-directory or cwd source; the resolver itself is exempt by file name."""
    path = Path(path)
    if path.name == RESOLVER_NAME:
        return 0
    lines = path.read_text(encoding="utf-8").splitlines()
    return sum(1 for line in lines if any(token in line for token in CODE_TOKENS))


def _count_token(text: str, token: str) -> int:
    """A flag token (``--out``) matches as a whole flag, so ``--outdated`` and ``--output`` are not hits."""
    if token.startswith("--"):
        return len(re.findall(re.escape(token) + r"(?![a-z0-9])", text))
    return text.count(token)


def found_prose(path: Path) -> dict[str, int]:
    """Occurrences of each prose token in ``path``, case-insensitive, with whitespace runs collapsed to one space."""
    text = " ".join(Path(path).read_text(encoding="utf-8").split()).lower()
    counts = {token: _count_token(text, token) for token in PROSE_TOKENS}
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


def runfiles_scan_scripts() -> list[str]:
    """Tracked ``*.py`` and ``*.sh`` files under the plugin directories and the top-level ``scripts/``."""
    return sorted({*plugin_scripts(), *(p for p in _tracked("scripts") if p.endswith((".py", ".sh")))})


def entry_scripts(paths: list[str]) -> list[str]:
    """The repository-relative paths in ``paths`` that sit directly in a ``scripts`` directory; two scripts with one
    file name in two plugins stay two entries."""
    return sorted(p for p in paths if Path(p).parent.name == "scripts")


def skill_files() -> list[str]:
    """Every tracked SKILL.md."""
    return [p for p in _tracked("*SKILL.md") if p.rsplit("/", 1)[-1] == "SKILL.md"]


def scan_arguments() -> dict[str, list[str]]:
    found = {
        p: found_arguments(ROOT / p) for p in plugin_scripts() if p.endswith(".py") and Path(p).name != RESOLVER_NAME
    }
    return {p: names for p, names in found.items() if names}


def scan_argv() -> list[str]:
    """Scripts that read ``sys.argv`` yet define no ``add_argument`` and are not in ``ARGV_BY_HAND``."""
    return [
        p
        for p in plugin_scripts()
        if p.endswith(".py")
        and Path(p).name != RESOLVER_NAME
        and found_argv(ROOT / p)
        and not found_arguments(ROOT / p)
        and p not in ARGV_BY_HAND
    ]


def scan_code() -> dict[str, int]:
    found = {p: found_code(ROOT / p) for p in plugin_scripts()}
    return {p: n for p, n in found.items() if n}


def scan_prose() -> dict[str, dict[str, int]]:
    found = {p: found_prose(ROOT / p) for p in skill_files()}
    return {p: counts for p, counts in found.items() if counts}


# Scripts that read sys.argv without argparse: a hand-parsed flag is invisible to ARGUMENTS, so each needs a reason.
ARGV_BY_HAND = {
    "dependencies/scripts/bump.py": "axis/name/verb dispatch; --root is the only flag and is a target",
}

ARGUMENTS: dict[str, list[tuple[str, str]]] = {
    "git/scripts/cleanup.py": [("--target", "value"), ("--apply", "value"), ("--remote", "value")],
    "discover/scripts/depgraph.py": [("--run", "run"), ("--indent", "value")],
    "discover/scripts/depscan.py": [
        ("path", "target"),
        ("--json", "value"),
        ("--run", "run"),
        ("--force", "value"),
        ("--indent", "value"),
    ],
    "discover/scripts/docs_fanout.py": [
        ("--run", "run"),
        ("--budget", "value"),
        ("--batch-size", "value"),
        ("--run", "run"),
        ("--force", "value"),
    ],
    "discover/scripts/exposure.py": [
        ("--run", "run"),
        ("--force", "value"),
        ("--run", "run"),
        ("--force", "value"),
        ("--run", "run"),
        ("--run", "run"),
    ],
    "discover/scripts/exposure_report.py": [("--run", "run"), ("--title", "value"), ("--open", "value")],
    "discover/scripts/health.py": [("--run", "run"), ("--indent", "value")],
    "discover/scripts/idmap.py": [("--run", "run"), ("--force", "value")],
    "discover/scripts/pkggraph.py": [("--run", "run")],
    "discover/scripts/pkglifecycle.py": [("--run", "run"), ("--indent", "value")],
    "discover/scripts/profile_inventory.py": [("path", "target"), ("--json", "value"), ("--indent", "value")],
    "discover/scripts/resilience_check.py": [("--run", "run")],
    "discover/scripts/resilience_evidence.py": [("--run", "run"), ("--indent", "value")],
    "discover/scripts/resilience_report.py": [("--run", "run"), ("--title", "value"), ("--open", "value")],
    "discover/scripts/validate.py": [("contract", "value"), ("key", "value"), ("--run", "run")],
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
        ("--run", "run"),
        ("-y", "value"),
        ("--dry-run", "value"),
    ],
    "localization/scripts/find_duplicate_localizations.py": [
        ("--file", "project-file"),
        ("--run", "run"),
        ("--force", "value"),
        ("--skippolicy", "value"),
        ("--reference", "value"),
        ("--format", "value"),
    ],
    "report/scripts/project_report.py": [
        ("target", "target"),
        ("--run", "run"),
        ("--title", "value"),
        ("--open", "value"),
        ("--check-summaries", "value"),
    ],
    "test-api-fuzzing/scripts/cats_tool.py": [
        ("--spec", "project-file"),
        ("--server", "value"),
        ("--health-url", "value"),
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
        ("--run", "run"),
        ("--run", "run"),
        ("--draft", "value"),
        ("--dry-run", "value"),
        ("--run", "run"),
        ("--sql", "value"),
        ("--json", "value"),
        ("--run", "run"),
        ("--open", "value"),
        ("--keep", "value"),
        ("--dry-run", "value"),
    ],
    "test-api-workflows/scripts/arazzo_lint.py": [("target", "target"), ("--run", "run"), ("--force", "value")],
    "test-api-workflows/scripts/find_specs.py": [("root", "target")],
    "test-integration/scripts/chaos_plan.py": [
        ("target", "target"),
        ("--run", "run"),
        ("--profile", "value"),
        ("--accept-proposed", "value"),
        ("--force", "value"),
        ("target", "target"),
        ("--run", "run"),
    ],
    "test-integration/scripts/chaos_report.py": [
        ("target", "target"),
        ("--run", "run"),
        ("--title", "value"),
        ("--force", "value"),
    ],
}
