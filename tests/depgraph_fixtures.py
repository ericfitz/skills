"""Builders for tests of depgraph.py and health.py, which work on a run's sealed files (#156)."""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(REPO / "discover" / "scripts"))

import depgraph
import health
import idmap
import runfiles
from runfiles_fixtures import install, new_run

NO_COMPONENTS = {"components": []}


def graph_path(run) -> Path:
    """Where depgraph.py writes its document, pinned here independently of the script."""
    return run.directory / "work" / "synthesize" / "depgraph.json"


def plant_graph(run, text) -> Path:
    """Write ``text`` as the scratch depgraph document, creating the scratch directory."""
    path = graph_path(run)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def envelope_key(document: dict) -> str:
    [category] = document["categories"]
    return f"{category}.json"


def build_run(envelopes=(), topology=NO_COMPONENTS, ids=None, target=None):
    """A run holding sealed ``envelopes`` (documents; the key comes from the category), topology and ids."""
    target = Path(target) if target else Path(tempfile.mkdtemp(prefix="dg-target-"))
    run = new_run(target)
    if isinstance(topology, dict):
        install(run, "topology.json", topology)
    else:  # a document the writer refuses, planted raw
        runfiles.sealed_path(run, "topology.json").write_text(json.dumps(topology), encoding="utf-8")
    if ids is None:
        try:
            ids = (
                {"components": [], "services": [], "skipped": []}
                if not isinstance(topology, dict)
                else idmap.build_document(topology)
            )
        except (ValueError, TypeError, AttributeError, KeyError):
            ids = {"components": [], "services": [], "skipped": []}
    install(run, "ids.json", ids)
    for document in envelopes:  # last: a sealed envelope freezes the ids it was derived from
        install(run, envelope_key(document), document)
    return run


def call(module, run_id, *flags):
    """Run ``module.main`` in process; returns (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = module.main(["--run", run_id, *flags])
        except SystemExit as exit_:  # a usage error: the parser exits after writing its JSON error
            code = exit_.code
    return code, out.getvalue(), err.getvalue()


def run_depgraph(run, *flags):
    """depgraph.py on ``run``; the document it wrote (None on failure), the code and stderr."""
    code, out, err = call(depgraph, run.run_id, *flags)
    document = json.loads(Path(out.strip()).read_text(encoding="utf-8")) if code == 0 else None
    return code, document, err


def run_health(run, *flags):
    code, out, err = call(health, run.run_id, *flags)
    document = json.loads(Path(out.strip()).read_text(encoding="utf-8")) if code == 0 else None
    return code, document, err


__all__ = ["build_run", "call", "graph_path", "install", "plant_graph", "run_depgraph", "run_health", "runfiles"]
