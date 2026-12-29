#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Set `package_graph` in a run's draft synthesis.json: component, file, package and package-to-package paths.

Read-only toward the target: this reads the run's sealed `syft.json`, `topology.json` and `ids.json` and the files
under its scan root. It resolves no names, opens no sockets, and runs no build.

Usage:
    uv run --script pkggraph.py --run RUN_ID
    python3 pkggraph.py --run RUN_ID   # fallback; no deps

Only `package_graph` and `scanned_image` of the draft and one entry of `assumptions`, which starts `package_graph: `
and says what the section does not cover, are set; a second run sets them again. `scanned_image` is the reference and
digest in the run's `syft-image.json`, set whether or not `package_graph` can be (a run with no `syft.json` gets it
too), and removed when the run has no such file. Sealing without `package_graph` must keep it.
The draft is replaced atomically and a JSON summary of counts is printed. The section is one profile per lockfile or
requirements file. Saving the draft again from a copy without the section loses it, so run this again after such a
save, then seal it with validate.py.

Exit codes:
    0  section written and summary printed; or the run has no sealed `syft.json` because the package scan
       failed, so only the assumption and `scanned_image` are written, nothing is printed on stdout and the reason is on
       stderr
    2  the run, its draft, its scan root or one of its inputs is unusable (no draft includes a synthesis.json that
       is already sealed, and so is a `syft.json` that went with the run directory while `package.json` does not say
       the scan failed); the draft is left as it was
"""

import json
import sys

import stagedwrite
from depgraph import _component_ids
from repowalk import walk_repo

import runfiles
from jsonargs import JsonErrorParser
from pkggraphlib.packages import pip_files_without_profile, read_profiles
from pkggraphlib.sources import contain, trace

DRAFT_KEY = "synthesis.json"
CLAIM = "package_graph: "


def _fail(message):
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return 2


def build(run):
    """(the `package_graph` section, its counts) for a run; needs no draft."""
    syft = runfiles.read_json(run, "syft.json")
    topology = runfiles.read_json(run, "topology.json")
    ids = runfiles.read_json(run, "ids.json")
    root = run.scan_root
    if not root.is_dir():
        raise runfiles.RunFilesError(
            f"run {run.run_id}: scan root {root} does not exist; run depscan.py --run {run.run_id} to extract it"
        )
    components, _ = _component_ids(topology, ids)
    paths, _ = walk_repo(root)
    profiles, depends = read_profiles(syft, root, paths)
    links, counts = trace(root, paths, profiles)
    files = sorted({edge["from"].removeprefix("file:") for edge in links})
    contains, outside, shared = contain(files, components)

    packages = {}  # purl -> node
    for profile_id, profile in sorted(profiles.items()):
        for package in (p for versions in profile.packages.values() for p in versions):
            node = packages.setdefault(
                package.id,
                {"id": package.id, "kind": "package", "name": package.name, "version": package.version, "profiles": []},
            )
            node["profiles"].append(profile_id)
    for node in packages.values():
        node["evidence"] = list(node["profiles"])  # a profile's id is its path
    holding = {edge["from"] for edge in contains}
    nodes = [
        *packages.values(),
        *({"id": f"file:{path}", "kind": "file", "name": path, "evidence": [path]} for path in files),
        *(
            {"id": c["id"], "kind": "component", "name": c["name"], "evidence": sorted(set(c["evidence"]))}
            for c in components
            if c["id"] in holding
        ),
    ]
    edges = [*contains, *links, *depends]
    section = {
        "profiles": [
            {"id": i, "ecosystem": p.ecosystem, "relationships": p.relationships} for i, p in sorted(profiles.items())
        ],
        "nodes": sorted(nodes, key=lambda n: n["id"]),
        "edges": sorted(edges, key=lambda e: (e["from"], e["to"], e["kind"], e.get("profile", ""))),
    }
    summary = {
        "profiles": len(section["profiles"]),
        "nodes": len(section["nodes"]),
        "edges": len(section["edges"]),
        "unavailable": [p["id"] for p in section["profiles"] if p["relationships"] == "unavailable"],
        "unmatched": {k.removeprefix("unmatched:"): n for k, n in counts.items() if k.startswith("unmatched:")},
        "pinned_elsewhere": {k.removeprefix("elsewhere:"): n for k, n in counts.items() if k.startswith("elsewhere:")},
        "unparsed": counts["unparsed"],
        "files_in_no_component": outside,
        "files_in_several_components": shared,
        "unreadable_manifests": sorted({p.unreadable for p in profiles.values() if p.unreadable}),
        "pip_files_without_profile": pip_files_without_profile(root, paths),
        "links_unlisted": {i: p.unlisted for i, p in sorted(profiles.items()) if p.unlisted},
        "lockfiles_not_read": [i for i, p in sorted(profiles.items()) if p.unread],
    }
    return section, summary


def _gaps(summary):
    """What the section does not cover, one phrase per nonzero count."""

    def per_language(counts):
        return ", ".join(f"{n} {language}" for language, n in sorted(counts.items()))

    def named(paths):
        """The first five; the printed summary lists them all."""
        return ", ".join(paths[:5]) + (f" and {len(paths) - 5} more" if len(paths) > 5 else "")

    phrases = (
        (per_language(summary["unmatched"]), "imported names matched no single pinned package ({})"),
        (per_language(summary["pinned_elsewhere"]), "imported names are pinned only by a profile elsewhere ({})"),
        (summary["unparsed"], "source or manifest files not parsed: {}"),
        (summary["files_in_no_component"], "files in no component: {}"),
        (
            summary["files_in_several_components"],
            "files counted for several components, so one may be given a library only another uses: {}",
        ),
        (named(summary["unavailable"]), "no package relationships were found for {}"),
        (
            named(summary["unreadable_manifests"]),
            "the project's own name is unknown, so it may appear as its own package: {} did not parse",
        ),
        (
            named(summary["pip_files_without_profile"]),
            "packages pinned only in these files are missing, because syft skips their names: {}",
        ),
        (sum(summary["links_unlisted"].values()), "links to packages that syft does not list: {}"),
        (
            named(summary["lockfiles_not_read"]),
            "links come from syft, which misses some, because these lockfiles could not be read: {}",
        ),
    )
    return [phrase.format(value) for value, phrase in phrases if value]


def _assume(document, gaps):
    """Replace this script's own entry of `assumptions`; no gaps leaves none."""
    kept = [a for a in document.get("assumptions") or [] if not str(a.get("claim", "")).startswith(CLAIM)]
    if gaps:
        why = "imports and declarations are matched by name against lockfiles; nothing was installed or resolved"
        kept.append({"claim": CLAIM + "; ".join(gaps), "why_unconfirmed": why})
    document["assumptions"] = kept


