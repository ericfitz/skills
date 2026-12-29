"""Pinned packages and package-to-package edges, one profile per lockfile or requirements file.

Packages come from syft's JSON. Edges are read from the lockfile where
`lockfiles.py` can; otherwise they are syft's `dependency-of`, or a requirements
file's `# via` annotations when syft gives none for it.
"""

import json
import posixpath
import re
import tomllib
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

from repowalk import read_text

from inventorylib.manifests import LOCKFILE_PM
from pkggraphlib.lockfiles import READS, Lock, Pin, match_key, parse_lock
from pkggraphlib.manifests import _PIN, _as_dict

# syft artifact type -> profile ecosystem
ECOSYSTEMS = {"python": "python", "go-module": "go", "npm": "node"}

_REQUIREMENTS = "*requirements*.txt"
_PINNED_LINE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*[ \t]*(?:\[[^\]\n]*\][ \t]*)?==[ \t]*\d", re.MULTILINE)
_VIA = re.compile(r"(?:^|\s)#\s*via(?:\s+(.*))?$")
_VIA_ENTRY = re.compile(r"\s*#\s{2,}(\S.*)$")
_GO_MODULE = re.compile(r'^module\s+"?([^\s"]+)', re.MULTILINE)

# shortcut: a file over 2 MB is not parsed, only reported; raise it when a listed repo has a real source that large.
MAX_BYTES = 2_000_000


def read_capped(root: Path, path: str) -> str | None:
    """The file's text, or None when it is larger than MAX_BYTES."""
    try:
        if (root / path).stat().st_size > MAX_BYTES:
            return None
    except OSError:
        return ""
    return read_text(root, path)


@dataclass(frozen=True)
class Package:
    id: str
    name: str
    version: str


@dataclass
class Profile:
    id: str
    ecosystem: str
    packages: dict[str, list[Package]]
    relationships: str
    unreadable: str | None = None  # the manifest beside it, when it does not parse and the own name is unknown
    direct: dict[str, dict[str, Pin]] = field(default_factory=dict)  # manifest -> {declared name: what it resolved}
    unlisted: int = 0  # the lockfile's links with an end that syft does not list
    unread: bool = False  # a lockfile that should give the links itself and could not be read
    own: frozenset[str] = frozenset()  # the names left out as the project's own, as match_key gives them

    def only(self, name: str) -> Package | None:
        """The package of this name, when exactly one version of it is pinned."""
        found = self.packages.get(match_key(self.ecosystem, name), [])
        return found[0] if len(found) == 1 else None

    def pin(self, path: str, name: str) -> Pin | None:
        """What the nearest manifest at or above `path` resolved the declared `name` to."""
        directory = path
        while directory:
            directory = posixpath.dirname(directory)
            # Only Node lockfiles record this, and a Node name is compared as written.
            found = self.direct.get(posixpath.join(directory, "package.json"), {}).get(name)
            if found:
                return found
        return None

    def resolve(self, path: str, name: str) -> Package | None:
        """The package `name` means to the file at `path`: what pin() says, even under another name, else only()."""
        pin = self.pin(path, name)
        if not pin:
            return self.only(name)
        return next((p for p in self.packages.get(match_key(self.ecosystem, pin[0]), []) if p.version == pin[1]), None)


def _is_profile(path: str) -> bool:
    name = PurePosixPath(path).name
    return name in LOCKFILE_PM or name == "go.mod" or fnmatchcase(name, _REQUIREMENTS)


def pip_files_without_profile(root: Path, paths: list[str]) -> list[str]:
    """Pip-format files with exact pins that syft skips for their name, so their packages are in no profile."""
    return [
        path
        for path in paths
        if path.endswith((".txt", ".lock"))
        and not _is_profile(path)
        and _PINNED_LINE.search(read_capped(root, path) or "")
    ]


def own_name(ecosystem: str, profile: str, root: Path, listed: set[str]) -> tuple[str | None, str | None]:
    """(the project's own name from the manifest beside `profile`, that manifest's path when it does not parse)."""
    manifest = {"python": "pyproject.toml", "go": "go.mod", "node": "package.json"}[ecosystem]
    path = str(PurePosixPath(profile).parent / manifest)
    if path not in listed:
        return None, None
    text = read_capped(root, path)
    if text is None:
        return None, path
    if ecosystem == "go":
        found = _GO_MODULE.search(text)
        return (found.group(1), None) if found else (None, path)
    try:
        data = _as_dict(tomllib.loads(text) if ecosystem == "python" else json.loads(text))
    except (ValueError, RecursionError):
        return None, path
    name = (_as_dict(data.get("project")) if ecosystem == "python" else data).get("name")
    return (name if isinstance(name, str) else None), None


def _via(profile: Profile, text: str):
    """Yield (the pin, what its `# via` annotation names, line) for a requirements file."""
    pinned = None  # the package of the requirement the current line belongs to
    continued = in_block = False
    for number, line in enumerate(text.splitlines(), 1):
        comment = line.lstrip().startswith("#")
        if not continued and not comment:
            pin = _PIN.match(line.strip())
            pinned = profile.only(pin.group(1)) if pin else None
        continued = not comment and line.rstrip().endswith("\\")
        via = _VIA.search(line)
        entry = _VIA_ENTRY.match(line) if in_block else None
        if via:
            names = via.group(1) or ""
            in_block = not names
        elif entry:
            names = entry.group(1)
        else:
            in_block = False
            continue
        for name in names.split(","):
            if pinned and name.strip():
                yield pinned, name.strip(), number


