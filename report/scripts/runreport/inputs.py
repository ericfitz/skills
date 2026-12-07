"""Load, recognize and validate report inputs: by path here, and by run through ``runinputs``."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

import runfiles
from runfiles import key_of

from . import contractrefs
from .schema import validate


class ReportInputError(ValueError):
    """A recognized input is unreadable, unparseable, schema-invalid or of an unsupported version."""


KINDS: tuple[str, ...] = (
    "stack",
    "docs",
    "personas",
    "access-matrix",
    "journeys",
    "journeys-doc",
    "topology",
    "synthesis",
    "synthesis-exposure",
    "exposure",
    "resilience",
    "scenarios",
    "chaos-plan",
    "arazzo",
    "openapi",
    "discovery",
)

FILE_NAMES: dict[str, str] = {
    "stack.json": "stack",
    "docs.json": "docs",
    "personas.json": "personas",
    "access-matrix.json": "access-matrix",
    "journeys.json": "journeys",
    "journeys.md": "journeys-doc",
    "topology.json": "topology",
    "synthesis.json": "synthesis",
    "synthesis.exposure.json": "synthesis-exposure",
    "exposure.json": "exposure",
    "resilience.json": "resilience",
    "scenarios.json": "scenarios",
    "chaos-plan.json": "chaos-plan",
}

# Top-level required keys of each producer schema; a name-matched document must carry all of them.
SIGNATURES: dict[str, tuple[str, ...]] = {
    "stack": ("contract_version", "primary_language", "languages", "confidence", "inventory"),
    "docs": (
        "contract_version",
        "sources_available",
        "unavailable_sources",
        "corpus",
        "requirements",
        "coverage_confidence",
    ),
    "personas": ("contract_version", "personas", "assumptions", "sources_read"),
    "access-matrix": ("contract_version", "cells", "assumptions", "sources_read"),
    "journeys": ("contract_version", "candidates", "sources_read"),
    "journeys-doc": ("contract_version", "candidates", "sources_read"),
    "topology": ("contract_version", "shape", "components", "assumptions"),
    "synthesis": ("contract_version", "target", "inventory", "graph", "health", "assumptions"),
    "synthesis-exposure": ("contract_version", "target", "inventory", "graph", "health", "assumptions"),
    "exposure": (
        "contract_version",
        "target",
        "journey_source",
        "engine",
        "journeys",
        "links",
        "assumptions",
        "statistics",
    ),
    "resilience": ("contract_version", "target", "inputs", "findings", "assumptions", "coverage"),
    "scenarios": ("contract_version", "boundary", "scenarios"),
    "chaos-plan": (
        "contract_version",
        "target",
        "ref",
        "inputs",
        "journey_ordering",
        "environment_profile",
        "run_protocol",
        "coverage",
        "journeys",
        "scenarios",
        "skipped_proposed",
        "assumptions",
    ),
    "discovery": ("contract_version", "target", "categories"),
}

SUPPORTED_VERSIONS: dict[str, tuple[str, ...]] = {
    "journeys": ("1.0.0", "1.1.0"),
    "journeys-doc": ("1.0.0", "1.1.0"),
    "synthesis": ("1.0.0", "1.1.0"),
    "synthesis-exposure": ("1.0.0", "1.1.0"),
    "scenarios": ("1.0.0", "1.1.0"),
    "discovery": ("1.0.0", "1.1.0"),
}
DEFAULT_VERSIONS = ("1.0.0",)

OUTPUTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Stack", ("stack",)),
    ("Documentation", ("docs",)),
    ("Personas", ("personas",)),
    ("Access matrix", ("access-matrix",)),
    ("Journeys", ("journeys", "journeys-doc")),
    ("Confirmed journeys doc", ("journeys-doc",)),
    ("Topology", ("topology",)),
    ("Dependency synthesis", ("synthesis", "synthesis-exposure")),
    ("Exposure", ("exposure",)),
    ("Resilience", ("resilience",)),
    ("Integration scenarios", ("scenarios",)),
    ("Chaos plan", ("chaos-plan",)),
    ("Arazzo spec", ("arazzo",)),
    ("OpenAPI spec", ("openapi",)),
)

_FENCE = re.compile(r"^\s*```\s*([A-Za-z0-9_-]*)\s*$")
_TEXT_SUFFIXES = {".json", ".md", ".yaml", ".yml"}
_YAML_SUFFIXES = {".yaml", ".yml"}
# Recognition by keys tries kinds with more required keys first; ties keep KINDS order.
_BY_KEYS = sorted(
    (k for k in KINDS if k in SIGNATURES and k not in ("journeys-doc", "synthesis-exposure")),
    key=lambda k: -len(SIGNATURES[k]),
)


@dataclass(frozen=True)
class InputSpec:
    path: Path
    schema: Path | None = None
    follow_links: bool = False  # only a spec the repository's local config names


@dataclass
class LoadedInput:
    kind: str
    name: str
    path: Path
    run_id: str | None  # the run the file belongs to; None for a file no run wrote (a spec, the journeys doc)
    data: object
    validated: bool


@dataclass
class Bundle:
    inputs: dict[str, LoadedInput]
    unrecognized: list[Path] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    diagnostics: list[str] = field(default_factory=list)

    def data(self, kind: str) -> object | None:
        loaded = self.inputs.get(kind)
        return loaded.data if loaded is not None else None

    def embedded_personas(self) -> dict | None:
        """The personas embedded in the journeys document block, else None."""
        doc = self.data("journeys-doc")
        if isinstance(doc, dict) and isinstance(doc.get("personas"), dict):
            return doc["personas"]
        return None

    def journeys(self) -> dict | None:
        """The confirmed journeys.md block when supplied, else journeys.json."""
        for kind in ("journeys-doc", "journeys"):
            data = self.data(kind)
            if isinstance(data, dict):
                return data
        return None

    def trimmed(self) -> list[dict]:
        """Trimmed candidates: from journeys.json when supplied, else from the journeys.md block."""
        source = self.data("journeys")
        if not isinstance(source, dict):
            source = self.data("journeys-doc")
        candidates = source.get("candidates") if isinstance(source, dict) else None
        if not isinstance(candidates, list):
            return []
        return [c for c in candidates if contractrefs.is_trimmed(c)]

    def personas(self) -> dict | None:
        """Personas embedded in the used journeys.md block, else personas.json."""
        embedded = self.embedded_personas()
        if embedded is not None:
            return embedded
        data = self.data("personas")
        return data if isinstance(data, dict) else None

    def synthesis_kind(self) -> str:
        """The input key synthesis() reads from; the caller has checked that one is a mapping."""
        return next(k for k in ("synthesis-exposure", "synthesis") if isinstance(self.data(k), dict))

    def synthesis(self) -> dict | None:
        for kind in ("synthesis-exposure", "synthesis"):
            data = self.data(kind)
            if isinstance(data, dict):
                return data
        return None

    def absent(self) -> list[str]:
        missing = []
        for label, kinds in OUTPUTS:
            present = self.personas() is not None if label == "Personas" else any(kind in self.inputs for kind in kinds)
            if not present:
                missing.append(label)
        return missing


def _reject_constant(value: str) -> None:
    raise ValueError(f"nonstandard numeric constant {value!r}")


def _read(path: Path, *, follow_links: bool = False) -> tuple[Path, str]:
    """The path and text of a regular file. A link is refused unless ``follow_links``: only a spec path that the
    repository's OpenAPI config names (kept inside the repository) is the user's to link."""
    try:
        target = path.resolve() if follow_links else path.absolute()
        return target, runfiles.read_regular_text(target)  # one descriptor: checked as a regular file, then read
    except runfiles.NotRegularFile:
        if path.is_symlink():
            raise ReportInputError(
                f"{path} is a symbolic link; the run reads only regular files: point it at the file itself"
            ) from None
        raise ReportInputError(f"{path}: not a regular file") from None
    except UnicodeDecodeError as exc:
        raise ReportInputError(f"{path}: invalid UTF-8: {exc}") from exc
    except (OSError, RuntimeError, ValueError) as exc:
        raise ReportInputError(f"{path}: cannot read input: {exc}") from exc


def _parse_json(text: str, label: str) -> object:
    try:
        return json.loads(text, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        raise ReportInputError(f"{label}: invalid JSON: {exc}") from exc


def _parse_yaml(text: str, label: str) -> object:
    try:
        return yaml.safe_load(text)
    except (yaml.YAMLError, ValueError, RecursionError) as exc:
        raise ReportInputError(f"{label}: invalid YAML: {exc}") from exc


def _last_json_block(text: str, label: str) -> object:
    """Parse the last fenced json block. An unterminated or empty last block is an error, never skipped."""
    blocks: list[tuple[list[str], bool]] = []
    current: list[str] | None = None
    is_json = False
    for line in text.splitlines():
        m = _FENCE.match(line)
        if current is None:
            if m and m.group(1):
                current, is_json = [], m.group(1) == "json"
        elif m and not m.group(1):
            if is_json:
                blocks.append((current, True))
            current = None
        else:
            current.append(line)
    if current is not None and is_json:
        blocks.append((current, False))
    if not blocks:
        raise ReportInputError(f"{label}: no fenced json block found; the confirmed journey set must end with one")
    lines, closed = blocks[-1]
    if not closed:
        raise ReportInputError(
            f"{label}: the last json block is unterminated (no closing fence); file may be truncated"
        )
    body = "\n".join(lines)
    if not body.strip():
        raise ReportInputError(f"{label}: the last json block is empty")
    return _parse_json(body, f"{label}: the last json block")


def _load_schema(path: Path) -> dict:
    _, text = _read(path)
    schema = _parse_json(text, str(path))
    if not isinstance(schema, dict):
        raise ReportInputError(f"{path}: a schema must be a JSON object")
    return schema


def _check(kind: str, name: str, data: object, schema_path: Path | None, schema_doc: dict | None) -> bool:
    """Validate data against its handed-in schema (or its required keys) and version. True when a schema passed."""
    if not isinstance(data, dict):
        errors = [f"$: expected type object, got {type(data).__name__}"]
    else:
        errors = [f"$: missing required property {key!r}" for key in SIGNATURES[kind] if key not in data]
    if schema_path is not None and schema_doc is not None and not errors:
        try:
            errors = validate(data, schema_doc, "$", base_dir=schema_path.resolve().parent)
        except ReportInputError:
            raise
        except (ValueError, OSError) as exc:
            raise ReportInputError(f"{schema_path}: {exc}") from exc
    if errors:
        extra = f" (and {len(errors) - 1} more)" if len(errors) > 1 else ""
        raise ReportInputError(f"{name}:{errors[0]}{extra}")
    supported = SUPPORTED_VERSIONS.get(kind, DEFAULT_VERSIONS)
    version = data["contract_version"] if isinstance(data, dict) else None
    if version not in supported:
        raise ReportInputError(
            f"{name}:$.contract_version: unsupported version {version!r}; "
            f"expected one of {', '.join(repr(v) for v in supported)}"
        )
    return schema_doc is not None


def _run_id_of(name: str, data: object) -> str | None:
    """The run a file says it belongs to: its content ``run_id``, else the id in its name, else None."""
    if isinstance(data, dict) and isinstance(data.get("run_id"), str):
        return data["run_id"]
    return key_of(name)[1]


def _is_arazzo(data: object) -> bool:
    return isinstance(data, dict) and "arazzo" in data and "workflows" in data


def _by_keys(data: object) -> str | None:
    if not isinstance(data, dict):
        return None
    return next((k for k in _BY_KEYS if all(key in data for key in SIGNATURES[k])), None)


def _load_one(spec: InputSpec) -> LoadedInput | Path:
    """Return the loaded input, or the path when it is not recognized."""
    path = spec.path
    name = path.name
    suffix = path.suffix.lower()
    schema_doc = _load_schema(spec.schema) if spec.schema is not None else None
    if suffix not in _TEXT_SUFFIXES:
        try:
            with path.open("rb"):
                pass
        except (OSError, RuntimeError) as exc:
            raise ReportInputError(f"{path}: cannot read input: {exc}") from exc
        return path
    resolved, text = _read(path, follow_links=spec.follow_links)
    if suffix == ".md":
        if key_of(name)[0] == "journeys.md":
            data = _last_json_block(text, name)
        else:
            try:
                data = _last_json_block(text, name)
            except ReportInputError:
                return path
            if not isinstance(data, dict) or not all(key in data for key in SIGNATURES["journeys-doc"]):
                return path
        return LoadedInput(
            "journeys-doc",
            name,
            resolved,
            _run_id_of(name, data),
            data,
            _check("journeys-doc", name, data, spec.schema, schema_doc),
        )
    if suffix in _YAML_SUFFIXES:
        data = _parse_yaml(text, name)
        named = name in ("arazzo.yaml", "arazzo.yml") or name.endswith((".arazzo.yaml", ".arazzo.yml"))
        if named and not isinstance(data, dict):
            raise ReportInputError(f"{name}:$: expected type object, got {type(data).__name__}")
        if named or _is_arazzo(data):
            return LoadedInput("arazzo", name, resolved, None, data, False)
        return path
    data = _parse_json(text, name)
    kind = FILE_NAMES.get(key_of(name)[0])
    if kind is None:
        kind = _by_keys(data)
    if kind is None:
        return path
    return LoadedInput(
        kind, name, resolved, _run_id_of(name, data), data, _check(kind, name, data, spec.schema, schema_doc)
    )


def _load_openapi(path: Path) -> LoadedInput:
    resolved, text = _read(path, follow_links=True)
    name = path.name
    data = _parse_yaml(text, name) if path.suffix.lower() in _YAML_SUFFIXES else _parse_json(text, name)
    if not isinstance(data, dict):
        raise ReportInputError(f"{name}:$: expected type object, got {type(data).__name__}")
    return LoadedInput("openapi", name, resolved, None, data, False)


def load_bundle(specs: list[InputSpec], openapi: Path | None = None) -> Bundle:
    inputs: dict[str, LoadedInput] = {}
    origin: dict[str, Path] = {}
    unrecognized: list[Path] = []
    unapplied: list[str] = []
    discovery_count = 0
    for spec in specs:
        result = _load_one(spec)
        if isinstance(result, Path):
            unrecognized.append(result)
            if spec.schema is not None:
                unapplied.append(
                    f"{spec.path.name}: schema {spec.schema.name} was not applied; the input was not recognized"
                )
            continue
        if result.kind == "arazzo" and spec.schema is not None:
            unapplied.append(
                f"{spec.path.name}: schema {spec.schema.name} was not applied; "
                "Arazzo is read structurally, without a schema"
            )
        key = result.kind
        if key == "discovery":
            discovery_count += 1
            key = "discovery" if discovery_count == 1 else f"discovery-{discovery_count}"
        elif key in inputs:
            raise ReportInputError(f"duplicate {key} input: {origin[key]} and {spec.path}")
        inputs[key] = result
        origin[key] = spec.path
    if openapi is not None:
        inputs["openapi"] = _load_openapi(openapi)
    return assemble(inputs, unrecognized, unapplied)


def assemble(inputs: dict[str, LoadedInput], unrecognized: list[Path], notes: list[str]) -> Bundle:
    """The bundle of loaded inputs, with the notes and id-reference diagnostics every source of inputs shares."""
    bundle = Bundle(inputs, unrecognized)
    _add_notes(bundle)
    bundle.notes.extend(notes)
    bundle.diagnostics = _diagnostics(bundle)
    return bundle


def _add_notes(bundle: Bundle) -> None:
    doc = bundle.inputs.get("journeys-doc")
    plain = bundle.inputs.get("journeys")
    if doc is not None and plain is not None:
        bundle.notes.append(f"journeys: using {doc.name} (confirmed); {plain.name} supplies trimmed candidates only")
    if doc is not None and bundle.embedded_personas() is not None and "personas" in bundle.inputs:
        bundle.notes.append(f"personas: using the personas embedded in {doc.name} (confirmed)")
    if "synthesis-exposure" in bundle.inputs and "synthesis" in bundle.inputs and bundle.synthesis() is not None:
        bundle.notes.append(f"synthesis: using {bundle.inputs[bundle.synthesis_kind()].name}")


def _identifier_diagnostics(records: object, filename: str, group: str, label: str) -> tuple[set[str], list[str]]:
    seen: dict[str, int] = {}
    diagnostics: list[str] = []
    if not isinstance(records, list):
        return set(), diagnostics
    for index, record in enumerate(records):
        identifier = record.get("id") if isinstance(record, dict) else None
        if not isinstance(identifier, str):
            continue
        if identifier in seen:
            diagnostics.append(
                f"{filename}:$.{group}[{index}].id: duplicate {label} identifier {identifier!r} "
                f"(first at $.{group}[{seen[identifier]}].id)"
            )
        else:
            seen[identifier] = index
    return set(seen), diagnostics


def _docs_diagnostics(loaded: LoadedInput) -> list[str]:
    docs = loaded.data
    if not isinstance(docs, dict):
        return []
    name = loaded.name
    corpus_ids, diagnostics = _identifier_diagnostics(docs.get("corpus"), name, "corpus", "corpus")
    diagnostics.extend(_identifier_diagnostics(docs.get("requirements"), name, "requirements", "requirement")[1])
    for group in ("requirements", "journey_evidence", "glossary"):
        records = docs.get(group, [])
        for index, record in enumerate(records if isinstance(records, list) else []):
            refs = record.get("source_refs", []) if isinstance(record, dict) else []
            for ref_index, ref in enumerate(refs if isinstance(refs, list) else []):
                corpus_id = ref.get("corpus_id") if isinstance(ref, dict) else None
                if isinstance(corpus_id, str) and corpus_id not in corpus_ids:
                    diagnostics.append(
                        f"{name}:$.{group}[{index}].source_refs[{ref_index}].corpus_id: "
                        f"unresolved corpus identifier {corpus_id!r}"
                    )
    return diagnostics


def _diagnostics(bundle: Bundle) -> list[str]:
    """Id-reference problems, each prefixed with its file name. A check runs only when its contracts are present."""
    diagnostics: list[str] = []
    if "docs" in bundle.inputs:
        diagnostics.extend(_docs_diagnostics(bundle.inputs["docs"]))
    journeys = bundle.journeys()
    journeys_input = bundle.inputs.get("journeys-doc") or bundle.inputs.get("journeys")
    personas = bundle.personas()
    embedded = bundle.embedded_personas() is not None
    if journeys is not None and journeys_input is not None:
        jname = journeys_input.name
        candidates = journeys.get("candidates")
        ids = (
            {c["id"] for c in candidates if isinstance(c, dict) and isinstance(c.get("id"), str)}
            if isinstance(candidates, list)
            else set()
        )
        for index, candidate in enumerate(candidates if isinstance(candidates, list) else []):
            deps = candidate.get("depends_on", []) if isinstance(candidate, dict) else []
            for ref_index, dependency in enumerate(deps if isinstance(deps, list) else []):
                if not isinstance(dependency, str) or dependency not in ids:
                    diagnostics.append(
                        f"{jname}:$.candidates[{index}].depends_on[{ref_index}]: "
                        f"unresolved journey identifier {dependency!r}"
                    )
        # An embedded personas block is checked by journey_errors itself.
        diagnostics.extend(
            f"{jname}:{e}" for e in contractrefs.journey_errors(journeys, None if embedded else personas)
        )
    personas_input = bundle.inputs.get("personas")
    if personas_input is not None:
        diagnostics.extend(f"{personas_input.name}:{e}" for e in contractrefs.persona_errors(personas_input.data))
    matrix_input = bundle.inputs.get("access-matrix")
    if matrix_input is not None and journeys is not None:
        diagnostics.extend(
            f"{matrix_input.name}:{e}" for e in contractrefs.matrix_errors(matrix_input.data, personas, journeys)
        )
        if personas is None:
            diagnostics.append(f"{matrix_input.name}: persona ids not checked; personas.json not supplied")
    return diagnostics
