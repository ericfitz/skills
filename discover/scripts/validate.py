#!/usr/bin/env python3
"""Validate a JSON file against a dependency-model contract.

Usage: validate.py <contract-name> --run <id> [<key>]
       validate.py <contract-name> <file.json> [--personas <file.json>] [--journeys <file.json>]

  With --run the file is a run file named by its key (`<stem>.<ext>`, e.g. `service.json`; it defaults to
  `<contract-name>.json` and is required for `discovery`, which has six). A draft that passes is sealed
  (`validated_by` this script) and its path printed; one that fails stays a draft. A sealed file is
  re-validated in place and never changed. A discovery envelope whose `categories` are not exactly
  the key's stem (a package envelope claimed as `service.json`) is a usage error naming both. A file
  whose content `run_id` is another run's, or absent, is a usage error (exit 2) naming both ids. The
  second form, a path, is removed once every skill passes --run.

  <contract-name> is a schema basename under references/contracts/, e.g.
  `discovery` (any discovery skill's envelope) or `synthesis`. Relative $refs
  between the contracts are resolved.

  After the schema passes, the id-reference rules in contractrefs.py run for
  three contracts:
    personas       persona rules; neither flag is accepted.
    journeys       embedded `personas` against the personas schema, then the
                   journey rules. With --run the run's sealed personas.json is
                   read when the document does not embed personas; in the path
                   form --personas is optional (a usage error when the document
                   also embeds personas); --journeys is not accepted. A
                   persona_id with no personas in scope is an error.
    access-matrix  With --run the run's sealed personas.json and journeys.json
                   are both required (a usage error naming the missing key). In
                   the path form --personas and --journeys are both required.
                   Each is schema-validated first (errors prefixed
                   `personas.json: ` / `journeys.json: ` with --run, else
                   `--personas: ` / `--journeys: `), then the matrix rules run.
  Any other contract accepts neither flag, and --run accepts neither for any
  contract: --personas and --journeys belong to the path form only.

  Exit 0 valid; 1 invalid, with one {"errors": ["<path>: <message>", ...]}
  object on stderr; 2 usage or read error, with one {"error": ...} object on
  stderr. Stdout stays empty except that --run prints the path of the file it
  just sealed (a re-validation in place prints nothing).

Stdlib only. The functions are also imported by tests/schema_check.py.
"""

import json
import sys
from pathlib import Path

import contractrefs
import runfiles
from jsonargs import JsonErrorParser

CONTRACTS = Path(__file__).resolve().parents[1] / "references" / "contracts"


def resolve_refs(schema, base_dir, _seen=None, _root=None):
    """Return schema with local-file $ref pointers replaced by their targets.

    Only relative file refs that stay inside the top-level base_dir are
    supported ("core.schema.json"). Remote refs, JSON-pointer fragments (a `#`
    anywhere in the ref), non-string refs, and refs whose target resolves
    outside the top-level base_dir (an absolute path, or `..` escaping it)
    raise ValueError rather than being silently ignored: a $ref the validator
    skips is a schema that passes everything, which is worse than no schema
    at all. Circular refs are detected on the resolved target path.

    Keys sitting alongside a $ref are merged over the resolved target:
    `properties` merge key-by-key, `required` unions with the target's order
    first, everything else overrides.
    """
    root = Path(base_dir).resolve() if _root is None else _root
    if isinstance(schema, list):
        return [resolve_refs(item, base_dir, _seen, root) for item in schema]
    if not isinstance(schema, dict):
        return schema
    if "$ref" not in schema:
        return {key: resolve_refs(value, base_dir, _seen, root) for key, value in schema.items()}

    ref = schema["$ref"]
    if not isinstance(ref, str):
        raise ValueError(f"unsupported $ref {ref!r}: a $ref must be a string")
    if "://" in ref or "#" in ref:
        raise ValueError(f"unsupported $ref {ref!r}: only local file refs are supported")
    target_path = (Path(base_dir) / ref).resolve()
    if not target_path.is_relative_to(root):
        raise ValueError(f"$ref {ref!r} resolves outside {str(root)!r}")
    seen = set(_seen or ())
    if target_path in seen:
        raise ValueError(f"circular $ref: {ref!r}")

    target = json.loads(target_path.read_text(encoding="utf-8"))
    merged = resolve_refs(target, target_path.parent, seen | {target_path}, root)
    if not isinstance(merged, dict):
        raise ValueError(f"$ref target is not an object: {ref!r}")

    for key, value in schema.items():
        if key == "$ref":
            continue
        value = resolve_refs(value, base_dir, _seen, root)
        current = merged.get(key)
        if key == "properties" and isinstance(current, dict) and isinstance(value, dict):
            merged[key] = {**current, **value}
        elif key == "required" and isinstance(current, list) and isinstance(value, list):
            merged[key] = current + [n for n in value if n not in current]
        else:
            merged[key] = value
    return merged


