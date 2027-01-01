"""Semantic validator for the resilience contract.

JSON Schema covers the shape (`validate.validate`); everything else lives here:
the status floor, finding completeness against the worklist, and citation
resolution. Citations name files in the analyzed repository, which is hostile
input: a path is rejected, never opened, when it is absolute, climbs with `..`,
or goes through a symlink that leaves `scan_root`. Files are only counted, and
no file content is ever put in an error.
"""

import json
import re
from pathlib import Path

import validate
from repowalk import is_unsafe_link, read_text

from resiliencelib.errorpaths import build_errors
from resiliencelib.evidence import build_worklist
from resiliencelib.modes import SCAN_KINDS

SCHEMA_PATH = validate.CONTRACTS / "resilience.schema.json"
LINE_RE = re.compile(r"(.*):(-?[0-9]{1,9})")
CONTRACT_VERSION = "1.0.0"
# What the model adds to a path of errorpaths.py; everything else in `errors` is copied from it.
VERDICT = ("result", "reason", "cite", "stops")
# A dropped error reaches nothing that would catch it or stop; a line that stops the process drops nothing; a handler
# either covers the errors or is not known to.
RESULTS_NOT_OF_KIND = {("ignored", "uncaught"), ("stops", "ignored"), ("handler", "uncaught"), ("handler", "ignored")}


def _path_problem(scan_root: Path, rel: str) -> str | None:
    """Why `rel` may not be touched under scan_root, or None. Nothing is opened."""
    if not rel or "\0" in rel:
        return "path is empty or contains a NUL byte"
    if rel.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", rel):
        return "path is absolute"
    parts = rel.replace("\\", "/").split("/")
    if ".." in parts:
        return "path contains '..'"
    root = Path(scan_root)
    try:
        if is_unsafe_link(root, "/".join(parts)):
            return "path goes through a symlink that leaves the repository"
        if not (root / rel).resolve().is_relative_to(root.resolve()):
            return "path resolves outside the repository"
    except (OSError, RuntimeError, ValueError):
        return "path cannot be resolved"
    return None


def _line_count(scan_root: Path, rel: str) -> int:
    return len(read_text(scan_root, rel).splitlines())


def _file_problem(scan_root: Path, rel: str) -> str | None:
    problem = _path_problem(scan_root, rel)
    if problem:
        return problem
    try:
        if not (Path(scan_root) / rel).is_file():
            return "no such file"
    except (OSError, ValueError):
        return "no such file"
    return None


def resolve_citation(scan_root: Path, citation: str) -> str | None:
    """Return an error text, or None when `path:line` names an existing line of a file under scan_root."""
    m = LINE_RE.fullmatch(citation)
    if not m:
        return f"{citation!r} is not path:line"
    rel, line = m.group(1), int(m.group(2))
    problem = _file_problem(scan_root, rel)
    if problem:
        return f"{citation!r}: {problem}"
    total = _line_count(scan_root, rel)
    if not 1 <= line <= total:
        return f"{citation!r}: line {line} is outside 1..{total}"
    return None


def _where_problem(scan_root: Path, where: dict) -> str | None:
    rel = where["path"]
    problem = _path_problem(scan_root, rel)
    if problem:
        return f"{rel!r}: {problem}"
    exists = (Path(scan_root) / rel).exists() or (Path(scan_root) / rel).is_symlink()
    if where["new_file"]:
        if exists:
            return f"{rel!r}: new_file is true but the path exists"
        if where["line"] is not None:
            return f"{rel!r}: new_file is true, so line must be null, got {where['line']}"
        return None
    if _file_problem(scan_root, rel):
        return f"{rel!r}: new_file is false but the path is not an existing file"
    line = where["line"]
    if line is not None:
        total = _line_count(scan_root, rel)
        if not 1 <= line <= total:
            return f"{rel!r}: line {line} is outside 1..{total}"
    return None


def _split(evidence: str) -> tuple[str, int | None]:
    m = LINE_RE.fullmatch(evidence)
    return (m.group(1), int(m.group(2))) if m else (evidence, None)


