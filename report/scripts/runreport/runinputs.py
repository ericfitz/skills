"""Find the report's inputs by run: the run's sealed contracts, the run's chaos plan, the journeys document and specs.

Nothing is searched for and nothing is handed in by path. A contract is read through the resolver, so a file of
another run (a copy placed under this run's name included) is refused. Each contract's schema comes from the
directory its plugin's record in the run names; a contract whose plugin left no record is rendered "not validated".
"""

from __future__ import annotations

from pathlib import Path

import yaml

import runfiles

from .inputs import (
    Bundle,
    InputSpec,
    LoadedInput,
    ReportInputError,
    _check,
    _load_one,
    _load_openapi,
    _load_schema,
    assemble,
)

CONFIG_AREA = "openapi"
CONFIG_NAME = "config.yaml"
CHAOS_KEY = "chaos-plan.json"
SUMMARIES_KEY = "summaries.json"

# Report kind of each run contract, in the order the page lists them; envelopes are every ``discovery`` file.
_CONTRACTS: tuple[tuple[str, str], ...] = (
    ("stack.json", "stack"),
    ("docs.json", "docs"),
    ("personas.json", "personas"),
    ("access-matrix.json", "access-matrix"),
    ("journeys.json", "journeys"),
    ("topology.json", "topology"),
    ("synthesis.json", "synthesis"),
    ("synthesis.exposure.json", "synthesis-exposure"),
    ("exposure.json", "exposure"),
    ("resilience.json", "resilience"),
    ("scenarios.json", "scenarios"),
)
_ENVELOPES = tuple(key for key, row in runfiles.TABLE.items() if row.schema == "discovery")
# A file whose own row names no schema is validated against its parent contract's.
_SCHEMA_FROM = {"synthesis.exposure.json": "synthesis.json"}


def _schema_for(run: runfiles.Run, key: str) -> tuple[Path | None, dict | None]:
    path = runfiles.schema_path(run, _SCHEMA_FROM.get(key, key))
    return (path, _load_schema(path)) if path is not None else (None, None)


def _load_contract(run: runfiles.Run, key: str, kind: str) -> LoadedInput:
    data = runfiles.read_json(run, key)  # refuses a file whose content run_id is not this run's
    path, schema = _schema_for(run, key)
    return LoadedInput(
        kind, key, runfiles.sealed_path(run, key), run.run_id, data, _check(kind, key, data, path, schema)
    )


def _spec(config: dict, key: str, target: Path) -> Path | None:
    """The file ``key`` of the config names, from the git top level and inside it; None when the key is absent."""
    value = config.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ReportInputError(f"{key} in {CONFIG_AREA}/{CONFIG_NAME}: expected a path relative to the repository root")
    try:
        return runfiles.project_file(target, value, label=f"{key} in {CONFIG_AREA}/{CONFIG_NAME}")
    except runfiles.RunFilesError as exc:
        raise ReportInputError(str(exc)) from exc


def _config(target: Path) -> tuple[dict, Path | None]:
    path = runfiles.local_dir(target, CONFIG_AREA) / CONFIG_NAME
    if not path.is_file():
        return {}, None
    try:
        document = yaml.safe_load(runfiles.read_regular_text(path))
    except (OSError, UnicodeDecodeError, yaml.YAMLError, ValueError, RecursionError) as exc:
        raise ReportInputError(f"{path}: cannot read the config: {exc}") from exc
    if document is None:
        return {}, path
    if not isinstance(document, dict):
        raise ReportInputError(f"{path}: the config must be a mapping with openapi_spec and arazzo_spec")
    return document, path


def load_run_bundle(run: runfiles.Run) -> Bundle:
    """Every sealed contract of ``run``, its chaos plan, the scan root's ``docs/journeys.md`` (the snapshot's for a
    ``--ref`` run) and the specs the local config names."""
    target = run.target
    inputs: dict[str, LoadedInput] = {}
    notes: list[str] = []
    for key, kind in _CONTRACTS:
        if runfiles.sealed_path(run, key).exists():
            inputs[kind] = _load_contract(run, key, kind)
    count = 0
    for key in _ENVELOPES:
        if runfiles.sealed_path(run, key).exists():
            count += 1
            inputs["discovery" if count == 1 else f"discovery-{count}"] = _load_contract(run, key, "discovery")
    plan = runfiles.project_path(target, CHAOS_KEY, run.run_id)
    if plan.exists() or plan.is_symlink():
        data = runfiles.read_project_json(target, CHAOS_KEY, run.run_id)
        path, schema = _schema_for(run, CHAOS_KEY)
        inputs["chaos-plan"] = LoadedInput(
            "chaos-plan", CHAOS_KEY, plan, run.run_id, data, _check("chaos-plan", CHAOS_KEY, data, path, schema)
        )
    doc = run.scan_root / "docs" / "journeys.md"
    if doc.exists() or doc.is_symlink():
        path, _ = _schema_for(run, "journeys.json")
        loaded = _load_one(InputSpec(doc, path))
        if isinstance(loaded, LoadedInput):
            inputs[loaded.kind] = loaded
        else:
            raise ReportInputError(f"{doc}: not a journeys document; its last fenced json block is missing or wrong")
    config, config_path = _config(target)
    openapi = _spec(config, "openapi_spec", target)
    if openapi is not None:
        if not openapi.is_file():
            raise ReportInputError(
                f"openapi_spec in {config_path}: {openapi} does not exist; fix it or run /test-api-workflows:init"
            )
        inputs["openapi"] = _load_openapi(openapi)
    arazzo = _spec(config, "arazzo_spec", target)
    if arazzo is not None:
        if arazzo.is_file():
            loaded = _load_one(InputSpec(arazzo, None, follow_links=True))
            if isinstance(loaded, LoadedInput) and loaded.kind == "arazzo":
                inputs["arazzo"] = loaded
            else:
                raise ReportInputError(f"arazzo_spec in {config_path}: {arazzo} is not an Arazzo document")
        else:
            notes.append(
                f"arazzo_spec: {arazzo.name} is named in {CONFIG_NAME} but does not exist; no Arazzo workflows"
            )
    if not inputs:
        raise ReportInputError(
            f"run {run.run_id} holds no sealed contract, chaos plan or journeys document for {target}; "
            "produce one with its skill first"
        )
    # the page lists inputs by file name, the OpenAPI spec last
    ordered = dict(sorted(inputs.items(), key=lambda item: (item[0] == "openapi", item[1].name, item[0])))
    return assemble(ordered, [], notes)