def _via_edges(profile: Profile, text: str):
    """Yield (dependent, dependency, line) from the `# via` annotations of a requirements file."""
    for pinned, name, number in _via(profile, text):
        # `-r file`, `-c file` and anything else that is not a pinned name finds no package.
        dependent = profile.only(name)
        if dependent:
            yield dependent, pinned, number


def only_via_pins(profile: Profile, text: str) -> set[str]:
    """The ids of a compiled file's packages that nothing but other pins of it ask for.

    pip-compile and uv name `-r <file>` or `<project> (pyproject.toml)` for a requirement that was asked for. A pin
    with no annotation, or one that names anything else, counts as asked for. A constraint asks for nothing.
    """
    pins = {}
    for pinned, name, _ in _via(profile, text):
        if not name.startswith(("-c ", "--override ")):
            pins[pinned.id] = pins.get(pinned.id, True) and profile.only(name) is not None
    return {i for i, only_pins in pins.items() if only_pins}


def _uv_members(text: str) -> list[str]:
    """The workspace members uv.lock names: the repository's own packages."""
    try:
        members = _as_dict(tomllib.loads(text).get("manifest")).get("members")
    except (ValueError, RecursionError):
        return []
    return [name for name in members if isinstance(name, str)] if isinstance(members, list) else []


def _lock_edges(profile: Profile, lock: Lock, evidence: dict):
    """Add the lockfile's links to `evidence`, counting those with an end that syft does not list."""
    pinned = {}  # (name, version) -> purls
    for key, packages in profile.packages.items():
        for package in packages:
            pinned.setdefault((key, package.version), []).append(package.id)
    for link in lock.links:
        ends = [(match_key(profile.ecosystem, name), version) for name, version in link]
        if any(name in profile.own for name, _ in ends):
            continue
        dependents, dependencies = (pinned.get(end, []) for end in ends)
        profile.unlisted += not (dependents and dependencies)
        for dependent in dependents:
            for dependency in dependencies:
                evidence[dependent, dependency, profile.id] = {profile.id}


def read_profiles(syft: dict, root: Path, paths: list[str]) -> tuple[dict[str, Profile], list[dict]]:
    """Profiles by id and their `depends_on` edges; `paths` is the repo walk, and nothing outside it is read."""
    listed = set(paths)
    found = {}  # profile -> (ecosystem, unreadable manifest, own names, Lock or None, {purl: Package})
    placed = {}  # artifact id -> {profile: purl}
    for artifact in syft.get("artifacts") or []:
        ecosystem = ECOSYSTEMS.get(artifact.get("type"))
        name, purl = artifact.get("name"), artifact.get("purl")
        if not (ecosystem and name and purl):
            continue
        for location in artifact.get("locations") or []:
            path = str(location.get("path", "")).lstrip("/")
            if path not in listed or not _is_profile(path):
                continue
            if path not in found:
                named, unreadable = own_name(ecosystem, path, root, listed)
                lock = None
                if PurePosixPath(path).name in READS:
                    text = read_capped(root, path)
                    project = str(PurePosixPath(path).parent / "pyproject.toml")
                    beside = read_capped(root, project) if project in listed else None
                    lock = None if text is None else parse_lock(path, text, beside or "")
                names = [*([named] if named else []), *(lock.own if lock else ())]
                if PurePosixPath(path).name == "uv.lock":
                    names += _uv_members(read_capped(root, path) or "")
                own = frozenset(match_key(ecosystem, n) for n in names)
                found[path] = (ecosystem, unreadable, own, lock, {})
            *_, own, _, packages = found[path]
            if match_key(ecosystem, name) in own:
                continue
            packages[purl] = Package(purl, name, str(artifact.get("version", "")))
            placed.setdefault(artifact.get("id"), {})[path] = purl

    evidence = {}  # (dependent purl, dependency purl, profile) -> set of evidence
    for relation in syft.get("artifactRelationships") or []:
        if relation.get("type") != "dependency-of":
            continue
        dependencies = placed.get(relation.get("parent"), {})
        for path, dependent in placed.get(relation.get("child"), {}).items():
            if path in dependencies and not found[path][3]:  # a read lockfile's links replace syft's
                evidence[dependent, dependencies[path], path] = {path}
    cataloged = {path for _, _, path in evidence}

    profiles = {}
    for path, (ecosystem, unreadable, own, lock, packages) in sorted(found.items()):
        by_name = {}
        for package in sorted(packages.values(), key=lambda p: p.id):
            by_name.setdefault(match_key(ecosystem, package.name), []).append(package)
        relationships = "cataloger" if path in cataloged else "unavailable"
        profile = profiles[path] = Profile(path, ecosystem, by_name, relationships, unreadable, own=own)
        profile.unread = PurePosixPath(path).name in READS and not lock
        if lock:
            profile.relationships, profile.direct = "lockfile", lock.direct
            _lock_edges(profile, lock, evidence)
        elif path not in cataloged and fnmatchcase(PurePosixPath(path).name, _REQUIREMENTS):
            for dependent, dependency, line in _via_edges(profile, read_text(root, path)):
                evidence.setdefault((dependent.id, dependency.id, path), set()).add(f"{path}:{line}")
                profile.relationships = "pip-via"

    edges = [
        {"from": source, "to": target, "kind": "depends_on", "profile": path, "evidence": sorted(lines)}
        for (source, target, path), lines in sorted(evidence.items())
    ]
    return profiles, edges