def _norm_conditions(conditions: list[dict]) -> list[tuple]:
    return sorted((c["anchor_id"], c["kind"], c["subject_id"]) for c in conditions)


def _completeness(findings, items, errors):
    ids = [f["id"] for f in findings if not f["proposed"]]
    seen, dupes = set(), set()
    for i in ids:
        (dupes if i in seen else seen).add(i)
    proposed_ids = [f["id"] for f in findings if f["proposed"]]
    for i in sorted({i for i in proposed_ids if proposed_ids.count(i) > 1 or i in items}):
        errors.append(f"{i}: completeness: duplicate finding id; a proposed finding needs an id of its own")
    for i in sorted(set(items) - seen):
        errors.append(f"{i}: completeness: no finding for this worklist item")
    for i in sorted(seen - set(items)):
        errors.append(f"{i}: completeness: finding is not a worklist item and is not marked proposed")
    for i in sorted(dupes):
        errors.append(f"{i}: completeness: duplicate finding id")
    for f in findings:
        item = items.get(f["id"])
        if f["proposed"] or item is None:
            continue
        for key in ("dependency_id", "dependency_name", "category", "failure_mode"):
            if f[key] != item[key]:
                errors.append(f"{f['id']}: completeness: {key} {f[key]!r} differs from the worklist's {item[key]!r}")
        want, got = item["requirement"], f["requirement"]
        if got["source"] != want["source"]:
            errors.append(
                f"{f['id']}: completeness: requirement.source {got['source']!r} differs from {want['source']!r}"
            )
        if _norm_conditions(got["conditions"]) != _norm_conditions(want["conditions"]):
            errors.append(f"{f['id']}: completeness: requirement.conditions differ from the worklist's")


def _proposed(f, mode_names, dep_ids, errors):
    fid = f["id"]
    if f["proposed"]:
        if f["failure_mode"] in mode_names:
            errors.append(
                f"{fid}: proposed: mode {f['failure_mode']!r} is in the failure-mode table, so it is not proposed"
            )
        if f["dependency_id"] not in dep_ids:
            errors.append(f"{fid}: proposed: dependency_id {f['dependency_id']!r} is not a worklist dependency")
        if not f.get("proposed_reason", "").strip():
            errors.append(f"{fid}: proposed: a proposed finding needs proposed_reason")
    elif f["failure_mode"] not in mode_names:
        errors.append(f"{fid}: proposed: mode {f['failure_mode']!r} is not in the failure-mode table; mark it proposed")


def _needs_low_confidence_gap(f, item, why, assumed, errors):
    """A gap that rests on an unlooked-at repo or sweep is only a low-confidence, assumed gap."""
    fid = f["id"]
    if f["confidence"] != "low":
        errors.append(f"{fid}: low-confidence-gap: {why}; a gap here must have confidence low")
    if fid not in assumed:
        errors.append(f"{fid}: low-confidence-gap: {why}; a gap here must be named in an assumption's finding_ids")


def _status(f, item, unscanned, errors):
    fid, status, handling = f["id"], f["status"], f["handling"]
    if status == "covered" and not handling:
        errors.append(f"{fid}: covered-needs-evidence: covered needs at least one handling item")
    if status == "partial" and not handling:
        errors.append(f"{fid}: partial-needs-evidence: partial needs at least one handling item")
    if status in ("gap", "not_assessable") and handling:
        errors.append(f"{fid}: partial-needs-evidence: {status} cannot have handling items")
    if status == "gap" and item is not None and item["floor_evidence"]:
        errors.append(f"{fid}: gap-with-scanned-evidence: the scan found correlated evidence, so gap is invalid")
    if unscanned and not handling and status != "not_assessable":
        errors.append(
            f"{fid}: not-assessable: every call site is in an unscanned language; the status must be not_assessable"
        )
    if status == "not_assessable" and item is not None and item["floor_evidence"]:
        errors.append(f"{fid}: not-assessable: the scan found correlated evidence, so not_assessable is invalid")
    if status == "not_assessable" and not (unscanned and not handling):
        errors.append(
            f"{fid}: not-assessable: not_assessable needs call sites only in an unscanned language and no handling"
        )
    if bool(f["remediation"]) != (status in ("partial", "gap")):
        errors.append(f"{fid}: remediation: needs at least one item iff the status is partial or gap, got {status}")


