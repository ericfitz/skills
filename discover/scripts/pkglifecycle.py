#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Derive build-vs-run lifecycle for packages that syft cannot classify.

syft does not distinguish dev from runtime dependencies, and it fails
differently per ecosystem: Python/uv reports both from one lockfile with
identical metadata, and drops npm devDependencies unless told to include them.

So classify declared roots from each manifest, then propagate to transitives
over the lockfile's own links (syft's where no lockfile is read). A declared
library that no lockfile pins is listed by itself.

Usage:
    python3 pkglifecycle.py --run RUN_ID [--indent N]
    python3 pkglifecycle.py --run RUN_ID [--indent N]   # fallback; no deps

Reads the run's sealed syft.json and classifies the manifests under the run's scan root (the working tree, or the
snapshot of a --ref run, which depscan.py extracts). Prints the result to stdout; nothing is written.

It prints eight keys: lifecycle, unresolved, depends_on, direct, declared, declared_left_out, first_party and
unreached. `direct` lists the artifact ids a manifest or a requirements file asks for (a go.mod `// indirect` line
asks for nothing, nor does a compiled requirements pin whose `# via` names only other pins). `declared_left_out`
counts the declared entries whose name is no package name: none of their text is printed, and a count above zero
becomes one assumption, with no text from the manifest.

Exit codes:
    0  emitted
    2  the run, its syft.json or its scan root is unusable
