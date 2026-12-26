"""Read a graphify graph.json: node lookup, call-site attribution, and the call-only copy used for path queries."""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

# every relation that marks a file as code; used only by CodeGraph._call_files to decide `not_code`
CODE_RELATIONS = ("calls", "indirect_call", "inherits", "method", "references", "uses")
# the target labels the token "method:constructor" lets a `method` link reach
CONSTRUCTOR_LABELS = ("__init__", "__new__", "constructor")
# the relation tokens the path search follows and engine.relations records: the set measured best by
# tests/exposure_gate.py compare (docs/superpowers/decisions/data/2026-12-01-exposure-gate/summary.json)
CALL_RELATIONS = ("calls", "indirect_call", "inherits", "method:constructor")
SITE_RELATIONS = ("calls", "indirect_call")
INSTALL_HINT = "install it with: uv tool install graphifyy"
_SITE = re.compile(r"^(?P<file>.+):(?P<line>\d+)$")


class GraphBuildError(RuntimeError):
    """graphify is missing, failed, or produced no usable graph."""


@dataclass(frozen=True)
class Node:
    id: str
    label: str
    file: str
    line: int | None
    function_like: bool


@dataclass(frozen=True)
class SiteResolution:
    node_id: str | None
    resolved_by: str | None  # "edge" | "enclosing"
    reason: str | None  # "malformed" | "file_not_in_graph" | "not_code"


def _line(location) -> int | None:
    if isinstance(location, str) and location.startswith("L") and location[1:].isdigit():
        return int(location[1:])
    return None


def _bare(label: str) -> str:
    return label.removesuffix("()").lstrip(".")


class CodeGraph:
    def __init__(self, path: Path, nodes: dict[str, Node], links: list[dict]):
        self.path = path
        self.nodes = nodes
        self._links = links
        self._by_file: dict[str, list[Node]] = {}
        for node in nodes.values():
            self._by_file.setdefault(node.file, []).append(node)
        self._named: dict[str, list[Node]] = {}
        for node in nodes.values():
            if node.function_like:
                self._named.setdefault(_bare(node.label), []).append(node)
        self._call_files = {link.get("source_file") for link in links if link.get("relation") in CODE_RELATIONS}
        self._site_sources: dict[tuple[str, str], set[str]] = {}
        for link in links:
            if link.get("relation") in SITE_RELATIONS and link["source"] in nodes:
                key = (link.get("source_file"), link.get("source_location"))
                self._site_sources.setdefault(key, set()).add(link["source"])

    def functions_in(self, file: str) -> list[Node]:
        found = [n for n in self._by_file.get(file, ()) if n.function_like]
        return sorted(found, key=lambda n: (n.line or 0, n.id))

    def file_node(self, file: str) -> Node | None:
        name = Path(file).name
        for node in self._by_file.get(file, ()):
            if not node.function_like and node.label == name:
                return node
        return None

    def named(self, bare_name: str) -> list[Node]:
        return list(self._named.get(bare_name, ()))

    def site_node(self, site: str) -> SiteResolution:
        match = _SITE.match(site)
        if not match:
            return SiteResolution(None, None, "malformed")
        file, line = match["file"], int(match["line"])
        if file not in self._by_file:
            return SiteResolution(None, None, "file_not_in_graph")
        functions = self.functions_in(file)
        if not functions and file not in self._call_files:
            return SiteResolution(None, None, "not_code")
        sources = self._site_sources.get((file, f"L{line}"), set())
        if len(sources) == 1:
            return SiteResolution(next(iter(sources)), "edge", None)
        before = [n for n in functions if n.line is not None and n.line <= line]
        if before:
            return SiteResolution(before[-1].id, "enclosing", None)
        fnode = self.file_node(file)
        if fnode is None:
            return SiteResolution(None, None, "file_not_in_graph")
        return SiteResolution(fnode.id, "enclosing", None)


def graphify_env() -> dict:
    """The environment of every graphify call: without the flag it rewrites its skill in the user's home."""
    return {**os.environ, "GRAPHIFY_NO_AUTO_REFRESH": "1"}


