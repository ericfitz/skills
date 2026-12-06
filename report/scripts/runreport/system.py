"""System sections: stack and topology, dependencies and health, exposure and resilience."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .html import clip, e
from .layout import LABEL_MAX_PX, layered, run_offset, track_path
from .model import _pointer, anchor

if TYPE_CHECKING:
    from .render import Context

# A station label is centered on its station and up to LABEL_MAX_PX wide: the side padding holds half of it.
_COL, _ROW, _PAD_X, _PAD_Y = 200, 72, -(-LABEL_MAX_PX // 2), 36
_STATUS_ORDER = ("gap", "partial", "not_assessable", "covered")
_LINK_WORDING = {
    "reachable": "reachable",
    "not_reached": "not reached (not proof of absence)",
    "unresolved": "unresolved",
}


def dicts(value: object) -> list[tuple[int, dict]]:
    return [(i, item) for i, item in enumerate(value) if isinstance(item, dict)] if isinstance(value, list) else []


def shown(record: dict, key: str) -> str:
    """Absent, null and empty read as "not supplied", "no value recorded" and "none recorded"; the result is escaped."""
    if key not in record:
        return "not supplied"
    value = record[key]
    if value is None:
        return "no value recorded"
    if isinstance(value, list):
        return ", ".join(e(v) for v in value) if value else "none recorded"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return e(value)


def table(headers: list[str], rows: list[str]) -> str:
    """rows are complete <tr> strings."""
    head = "".join(f'<th scope="col">{e(h)}</th>' for h in headers)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'


def row(cells: list[str], identifier: str | None = None) -> str:
    ident = f' id="{e(identifier)}"' if identifier else ""
    return f"<tr{ident}>{''.join(f'<td>{c}</td>' for c in cells)}</tr>"


def raw_at(ctx: Context, kind: str, record: object, *pointer: object, note: str | None = None) -> str:
    return ctx.raw.control(record, ctx.model.bundle.inputs[kind].name, _pointer(*pointer), note)


def not_run(what: str) -> str:
    return f"<p>Not run: {e(what)} was not supplied.</p>"


def _list(items: list[str]) -> str:
    return '<ul class="tight">' + "".join(f"<li>{item}</li>" for item in items) + "</ul>"


def _texts(value: object) -> list[str]:
    return [e(v) for v in value if isinstance(v, str)] if isinstance(value, list) else []


# ---- Stack and topology -------------------------------------------------------------------------------------


def _stack_block(ctx: Context) -> str:
    stack = ctx.model.bundle.data("stack")
    if not isinstance(stack, dict):
        return "<h3>Stack</h3>" + not_run("stack.json")
    languages = [
        f"{e(lang.get('name', '?'))} ({e(round(lang['share'] * 100, 1))}%)"
        if isinstance(lang.get("share"), int | float) and not isinstance(lang.get("share"), bool)
        else e(lang.get("name", "?"))
        for _, lang in dicts(stack.get("languages"))
    ]
    mono = stack.get("monorepo")
    if isinstance(mono, dict):
        packages = _texts(mono.get("packages"))
        monorepo = ("yes" if mono.get("is") is True else "no") + (f" ({', '.join(packages)})" if packages else "")
    else:
        monorepo = shown(stack, "monorepo")
    facts = [
        ("Primary language", shown(stack, "primary_language")),
        ("Languages", ", ".join(languages) if languages else shown(stack, "languages")),
        ("Runtimes", shown(stack, "runtimes")),
        ("Package managers", shown(stack, "package_managers")),
        ("Build commands", shown(stack, "build_commands")),
        ("Monorepo", monorepo),
        ("Unknowns", shown(stack, "unknowns")),
        ("Confidence", shown(stack, "confidence")),
    ]
    items = [f"{e(label)}: {value}" for label, value in facts]
    return "<h3>Stack</h3>" + _list(items) + raw_at(ctx, "stack", stack)


def _topology_block(ctx: Context) -> str:
    topology = ctx.model.bundle.data("topology")
    if not isinstance(topology, dict):
        return "<h3>Topology</h3>" + not_run("topology.json")
    parts = ["<h3>Topology</h3>"]
    parts.append(
        _list(
            [
                f"Shape: {shown(topology, 'shape')}",
                f"Configuration mechanism: {shown(topology, 'config_mechanism')}",
                f"Startup sequence: {shown(topology, 'startup_sequence')}",
                f"Ports and endpoints: {shown(topology, 'ports_and_endpoints')}",
            ]
        )
    )

    def named(heading: str, key: str, columns: list[tuple[str, str]]) -> None:
        records = dicts(topology.get(key))
        if not records:
            parts.append(
                f"<h4>{e(heading)}</h4><p>{shown(topology, key) if key not in topology else 'none recorded'}</p>"
            )
            return
        rows = [
            row([shown(rec, field) for _, field in columns] + [raw_at(ctx, "topology", rec, key, i)])
            for i, rec in records
        ]
        parts.append(f"<h4>{e(heading)}</h4>" + table([c for c, _ in columns] + ["Raw data"], rows))

    named("Components", "components", [("Name", "name"), ("Role", "role")])
    named(
        "Real dependencies",
        "real_dependencies",
        [("Name", "name"), ("Kind", "kind"), ("How started", "how_started"), ("Configuration source", "config_source")],
    )
    named("Third parties", "external_third_parties", [("Name", "name"), ("Used for", "used_for")])
    named(
        "Standup notes",
        "standup_notes",
        [
            ("Component", "component"),
            ("Standup difficulty", "standup_difficulty"),
            ("Configuration needed", "config_needed"),
            ("Externally reachable", "externally_reachable"),
        ],
    )
    named("Assumptions", "assumptions", [("Claim", "claim"), ("Why unconfirmed", "why_unconfirmed")])
    return "".join(parts)


def _docs_block(ctx: Context) -> str:
    docs = ctx.model.bundle.data("docs")
    if not isinstance(docs, dict):
        return "<h3>Documentation and requirements</h3>" + not_run("docs.json")
    corpus = dicts(docs.get("corpus"))
    requirements = dicts(docs.get("requirements"))
    authority = {c.get("id"): c.get("authority") for _, c in corpus if isinstance(c.get("id"), str)}
    parts = [
        "<h3>Documentation and requirements</h3>",
        f"<p>{len(corpus)} documents read or listed; {len(requirements)} requirements extracted. "
        f"Coverage confidence: {shown(docs, 'coverage_confidence')}.</p>",
    ]
    rows, seen = [], set()
    for i, req in requirements:
        rid = req.get("id")
        ident = None
        if isinstance(rid, str) and rid not in seen:
            seen.add(rid)
            ident = anchor("requirement", rid)
        refs = [
            authority[r["corpus_id"]]
            for _, r in dicts(req.get("source_refs"))
            if isinstance(r.get("corpus_id"), str) and isinstance(authority.get(r["corpus_id"]), str)
        ]
        staleness = req.get("staleness")
        status = shown(staleness, "stated_status") if isinstance(staleness, dict) else shown(req, "staleness")
        rows.append(
            row(
                [
                    f"<code>{shown(req, 'id')}</code>",
                    e(req.get("statement") or req.get("title") or "not supplied"),
                    shown(req, "modality"),
                    ", ".join(e(a) for a in dict.fromkeys(refs)) or "not supplied",
                    status,
                    shown(req, "actors"),
                    raw_at(ctx, "docs", req, "requirements", i),
                ],
                ident,
            )
        )
    if rows:
        parts.append(table(["Id", "Requirement", "Modality", "Authority", "Stated status", "Actors", "Raw data"], rows))
    else:
        parts.append("<p>No requirements recorded.</p>")
    unavailable = [
        f"{shown(rec, 'locator')}: {shown(rec, 'reason')}" + raw_at(ctx, "docs", rec, "unavailable_sources", i)
        for i, rec in dicts(docs.get("unavailable_sources"))
    ]
    if unavailable:
        parts.append("<h4>Unavailable sources</h4>" + _list(unavailable))
    deferred = [
        f"{shown(rec, 'locator')}: {shown(rec, 'why_deferred')}" + raw_at(ctx, "docs", rec, "deferred", i)
        for i, rec in dicts(docs.get("deferred"))
    ]
    if deferred:
        parts.append("<h4>Deferred documents</h4>" + _list(deferred))
    questions = _texts(docs.get("open_questions"))
    if questions:
        parts.append("<h4>Open questions</h4>" + _list(questions))
    return "".join(parts)


def stack_section(ctx: Context) -> str:
    bundle = ctx.model.bundle
    present = [k for k in ("stack", "topology", "docs") if k in bundle.inputs]
    return (
        ctx.summary("stack", f"Stack, topology and documentation: {len(present)} of 3 outputs supplied.")
        + _stack_block(ctx)
        + _topology_block(ctx)
        + _docs_block(ctx)
    )


# ---- Dependencies and health --------------------------------------------------------------------------------


def _graph(ctx: Context, synthesis: dict, drawn: list[tuple[str, str]], edges: list[tuple[str, str, str]]) -> str:
    first: dict[str, str] = {}
    for node, label in drawn:
        first.setdefault(node, label)
    drawn = list(first.items())
    edges = list(dict.fromkeys(edges))
    # Only depends_on edges are dependencies: they alone decide layout and which edge closes a cycle.
    depends = [(a, b) for a, b, kind in edges if kind == "depends_on"]
    nodes = [node for node, _ in drawn]
    placed = layered(nodes, depends)
    width = max((c for c, _ in placed.values()), default=0) * _COL + _PAD_X * 2
    height = max((r for _, r in placed.values()), default=0) * _ROW + _PAD_Y * 2 + 20
    right = 0  # rightmost x a same-column track reaches

    def at(node: str) -> tuple[int, int]:
        column, row_ = placed[node]
        return _PAD_X + column * _COL, _PAD_Y + row_ * _ROW

    tracks, any_back, any_relates = [], False, False
    back_pairs: set[frozenset[str]] = set()  # pairs whose depends_on edge closes a cycle (drawn as a dashed arc)
    for source, needed in depends:
        if source not in placed or needed not in placed or source == needed:
            continue
        forward = placed[needed][0] < placed[source][0]
        any_back = any_back or not forward
        d = track_path(at(source), at(needed), forward, col=_COL)
        if not forward:
            back_pairs.add(frozenset((source, needed)))
        tracks.append(f'<path class="track{"" if forward else " back"}" d="{d}"/>')
    # relates_to joins one real-world thing seen from two categories, usually recorded both ways: draw it once.
    seen_pairs: set[frozenset[str]] = set()
    depends_pairs = {frozenset(pair) for pair in depends}
    for a, b, kind in edges:
        pair = frozenset((a, b))
        if kind != "relates_to" or a == b or a not in placed or b not in placed or pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        source, needed = (a, b) if placed[b][0] <= placed[a][0] else (b, a)
        forward = placed[needed][0] < placed[source][0]
        any_relates = True
        # A pair that is also a dependency would lie on the solid track: bow the dotted one off it. When that
        # dependency closes a cycle its dashed arc bows upward, so the dotted one bows the other way.
        bow = pair in depends_pairs
        d = track_path(at(source), at(needed), forward, col=_COL, bow=bow, below=pair in back_pairs)
        if at(source)[0] == at(needed)[0]:
            right = max(right, at(source)[0] + run_offset(_COL, bow))
        tracks.append(f'<path class="track relates" d="{d}"/>')
    stations = []
    for node, label in drawn:
        x, y = at(node)
        full = node if label == node else f"{node} {label}"
        stations.append(
            f'<a href="#{e(anchor("dependency", node))}" aria-label="{e(full)}"><title>{e(full)}</title>'
            f'<circle class="station cu" cx="{x}" cy="{y}" r="9"/>'
            f'<text x="{x}" y="{y + 26}" text-anchor="middle">{e(clip(node, 26))}</text></a>'
        )
    width = max(width, right + _PAD_X // 4)  # a same-column run sits right of its column: keep it inside the SVG
    label = f"Dependency graph of {len(nodes)} components and non-package dependencies"
    note = "<p>A dashed line is a dependency that closes a cycle.</p>" if any_back else ""
    if any_relates:
        note += "<p>A dotted line joins two records that describe the same thing.</p>"
    return (
        f'{note}<div class="mapbox"><svg class="routemap" role="group" aria-label="{e(label)}" '
        f'viewBox="0 0 {width} {height}" width="{width}" height="{height}">'
        f"{''.join(tracks)}{''.join(stations)}</svg></div>"
    )


def dependencies_section(ctx: Context) -> str:
    synthesis = ctx.model.bundle.synthesis()
    if synthesis is None:
        return ctx.summary("dependencies", "No dependency model was supplied.") + not_run(
            "synthesis.json (or synthesis.exposure.json)"
        )
    kind = ctx.model.bundle.synthesis_kind()
    inventory = synthesis.get("inventory")
    categories = inventory.get("categories") if isinstance(inventory, dict) else None
    categories = categories if isinstance(categories, dict) else {}
    components = dicts(synthesis.get("components"))
    total = sum(len(dicts(b.get("dependencies"))) for b in categories.values() if isinstance(b, dict))
    parts = [
        ctx.summary(
            "dependencies",
            f"{total} dependencies in {len(categories)} categories and {len(components)} components.",
        )
    ]
    # Category table.
    cat_rows = [
        row(
            [
                f"<code>{e(name)}</code>",
                str(len(dicts(body.get("dependencies")))) if isinstance(body, dict) else "0",
                shown(body, "status") if isinstance(body, dict) else "not supplied",
                raw_at(
                    ctx,
                    kind,
                    {k: v for k, v in body.items() if k != "dependencies"},
                    "inventory",
                    "categories",
                    name,
                    note="dependencies omitted; each is listed in its own row",
                )
                if isinstance(body, dict)
                else "",
            ]
        )
        for name, body in categories.items()
    ]
    parts.append("<h3>Categories</h3>" + table(["Category", "Dependencies", "Status", "Raw data"], cat_rows))
    # Components.
    seen: set[str] = set()

    def ident_for(identifier: object) -> str | None:
        if isinstance(identifier, str) and identifier not in seen:
            seen.add(identifier)
            return anchor("dependency", identifier)
        return None

    if components:
        crows = [
            row(
                [
                    f"<code>{shown(c, 'id')}</code>",
                    shown(c, "name"),
                    shown(c, "role"),
                    raw_at(ctx, kind, c, "components", i),
                ],
                ident_for(c.get("id")),
            )
            for i, c in components
        ]
        parts.append("<h3>Components</h3>" + table(["Id", "Name", "Role", "Raw data"], crows))
    # Per-category dependencies.
    package_count = 0
    drawn: list[tuple[str, str]] = [
        (c["id"], str(c.get("name", c["id"]))) for _, c in components if isinstance(c.get("id"), str)
    ]
    for name, body in categories.items():
        deps = dicts(body.get("dependencies")) if isinstance(body, dict) else []
        if name == "package":
            package_count += len(deps)
        else:
            drawn.extend((d["id"], str(d.get("name", d["id"]))) for _, d in deps if isinstance(d.get("id"), str))
        rows = [
            row(
                [
                    f"<code>{shown(d, 'id')}</code>",
                    shown(d, "name"),
                    shown(d, "lifecycle"),
                    raw_at(ctx, kind, d, "inventory", "categories", name, "dependencies", i),
                ],
                ident_for(d.get("id")),
            )
            for i, d in deps
        ]
        body_html = table(["Id", "Name", "Lifecycle", "Raw data"], rows) if rows else "<p>none recorded</p>"
        parts.append(f"<details><summary>{e(name)} ({len(deps)})</summary>{body_html}</details>")
    # Graph nodes that no other list carries still need their anchor.
    graph = synthesis.get("graph") if isinstance(synthesis.get("graph"), dict) else {}
    extra = [
        row(
            [
                f"<code>{shown(n, 'id')}</code>",
                shown(n, "name"),
                shown(n, "category"),
                raw_at(ctx, kind, n, "graph", "nodes", i),
            ],
            ident_for(n.get("id")),
        )
        for i, n in dicts(graph.get("nodes"))
        if isinstance(n.get("id"), str) and n["id"] not in seen
    ]
    if extra:
        parts.append("<h3>Other graph nodes</h3>" + table(["Id", "Name", "Category", "Raw data"], extra))
    # Graph.
    graph_edges = dicts(graph.get("edges"))
    drawn = list(dict.fromkeys(drawn))
    members = {n for n, _ in drawn}
    pairs_ = [
        (str(ed["from"]), str(ed["to"]), str(ed.get("kind")))
        for _, ed in graph_edges
        if isinstance(ed.get("from"), str) and isinstance(ed.get("to"), str)
    ]
    drawn_edges = [(a, b, k) for a, b, k in pairs_ if a in members and b in members]
    parts.append("<h3>Dependency graph</h3>")
    parts.append(
        f"<p>The graph draws components and non-package dependencies; {package_count} packages are counted, "
        "not drawn. Every edge is listed below.</p>"
    )
    parts.append(_graph(ctx, synthesis, drawn, drawn_edges))
    erows = [
        row(
            [
                shown(ed, "from"),
                shown(ed, "to"),
                shown(ed, "kind"),
                shown(ed, "lifecycle"),
                raw_at(ctx, kind, ed, "graph", "edges", i),
            ]
        )
        for i, ed in graph_edges
    ]
    if erows:
        parts.append(
            f"<details><summary>All edges ({len(erows)})</summary>"
            + table(["From", "To", "Kind", "Lifecycle", "Raw data"], erows)
            + "</details>"
        )
    cycles = graph.get("cycles")
    cycle_items = [
        " → ".join(e(n) for n in cycle)
        for cycle in (cycles if isinstance(cycles, list) else [])
        if isinstance(cycle, list)
    ]
    parts.append(
        "<h3>Cycles</h3>"
        + (
            _list(cycle_items)
            if cycle_items
            else f"<p>{shown(graph, 'cycles') if 'cycles' not in graph else 'none recorded'}</p>"
        )
    )
    # Health.
    hrows = []
    for i, entry in dicts(synthesis.get("health")):
        service = entry.get("service_id")
        for j, cond in dicts(entry.get("conditions")):
            expectation = cond.get("expectation")
            if isinstance(expectation, dict):
                expected = shown(expectation, "value")
            elif "expectation" in cond and expectation is None:
                expected = "no declaration found"
            else:
                expected = shown(cond, "expectation")
            subject = cond.get("subject_id")
            required = [
                ctx.link("dependency", r) if isinstance(r, str) else e(r) for r in cond.get("required_for") or []
            ]
            hrows.append(
                row(
                    [
                        ctx.link("dependency", service) if isinstance(service, str) else shown(entry, "service_id"),
                        shown(cond, "kind"),
                        ctx.link("dependency", subject) if isinstance(subject, str) else shown(cond, "subject_id"),
                        expected,
                        " ".join(required) or "none recorded",
                        raw_at(ctx, kind, cond, "health", i, "conditions", j),
                    ]
                )
            )
    parts.append(
        "<h3>Health conditions</h3>"
        + (
            table(["Service", "Kind", "Subject", "Expectation", "Required for", "Raw data"], hrows)
            if hrows
            else "<p>No health conditions recorded.</p>"
        )
    )
    return "".join(parts)


# ---- Exposure and resilience --------------------------------------------------------------------------------


def _statistics(stats: object) -> str:
    if not isinstance(stats, dict):
        return ""
    lines = []
    for group, values in stats.items():
        if isinstance(values, dict):
            lines.append(f"{e(group)}: " + ", ".join(f"{e(k)} {e(v)}" for k, v in values.items()))
        else:
            lines.append(f"{e(group)}: {e(values)}")
    return "<h4>Statistics</h4>" + _list(lines)


def _exposure_block(ctx: Context) -> str:
    exposure = ctx.model.bundle.data("exposure")
    if not isinstance(exposure, dict):
        return "<h3>Exposure</h3>" + not_run("exposure.json")
    links = dicts(exposure.get("links"))
    by_journey: dict[str, list[tuple[int, dict]]] = {}
    for i, link in links:
        by_journey.setdefault(str(link.get("journey_id")), []).append((i, link))
    listed = dicts(exposure.get("journeys"))
    order = [str(j["id"]) for _, j in listed if isinstance(j.get("id"), str)]
    order += [j for j in by_journey if j not in order]
    meta = {str(j["id"]): (i, j) for i, j in listed if isinstance(j.get("id"), str)}
    parts = ["<h3>Exposure</h3>"]
    for journey_id in dict.fromkeys(order):
        entry = meta.get(journey_id)
        title = ctx.link("journey", journey_id, f"{journey_id} {entry[1].get('name', '')}".strip() if entry else None)
        detail = ""
        if entry is not None:
            reason = entry[1].get("unresolved_reason")
            detail = (
                f"<p>Entry point: {shown(entry[1], 'entry_point')}."
                + (f" Not resolved to a graph node: {e(reason)}" if reason else "")
                + "</p>"
                + raw_at(ctx, "exposure", entry[1], "journeys", entry[0])
            )
        rows = []
        for i, link in by_journey.get(journey_id, []):
            status = link.get("status")
            words = (
                _LINK_WORDING.get(status, f"unrecognized status: {e(status)}")
                if isinstance(status, str)
                else "unrecognized status"
            )
            unresolved = link.get("unresolved")
            if isinstance(unresolved, dict) and unresolved.get("reason"):
                words += f" ({e(unresolved['reason'])})"
            dep = link.get("dependency_id")
            rows.append(
                row(
                    [
                        ctx.link("dependency", dep) if isinstance(dep, str) else shown(link, "dependency_id"),
                        words,
                        shown(link, "review"),
                        raw_at(ctx, "exposure", link, "links", i),
                    ]
                )
            )
        body = table(["Dependency", "Status", "Review", "Raw data"], rows) if rows else "<p>No links recorded.</p>"
        parts.append(f"<h4>{title}</h4>{detail}{body}")
    parts.append(_statistics(exposure.get("statistics")))
    return "".join(parts)


def _resilience_block(ctx: Context) -> str:
    resilience = ctx.model.bundle.data("resilience")
    if not isinstance(resilience, dict):
        return "<h3>Resilience</h3>" + not_run("resilience.json")
    findings = dicts(resilience.get("findings"))
    groups: dict[str, list[tuple[int, dict]]] = {s: [] for s in _STATUS_ORDER}
    for i, finding in findings:
        status = finding.get("status")
        groups.setdefault(status if isinstance(status, str) else "(no status)", []).append((i, finding))
    parts = [f"<h3>Resilience</h3><p>{len(findings)} findings.</p>"]
    for status, members in groups.items():
        if not members:
            continue
        label = status if status in _STATUS_ORDER else f"unrecognized status: {status}"
        rows = []
        for i, finding in members:
            dep = finding.get("dependency_id")
            remediation = finding.get("remediation")
            rows.append(
                row(
                    [
                        f"<code>{shown(finding, 'id')}</code>",
                        ctx.link("dependency", dep) if isinstance(dep, str) else shown(finding, "dependency_id"),
                        shown(finding, "failure_mode"),
                        shown(finding, "confidence"),
                        str(len(remediation)) if isinstance(remediation, list) else shown(finding, "remediation"),
                        raw_at(ctx, "resilience", finding, "findings", i),
                    ]
                )
            )
        parts.append(
            f"<h4>{e(label)} ({len(members)})</h4>"
            + table(["Finding", "Dependency", "Failure mode", "Confidence", "Remediations", "Raw data"], rows)
        )
    return "".join(parts)


def exposure_section(ctx: Context) -> str:
    bundle = ctx.model.bundle
    present = [k for k in ("exposure", "resilience") if k in bundle.inputs]
    return (
        ctx.summary("exposure", f"Exposure and resilience: {len(present)} of 2 outputs supplied.")
        + _exposure_block(ctx)
        + _resilience_block(ctx)
    )
