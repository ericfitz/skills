"""Fixture helpers for the run-report tests: the cross-linked set, schema map and an HTML parser."""

import shutil
from collections.abc import Iterable
from html.parser import HTMLParser
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FULL = REPO / "tests" / "fixtures" / "run_report" / "full"
SUMMARIES = REPO / "tests" / "fixtures" / "run_report" / "summaries"

_DISCOVER = REPO / "discover" / "references" / "contracts"
_INTEGRATION = REPO / "test-integration" / "references" / "contracts"

SCHEMAS: dict[str, Path] = {
    "stack.json": _DISCOVER / "stack.schema.json",
    "docs.json": _DISCOVER / "docs.schema.json",
    "personas.json": _DISCOVER / "personas.schema.json",
    "journeys.json": _DISCOVER / "journeys.schema.json",
    "journeys.md": _DISCOVER / "journeys.schema.json",
    "access-matrix.json": _DISCOVER / "access-matrix.schema.json",
    "topology.json": _DISCOVER / "topology.schema.json",
    "synthesis.json": _DISCOVER / "synthesis.schema.json",
    "synthesis.exposure.json": _DISCOVER / "synthesis.schema.json",
    "exposure.json": _DISCOVER / "exposure.schema.json",
    "resilience.json": _DISCOVER / "resilience.schema.json",
    "scenarios.json": _INTEGRATION / "scenario.schema.json",
    "chaos-plan.json": _INTEGRATION / "chaos-plan.schema.json",
}

_OPENAPI = {"openapi.json", "openapi.yaml"}
SIDE_FILES = _OPENAPI | {"summaries.json"}  # fixture files that are not report inputs


def copy_full(dest: Path, names: Iterable[str] | None = None) -> Path:
    """Copy the named fixture files (default: all) into dest and return dest."""
    dest.mkdir(parents=True, exist_ok=True)
    for name in names if names is not None else sorted(p.name for p in FULL.iterdir()):
        shutil.copyfile(FULL / name, dest / name)
    return dest


def pairs(directory: Path, names: Iterable[str] | None = None) -> list[tuple[Path, Path | None]]:
    """(file, producer schema or None) for each non-OpenAPI, non-summaries file present."""
    wanted = set(names) if names is not None else None
    result = []
    for path in sorted(directory.iterdir()):
        if path.name in SIDE_FILES or not path.is_file():
            continue
        if wanted is not None and path.name not in wanted:
            continue
        result.append((path, SCHEMAS.get(path.name)))
    return result


class Element:
    def __init__(self, tag="", attrs=()):
        self.tag = tag
        self.attrs = dict(attrs)
        self.children = []

    @property
    def text(self):
        return "".join(item.text if isinstance(item, Element) else item for item in self.children)

    @property
    def classes(self) -> set[str]:
        return set((self.attrs.get("class") or "").split())

    def all(self, tag=None):
        result = []
        for child in self.children:
            if isinstance(child, Element):
                if tag is None or child.tag == tag:
                    result.append(child)
                result.extend(child.all(tag))
        return result


class Document(HTMLParser):
    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.root = Element()
        self.stack = [self.root]
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        element = Element(tag, attrs)
        self.stack[-1].children.append(element)
        if tag not in {"meta", "link", "br", "hr", "input", "img", "wbr"}:
            self.stack.append(element)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(Element(tag, attrs))

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                self.stack = self.stack[:index]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)

    def section(self, title):
        return next(section for section in self.root.all("section") if any(h.text == title for h in section.all("h2")))

    def by_id(self, identifier) -> Element | None:
        return next((e for e in self.root.all() if e.attrs.get("id") == identifier), None)

    def ids(self) -> list[str]:
        return [e.attrs["id"] for e in self.root.all() if "id" in e.attrs]


def render(
    tmp_path: Path,
    names: Iterable[str] | None = None,
    summaries: Path | None = None,
    openapi: str | None = "openapi.json",
    title: str | None = None,
) -> str:
    """Render a report from fixture files copied into tmp_path. `openapi` is a FULL-relative file name or None."""
    from runreport.inputs import InputSpec, load_bundle
    from runreport.model import build_model
    from runreport.render import render_report
    from runreport.summaries import load_summaries

    wanted = list(names) if names is not None else None
    copy_full(tmp_path, wanted if wanted is None else [n for n in wanted if (FULL / n).is_file()])
    if openapi is not None:
        shutil.copyfile(FULL / openapi, tmp_path / openapi)
    bundle = load_bundle(
        [InputSpec(path, schema) for path, schema in pairs(tmp_path, wanted)],
        tmp_path / openapi if openapi is not None else None,
    )
    model = build_model(bundle)
    return render_report(model, load_summaries(summaries, model), title)
