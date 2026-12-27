"""Whether the working tree still holds what a run's scan read (#205).

A run without a ref scans the live tree and its skills go on reading that tree, so a later edit would mix two states
in one contract. The scan carries a digest of every listed file; whatever builds on the scan compares it first.

shortcut: a contract sealed before the run's first scan is not compared; record the digest when the run opens if a
real run ever mixes two states that way (#208).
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
            if file.is_file():  # not one deleted but still in git's index or a FIFO
                content = hashlib.sha256(file.read_bytes()).hexdigest()
            elif (
                not file.is_symlink() and (file / ".git").exists()
            ):  # git lists a submodule or nested repo, not its files
                content = tree_digest(file, walk_repo(file)[0])
        total.update(path.encode("utf-8", "surrogateescape") + b"\0" + content.encode() + b"\n")
    return total.hexdigest()


def refuse_changed_tree(run):
    """Raise RunFilesError when ``run`` read the working tree and that tree has changed since the run's scan.

    A ``--ref`` run reads a snapshot, which does not change; a run with no scan has nothing to be out of date.
    """
    if run.ref is not None or not runfiles.sealed_path(run, "depscan.json").exists():
        return
    scan = runfiles.read_json(run, "depscan.json")
    paths, method = walk_repo(run.scan_root)
    if scan.get("tree_digest") == tree_digest(run.scan_root, paths):
        return
    if "tree_digest" not in scan:
        why = "its scan was made by an older version that did not record the files' state; start a new run"
    elif scan.get("listing_method") == "git" and method == "walk":
        why = f"git could not list the files of {run.target} this time, so they cannot be compared; run this again"
    else:
        why = (
            f"{run.target} has changed since this run scanned it, so the scan no longer matches the files; "
            "start a new run (with --ref to read one commit whatever changes in the working tree)"
        )
    raise runfiles.RunFilesError(f"run {run.run_id}: {why}")


def refuse_rescan_under_drafts(run):
    """Raise RunFilesError when drafts were already written from the scan that ``--force`` would replace."""
    drafts = [
        key
        for key, row in runfiles.TABLE.items()
        if "depscan.json" in row.derived_from and runfiles.draft_path(run, key).exists()
    ]
    if drafts and runfiles.sealed_path(run, "depscan.json").exists():
        raise runfiles.RunFilesError(
            f"run {run.run_id}: the drafts of {', '.join(sorted(drafts))} were written from this run's scan; "
            "start a new run"
        )
