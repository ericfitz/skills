"""The declared dependencies of each manifest, {lowercased name: build|run}, read from its text.

A development extra of pyproject.toml is build, like a dependency group; a name that is also run stays run."""

import json
import re
import tomllib

BUILD, RUN = "build", "run"
# Extras that hold development tools, compared in lowercase. No name has a separator, so "_" and "." need no folding.
_DEVELOPMENT_EXTRAS = {"dev", "develop", "development", "test", "tests", "testing", "lint", "docs", "typing"}

# Strip from the first specifier on: "pyyaml>=6.0" -> "pyyaml", "requests[socks]" -> "requests", "a @ https://..." ->
# "a". Free text and a bare URL or address are left whole, so they are no package name.
_SPECIFIER = re.compile(r"(?:[<>=!~\[;(]|(?<=.)@(?=\s*[\w+.-]+://)).*$", re.DOTALL)


def _name(raw):
    return _SPECIFIER.sub("", str(raw)).strip().lower()


def _as_dict(value):
    # A TOML table always has string keys, so once a value is confirmed to be
    # a dict, iterating its keys is safe. Spec-invalid shapes (a table
    # redefined as a string, or as an array of tables) fall back to {}
    # instead of raising further down.
    return value if isinstance(value, dict) else {}


def _as_list(value):
    # A dependency array is spec-valid only as a list. A spec-invalid shape
    # (an int, or a bare string -- which iterates as individual characters
    # rather than raising) must not silently produce garbage roots; fall
    # back to [] the same way _as_dict falls back to {}.
    return value if isinstance(value, list) else []


def _requirements(value):
    # A PEP 735 `{include-group = ...}` table is no requirement.
    return [dep for dep in _as_list(value) if isinstance(dep, str)]


def _load_toml(text):
    try:
        return tomllib.loads(text)
    except (ValueError, RecursionError):
        return None


def _pyproject(text, out):
    data = _load_toml(text)
    if not data:
        return
    project = _as_dict(data.get("project"))
    for dep in _requirements(project.get("dependencies")):
        out[_name(dep)] = RUN
    # Any other extra ships when selected.
    for group, deps in _as_dict(project.get("optional-dependencies")).items():
        for dep in _requirements(deps):
            if group.lower() in _DEVELOPMENT_EXTRAS:
                out.setdefault(_name(dep), BUILD)
            else:
                out[_name(dep)] = RUN
    for deps in _as_dict(data.get("dependency-groups")).values():
        for dep in _requirements(deps):
            out.setdefault(_name(dep), BUILD)

    # Poetry predates PEP 621 [project] and uses its own [tool.poetry] tables
    # instead; a pyproject.toml can carry only these, so they need their own
    # pass rather than falling through to unresolved_ecosystems (pyproject.toml
    # is already claimed by MANIFESTS, so that path never fires for it).
    # Guarded with _as_dict throughout: a spec-invalid shape (e.g. "tool" as a
    # string, or [[tool.poetry.dependencies]] as an array of tables) must
    # yield an empty result here, not an AttributeError out of classify_roots.
    poetry = _as_dict(_as_dict(data.get("tool")).get("poetry"))
    for dep in _as_dict(poetry.get("dependencies")):
        if dep.lower() != "python":  # a version constraint, not a package
            out[_name(dep)] = RUN
    for group in _as_dict(poetry.get("group")).values():
        for dep in _as_dict(_as_dict(group).get("dependencies")):
            out.setdefault(_name(dep), BUILD)
    # Legacy pre-1.2 spelling; Poetry 1.2 renamed this to [tool.poetry.group.dev].
    for dep in _as_dict(poetry.get("dev-dependencies")):
        out.setdefault(_name(dep), BUILD)


def _pipfile(text, out):
    data = _load_toml(text) or {}
    for section, lifecycle in (("packages", RUN), ("dev-packages", BUILD)):
        for dep, spec in _as_dict(data.get(section)).items():
            if "path" not in _as_dict(spec):  # a `path` entry is the repository's own package
                out.setdefault(_name(dep), lifecycle)


def _package_json(text, out):
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return
    if not isinstance(data, dict):
        return
    for key in ("dependencies", "optionalDependencies"):
        for dep in _as_dict(data.get(key)):
            out[dep.strip().lower()] = RUN
    for dep in _as_dict(data.get("devDependencies")):
        out.setdefault(dep.strip().lower(), BUILD)
    # A library's own dev install of a peer stays a dev tool.
    for dep in _as_dict(data.get("peerDependencies")):
        out.setdefault(dep.strip().lower(), RUN)


def _cargo(text, out):
    data = _load_toml(text)
    if not data:
        return
    for dep in _as_dict(data.get("dependencies")):
        out[_name(dep)] = RUN
    for dep in _as_dict(data.get("dev-dependencies")):
        out.setdefault(_name(dep), BUILD)


_GO_REQUIRE = re.compile(r"^\s*(?:require\s+)?([a-z0-9][\w\-/]*\.[\w.\-/]+)\s+v\S+", re.IGNORECASE)


def _go_mod(text, out):
    # Go has no dev-dependency concept: everything required is a run dependency.
    for line in text.splitlines():
        match = _GO_REQUIRE.match(line)
        if match:
            out[_name(match.group(1))] = RUN


MANIFESTS = {
    "pyproject.toml": _pyproject,
    "Pipfile": _pipfile,
    "package.json": _package_json,
    "Cargo.toml": _cargo,
    "go.mod": _go_mod,
}


# A requirements line that pins its package exactly, and one that names a package at all. A URL, a path or an option
# matches neither.
# A wildcard (`==4.2.*`) is a range.
_PIN = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\]\s*)?==(?!=?\s*[\w.!+-]*\*)")
_REQUIREMENT = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?=$|[\[<>=!~;(,\\]|@\s*[\w+.-]+://|--)")
_ARCHIVES = (".whl", ".tar.gz", ".zip")


def unpinned_requirements(text):
    """Yield (name as written, line) for each requirement of a pip requirements file that has no `==` pin."""
    logical, start = "", 0
    for number, line in enumerate([*text.removeprefix("\ufeff").splitlines(), ""], 1):  # "" ends a last continuation
        start = start if logical else number
        logical += re.split(r"(?:^|\s)#", line, maxsplit=1)[0].strip()
        if logical.endswith("\\"):
            logical = logical[:-1]
            continue
        if not _PIN.match(logical):
            found = _REQUIREMENT.match(logical)
            if found and not found.group(1).endswith(_ARCHIVES):
                yield found.group(1), start
        logical = ""
