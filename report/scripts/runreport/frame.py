"""The overview figures, headline and lede, and the "Not covered and not run" section."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .html import e

if TYPE_CHECKING:
    from .render import Context

NOT_RUN = "not run"


def _count(value: object) -> int:
    return len(value) if isinstance(value, list) else 0


def figures(ctx: Context) -> list[tuple[str, str]]:
    bundle, model = ctx.model.bundle, ctx.model
    journeys = bundle.journeys()
    synthesis = bundle.synthesis()
    scenarios = bundle.data("scenarios")
    if model.coverage is not None:
        operations = f"{len(model.coverage.covered)}/{model.coverage.total}"
    else:
        operations = "spec not supplied"
    inventory = synthesis.get("inventory") if synthesis is not None else None
    categories = inventory.get("categories") if isinstance(inventory, dict) else None
    dependencies = sum(
        _count(body.get("dependencies"))
        for body in (categories if isinstance(categories, dict) else {}).values()
        if isinstance(body, dict)
    )
    return [
        ("Journeys", str(len(model.kept)) if journeys is not None else NOT_RUN),
        ("Personas", str(len(model.ids["persona"])) if bundle.personas() is not None else NOT_RUN),
        ("Clusters", str(len(model.ids["cluster"])) if journeys is not None else NOT_RUN),
        ("Dependencies", str(dependencies) if synthesis is not None else NOT_RUN),
        (
            "Scenarios",
            str(_count(scenarios.get("scenarios"))) if isinstance(scenarios, dict) else NOT_RUN,
        ),
        ("Arazzo workflows", str(len(model.workflows)) if "arazzo" in bundle.inputs else NOT_RUN),
        ("Operations covered", operations),
    ]


def headline_and_lede(ctx: Context) -> tuple[str, str]:
    from .render import software_name

    prose = ctx.prose
    if prose.headline is not None and prose.lede is not None:
        return prose.headline, prose.lede
    shown = dict(figures(ctx))
    ran = [f"{value} {label.lower()}" for label, value in shown.items() if value[:1].isdigit() and "/" not in value]
    lede = (
        "This run produced " + ", ".join(ran) + "."
        if ran
        else "No run output was supplied, so there is nothing to summarize."
    )
    return f"Run report for {software_name(ctx.model.bundle)}", lede


def _list(items: list[str]) -> str:
    return '<ul class="tight">' + "".join(f"<li>{item}</li>" for item in items) + "</ul>"


def _whole_document(ctx: Context, loaded) -> str:
    """The full parsed contract, closed by default. The OpenAPI spec is never embedded."""
    if loaded.kind == "openapi":
        return "not embedded"
    return ctx.raw.control(loaded.data, loaded.name, "")


def _inputs_table(ctx: Context) -> str:
    rows = "".join(
        f"<tr><td><code>{e(loaded.name)}</code></td><td>{e(loaded.kind)}</td>"
        f"<td><code>{e(loaded.sha256)}</code></td>"
        f"<td>{'validated' if loaded.validated else 'not validated'}</td>"
        f"<td>{_whole_document(ctx, loaded)}</td></tr>"
        for loaded in ctx.model.bundle.inputs.values()
    )
    return (
        '<div class="scroll"><table><thead><tr><th>File</th><th>Kind</th><th>SHA-256</th><th>Schema</th>'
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
        if model.coverage.uncovered:
            block(
                "Operations no workflow reaches",
                _list([f"<code>{e(op.label)}</code>" for op in model.coverage.uncovered]),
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