"""

import json
import posixpath
import re
import sys
import tomllib
from collections import deque
from fnmatch import fnmatchcase
from pathlib import Path

from repowalk import walk_repo

import runfiles
from jsonargs import JsonErrorParser
from pkggraphlib.manifests import BUILD, MANIFESTS, RUN, _as_dict, unpinned_requirements
from pkggraphlib.packages import _REQUIREMENTS, match_key, only_via_pins, own_name, read_capped, read_profiles
from pkggraphlib.sources import _MANIFESTS, _declarations, governing

# syft artifact types that only CI or provisioning uses: never in the deployed artifact, and in no manifest read here.
_BUILD_TYPES = {"github-action", "github-action-workflow", "terraform"}

# A manifest's ecosystem (None for Cargo.toml) -> the syft artifact type its names mean.
_ARTIFACT_TYPES = {"python": "python", "node": "npm", "go": "go-module", None: "rust-crate"}

# Ecosystems we can detect but not classify. Their presence becomes an
# assumption rather than a silent gap.
UNPARSEABLE = {
    "Gemfile": "ruby",
    "composer.json": "php",
    "pom.xml": "java",
    "build.gradle": "java",
    "build.gradle.kts": "java",
}

# Python manifests that are not read, named when nothing that is read describes their directory.
_UNREAD_PYTHON = {"setup.py", "setup.cfg"}
_PYTHON_LOCKS = {"uv.lock", "poetry.lock", "Pipfile.lock"}

# What a declared name must be to be printed: a URL or free text is none of these.
_PACKAGE_NAMES = {
    "python": re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"),
    "npm": re.compile(r"(?:@[A-Za-z0-9~-][A-Za-z0-9._~-]*/)?[A-Za-z0-9~-][A-Za-z0-9._~-]*"),
}
_MAX_NAME = 214


def _walk(root):
    """Yield every file repowalk lists: git-aware (.gitignore honored), minus EXCLUDE_DIRS."""
    root = Path(root)
    rels, _method = walk_repo(root)
    for rel in rels:
        path = root / rel
        if path.is_file():
            yield path


def classify_roots(root):
    """Return {manifest path: {lowercased package name: build|run}} from every manifest found."""
    out = {}
    for path in _walk(root):
        handler = MANIFESTS.get(path.name)
        if not handler:
            continue
        rel, names = path.relative_to(root).as_posix(), {}
        handler(read_capped(root, rel) or "", names)
        if names:
            out[rel] = names
    return out


def unresolved_ecosystems(root):
    """Ecosystems present but not classifiable, and unread Python manifests, for an assumption record."""
    files = list(_walk(root))
    found = {UNPARSEABLE[p.name] for p in files if p.name in UNPARSEABLE}
    described = {p.parent for p in files if p.name in _PYTHON_LOCKS or fnmatchcase(p.name, _REQUIREMENTS)}
    described.update(
        (Path(root) / rel).parent for rel in classify_roots(root) if _MANIFESTS.get(Path(rel).name) == "python"
    )
    found.update(p.name for p in files if p.name in _UNREAD_PYTHON and p.parent not in described)
    return sorted(found)


def _key(ecosystem, name):
    """The form a declared name is compared in: the parsers lowercase what they read."""
    return match_key(ecosystem, name).lower()


def graph(artifacts, relationships, profiles, edges):
    """(nodes by artifact id, links {node: needed nodes}, first-party ids).

    An artifact at a profile's path is the node (profile id, purl), one per profile that holds it; any other is the
    node artifact id. Links are `edges` between the first kind, and syft's dependency-of where either end is of the
    second. A first-party artifact is not a library and is in no link.
    """
    pinned = {(i, package.id) for i, p in profiles.items() for found in p.packages.values() for package in found}
    nodes, first_party = {}, set()
    for artifact in artifacts:
        name, purl = str(artifact.get("name", "")), artifact.get("purl")
        paths = [str(at.get("path", "")).lstrip("/") for at in artifact.get("locations") or [] if _as_dict(at)]
        if any(path in profiles and match_key(profiles[path].ecosystem, name) in profiles[path].own for path in paths):
            first_party.add(artifact["id"])
        nodes[artifact["id"]] = [(path, purl) for path in paths if (path, purl) in pinned] or [artifact["id"]]

    links = {}
    for edge in edges:
        links.setdefault((edge["profile"], edge["from"]), set()).add((edge["profile"], edge["to"]))
    for relation in relationships:
        if relation.get("type") != "dependency-of":
            continue
        ends = relation.get("child"), relation.get("parent")
        if not all(end in nodes and end not in first_party for end in ends):
            continue
        for dependent in nodes[ends[0]]:
            for dependency in nodes[ends[1]]:
                if not (isinstance(dependent, tuple) and isinstance(dependency, tuple)):
                    links.setdefault(dependent, set()).add(dependency)
    return nodes, links, first_party


def propagate(seeds, artifacts, nodes, links):
    """(build|run by artifact id, ids nothing reached), walking `links` out from `seeds[build|run]`.

    run wins over build: a package pulled in by both a dev tool and the app ships. A node nothing reached is run.
    An artifact whose type is in _BUILD_TYPES is build, whatever leads to it.
    """
    reached = {}
    for lifecycle in (BUILD, RUN):  # run second so it overwrites build
        seen, queue = set(seeds[lifecycle]), deque(seeds[lifecycle])
        while queue:
            node = queue.popleft()
            reached[node] = lifecycle
            for nxt in links.get(node, ()):
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)

    out, unreached = {}, []
    for artifact in artifacts:
        held = nodes[artifact["id"]]
        build = artifact.get("type") in _BUILD_TYPES
        out[artifact["id"]] = BUILD if build or all(reached.get(n) == BUILD for n in held) else RUN
        if not build and not any(n in reached for n in held):
            unreached.append(artifact["id"])
    return out, unreached


def _package_json_names(text):
    """(the lowercased names package.json asks for only as optional peers, {lowercased alias: the package it names})."""
    try:
        data = _as_dict(json.loads(text))
    except (ValueError, RecursionError):
        return set(), {}
    optional = {
        name for name, meta in _as_dict(data.get("peerDependenciesMeta")).items() if _as_dict(meta).get("optional")
    }
    aliases = {}
    for group in ("peerDependencies", "devDependencies", "optionalDependencies", "dependencies"):
        entries = _as_dict(data.get(group))
        if group != "peerDependencies":
            optional -= set(entries)
        for name, spec in entries.items():
            if isinstance(spec, str) and spec.startswith("npm:"):
                target = spec.removeprefix("npm:")
                at = target.find("@", 1)  # a scoped name starts with one
                aliases[name.lower()] = target[:at] if at > 0 else target
    return {name.lower() for name in optional}, aliases


def _unpinned(root, paths, profiles, roots, own):
    """`declared` entries, with their sort keys, for the requirements that have no exact pin and are listed nowhere
    else: not pinned by a governing profile, not the repository's own, not in the pyproject.toml beside the file."""
    for path in paths:
        if not fnmatchcase(posixpath.basename(path), _REQUIREMENTS):
            continue
        listed = {name for ecosystem, name in own if ecosystem == "python"}
        beside = posixpath.join(posixpath.dirname(path), "pyproject.toml")
        listed.update(_key("python", name) for name in roots.get(beside, {}))
        listed.update(key for profile in governing(path, profiles, "python") for key in profile.packages)
        for name, line in unpinned_requirements(read_capped(root, path) or ""):
            if _key("python", name) not in listed:
                entry = {"name": name, "lifecycle": RUN, "ecosystem": "python", "evidence": f"{path}:{line}"}
                yield path, line, entry