def main(argv=None):
    parser = JsonErrorParser(prog="pkggraph.py", description="Set package_graph in a run's draft synthesis.json.")
    parser.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    args = parser.parse_args(argv)

    try:
        run = runfiles.load_run(args.run, script=__file__)
        scanned = runfiles.is_sealed(run, "syft.json")
        # tool output is not stored, so a restored run has package.json without the scan it was made from
        if (
            not scanned
            and runfiles.is_sealed(run, "package.json")
            and runfiles.read_json(run, "package.json")["categories"]["package"]["status"] != "failed"
        ):
            return _fail(
                f"run {run.run_id}: syft.json went with the run directory, and package.json does not say the "
                "package scan failed; start a new run"
            )
        section, summary = build(run) if scanned else (None, None)
        image = None
        if runfiles.is_sealed(run, "syft-image.json"):
            image = runfiles.read_json(run, "syft-image.json")
        draft = runfiles.draft_path(run, DRAFT_KEY)
        text = runfiles.read_draft(run, DRAFT_KEY)
        runfiles.check_document(run, runfiles.TABLE[DRAFT_KEY], draft, text)  # a JSON object of this run
        document = runfiles.parse_json(text)
        if scanned:
            document["package_graph"] = section
        document.pop("scanned_image", None)
        if image:
            document["scanned_image"] = {"ref": image["ref"], "digest": image["digest"]}
        _assume(document, _gaps(summary) if scanned else ["not built, the package scan failed"])
        stagedwrite.write_text(draft, json.dumps(document, indent=2) + "\n")
    except runfiles.RunFilesError as exc:
        return _fail(str(exc))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        # syft.json is another tool's format and the draft and topology are written by agents.
        return _fail(f"cannot build package_graph: {type(exc).__name__}: {exc}")
    if not scanned:
        sys.stderr.write(
            f"pkggraph.py: run {run.run_id} has no sealed syft.json (the package scan failed); "
            "no package_graph written\n"
        )
        return 0
    print(json.dumps({"draft": str(draft), **summary}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
