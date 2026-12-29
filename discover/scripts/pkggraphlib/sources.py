"""What each first-party file imports or declares, and which component holds it.

Source files and manifests are linked to the packages that the governing
profiles pin. A name that is unpinned, pinned at several versions or possibly
first-party gives no edge.
"""

import ast
import json
import posixpath
import re
import sys
import warnings
from collections import Counter
from pathlib import Path

from depscanlib.pathclass import classify_path
from depscanlib.source import SOURCE_LANGUAGES
from pkggraphlib.manifests import _GO_REQUIRE, MANIFESTS, _as_dict
from pkggraphlib.packages import Package, Profile, match_key, read_capped

# source language (SOURCE_LANGUAGES) -> profile ecosystem
_ECOSYSTEM = {"python": "python", "go": "go", "ts": "node", "js": "node"}
_MANIFESTS = {"pyproject.toml": "python", "Pipfile": "python", "package.json": "node", "go.mod": "go"}

# Space and `;`, comments, a string, a word (a dot import's `.` too), a parenthesis.
_GO_TOKEN = re.compile(r'[\s;]+|//[^\n]*|/\*.*?(?:\*/|\Z)|"[^"\n]*"|`[^`]*`|[\w.]+|[()]', re.DOTALL)
_GO_DIRECTIVE_BLOCK = re.compile(r"\s*(\w+)\s*\(")
_JS_IMPORT = re.compile(
    r"""(?:^\s*(?:(?:import|export)\b[^'"]*?\bfrom|\}\s*from|import)\s*"""  # static forms
    r"""|(?<![\w$.])(?:import|require)\s*\(\s*)"""  # import('x'), require('x')
    r"""['"]([^'"]+)['"]"""
)
_NODE_DEPENDENCIES = re.compile(r'"(?:d|devD|optionalD|peerD)ependencies"\s*:\s*\{([^}]*)')
_NODE_NAME = re.compile(r'"([^"]+)"\s*:')
_TOML_HEADER = re.compile(r"\s*\[\[?([^\[\]\"']+)\]\]?\s*(?:#.*)?$")
_TOML_KEY = re.compile(r"\s*([\w-]+)\s*=(?!=)")
_PIPFILE_KEY = re.compile(r"""\s*["']?([\w.-]+)["']?\s*=""")
# The name a string starts with; a comment, a key and the group an include-group names are matched without one.
_TOML_NAME = re.compile(
    r"""#.*|include-group\s*=\s*(?:"[^"]*"|'[^']*')|(?:"[^"]*"|'[^']*')\s*=(?!=)"""
    r"""|"\s*([\w.-]+)[^"]*"|'\s*([\w.-]+)[^']*'"""
)

_TS_CONFIG = re.compile(r"[tj]sconfig(?:\..+)?\.json")
_JSON_COMMENT = re.compile(r'("(?:\\.|[^"\\])*(?:"|\Z))|//[^\n]*|/\*.*?(?:\*/|\Z)', re.DOTALL)
_JSON_TRAILING_COMMA = re.compile(r'("(?:\\.|[^"\\])*(?:"|\Z))|,(?=\s*[}\]])')
_NODE_BUILTIN = re.compile(
    r"assert|async_hooks|buffer|child_process|cluster|console|constants|crypto|dgram|diagnostics_channel|dns|domain"
    r"|events|fs|http|http2|https|inspector|module|net|os|path|perf_hooks|process|punycode|querystring|readline|repl"
    r"|stream|string_decoder|sys|timers|tls|trace_events|tty|url|util|v8|vm|wasi|worker_threads|zlib"
)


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
    """Reads the package clause and the import declarations, which Go requires first, and stops at anything else."""
    text = text.removeprefix("\ufeff")
    found = []
    number, position = 1, 0
    clause = importing = block = False
    while match := _GO_TOKEN.match(text, position):
        token, position = match.group(), match.end()
        if token[0].isspace() or token[0] in ";/":
            pass
        elif clause:
            clause = False  # the package's name
        elif token in ("package", "import"):
            clause, importing = token == "package", token == "import"
        elif not importing:
            break
        elif token[0] in '"`':
            # A first element without a dot is the standard library.
            if "." in token[1:-1].split("/")[0]:
                found.append((token[1:-1], number))
            importing = block
        elif token in "()":
            importing = block = token == "("
        number += token.count("\n")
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


