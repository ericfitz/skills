#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Plan reader batches for discover:docs and merge their extracts into one docs contract.

  docs_fanout.py plan  --run <id> [--budget N] [--batch-size N]
  docs_fanout.py merge --run <id> [--force]

The intermediates have fixed names in the run's scratch directory for `discover:docs` (`ranked.json` read by
`plan`; `plan.json`, `batch-<id>.json` and `extract-<id>.json` beside it); `merge` writes the run's `docs.json`.
A second `merge` in one run is refused unless `--force` replaces it.

Failures follow the dependency-model convention: one {"error": ...} object on stderr, exit 2.
"""

import json
import os
import re
import sys
import uuid
from pathlib import Path

from validate import validate

import runfiles
from jsonargs import JsonErrorParser

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "references" / "contracts" / "docs.schema.json"
DEFAULT_BUDGET = 150
DEFAULT_BATCH_SIZE = 10
MAX_BATCH_SIZE = 50
CONFIDENCE_ORDER = {"low": 0, "medium": 1, "high": 2}
READ_VALUES = ("full", "skimmed", "failed")


class Refusal(Exception):
    pass


def load_schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _props(schema: dict) -> dict:
    return schema["properties"]


def doc_types(schema: dict) -> list:
    return _props(schema)["corpus"]["items"]["properties"]["doc_type"]["enum"]


def authorities(schema: dict) -> list:
    return _props(schema)["corpus"]["items"]["properties"]["authority"]["enum"]


def write_json(path: Path, data) -> None:
    """Write a scratch intermediate as JSON; the run's own files go through the resolver."""
    staged = path.with_name(f".{path.name}.{uuid.uuid4().hex}")
    try:
        staged.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(staged, path)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise


def fail(message: str) -> int:
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return 2


def positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise ValueError(f"not an integer: {text!r}") from None
    if value < 1:
        raise ValueError("must be at least 1")
    return value


# ---------------------------------------------------------------- plan


def check_ranked(ranked, schema: dict) -> list[str]:
    """Return the problems with a ranked.json, naming each offending entry."""
    if not isinstance(ranked, dict):
        return ["ranked.json must be a JSON object"]
    problems = []
    for key in ("sources_available", "unavailable_sources", "documents"):
        if key not in ranked:
            problems.append(f"missing key {key!r}")
        elif not isinstance(ranked[key], list):
            problems.append(f"{key!r} must be a list")
    for key in ("sources_available", "unavailable_sources"):
        if isinstance(ranked.get(key), list):
            problems += [f"{key}: {e}" for e in validate(ranked[key], _props(schema)[key], "$")]
    documents = ranked.get("documents")
    if not isinstance(documents, list):
        return problems
    types = doc_types(schema)
    seen: dict[str, int] = {}
    for i, entry in enumerate(documents, 1):
        label = f"documents[{i}]"
        if not isinstance(entry, dict):
            problems.append(f"{label}: must be an object")
            continue
        for key in ("locator", "doc_type", "title", "last_modified"):
            if key not in entry:
                problems.append(f"{label}: missing key {key!r}")
        locator = entry.get("locator")
        if "locator" in entry:
            if not isinstance(locator, str) or not locator:
                problems.append(f"{label}: locator must be a non-empty string")
            elif locator in seen:
                problems.append(f"{label}: duplicate locator {locator!r} (first at documents[{seen[locator]}])")
            else:
                seen[locator] = i
        if "doc_type" in entry and entry["doc_type"] not in types:
            problems.append(f"{label}: doc_type {entry['doc_type']!r} is not one of {types}")
        if "title" in entry and not isinstance(entry["title"], str):
            problems.append(f"{label}: title must be a string")
        if (
            "last_modified" in entry
            and entry["last_modified"] is not None
            and not isinstance(entry["last_modified"], str)
        ):
            problems.append(f"{label}: last_modified must be a string or null")
        if "why" in entry and not isinstance(entry["why"], str):
            problems.append(f"{label}: why must be a string")
    return problems


