"""What the extractors share in reading a syntax tree."""


def text(node) -> str:
    return node.text.decode("utf-8", "replace") if node is not None else ""


def end(node) -> int:
    """The last line of `node`, from 1."""
    row, column = node.end_point
    return max(row + (column > 0), node.start_point[0] + 1)


def named(node) -> list:
    """The named children of `node` that are not comments."""
    return [child for child in node.named_children if child.type != "comment"] if node is not None else []


class Walker:
    """Walks with a stack of its own, so a deep tree cannot run out of Python's. A node goes to the handler
    `_on_<type>`, and without one its children are walked."""

    def __init__(self, program, path, module):
        self.program, self.path, self.module = program, path, module
        self.stack: list = []

    def _push(self, nodes, context):
        """Visit `nodes` next, in source order."""
        self._push_pending([(node, context) for node in nodes])

    def _push_pending(self, pending):
        """Visit each node in its own context next, in order."""
        self.stack += [(node, context) for node, context in reversed(pending) if node is not None]

    def _walk_stack(self):
        while self.stack:
            node, context = self.stack.pop()
            handler = getattr(self, f"_on_{node.type}", None)
            if handler:
                handler(node, context)
            else:
                self._push(node.named_children, context)
