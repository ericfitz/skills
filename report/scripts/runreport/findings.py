"""Gaps and disagreements: accepted findings, then templated documentation/code and access conflicts."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .html import e

if TYPE_CHECKING:
    from .render import Context

KINDS = {"gap": "Gap", "drift": "Drift", "policy": "Policy", "tooling": "Tooling"}


def _dicts(value: object) -> list[tuple[int, dict]]:
    return [(i, v) for i, v in enumerate(value) if isinstance(v, dict)] if isinstance(value, list) else []


def _finding(ctx: Context, index: int, finding: dict) -> str:
    kind = finding.get("kind") if finding.get("kind") in KINDS else "other"
    label = KINDS.get(str(kind), "Other")
    cites = " ".join(ctx.link(k, i) for k, i in finding.get("cites", []))
    return (
        f'<article class="finding finding-{kind}"><p class="k">{e(label)}</p><h4>{e(finding.get("title", ""))}</h4>'
        f"<p>{e(finding.get('body', ''))}</p>"
        + (f'<p class="cites">{cites}</p>' if cites else "")
        + ctx.raw.control(finding, "summaries (accepted findings)", f"/{index}")
        + "</article>"
    )


def _conflicts(ctx: Context) -> list[str]:
    bundle = ctx.model.bundle
    out: list[str] = []
    scenarios = bundle.data("scenarios")
    if isinstance(scenarios, dict):
        name = bundle.inputs["scenarios"].name
        for i, c in _dicts(scenarios.get("doc_code_conflicts")):
            rid = c.get("requirement_id")
            out.append(
                '<article class="conflict"><p class="k">Documentation and code disagree</p>'
                f"<p>Requirement {ctx.link('requirement', str(rid))}: {e(c.get('doc_claim', ''))}</p>"
                f"<p>Code: {e(c.get('code_evidence', ''))}</p><p>Authority: {e(c.get('authority', ''))}; "
                f"verdict: {e(c.get('verdict', ''))}</p>"
                + ctx.raw.control(c, name, f"/doc_code_conflicts/{i}")
                + "</article>"
            )
    matrix = bundle.data("access-matrix")
    if isinstance(matrix, dict):
        name = bundle.inputs["access-matrix"].name
        for i, cell in _dicts(matrix.get("cells")):
            conflict = cell.get("doc_code_conflict")
            if not isinstance(conflict, dict):
                continue
            out.append(
                '<article class="conflict"><p class="k">Access: documentation and code disagree</p>'
                f"<p>{ctx.link('persona', str(cell.get('persona_id')))} on "
                f"{ctx.link('journey', str(cell.get('journey_id')))}: docs say {e(conflict.get('docs_say', ''))}, "
                f"code says {e(conflict.get('code_says', ''))}.</p><p>{e(conflict.get('note', ''))}</p>"
                + ctx.raw.control(cell, name, f"/cells/{i}")
                + "</article>"
            )
    return out


def gaps_section(ctx: Context) -> str:
    findings = [_finding(ctx, i, f) for i, f in enumerate(ctx.prose.findings)]
    conflicts = _conflicts(ctx)
    parts = [ctx.summary("gaps", f"{len(findings)} findings and {len(conflicts)} recorded disagreements.")]
    if not findings and not conflicts:
        bundle = ctx.model.bundle
        missing = [
            label
            for label, supplied in (
                ("scenarios.json", "scenarios" in bundle.inputs),
                ("access-matrix.json", "access-matrix" in bundle.inputs),
                ("summaries.json", ctx.prose.status == "used"),
            )
            if not supplied
        ]
        if len(missing) == 3:
            return (
                parts[0] + f"<p>Not run: {e(', '.join(missing))} were not supplied, so no gaps could be recorded.</p>"
            )
        return parts[0] + "<p>No gaps were recorded.</p>"
    if findings:
        parts.append(f"<h3>Findings</h3>{''.join(findings)}")
    if conflicts:
        parts.append(f"<h3>Disagreements recorded by the contracts</h3>{''.join(conflicts)}")
    return "".join(parts)
