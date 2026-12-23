"""Pinned packages and package-to-package edges, one profile per lockfile or requirements file.

Packages come from syft's JSON. Edges are syft's `dependency-of`, or a
requirements file's `# via` annotations when syft gives none for it.
"""

import json
import re
import tomllib
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

from repowalk import read_text

from inventorylib.manifests import LOCKFILE_PM

# syft artifact type -> profile ecosystem
ECOSYSTEMS = {"python": "python", "go-module": "go", "npm": "node"}

_REQUIREMENTS = "*requirements*.txt"
_PIN = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*==")
_VIA = re.compile(r"(?:^|\s)#\s*via(?:\s+(.*))?$")
_VIA_ENTRY = re.compile(r"\s*#\s{2,}(\S.*)$")
_GO_MODULE = re.compile(r'^module\s+"?([^\s"]+)', re.MULTILINE)


def match_key(ecosystem: str, name: str) -> str:
    """The form names are compared in: PEP 503 for Python, the name itself elsewhere."""
    return re.sub(r"[-_.]+", "-", name).lower() if ecosystem == "python" else name


@dataclass(frozen=True)
class Package:
    id: str
    name: str
    version: str


@dataclass
class Profile:
    id: str
    ecosystem: str
    own_name: str | None
    packages: dict[str, list[Package]]
    relationships: str

    def only(self, name: str) -> Package | None:
        """The package of this name, when exactly one version of it is pinned."""
        found = self.packages.get(match_key(self.ecosystem, name), [])
        return found[0] if len(found) == 1 else None


def _is_profile(path: str) -> bool:
    name = PurePosixPath(path).name
    return name in LOCKFILE_PM or name == "go.mod" or fnmatchcase(name, _REQUIREMENTS)


def _table(value):
    return value if isinstance(value, dict) else {}


def _own_name(ecosystem: str, profile: str, root: Path, listed: set[str]) -> str | None:
    """The project's own name, from the manifest beside the profile."""
    manifest = {"python": "pyproject.toml", "go": "go.mod", "node": "package.json"}[ecosystem]
    path = str(PurePosixPath(profile).parent / manifest)
    if path not in listed:
        return None
    text = read_text(root, path)
    if ecosystem == "go":
        found = _GO_MODULE.search(text)
        return found.group(1) if found else None
    try:
        data = _table(tomllib.loads(text) if ecosystem == "python" else json.loads(text))
    except ValueError:
        return None
    if ecosystem == "python":
        name = _table(data.get("project")).get("name") or _table(_table(data.get("tool")).get("poetry")).get("name")
    else:
        name = data.get("name")
    return name if isinstance(name, str) else None


def _via_edges(profile: Profile, text: str):
    """Yield (dependent, dependency, line) from the `# via` annotations of a requirements file."""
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
        # `-r file`, `-c file` and anything else that is not a pinned name finds no package.
        for name in names.split(","):
            dependent = profile.only(name.strip())
            if pinned and dependent:
                yield dependent, pinned, number


def read_profiles(syft: dict, root: Path, paths: list[str]) -> tuple[dict[str, Profile], list[dict]]:
    """Profiles by id and their `depends_on` edges; `paths` is the repo walk, and nothing outside it is read."""
    listed = set(paths)
    found = {}  # profile -> (ecosystem, own name, {purl: Package})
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
                found[path] = (ecosystem, _own_name(ecosystem, path, root, listed), {})
            _, own, packages = found[path]
            if own and match_key(ecosystem, name) == match_key(ecosystem, own):
                continue
            packages[purl] = Package(purl, name, str(artifact.get("version", "")))
            placed.setdefault(artifact.get("id"), {})[path] = purl

    evidence = {}  # (dependent purl, dependency purl, profile) -> set of evidence
    for relation in syft.get("artifactRelationships") or []:
        if relation.get("type") != "dependency-of":
            continue
        dependencies = placed.get(relation.get("parent"), {})
        for path, dependent in placed.get(relation.get("child"), {}).items():
            if path in dependencies:
                evidence[dependent, dependencies[path], path] = {path}
    cataloged = {path for _, _, path in evidence}

    profiles = {}
    for path, (ecosystem, own, packages) in sorted(found.items()):
        by_name = {}
        for package in sorted(packages.values(), key=lambda p: p.id):
            by_name.setdefault(match_key(ecosystem, package.name), []).append(package)
        relationships = "cataloger" if path in cataloged else "unavailable"
        profile = profiles[path] = Profile(path, ecosystem, own, by_name, relationships)
        if path not in cataloged and fnmatchcase(PurePosixPath(path).name, _REQUIREMENTS):
            for dependent, dependency, line in _via_edges(profile, read_text(root, path)):
                evidence.setdefault((dependent.id, dependency.id, path), set()).add(f"{path}:{line}")
                profile.relationships = "pip-via"

    edges = [
        {"from": source, "to": target, "kind": "depends_on", "profile": path, "evidence": sorted(lines)}
        for (source, target, path), lines in sorted(evidence.items())
    ]
    return profiles, edges
