#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Derive build-vs-run lifecycle for packages that syft cannot classify.

syft does not distinguish dev from runtime dependencies, and it fails
differently per ecosystem: Python/uv reports both from one lockfile with
identical metadata, while npm silently drops devDependencies entirely.

So classify declared roots from the manifest, then propagate to transitives
over syft's dependency-of edges.

Usage:
    uv run --script pkglifecycle.py --run RUN_ID [--indent N]
    python3 pkglifecycle.py --run RUN_ID [--indent N]   # fallback; no deps

Reads the run's sealed syft.json and classifies the manifests under the run's scan root (the working tree, or the
snapshot of a --ref run, which depscan.py extracts). Prints the result to stdout; nothing is written.

Exit codes:
    0  emitted
    2  the run, its syft.json or its scan root is unusable
"""

import json
import re
import sys
import tomllib
from collections import deque
from pathlib import Path

from repowalk import walk_repo

import runfiles
from jsonargs import JsonErrorParser

BUILD, RUN = "build", "run"

# syft artifact types that only CI or provisioning uses: never in the deployed artifact, and in no manifest read here.
_BUILD_TYPES = {"github-action", "github-action-workflow", "terraform"}

# Strip everything from the first specifier character on: "pyyaml>=6.0" -> "pyyaml",
# "requests[socks]" -> "requests". Names themselves never contain these.
_SPECIFIER = re.compile(r"[<>=!~\[\s;].*$")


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


def _load_toml(path):
    try:
        with open(path, "rb") as handle:
            return tomllib.load(handle)
    except (OSError, ValueError, RecursionError):
        return None


def _pyproject(path, out):
    data = _load_toml(path)
    if not data:
        return
    project = _as_dict(data.get("project"))
    for dep in _as_list(project.get("dependencies")):
        out[_name(dep)] = RUN
    # An extra ships when selected; it is not a dev tool.
    for deps in _as_dict(project.get("optional-dependencies")).values():
        for dep in _as_list(deps):
            out.setdefault(_name(dep), RUN)
    for deps in _as_dict(data.get("dependency-groups")).values():
        for dep in _as_list(deps):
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


def _package_json(path, out):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return
    if not isinstance(data, dict):
        return
    for key in ("dependencies", "optionalDependencies"):
        for dep in _as_dict(data.get(key)):
            out[_name(dep)] = RUN
    for dep in _as_dict(data.get("devDependencies")):
        out.setdefault(_name(dep), BUILD)
    # A library's own dev install of a peer stays a dev tool.
    for dep in _as_dict(data.get("peerDependencies")):
        out.setdefault(_name(dep), RUN)


def _cargo(path, out):
    data = _load_toml(path)
    if not data:
        return
    for dep in _as_dict(data.get("dependencies")):
        out[_name(dep)] = RUN
    for dep in _as_dict(data.get("dev-dependencies")):
        out.setdefault(_name(dep), BUILD)


_GO_REQUIRE = re.compile(r"^\s*(?:require\s+)?([a-z0-9][\w\-/]*\.[\w.\-/]+)\s+v\S+", re.IGNORECASE)


def _go_mod(path, out):
    # Go has no dev-dependency concept: everything required is a run dependency.
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    for line in text.splitlines():
        match = _GO_REQUIRE.match(line)
        if match:
            out[_name(match.group(1))] = RUN


MANIFESTS = {
    "pyproject.toml": _pyproject,
    "package.json": _package_json,
    "Cargo.toml": _cargo,
    "go.mod": _go_mod,
}

# Ecosystems we can detect but not classify. Their presence becomes an
# assumption rather than a silent gap.
UNPARSEABLE = {
    "Gemfile": "ruby",
    "composer.json": "php",
    "pom.xml": "java",
    "build.gradle": "java",
    "build.gradle.kts": "java",
}


def _walk(root):
    """Yield every file repowalk lists: git-aware (.gitignore honored), minus EXCLUDE_DIRS."""
    root = Path(root)
    rels, _method = walk_repo(root)
    for rel in rels:
        path = root / rel
        if path.is_file():
            yield path


def classify_roots(root):
    """Return {lowercased package name: build|run} from every manifest found."""
    out = {}
    for path in sorted(_walk(root)):
        handler = MANIFESTS.get(path.name)
        if handler:
            handler(path, out)
    return out


def unresolved_ecosystems(root):
    """Ecosystems present but not classifiable, for an assumption record."""
    found = {UNPARSEABLE[p.name] for p in _walk(root) if p.name in UNPARSEABLE}
    return sorted(found)


def propagate(roots, artifacts, relationships):
    """Map syft artifact id to build|run.

    A dependency-of edge {parent: A, child: B} means A is a dependency of B, so
    walking outward from a root follows edges where child is the current node.
    run wins over build: a package pulled in by both a dev tool and the app ships.
    An artifact whose type is in _BUILD_TYPES is build, whatever its name matches.
    """
    by_id = {a["id"]: str(a.get("name", "")).lower() for a in artifacts}
    children_of = {}
    for rel in relationships:
        if rel.get("type") != "dependency-of":
            continue
        children_of.setdefault(rel["child"], []).append(rel["parent"])

    out = {}
    for lifecycle in (BUILD, RUN):  # run second so it overwrites build
        seeds = [i for i, name in by_id.items() if roots.get(name) == lifecycle]
        seen, queue = set(seeds), deque(seeds)
        while queue:
            node = queue.popleft()
            out[node] = lifecycle
            for nxt in children_of.get(node, []):
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)

    for artifact_id in by_id:
        out.setdefault(artifact_id, RUN)
    out.update({a["id"]: BUILD for a in artifacts if a.get("type") in _BUILD_TYPES})
    return out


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
    lifecycle = propagate(classify_roots(root), syft.get("artifacts") or [], syft.get("artifactRelationships") or [])
    indent = args.indent if args.indent > 0 else None
    print(
        json.dumps({"lifecycle": lifecycle, "unresolved": unresolved_ecosystems(root)}, indent=indent, sort_keys=True)
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
