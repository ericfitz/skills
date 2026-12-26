#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Journey exposure stages. Read-only toward the scan root: everything is a file of the run.

Usage:
    uv run --script exposure.py resolve --run RUN_ID [--force]
    uv run --script exposure.py link --run RUN_ID [--force]
    uv run --script exposure.py review --run RUN_ID
    uv run --script exposure.py enrich --run RUN_ID

Every file is a run file read and written through the resolver, so each is paired by run: a file that carries
another run's id is refused. The scan root is the run's, from its manifest.

resolve reads the run's sealed synthesis.json and depscan.json, builds the code graph into the run's graphify-out
directory, resolves each journey entry point and each dependency site to a graph node, and
writes exposure.resolution.json (path printed). Journeys come from a person-confirmed
docs/journeys.md under the scan root, else from the run's sealed journeys.json. The resolution file may hold LLM
edits, so an existing one is never replaced without --force; once exposure.json exists it is frozen and a new run is
needed. A refused run writes nothing.

link re-validates the resolution file in full (it may hold LLM edits), finds the graphs in the run, queries paths,
and writes exposure.json (path printed). It is deterministic and replaces its output, which resets every review to
none, so it refuses to replace an exposure.json that holds reviews without --force; it never replaces the resolution
file itself.
review reads the run's sealed exposure.review.json and applies it to exposure.json in place; applying one file twice
gives identical bytes. Once synthesis.exposure.json exists exposure.json is frozen and the review is refused.
enrich writes synthesis.exposure.json: a copy of the run's synthesis.json whose health[].conditions[].required_for[]
also carries journey:<id> for every reachable link. synthesis.json itself is never touched; a second run gives
identical bytes, and a failed rerun leaves the previous copy in place.