def _cargo_pins(root, manifest, listed):
    """{crate: versions} that the nearest Cargo.lock at or above `manifest` resolved for that manifest's own crate."""
    directory = manifest
    while directory:
        directory = posixpath.dirname(directory)
        lock = posixpath.join(directory, "Cargo.lock")
        if lock not in listed:
            continue
        try:
            own = tomllib.loads(read_capped(root, manifest) or "")["package"]["name"]
            packages = tomllib.loads(read_capped(root, lock) or "")["package"]
            versions, pins = {}, {}
            for package in packages:
                versions.setdefault(package["name"], []).append(package["version"])
            for package in packages:
                if package["name"] == own and "source" not in package:  # a crate of the repository
                    # "name", or "name version" where the lock holds several
                    for name, *version in (entry.split() for entry in package.get("dependencies", [])):
                        pins.setdefault(name.lower(), set()).update(version[:1] or versions[name])
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            return {}
        return pins
    return {}


def seed(root, paths, artifacts, nodes, first_party, profiles):
    """(seed nodes by build|run, the nodes a manifest or requirements file asks for, the libraries one declares that
    nothing pins)."""
    spelled = {}  # profile id -> {compared name: the name as written}
    for i, profile in profiles.items():
        written = [package.name for found in profile.packages.values() for package in found]
        written += [name for direct in profile.direct.values() for name in direct]  # a declared spelling wins
        spelled[i] = {_key(profile.ecosystem, name): name for name in written}
    outside = {}  # (artifact type, lowercased name) -> nodes of the artifacts that are in no profile
    for artifact in artifacts:
        if artifact["id"] not in first_party and nodes[artifact["id"]] == [artifact["id"]]:
            of = artifact.get("type"), str(artifact.get("name", "")).lower()
            outside.setdefault(of, []).append(artifact["id"])

    roots = classify_roots(root)
    listed = set(paths)
    # The repository's own packages: what the lockfiles say, and each manifest's own name.
    own = {(p.ecosystem, _key(p.ecosystem, name)) for p in profiles.values() for name in p.own}
    for path in paths:  # every manifest, one that declares nothing included
        ecosystem = _MANIFESTS.get(Path(path).name)
        name = own_name(ecosystem, path, root, listed)[0] if ecosystem in ("python", "node") else None
        if name:
            own.add((ecosystem, _key(ecosystem, name)))

    seeds, declared = {BUILD: set(), RUN: set()}, []
    asked = set()  # the pins of a requirements file that it asks for
    for i, profile in profiles.items():
        if fnmatchcase(posixpath.basename(i), _REQUIREMENTS):
            compiled = only_via_pins(profile, read_capped(root, i) or "")
            asked.update((i, p.id) for found in profile.packages.values() for p in found if p.id not in compiled)
    version_of = {artifact["id"]: artifact.get("version") for artifact in artifacts}
    for path, names in roots.items():
        ecosystem = _MANIFESTS.get(Path(path).name)  # None for Cargo.toml, which has no profile
        candidates = governing(path, profiles, ecosystem)
        # go.mod also requires what only other modules need, marked `// indirect`.
        go_direct = (
            {name.lower() for name, _ in _declarations(path, read_capped(root, path) or "")}
            if ecosystem == "go"
            else None
        )
        crates = _cargo_pins(root, path, listed) if ecosystem is None else {}
        missing = {}
        for name, lifecycle in names.items():
            key = _key(ecosystem, name)
            found, versions, named = set(), set(), False  # named: a lockfile says what the name means here
            for profile in candidates:
                written = spelled[profile.id].get(key, name)
                named = named or profile.pin(path, written) is not None
                package = profile.resolve(path, written)
                if package:
                    found.add((profile.id, package.id))
                pinned = profile.packages.get(match_key(profile.ecosystem, written), ())
                versions.update((profile.id, version.id) for version in pinned)
            if not (found or named):
                found = versions | set(outside.get((_ARTIFACT_TYPES[ecosystem], name), ()))
                if name in crates:
                    found = {i for i in found if version_of[i] in crates[name]}
            seeds[lifecycle] |= found
            if go_direct is None or name in go_direct:
                asked |= found
            if not (found or named) and ecosystem in ("python", "node") and (ecosystem, key) not in own:
                missing[name] = lifecycle
        if not missing:
            continue
        text = read_capped(root, path) or ""
        optional, aliases = _package_json_names(text) if ecosystem == "node" else (set(), {})
        for name in optional:
            missing.pop(name, None)
        for written, line in _declarations(path, text):
            name = written.lower()
            if name in missing:
                entry = {"name": aliases.get(name, written), "lifecycle": missing[name]}
                entry["ecosystem"] = _ARTIFACT_TYPES[ecosystem]  # as inventories name it
                declared.append((path, line or 0, {**entry, "evidence": f"{path}:{line}" if line else path}))
    declared.extend(_unpinned(root, paths, profiles, roots, own))
    return seeds, asked, [entry for *_, entry in sorted(declared, key=lambda d: (d[0], d[1], d[2]["name"]))]


