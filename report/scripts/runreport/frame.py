"""The overview figures, headline and lede, and the "Not covered and not run" section."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .html import e

if TYPE_CHECKING:
    from .render import Context

NOT_RUN = "not run"
_INLINE_OPERATIONS = 10


def _count(value: object) -> int:
    return len(value) if isinstance(value, list) else 0


def _counts(ctx: Context) -> list[tuple[str, int | None]]:
    """The six count figures in page order; None when the producing output was not supplied."""
    bundle, model = ctx.model.bundle, ctx.model
    synthesis = bundle.synthesis()
    scenarios = bundle.data("scenarios")
    inventory = synthesis.get("inventory") if synthesis is not None else None
    categories = inventory.get("categories") if isinstance(inventory, dict) else None
    dependencies = sum(
        _count(body.get("dependencies"))
        for body in (categories if isinstance(categories, dict) else {}).values()
        if isinstance(body, dict)
    )
    has_journeys = bundle.journeys() is not None
    return [
        ("Journeys", len(model.kept) if has_journeys else None),
        ("Personas", len(model.ids["persona"]) if bundle.personas() is not None else None),
        ("Clusters", len(model.ids["cluster"]) if has_journeys else None),
        ("Dependencies", dependencies if synthesis is not None else None),
        ("Scenarios", _count(scenarios.get("scenarios")) if isinstance(scenarios, dict) else None),
        ("Arazzo workflows", len(model.workflows) if "arazzo" in bundle.inputs else None),
    ]


def figures(ctx: Context) -> list[tuple[str, str]]:
    model = ctx.model
    if model.coverage is not None:
        operations = f"{len(model.coverage.covered)}/{model.coverage.total}"
    else:
        operations = "spec not supplied"
    shown = [(label, NOT_RUN if n is None else str(n)) for label, n in _counts(ctx)]
    return [*shown, ("Operations covered", operations)]


def headline_and_lede(ctx: Context) -> tuple[str, str]:
    from .render import software_name

    prose = ctx.prose
    if prose.headline is not None and prose.lede is not None:
        return prose.headline, prose.lede
    ran = [f"{n} {label.lower()}" for label, n in _counts(ctx) if n is not None]
    lede = (
        "This run produced " + ", ".join(ran) + "."
        if ran
        else "No run output was supplied, so there is nothing to summarize."
    )
    return f"Run report for {software_name(ctx.model.bundle)}", lede


def _list(items: list[str]) -> str:
    return '<ul class="tight">' + "".join(f"<li>{item}</li>" for item in items) + "</ul>"


def _without_listed(synthesis: dict) -> dict:
    """The synthesis without the records `dependencies_section` gives their own raw-data control. A list entry that is
    not an object has no row there, so it stays."""

    def trimmed(holder: object, key: str) -> object:
        if not isinstance(holder, dict) or not isinstance(holder.get(key), list):
            return holder
        rest = [item for item in holder[key] if not isinstance(item, dict)]
        return {k: rest if k == key else v for k, v in holder.items() if k != key or rest}

    out = dict(trimmed(synthesis, "components"))
    if "graph" in out:
        out["graph"] = trimmed(out["graph"], "edges")
    if isinstance(out.get("health"), list):
        out["health"] = [trimmed(entry, "conditions") for entry in out["health"]]
    inventory = out.get("inventory")
    if isinstance(inventory, dict) and isinstance(inventory.get("categories"), dict):
        categories = {name: trimmed(body, "dependencies") for name, body in inventory["categories"].items()}
        out["inventory"] = {**inventory, "categories": categories}
    return out


def _whole_document(ctx: Context, loaded) -> str:
    """The full parsed contract, closed by default. The OpenAPI spec and a `package_graph`, which is most of a large
    synthesis and which no section renders, are never embedded; nor are the records of the synthesis that the
    dependencies section shows, each with its own raw-data control."""
    if loaded.kind == "openapi":
        return "not embedded"
    data, note = loaded.data, None
    if isinstance(data, dict) and "package_graph" in data:
        data = {key: value for key, value in data.items() if key != "package_graph"}
        note = "package_graph is not embedded; query it in the run's file"
    is_synthesis = loaded.kind in ("synthesis", "synthesis-exposure") and isinstance(data, dict)
    if is_synthesis and loaded.kind == ctx.model.bundle.synthesis_kind():
        data = _without_listed(data)
        listed = "components, dependencies, graph edges and health conditions omitted; each is listed in its own row"
        note = f"{listed}; {note}" if note else listed
    return ctx.raw.control(data, loaded.name, "", note)


def _inputs_table(ctx: Context) -> str:
    rows = "".join(
        f"<tr><td><code>{e(loaded.name)}</code></td><td>{e(loaded.kind)}</td>"
        f"<td><code>{e(loaded.run_id or 'none')}</code></td>"
        f"<td>{'validated' if loaded.validated else 'not validated'}</td>"
        f"<td>{_whole_document(ctx, loaded)}</td></tr>"
        for loaded in ctx.model.bundle.inputs.values()
    )
    return (
        '<div class="scroll"><table><thead><tr><th>File</th><th>Kind</th><th>Run</th><th>Schema</th>'
        "<th>Raw data</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></div>"
    )


def _summaries_status(ctx: Context) -> str:
    prose = ctx.prose
    if prose.status == "absent":
        return "<p>Summaries were not generated; every section opens with templated text.</p>"
    if prose.status == "malformed":
        return f'<p class="trouble">Summaries were not used: {e(prose.note)}</p>'
    text = "Summaries were used."
    if prose.replaced:
        count = len(prose.replaced)
        text += f' <a href="#replaced-summaries">{count} entr{"y was" if count == 1 else "ies were"} replaced</a>.'
    return f"<p>{text}</p>"


def not_covered_section(ctx: Context) -> str:
    bundle, model = ctx.model.bundle, ctx.model
    parts = [ctx.summary("not-covered", "What this run did not cover, and what could not be shown.")]

    def block(heading: str, body: str) -> None:
        parts.append(f"<h3>{e(heading)}</h3>{body}")

    absent = bundle.absent()
    if absent:
        block("Outputs not run", _list([e(label) for label in absent]))
    if bundle.unrecognized:
        block("Unrecognized inputs", _list([f"<code>{e(path.name)}</code>" for path in bundle.unrecognized]))
    if bundle.inputs:
        block("Inputs", _inputs_table(ctx))
    if bundle.notes:
        block("Source notes", _list([e(note) for note in bundle.notes]))
    if model.coverage is not None:
        uncovered = model.coverage.uncovered
        if uncovered:
            items = _list([f"<code>{e(model.coverage.display(op))}</code>" for op in uncovered])
            if len(uncovered) > _INLINE_OPERATIONS:
                items = (
                    f"<details><summary>All {len(uncovered)} operations no workflow reaches</summary>{items}</details>"
                )
            block(
                "Operations no workflow reaches",
                f'<div id="uncovered-operations"><p>{len(uncovered)} of {model.coverage.total} operations '
                f"are reached by no workflow.</p>{items}</div>",
            )
    else:
        journeys = bundle.data("journeys") if isinstance(bundle.data("journeys"), dict) else bundle.journeys()
        text = journeys.get("surface_coverage") if isinstance(journeys, dict) else None
        if isinstance(text, str) and text.strip():
            block("Surface coverage", f"<p>{e(text)} (no OpenAPI spec was supplied to compute coverage).</p>")
    block("Summaries", _summaries_status(ctx))
    if model.diagnostics:
        block("Input diagnostics", _list([e(line) for line in model.diagnostics]))
    if ctx.failures:
        block("Sections that could not be rendered", _list([e(key) for key in ctx.failures]))
    return "".join(parts)
