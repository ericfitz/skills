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
