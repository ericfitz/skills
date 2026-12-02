"""Heuristic resolution of a journey entry point to a graph node. Never guesses: several candidates mean ambiguous."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from exposurelib.codegraph import CodeGraph

_ANCHOR = re.compile(r"^(?P<file>.+):(?P<line>\d+)$")
_STRING = re.compile(r"""(["'])(?:\\.|(?!\1).)*\1""")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass(frozen=True)
class EntryResolution:
    node_id: str | None
    resolved_by: str | None  # "heuristic"
    reason: str | None  # "no_match" | "ambiguous"
    candidates: tuple[str, ...]  # node ids, for the LLM step


def _outcome(ids: Sequence[str]) -> EntryResolution | None:
    distinct = tuple(dict.fromkeys(ids))
    if len(distinct) == 1:
        return EntryResolution(distinct[0], "heuristic", None, ())
    if distinct:
        return EntryResolution(None, None, "ambiguous", distinct)
    return None


class LineCache:
    """Source lines by repo-relative file, each file read at most once; an unreadable file is remembered as None."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._files: dict[str, list[str] | None] = {}

    def lines(self, file: str) -> list[str] | None:
        if file not in self._files:
            try:
                self._files[file] = (self.root / file).read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                self._files[file] = None
        return self._files[file]


def _anchor_nodes(graph: CodeGraph, cache: LineCache, file: str, line: int) -> list[str]:
    """Nodes an anchor at `file:line` names. The enclosing function of a registration line is never used."""
    functions = graph.functions_in(file)
    lines = cache.lines(file)
    if not functions or lines is None or not 1 <= line <= len(lines):
        return []
    starting = [n.id for n in functions if n.line == line]  # (a)
    if starting:
        return starting
    text = lines[line - 1]
    if text.strip().startswith("@"):  # (b)
        for node in functions:
            if node.line is not None and line + 1 <= node.line <= line + 3:
                return [node.id]
    code = _STRING.sub('""', text)  # (c) names outside string literals, not immediately followed by "("
    known: list = []
    for match in _NAME.finditer(code):
        if code[match.end() : match.end() + 1] == "(":
            continue
        known.extend(graph.named(match.group()))
    preferred = [n for n in known if n.file == file]
    return [n.id for n in (preferred or known)]


def _rule_path(graph: CodeGraph, entry_point: str) -> list[str]:
    path, sep, symbol = entry_point.partition("::")
    if sep:
        return [n.id for n in graph.named(symbol) if n.file == path]
    if not graph.functions_in(entry_point) and graph.file_node(entry_point) is None:
        return []
    mains = [n.id for n in graph.named("main") if n.file == entry_point]
    if mains:
        return mains
    fnode = graph.file_node(entry_point)
    return [fnode.id] if fnode else []


def _literal(entry_point: str) -> str:
    slashed = [t for t in entry_point.split() if "/" in t]
    return max(slashed, key=len) if slashed else entry_point


def resolve_entry(
    graph: CodeGraph, root: Path, entry_point: str, evidence: Sequence[str], cache: LineCache | None = None
) -> EntryResolution:
    if cache is None:
        cache = LineCache(root)
    elif Path(root) != cache.root:
        raise ValueError(f"cache reads {cache.root} but resolve_entry was given root {root}")
    if entry_point in graph.nodes:  # rule 1
        return EntryResolution(entry_point, "heuristic", None, ())
    found = _outcome(_rule_path(graph, entry_point))  # rule 2
    if found:
        return found
    anchors: list[str] = []  # rule 3
    for item in evidence:
        match = _ANCHOR.match(item)
        if match:
            anchors.extend(_anchor_nodes(graph, cache, match["file"], int(match["line"])))
    found = _outcome(anchors)
    if found:
        return found
    needle = re.compile(r"""(["'])""" + re.escape(_literal(entry_point)) + r"\1")  # rule 4
    hits: list[str] = []
    for file in sorted({n.file for n in graph.nodes.values() if n.function_like}):
        lines = cache.lines(file)
        for number, text in enumerate(lines or (), 1):
            if needle.search(text):
                hits.extend(_anchor_nodes(graph, cache, file, number))
    return _outcome(hits) or EntryResolution(None, None, "no_match", ())
