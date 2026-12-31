#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Validate the run's resilience contract: schema, status floor, completeness and citations, then seal it.

Read-only toward the target. Rebuilds the worklist from the run's synthesis and depscan files, and the error paths
from the run's call graph when it has one, then checks the
contract against them and against the files under the run's scan root (lines are counted; content is never
printed). The rules are in resiliencelib/check.py.

Usage:
    python3 resilience_check.py --run RUN_ID
    python3 resilience_check.py --run RUN_ID   # fallback

A draft resilience.json (claimed with `runfiles.py draft`) that passes is sealed (validated by this script) and
its path printed; one that fails stays a draft. With no draft, the sealed contract is re-checked and not changed. The
inputs are the run's sealed synthesis.json and depscan.json; a file of another run is refused.

Exit codes:
    0  valid (sealed, path printed; nothing printed for a re-check)
    1  invalid; one "<finding id, dependency, path or $>: <rule>: <detail>" per line on stdout
    2  an input is unreadable or another run's, the worklist cannot be built, the run has no contract to check, or
       the scan root no longer exists (start a new run); {"error": ...} on stderr
"""

import json
import sys

import runfiles
from depscanlib.tree import refuse_changed_tree
from jsonargs import JsonErrorParser
from resiliencelib.check import ScanRootMissing, check_documents
from resiliencelib.evidence import EvidenceError, load_run_inputs
from resiliencelib.modes import load_modes

KEY = "resilience.json"
VALIDATOR = "resilience_check.py"


def _fail(message):
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return 2


def _contract(run):
    """(document, sealed, text): the run's draft, else its sealed contract; text is what a draft was read as."""
    draft = runfiles.draft_path(run, KEY)
    if not draft.is_file():
        if runfiles.is_sealed(run, KEY):
            return runfiles.read_json(run, KEY), True, None
        raise runfiles.RunFilesError(
            f"run {run.run_id}: there is no {KEY} to check; claim the draft with "
            f"`runfiles.py draft [path] --run {run.run_id} {KEY}` and write the contract into it"
        )
    text = runfiles.read_draft(run, KEY)
    runfiles.check_document(run, runfiles.TABLE[KEY], draft, text)
    return json.loads(text), False, text


def main(argv=None):
    parser = JsonErrorParser(prog="resilience_check.py", description="Validate a resilience contract.")
    parser.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    args = parser.parse_args(argv)

    try:
        run = runfiles.load_run(args.run, script=__file__)
        contract, sealed, text = _contract(run)
        synthesis, scan = load_run_inputs(run)
        # an unchanged draft is the stored contract, which a changed tree does not stop from being re-checked
        changed = not sealed and not runfiles.is_unchanged(run, KEY, text)
        if changed and run.scan_root.is_dir():  # check_documents reports a missing root
            refuse_changed_tree(run)
        # a stored contract without `errors` stays valid when the run got its call graph afterwards
        tables = runfiles.read_tables(run) if changed or "errors" in contract else None
        old = tables is None and runfiles.is_sealed(run, "call-graph.json")
        errors = check_documents(
            contract, synthesis, scan, load_modes(), scan_root=run.scan_root, tables=tables, old_graph=old
        )
        if not errors and not sealed:
            print(runfiles.seal(run, KEY, validated_by=VALIDATOR, text=text))
    except (runfiles.RunFilesError, ScanRootMissing, EvidenceError) as exc:
        return _fail(str(exc))
    except OSError as exc:
        return _fail(f"file system error: {exc}")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        return _fail(f"malformed input (contract, synthesis or depscan index): {exc!r}")
    for error in errors:
        line = " ".join(error.split())  # it may hold file names of the repository: what cannot be printed is escaped
        print("".join(c if c.isprintable() else repr(c)[1:-1] for c in line))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
