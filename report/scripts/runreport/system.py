"""System sections: stack and topology, dependencies and health, resilience."""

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


# ---- Stack and topology -------------------------------------------------------------------------------------


def _stack_block(ctx: Context) -> str:
    stack = ctx.model.bundle.data("stack")
    if stack is None:
        return "<h3>Stack</h3>" + not_run("stack.json")
    languages = [f"{e(lang['name'])} ({e(round(lang['share'] * 100, 1))}%)" for lang in stack["languages"]]
    mono = stack.get("monorepo")
    if mono is not None:
        packages = [e(p) for p in mono.get("packages", [])]
        monorepo = ("yes" if mono["is"] else "no") + (f" ({', '.join(packages)})" if packages else "")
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
    if topology is None:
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
        records = topology.get(key)
        if not records:
            parts.append(
                f"<h4>{e(heading)}</h4><p>{shown(topology, key) if key not in topology else 'none recorded'}</p>"
            )
            return
        rows = [
            row([shown(rec, field) for _, field in columns] + [raw_at(ctx, "topology", rec, key, i)])
            for i, rec in enumerate(records)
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
    if docs is None:
        return "<h3>Documentation and requirements</h3>" + not_run("docs.json")
    corpus, requirements = docs["corpus"], docs["requirements"]
    authority = {c["id"]: c["authority"] for c in corpus}
    parts = [
        "<h3>Documentation and requirements</h3>",
        f"<p>{len(corpus)} documents read or listed; {len(requirements)} requirements extracted. "
        f"Coverage confidence: {shown(docs, 'coverage_confidence')}.</p>",
    ]
    rows, seen = [], set()
    for i, req in enumerate(requirements):
        rid = req["id"]
        ident = None
        if rid not in seen:
            seen.add(rid)
            ident = anchor("requirement", rid)
        refs = [authority[r["corpus_id"]] for r in req["source_refs"] if r["corpus_id"] in authority]
        staleness = req.get("staleness")
        status = shown(staleness, "stated_status") if staleness is not None else shown(req, "staleness")
        rows.append(
            row(
                [
                    f"<code>{shown(req, 'id')}</code>",
                    shown(req, "statement"),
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
        for i, rec in enumerate(docs["unavailable_sources"])
    ]
    if unavailable:
        parts.append("<h4>Unavailable sources</h4>" + _list(unavailable))
    deferred = [
        f"{shown(rec, 'locator')}: {shown(rec, 'why_deferred')}" + raw_at(ctx, "docs", rec, "deferred", i)
        for i, rec in enumerate(docs.get("deferred", []))
    ]
    if deferred:
        parts.append("<h4>Deferred documents</h4>" + _list(deferred))
    questions = [e(q) for q in docs.get("open_questions", [])]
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
        return ctx.summary("dependencies", "No dependency model was supplied.") + not_run("synthesis.json")
    categories = synthesis["inventory"]["categories"]
    components = synthesis.get("components", [])
    total = sum(len(body["dependencies"]) for body in categories.values())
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
                str(len(body["dependencies"])),
                shown(body, "status"),
                raw_at(
                    ctx,
                    "synthesis",
                    {k: v for k, v in body.items() if k != "dependencies"},
                    "inventory",
                    "categories",
                    name,
                    note="dependencies omitted; each is listed in its own row",
                ),
            ]
        )
        for name, body in categories.items()
    ]
    parts.append("<h3>Categories</h3>" + table(["Category", "Dependencies", "Status", "Raw data"], cat_rows))
    # Components.
    seen: set[str] = set()

    def ident_for(identifier: str) -> str | None:
        if identifier not in seen:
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
                    raw_at(ctx, "synthesis", c, "components", i),
                ],
                ident_for(c["id"]),
            )
            for i, c in enumerate(components)
        ]
        parts.append("<h3>Components</h3>" + table(["Id", "Name", "Role", "Raw data"], crows))
    # Per-category dependencies.
    package_count = 0
    drawn: list[tuple[str, str]] = [(c["id"], c["name"]) for c in components]
    for name, body in categories.items():
        deps = body["dependencies"]
        if name == "package":
            package_count += len(deps)
        else:
            drawn.extend((d["id"], d["name"]) for d in deps)
        rows = [
            row(
                [
                    f"<code>{shown(d, 'id')}</code>",
                    shown(d, "name"),
                    shown(d, "lifecycle"),
                    raw_at(ctx, "synthesis", d, "inventory", "categories", name, "dependencies", i),
                ],
                ident_for(d["id"]),
            )
            for i, d in enumerate(deps)
        ]
        body_html = table(["Id", "Name", "Lifecycle", "Raw data"], rows) if rows else "<p>none recorded</p>"
        parts.append(f"<details><summary>{e(name)} ({len(deps)})</summary>{body_html}</details>")
    # Graph nodes that no other list carries still need their anchor.
    graph = synthesis["graph"]
    extra = [
        row(
            [
                f"<code>{shown(n, 'id')}</code>",
                shown(n, "name"),
                shown(n, "category"),
                raw_at(ctx, "synthesis", n, "graph", "nodes", i),
            ],
            ident_for(n["id"]),
        )
        for i, n in enumerate(graph["nodes"])
        if n["id"] not in seen
    ]
    if extra:
        parts.append("<h3>Other graph nodes</h3>" + table(["Id", "Name", "Category", "Raw data"], extra))
    # Graph.
    graph_edges = graph["edges"]
    drawn = list(dict.fromkeys(drawn))
    members = {n for n, _ in drawn}
    drawn_edges = [
        (ed["from"], ed["to"], ed["kind"]) for ed in graph_edges if ed["from"] in members and ed["to"] in members
    ]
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
                raw_at(ctx, "synthesis", ed, "graph", "edges", i),
            ]
        )
        for i, ed in enumerate(graph_edges)
    ]
    if erows:
        parts.append(
            f"<details><summary>All edges ({len(erows)})</summary>"
            + table(["From", "To", "Kind", "Lifecycle", "Raw data"], erows)
            + "</details>"
        )
    cycle_items = [" → ".join(e(n) for n in cycle) for cycle in graph["cycles"]]
    parts.append("<h3>Cycles</h3>" + (_list(cycle_items) if cycle_items else "<p>none recorded</p>"))
    # Health.
    hrows = []
    for i, entry in enumerate(synthesis["health"]):
        for j, cond in enumerate(entry["conditions"]):
            expectation = cond["expectation"]
            expected = "no declaration found" if expectation is None else shown(expectation, "value")
            required = [ctx.link("dependency", r) for r in cond["required_for"]]
            hrows.append(
                row(
                    [
                        ctx.link("dependency", entry["service_id"]),
                        shown(cond, "kind"),
                        ctx.link("dependency", cond["subject_id"]),
                        expected,
                        " ".join(required) or "none recorded",
                        raw_at(ctx, "synthesis", cond, "health", i, "conditions", j),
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


# ---- Resilience ---------------------------------------------------------------------------------------


def resilience_section(ctx: Context) -> str:
    supplied = "supplied" if "resilience" in ctx.model.bundle.inputs else "not supplied"
    summary = ctx.summary("resilience", f"Resilience: output {supplied}.")
    resilience = ctx.model.bundle.data("resilience")
    if resilience is None:
        return summary + not_run("resilience.json")
    findings = resilience["findings"]
    groups: dict[str, list[tuple[int, dict]]] = {s: [] for s in _STATUS_ORDER}
    for i, finding in enumerate(findings):
        groups[finding["status"]].append((i, finding))
    parts = [summary, f"<p>{len(findings)} findings.</p>"]
    for status, members in groups.items():
        if not members:
            continue
        rows = []
        for i, finding in members:
            rows.append(
                row(
                    [
                        f"<code>{shown(finding, 'id')}</code>",
                        ctx.link("dependency", finding["dependency_id"]),
                        shown(finding, "failure_mode"),
                        shown(finding, "confidence"),
                        str(len(finding["remediation"])),
                        raw_at(ctx, "resilience", finding, "findings", i),
                    ]
                )
            )
        parts.append(
            f"<h3>{e(status)} ({len(members)})</h3>"
            + table(["Finding", "Dependency", "Failure mode", "Confidence", "Remediations", "Raw data"], rows)
        )
    return "".join(parts)
