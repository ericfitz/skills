#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Validate the run's resilience contract: schema, status floor, completeness and citations, then seal it.

Read-only toward the target. Rebuilds the worklist from the run's synthesis and depscan files, then checks the
contract against it and against the files under the run's scan root (lines are counted; content is never
printed). The rules are in resiliencelib/check.py.

Usage:
    uv run --script resilience_check.py --run RUN_ID
    python3 resilience_check.py --run RUN_ID   # fallback

A draft resilience.json (claimed with `runfiles.py draft`) that passes is sealed (validated by this script) and
its path printed; one that fails stays a draft. A sealed contract is re-checked in place and never changed. The
inputs are the run's sealed synthesis.json and depscan.json, and synthesis.exposure.json when sealed; a file of
another run is refused.

Exit codes:
    0  valid (sealed, path printed; nothing printed for a re-check)
    1  invalid; one "<finding id or $>: <rule>: <detail>" per line on stdout
    2  an input is unreadable or another run's, the worklist cannot be built, the run has no contract to check, or
       the scan root no longer exists (start a new run); {"error": ...} on stderr
"""

import json
import sys

import runfiles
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
    """(document, sealed): the run's sealed contract, else its draft; the resolver checks the run id of either."""
    sealed, draft = runfiles.sealed_path(run, KEY), runfiles.draft_path(run, KEY)
    if sealed.exists():
        return runfiles.read_json(run, KEY), True
    if not draft.is_file():
        raise runfiles.RunFilesError(
            f"run {run.run_id}: there is no {KEY} to check; claim the draft with "
            f"`runfiles.py draft [path] --run {run.run_id} {KEY}` and write the contract into it"
        )
    try:
        text = draft.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise runfiles.RunFilesError(
            f"run {run.run_id}: {draft.name} is unreadable ({exc}); fix it or start a new run"
        ) from exc
    runfiles.check_document(run, runfiles.TABLE[KEY], draft, text)
    return json.loads(text), False


def main(argv=None):
    parser = JsonErrorParser(prog="resilience_check.py", description="Validate a resilience contract.")
    parser.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    args = parser.parse_args(argv)

    try:
        run = runfiles.load_run(args.run, script=__file__)
        contract, sealed = _contract(run)
        synthesis, scan, exposure, digest = load_run_inputs(run)
        errors = check_documents(
            contract,
            synthesis,
            scan,
            load_modes(),
            exposure,
            scan_root=run.scan_root,
            synthesis_sha256=digest,
        )
        if not errors and not sealed:
            print(runfiles.seal(run, KEY, validated_by=VALIDATOR))
    except (runfiles.RunFilesError, ScanRootMissing, EvidenceError) as exc:
        return _fail(str(exc))
    except OSError as exc:
        return _fail(f"file system error: {exc}")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        return _fail(f"malformed input (contract, synthesis or depscan index): {exc!r}")
    for error in errors:
        print(" ".join(error.split()))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
