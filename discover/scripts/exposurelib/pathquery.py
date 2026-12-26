"""Run `graphify path` between two node ids and classify its text output."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from exposurelib.codegraph import graphify_env


class PathQueryError(RuntimeError):
    """graphify printed something this parser does not recognize, or is not installed."""


@dataclass(frozen=True)
class PathResult:
    outcome: str  # "path" | "no_path" | "ambiguous" | "no_node"
    hops: int | None
    text: str | None  # the hop line, stripped
    confidence: str | None  # "EXTRACTED" | "INFERRED" | "AMBIGUOUS" | None


_HEADER = re.compile(r"^Shortest path \((\d+) hops?\):\s*$")
_CONFIDENCE = re.compile(r"^Path confidence:\s*(EXTRACTED|INFERRED|AMBIGUOUS)\b")


def parse_path_output(returncode: int, stdout: str, stderr: str) -> PathResult:
    if returncode == 3:
        return PathResult("ambiguous", None, None, None)
    if returncode == 4:
        return PathResult("no_node", None, None, None)
    if returncode == 0:
        lines = [line for line in stdout.splitlines() if line.strip()]
        if lines and lines[0].startswith("No directed path found"):
            return PathResult("no_path", None, None, None)
        header = _HEADER.match(lines[0]) if lines else None
        if header and len(lines) >= 2:
            confidence = None
            for line in lines[2:]:
                found = _CONFIDENCE.match(line)
                if found:
                    confidence = found.group(1)
            return PathResult("path", int(header.group(1)), lines[1].strip(), confidence)
    raise PathQueryError(
        f"unrecognized graphify path result (exit {returncode}): stdout={stdout[:200]!r} stderr={stderr[:200]!r}"
    )


def graphify_path(source_id: str, target_id: str, graph: Path, run=subprocess.run) -> PathResult:
    """Shortest directed path between two node ids (ids only, never labels)."""
    if source_id == target_id:
        return PathResult("path", 0, None, None)  # graphify exits 3 for this case
    argv = ["graphify", "path", source_id, target_id, "--graph", str(graph)]
    try:
        proc = run(argv, env=graphify_env(), capture_output=True, text=True)
    except FileNotFoundError as exc:
        raise PathQueryError("graphify is not installed; install it with: uv tool install graphifyy") from exc
    return parse_path_output(proc.returncode, proc.stdout, proc.stderr)
