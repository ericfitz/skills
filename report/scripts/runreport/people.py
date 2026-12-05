"""Personas and access: persona cards and the access matrix."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .html import e
from .model import anchor
from .summaries import Accepted

if TYPE_CHECKING:
    from .render import Context

_UNSAFE_CLASS = re.compile(r"[^a-z0-9_-]")


_ACCESS_VALUES = ("allowed", "denied", "conditional", "unknown")


def css_token(value: object) -> str:
    """A value usable as a CSS class suffix; anything else becomes 'other'."""
    text = value if isinstance(value, str) else ""
    return text if text and not _UNSAFE_CLASS.search(text) else "other"


def accepted_html(ctx: Context, accepted: Accepted, tag: str = "p") -> str:
    cites = " ".join(ctx.link(kind, identifier) for kind, identifier in accepted.cites)
    tail = f' <span class="cites">{cites}</span>' if cites else ""
    return f'<{tag} class="blurb" data-source="summary">{e(accepted.text)}{tail}</{tag}>'


def matrix_id(persona_id: str) -> str:
    return "matrix-" + anchor("persona", persona_id)[len("persona-") :]


def _dicts(value: object) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _matrix_rows(ctx: Context, cells: list[tuple[int, dict]]) -> list[str]:
    personas = list(ctx.model.ids["persona"])
    if personas:
        return personas
    seen: list[str] = []
    for _, cell in cells:
        pid = cell.get("persona_id")
        if isinstance(pid, str) and pid not in seen:
            seen.append(pid)
    return seen


def _cell_html(cell: dict | None) -> str:
    if cell is None:
        return '<td class="access access-unknown">unknown (no cell recorded)</td>'
    access = cell.get("access")
    shown = access if isinstance(access, str) else "unknown"
    parts = [f'<span class="access-value">{e(shown)}</span>']
    if isinstance(cell.get("condition"), str) and cell["condition"].strip():
        parts.append(f'<span class="condition">{e(cell["condition"])}</span>')
    if cell.get("doc_code_conflict") is not None:
        parts.append('<span class="pill flag">conflict</span>')
    known = access if access in _ACCESS_VALUES else "other"
    return f'<td class="access access-{known}">{" ".join(parts)}</td>'


def _matrix(ctx: Context) -> tuple[str, bool]:
    bundle = ctx.model.bundle
    matrix = bundle.data("access-matrix")
    if not isinstance(matrix, dict):
        return "<p>Not run: access-matrix.json was not supplied, so no access matrix is shown.</p>", False
    cells = [(i, c) for i, c in enumerate(matrix.get("cells") or []) if isinstance(c, dict)]
    by_pair: dict[tuple[object, object], dict] = {}
    for _, cell in cells:
        by_pair.setdefault((cell.get("persona_id"), cell.get("journey_id")), cell)
    rows, journeys = _matrix_rows(ctx, cells), ctx.model.kept
    head = "".join(f'<th scope="col">{ctx.link("journey", j)}</th>' for j in journeys) + '<th scope="col">Raw data</th>'
    body = []
    for pid in rows:
        persona = ctx.model.ids["persona"].get(pid)
        label = persona.get("name") if isinstance(persona, dict) and isinstance(persona.get("name"), str) else pid
        tds = "".join(_cell_html(by_pair.get((pid, j))) for j in journeys)
        mine = [(i, c) for i, c in cells if c.get("persona_id") == pid]
        evidence = [
            x for _, c in mine for key in ("evidence", "doc_evidence") for x in c.get(key) or [] if isinstance(x, str)
        ]
        record = {"persona_id": pid, "cells": [c for _, c in mine], "evidence": evidence}
        pointer = ", ".join(f"/cells/{i}" for i, _ in mine) or "/cells"
        raw = ctx.raw.control(record, bundle.inputs["access-matrix"].name, pointer)
        who = ctx.link("persona", pid, label)
        body.append(f'<tr id="{e(matrix_id(pid))}"><th scope="row">{who}</th>{tds}<td>{raw}</td></tr>')
    stray = sorted({str(c.get("persona_id")) for _, c in cells if c.get("persona_id") not in rows})
    note = (
        f'<p class="note">Cells name personas that are not listed: {", ".join(e(s) for s in stray)}.</p>'
        if stray
        else ""
    )
    table = (
        '<div class="scroll"><table class="matrix"><thead><tr><th scope="col">Persona</th>'
        f"{head}</tr></thead><tbody>{''.join(body)}</tbody></table></div>"
    )
    return table + note, True


def personas_section(ctx: Context) -> str:
    model = ctx.model
    personas = model.ids["persona"]
    parts = [ctx.summary("personas", f"{len(personas)} personas and the access each has to the kept journeys.")]
    matrix_html, has_matrix = _matrix(ctx)
    if not personas and not has_matrix:
        parts.append("<p>Not run: personas.json and access-matrix.json were not supplied.</p>")
        return "".join(parts)
    cards = []
    for pid, persona in personas.items():
        journeys = " ".join(ctx.link("journey", j) for j in model.journeys_of_persona.get(pid, []))
        cases = [u.get("summary") for u in _dicts(persona.get("use_cases")) if isinstance(u.get("summary"), str)]
        accepted = ctx.prose.personas.get(pid)
        extras = [
            f"<li>{e(label)}: {value}</li>"
            for label, value in (("Journeys", journeys), ("Access", f'<a href="#{e(matrix_id(pid))}">matrix row</a>'))
            if value and (label != "Access" or has_matrix)
        ]
        cards.append(
            f'<article class="card" id="{e(anchor("persona", pid))}"><h3>{e(persona.get("name", pid))}</h3>'
            f'<div class="meta"><span class="pill">{e(persona.get("kind", "unknown"))}</span></div>'
            f"<p>{e(persona.get('description', ''))}</p>"
            + (f'<ul class="tight">{"".join(f"<li>{e(c)}</li>" for c in cases)}</ul>' if cases else "")
            + (accepted_html(ctx, accepted) if accepted is not None else "")
            + (f'<ul class="tight">{"".join(extras)}</ul>' if extras else "")
            + ctx.record("persona", pid)
            + "</article>"
        )
    if cards:
        parts.append(f'<div class="cards">{"".join(cards)}</div>')
    parts.append("<h3>Access matrix</h3>" + matrix_html)
    return "".join(parts)