def analyze(root, syft):
    """What the CLI prints."""
    artifacts = syft.get("artifacts") or []
    paths = walk_repo(root)[0]
    profiles, edges = read_profiles(syft, root, paths)
    nodes, links, first_party = graph(artifacts, syft.get("artifactRelationships") or [], profiles, edges)
    seeds, asked, declared = seed(root, paths, artifacts, nodes, first_party, profiles)
    lifecycle, unreached = propagate(seeds, artifacts, nodes, links)

    holders = {}  # node -> artifact ids
    for artifact_id, held in nodes.items():
        for node in held:
            holders.setdefault(node, []).append(artifact_id)
    depends_on = {}
    for dependent, dependencies in links.items():
        ids = {i for node in dependencies for i in holders.get(node, ())}
        for artifact_id in holders.get(dependent, ()):
            depends_on.setdefault(artifact_id, set()).update(ids)
    printable = [
        entry
        for entry in declared
        if len(entry["name"]) <= _MAX_NAME and _PACKAGE_NAMES[entry["ecosystem"]].fullmatch(entry["name"])
    ]
    return {
        "lifecycle": lifecycle,
        "unresolved": unresolved_ecosystems(root),
        "depends_on": {i: sorted(ids) for i, ids in depends_on.items() if ids},
        "direct": sorted({i for node in asked for i in holders.get(node, ())} - first_party),
        "declared": printable,
        "declared_left_out": len(declared) - len(printable),
        "first_party": sorted(first_party),
        "unreached": len(set(unreached) - first_party),
    }


def _fail(message):
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return 2


def main(argv=None):
    parser = JsonErrorParser(
        prog="pkglifecycle.py", description="Derive build-vs-run lifecycle for syft-catalogued packages."
    )
    parser.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    parser.add_argument("--indent", type=int, default=2)
    args = parser.parse_args(argv)

    try:
        run = runfiles.load_run(args.run, script=__file__)
        syft = runfiles.read_json(run, "syft.json")
    except runfiles.RunFilesError as exc:
        return _fail(str(exc))
    root = run.scan_root
    if not root.is_dir():
        return _fail(
            f"run {run.run_id}: scan root {root} does not exist; run depscan.py --run {run.run_id} to extract it"
        )
    indent = args.indent if args.indent > 0 else None
    print(json.dumps(analyze(root, syft), indent=indent, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
