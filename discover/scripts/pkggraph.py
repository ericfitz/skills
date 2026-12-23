#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Set `package_graph` in a run's draft synthesis.json: component, file, package and package-to-package paths.

Read-only toward the target: this reads the run's sealed `syft.json`, `topology.json` and `ids.json` and the files
under its scan root. It resolves no names, opens no sockets, and runs no build.

Usage:
    uv run --script pkggraph.py --run RUN_ID
    python3 pkggraph.py --run RUN_ID   # fallback; no deps

Only `package_graph` of the draft is set; a second run sets the same section again. The draft is replaced
atomically and a JSON summary of counts is printed. The section is one profile per lockfile or requirements file,
so run this again after any later save of the draft, then seal it with validate.py.

Exit codes:
    0  section written and summary printed; or the run has no sealed `syft.json` (the package scan failed), so
       nothing is written, nothing is printed on stdout and the reason is on stderr
    2  the run, its draft, its scan root or one of its inputs is unusable (no draft includes a synthesis.json that
       is already sealed); the draft is left as it was
"""

import json
import sys

import stagedwrite
from depgraph import _component_ids
from repowalk import walk_repo

import runfiles
from jsonargs import JsonErrorParser
from pkggraphlib.packages import read_profiles
from pkggraphlib.sources import contain, trace

DRAFT_KEY = "synthesis.json"


def _fail(message):
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return 2


def build(run):
    """(the `package_graph` section, its counts) for a run; needs no draft."""
    syft = runfiles.read_json(run, "syft.json")
    topology = runfiles.read_json(run, "topology.json")
    ids = runfiles.read_json(run, "ids.json")
    root = run.scan_root
    if not root.is_dir():
        raise runfiles.RunFilesError(
            f"run {run.run_id}: scan root {root} does not exist; run depscan.py --run {run.run_id} to extract it"
        )
    components, _ = _component_ids(topology, ids)
    paths, _ = walk_repo(root)
    profiles, depends = read_profiles(syft, root, paths)
    links, counts = trace(root, paths, profiles)
    files = sorted({edge["from"].removeprefix("file:") for edge in links})
    contains, outside = contain(files, components)

    packages = {}  # purl -> node
    for profile_id, profile in sorted(profiles.items()):
        for package in (p for versions in profile.packages.values() for p in versions):
            node = packages.setdefault(
                package.id,
                {"id": package.id, "kind": "package", "name": package.name, "version": package.version, "profiles": []},
            )
            node["profiles"].append(profile_id)
    for node in packages.values():
        node["evidence"] = list(node["profiles"])  # a profile's id is its path
    holding = {edge["from"] for edge in contains}
    nodes = [
        *packages.values(),
        *({"id": f"file:{path}", "kind": "file", "name": path, "evidence": [path]} for path in files),
        *(
            {"id": c["id"], "kind": "component", "name": c["name"], "evidence": sorted(set(c["evidence"]))}
            for c in components
            if c["id"] in holding
        ),
    ]
    edges = [*contains, *links, *depends]
    section = {
        "profiles": [
            {"id": i, "ecosystem": p.ecosystem, "relationships": p.relationships} for i, p in sorted(profiles.items())
        ],
        "nodes": sorted(nodes, key=lambda n: n["id"]),
        "edges": sorted(edges, key=lambda e: (e["from"], e["to"], e["kind"], e.get("profile", ""))),
    }
    summary = {
        "profiles": len(section["profiles"]),
        "nodes": len(section["nodes"]),
        "edges": len(section["edges"]),
        "unavailable": [p["id"] for p in section["profiles"] if p["relationships"] == "unavailable"],
        "unmatched": {k.removeprefix("unmatched:"): n for k, n in counts.items() if k.startswith("unmatched:")},
        "unparsed": counts["unparsed"],
        "files_in_no_component": outside,
    }
    return section, summary


def main(argv=None):
    parser = JsonErrorParser(prog="pkggraph.py", description="Set package_graph in a run's draft synthesis.json.")
    parser.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    args = parser.parse_args(argv)

    try:
        run = runfiles.load_run(args.run, script=__file__)
        if not runfiles.sealed_path(run, "syft.json").exists():
            sys.stderr.write(
                f"pkggraph.py: run {run.run_id} has no sealed syft.json (the package scan failed); "
                "no package_graph written\n"
            )
            return 0
        section, summary = build(run)
        draft = runfiles.draft_path(run, DRAFT_KEY)
        text = runfiles.read_draft(run, DRAFT_KEY)
        runfiles.check_document(run, runfiles.TABLE[DRAFT_KEY], draft, text)  # a JSON object of this run
        document = runfiles.parse_json(text)
        document["package_graph"] = section
        stagedwrite.write_text(draft, json.dumps(document, indent=2) + "\n")
    except runfiles.RunFilesError as exc:
        return _fail(str(exc))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        # syft.json is another tool's format and the draft and topology are written by agents.
        return _fail(f"cannot build package_graph: {type(exc).__name__}: {exc}")
    print(json.dumps({"draft": str(draft), **summary}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
