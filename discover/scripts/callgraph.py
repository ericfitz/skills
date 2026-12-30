#!/usr/bin/env -S uv run --no-config --locked --directory / --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "tree-sitter==0.27.0",
#     "tree-sitter-go==0.25.0",
#     "tree-sitter-javascript==0.25.0",
#     "tree-sitter-python==0.25.0",
#     "tree-sitter-typescript==0.23.2",
# ]
# ///
"""Store every call of a repository's Go, Python and JavaScript/TypeScript source in the run's database.

Read-only in the target: it lists the files with the shared walk and reads them; nothing is executed or imported.

Usage:
    uv run --no-config --locked --directory SCRIPTS --script SCRIPTS/callgraph.py --run RUN_ID

SCRIPTS is this file's directory. Run from the repository under analysis, uv would let it choose the package index
(uv.toml, pyproject.toml) and would run the interpreter of its .venv: --no-config stops the first, --directory the
second. --locked takes the parsers, by hash, from callgraph.py.lock (`uv lock --no-config --script callgraph.py`).

RUN_ID is from `runfiles.py open` or `join`; the run names the target and, with --ref, the commit whose snapshot is
read. It writes the run's call-graph.json and the tables `definitions`, `calls`, `call_targets`, `call_facts` and
`callbacks` in one transaction, and prints {"document": path, "database": path}. A run holds one call graph.

Exit codes:
    0  stored (files left out are listed in the document)
    2  the run cannot be used or already holds a call graph, or the graph is over a limit; nothing is stored
"""

import contextlib
import json
import os
import resource
import signal
import subprocess
import sys
import time
from pathlib import Path, PurePosixPath

from repowalk import EXCLUDE_DIRS, GIT, walk_repo_and_links

import runfiles
from callgraphlib.engine import EXTRACTORS, Program, TooLarge
from depscanlib.run import RefError, prepare
from depscanlib.tree import refuse_changed_tree
from jsonargs import JsonErrorParser

_MAX_BYTES = 2_000_000
_SOURCES = frozenset(suffix for extractor in EXTRACTORS for suffix in extractor.SUFFIXES)
_CONFIGS = frozenset(["go.mod", "go.work", "package.json", "jsconfig.json"])
# shortcut: a build over either is refused; the largest measured one takes 6 seconds and 330 MB. Raise them when a real
# repository needs more
_SECONDS = 300
_BYTES = 2 * 1024**3


