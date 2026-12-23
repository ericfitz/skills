"""What each first-party file imports or declares, and which component holds it.

Source files and manifests are linked to the packages that the governing
profiles pin. A name that is unpinned, pinned at several versions or possibly
first-party gives no edge.
"""

import ast
import posixpath
import re
import sys
import warnings
from collections import Counter
from pathlib import Path

from pkglifecycle import _GO_REQUIRE, _package_json, _pyproject
from repowalk import read_text

from depscanlib.pathclass import classify_path
from depscanlib.source import SOURCE_LANGUAGES
from pkggraphlib.packages import Package, Profile, match_key

# source language (SOURCE_LANGUAGES) -> profile ecosystem
_ECOSYSTEM = {"python": "python", "go": "go", "ts": "node", "js": "node"}
_MANIFESTS = {"pyproject.toml": "python", "package.json": "node", "go.mod": "go"}

_GO_IMPORT = re.compile(r'\s*import\s+(?:[\w.]+\s+)?"([^"]+)"')
_GO_BLOCK = re.compile(r"\s*import\s*\(\s*(?://.*)?$")
_GO_BLOCK_LINE = re.compile(r'\s*(?:[\w.]+\s+)?"([^"]+)"')
_GO_DIRECTIVE_BLOCK = re.compile(r"\s*(\w+)\s*\(")
_JS_IMPORT = re.compile(
    r"""(?:^\s*(?:(?:import|export)\b[^'"]*?\bfrom|\}\s*from|import)\s*"""  # static forms
    r"""|(?<![\w$.])(?:import|require)\s*\(\s*)"""  # import('x'), require('x')
    r"""['"]([^'"]+)['"]"""
)
_DEPENDENCY_KEY = re.compile(r'"(?:dependencies|devDependencies|optionalDependencies)"\s*:')