def _citations(f, scan_root, errors):
    fid = f["id"]
    cites = [h["evidence"] for h in f["handling"]]
    for r in f["remediation"]:
        cites += [c["evidence"] for c in r["expected_signal"]["conventions"]]
    for c in cites:
        problem = resolve_citation(scan_root, c)
        if problem:
            errors.append(f"{fid}: citation: {problem}")
    for r in f["remediation"]:
        problem = _where_problem(scan_root, r["where"])
        if problem:
            errors.append(f"{fid}: citation: where {problem}")


def _scan_index(scan):
    """{scan key: {(file, line): {record kinds}}} over first-party records."""
    index = {}
    for key in SCAN_KINDS:
        records: dict[tuple, set] = {}
        for r in scan["findings"].get(key, []):
            if r.get("path_class") == "first-party":
                records.setdefault((r["file"], r["line"]), set()).add(r.get("kind"))
        index[key] = records
    return index


def _sources(f, index, assumed, correlated, errors):
    """`correlated` is {(file, line, kind)}: the records the worklist tied to this finding's dependency.

    None when the finding names no worklist dependency; completeness already rejects it then.
    """
    fid = f["id"]
    for h in f["handling"]:
        if h["source"] != "scan":
            continue
        keys = [k for k, kinds in SCAN_KINDS.items() if h["kind"] in kinds]
        file, line = _split(h["evidence"])
        if not keys:
            errors.append(f"{fid}: scan-source: kind {h['kind']!r} has no scan record kind; it cannot be source scan")
        elif not any(h["kind"] in index[k].get((file, line), ()) for k in keys):
            errors.append(f"{fid}: scan-source: {h['evidence']!r} matches no {h['kind']} scan record")
        elif correlated is not None and (file, line, h["kind"]) not in correlated and fid not in assumed:
            errors.append(
                f"{fid}: scan-source: {h['evidence']!r} is a scan record the worklist did not correlate to this "
                "dependency; cite it only with an assumption naming the finding id that says what links it"
            )
    if any(h["source"] == "llm" for h in f["handling"]):
        if f["confidence"] != "low":
            errors.append(f"{fid}: llm-source: a finding with llm handling must have confidence low")
        if fid not in assumed:
            errors.append(
                f"{fid}: llm-source: a finding with llm handling must be named in an assumption's finding_ids"
            )


def _header(contract, worklist, errors):
    if contract["contract_version"] != CONTRACT_VERSION:
        errors.append(f"$: header: contract_version {contract['contract_version']!r} must be {CONTRACT_VERSION!r}")
    for key in ("target", "ref"):
        if contract.get(key) != worklist[key]:
            errors.append(f"$: header: {key} {contract.get(key)!r} differs from the worklist's {worklist[key]!r}")


