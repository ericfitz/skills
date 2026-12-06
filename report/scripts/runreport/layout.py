"""Layered layout and track geometry for the journey route map and the dependency graph: pure, no I/O."""

from __future__ import annotations

# Widest station label: 26 characters (the longest clip) at the 13px of `svg text` in assets.py, about 0.6em a glyph.
LABEL_MAX_PX = 203
_LEAD = 8  # a same-column track turns within this many px of its station rows, above the label band that follows


def layered(nodes: list[str], edges: list[tuple[str, str]]) -> dict[str, tuple[int, int]]:
    """(column, row) per node. Edges are (from, depends_on).

    A node's column is 0 with no in-set prerequisite, else 1 + the largest prerequisite column. An edge that would
    close a cycle (found walking nodes in list order) is ignored for layout, as is an edge to a name outside nodes.
    Rows number the nodes of a column in list order.
    """
    members = set(nodes)
    prerequisites: dict[str, list[str]] = {node: [] for node in nodes}

    def reaches(start: str, target: str) -> bool:
        seen, stack = set(), [start]
        while stack:
            current = stack.pop()
            if current == target:
                return True
            if current in seen:
                continue
            seen.add(current)
            stack.extend(prerequisites[current])
        return False

    for node in nodes:
        for source, needed in edges:
            if source != node or needed not in members or needed in prerequisites[node]:
                continue
            if not reaches(needed, node):  # includes needed == node
                prerequisites[node].append(needed)

    columns: dict[str, int] = {}
    for node in nodes:  # iterative longest-path over the acyclic prerequisite graph
        stack = [node]
        while stack:
            current = stack[-1]
            if current in columns:
                stack.pop()
                continue
            pending = [p for p in prerequisites[current] if p not in columns]
            if pending:
                stack.extend(pending)
                continue
            columns[current] = 1 + max((columns[p] for p in prerequisites[current]), default=-1)
            stack.pop()

    rows: dict[int, int] = {}
    placed: dict[str, tuple[int, int]] = {}
    for node in nodes:
        column = columns[node]
        placed[node] = (column, rows.get(column, 0))
        rows[column] = rows.get(column, 0) + 1
    return placed


def run_offset(col: int, bow: bool = False) -> int:
    """How far right of its column a same-column track runs; callers size their SVG to fit it."""
    return max(col // 2, LABEL_MAX_PX // 2 + 5) + (24 if bow else 0)


def track_path(
    source: tuple[int, int],
    needed: tuple[int, int],
    forward: bool,
    *,
    col: int,
    bow: bool = False,
    below: bool = False,
) -> str:
    """SVG path data for one depends-on edge, drawn from the needed station to the dependent one.

    col: the column pitch of the caller's map. forward: the needed station sits in an earlier column, which is
    every edge the layout used. Any other edge across columns closes a cycle and arcs above its row, so it never
    retraces a forward track. Two stations share a column only through a relates_to edge, which the layout never
    used: it runs through the gap to the right. source == needed is a loop.
    bow: draw a distinct curve for a second record over the same pair, so it never lies on the plain track;
    only a forward or same-column track can bow (anything else raises ValueError). below: a forward track bows
    under its row instead of over it, clear of the dashed arc a cycle-closing edge over the same pair draws above.

    A same-column track leaves one station rightward, runs vertically at x + max(col / 2, half a label + 5) and
    enters the other from the right within _LEAD px of its row. Labels sit below a station, centered, at most
    LABEL_MAX_PX (203) wide, so the vertical run keeps at least half of that (102 px) clear of every label band
    between the ends and under the upper one. When col is under about 210 the run also meets the neighbor
    column's longest labels; that is the price of keeping its own column's labels clear.
    """
    (x1, y1), (x2, y2) = source, needed
    if source == needed:
        return f"M {x1} {y1} C {x1 + 40} {y1 - 50} {x1 - 40} {y1 - 50} {x1} {y1}"
    if forward:
        mid = (x1 + x2) // 2
        lift = (34 if below else -34) if bow else 0
        return f"M {x2} {y2} C {mid} {y2 + lift} {mid} {y1 + lift} {x1} {y1}"
    if x1 == x2:
        run = run_offset(col, bow)
        xo, half = x1 + run, run // 2
        s = 1 if y1 > y2 else -1
        ya, yb = y2 + s * _LEAD, y1 - s * _LEAD
        return f"M {x2} {y2} C {x2 + half} {y2} {xo} {y2} {xo} {ya} L {xo} {yb} C {xo} {y1} {x1 + half} {y1} {x1} {y1}"
    if bow:
        raise ValueError("bow applies to a forward or same-column track, not a back edge across columns")
    return f"M {x2} {y2} C {x2} {y2 - 40} {x1} {y1 - 40} {x1} {y1}"
