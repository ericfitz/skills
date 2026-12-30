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


def handled(block, raises: str, inside, ends) -> str:
    """What an error handler does: it "takes" the error, always "raises" it again, or "unclear". `raises` is the type of
    the node that raises, `inside` those whose code runs elsewhere, and `ends` says of a node that the error is then
    neither taken nor passed on."""
    kinds, over, pending = set(), False, [block]
    while pending:
        node = pending.pop()
        if node.type not in inside:
            kinds.add(node.type)
            pending += node.named_children
            over = over or ends(node)
    if over:
        return "unclear"
    if raises not in kinds:
        return "takes"
    leaves = kinds & {"return_statement", "break_statement", "continue_statement"}
    return "raises" if named(block)[-1].type == raises and not leaves else "unclear"


class Walker:
    """Walks with a stack of its own, so a deep tree cannot run out of Python's. A node goes to the handler
    `_on_<type>`, and without one its children are walked."""

    def __init__(self, program, path, module):
        self.program, self.path, self.module = program, path, module
        self.stack: list = []
        self.literals: dict = {}  # node id of a function still to be defined -> the `callbacks` it joins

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
