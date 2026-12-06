#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Write the shared id list for a run's discover:topology contract.

Reads the run's sealed topology contract and derives `component:<slug>` and `service:<slug>` ids with the same
function depgraph.py uses, so every script and skill agrees on them. The list is the run's `ids.json`.

Usage:
    uv run --script idmap.py --run RUN_ID [--force]

Writes the run's ids file once and prints its path; a second write needs --force. Once an envelope or the
synthesis is sealed, the ids it was derived from are frozen and even --force is refused.

Exit codes:
    0  the ids file was written
    2  nothing written: the run or its topology is unusable, a list entry lacks a string `name`, a name cannot
       be slugged, two names collide even after the fallback, or the ids file already exists or is frozen
"""

import json
import sys

import runfiles
from depgraphlib.ids import assign_ids
from jsonargs import JsonErrorParser

SERVICE_SOURCES = ("real_dependencies", "external_third_parties")


def _fail(message):
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return 2


def _names(topology, key):
    entries = topology.get(key)
    if entries is None:
        return []
    if not isinstance(entries, list):
        raise ValueError(f"{key} must be a list, got {type(entries).__name__}")
    names = []
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ValueError(f"{key}[{i}] is not an object")
        if not isinstance(entry.get("name"), str):
            raise ValueError(f"{key}[{i}] has no string `name`")
        names.append(entry["name"])
    return names


def build_document(topology):
    component_names = _names(topology, "components")
    component_ids = assign_ids(component_names, "component")
    component_parts = {cid.partition(":")[2] for cid in component_ids.values()}

    sources = {}
    for key in SERVICE_SOURCES:
        for name in _names(topology, key):
            sources.setdefault(name, key)
    service_ids = assign_ids(list(sources), "service")

    services, skipped = [], []
    for name, sid in service_ids.items():
        if sid.partition(":")[2] in component_parts:
            skipped.append(
                {
                    "name": name,
                    "reason": f"matches component:{sid.partition(':')[2]}; the system's own listener, not a service",
                }
            )
        else:
            services.append({"id": sid, "name": name, "source": sources[name]})
    return {
        "components": sorted(({"id": cid, "name": n} for n, cid in component_ids.items()), key=lambda e: e["id"]),
        "services": sorted(services, key=lambda e: e["id"]),
        "skipped": sorted(skipped, key=lambda e: e["name"]),
    }


def main(argv=None):
    parser = JsonErrorParser(
        prog="idmap.py", description="Write the shared component/service id list for a run's topology contract."
    )
    parser.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    parser.add_argument("--force", action="store_true", help="replace the run's existing ids file")
    args = parser.parse_args(argv)

    try:
        run = runfiles.load_run(args.run, script=__file__)
        topology = runfiles.read_json(run, "topology.json")
        document = build_document(topology)
        print(runfiles.write_json(run, "ids.json", document, force=args.force))
    except runfiles.RunFilesError as exc:
        hint = " (pass --force to replace it)" if "already exists" in str(exc) else ""
        return _fail(f"{exc}{hint}")
    except (ValueError, TypeError) as exc:
        return _fail(f"ids: {exc}")
    except OSError as exc:
        return _fail(f"file system error: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
