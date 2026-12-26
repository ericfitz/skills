#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Write the OS packages of a named container image as the run's syft-image.json.

Naming the image is the permission to pull it: syft asks docker, then podman, then the registry. Nothing is run
from the image.

Usage:
    uv run --script imagescan.py --run RUN_ID --image REF
    python3 imagescan.py --run RUN_ID --image REF   # fallback; no deps

The file holds the reference, the image's digest and its apk, deb and rpm packages with the links between them. A
run holds one; a second image needs a new run. syft is killed after 15 minutes.
The summary printed is {"path", "ref", "digest", "packages"}.

Exit codes:
    0  file written and summary printed
    2  REF is not an image reference, syft is missing, failed or printed something unusable, or the run cannot be
       used; nothing is written
"""

import contextlib
import json
import os
import re
import secrets
import subprocess
import sys

import runfiles
from jsonargs import JsonErrorParser

KEY = "syft-image.json"
# [registry:port/]path[/path...][:tag][@sha256:digest]. No leading "-", so it is never read as an option.
REF = re.compile(
    r"(?=[a-z0-9])(?:[a-z0-9.-]+:[0-9]+/)?[a-z0-9._-]+(?:/[a-z0-9._-]+)*"
    r"(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?(?:@sha256:[0-9a-f]{64})?"
)
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
ECOSYSTEMS = ("apk", "deb", "rpm")
# shortcut: one image per run; upgrade when a repository needs several in one report.
# shortcut: more syft output, or a longer name, version or purl, than this refuses the image; raise it when a real
# image is refused.
MAX_BYTES = 100_000_000
MAX_TEXT = 1000
TIMEOUT = 15 * 60  # seconds for one syft scan, the pull included
STDERR_TAIL = 4096  # bytes of syft's stderr read for the error line


class ScanError(Exception):
    """syft could not be run, or its output cannot be used."""


def _fail(message):
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return 2


@contextlib.contextmanager
def _unnamed(directory):
    """A new file in `directory` that loses its name once open: each scan has its own, and a killed one leaves none."""
    path = directory / f"syft-{secrets.token_hex(8)}.raw"
    with path.open("x+b") as handle:
        path.unlink()
        yield handle


def _syft(run, ref):
    """syft's JSON for `ref`. Its output goes to files in the run's scratch, so no more than the limits is read."""
    scratch = runfiles.scratch(run, "package")
    # --from keeps syft from reading a reference such as `dir:x` as a folder.
    command = ["syft", "scan", "--from", "docker,podman,registry", "--quiet", "--output", "syft-json", ref]
    try:
        with _unnamed(scratch) as out, _unnamed(scratch) as err:
            done = subprocess.run(command, stdout=out, stderr=err, check=False, timeout=TIMEOUT)
            out.seek(0)
            data = out.read(MAX_BYTES + 1)
            err.seek(max(0, err.seek(0, os.SEEK_END) - STDERR_TAIL))
            tail = err.read()
    except FileNotFoundError:
        raise ScanError("syft is not on PATH") from None
    except subprocess.TimeoutExpired:
        raise ScanError(f"syft did not finish in {TIMEOUT} seconds and was stopped") from None
    lines = tail.decode(errors="replace").strip().splitlines()
    said = lines[-1][:500] if lines else "it printed no error"
    if done.returncode:
        raise ScanError(f"syft exited {done.returncode}: {said}")
    if len(data) > MAX_BYTES:
        raise ScanError(f"syft printed more than {MAX_BYTES} bytes")
    try:
        return runfiles.parse_json(data)
    except (ValueError, RecursionError):
        raise ScanError(f"syft did not print JSON: {said}") from None


def _text(value, what, empty=False):
    """`value`, refused unless it is short text with no whitespace and no control character."""
    if not isinstance(value, str) or len(value) > MAX_TEXT or not (value or empty):
        raise ScanError(f"syft output: a {what} is not text of at most {MAX_TEXT} characters")
    if " " in value or not value.isprintable():
        raise ScanError(f"syft output: a {what} holds whitespace or a control character")
    return value


def reduce(document):
    """(digest, packages) of syft's JSON: one package per ecosystem and name, linked by name within an ecosystem."""
    metadata = document["source"]["metadata"]
    repo = metadata.get("repoDigests")
    digest = repo[0].partition("@")[2] if repo else metadata.get("manifestDigest")
    if not (isinstance(digest, str) and DIGEST.fullmatch(digest)):
        raise ScanError("syft output: the image digest is not sha256: and 64 hex characters")

    found = {}  # (ecosystem, name) -> package
    placed = {}  # artifact id -> (ecosystem, name)
    for artifact in document["artifacts"]:
        if artifact.get("type") not in ECOSYSTEMS:
            continue
        key = artifact["type"], _text(artifact.get("name"), "package name")
        package = {
            "name": key[1],
            "version": _text(artifact.get("version"), "package version", empty=True),
            "ecosystem": key[0],
            "purl": _text(artifact.get("purl"), "package URL", empty=True),
            "depends_on": set(),
        }
        found.setdefault(key, package)
        placed[artifact.get("id")] = key
    for relation in document.get("artifactRelationships") or []:
        if relation.get("type") != "dependency-of":
            continue
        dependent, dependency = placed.get(relation.get("child")), placed.get(relation.get("parent"))
        if dependent and dependency and dependent != dependency and dependent[0] == dependency[0]:
            found[dependent]["depends_on"].add(dependency[1])
    return digest, [{**p, "depends_on": sorted(p["depends_on"])} for _, p in sorted(found.items())]


def _held(run):
    return f"run {run.run_id} already has its {KEY}; a run holds one image, so start a new run"


def _write(run, document):
    try:
        return runfiles.write_json(run, KEY, document)
    except runfiles.RunFilesError:
        if runfiles.sealed_path(run, KEY).exists():  # another scan of this run finished first
            raise ScanError(_held(run)) from None
        raise


def main(argv=None):
    parser = JsonErrorParser(prog="imagescan.py", description="List the OS packages of a named container image.")
    parser.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    parser.add_argument("--image", required=True, help="image reference, such as alpine:3.20; it is pulled if needed")
    args = parser.parse_args(argv)

    if not REF.fullmatch(args.image):
        return _fail(f"{args.image[:200]!r} is not an image reference")
    try:
        run = runfiles.load_run(args.run, script=__file__)
        if runfiles.sealed_path(run, KEY).exists():  # before a pull that could not be saved
            return _fail(_held(run))
        digest, packages = reduce(_syft(run, args.image))
        path = _write(run, {"ref": args.image, "digest": digest, "packages": packages})
    except (runfiles.RunFilesError, ScanError) as exc:
        return _fail(str(exc))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
        # syft's output is another tool's format.
        return _fail(f"cannot list the image's packages: {type(exc).__name__}: {exc}")
    print(json.dumps({"path": str(path), "ref": args.image, "digest": digest, "packages": len(packages)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
