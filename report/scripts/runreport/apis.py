"""Structural Arazzo reading and computed OpenAPI coverage. No Arazzo or OpenAPI validation beyond shape."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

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
    _used: tuple[tuple[str, tuple[Operation, ...]], ...] = ()

    def used_by(self, workflow: Workflow) -> tuple[Operation, ...]:
        for workflow_id, ops in self._used:
            if workflow_id == workflow.workflow_id:
                return ops
        return ()


def sanitize_id(journey_id: str) -> str:
    return _UNSAFE_ID.sub("-", journey_id)


def read_operations(spec: object, name: str) -> list[Operation]:
    paths = spec.get("paths") if isinstance(spec, dict) else None
    if not isinstance(paths, dict):
        raise ReportInputError(f"{name}:$.paths: expected object")
    ops: list[Operation] = []
    for path, item in paths.items():
        if not isinstance(item, dict):
            continue
        for method in METHODS:
            if method not in item:
                continue
            body = item[method]
            op_id = body.get("operationId") if isinstance(body, dict) else None
            ops.append(Operation(op_id if isinstance(op_id, str) else None, method.upper(), str(path)))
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
        raise ReportInputError(f"{name}:$.workflows: expected array")
    journeys = [(j, sanitize_id(j)) for j in journey_ids]
    out: list[Workflow] = []
    for i, wf in enumerate(raw):
        base = f"{name}:$.workflows[{i}]"
        if not isinstance(wf, dict) or not isinstance(wf.get("workflowId"), str):
            raise ReportInputError(f"{base}.workflowId: expected string")
        raw_steps = wf.get("steps", [])
        if not isinstance(raw_steps, list):
            raise ReportInputError(f"{base}.steps: expected array")
        steps = []
        for j, st in enumerate(raw_steps):
            if not isinstance(st, dict) or not isinstance(st.get("stepId"), str):
                raise ReportInputError(f"{base}.steps[{j}].stepId: expected string")
            steps.append(Step(st["stepId"], _opt_str(st.get("operationId")), _opt_str(st.get("operationPath"))))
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


def _path_target(operation_path: str) -> tuple[str, str] | None:
    """Return (path, lowercase method) named by a `#/paths/<escaped>/<method>` fragment."""
    _, sep, fragment = operation_path.rpartition("#")
    if not sep or not fragment.startswith("/paths/"):
        return None
    escaped, _, method = fragment[len("/paths/") :].rpartition("/")
    if not escaped or not method:
        return None
    return escaped.replace("~1", "/").replace("~0", "~"), method.lower()


def coverage(workflows: list[Workflow], operations: list[Operation]) -> Coverage:
    by_id = {o.operation_id: o for o in operations if o.operation_id}
    by_path = {(o.path, o.method.lower()): o for o in operations}
    covered: set[Operation] = set()
    unknown: list[tuple[str, str, str]] = []
    used: list[tuple[str, tuple[Operation, ...]]] = []
    for wf in workflows:
        hit: dict[Operation, None] = {}
        for step in wf.steps:
            op = by_id.get(step.operation_id) if step.operation_id else None
            if op is None and step.operation_path:
                target = _path_target(step.operation_path)
                op = by_path.get(target) if target else None
            if op is not None:
                hit[op] = None
            else:
                unknown.append((wf.workflow_id, step.step_id, step.operation_id or step.operation_path or ""))
        covered.update(hit)
        used.append((wf.workflow_id, tuple(o for o in operations if o in hit)))
    return Coverage(
        total=len(operations),
        covered=tuple(o for o in operations if o in covered),
        uncovered=tuple(o for o in operations if o not in covered),
        unknown_steps=tuple(unknown),
        _used=tuple(used),
    )