def _coverage(contract, worklist, scan_root, errors):
    mine_inputs, want_inputs = dict(contract["inputs"]), dict(worklist["inputs"])
    if mine_inputs != want_inputs:
        errors.append("$: coverage: inputs differ from the worklist's")
    mine, want = dict(contract["coverage"]), dict(worklist["coverage"])
    mine_sweep, want_sweep = dict(mine.pop("sweep")), dict(want.pop("sweep"))
    swept = mine_sweep.pop("swept")
    want_sweep.pop("swept")
    if mine != want or mine_sweep != want_sweep:
        errors.append("$: coverage: coverage differs from the worklist's (apart from sweep.swept)")
    counts = {}
    for entry in swept:
        counts[entry["dependency_id"]] = counts.get(entry["dependency_id"], 0) + 1
    for dep in sorted({i["dependency_id"] for i in worklist["items"] if i["needs_sweep"]}):
        if counts.get(dep, 0) != 1:
            errors.append(
                f"$: coverage: {dep} needs a sweep: it must be in sweep.swept once, found {counts.get(dep, 0)}"
            )
    for dep in sorted(
        d
        for d, n in counts.items()
        if n > 1 and d not in {i["dependency_id"] for i in worklist["items"] if i["needs_sweep"]}
    ):
        errors.append(f"$: coverage: {dep} appears more than once in sweep.swept")
    limit = worklist["sweep_limits"]["per_dependency"]
    total = 0
    for entry in swept:
        files = entry["files"]
        total += len(files)
        if len(files) > limit:
            errors.append(f"$: coverage: {entry['dependency_id']} swept {len(files)} files, over the limit of {limit}")
        for rel in files:
            problem = _file_problem(scan_root, rel)
            if problem:
                errors.append(f"$: coverage: {entry['dependency_id']} sweep file {rel!r}: {problem}")
    if total > worklist["sweep_limits"]["total"]:
        errors.append(f"$: coverage: {total} files swept in all, over the limit of {worklist['sweep_limits']['total']}")


def _verdict(path, scan_root, errors):
    pid, result, cite = path["id"], path["result"], path["cite"]
    if (path["reason"] is not None) != (result == "not_determined"):
        errors.append(f"{pid}: errors: not_determined needs a reason and every other result has null, got {result}")
    if (path["stops"] is not None) != (result == "uncaught"):
        errors.append(f"{pid}: errors: uncaught needs stops and every other result has null, got {result}")
    if (path["kind"], result) in RESULTS_NOT_OF_KIND:
        errors.append(f"{pid}: errors: a path of kind {path['kind']} cannot be {result}")
    not_an_error = path["reason"] == "not-an-error"
    if not_an_error and path["kind"] != "ignored":
        errors.append(f"{pid}: errors: not-an-error is for a path of kind ignored, not {path['kind']}")
    some_types = path["reason"] == "some-error-types"
    if some_types and path["kind"] != "handler":
        errors.append(f"{pid}: errors: some-error-types is for a path of kind handler, not {path['kind']}")
    if cite is None:
        if result != "not_determined" or not_an_error or some_types:
            errors.append(f"{pid}: errors: {path['reason'] if not_an_error or some_types else result} needs a cite")
        return
    problem = resolve_citation(scan_root, cite)
    if problem:
        errors.append(f"{pid}: citation: {problem}")
    confirmed = (path["kind"], result) in (("ignored", "ignored"), ("stops", "uncaught"))
    if (confirmed or some_types) and path["steps"][-1:] != [cite]:
        errors.append(f"{pid}: errors: a path of kind {path['kind']} is cited at its last step, not {cite!r}")


def _followed(got, followed, old_graph, scan_root, errors):
    """``got`` is the contract's `errors`, ``followed`` what errorpaths.py lists for the run; None is none."""
    if got is None or followed is None:
        if followed is not None:
            errors.append("$: errors: the run has a call graph, so errors is required; errorpaths.py lists them")
        if got is not None:
            why = "the run's call graph is of an earlier version" if old_graph else "the run has no call graph"
            errors.append(f"$: errors: {why}, so errors cannot be checked; leave errors out")
        return
    want = {entry["dependency_id"]: entry for entry in followed}
    if [entry["dependency_id"] for entry in got] != list(want):
        errors.append(f"$: errors: the dependencies must be these, once each, in this order: {', '.join(want)}")
    for entry in got:
        dependency = entry["dependency_id"]
        if dependency not in want:
            continue
        for key in ("packages", "counted_at", "groups"):
            if entry.get(key) != want[dependency].get(key):
                errors.append(f"{dependency}: errors: {key} differs from errorpaths.py's")
        listed = {path["id"]: path for path in want[dependency]["paths"]}
        if [path["id"] for path in entry["paths"]] != list(listed):
            ids = ", ".join(listed) or "none"
            errors.append(f"{dependency}: errors: the paths must be these, once each, in this order: {ids}")
        for path in entry["paths"]:
            copied = {key: value for key, value in path.items() if key not in VERDICT}
            for key, value in listed.get(path["id"], copied).items():
                if copied[key] != value:
                    errors.append(f"{path['id']}: errors: {key} differs from errorpaths.py's")
            _verdict(path, scan_root, errors)


