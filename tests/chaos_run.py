"""A run holding the chaos-plan inputs (#156): the published examples, sealed in a run of a committed git target.

``world`` opens a run, installs the resilience, synthesis and (optionally) exposure examples as the run's sealed files
and returns the pieces a CLI test needs. Scripts run through ``pipeline_fixtures.script`` from a working directory
that is neither the target nor the run root, so the environment carries the per-test TMPDIR.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import runfiles
from chaos_fixtures import EXAMPLES, PROFILE
from pipeline_fixtures import elsewhere, script
from repobuilder import git_commit_all, git_init
from runfiles_fixtures import foreign, install, new_run

SKILL = "test-integration:chaos-plan"
INPUTS = (  # in freeze order: resilience.json is derived from the other two, so it is sealed last
    ("synthesis.json", "synthesis.example.json"),
    ("exposure.json", "exposure.example.json"),
    ("resilience.json", "resilience.example.json"),
)


def example(name: str, *, target: str | None = None) -> dict:
    doc = json.loads((EXAMPLES / name).read_text(encoding="utf-8"))
    if target is not None:
        doc["target"] = target
    return doc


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

    @property
    def plan(self) -> Path:
        return runfiles.project_path(self.root, "chaos-plan.json", self.run_id)

    @property
    def chaos_dir(self) -> Path:
        return self.root / ".local" / "chaos"

    def install(self, key: str, document: dict) -> Path:
        """Overwrite the sealed ``key`` in place, stamped with the run's id (a tamper: the freeze rule is bypassed)."""
        path = self.sealed(key)
        if path.exists():
            path.chmod(0o600)
        path.write_text(json.dumps({**document, "run_id": self.run_id}), encoding="utf-8")
        return path

    def replace_bytes(self, key: str, content: bytes) -> Path:
        """Overwrite the sealed ``key`` with raw bytes (a tamper, for tests)."""
        path = self.sealed(key)
        path.chmod(0o600)
        path.write_bytes(content)
        return path

    def edit(self, key: str, mutate) -> Path:
        document = json.loads(self.sealed(key).read_text(encoding="utf-8"))
        mutate(document)
        return self.install(key, document)

    def plant(self, other: runfiles.Run, key: str) -> Path:
        """Copy ``other``'s sealed ``key`` over this run's, under this run's name, content untouched."""
        self.sealed(key).chmod(0o600)
        return foreign(self.run, other, key)

    def write_profile(self, name: str = "staging", document: dict | None = None) -> Path:
        path = self.chaos_dir / "profiles" / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(PROFILE if document is None else document), encoding="utf-8")
        return path

    def call(self, name: str, *args):
        return script("test-integration", name, *args, cwd=self.cwd)

    def generate(self, *extra, with_target: bool = True):
        target = [self.root] if with_target else []
        return self.call("chaos_plan.py", "generate", *target, "--run", self.run_id, *extra)

    def check(self, *extra):
        return self.call("chaos_plan.py", "check", self.root, *extra)

    def report(self, *extra):
        return self.call("chaos_report.py", self.root, *extra)


def target_repo(tmp_path, *, ignore: bool = True) -> Path:
    """A committed git repository; ``.local/`` is git-ignored unless ``ignore`` is false."""
    root = Path(tmp_path) / "target"
    root.mkdir(parents=True, exist_ok=True)
    (root / "README.md").write_text("# target\n", encoding="utf-8")
    if ignore:
        (root / ".gitignore").write_text(".local/\n", encoding="utf-8")
    git_init(root)
    git_commit_all(root)
    return root.resolve()


def sibling(world: World) -> runfiles.Run:
    """A second run of the same target holding the same inputs (its own ids)."""
    run = new_run(world.root, skill=SKILL)
    for key, name in INPUTS:
        install(run, key, example(name))
    return run


def world(tmp_path, *, exposure: bool = True, ignore: bool = True, target: str | None = None) -> World:
    """Open a run and seal the example inputs (retargeted when ``target`` is given)."""
    root = target_repo(tmp_path, ignore=ignore)
    run = new_run(root, skill=SKILL)
    for key, name in INPUTS:
        if key == "exposure.json" and not exposure:
            continue
        install(run, key, example(name, target=target))
    return World(run, root, elsewhere(tmp_path))
