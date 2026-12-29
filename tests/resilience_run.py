"""A run holding the resilience inputs (#156): the example synthesis and a scan of the fixture target, sealed.

``world`` opens a run of a committed fixture repository, installs the example synthesis and the scan of the run's
scan root as the run's sealed files and returns the pieces a CLI test needs. Scripts run through
``pipeline_fixtures.script``, so the environment carries the per-test TMPDIR.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import resilience_fixtures as fixtures
import runfiles
from depscanlib.report import build_scan
from depscanlib.run import prepare
from pipeline_fixtures import elsewhere, script
from repobuilder import git_commit_all, git_init
from runfiles_fixtures import foreign, install, new_run, plant


@dataclass
class World:
    run: runfiles.Run
    root: Path
    cwd: Path

    @property
    def run_id(self) -> str:
        return self.run.run_id

    def sealed(self, key: str) -> Path:
        return runfiles.sealed_path(self.run, key)

    def draft(self, key: str) -> Path:
        return runfiles.draft_path(self.run, key)

    def replace(self, key: str, document: dict) -> None:
        """Overwrite the stored ``key`` with ``document`` stamped with the run's id (a tamper, for tests)."""
        plant(self.run, key, json.dumps({**document, "run_id": self.run_id}))

    def plant(self, other: runfiles.Run, key: str) -> Path:
        """Copy ``other``'s sealed ``key`` over this run's, under this run's name, content untouched."""
        return foreign(self.run, other, key)

    def call(self, name: str, *args):
        return script("discover", name, *args, cwd=self.cwd)

    def evidence(self, *args):
        return self.call("resilience_evidence.py", "--run", self.run_id, *args)

    def worklist(self) -> dict:
        done = self.evidence()
        assert done.returncode == 0, done.stderr
        return json.loads(Path(done.stdout.strip()).read_text(encoding="utf-8"))

    def contract(self) -> dict:
        """The example contract for this run's synthesis file."""
        return fixtures.contract(self.root)

    def claim(self, document: dict) -> Path:
        """Claim the draft ``resilience.json`` and write ``document`` (stamped with the run's id) into it."""
        path = runfiles.claim_draft(self.run, "resilience.json")
        path.write_text(json.dumps({**document, "run_id": self.run_id}), encoding="utf-8")
        return path

    def check(self, *args):
        return self.call("resilience_check.py", "--run", self.run_id, *args)

    def report(self, *args):
        return self.call("resilience_report.py", "--run", self.run_id, *args)


def world(tmp_path, *, synthesis=None, scan=None) -> World:
    """Open a run and seal its synthesis and scan (the fixture's, or the documents given)."""
    tmp_path = Path(tmp_path)
    root = git_init(fixtures.build_fixture(tmp_path / "target"))
    git_commit_all(root)
    root = root.resolve()
    run = new_run(root, skill="discover:resilience")
    install(run, "depscan.json", scan if scan is not None else build_scan(run.scan_root, target=run.target))
    install(run, "synthesis.json", synthesis if synthesis is not None else fixtures.synthesis(root))
    return World(run, root, elsewhere(tmp_path))


def ref_world(w: World) -> World:
    """A ``--ref`` run of ``w``'s target with the same inputs and its snapshot extracted.

    Only such a run can lose its scan root and keep its contracts: the database is in the target.
    """
    run = new_run(w.root, skill="discover:resilience", ref="HEAD")
    install(run, "depscan.json", build_scan(prepare(run).scan_root, target=run.target, ref=run.ref))
    install(run, "synthesis.json", fixtures.synthesis(w.root))
    return World(run, w.root, w.cwd)


def remove_scan_root(w: World) -> None:
    runfiles._make_writable(w.run.scan_root)  # a snapshot is read-only
    shutil.rmtree(w.run.scan_root)


def digest(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