def build_graph(root: Path, out_dir: Path, run=subprocess.run) -> Path:
    """Run `graphify update <root>` with GRAPHIFY_OUT=<out_dir>; return out_dir/graph.json."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / "graph.json"
    target.unlink(missing_ok=True)  # a leftover graph from an earlier run must never be mistaken for this build
    env = {**graphify_env(), "GRAPHIFY_OUT": str(out_dir)}
    try:
        proc = run(["graphify", "update", str(root)], env=env, capture_output=True, text=True)
    except FileNotFoundError as exc:
        raise GraphBuildError(f"graphify is not installed; {INSTALL_HINT}") from exc
    if proc.returncode != 0:
        raise GraphBuildError(f"graphify update {root} failed with exit {proc.returncode}: {proc.stderr.strip()}")
    if not target.is_file():
        raise GraphBuildError(f"graphify update {root} exited 0 but wrote no graph.json under {out_dir}")
    return target


def graphify_version(run=subprocess.run) -> str:
    try:
        proc = run(["graphify", "--version"], env=graphify_env(), capture_output=True, text=True)
    except FileNotFoundError as exc:
        raise GraphBuildError(f"graphify is not installed; {INSTALL_HINT}") from exc
    match = re.search(r"(\d+\.\d+\.\d+\S*)", proc.stdout or "")
    if proc.returncode != 0 or not match:
        raise GraphBuildError(f"graphify --version gave unrecognized output (exit {proc.returncode}): {proc.stdout!r}")
    return match.group(1)


def _bad(graph_json: Path, what: str) -> GraphBuildError:
    return GraphBuildError(f"{graph_json} is not a graphify graph: {what}")


def _check_shapes(graph_json: Path, doc: dict) -> None:
    for i, node in enumerate(doc["nodes"]):
        if not isinstance(node, dict) or not isinstance(node.get("id"), str):
            raise _bad(graph_json, f"node {i} is not an object with a string 'id'")
        for key in ("label", "source_file"):
            if node.get(key) is not None and not isinstance(node[key], str):
                raise _bad(graph_json, f"node {i} ({node['id']}): '{key}' is not a string")
    for i, link in enumerate(doc["links"]):
        if (
            not isinstance(link, dict)
            or not isinstance(link.get("source"), str)
            or not isinstance(link.get("target"), str)
        ):
            raise _bad(graph_json, f"link {i} is not an object with string 'source' and 'target'")


def _read(graph_json: Path) -> dict:
    try:
        doc = json.loads(Path(graph_json).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise GraphBuildError(f"cannot read graph {graph_json}: {type(exc).__name__}: {str(exc)[:120]}") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("nodes"), list) or not isinstance(doc.get("links"), list):
        raise _bad(graph_json, "missing 'nodes' or 'links' list")
    _check_shapes(graph_json, doc)
    return doc


def load_graph(graph_json: Path) -> CodeGraph:
    doc = _read(graph_json)
    nodes: dict[str, Node] = {}
    for raw in doc["nodes"]:
        label = raw.get("label") or ""
        nodes[raw["id"]] = Node(
            id=raw["id"],
            label=label,
            file=raw.get("source_file") or "",
            line=_line(raw.get("source_location")),
            function_like=raw.get("_callable") is True or label.endswith("()"),
        )
    return CodeGraph(Path(graph_json), nodes, doc["links"])


def _keep(relations: Sequence[str]):
    """A predicate over (link, label of its target) for the relation tokens; ValueError names an unknown token."""
    unknown = [r for r in relations if r != "method:constructor" and r not in CODE_RELATIONS]
    if unknown:
        raise ValueError(
            f"unknown relation token {unknown[0]!r}; known: {', '.join((*CODE_RELATIONS, 'method:constructor'))}"
        )
    whole = {r for r in relations if r in CODE_RELATIONS}
    constructors = "method:constructor" in relations and "method" not in whole

    def keep(link: dict, target_label: str) -> bool:
        relation = link.get("relation")
        if relation in whole:
            return True
        return constructors and relation == "method" and _bare(target_label) in CONSTRUCTOR_LABELS

    return keep


def calls_graph(graph_json: Path, relations: Sequence[str] = CALL_RELATIONS) -> dict:
    """A copy of the graph keeping only the links the relation tokens select.

    Drops `contains`, which joins same-file symbols. A token is a graphify relation name, or `method:constructor`.
    """
    keep = _keep(relations)
    doc = _read(graph_json)
    labels = {node["id"]: node.get("label") or "" for node in doc["nodes"]}
    doc["links"] = [link for link in doc["links"] if keep(link, labels.get(link["target"], ""))]
    return doc


def write_calls_graph(graph_json: Path, out: Path, relations: Sequence[str] = CALL_RELATIONS) -> Path:
    """Write ``calls_graph`` to ``out`` (for the gate harness, which has no run)."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(calls_graph(graph_json, relations), indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return out