def cmd_plan(args) -> int:
    schema = load_schema()
    try:
        run = runfiles.load_run(args.run, script=__file__)
        work = runfiles.scratch(run, "docs")
    except runfiles.RunFilesError as exc:
        return fail(str(exc))
    found = sorted(
        p.name for p in work.iterdir() if p.name == "plan.json" or re.fullmatch(r"(batch|extract)-.*\.json", p.name)
    )
    if found:
        return fail(f"run {run.run_id} already holds {', '.join(found)} in {work}; start a new run")
    ranked_path = work / "ranked.json"
    try:
        ranked = json.loads(ranked_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return fail(f"no ranked.json in {work}; write the ranked candidate list there first")
    except (OSError, UnicodeDecodeError) as exc:
        return fail(f"cannot read {ranked_path}: {exc}")
    except json.JSONDecodeError as exc:
        return fail(f"{ranked_path} is not valid JSON: {exc}")
    problems = check_ranked(ranked, schema)
    if problems:
        return fail("ranked.json is invalid: " + "; ".join(problems))

    plan_id = uuid.uuid4().hex
    docs = []
    deferred = []
    for i, entry in enumerate(ranked["documents"], 1):
        if i <= args.budget:
            docs.append(
                {
                    "corpus_id": f"D{i}",
                    "rank": i,
                    "locator": entry["locator"],
                    "doc_type": entry["doc_type"],
                    "title": entry["title"],
                    "last_modified": entry["last_modified"],
                }
            )
        else:
            why = f"below the {args.budget}-document read budget"
            if entry.get("why"):
                why += f"; {entry['why']}"
            deferred.append(
                {"locator": entry["locator"], "doc_type": entry["doc_type"], "rank": i, "why_deferred": why}
            )
    batches = []
    for n, start in enumerate(range(0, len(docs), args.batch_size), 1):
        batch_id = f"B{n:02d}"
        batches.append(
            {
                "batch_id": batch_id,
                "manifest": str(work / f"batch-{batch_id}.json"),
                "extract": str(work / f"extract-{batch_id}.json"),
                "documents": docs[start : start + args.batch_size],
            }
        )
    plan = {
        "plan_id": plan_id,
        "budget": args.budget,
        "batch_size": args.batch_size,
        "found": len(ranked["documents"]),
        "sources_available": ranked["sources_available"],
        "unavailable_sources": ranked["unavailable_sources"],
        "batches": batches,
        "deferred": deferred,
    }
    for b in batches:
        write_json(
            Path(b["manifest"]),
            {"plan_id": plan_id, "batch_id": b["batch_id"], "extract": b["extract"], "documents": b["documents"]},
        )
    plan_path = work / "plan.json"
    write_json(plan_path, plan)
    print(
        json.dumps(
            {
                "plan": str(plan_path),
                "plan_id": plan_id,
                "found": plan["found"],
                "budgeted": len(docs),
                "deferred": len(deferred),
                "batches": [
                    {"batch_id": b["batch_id"], "manifest": b["manifest"], "extract": b["extract"]} for b in batches
                ],
            }
        )
    )
    return 0


# ---------------------------------------------------------------- merge


def norm(text) -> str:
    """Case-fold, collapse whitespace, drop trailing punctuation."""
    return re.sub(r"[\s.,;:!?]+$", "", re.sub(r"\s+", " ", str(text)).strip()).casefold()


def extract_schema(schema: dict) -> dict:
    props = _props(schema)
    req = json.loads(json.dumps(props["requirements"]["items"]))
    req["required"] = [k for k in req["required"] if k != "id"]
    strings = {"type": "array", "items": {"type": "string"}}
    return {
        "type": "object",
        "required": [
            "plan_id",
            "batch_id",
            "status",
            "documents",
            "requirements",
            "journey_evidence",
            "glossary",
            "domain_invariants",
            "open_questions",
        ],
        "properties": {
            "plan_id": {"type": "string"},
            "batch_id": {"type": "string"},
            "status": {"enum": ["ok", "failed"]},
            "failure_reason": {"type": ["string", "null"]},
            "documents": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["corpus_id", "read"],
                    "properties": {
                        "corpus_id": {"type": "string"},
                        "read": {"enum": list(READ_VALUES)},
                        "authority": {"enum": authorities(schema)},
                        "doc_type": {"enum": doc_types(schema)},
                        "failure_reason": {"type": ["string", "null"]},
                    },
                },
            },
            "requirements": {"type": "array", "items": req},
            "journey_evidence": props["journey_evidence"],
            "glossary": props["glossary"],
            "domain_invariants": strings,
            "open_questions": strings,
        },
    }


def refs_of(item) -> list[dict]:
    return item.get("source_refs") or []


