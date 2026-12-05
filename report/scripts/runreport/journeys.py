"""Journeys: the route map, journey cards grouped by cluster, and trimmed candidates."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .html import clip, e
from .layout import layered, track_path
from .model import anchor
from .people import accepted_html, css_token

if TYPE_CHECKING:
    from .render import Context

_COL, _ROW, _PAD_X, _PAD_Y = 190, 84, 95, 40


def _cluster_class(ctx: Context, journey_id: str) -> str:
    cluster = ctx.model.cluster_of.get(journey_id)
    if cluster is None:
        return "cu"
    return f"c{list(ctx.model.ids['cluster']).index(cluster) % 8}"


def _edges(ctx: Context) -> list[tuple[str, str]]:
    kept = set(ctx.model.kept)
    edges: list[tuple[str, str]] = []
    for journey_id in ctx.model.kept:
        needs = ctx.model.ids["journey"][journey_id].get("depends_on")
        for needed in needs if isinstance(needs, list) else []:
            if isinstance(needed, str) and needed in kept and (journey_id, needed) not in edges:
                edges.append((journey_id, needed))
    return edges


def route_map(ctx: Context) -> str:
    nodes, edges = ctx.model.kept, _edges(ctx)
    if not nodes:
        return "<p>No journeys were kept.</p>"
    placed = layered(nodes, edges)
    width = max((c for c, _ in placed.values()), default=0) * _COL + _PAD_X * 2
    height = max((r for _, r in placed.values()), default=0) * _ROW + _PAD_Y * 2 + 20

    def at(node: str) -> tuple[int, int]:
        column, row = placed[node]
        return _PAD_X + column * _COL, _PAD_Y + row * _ROW

    tracks, any_back = [], False
    # Every edge here is a layout edge (different columns, forward) or one that closes a cycle, which also spans
    # columns (the layout puts the needed station's column right of the dependent's): never a same-column run
    # that would leave the SVG, so the width needs no extension (unlike the dependency graph in system.py).
    for source, needed in edges:
        forward = placed[needed][0] < placed[source][0]
        any_back = any_back or not forward
        classes = f"track {_cluster_class(ctx, source)}" + ("" if forward else " back")
        tracks.append(f'<path class="{classes}" d="{track_path(at(source), at(needed), forward, col=_COL)}"/>')
    stations = []
    for node in nodes:
        x, y = at(node)
        name = ctx.model.ids["journey"][node].get("name")
        name = name if isinstance(name, str) else None
        full = f"{node} {name}" if name is not None else node
        name_line = (
            f'<text class="name" x="{x}" y="{y + 46}" text-anchor="middle">{e(clip(name, 24))}</text>'
            if name is not None
            else ""
        )
        stations.append(
            f'<a href="#{e(anchor("journey", node))}" aria-label="{e(full)}"><title>{e(full)}</title>'
            f'<circle class="station {_cluster_class(ctx, node)}" cx="{x}" cy="{y}" r="11"/>'
            f'<text class="id" x="{x}" y="{y + 30}" text-anchor="middle">{e(clip(node, 22))}</text>'
            f"{name_line}</a>"
        )
    label = f"Route map of {len(nodes)} journeys and {len(edges)} dependencies"
    legend = [
        f'<span class="c{i % 8}">{e(c.get("name", cid))}</span>'
        for i, (cid, c) in enumerate(ctx.model.ids["cluster"].items())
    ]
    if any(ctx.model.cluster_of.get(n) is None for n in nodes):
        legend.append('<span class="cu">Unclustered</span>')
    if any_back:
        legend.append('<span class="back">Dependency that closes a cycle</span>')
    return (
        f'<div class="legend">{"".join(legend)}</div><div class="mapbox"><svg class="routemap" role="group" '
        f'aria-label="{e(label)}" viewBox="0 0 {width} {height}" width="{width}" height="{height}">'
        f"{''.join(tracks)}{''.join(stations)}</svg></div>"
    )


def _operations(ctx: Context, journey_id: str) -> str:
    coverage = ctx.model.coverage
    if coverage is None:
        return "spec not supplied"
    used = {op for w in ctx.model.workflows if w.journey_id == journey_id for op in coverage.used_by(w)}
    return f"{len(used)} operations"


def _unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def _card(ctx: Context, journey_id: str, color: str) -> str:
    model = ctx.model
    journey = model.ids["journey"][journey_id]
    persona_id = journey.get("persona_id")
    persona = model.ids["persona"].get(persona_id) if isinstance(persona_id, str) else None
    meta = []
    if isinstance(persona_id, str):
        label = (
            persona.get("name") if isinstance(persona, dict) and isinstance(persona.get("name"), str) else persona_id
        )
        meta.append(f"<span>Persona: {ctx.link('persona', persona_id, label)}</span>")
    cluster = model.cluster_of.get(journey_id)
    if cluster is not None:
        meta.append(
            f"<span>Cluster: {ctx.link('cluster', cluster, model.ids['cluster'][cluster].get('name', cluster))}</span>"
        )
    crit = journey.get("business_criticality")
    if isinstance(crit, str):
        meta.append(f'<span class="pill crit-{css_token(crit)}">{e(crit)}</span>')
    if journey.get("rank") is not None:
        meta.append(f"<span>Rank {e(journey['rank'])}</span>")
    accepted = ctx.prose.journeys.get(journey_id)
    blurb = (
        accepted_html(ctx, accepted)
        if accepted is not None
        else f'<p class="blurb" data-source="narrative">{e(journey.get("narrative", ""))}</p>'
    )
    needs = [n for n in journey.get("depends_on") or [] if isinstance(n, str)]
    reached = _unique(
        [
            str(link["dependency_id"])
            for link in model.links_of_journey.get(journey_id, [])
            if link.get("status") == "reachable" and isinstance(link.get("dependency_id"), str)
        ]
    )
    workflows = _unique([w.workflow_id for w in model.workflows if w.journey_id == journey_id])
    rows = [
        ("Depends on", [ctx.link("journey", n) for n in _unique(needs)]),
        ("Dependencies reached", [ctx.link("dependency", d) for d in reached]),
        ("Scenarios", [ctx.link("scenario", s) for s in model.scenarios_of_journey.get(journey_id, [])]),
        ("Chaos scenarios", [ctx.link("chaos", c) for c in model.chaos_of_journey.get(journey_id, [])]),
        ("Workflows", [ctx.link("workflow", w) for w in workflows]),
    ]
    items = "".join(f"<li>{e(label)}: {' '.join(links)}</li>" for label, links in rows if links)
    name, ident, raw = (
        e(journey.get("name", journey_id)),
        e(anchor("journey", journey_id)),
        ctx.record("journey", journey_id),
    )
    return (
        f'<article class="card {color}" id="{ident}"><h3>{name} <code>{e(journey_id)}</code></h3>'
        f'<div class="meta">{"".join(meta)}</div>{blurb}'
        f'<ul class="tight">{items}<li>{_operations(ctx, journey_id)}</li></ul>{raw}</article>'
    )


def _trimmed(ctx: Context) -> str:
    rows = []
    for journey_id in ctx.model.trimmed:
        journey = ctx.model.ids["journey"][journey_id]
        rows.append(
            f'<tr id="{e(anchor("journey", journey_id))}"><td><code>{e(journey_id)}</code></td>'
            f"<td>{e(journey.get('name', ''))}</td><td>{e(journey.get('trim_reason') or 'no reason recorded')}"
            f"{ctx.record('journey', journey_id)}</td></tr>"
        )
    if not rows:
        return ""
    return (
        '<h3>Trimmed candidates</h3><div class="scroll"><table><thead><tr><th>Id</th><th>Name</th><th>Trim reason</th>'
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


def journeys_section(ctx: Context) -> str:
    model = ctx.model
    if ctx.model.bundle.journeys() is None:
        return ctx.summary("journeys", "No journeys were identified.") + (
            "<p>Not run: journeys.json (or a confirmed journeys.md) was not supplied.</p>"
        )
    parts = [
        ctx.summary("journeys", f"{len(model.kept)} journeys kept and {len(model.trimmed)} trimmed."),
        route_map(ctx),
    ]
    placed: set[str] = set()
    for i, (cluster_id, cluster) in enumerate(model.ids["cluster"].items()):
        members = [j for j in model.kept if model.cluster_of.get(j) == cluster_id]
        placed.update(members)
        parts.append(
            f'<h3 id="{e(anchor("cluster", cluster_id))}">{e(cluster.get("name", cluster_id))}</h3>'
            f"<p>{e(cluster.get('description', ''))}</p>"
            + (f'<div class="cards">{"".join(_card(ctx, j, f"c{i % 8}") for j in members)}</div>' if members else "")
            + ctx.record("cluster", cluster_id)
        )
    loose = [j for j in model.kept if j not in placed]
    if loose:
        parts.append(f'<h3>Unclustered</h3><div class="cards">{"".join(_card(ctx, j, "cu") for j in loose)}</div>')
    parts.append(_trimmed(ctx))
    return "".join(parts)
