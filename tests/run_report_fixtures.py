"""Fixture helpers for the run-report tests: the cross-linked set, schema map and an HTML parser."""

import contextlib
import json
import shutil
import tempfile
from collections.abc import Iterable
from html.parser import HTMLParser
from pathlib import Path

import runfiles
from runfiles_fixtures import install, plant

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
    "resilience.json": _DISCOVER / "resilience.schema.json",
    "scenarios.json": _INTEGRATION / "scenario.schema.json",
    "chaos-plan.json": _INTEGRATION / "chaos-plan.schema.json",
}

OPENAPI_FILES = ("openapi.json", "openapi.yaml")
SIDE_FILES = {*OPENAPI_FILES, "summaries.json"}  # fixture files that are not run contracts
ARAZZO_FILE = "shop.arazzo.yaml"
PLUGINS = ("discover", "test-integration", "report")


def new_run(target: Path, *, records: Iterable[str] = PLUGINS) -> runfiles.Run:
    """Open a run for ``target``; ``records`` are the plugins whose record (the schema directory) the run holds."""
    run = runfiles.open_run(target, skill="report:project")
    for plugin in records:
        runfiles._record_plugin(run, REPO / plugin / "scripts" / "x.py")
    return run


def write_config(target: Path, **specs: str) -> None:
    config = target / ".local" / "openapi" / "config.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text("".join(f"{key}: {value}\n" for key, value in specs.items()), encoding="utf-8")


def copy_full(run: runfiles.Run, names: Iterable[str] | None = None, *, openapi: str | None = None) -> runfiles.Run:
    """Install the named fixture files (default: all) where the report finds them for ``run``.

    Contracts become sealed run files, stamped with the run's id; the chaos plan becomes the run's plan in
    ``.local/chaos/``; ``journeys.md`` becomes ``docs/journeys.md``; the Arazzo and OpenAPI files go to the target
    and are named in ``.local/openapi/config.yaml``. ``openapi`` picks which OpenAPI file the config names.
    """
    wanted = list(names) if names is not None else sorted(p.name for p in FULL.iterdir())
    # a file is written before anything derived from it (the resolver freezes a file once a derivative is sealed)
    order = list(runfiles.TABLE)
    wanted.sort(key=lambda name: order.index(name) if name in order else len(order))
    specs = {}
    for name in wanted:
        if name == "summaries.json":
            continue
        if name == "journeys.md":
            destination = run.target / "docs" / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(FULL / name, destination)
        elif name in OPENAPI_FILES or name == ARAZZO_FILE:
            shutil.copyfile(FULL / name, run.target / name)
            key = "arazzo_spec" if name == ARAZZO_FILE else "openapi_spec"
            if key != "openapi_spec" or name == (openapi or next(n for n in OPENAPI_FILES if n in wanted)):
                specs[key] = name
        elif name == "chaos-plan.json":
            runfiles.write_project_json(run, name, json.loads((FULL / name).read_text(encoding="utf-8")))
        else:
            install(run, name, FULL / name)
    if specs:
        write_config(run.target, **specs)
    return run


@contextlib.contextmanager
def private_root():
    """Point the platform temp dir at a throwaway directory, for module-level fixtures that run before any test."""
    previous = tempfile.tempdir
    with tempfile.TemporaryDirectory() as root:
        tempfile.tempdir = root
        try:
            yield Path(root)
        finally:
            tempfile.tempdir = previous


def load_fixtures(names: Iterable[str] | None = None, *, validate: bool = True, openapi: bool = True):
    """``load`` in a root of its own: the bundle of the fixture files (``openapi.yaml`` when ``openapi``)."""
    with private_root() as root:
        return load(root, names, validate=validate, openapi="openapi.yaml" if openapi else None)


def where(run: runfiles.Run, name: str) -> Path:
    """Where ``copy_full`` put the fixture file ``name`` for ``run``."""
    if name == "journeys.md":
        return run.target / "docs" / name
    if name in OPENAPI_FILES or name == ARAZZO_FILE:
        return run.target / name
    if name == "chaos-plan.json":
        return runfiles.project_path(run.target, name, run.run_id)
    return runfiles.sealed_path(run, name)


def put(run: runfiles.Run, name: str, text: str) -> None:
    """Overwrite the input ``name`` of ``run`` with ``text`` (a tamper: a stored one is changed in the database)."""
    row = runfiles.TABLE.get(name)
    if row is not None and runfiles.is_stored(row):
        plant(run, name, json.loads(text))
    else:
        where(run, name).write_text(text, encoding="utf-8")


def contract_names() -> list[str]:
    """The fixture files that are run contracts, the chaos plan or the journeys document."""
    return sorted(p.name for p in FULL.iterdir() if p.name not in SIDE_FILES and p.name != ARAZZO_FILE)


def load(tmp_path: Path, names: Iterable[str] | None = None, *, validate: bool = True, openapi: str | None = None):
    """The bundle the report builds from fixture files installed in a new run of ``tmp_path / "project"``."""
    from runreport.runinputs import load_run_bundle

    target = tmp_path / "project"
    target.mkdir(parents=True, exist_ok=True)
    run = new_run(target, records=PLUGINS if validate else ())
    wanted = [p.name for p in sorted(FULL.iterdir()) if p.name not in OPENAPI_FILES] if names is None else list(names)
    if openapi:
        wanted.append(openapi)
    copy_full(run, wanted, openapi=openapi)
    return load_run_bundle(run)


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
    """Render a report from fixture files installed in a new run. `openapi` is a FULL-relative file name or None."""
    from runreport.model import build_model
    from runreport.render import render_report
    from runreport.summaries import load_summaries

    model = build_model(load(tmp_path, names, openapi=openapi))
    return render_report(model, load_summaries(summaries and summaries.read_bytes(), model), title)


def render_edited(tmp_path, edit, names, *, openapi=None, summaries=None, validate=True):
    """Render fixtures after ``edit(files)`` changes the parsed JSON of the copied files in place.

    ``summaries`` is the summaries file to load, validated as the CLI does; ``openapi`` names the OpenAPI file to
    install and configure; ``validate`` holds the plugin records in the run.
    """
    from runreport.model import build_model
    from runreport.render import render_report
    from runreport.runinputs import load_run_bundle
    from runreport.summaries import load_summaries

    target = tmp_path / "project"
    target.mkdir(parents=True)
    run = copy_full(
        new_run(target, records=PLUGINS if validate else ()), [*names, *([openapi] if openapi else [])], openapi=openapi
    )
    files = {n: json.loads(where(run, n).read_text()) for n in names if n.endswith(".json")}
    edit(files)
    for name, data in files.items():
        put(run, name, json.dumps(data))
    model = build_model(load_run_bundle(run))
    return render_report(model, load_summaries(summaries and summaries.read_bytes(), model))