TYPE_CHECKS = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
}


def validate(instance, schema, path="$", base_dir=None):
    """Return a list of error strings; empty means the instance is valid.

    Pass base_dir to resolve local-file $ref pointers relative to it. The
    resolution happens once, at the top; recursive calls see a flat schema.
    """
    if base_dir is not None:
        schema = resolve_refs(schema, base_dir)
    errors = []

    expected = schema.get("type")
    if expected:
        types = expected if isinstance(expected, list) else [expected]
        if not any(TYPE_CHECKS[t](instance) for t in types if t in TYPE_CHECKS):
            return [f"{path}: expected type {'|'.join(types)}, got {type(instance).__name__}"]

    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: {instance!r} not in enum {schema['enum']!r}")

    if isinstance(instance, dict):
        for name in schema.get("required", []):
            if name not in instance:
                errors.append(f"{path}: missing required property {name!r}")
        props = schema.get("properties", {})
        for name, subschema in props.items():
            if name in instance:
                errors.extend(validate(instance[name], subschema, f"{path}.{name}"))
        extra = schema.get("additionalProperties", True)
        for name in instance:
            if name in props or extra is True:
                continue
            if extra is False:
                errors.append(f"{path}: unexpected property {name!r}")
            elif isinstance(extra, dict):
                errors.extend(validate(instance[name], extra, f"{path}.{name}"))

    if isinstance(instance, list) and len(instance) < schema.get("minItems", 0):
        n = schema["minItems"]
        errors.append(f"{path}: expected at least {n} item{'' if n == 1 else 's'}")

    if isinstance(instance, list) and len(instance) > schema.get("maxItems", len(instance)):
        n = schema["maxItems"]
        errors.append(f"{path}: expected at most {n} item{'' if n == 1 else 's'}")

    if isinstance(instance, list) and "items" in schema:
        for index, item in enumerate(instance):
            errors.extend(validate(item, schema["items"], f"{path}[{index}]"))

    return errors


def _fail(message):
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return 2


def _load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _read(path):
    """Parse a JSON file, or raise _Usage with the standard read message."""
    try:
        return _load(path)
    except (OSError, ValueError) as exc:
        raise _Usage(f"cannot read {path}: {exc}") from exc


class _Usage(Exception):
    pass


def _schema(name):
    return json.loads((CONTRACTS / f"{name}.schema.json").read_text(encoding="utf-8"))


def _prefixed(errors, prefix):
    return [f"{prefix}{e}" for e in errors]


def _repath(errors, prefix):
    """Re-root "$..." error paths under prefix ("$.personas")."""
    return [prefix + e[1:] if e.startswith("$") else e for e in errors]


def _emit(errors):
    json.dump({"errors": errors}, sys.stderr)
    sys.stderr.write("\n")
    return 1


def _personas_difference(embedded, sealed):
    """What differs between a journeys file's embedded personas and the run's sealed personas.json, or ""."""
    embedded = {k: v for k, v in embedded.items() if k != "run_id"}
    sealed = {k: v for k, v in sealed.items() if k != "run_id"}
    if embedded == sealed:
        return ""

    def by_id(doc):
        entries = doc.get("personas") if isinstance(doc, dict) else None
        return {e["id"]: e for e in entries if isinstance(e, dict) and "id" in e} if isinstance(entries, list) else {}

    mine, theirs = by_id(embedded), by_id(sealed)
    parts = [f"persona {i} is not in personas.json" for i in sorted(mine.keys() - theirs.keys())]
    parts += [f"persona {i} is missing from the embedded personas" for i in sorted(theirs.keys() - mine.keys())]
    parts += [f"persona {i} differs" for i in sorted(mine.keys() & theirs.keys()) if mine[i] != theirs[i]]
    keys = sorted(k for k in embedded.keys() | sealed.keys() if k != "personas" and embedded.get(k) != sealed.get(k))
    parts += [f"top-level {k!r} differs" for k in keys]
    return "; ".join(parts) or "the documents differ"


