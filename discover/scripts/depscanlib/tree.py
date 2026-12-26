"""Whether the working tree still holds what a run's scan read (#205).

A run without a ref scans the live tree and its skills go on reading that tree, so a later edit would mix two states
in one contract. The scan carries a digest of every listed file; whatever builds on the scan compares it first.
"""

import contextlib
import hashlib
from pathlib import Path

from repowalk import walk_repo

import runfiles

# What the skills themselves write into the target during a run: published documents and `.local/`.
_WRITTEN = frozenset(filter(None, map(runfiles.published_path, runfiles.TABLE.values())))


def tree_digest(root, paths):
    """A digest of the names and contents of ``paths`` under ``root``, without the files the skills write there."""
    total = hashlib.sha256()
    for path in sorted(paths):
        if path in _WRITTEN or path.startswith(".local/"):
            continue
        file, content = Path(root) / path, "unreadable"
        with contextlib.suppress(OSError):
            if file.is_file():  # not one deleted but still in git's index, a submodule's directory or a FIFO
                content = hashlib.sha256(file.read_bytes()).hexdigest()
        total.update(path.encode("utf-8", "surrogateescape") + b"\0" + content.encode() + b"\n")
    return total.hexdigest()


def refuse_changed_tree(run):
    """Raise RunFilesError when ``run`` read the working tree and that tree has changed since the run's scan.

    A ``--ref`` run reads a snapshot, which does not change; a run with no scan has nothing to be out of date.
    """
    if run.ref is not None or not runfiles.sealed_path(run, "depscan.json").exists():
        return
    scanned = runfiles.read_json(run, "depscan.json").get("tree_digest")
    if scanned != tree_digest(run.scan_root, walk_repo(run.scan_root)[0]):
        raise runfiles.RunFilesError(
            f"run {run.run_id}: {run.target} has changed since this run scanned it, so the scan no longer matches "
            "the files; start a new run (with --ref to read one commit whatever changes in the working tree)"
        )