@contextlib.contextmanager
def _watched():
    """Raise ``TooLarge`` in what runs inside, once it has taken too long or too much memory.

    A timer asks every second, so it also stops a loop that no count of the engine's reaches, and asks again should one
    exception be lost.
    """
    started = time.monotonic()

    def check(_signal, _frame):
        if time.monotonic() - started > _SECONDS:
            raise TooLarge(f"the build ran longer than {_SECONDS} seconds")
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if peak * (1 if sys.platform == "darwin" else 1024) > _BYTES:  # Linux counts KiB
            raise TooLarge(f"the build used more than {_BYTES / 1024**3:g} GiB of memory")

    previous = signal.signal(signal.SIGALRM, check)
    try:
        signal.setitimer(signal.ITIMER_REAL, 1, 1)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _shown(name):
    """``name`` with what cannot be printed escaped, so it is safe to show and to store."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in name)


def _storable(name):
    try:
        name.encode()
    except UnicodeEncodeError:  # a name that is not UTF-8, which the database cannot hold
        return False
    return True


def _read(root, path):
    """(content, None) of the file, or (None, why it is left out)."""
    if ".min." in PurePosixPath(path).name:
        return None, "minified"
    file = Path(root) / path
    try:
        if not file.is_file():  # deleted, a directory, or a FIFO that would block the read
            return None, "unreadable"
        with file.open("rb") as handle:
            content = handle.read(_MAX_BYTES + 1)
    except OSError:
        return None, "unreadable"
    return (None, "too-large") if len(content) > _MAX_BYTES else (content, None)


def gather(root, refused=()):
    """What the engine is given: (content by path, the paths left out, [(path, reason)] to report).

    A file the engine does not read as source or configuration is only named to it, so that an import of it is not
    taken for something outside the repository. ``tsconfig`` files may extend any ``.json`` file.
    """
    paths, _method, unsafe = walk_repo_and_links(root)
    refused = {*unsafe, *refused}
    files, left_out, reported = {}, set(), []
    for path in sorted({*paths, *refused}):
        name = PurePosixPath(path)
        source = name.suffix in _SOURCES
        if not (source or name.suffix == ".json" or name.name in _CONFIGS):
            left_out.add(path)
            continue
        content, reason = (None, "unreadable") if path in refused or not _storable(path) else _read(root, path)
        if reason is None:
            files[path] = content
            continue
        left_out.add(path)
        if source or name.name in _CONFIGS or name.name.startswith("tsconfig"):
            reported.append((path, reason))
    return files, left_out, reported


def _not_in_snapshot(run, snapshot):
    """The commit's tracked files that cannot be read in ``snapshot``: those its archive left out (``export-ignore``)
    and links to them, but for those in directories the walk skips anyway."""
    command = [*GIT, "-C", str(run.target), "ls-tree", "-r", "--name-only", "-z", run.ref["commit"]]
    try:
        done = subprocess.run(command, capture_output=True, check=False, timeout=runfiles.GIT_TIMEOUT)
        failure = None if done.returncode == 0 else os.fsdecode(done.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        failure = str(exc)
    if failure is not None:
        raise runfiles.RunFilesError(
            f"run {run.run_id}: git cannot list the files of commit {run.ref['commit']} in {run.target} "
            f"({failure}); fix that, then retry"
        )
    return [
        path
        for path in os.fsdecode(done.stdout).split("\0")
        if path and not EXCLUDE_DIRS.intersection(path.split("/")) and not os.path.exists(snapshot / path)
    ]


def build(run):
    """Build ``run``'s call graph and store it."""
    if runfiles.is_sealed(run, "call-graph.json"):  # before the work; the store refuses one that lands meanwhile
        raise runfiles.RunFilesError(f"run {run.run_id}: call-graph.json is already stored; start a new run")
    refuse_changed_tree(run)
    prepared = prepare(run)
    refused = prepared.refused
    if run.ref is not None:
        refused = (*refused, *_not_in_snapshot(run, prepared.scan_root))
    with _watched():
        files, left_out, reported = gather(prepared.scan_root, refused)
        graph = Program(files, left_out=left_out).build()
    reported = sorted([*reported, *graph.skipped])
    document = {
        "contract_version": "1.0.0",
        "target": str(run.target),
        "ref": run.ref,
        "languages": graph.languages,
        "left_out": [{"file": path if _storable(path) else _shown(path), "reason": why} for path, why in reported],
        "syntax_errors": graph.syntax_errors,
    }
    tables = {
        "definitions": graph.definitions,
        "calls": graph.calls,
        "call_targets": graph.targets,
        "call_facts": graph.facts,
        "callbacks": graph.callbacks,
    }
    return runfiles.write_json(run, "call-graph.json", document, tables=tables)


def main(argv=None):
    parser = JsonErrorParser(prog="callgraph.py", description="Store a repository's call graph in a run.")
    parser.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    args = parser.parse_args(argv)
    try:
        run = runfiles.load_run(args.run, script=__file__)
        document = build(run)
        print(json.dumps({"document": str(document), "database": str(runfiles.database_path(run))}))
        return 0
    except (runfiles.RunFilesError, RefError, TooLarge) as exc:
        message = str(exc)
    except OSError as exc:
        message = f"file system error: {exc}"
    json.dump({"error": _shown(message)}, sys.stderr)
    sys.stderr.write("\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