def _check(args, instance, companions=None):
    """Return the error list for the parsed ``instance`` of args.contract, or raise _Usage.

    ``companions`` is the run form's ``{"personas": doc | None, "journeys": doc | None}`` read from the run;
    None is the path form, whose companions come from --personas and --journeys.
    """
    contract = args.contract
    in_run = companions is not None
    needs = {"personas": (False, False), "journeys": (None, False), "access-matrix": (True, True)}
    want_personas, want_journeys = needs.get(contract, (False, False))
    if want_personas is False and args.personas is not None:
        raise _Usage(f"usage: --personas is not accepted for the {contract} contract")
    if want_journeys is False and args.journeys is not None:
        raise _Usage(f"usage: --journeys is not accepted for the {contract} contract")
    if contract == "access-matrix" and not in_run and (args.personas is None or args.journeys is None):
        raise _Usage("usage: the access-matrix contract requires --personas and --journeys")

    def label(name):
        return f"{name}.json: " if in_run else f"--{name}: "

    errors = validate(instance, _schema(contract), base_dir=CONTRACTS)
    extra = {}
    if contract == "access-matrix":
        for name in ("personas", "journeys"):
            doc = companions[name] if in_run else _read(getattr(args, name))
            extra[name] = doc
            errors += _prefixed(validate(doc, _schema(name), base_dir=CONTRACTS), label(name))
    if contract == "journeys":
        embedded = isinstance(instance, dict) and "personas" in instance
        if args.personas is not None and embedded:
            raise _Usage("usage: --personas cannot be combined with a journeys file that embeds personas")
        # An embedded personas block is self-contained, but a run has one source of truth: when the run holds a
        # sealed personas.json the embedded block must be that document.
        if embedded and in_run and companions["personas"] is not None and isinstance(instance["personas"], dict):
            difference = _personas_difference(instance["personas"], companions["personas"])
            if difference:
                raise _Usage(
                    f"the embedded personas differ from the run's sealed personas.json ({difference}); "
                    "embed that document unchanged or drop the embedded block"
                )
        supplied_doc = None if embedded else (companions["personas"] if in_run else None)
        if args.personas is not None:
            supplied_doc = _read(args.personas)
        if supplied_doc is not None:
            extra["personas"] = supplied_doc
            errors += _prefixed(validate(supplied_doc, _schema("personas"), base_dir=CONTRACTS), label("personas"))
        if embedded:
            errors += _repath(validate(instance["personas"], _schema("personas"), base_dir=CONTRACTS), "$.personas")
    if errors:
        return errors

    if contract == "personas":
        return contractrefs.persona_errors(instance)
    supplied = (
        _prefixed(contractrefs.persona_errors(extra["personas"]), label("personas")) if "personas" in extra else []
    )
    if contract == "journeys":
        personas = extra.get("personas")
        found = supplied + contractrefs.journey_errors(instance, personas)
        in_scope = personas is not None or "personas" in instance
        if not in_scope and any(isinstance(c, dict) and "persona_id" in c for c in instance["candidates"]):
            fix = "seal personas.json in the run" if in_run else "pass --personas"
            found.append(f"$.candidates: persona_id present but no personas contract in scope; {fix}")
        return found
    if contract == "access-matrix":
        return supplied + contractrefs.matrix_errors(instance, extra["personas"], extra["journeys"])
    return []


def _envelope_keys():
    return sorted(key for key, row in runfiles.TABLE.items() if row.schema == "discovery")


