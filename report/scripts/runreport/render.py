"""Assemble the report: build the context, run each section function defensively, and lay out the page."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .findings import gaps_section
from .frame import figures, headline_and_lede, not_covered_section
from .html import RawData, e
from .inputs import Bundle
from .journeys import journeys_section
from .model import Model, anchor
from .page import render_page
from .people import personas_section
from .plans import arazzo_section, plans_section
from .summaries import Prose
from .system import dependencies_section, exposure_section, stack_section

_GENERIC_TITLES = {"readme", "read me", "overview", "documentation", "getting started"}
_SECTION_ERRORS = (KeyError, TypeError, AttributeError, IndexError, ValueError)


def _name(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _recorded_name(bundle: Bundle, key: str) -> str | None:
    names = set()
    for data in (bundle.data("stack"), bundle.data("docs"), bundle.journeys(), bundle.data("topology")):
        if not isinstance(data, dict):
            continue
        metadata = data.get("metadata")
        for container in (data, metadata) if isinstance(metadata, dict) else (data,):
            if name := _name(container.get(key)):
                names.add(name)
    return next(iter(names)) if len(names) == 1 else None


def software_name(bundle: Bundle) -> str:
    """Infer identity only from the supplied fields, without following paths or source references."""
    for key in ("software_name", "project_name"):
        if name := _recorded_name(bundle, key):
            return name
    docs = bundle.data("docs")
    corpus = docs.get("corpus") if isinstance(docs, dict) else None
    readme_names = {
        name
        for item in (corpus if isinstance(corpus, list) else [])
        if isinstance(item, dict)
        and item.get("doc_type") == "readme"
        and (name := _name(item.get("title")))
        and name.casefold() not in _GENERIC_TITLES
    }
    if len(readme_names) == 1:
        return next(iter(readme_names))
    if name := _recorded_name(bundle, "repo_name"):
        return name
    stack = bundle.data("stack")
    inventory = stack.get("inventory") if isinstance(stack, dict) else None
    if isinstance(inventory, dict) and (root := _name(inventory.get("root"))):
        basename = root.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
        if basename and basename not in {".", ".."} and not (len(basename) == 2 and basename[1] == ":"):
            return basename
    return "Unknown software"


@dataclass
class Context:
    model: Model
    prose: Prose
    raw: RawData
    failures: list[str]

    def link(self, kind: str, identifier: str, label: str | None = None) -> str:
        text = e(label if label is not None else identifier)
        if self.model.exists(kind, identifier):
            return f'<a href="#{e(anchor(kind, identifier))}">{text}</a>'
        return text

    def summary(self, key: str, templated: str) -> str:
        accepted = self.prose.sections.get(key)
        if accepted is None:
            return f'<p class="summary" data-source="template">{e(templated)}</p>'
        cites = " ".join(self.link(kind, identifier) for kind, identifier in accepted.cites)
        tail = f' <span class="cites">{cites}</span>' if cites else ""
        return f'<p class="summary" data-source="summary">{e(accepted.text)}{tail}</p>'

    def record(self, kind: str, identifier: str) -> str:
        located = self.model.pointers.get((kind, identifier))
        if located is None:
            return ""
        return self.raw.control(self.model.ids[kind][identifier], located[0], located[1])


# (key, heading, function), in page order.
SECTIONS: list[tuple[str, str, Callable[[Context], str]]] = [
    ("personas", "Personas and access", personas_section),
    ("journeys", "Journeys", journeys_section),
    ("gaps", "Gaps and disagreements", gaps_section),
    ("stack", "Stack and topology", stack_section),
    ("dependencies", "Dependencies and health", dependencies_section),
    ("exposure", "Exposure and resilience", exposure_section),
    ("plans", "Test plans", plans_section),
    ("arazzo", "Arazzo workflows", arazzo_section),
    ("not-covered", "Not covered and not run", not_covered_section),
]


def _footer(ctx: Context) -> str:
    replaced = ctx.prose.replaced
    listing = (
        '<ul id="replaced-summaries">' + "".join(f"<li>{e(line)}</li>" for line in replaced) + "</ul>"
        if replaced
        else ""
    )
    return "<p>This report embeds contract data as supplied; it is only as secret-safe as its inputs.</p>" + (
        f"<p>Summaries replaced by templated text:</p>{listing}" if replaced else ""
    )


def render_report(model: Model, prose: Prose, title: str | None = None) -> str:
    ctx = Context(model, prose, RawData(), [])
    bodies: dict[str, str] = {}
    # The not-covered section runs last so it can list the failures of the others.
    for key, _, function in sorted(SECTIONS, key=lambda item: item[0] == "not-covered"):
        try:
            bodies[key] = function(ctx)
        except _SECTION_ERRORS as exc:
            ctx.failures.append(key)
            bodies[key] = f'<p class="render-failure">This section could not be rendered: {e(type(exc).__name__)}.</p>'
    headline, lede = headline_and_lede(ctx)
    return render_page(
        title=title if title is not None else f"Run report: {software_name(model.bundle)}",
        headline=headline,
        lede=lede,
        lede_source="summary" if prose.headline is not None and prose.lede is not None else "template",
        figures=figures(ctx),
        sections=[(key, heading, bodies[key]) for key, heading, _ in SECTIONS],
        footer_html=_footer(ctx),
    )