Exit codes: 0 done; 2 any failure, reported as one {"error": ...} JSON object on stderr.
"""

import fcntl
import json
import os
import sys
from pathlib import Path

import stagedwrite
from pathguard import inside
from validate import CONTRACTS, resolve_refs, validate

import runfiles
from depscanlib.tree import refuse_changed_tree
from exposurelib.codegraph import (
    CALL_RELATIONS,
    GraphBuildError,
    build_graph,
    calls_graph,
    graphify_version,
    load_graph,
)
from exposurelib.contract import (
    ContractError,
    ResolutionError,
    ReviewError,
    apply_review,
    build_contract,
)
from exposurelib.enrich import EnrichError, delivered, enrich
from exposurelib.entrypoints import LineCache, resolve_entry
from exposurelib.journeys import JourneyInputError, load_journeys
from exposurelib.pathquery import PathQueryError, graphify_path
from exposurelib.sites import SynthesisInputError, dependency_sites
from jsonargs import JsonErrorParser

RESOLUTION_KEY = "exposure.resolution.json"
CALLS_KEY = "graph.calls.json"
EXPOSURE_KEY = "exposure.json"
REVIEW_KEY = "exposure.review.json"
ENRICHED_KEY = "synthesis.exposure.json"
GRAPH_DIR = "graphify-out"
LOCK_NAME = "resolve.lock"
RESOLUTION_VERSION = 1


class ExposureError(Exception):
    """A precondition failed; the message names the offending item."""


def _fail(message: str) -> int:
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return 2


def _synthesis(run: runfiles.Run) -> dict:
    doc = runfiles.read_json(run, "synthesis.json")
    if not isinstance(doc.get("target"), str) or not doc["target"]:
        raise SynthesisInputError("synthesis.json: 'target' must be a non-empty string")
    ref = doc.get("ref")
    if ref is not None and not (
        isinstance(ref, dict) and isinstance(ref.get("name"), str) and isinstance(ref.get("commit"), str)
    ):
        raise SynthesisInputError("synthesis.json: 'ref' must be null or an object with string 'name' and 'commit'")
    return doc


def _candidate(graph, node_id: str) -> dict:
    node = graph.nodes[node_id]
    location = f"{node.file}:{node.line}" if node.line is not None else node.file
    return {"node_id": node.id, "label": node.label, "location": location}


def _refuse_inside(written: Path, run: runfiles.Run) -> None:
    """The graph is built in the run directory; refuse a graphify-out that leads into the scan root or the target."""
    for root in (run.scan_root, run.target):
        if inside(written, root):  # resolves symlinks, and asks the filesystem about case variants
            raise ExposureError(
                f"{written} is inside {root} (resolves to {written.resolve()}); the scan root is never written"
            )


def _load(run_id: str, *, write: bool = False) -> runfiles.Run:
    """The run; a reader passes no script so a refused run writes nothing, a writer records its plugin."""
    return runfiles.load_run(run_id, script=__file__ if write else None)


def resolve(args, build, version) -> int:
    run = _load(args.run)
    synthesis = _synthesis(run)
    runfiles.read_json(run, "depscan.json")  # the run's scan: sealed, and this run's own
    refuse_changed_tree(run)
    source, journeys = load_journeys(run)
    sites = dependency_sites(synthesis)
    tool_version = version()
    graph_dir = run.directory / GRAPH_DIR
    _refuse_inside(graph_dir, run)
    if runfiles.sealed_path(run, EXPOSURE_KEY).exists():
        raise ExposureError(f"run {run.run_id}: {EXPOSURE_KEY} was derived from the resolution; start a new run")
    out = runfiles.sealed_path(run, RESOLUTION_KEY)
    if out.exists() and not args.force:
        raise ExposureError(f"{out} already exists and may hold edits; pass --force to replace it")
    # Every refusal above leaves the run untouched. From here one resolve at a time: an flock on a descriptor held
    # for the whole resolve covers the existence check, the shared graph build and the write. The kernel drops it
    # when the process dies, so a killed resolve leaves nothing to clean up. The file stays: it is never unlinked.
    descriptor = os.open(runfiles.scratch(run, "exposure") / LOCK_NAME, os.O_CREAT | os.O_WRONLY, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ExposureError(f"run {run.run_id}: another resolve is running in this run") from None
        return _resolve(args, run, build, synthesis, source, journeys, sites, tool_version, graph_dir)
    finally:
        os.close(descriptor)


def _resolve(args, run, build, synthesis, source, journeys, sites, tool_version, graph_dir) -> int:
    out = runfiles.sealed_path(run, RESOLUTION_KEY)
    if out.exists() and not args.force:
        raise ExposureError(f"{out} already exists and may hold edits; pass --force to replace it")

    run = _load(args.run, write=True)
    if out.exists():  # --force: drop the old resolution first, so a failure after the build cannot leave it
        out.unlink()  # beside a new graph.json whose node ids it no longer matches (exit 2, nothing stale)
    graph_json = build(run.scan_root, graph_dir)
    graph = load_graph(graph_json)

    resolved_journeys = []
    cache = LineCache(run.scan_root)
    for journey in journeys:
        found = resolve_entry(graph, run.scan_root, journey["entry_point"], journey["evidence"], cache)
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

    path = runfiles.write_json(
        run,
        RESOLUTION_KEY,
        {
            "resolution_version": RESOLUTION_VERSION,
            "target": synthesis["target"],
            "ref": synthesis.get("ref"),
            "journey_source": source,
            "engine": {"tool": "graphify", "version": tool_version, "relations": list(CALL_RELATIONS)},
            "journeys": resolved_journeys,
            "dependencies": dependencies,
        },
    )
    print(path)
    return 0


def link(args, runner) -> int:
    run = _load(args.run)
    refuse_changed_tree(run)
    reviewed = _reviewed_links(run)
    if reviewed and not args.force:
        raise ExposureError(
            f"run {run.run_id}: {EXPOSURE_KEY} already holds {reviewed} review(s) that a new link would reset to none; "
            "pass --force to discard them"
        )
    resolution = runfiles.read_json(run, RESOLUTION_KEY)
    graph_json = run.directory / GRAPH_DIR / "graph.json"
    if not graph_json.is_file():
        raise ResolutionError(
            f"run {run.run_id}: {graph_json} is missing (a failed 'resolve --force' can delete it); "
            "run resolve again in a new run"
        )
    try:
        graph = load_graph(graph_json)
        run = _load(args.run, write=True)
        # graph.calls.json is a tool file with no run id to pair, so it is not trusted: queries run on a call-only
        # copy derived here from the raw graph
        derived = runfiles.scratch(run, "exposure") / CALLS_KEY
        stagedwrite.write_text(derived, json.dumps(calls_graph(graph_json), sort_keys=True) + "\n")
        contract = build_contract({**resolution, "calls_graph": str(derived)}, graph, runner)
    except ResolutionError as exc:
        raise ExposureError(f"{RESOLUTION_KEY}: {exc}") from exc
    print(runfiles.write_json(run, EXPOSURE_KEY, contract, force=True))
    return 0


def _reviewed_links(run) -> int:
    """How many links of the run's sealed exposure.json carry a review; 0 when there is none."""
    if not runfiles.sealed_path(run, EXPOSURE_KEY).exists():
        return 0
    return sum(1 for item in runfiles.read_json(run, EXPOSURE_KEY).get("links", []) if item.get("review") != "none")


