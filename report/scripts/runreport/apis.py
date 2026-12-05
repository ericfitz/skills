"""Structural Arazzo reading and computed OpenAPI coverage. No Arazzo or OpenAPI validation beyond shape."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import unquote

from .inputs import ReportInputError

METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")

_FAILURE = re.compile(r"\$statusCode\s*==\s*[45]\d\d")
_UNSAFE_ID = re.compile(r"[^A-Za-z0-9_-]")


@dataclass(frozen=True)
class Operation:
    operation_id: str | None
    method: str
    path: str

    @property
    def label(self) -> str:
        return self.operation_id or f"{self.method} {self.path}"


@dataclass(frozen=True)
class Step:
    step_id: str
    operation_id: str | None
    operation_path: str | None
    workflow_ref: str | None = None


@dataclass(frozen=True)
class Workflow:
    workflow_id: str
    summary: str | None
    steps: tuple[Step, ...]
    depends_on: tuple[str, ...]
    kind: str
    journey_id: str | None
    index: int


@dataclass(frozen=True)
class Coverage:
    total: int
    covered: tuple[Operation, ...]
    uncovered: tuple[Operation, ...]
    unknown_steps: tuple[tuple[str, str, str], ...]
    _used: tuple[tuple[int, tuple[Operation, ...]], ...] = ()
    _shared: frozenset[str] = frozenset()

    def display(self, op: Operation) -> str:
        """op.label, with the method and path added when another operation carries the same operationId."""
        if op.operation_id is not None and op.operation_id in self._shared:
            return f"{op.operation_id} ({op.method} {op.path})"
        return op.label

    def used_by(self, workflow: Workflow) -> tuple[Operation, ...]:
        for index, ops in self._used:
            if index == workflow.index:
                return ops
        return ()


def sanitize_id(journey_id: str) -> str:
    return _UNSAFE_ID.sub("-", journey_id)


def _absent_or(doc: object, key: str, expected: str) -> str:
    """The message for a required key with no usable value: "missing" when a mapping lacks the key."""
    return "missing" if isinstance(doc, dict) and key not in doc else f"expected {expected}"


def read_operations(spec: object, name: str, diagnostics: list[str] | None = None) -> list[Operation]:
    paths = spec.get("paths") if isinstance(spec, dict) else None
    if not isinstance(paths, dict):
        raise ReportInputError(f"{name}:$.paths: {_absent_or(spec, 'paths', 'object')}")
    lines = diagnostics if diagnostics is not None else []
    ops: list[Operation] = []
    first_of: dict[str, Operation] = {}
    for key, item in paths.items():
        path = str(key)
        where = f"{name}:$.paths[{path!r}]"
        if path.startswith("x-"):
            continue
        if not path.startswith("/"):
            lines.append(f"{where}: not a path (keys start with '/'); skipped")
            continue
        if not isinstance(item, dict):
            lines.append(f"{where}: expected object; path item skipped")
            continue
        if isinstance(item.get("$ref"), str) and not any(m in item for m in METHODS):
            lines.append(f"{where}: path item is a $ref, which is not followed; its operations are not counted")
            continue
        for method in METHODS:
            if method not in item:
                continue
            body = item[method]
            if not isinstance(body, dict):
                lines.append(f"{where}.{method}: expected object; operation skipped")
                continue
            op_id = body.get("operationId")
            op = Operation(op_id if isinstance(op_id, str) else None, method.upper(), path)
            if op.operation_id is not None:
                first = first_of.get(op.operation_id)
                if first is None:
                    first_of[op.operation_id] = op
                else:
                    lines.append(
                        f"{where}.{method}.operationId: duplicate operationId {op.operation_id!r} "
                        f"(first at {first.method} {first.path}); a step naming it is matched to the first"
                    )
            ops.append(op)
    return ops


def _link(workflow_id: str, journeys: list[tuple[str, str]]) -> str | None:
    best: tuple[int, str] | None = None
    for original, safe in journeys:
        matches = workflow_id == safe or workflow_id.startswith((safe + "-", safe + "_"))
        if matches and (best is None or len(safe) > best[0]):
            best = (len(safe), original)
    return best[1] if best else None


def _is_failure(raw_steps: list) -> bool:
    for step in raw_steps:
        criteria = step.get("successCriteria") if isinstance(step, dict) else None
        if not isinstance(criteria, list):
            continue
        for crit in criteria:
            cond = crit.get("condition") if isinstance(crit, dict) else None
            if isinstance(cond, str) and _FAILURE.search(cond):
                return True
    return False


def _opt_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def read_workflows(doc: object, name: str, journey_ids: Iterable[str]) -> list[Workflow]:
    raw = doc.get("workflows") if isinstance(doc, dict) else None
    if not isinstance(raw, list):
        raise ReportInputError(f"{name}:$.workflows: {_absent_or(doc, 'workflows', 'array')}")
    journeys = [(j, sanitize_id(j)) for j in journey_ids]
    out: list[Workflow] = []
    for i, wf in enumerate(raw):
        base = f"{name}:$.workflows[{i}]"
        if not isinstance(wf, dict) or not isinstance(wf.get("workflowId"), str):
            raise ReportInputError(f"{base}.workflowId: {_absent_or(wf, 'workflowId', 'string')}")
        raw_steps = wf.get("steps", [])
        if not isinstance(raw_steps, list):
            raise ReportInputError(f"{base}.steps: expected array")
        steps = []
        for j, st in enumerate(raw_steps):
            if not isinstance(st, dict) or not isinstance(st.get("stepId"), str):
                raise ReportInputError(f"{base}.steps[{j}].stepId: {_absent_or(st, 'stepId', 'string')}")
            steps.append(
                Step(
                    st["stepId"],
                    _opt_str(st.get("operationId")),
                    _opt_str(st.get("operationPath")),
                    _opt_str(st.get("workflowId")),
                )
            )
        deps = wf.get("dependsOn")
        out.append(
            Workflow(
                workflow_id=wf["workflowId"],
                summary=_opt_str(wf.get("summary")),
                steps=tuple(steps),
                depends_on=tuple(d for d in deps if isinstance(d, str)) if isinstance(deps, list) else (),
                kind="failure" if _is_failure(raw_steps) else "happy",
                journey_id=_link(wf["workflowId"], journeys),
                index=i,
            )
        )
    return out


def _path_targets(operation_path: str) -> list[tuple[str, str]]:
    """Return the (path, lowercase method) readings of a `#/paths/<escaped>/<method>` fragment.

    The percent-decoded reading comes first (RFC 6901 section 6 encodes `{` and `}` in a URI fragment); the
    undecoded reading follows when it differs, for a path key that holds a literal percent sequence.
    """
    _, sep, fragment = operation_path.rpartition("#")
    if not sep:
        return []
    out: list[tuple[str, str]] = []
    for text in (unquote(fragment), fragment):
        if not text.startswith("/paths/"):
            continue
        escaped, _, method = text[len("/paths/") :].rpartition("/")
        if not escaped or not method:
            continue
        target = (escaped.replace("~1", "/").replace("~0", "~"), method.lower())
        if target not in out:
            out.append(target)
    return out


def coverage(workflows: list[Workflow], operations: list[Operation]) -> Coverage:
    by_id: dict[str, Operation] = {}
    count: dict[str, int] = {}
    for o in operations:
        if o.operation_id:
            by_id.setdefault(o.operation_id, o)
            count[o.operation_id] = count.get(o.operation_id, 0) + 1
    by_path = {(o.path, o.method.lower()): o for o in operations}
    covered: set[Operation] = set()
    unknown: list[tuple[str, str, str]] = []
    used: list[tuple[int, tuple[Operation, ...]]] = []
    for wf in workflows:
        hit: dict[Operation, None] = {}
        for step in wf.steps:
            op = by_id.get(step.operation_id) if step.operation_id else None
            if op is None and step.operation_path:
                op = next((by_path[t] for t in _path_targets(step.operation_path) if t in by_path), None)
            if op is not None:
                hit[op] = None
            elif step.workflow_ref is not None and not step.operation_id and not step.operation_path:
                continue
            else:
                unknown.append((wf.workflow_id, step.step_id, step.operation_id or step.operation_path or ""))
        covered.update(hit)
        used.append((wf.index, tuple(o for o in operations if o in hit)))
    return Coverage(
        total=len(operations),
        covered=tuple(o for o in operations if o in covered),
        uncovered=tuple(o for o in operations if o not in covered),
        unknown_steps=tuple(unknown),
        _used=tuple(used),
        _shared=frozenset(k for k, n in count.items() if n > 1),
    )
