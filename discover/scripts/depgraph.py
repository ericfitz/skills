#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Merge a run's dependency-model discovery envelopes into a single graph document.

Read-only toward the target: this reads the run's sealed envelopes, `topology.json` and `ids.json` and merges them
in memory. It resolves no names, opens no sockets, boots no containers, and runs no build.

Usage:
    uv run --script depgraph.py --run RUN_ID [--indent N]
    python3 depgraph.py --run RUN_ID [--indent N]   # fallback; no deps

Every input is a sealed file of the run, read through the resolver, which refuses a file whose `run_id` is not the
run's: envelopes that came from another run, and so from another target or ref, never merge. The envelopes read are
those of the six categories that are sealed (an absent one is not an error, but at least one must be, and a
claimed but unsealed one is refused), and `topology.json` and `ids.json`
are required. One `component:<slug>` graph node is added per first-party component in the topology, with the id
`ids.json` lists for its name, so links to the system's own components resolve and health can key on them. The
inventory is unchanged. `target` and `ref` in the document are the run manifest's.

The document is written to `depgraph.json` in the run's `synthesize` scratch directory (replaced on a second run,
which is why it is not a sealed file) and its path is printed. health.py reads it from there.

Exit codes:
    0  graph document written. Links (`related_ids`, `depends_on`) whose target matches no node are listed in the
       document's `unresolved` and counted on stderr; they are not an error.
    2  no envelope is sealed, one is claimed but unsealed, or the run or one of its files was unusable (not
       sealed, not valid JSON, or another run's), a dependency
       entry is missing a required field (id, name, or lifecycle) or is otherwise malformed (e.g. a bare string
       instead of an object, or a category value that isn't a dict), or a topology component id cannot be built
       (the topology is not an object, a component lacks a string `name`, a name slugs to empty, `ids.json` does
       not list it), or an envelope's `scan` is present but is not a valid scan provenance: "invalid scan
       provenance"
"""

import json
import sys

import stagedwrite

import runfiles
from depgraphlib.graph import InvalidDependencyError, dedupe_components, link_graph, role_conflicts
from depgraphlib.merge import InvalidProvenanceError, merge_envelopes
from depgraphlib.mermaid import to_mermaid
from jsonargs import JsonErrorParser

SKILL = "synthesize"
GRAPH_KEY = "depgraph.json"
ENVELOPE_KEYS = ("service.json", "package.json", "config.json", "security.json", "platform.json", "network.json")


def _fail(message):
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return 2


def graph_path(run):
    """The scratch file depgraph.py writes and health.py reads."""
    return runfiles.scratch(run, SKILL) / GRAPH_KEY


def _component_ids(topology, ids):
    """(components, conflicts): the topology's components deduplicated by name, each with the id ids.json lists."""
    topo_components = dedupe_components(topology.get("components"))
    conflicts = role_conflicts(topology.get("components"))
    by_name = {}
    for entry in ids.get("components") or []:
        by_name[entry["name"]] = entry["id"]
    components = []
    for c in topo_components:
        if not isinstance(c["name"], str):
            raise TypeError(f"component name must be a string, got {c['name']!r}")
        if c["name"] not in by_name:
            raise ValueError(f"ids.json does not list component {c['name']!r}; run idmap.py --run again in a new run")
        components.append(
            {
                "id": by_name[c["name"]],
                "name": c["name"],
                "role": c.get("role"),
                "evidence": list(c.get("evidence") or []),
            }
        )
    return components, conflicts


def main(argv=None):
    parser = JsonErrorParser(
        prog="depgraph.py", description="Merge a run's dependency-model discovery envelopes into a graph document."
    )
    parser.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    parser.add_argument("--indent", type=int, default=2, help="JSON indent; 0 for compact output")
    args = parser.parse_args(argv)

    try:
        run = runfiles.load_run(args.run, script=__file__)
        # A rerun that fails must not leave the previous graph (or the health derived from it) to be read as current.
        for stale in (graph_path(run), graph_path(run).with_name("health.json")):
            stale.unlink(missing_ok=True)
        drafts = [key for key in ENVELOPE_KEYS if runfiles.draft_path(run, key).exists()]
        revisions = [key for key in drafts if runfiles.is_sealed(run, key)]
        if revisions:
            names = ", ".join(runfiles.draft_path(run, key).name for key in revisions)
            return _fail(
                f"run {run.run_id}: {', '.join(revisions)} has an unfinished revision; seal it with validate.py, "
                f"or delete {names} to drop the change"
            )
        if drafts:
            return _fail(
                f"run {run.run_id}: {', '.join(drafts)} is claimed but not sealed (a producer is still writing it, "
                "or died); seal it with validate.py or start a new run"
            )
        sealed = [key for key in ENVELOPE_KEYS if runfiles.is_sealed(run, key)]
        if not sealed:
            return _fail(
                f"run {run.run_id}: none of {', '.join(ENVELOPE_KEYS)} is sealed; "
                "run the discovery skills in this run first"
            )
        loaded = [runfiles.read_json(run, key) for key in sealed]
        topology = runfiles.read_json(run, "topology.json")
        ids = runfiles.read_json(run, "ids.json")
    except runfiles.RunFilesError as exc:
        return _fail(str(exc))
    try:
        components, conflicts = _component_ids(topology, ids)
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        return _fail(f"component ids: {exc}")
    try:
        merged = merge_envelopes(loaded)
        graph, unresolved = link_graph(merged, components)
    except InvalidProvenanceError as exc:
        return _fail(f"invalid scan provenance: {exc}")
    except (InvalidDependencyError, TypeError, AttributeError, KeyError) as exc:
        # Envelopes are produced by LLM agents; a malformed shape (a bare
        # string where a dependency object belongs, a null details object, a
        # category value that isn't a dict) is the realistic failure mode.
        # Some of these crash in merge_envelopes before build_graph's own
        # InvalidDependencyError ever gets a chance to fire, so both calls
        # share this one handler.
        return _fail(f"invalid dependency: {exc}")
    for name, roles in sorted(conflicts.items()):
        sys.stderr.write(
            f"depgraph.py: component {name!r} is listed with roles {', '.join(map(repr, roles))}; kept {roles[0]!r}\n"
        )
    if unresolved:
        sys.stderr.write(f"depgraph.py: {len(unresolved)} link(s) match no node; see `unresolved` in the output\n")
    document = {
        "target": str(run.target),
        "inventory": merged,
        "components": components,
        "graph": graph,
        "mermaid": to_mermaid(graph),
        "unresolved": unresolved,
    }
    if run.ref is not None:
        document["ref"] = run.ref

    indent = args.indent if args.indent > 0 else None
    try:
        path = graph_path(run)
        stagedwrite.write_text(path, json.dumps(document, indent=indent, sort_keys=True) + "\n")
    except (runfiles.RunFilesError, OSError) as exc:
        return _fail(f"cannot write {GRAPH_KEY}: {exc}")
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