def review(args) -> int:
    run = _load(args.run)
    refuse_changed_tree(run)
    contract, review_doc = runfiles.read_json(run, EXPOSURE_KEY), runfiles.read_json(run, REVIEW_KEY)
    try:
        updated = apply_review(contract, review_doc)
    except ReviewError as exc:  # a bad review file, or a review naming links the contract does not have
        raise ExposureError(f"{EXPOSURE_KEY} / {REVIEW_KEY}: {exc}") from exc
    except ContractError as exc:
        raise ExposureError(f"{EXPOSURE_KEY}: {exc}") from exc
    run = _load(args.run, write=True)
    print(runfiles.write_json(run, EXPOSURE_KEY, updated, force=True))
    return 0


def _check_enriched(document: dict) -> None:
    """The enriched copy is a synthesis document; one that is not is never written."""
    schema = resolve_refs(json.loads((CONTRACTS / "synthesis.schema.json").read_text(encoding="utf-8")), CONTRACTS)
    errors = validate(document, schema, base_dir=CONTRACTS)
    if errors:
        shown = "; ".join(errors[:5]) + (f"; and {len(errors) - 5} more" if len(errors) > 5 else "")
        raise ExposureError(f"{ENRICHED_KEY} would not match the synthesis schema: {shown}")


def enrich_synthesis(args) -> int:
    run = _load(args.run)
    exposure_doc = runfiles.read_json(run, EXPOSURE_KEY)
    synthesis_doc = _synthesis(run)
    try:
        enriched = enrich(synthesis_doc, exposure_doc)
    except EnrichError as exc:
        files = {"exposure": EXPOSURE_KEY, "synthesis": "synthesis.json"}
        raise ExposureError(f"{files[exc.source]}: {exc}" if exc.source else str(exc)) from exc
    _check_enriched(enriched)
    if any(link["status"] == "reachable" for link in exposure_doc["links"]) and not delivered(enriched, exposure_doc):
        sys.stderr.write(
            json.dumps({"warning": "reachable links exist but no condition in health[] received a journey id"}) + "\n"
        )
    run = _load(args.run, write=True)
    print(runfiles.write_json(run, ENRICHED_KEY, enriched, force=True))
    return 0


def main(argv=None, *, build=build_graph, runner=graphify_path, version=graphify_version) -> int:
    parser = JsonErrorParser(prog="exposure.py", description="Journey exposure stages.")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=JsonErrorParser)
    p = sub.add_parser("resolve", help="resolve journeys and dependency sites to graph nodes")
    p.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    p.add_argument("--force", action="store_true", help="replace an existing resolution file")
    p = sub.add_parser("link", help="query paths and write the exposure contract")
    p.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    p.add_argument("--force", action="store_true", help="replace an exposure contract that holds reviews")
    p = sub.add_parser("review", help="apply second-look reviews to the exposure contract")
    p.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    p = sub.add_parser("enrich", help="write journey ids into a copy of the synthesis document")
    p.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    args = parser.parse_args(argv)
    try:
        if args.command == "enrich":
            return enrich_synthesis(args)
        if args.command == "link":
            return link(args, runner)
        if args.command == "review":
            return review(args)
        return resolve(args, build, version)
    except PathQueryError as exc:
        return _fail(str(exc))
    except (
        ExposureError,
        runfiles.RunFilesError,
        ResolutionError,
        JourneyInputError,
        SynthesisInputError,
        GraphBuildError,
        ValueError,
        OSError,
    ) as exc:
        return _fail(str(exc))
    except Exception as exc:  # final guard: an unforeseen failure is still one JSON error, never a traceback
        return _fail(f"unexpected {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    sys.exit(main())