def _pinned_name(name: str, profile: Profile) -> str:
    """The name to look up: for Go, the longest module path the profile pins that prefixes the import path."""
    if profile.ecosystem != "go":
        return match_key(profile.ecosystem, name)
    parts = name.split("/")
    prefixes = ("/".join(parts[:end]) for end in range(len(parts), 0, -1))
    return next((prefix for prefix in prefixes if prefix in profile.packages), name)


def _pinned(name: str, profiles: list[Profile]) -> bool:
    return any(_pinned_name(name, profile) in profile.packages for profile in profiles)


def _node_names(text: str):
    """Yield (name, line) for the keys of package.json's dependency objects."""
    number, position = 1, 0
    for block in _NODE_DEPENDENCIES.finditer(text):
        for name in _NODE_NAME.finditer(text, block.start(1), block.end(1)):
            number += text.count("\n", position, name.start())
            position = name.start()
            yield name.group(1), number


def _python_names(text: str):
    """Yield (name, line) for the quoted names in pyproject.toml's PEP 621 and PEP 735 dependency arrays, and for
    the keys of a Pipfile's two package tables."""
    table = key = None
    for number, line in enumerate(text.splitlines(), 1):
        if header := _TOML_HEADER.match(line):
            table, key = header.group(1).strip(), None
        elif found := _TOML_KEY.match(line):
            key = found.group(1)
        if table in ("project.optional-dependencies", "dependency-groups") or (table, key) == (
            "project",
            "dependencies",
        ):
            yield from ((a or b, number) for a, b in _TOML_NAME.findall(line) if a or b)
        elif table in ("packages", "dev-packages") and (entry := _PIPFILE_KEY.match(line)):
            yield entry.group(1), number


def _declarations(path: str, text: str):
    """Yield (name, line or None) for every direct dependency the manifest declares."""
    manifest = posixpath.basename(path)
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
    MANIFESTS[manifest](text, names)
    # The parsers lowercase names; the cited text has the name as written.
    cited = {}
    for name, line in (_node_names if manifest == "package.json" else _python_names)(text):
        cited.setdefault(name.lower(), (name, line))
    for name in names:
        yield cited.get(name, (name, None))


def _aliases(root: Path, paths: list[str], counts: Counter) -> list[tuple[str, str, str]]:
    """(directory, prefix, suffix) of every tsconfig or jsconfig `paths` pattern that maps to the repo's own files.

    `*` alone is left out: it is a fallback for every package. An exact pattern has suffix None.
    A config that is too large or does not parse adds to `counts["unparsed"]`.
    """
    found = []
    for path in paths:
        if not _TS_CONFIG.fullmatch(posixpath.basename(path)):
            continue
        text = read_capped(root, path) or ""
        for pattern in (_JSON_COMMENT, _JSON_TRAILING_COMMA):
            text = pattern.sub(lambda m: m.group(1) or "", text)
        try:
            options = _as_dict(_as_dict(json.loads(text)).get("compilerOptions"))
        except (ValueError, RecursionError):
            counts["unparsed"] += 1
            continue
        for alias, targets in _as_dict(options.get("paths")).items():
            prefix, star, suffix = alias.partition("*")
            if (prefix or suffix) and "node_modules" not in str(targets):
                found.append((posixpath.dirname(path), prefix, suffix if star else None))
    return found


def _aliased(path: str, specifier: str, aliases: list[tuple[str, str, str]]) -> bool:
    """Whether a config in a directory above `path` maps the specifier to a file of the repo."""
    return any(
        (not directory or path.startswith(f"{directory}/"))
        and (specifier == prefix if suffix is None else specifier.startswith(prefix) and specifier.endswith(suffix))
        for directory, prefix, suffix in aliases
    )


