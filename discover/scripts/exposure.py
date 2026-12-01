#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Journey exposure stages. Read-only: nothing is written under the scan root.

Usage:
    uv run --script exposure.py resolve --root SCAN_ROOT --synthesis SYNTHESIS.json --run-dir RUN_DIR
                                        [--journeys JOURNEYS.json] [--force]

resolve builds the code graph into RUN_DIR/graphify-out, writes RUN_DIR/graph.calls.json, resolves each journey
entry point and each dependency site to a graph node, and writes RUN_DIR/exposure.resolution.json (path printed).
The resolution file may hold LLM edits, so an existing one is never replaced without --force. Overlapping runs in
one run dir are not supported; the atomic write keeps the file whole.

Exit codes: 0 done; 2 any failure, reported as one {"error": ...} JSON object on stderr.
"""

import json
import sys
from pathlib import Path

from exposurelib.codegraph import (
    CALL_RELATIONS,
    GraphBuildError,
    build_graph,
    graphify_version,
    load_graph,
    write_calls_graph,
)
from exposurelib.entrypoints import resolve_entry
from exposurelib.journeys import JourneyInputError, load_journeys
from exposurelib.jsonio import read_json, write_json_atomic
from exposurelib.pathquery import graphify_path
from exposurelib.sites import SynthesisInputError, dependency_sites
from jsonargs import JsonErrorParser

RESOLUTION_FILE = "exposure.resolution.json"
RESOLUTION_VERSION = 1


class ExposureError(Exception):
    """A precondition failed; the message names the offending item."""


def _fail(message: str) -> int:
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return 2


def _synthesis(path: Path) -> dict:
    doc = read_json(path)
    if not isinstance(doc, dict):
        raise SynthesisInputError(f"{path}: expected a synthesis object, got {type(doc).__name__}")
    if not isinstance(doc.get("target"), str) or not doc["target"]:
        raise SynthesisInputError(f"{path}: 'target' must be a non-empty string")
    ref = doc.get("ref")
    if ref is not None and not (
        isinstance(ref, dict) and isinstance(ref.get("name"), str) and isinstance(ref.get("commit"), str)
    ):
        raise SynthesisInputError(f"{path}: 'ref' must be null or an object with string 'name' and 'commit'")
    return doc


def _candidate(graph, node_id: str) -> dict:
    node = graph.nodes[node_id]
    location = f"{node.file}:{node.line}" if node.line is not None else node.file
    return {"node_id": node.id, "label": node.label, "location": location}


def _check_dirs(root: Path, run_dir: Path) -> None:
    if not root.is_dir():
        raise ExposureError(f"--root {root} is not a directory")
    if run_dir.exists() and not run_dir.is_dir():
        raise ExposureError(f"--run-dir {run_dir} exists and is not a directory")
    real_root = root.resolve()
    for written in (run_dir, run_dir / "graphify-out", run_dir / "graph.calls.json", run_dir / RESOLUTION_FILE):
        if written.resolve().is_relative_to(real_root):  # resolve() follows symlinks planted in the run dir
            raise ExposureError(
                f"{written} is inside the scan root {root} (resolves to {written.resolve()}); "
                "the scan root is never written"
            )


def resolve(args, build, version) -> int:
    root, run_dir = Path(args.root), Path(args.run_dir)
    _check_dirs(root, run_dir)
    out = run_dir / RESOLUTION_FILE
    if out.exists() and not args.force:
        raise ExposureError(f"{out} already exists and may hold edits; pass --force to replace it")
    synthesis = _synthesis(Path(args.synthesis))
    source, journeys = load_journeys(root, Path(args.journeys) if args.journeys else None)
    sites = dependency_sites(synthesis)
    tool_version = version()

    run_dir.mkdir(parents=True, exist_ok=True)
    graph_json = build(root, run_dir / "graphify-out")
    calls_graph = write_calls_graph(graph_json, run_dir / "graph.calls.json")
    graph = load_graph(graph_json)

    resolved_journeys = []
    for journey in journeys:
        found = resolve_entry(graph, root, journey["entry_point"], journey["evidence"])
        resolved_journeys.append(
            {
                **journey,
                "node_id": found.node_id,
                "resolved_by": found.resolved_by,
                "reason": found.reason,
                "candidates": [_candidate(graph, c) for c in found.candidates],
            }
        )
    dependencies = []
    for dep in sites:
        entries = []
        for text in dep["sites"]:
            found = graph.site_node(text)
            entries.append(
                {"site": text, "node_id": found.node_id, "resolved_by": found.resolved_by, "reason": found.reason}
            )
        dependencies.append({"id": dep["id"], "sites": entries})

    write_json_atomic(
        out,
        {
            "resolution_version": RESOLUTION_VERSION,
            "target": synthesis["target"],
            "ref": synthesis.get("ref"),
            "journey_source": source,
            "engine": {"tool": "graphify", "version": tool_version, "relations": list(CALL_RELATIONS)},
            "graph": str(graph_json),
            "calls_graph": str(calls_graph),
            "journeys": resolved_journeys,
            "dependencies": dependencies,
        },
    )
    print(out)
    return 0


# `runner` is accepted for Task 5 (link); resolve does not query paths.
def main(argv=None, *, build=build_graph, runner=graphify_path, version=graphify_version) -> int:
    parser = JsonErrorParser(prog="exposure.py", description="Journey exposure stages.")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=JsonErrorParser)
    p = sub.add_parser("resolve", help="resolve journeys and dependency sites to graph nodes")
    p.add_argument("--root", required=True, metavar="SCAN_ROOT")
    p.add_argument("--synthesis", required=True, metavar="SYNTHESIS.json")
    p.add_argument("--run-dir", required=True, metavar="RUN_DIR")
    p.add_argument("--journeys", metavar="JOURNEYS.json")
    p.add_argument("--force", action="store_true", help="replace an existing resolution file")
    args = parser.parse_args(argv)
    try:
        return resolve(args, build, version)
    except (ExposureError, JourneyInputError, SynthesisInputError, GraphBuildError, ValueError, OSError) as exc:
        return _fail(str(exc))
    except Exception as exc:  # final guard: an unforeseen failure is still one JSON error, never a traceback
        return _fail(f"unexpected {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    sys.exit(main())
