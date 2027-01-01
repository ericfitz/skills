"""The tree a run's scan reads: the target itself, or the shared snapshot of the run's commit.

A ``--ref`` run scans ``git archive`` of its commit: only files committed there, so git-ignored trees, other
branches' nested worktrees, build output and uncommitted edits cannot leak into the scan. ``git archive`` writes
nothing to the repository, which ``git worktree add`` would. The snapshot lives at ``snapshots/<commit>`` under the
run root (the resolver names it), so every run of one commit shares one extraction.
"""

import json
import os
import secrets
import shutil
import stat
import subprocess
import tarfile
from pathlib import Path
from typing import NamedTuple

from repowalk import GIT

import runfiles

_GIT_SECONDS = 300
REFUSED_NAME = "refused.json"  # inside the snapshot's .git directory, which the scan never walks


class RefError(Exception):
    """The snapshot cannot be made or used."""


class Prepared(NamedTuple):
    scan_root: Path
    refused: tuple  # members of the commit's archive left out as unsafe links


def _inside_only(refused):
    """tarfile's "data" filter, but skip rather than abort on a refused member.

    The data filter refuses exactly what walk.is_unsafe_link does: absolute
    links and links resolving outside the destination (committed ones are
    real, measured on tmi). Each is left out, never followed, and recorded.
    """

    def keep(member, path):
        try:
            return tarfile.data_filter(member, path)
        except tarfile.FilterError:
            refused.append(member.name)
            return None

    return keep


def _read_only(tree):
    for here, _names, files in os.walk(tree):
        for name in files:
            path = os.path.join(here, name)
            if not os.path.islink(path):
                os.chmod(path, stat.S_IMODE(os.lstat(path).st_mode) & ~0o222)
    for here, _names, _files in os.walk(tree, topdown=False):
        os.chmod(here, stat.S_IMODE(os.lstat(here).st_mode) & ~0o222)


def _read_refused(snapshot):
    try:
        return tuple(json.loads((snapshot / ".git" / REFUSED_NAME).read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        raise RefError(
            f"snapshot {snapshot} has no usable {REFUSED_NAME} ({exc}); remove {snapshot} and re-run"
        ) from exc


def _extract(target, commit, destination):
    """Extract ``git archive <commit>`` into ``destination`` atomically (staging directory, then rename).

    The staging name is 40 random hex digits, the shape of a commit directory, so retention removes one a crashed
    run left behind once it is old. Returns the refused members; a lost race returns the winner's record.
    """
    refused = []
    staging = destination.parent / secrets.token_hex(20)
    os.mkdir(staging, 0o700)
    process = subprocess.Popen([*GIT, "-C", str(target), "archive", commit], stdout=subprocess.PIPE)
    try:
        try:
            with tarfile.open(fileobj=process.stdout, mode="r|") as tar:
                tar.extractall(staging, filter=_inside_only(refused))
            failure = process.wait(timeout=_GIT_SECONDS) and f"exited {process.returncode}"
        except subprocess.TimeoutExpired:
            failure = f"did not exit within {_GIT_SECONDS} seconds of its last output"
        except tarfile.TarError as exc:  # of an archive that is empty or cut off
            failure = str(exc)
        if failure:
            raise RefError(f"git archive failed for {commit} in {target}: {failure}")
        # Recorded before the rename: a snapshot directory must never exist without it.
        (staging / ".git").mkdir(exist_ok=True)
        (staging / ".git" / REFUSED_NAME).write_text(json.dumps(sorted(refused)), encoding="utf-8")
        _read_only(staging)
        try:
            os.rename(staging, destination)
        except OSError:
            if destination.is_dir():  # ENOTEMPTY, EEXIST or, on macOS, EACCES onto the read-only winner
                _discard(staging)
                return list(_read_refused(destination))  # another run of this commit won the race
            raise
        os.utime(destination)  # extraction restores old mtimes; the retention floor must see a fresh snapshot
        return sorted(refused)
    except BaseException:
        process.kill()
        process.wait()
        _discard(staging)
        raise


def _discard(path):
    for here, names, _files in os.walk(path):
        os.chmod(here, 0o700)
        for name in names:
            if not os.path.islink(os.path.join(here, name)):
                os.chmod(os.path.join(here, name), 0o700)
    shutil.rmtree(path, ignore_errors=True)


def prepare(run):
    """What to scan for ``run``: its target, or its commit's snapshot (extracted here when no run has yet)."""
    if run.ref is None:
        return Prepared(run.target, ())
    snapshot = runfiles.snapshot_dir(run)
    if snapshot.is_dir():
        return Prepared(snapshot, _read_refused(snapshot))
    snapshot.parent.mkdir(mode=0o700, exist_ok=True)
    refused = _extract(run.target, run.ref["commit"], snapshot)
    return Prepared(snapshot, tuple(refused))