def trace(root: Path, paths: list[str], profiles: dict[str, Profile]) -> tuple[list[dict], Counter]:
    """`imports` and `declares` edges, and counts: `unparsed` files, and per language the imported names that
    gave no edge, `elsewhere:<language>` when only a profile that does not govern the file pins it, else
    `unmatched:<language>`."""
    counts = Counter()
    aliases = _aliases(root, paths, counts)
    modules = _python_modules(paths)
    anywhere = {name for _, name in modules}
    own_modules = [name for p in profiles.values() if p.ecosystem == "go" for name in p.own]
    lines = {}  # (file, package id, kind, profile) -> line numbers

    def link(path: str, package: Package, kind: str, profile: Profile, line: int | None):
        lines.setdefault((f"file:{path}", package.id, kind, profile.id), set()).add(line)

    for path in paths:
        language = SOURCE_LANGUAGES.get(posixpath.splitext(path)[1].lower())
        manifest = _MANIFESTS.get(posixpath.basename(path))
        if not (language or manifest):
            continue
        path_class = classify_path(root, path)
        if path_class in ("vendored", "generated"):
            continue
        text = read_capped(root, path)
        if text is None:
            counts["unparsed"] += 1
            continue

        if manifest:
            candidates = governing(path, profiles, manifest)
            for name, line in _declarations(path, text) if candidates else ():
                for profile in candidates:
                    package = profile.resolve(path, name)
                    if package:
                        link(path, package, "declares", profile, line)

        if not (language and path_class in ("first-party", "test")):
            continue
        try:
            imports = read_imports(text, language)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            counts["unparsed"] += 1
            continue
        ecosystem = _ECOSYSTEM[language]
        candidates = governing(path, profiles, ecosystem)
        others = [p for p in profiles.values() if p.ecosystem == ecosystem and p not in candidates]
        missed = {}  # name -> why it gave no edge
        for specifier, line in imports:
            name, shadowed = specifier, False
            if language == "go":
                if any(specifier == own or specifier.startswith(f"{own}/") for own in own_modules):
                    continue
            elif language == "python":
                name = specifier.split(".")[0]
                if not _pinned(name, candidates) and name in anywhere:
                    continue  # first-party
                shadowed = any((at, name) in modules for at in (posixpath.dirname(path), "", "src"))
            else:
                if _aliased(path, specifier, aliases):
                    continue  # first-party
                name = "/".join(specifier.split("/")[: 2 if specifier.startswith("@") else 1])
                if any(name in p.own for p in candidates):
                    continue  # a workspace package of the repository
            matched = False
            for profile in [] if shadowed else candidates:
                package = profile.resolve(path, _pinned_name(name, profile))
                if package:
                    link(path, package, "imports", profile, line)
                    matched = True
            if matched or (ecosystem == "node" and _NODE_BUILTIN.fullmatch(name)):
                continue
            elsewhere = not _pinned(name, candidates) and _pinned(name, others)
            missed[name] = "elsewhere" if elsewhere else "unmatched"
        for reason in missed.values():
            counts[f"{reason}:{language}"] += 1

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


def contain(files: list[str], components: list[dict]) -> tuple[list[dict], int, int]:
    """`contains` edges from each component with evidence nearest above a file, how many files have none and several.

    Evidence at the repo root (a Dockerfile, a server.js) says nothing about the directories below it, so with
    several components it holds only the files it cites; an only component holds the whole tree.
    shortcut: a directory several components share counts whole for each, so one may be given a library only
    another uses; follow first-party imports from the cited files when that misleads a reader.
    """
    at = {}  # directory -> {component id: evidence entries}
    for component in components:
        for entry in component.get("evidence") or []:
            place = posixpath.dirname(entry) or ("" if len(components) == 1 else re.sub(r":\d+(-\d+)?$", "", entry))
            at.setdefault(place, {}).setdefault(component["id"], set()).add(entry)
    edges, outside, shared = [], 0, 0
    for path in sorted(files):
        place = path
        while place and place not in at:
            place = posixpath.dirname(place)
        holders = at.get(place, {})
        outside += not holders
        shared += len(holders) > 1
        for component, entries in holders.items():
            edges.append({"from": component, "to": f"file:{path}", "kind": "contains", "evidence": sorted(entries)})
    return sorted(edges, key=lambda e: (e["from"], e["to"])), outside, shared
