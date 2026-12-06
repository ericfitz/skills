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
one run dir are not supported; the atomic write keeps the file whole. It exits 2 unless RUN_DIR is a run's
directory holding its depscan file, which is for the synthesis's ref (both the working tree, or the same commit).
A refused run writes nothing.

link RESOLUTION.json [--out EXPOSURE.json] re-validates the resolution file in full (it may hold LLM edits), queries
paths, and writes EXPOSURE.json (default: exposure.json beside the resolution file; path printed). It is deterministic
and replaces its output, which resets every review to none; it never replaces the resolution file itself.
review EXPOSURE.json REVIEW.json applies reviews to EXPOSURE.json atomically in place; applying one file twice
gives identical bytes. Both write nothing under the scan root.
enrich EXPOSURE.json SYNTHESIS.json writes synthesis.exposure.json beside SYNTHESIS.json (path printed): a copy whose
health[].conditions[].required_for[] also carries journey:<id> for every reachable link. The synthesis file itself is
never touched; a second run gives identical bytes. The output is never written inside the scan root (the
synthesis target, when it is a directory). A failed rerun leaves the previous synthesis.exposure.json in place.
A relative synthesis target is read from the synthesis file's directory, never from the cwd (the contract
calls for an absolute path, and every producer writes one).

Exit codes: 0 done; 2 any failure, reported as one {"error": ...} JSON object on stderr.
"""

import json
import os
import sys
import tempfile
from pathlib import Path

from pathguard import inside, same_file

import runfiles
from exposurelib.codegraph import (
    CALL_RELATIONS,
    GraphBuildError,
    build_graph,
    graphify_version,
    load_graph,
    write_calls_graph,
)
from exposurelib.contract import (
    ContractError,
    ResolutionError,
    ReviewError,
    apply_review,
    build_contract,
    validate_resolution,
)
from exposurelib.enrich import EnrichError, delivered, enrich
from exposurelib.entrypoints import LineCache, resolve_entry
from exposurelib.journeys import JourneyInputError, load_journeys
from exposurelib.jsonio import read_json, write_json_atomic
from exposurelib.pathquery import PathQueryError, graphify_path
from exposurelib.sites import SynthesisInputError, dependency_sites
from jsonargs import JsonErrorParser

RESOLUTION_FILE = "exposure.resolution.json"
RESOLUTION_VERSION = 1
ENRICHED_FILE = "synthesis.exposure.json"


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


def _scan_roots(*roots: object, base: Path | None = None) -> list[Path]:
    """The scan roots a writer must stay out of: each existing directory among `roots` (a target may be a URL).

    A relative entry is taken from `base` (the synthesis file's directory) so the answer never depends on the cwd; with
    no `base` a relative entry is skipped, because no directory can be named for it.
    """
    found = []
    for x in roots:
        if not isinstance(x, str) or not x.strip():
            continue
        path = Path(x)
        if not path.is_absolute():
            if base is None:
                continue
            path = base / path
        if path.is_dir():
            found.append(path)
    return found


def _refuse_inside(written: Path, roots: list[Path], flag: str) -> None:
    for scan_root in roots:
        if inside(written, scan_root):  # resolves symlinks, and asks the filesystem about case variants
            raise ExposureError(
                f"{flag} {written} is inside the scan root {scan_root} (resolves to {written.resolve()}); "
                "the scan root is never written"
            )


def _check_dirs(root: Path, run_dir: Path, target: object, base: Path) -> None:
    if not root.is_dir():
        raise ExposureError(f"--root {root} is not a directory")
    if run_dir.exists() and not run_dir.is_dir():
        raise ExposureError(f"--run-dir {run_dir} exists and is not a directory")
    roots = _scan_roots(str(root.resolve()), base=base) + _scan_roots(target, base=base)
    for written in (run_dir, run_dir / "graphify-out", run_dir / "graph.calls.json", run_dir / RESOLUTION_FILE):
        _refuse_inside(written, roots, "--run-dir output")


def _ref_text(ref: dict | None) -> str:
    return "the working tree" if ref is None else f"{ref['name']} at commit {ref['commit']}"


def _require_scan_ref(run_dir: Path, synthesis: dict, synthesis_path: Path) -> None:
    """Refuse a synthesis that is not for the ref of the scan in `run_dir` (both the working tree, or one commit)."""
    try:
        run = runfiles.load_run(run_dir.name, script=__file__)
        if os.path.realpath(run.directory) != os.path.realpath(run_dir):
            raise runfiles.RunFilesError(f"{run_dir} is not the directory of run {run.run_id} ({run.directory})")
        scan_path = runfiles.sealed_path(run, "depscan.json")
        scan = runfiles.read_json(run, "depscan.json")
    except runfiles.RunFilesError as exc:
        raise ExposureError(
            f"--run-dir {run_dir} is not a run holding the scan: {exc}; pass the run directory that "
            "`runfiles.py open` printed, after `depscan.py --run <run_id>`"
        ) from exc
    if "ref" not in scan:
        raise ExposureError(f"{scan_path}: expected a depscan.py index with a 'ref' key")
    scan_ref = scan["ref"]
    if scan_ref is not None and not (
        isinstance(scan_ref, dict) and isinstance(scan_ref.get("name"), str) and isinstance(scan_ref.get("commit"), str)
    ):
        raise ExposureError(f"{scan_path}: 'ref' must be null or an object with string 'name' and 'commit'")
    synthesis_ref = synthesis.get("ref")
    same = (scan_ref is None and synthesis_ref is None) or (
        scan_ref is not None and synthesis_ref is not None and scan_ref["commit"] == synthesis_ref["commit"]
    )
    if not same:
        raise ExposureError(
            f"{synthesis_path} is for {_ref_text(synthesis_ref)}, but the scan in {scan_path} is for "
            f"{_ref_text(scan_ref)}; re-run discover:synthesize on the current ref"
        )


def resolve(args, build, version) -> int:
    root, run_dir = Path(args.root), Path(args.run_dir)
    synthesis = _synthesis(Path(args.synthesis))
    _check_dirs(root, run_dir, synthesis["target"], Path(args.synthesis).parent)
    _require_scan_ref(run_dir, synthesis, Path(args.synthesis))
    out = run_dir / RESOLUTION_FILE
    if out.exists() and not args.force:
        raise ExposureError(f"{out} already exists and may hold edits; pass --force to replace it")
    source, journeys = load_journeys(root, Path(args.journeys) if args.journeys else None)
    sites = dependency_sites(synthesis)
    tool_version = version()

    if out.exists():  # --force: drop the old resolution first, so a failure after the build cannot leave it
        out.unlink()  # beside a new graph.json whose node ids it no longer matches (exit 2, nothing stale)
    graph_json = build(root, run_dir / "graphify-out")
    calls_graph = write_calls_graph(graph_json, run_dir / "graph.calls.json")
    graph = load_graph(graph_json)

    resolved_journeys = []
    cache = LineCache(root)
    for journey in journeys:
        found = resolve_entry(graph, root, journey["entry_point"], journey["evidence"], cache)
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
            "root": str(root.resolve()),
            "graph": str(graph_json.resolve()),
            "calls_graph": str(calls_graph.resolve()),
            "journeys": resolved_journeys,
            "dependencies": dependencies,
        },
    )
    print(out)
    return 0


def link(args, runner) -> int:
    res_path = Path(args.resolution)
    out = Path(args.out) if args.out else res_path.parent / "exposure.json"
    if same_file(out, res_path):
        raise ExposureError(f"--out {out} is the resolution file; it would be overwritten")
    resolution = read_json(res_path)
    try:
        usable = isinstance(resolution, dict) and all(
            isinstance(resolution.get(k), str) and resolution[k].strip() for k in ("graph", "calls_graph")
        )
        if not usable:
            validate_resolution(resolution)  # raises: the graph paths themselves are unusable
        paths = {}
        for key in ("graph", "calls_graph"):
            path = Path(resolution[key])
            paths[key] = path if path.is_absolute() else res_path.parent / path
            if not paths[key].is_file():
                raise ResolutionError(
                    f"{key} {paths[key]} named by the resolution file is missing "
                    "(a failed 'resolve --force' can delete it); rerun resolve"
                )
        for key, path in paths.items():
            if same_file(out, path):
                raise ExposureError(f"--out {out} is the {key} file the resolution points at; it would be overwritten")
        _refuse_inside(out, _scan_roots(resolution.get("root"), resolution.get("target")), "--out")
        resolution = {**resolution, "graph": str(paths["graph"]), "calls_graph": str(paths["calls_graph"])}
        with tempfile.TemporaryDirectory(prefix="exposure-calls-") as tmp:
            # calls_graph in the resolution file is not trusted: queries run on a call-only copy derived from `graph`
            derived = write_calls_graph(paths["graph"], Path(tmp) / "graph.calls.json")
            resolution = {**resolution, "calls_graph": str(derived)}
            contract = build_contract(resolution, load_graph(paths["graph"]), runner)
    except ResolutionError as exc:
        raise ExposureError(f"{res_path}: {exc}") from exc
    write_json_atomic(out, contract)
    print(out)
    return 0


def review(args) -> int:
    path = Path(args.exposure)
    contract, review_doc = read_json(path), read_json(Path(args.review))
    try:
        updated = apply_review(contract, review_doc)
    except ReviewError as exc:  # a bad review file, or a review naming links the contract does not have
        raise ExposureError(f"{path} / {args.review}: {exc}") from exc
    except ContractError as exc:
        raise ExposureError(f"{path}: {exc}") from exc
    write_json_atomic(path, updated)
    print(path)
    return 0


def enrich_synthesis(args) -> int:
    exposure_path, synthesis_path = Path(args.exposure), Path(args.synthesis)
    if synthesis_path.name == ENRICHED_FILE:
        raise ExposureError(f"{synthesis_path} is already an enriched copy; pass the original synthesis file")
    out = synthesis_path.parent / ENRICHED_FILE
    for label, path in (("synthesis", synthesis_path), ("exposure", exposure_path)):
        if same_file(out, path):  # follows symlinks and hard links, so a planted link cannot redirect the write
            raise ExposureError(f"{out} is the {label} file; it would be overwritten")
    exposure_doc = read_json(exposure_path)
    synthesis_doc = _synthesis(synthesis_path)
    _refuse_inside(out, _scan_roots(synthesis_doc["target"], base=synthesis_path.parent), "output")
    try:
        enriched = enrich(synthesis_doc, exposure_doc)
    except EnrichError as exc:
        files = {"exposure": exposure_path, "synthesis": synthesis_path}
        raise ExposureError(f"{files[exc.source]}: {exc}" if exc.source else str(exc)) from exc
    if any(link["status"] == "reachable" for link in exposure_doc["links"]) and not delivered(enriched, exposure_doc):
        sys.stderr.write(
            json.dumps({"warning": "reachable links exist but no condition in health[] received a journey id"}) + "\n"
        )
    write_json_atomic(out, enriched)
    print(out)
    return 0


def main(argv=None, *, build=build_graph, runner=graphify_path, version=graphify_version) -> int:
    parser = JsonErrorParser(prog="exposure.py", description="Journey exposure stages.")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=JsonErrorParser)
    p = sub.add_parser("resolve", help="resolve journeys and dependency sites to graph nodes")
    p.add_argument("--root", required=True, metavar="SCAN_ROOT")
    p.add_argument("--synthesis", required=True, metavar="SYNTHESIS.json")
    p.add_argument("--run-dir", required=True, metavar="RUN_DIR")
    p.add_argument("--journeys", metavar="JOURNEYS.json")
    p.add_argument("--force", action="store_true", help="replace an existing resolution file")
    p = sub.add_parser("link", help="query paths and write the exposure contract")
    p.add_argument("resolution", metavar="RESOLUTION.json")
    p.add_argument("--out", metavar="EXPOSURE.json", help="default: exposure.json beside the resolution file")
    p = sub.add_parser("review", help="apply second-look reviews to an exposure contract")
    p.add_argument("exposure", metavar="EXPOSURE.json")
    p.add_argument("review", metavar="REVIEW.json")
    p = sub.add_parser("enrich", help="write journey ids into a copy of the synthesis document")
    p.add_argument("exposure", metavar="EXPOSURE.json")
    p.add_argument("synthesis", metavar="SYNTHESIS.json")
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
    except (ExposureError, JourneyInputError, SynthesisInputError, GraphBuildError, ValueError, OSError) as exc:
        return _fail(str(exc))
    except Exception as exc:  # final guard: an unforeseen failure is still one JSON error, never a traceback
        return _fail(f"unexpected {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    sys.exit(main())