def _python_imports(text: str) -> list[tuple[str, int]]:
    with warnings.catch_warnings(action="ignore"):  # the scanned code's warnings are not ours to print
        tree = ast.parse(text.removeprefix("\ufeff"))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [(alias.name, node.lineno) for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level:
            found.append((node.module, node.lineno))
    stdlib = sys.stdlib_module_names
    return sorted((pair for pair in found if pair[0].split(".")[0] not in stdlib), key=lambda pair: pair[1])


def _go_imports(text: str) -> list[tuple[str, int]]:
    found = []
    in_block = False
    for number, line in enumerate(text.splitlines(), 1):
        if in_block:
            match = _GO_BLOCK_LINE.match(line)
            in_block = not line.lstrip().startswith(")")
        else:
            match = _GO_IMPORT.match(line)
            in_block = bool(_GO_BLOCK.match(line))
        # A first element without a dot is the standard library.
        if match and "." in match.group(1).split("/")[0]:
            found.append((match.group(1), number))
    return found


def _js_imports(text: str) -> list[tuple[str, int]]:
    return [
        (specifier, number)
        for number, line in enumerate(text.splitlines(), 1)
        if not line.lstrip().startswith(("//", "*"))
        for specifier in _JS_IMPORT.findall(line)
        if not specifier.startswith((".", "/", "node:"))
    ]


def read_imports(text: str, language: str) -> list[tuple[str, int]]:
    """Absolute specifiers as written, with their line; standard library, relative and `node:` ones are left out."""
    reader = {"python": _python_imports, "go": _go_imports}.get(language, _js_imports)
    return reader(text)


def governing(path: str, profiles: dict[str, Profile], ecosystem: str) -> list[Profile]:
    """The ecosystem's profiles in the nearest ancestor directory of `path` that has any."""
    directory = path
    while directory:
        directory = posixpath.dirname(directory)
        found = [
            p for i, p in sorted(profiles.items()) if p.ecosystem == ecosystem and posixpath.dirname(i) == directory
        ]
        if found:
            return found
    return []


def _python_modules(paths: list[str]) -> set[tuple[str, str]]:
    """(directory, name) for every `name.py` and every directory `name/` holding a .py file."""
    found = set()
    for path in paths:
        if path.endswith(".py"):
            parts = path.removesuffix(".py").split("/")
            found.update(("/".join(parts[:i]), part) for i, part in enumerate(parts))
    return found


def _go_module(path: str, profile: Profile) -> str:
    """The longest module path the profile pins that prefixes the import path, else the import path."""
    parts = path.split("/")
    prefixes = ("/".join(parts[:end]) for end in range(len(parts), 0, -1))
    return next((prefix for prefix in prefixes if prefix in profile.packages), path)


def _declarations(root: Path, path: str):
    """Yield (name, line or None) for every direct dependency the manifest declares."""
    manifest = posixpath.basename(path)
    text = read_text(root, path)
    if manifest == "go.mod":
        block = "require"
        for number, line in enumerate(text.splitlines(), 1):
            opened = _GO_DIRECTIVE_BLOCK.match(line)
            if opened:
                block = opened.group(1)
            elif line.lstrip().startswith(")"):
                block = "require"
            found = _GO_REQUIRE.match(line)
            if found and block == "require" and "// indirect" not in line:
                yield found.group(1), number
        return
    names = {}
    (_pyproject if manifest == "pyproject.toml" else _package_json)(root / path, names)
    start = 0
    if manifest == "package.json":
        key = _DEPENDENCY_KEY.search(text)
        start = key.start() if key else len(text)
    for name in names:
        # The parsers lowercase names; the cited text has the name as written.
        cited = (
            rf'"({re.escape(name)})"\s*:' if manifest == "package.json" else rf"""["']({re.escape(name)})(?![\w.-])"""
        )
        found = re.compile(cited, re.IGNORECASE).search(text, start)
        if found:
            yield found.group(1), text.count("\n", 0, found.start()) + 1
        else:
            yield name, None


def trace(root: Path, paths: list[str], profiles: dict[str, Profile]) -> tuple[list[dict], Counter]:
    """`imports` and `declares` edges, and counts of `unmatched:<language>` imports and `unparsed` files."""
    modules = _python_modules(paths)
    anywhere = {name for _, name in modules}
    own_modules = [p.own_name for p in profiles.values() if p.ecosystem == "go" and p.own_name]
    lines = {}  # (file, package id, kind, profile) -> line numbers
    counts = Counter()

    def link(path: str, package: Package, kind: str, profile: Profile, line: int | None):
        lines.setdefault((f"file:{path}", package.id, kind, profile.id), set()).add(line)

    for path in paths:
        language = SOURCE_LANGUAGES.get(posixpath.splitext(path)[1].lower())
        manifest = _MANIFESTS.get(posixpath.basename(path))
        if not (language or manifest):
            continue
        path_class = classify_path(root, path)

        if manifest and path_class not in ("vendored", "generated"):
            candidates = governing(path, profiles, manifest)
            for name, line in _declarations(root, path) if candidates else ():
                for profile in candidates:
                    package = profile.only(name)
                    if package:
                        link(path, package, "declares", profile, line)

        if not (language and path_class in ("first-party", "test")):
            continue
        try:
            imports = read_imports(read_text(root, path), language)
        except (SyntaxError, ValueError):
            counts["unparsed"] += 1
            continue
        ecosystem = _ECOSYSTEM[language]
        candidates = governing(path, profiles, ecosystem)
        unmatched = set()
        for specifier, line in imports:
            name, shadowed = specifier, False
            if language == "go":
                if any(specifier == own or specifier.startswith(f"{own}/") for own in own_modules):
                    continue
            elif language == "python":
                name = specifier.split(".")[0]
                if not any(match_key(ecosystem, name) in p.packages for p in candidates) and name in anywhere:
                    continue  # first-party
                shadowed = any((at, name) in modules for at in (posixpath.dirname(path), "", "src"))
            else:
                name = "/".join(specifier.split("/")[: 2 if specifier.startswith("@") else 1])
            matched = False
            for profile in [] if shadowed else candidates:
                package = profile.only(_go_module(name, profile) if language == "go" else name)
                if package:
                    link(path, package, "imports", profile, line)
                    matched = True
            if not matched:
                unmatched.add(name)
        if unmatched:
            counts[f"unmatched:{language}"] += len(unmatched)

    edges = [
        {
            "from": source,
            "to": target,
            "kind": kind,
            "profile": profile,
            # A line of None stands alone: a manifest that does not show where it declares the name.
            "evidence": [
                f"{source.removeprefix('file:')}:{n}" if n else source.removeprefix("file:")
                for n in sorted(at, key=lambda n: n or 0)
            ],
        }
        for (source, target, kind, profile), at in sorted(lines.items())
    ]
    return edges, counts


def _evidence_order(entry: str) -> tuple[str, int]:
    path, line = re.match(r"(.*?)(?::(\d+))?$", entry).groups()
    return path, int(line or 0)


def contain(files: list[str], components: list[dict]) -> tuple[list[dict], int]:
    """`contains` edges from the component with evidence nearest above each file, and how many files have none."""
    at = {}  # directory -> {component id: evidence entries}
    for component in components:
        for entry in component.get("evidence") or []:
            at.setdefault(posixpath.dirname(entry), {}).setdefault(component["id"], set()).add(entry)
    edges, outside = [], 0
    for path in sorted(files):
        directory = posixpath.dirname(path)
        while directory and directory not in at:
            directory = posixpath.dirname(directory)
        holders = at.get(directory, {})
        if len(holders) != 1:
            outside += 1
            continue
        [(component, entries)] = holders.items()
        evidence = sorted(entries, key=_evidence_order)
        edges.append({"from": component, "to": f"file:{path}", "kind": "contains", "evidence": evidence})
    return sorted(edges, key=lambda e: (e["from"], e["to"])), outside