def _run_key(args):
    """The table row of the file --run validates; a key that is not this contract's is a usage error."""
    key = args.file
    if key is None:
        if args.contract == "discovery":
            raise _Usage(f"usage: the discovery contract needs a key; choose from: {', '.join(_envelope_keys())}")
        key = f"{args.contract}.json"
    row = runfiles.TABLE.get(key)
    if row is None or row.schema != args.contract:
        owner = sorted(k for k, r in runfiles.TABLE.items() if r.schema == args.contract)
        raise _Usage(f"usage: {key!r} is not a {args.contract} file; choose from: {', '.join(owner) or 'none'}")
    return key, row


def _tied(key, instance):
    """A discovery envelope must populate exactly the category its key names."""
    categories = instance.get("categories") if isinstance(instance, dict) else None
    stem = key.removesuffix(".json")
    if isinstance(categories, dict) and set(categories) != {stem}:
        raise _Usage(
            f"{key} must hold the {stem} category, but its categories are {sorted(categories)}; "
            f"claim the draft under the key named for the category"
        )


def _companions(run, contract):
    """The run's sealed personas.json and journeys.json this contract reads (None for one it may do without)."""
    wanted = {"journeys": ("personas",), "access-matrix": ("personas", "journeys")}.get(contract, ())
    found = dict.fromkeys(("personas", "journeys"))
    for name in wanted:
        key = f"{name}.json"
        if runfiles.sealed_path(run, key).exists():
            found[name] = runfiles.read_json(run, key)
        elif contract == "access-matrix":
            raise _Usage(
                f"run {run.run_id}: {contract} needs the sealed {key}; seal it with "
                f"`validate.py {name} --run {run.run_id}` first"
            )
    return found


def _check_run(args):
    """Validate the run file; return (errors, path to print on success or None)."""
    key, row = _run_key(args)
    for flag in ("personas", "journeys"):
        if getattr(args, flag) is not None:
            raise _Usage(f"usage: --{flag} is for the path form; --run reads {flag}.json from the run")
    run = runfiles.load_run(args.run, script=__file__)
    companions = _companions(run, args.contract)
    sealed, draft = runfiles.sealed_path(run, key), runfiles.draft_path(run, key)
    if sealed.exists():
        instance = runfiles.read_json(run, key)
        if args.contract == "discovery":
            _tied(key, instance)
        return _check(args, instance, companions), None
    if not draft.is_file():
        raise _Usage(f"run {run.run_id}: neither {draft.name} nor {sealed.name} exists; claim the draft first")
    if row.sealed_by != "validate.py":
        raise _Usage(
            f"{key} is sealed by `runfiles.py seal`, not by validate.py; seal it with --run {run.run_id}, "
            "then validate it in place"
        )
    text = draft.read_text(encoding="utf-8")
    runfiles.check_document(run, row, draft, text)
    instance = json.loads(text)
    if args.contract == "discovery":
        _tied(key, instance)
    errors = _check(args, instance, companions)
    if errors:
        return errors, None
    return [], runfiles.seal(run, key, validated_by="validate.py")


def main(argv):
    parser = JsonErrorParser(prog="validate.py", add_help=False)
    parser.add_argument("contract")
    parser.add_argument("file", nargs="?")
    parser.add_argument("--run")
    parser.add_argument("--personas")
    parser.add_argument("--journeys")
    args = parser.parse_args(argv[1:])
    schema_path = CONTRACTS / f"{args.contract}.schema.json"
    if not schema_path.is_file():
        names = sorted(p.name.removesuffix(".schema.json") for p in CONTRACTS.glob("*.schema.json"))
        return _fail(f"unknown contract {args.contract!r}; choose from: {', '.join(names)}")
    try:
        if args.run is not None:
            errors, sealed = _check_run(args)
            if sealed is not None:
                print(sealed)
        elif args.file is None:
            raise _Usage("usage: validate.py <contract> <file.json>, or validate.py <contract> --run <id> [<key>]")
        else:
            errors = _check(args, _read(args.file))
    except _Usage as exc:
        return _fail(str(exc))
    except runfiles.RunFilesError as exc:
        return _fail(str(exc))
    except OSError as exc:
        return _fail(f"file system error: {exc}")
    return _emit(errors) if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