def check_extract(ex: dict, batch: dict, schema: dict) -> tuple[str | None, dict[str, dict]]:
    """Return (failure reason or None, {corpus_id: reader entry} for read documents)."""
    if ex.get("status") == "failed":
        return f"reader reported failure: {ex.get('failure_reason') or 'no reason given'}", {}
    errors = validate(ex, extract_schema(schema))
    if errors:
        return f"extract is invalid: {errors[0]}", {}
    in_batch = {d["corpus_id"] for d in batch["documents"]}
    entries: dict[str, dict] = {}
    for entry in ex["documents"]:
        cid = entry["corpus_id"]
        if cid not in in_batch:
            return f"extract cites a document outside its batch: {cid}", {}
        if cid in entries:
            return f"extract is invalid: duplicate corpus_id {cid}", {}
        if entry["read"] != "failed" and "authority" not in entry:
            return f"extract is invalid: document {cid} was read but has no authority", {}
        entries[cid] = entry
    cited = [
        r["corpus_id"]
        for key in ("requirements", "journey_evidence", "glossary")
        for item in ex[key]
        for r in refs_of(item)
    ]
    for cid in cited:
        if cid not in in_batch:
            return f"extract cites a document outside its batch: {cid}", {}
    for key in ("requirements", "journey_evidence"):
        if any(not refs_of(item) for item in ex[key]):
            return f"extract is invalid: {key} item has empty source_refs", {}
    read = {cid: e for cid, e in entries.items() if e["read"] != "failed"}
    for cid in cited:
        if cid not in read:
            return f"extract cites a document it did not read: {cid}", {}
    return None, entries