def check_contract(
    contract: dict,
    worklist: dict,
    scan: dict,
    scan_root: Path,
    modes: list[dict],
    followed: list[dict] | None = None,
    old_graph: bool = False,
) -> list[str]:
    """Return one `"<finding id, dependency, path or $>: <rule>: <detail>"` string per violation; empty means valid."""
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    schema_errors = validate.validate(contract, schema, base_dir=validate.CONTRACTS)
    if schema_errors:
        return [f"$: schema: {e}" for e in schema_errors]

    errors: list[str] = []
    items = {i["id"]: i for i in worklist["items"]}
    by_dep: dict[str, list[dict]] = {}
    for item in worklist["items"]:
        by_dep.setdefault(item["dependency_id"], []).append(item)
    mode_names = {m["mode"] for m in modes}
    index = _scan_index(scan)
    assumed = {i for a in contract["assumptions"] for i in a.get("finding_ids", [])}
    findings = contract["findings"]
    swept_files = {e["dependency_id"]: e["files"] for e in contract["coverage"]["sweep"]["swept"]}

    _header(contract, worklist, errors)
    _completeness(findings, items, errors)
    for f in findings:
        item = None if f["proposed"] else items.get(f["id"])
        siblings = by_dep.get(f["dependency_id"], [])
        unscanned = item["unscanned_language"] if item else any(i["unscanned_language"] for i in siblings)
        _proposed(f, mode_names, set(by_dep), errors)
        _status(f, item, unscanned, errors)
        if f["status"] == "gap" and item is not None:
            if worklist["coverage"]["skipped"] and item["languages"] == {"scanned": [], "skipped": []}:
                _needs_low_confidence_gap(
                    f,
                    item,
                    "the scan skipped a language and this dependency's evidence is in no scanned language",
                    assumed,
                    errors,
                )
            if item["needs_sweep"] and not swept_files.get(item["dependency_id"]):
                _needs_low_confidence_gap(f, item, "the sweep read zero files for this dependency", assumed, errors)
        _citations(f, scan_root, errors)
        pool = [item] if item else siblings
        correlated = {(r["file"], r["line"], r["kind"]) for i in pool for r in i["scanned"]} if pool else None
        _sources(f, index, assumed, correlated, errors)
    _coverage(contract, worklist, scan_root, errors)
    _followed(contract.get("errors"), followed, old_graph, scan_root, errors)
    return errors


class ScanRootMissing(ValueError):
    """The run's scan root no longer exists."""


def check_documents(
    contract: dict,
    synthesis: dict,
    scan: dict,
    modes: list[dict],
    *,
    scan_root: Path,
    tables: dict | None = None,
    old_graph: bool = False,
) -> list[str]:
    """Rebuild the worklist and run check_contract against the files under ``scan_root``.

    ``tables`` are the run's call graph tables, from which the error paths are rebuilt; None when the contract is to
    have no `errors`; ``old_graph`` then says that the run has a graph without all of them.

    ``scan_root`` is the run's (the manifest's), never a field of the scan. Raises EvidenceError (stale or
    malformed input) or ScanRootMissing.
    """
    worklist = build_worklist(synthesis, scan, modes)
    scan_root = Path(scan_root)
    if not scan_root.is_dir():
        raise ScanRootMissing(
            f"scan root {str(scan_root)!r} no longer exists; start a new run (runfiles.py open) "
            "and run depscan.py --run <run_id> to rebuild the index"
        )
    followed = None if tables is None else build_errors(synthesis, worklist, tables, scan_root)
    return check_contract(contract, worklist, scan, scan_root, modes, followed, old_graph)
