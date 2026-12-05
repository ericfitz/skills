"""Layered layout for the journey route map: pure, no I/O."""

from __future__ import annotations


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


def track_path(source: tuple[int, int], needed: tuple[int, int], forward: bool) -> str:
    """SVG path data for one depends-on edge, drawn from the needed station to the dependent one.

    forward: the needed station sits in an earlier column, which is every edge the layout used. Any other
    edge closes a cycle: it bows above its row, or to the right when both stations share a column, so it
    never retraces a forward track or runs through the stations between its ends. source == needed is a loop.
    """
    (x1, y1), (x2, y2) = source, needed
    if source == needed:
        return f"M {x1} {y1} C {x1 + 40} {y1 - 50} {x1 - 40} {y1 - 50} {x1} {y1}"
    if forward:
        mid = (x1 + x2) // 2
        return f"M {x2} {y2} C {mid} {y2} {mid} {y1} {x1} {y1}"
    if x1 == x2:
        return f"M {x2} {y2} C {x2 + 70} {y2} {x1 + 70} {y1} {x1} {y1}"
    return f"M {x2} {y2} C {x2} {y2 - 40} {x1} {y1 - 40} {x1} {y1}"