def load_extract(batch: dict, plan: dict, schema: dict) -> tuple[str | None, dict | None, dict]:
    # The absolute extract path recorded in plan.json is read as is: a relocated work dir
    # reports every batch as "extract file missing" instead of silently reading other files.
    path = Path(batch["extract"])
    if not path.is_file():
        return "extract file missing", None, {}
    try:
        ex = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        return f"extract file unreadable: {exc}", None, {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        return "extract is not valid JSON", None, {}
    if not isinstance(ex, dict):
        return "extract is invalid: $: expected type object", None, {}
    if ex.get("plan_id") != plan["plan_id"] or ex.get("batch_id") != batch["batch_id"]:
        return "extract does not match this plan", None, {}
    reason, entries = check_extract(ex, batch, schema)
    return reason, (None if reason else ex), entries


def merge_unique(existing: list, new: list, key=lambda v: v) -> None:
    seen = {key(v) for v in existing}
    for v in new:
        if key(v) not in seen:
            existing.append(v)
            seen.add(key(v))


def merge_refs(into: list, new: list, rank_of: dict) -> None:
    merge_unique(into, new, key=lambda r: (r["corpus_id"], r["anchor"]))
    into.sort(key=lambda r: rank_of.get(r["corpus_id"], 0))


def merge_requirements(items: list, rank_of: dict) -> list:
    merged: dict[tuple, dict] = {}
    for item in items:
        key = (norm(item["statement"]), item["modality"])
        if key not in merged:
            merged[key] = json.loads(json.dumps(item))
            continue
        cur = merged[key]
        refs = cur["source_refs"]
        merge_refs(refs, item["source_refs"], rank_of)
        for field in ("actors", "acceptance_criteria", "preconditions_stated"):
            if field in item:
                merge_unique(cur.setdefault(field, []), item[field])
        if CONFIDENCE_ORDER[item["confidence"]] > CONFIDENCE_ORDER[cur["confidence"]]:
            cur["confidence"] = item["confidence"]
    out = list(merged.values())
    for n, req in enumerate(out, 1):
        req["id"] = f"R{n}"
    return [{"id": r.pop("id"), **r} for r in out]


def first_ref(item, rank_of: dict) -> str:
    """The corpus id of the item's best-ranked source ref."""
    ids = [r["corpus_id"] for r in refs_of(item)]
    return min(ids, key=lambda c: rank_of.get(c, 0)) if ids else "an unknown document"


def merge_glossary(items: list, rank_of: dict) -> tuple[list, list[str]]:
    merged: dict[str, dict] = {}
    origin: dict[str, str] = {}
    questions: list[str] = []
    for item in items:
        key = norm(item["term"])
        if key not in merged:
            merged[key] = json.loads(json.dumps(item))
            origin[key] = first_ref(item, rank_of)
            continue
        cur = merged[key]
        if norm(item["definition"]) != norm(cur["definition"]):
            other = first_ref(item, rank_of)
            where = f"within {other}" if other == origin[key] else f"in {origin[key]} and {other}"
            q = (
                f"Glossary term {cur['term']!r} is defined differently {where}; "
                f"the definition from {origin[key]} was kept."
            )
            if q not in questions:
                questions.append(q)
        merge_refs(cur.setdefault("source_refs", []), refs_of(item), rank_of)
    return list(merged.values()), questions


def merge_evidence(items: list, rank_of: dict) -> list:
    merged: dict[tuple, dict] = {}
    for item in items:
        key = (norm(item["narrative"]), norm(item.get("actor") or ""), norm(item.get("entry_point_hint") or ""))
        if key not in merged:
            merged[key] = json.loads(json.dumps(item))
        else:
            merge_refs(merged[key]["source_refs"], item["source_refs"], rank_of)
    return list(merged.values())


def merge_strings(items: list[str]) -> list[str]:
    out: list[str] = []
    merge_unique(out, items, key=norm)
    return out


def item_order(batch_index: int):
    def key(pair):
        pos, item, ranks = pair
        refs = [ranks[r["corpus_id"]] for r in refs_of(item) if r["corpus_id"] in ranks]
        return (min(refs) if refs else 0, batch_index, pos)

    return key


def build_contract(plan: dict, schema: dict) -> tuple[dict, dict]:
    ranks = {d["corpus_id"]: d["rank"] for b in plan["batches"] for d in b["documents"]}
    corpus, deferred = [], list(plan["deferred"])
    failed_batches: list[str] = []
    failed_documents = 0
    collected = {k: [] for k in ("requirements", "journey_evidence", "glossary", "domain_invariants", "open_questions")}

    def defer(doc, why):
        nonlocal failed_documents
        failed_documents += 1
        deferred.append(
            {"locator": doc["locator"], "doc_type": doc["doc_type"], "rank": doc["rank"], "why_deferred": why}
        )

    for index, batch in enumerate(plan["batches"]):
        reason, ex, entries = load_extract(batch, plan, schema)
        if reason is not None:
            failed_batches.append(batch["batch_id"])
            for doc in batch["documents"]:
                defer(doc, f"batch {batch['batch_id']}: {reason}")
            continue
        for doc in batch["documents"]:
            entry = entries.get(doc["corpus_id"])
            if entry is None:
                defer(doc, "not reported by its batch reader")
            elif entry["read"] == "failed":
                defer(doc, f"reader could not read the document: {entry.get('failure_reason')}")
            else:
                corpus.append(
                    {
                        "id": doc["corpus_id"],
                        "locator": doc["locator"],
                        "doc_type": entry.get("doc_type", doc["doc_type"]),
                        "title": doc["title"],
                        "last_modified": doc["last_modified"],
                        "authority": entry["authority"],
                        "read": entry["read"],
                    }
                )
        for key in ("requirements", "journey_evidence", "glossary"):
            keyfn = item_order(index)
            collected[key] += [(keyfn((pos, item, ranks)), item) for pos, item in enumerate(ex[key])]
        for key in ("domain_invariants", "open_questions"):
            collected[key] += ex[key]

    def in_rank_order(key):
        return [item for _, item in sorted(collected[key], key=lambda t: t[0])]

    corpus.sort(key=lambda c: ranks[c["id"]])
    deferred.sort(key=lambda d: d["rank"])
    glossary, glossary_questions = merge_glossary(in_rank_order("glossary"), ranks)
    contract = {
        "contract_version": "1.0.0",
        "sources_available": plan["sources_available"],
        "unavailable_sources": plan["unavailable_sources"],
        "corpus": corpus,
        "deferred": deferred,
        "requirements": merge_requirements(in_rank_order("requirements"), ranks),
        "journey_evidence": merge_evidence(in_rank_order("journey_evidence"), ranks),
        "glossary": glossary,
        "domain_invariants": merge_strings(collected["domain_invariants"]),
        "open_questions": merge_strings(collected["open_questions"] + glossary_questions),
        "coverage_confidence": (
            "low" if not corpus else "partial" if deferred or plan["unavailable_sources"] else "high"
        ),
    }
    stats = {
        "failed_batches": failed_batches,
        "failed_documents": failed_documents,
        "below_budget": len(plan["deferred"]),
    }
    return contract, stats


def check_plan(plan, schema: dict) -> list[str]:
    """Shape errors in a plan.json (hand-damaged or left over from another tool)."""
    props = _props(schema)
    document = {
        "type": "object",
        "required": ["corpus_id", "rank", "locator", "doc_type", "title", "last_modified"],
        "properties": {
            "corpus_id": {"type": "string"},
            "rank": {"type": "integer"},
            "locator": {"type": "string"},
            "doc_type": props["corpus"]["items"]["properties"]["doc_type"],
            "title": {"type": "string"},
            "last_modified": {"type": ["string", "null"]},
        },
    }
    batch = {
        "type": "object",
        "required": ["batch_id", "extract", "documents"],
        "properties": {
            "batch_id": {"type": "string"},
            "extract": {"type": "string"},
            "documents": {"type": "array", "items": document},
        },
    }
    plan_schema = {
        "type": "object",
        "required": ["plan_id", "found", "sources_available", "unavailable_sources", "batches", "deferred"],
        "properties": {
            "plan_id": {"type": "string"},
            "found": {"type": "integer"},
            "sources_available": props["sources_available"],
            "unavailable_sources": props["unavailable_sources"],
            "deferred": props["deferred"],
            "batches": {"type": "array", "items": batch},
        },
    }
    errors = validate(plan, plan_schema)
    if errors:
        return errors
    batch_ids = [b["batch_id"] for b in plan["batches"]]
    corpus_ids = [d["corpus_id"] for b in plan["batches"] for d in b["documents"]]
    for label, ids in (("batch_id", batch_ids), ("corpus_id", corpus_ids)):
        repeated = sorted({i for i in ids if ids.count(i) > 1})
        if repeated:
            errors.append(f"duplicate {label} {repeated[0]!r} in plan.json")
    return errors


def cmd_merge(args) -> int:
    schema = load_schema()
    try:
        run = runfiles.load_run(args.run, script=__file__)
        work = runfiles.scratch(run, "docs")
    except runfiles.RunFilesError as exc:
        return fail(str(exc))
    plan_path = work / "plan.json"
    if not plan_path.is_file():
        return fail(f"no plan.json in {work}; run plan first")
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
    except OSError as exc:
        return fail(f"{plan_path} is unreadable: {exc}")
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return fail(f"{plan_path} is not valid JSON: {exc}")
    problems = check_plan(plan, schema)
    if problems:
        return fail(f"plan.json is invalid: {problems[0]}")
    contract, stats = build_contract(plan, schema)
    errors = validate(contract, schema)
    if errors:
        return fail(f"merged contract is invalid: {errors[0]}")
    try:
        out = runfiles.write_json(run, "docs.json", contract, force=args.force)
    except runfiles.RunFilesError as exc:
        return fail(str(exc))
    except OSError as exc:
        return fail(f"cannot write docs.json: {exc}")
    print(
        json.dumps(
            {
                "out": str(out),
                "found": plan["found"],
                "read": len(contract["corpus"]),
                "deferred": len(contract["deferred"]),
                "below_budget": stats["below_budget"],
                "failed_batches": stats["failed_batches"],
                "failed_documents": stats["failed_documents"],
                "requirements": len(contract["requirements"]),
                "journey_evidence": len(contract["journey_evidence"]),
                "glossary": len(contract["glossary"]),
                "coverage_confidence": contract["coverage_confidence"],
            }
        )
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = JsonErrorParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True, parser_class=JsonErrorParser)
    p = sub.add_parser("plan", help="cut a ranked document list into reader batches")
    p.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    p.add_argument("--budget", type=positive_int, default=DEFAULT_BUDGET)
    p.add_argument("--batch-size", type=positive_int, default=DEFAULT_BATCH_SIZE)
    m = sub.add_parser("merge", help="merge reader extracts into one docs contract")
    m.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    m.add_argument("--force", action="store_true", help="replace the run's docs.json (a fix loop)")
    args = parser.parse_args(argv)
    if args.command == "plan" and args.batch_size > MAX_BATCH_SIZE:
        return fail(f"usage: --batch-size must be at most {MAX_BATCH_SIZE}")
    return cmd_plan(args) if args.command == "plan" else cmd_merge(args)


if __name__ == "__main__":
    sys.exit(main())
