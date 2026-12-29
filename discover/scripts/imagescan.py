#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Write the OS packages of a named container image as the run's syft-image.json.

Naming the image is the permission to pull it: syft asks docker, then podman, then the registry. Nothing is run
from the image.

Usage:
    python3 imagescan.py --run RUN_ID --image REF
    python3 imagescan.py --run RUN_ID --image REF   # fallback; no deps

The file holds the reference, the image's digest and its apk, deb and rpm packages with the links between them. A
run holds one; a second image needs a new run. syft runs in the run's scratch directory, so it reads no `.syft.yaml`
of the repository, and in a process group of its own, which is killed after 15 minutes and when the script is
interrupted or terminated. A script killed with SIGKILL leaves syft running.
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
import signal
import subprocess
import sys

import runfiles
from depscanlib.ospackages import NAME, VERSION_CHARS
from jsonargs import JsonErrorParser

KEY = "syft-image.json"
# [registry:port/]path[/path...][:tag][@sha256:digest]. No leading "-", so it is never read as an option.
REF = re.compile(
    r"(?=[a-z0-9])(?:[a-z0-9.-]+:[0-9]+/)?[a-z0-9._-]+(?:/[a-z0-9._-]+)*"
    r"(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?(?:@sha256:[0-9a-f]{64})?"
)
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
ECOSYSTEMS = ("apk", "deb", "rpm")
# What a Dockerfile's version may hold, and the "^" of an rpm snapshot; _text caps the length.
VERSION = re.compile(f"[{VERSION_CHARS}^-]*")
# shortcut: one image per run; upgrade when a repository needs several in one report.
# shortcut: more syft output, more packages, or a longer name, version or purl, than this refuses the image; raise it
# when a real image is refused.
MAX_BYTES = 100_000_000
MAX_PACKAGES = 20_000
MAX_TEXT = 1000
TIMEOUT = 15 * 60  # seconds for one syft scan, the pull included
STDERR_TAIL = 64 * 1024  # bytes of syft's stderr read for the error
MAX_REASON = 1000  # characters of it that are repeated
# The characters of a package URL: no quote, bracket, backslash or anything outside ASCII.
PURL = re.compile(r"[A-Za-z0-9._~%+$:/@?=&,#-]*")
ANSI = re.compile(r"\x1b\[[0-9;]*m")
# A name of a secret with its ":", a scheme, or any "="; the word that follows goes.
SECRET = re.compile(
    r"(?i)((?:token|secret|passw(?:or)?d|pwd|api[_-]?key|access[_-]?key|authorization|credential|cookie)"
    r"""[\w-]*["']?\s*:\s*|\b(?:bearer|basic)\s+|=\s*)(?:(?:bearer|basic|token)\s+)?("[^"]*"?|'[^']*'?|[^\s&"']+)"""
)


class ScanError(Exception):
    """syft could not be run, or its output cannot be used."""


def _fail(message):
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return 2


def _redacted(line):
    """`line` without what may be a password or a token. It removes too much rather than too little."""
    line = re.sub(r"(?<=://)[^/\s@]*@", "", line)
    # An "@" still there, other than a digest's, may end a user and password, and where they start cannot be told.
    ends = [m.start() for m in re.finditer(r"@(?!sha256:[0-9a-f]{64})", line)]
    if ends:
        line = "[redacted]" + line[ends[-1] :]
    return SECRET.sub(r"\1[redacted]", line)


def _reason(lines):
    """syft's error, from its last ERROR line on (else its last line), as one redacted line."""
    lines = [line for line in (ANSI.sub("", line).strip() for line in lines) if line]
    first = next((i for i in reversed(range(len(lines))) if "ERROR" in lines[i]), len(lines) - 1)
    return " ".join(map(_redacted, lines[max(first, 0) :]))[:MAX_REASON] or "it printed no error"


def _run(command, **kwargs):
    """The exit status of `command`, run in a process group of its own that does not outlive this call."""

    def stop(number, _frame):
        raise SystemExit(128 + number)

    previous = {
        n: signal.signal(n, stop) for n in (signal.SIGTERM, signal.SIGHUP) if signal.getsignal(n) != signal.SIG_IGN
    }
    process = None
    try:
        process = subprocess.Popen(command, start_new_session=True, **kwargs)
        return process.wait(timeout=TIMEOUT)
    finally:
        if process:
            # the group has gone, or only a process not yet reaped is left in it
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        for number, handler in previous.items():
            signal.signal(number, handler)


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
    command = ["syft", "scan", "--from", "docker,podman,registry", "--output", "syft-json", ref]
    try:
        with _unnamed(scratch) as out, _unnamed(scratch) as err:
            # syft loads .syft.yaml and .syft/config.yaml from where it starts, which may be the scanned repository.
            status = _run(command, stdout=out, stderr=err, cwd=scratch)
            out.seek(0)
            data = out.read(MAX_BYTES + 1)
            size = err.seek(0, os.SEEK_END)
            err.seek(max(0, size - STDERR_TAIL))
            tail = err.read()
    except FileNotFoundError:
        raise ScanError("syft is not on PATH") from None
    except subprocess.TimeoutExpired:
        raise ScanError(f"syft did not finish in {TIMEOUT} seconds and was stopped") from None
    # The first line of a cut file may be the end of a secret whose name was cut off.
    said = _reason(tail.decode(errors="replace").splitlines()[size > STDERR_TAIL :])
    if status:
        raise ScanError(f"syft exited {status}: {said}")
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


def _package(artifact):
    """One artifact's package, refused unless it reads as an OS package of its ecosystem."""
    kind = artifact["type"]
    name = _text(artifact.get("name"), "package name")
    version = _text(artifact.get("version"), "package version", empty=True)
    purl = _text(artifact.get("purl"), "package URL", empty=True)
    # apk keeps a `--virtual` group as a package whose name starts with a dot.
    if not NAME.fullmatch(name.removeprefix(".") if kind == "apk" else name):
        raise ScanError("syft output: a package name is not an OS package name")
    if not VERSION.fullmatch(version):
        raise ScanError("syft output: a package version is not a version")
    if not PURL.fullmatch(purl):
        raise ScanError("syft output: a package URL holds a character no package URL has")
    if not purl.startswith(f"pkg:{kind}/"):
        raise ScanError(f"syft output: the package URL of a {kind} package is not pkg:{kind}/")
    return {"name": name, "version": version, "ecosystem": kind, "purl": purl, "depends_on": set()}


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
        package = _package(artifact)
        key = package["ecosystem"], package["name"]
        found.setdefault(key, package)
        placed[artifact.get("id")] = key
    if len(found) > MAX_PACKAGES:
        raise ScanError(f"syft found more than {MAX_PACKAGES} packages")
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
    except runfiles.RunFilesError as exc:
        # with a cause, the failure was not the refusal of a second image: its text names what to repair
        if exc.__cause__ or not runfiles.is_sealed(run, KEY):
            raise
        raise ScanError(_held(run)) from None  # another scan of this run finished first


def main(argv=None):
    parser = JsonErrorParser(prog="imagescan.py", description="List the OS packages of a named container image.")
    parser.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    parser.add_argument("--image", required=True, help="image reference, such as alpine:3.20; it is pulled if needed")
    args = parser.parse_args(argv)

    if not REF.fullmatch(args.image):
        return _fail(f"{args.image[:200]!r} is not an image reference")
    try:
        run = runfiles.load_run(args.run, script=__file__)
        if runfiles.is_sealed(run, KEY):  # before a pull that could not be saved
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
