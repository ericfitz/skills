"""Pure, self-contained HTML presentation of approved saved profile artifacts."""

import json
import math
from collections.abc import Callable

from contractrefs import is_trimmed as _is_trimmed

from .html import MISSING as _MISSING
from .html import details as _details
from .html import e as _e
from .html import label as _label
from .html import plain as _plain
from .html import value as _value
from .inputs import Artifact, ProfileBundle
from .page import render_page

_SECTIONS = (
    ("overview", "Overview"),
    ("stack", "Stack and build"),
    ("docs", "Documentation and requirements"),
    ("personas", "Personas"),
    ("journeys", "Candidate journeys"),
    ("access-matrix", "Access matrix"),
    ("deployment", "Deployment"),
    ("gaps", "Gaps and assumptions"),
    ("evidence", "Evidence and supplied artifacts"),
)


def _name(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _recorded_name(bundle: ProfileBundle, key: str) -> str | None:
    names = set()
    for contract in ("stack", "docs", "journeys", "topology"):
        data = bundle.contracts[contract].data
        metadata = data.get("metadata")
        containers = (data, metadata) if isinstance(metadata, dict) else (data,)
        for container in containers:
            if name := _name(container.get(key)):
                names.add(name)
    return next(iter(names)) if len(names) == 1 else None


def _software_name(bundle: ProfileBundle) -> str:
    """Infer identity only from saved fields, without following paths or source references."""
    for key in ("software_name", "project_name"):
        if name := _recorded_name(bundle, key):
            return name
    generic_titles = {"readme", "read me", "overview", "documentation", "getting started"}
    readme_names = {
        name
        for item in bundle.contracts["docs"].data["corpus"]
        if item["doc_type"] == "readme" and (name := _name(item["title"])) and name.casefold() not in generic_titles
    }
    if len(readme_names) == 1:
        return next(iter(readme_names))
    if name := _recorded_name(bundle, "repo_name"):
        return name
    inventory = bundle.contracts["stack"].data["inventory"]
    if root := _name(inventory.get("root")):
        # Normalize saved path syntax as text, independent of the rendering host OS.
        basename = root.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
        if basename and basename not in {".", ".."} and not (len(basename) == 2 and basename[1] == ":"):
            return basename
    return "Unknown software"


def _pointer(*parts: object) -> str:
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in parts)


class _Report:
    def __init__(self, bundle: ProfileBundle):
        self.bundle = bundle
        self.panels: list[str] = []
        self.serial = 0
        self.artifact_ids = {key: f"artifact-{i}" for i, key in enumerate(bundle.contracts)}
        self.corpus = bundle.contracts["docs"].data["corpus"]

    def provenance(self, contract: str, pointer: str, value: object) -> str:
        """Provide unique evidence independently of user-controlled record identifiers."""
        self.serial += 1
        identifier = f"evidence-{self.serial}"
        artifact = self.bundle.contracts[contract]
        artifact_id = self.artifact_ids[contract]
        body = (
            f'<p>Input artifact: <a href="#{artifact_id}">{_e(artifact.name)}</a></p>'
            f"<p>JSON pointer: <code>{_e(pointer or '(root)')}</code></p>"
            f'<p>SHA-256: <code class="hash">{_e(artifact.sha256)}</code></p>'
            + self.source_refs(value, contract, pointer)
            + _details("Exact recorded value", f"<pre>{_e(json.dumps(value, ensure_ascii=False, indent=2))}</pre>")
        )
        self.panels.append(_details(f"{_e(artifact.name)} · {_e(pointer or '(root)')}", body, identifier))
        return f'<a class="evidence-link" href="#{identifier}">Evidence</a>'

    def source_refs(self, value: object, contract: str, pointer: str) -> str:
        # Only schema-declared reference fields carry attribution semantics. Unknown fields stay raw data.
        group = pointer.split("/")[1] if pointer else ""
        refs = []
        corpus_refs = contract == "docs" and group in {"requirements", "journey_evidence", "glossary"}
        file_refs = (
            (contract == "journeys" and group in {"candidates", "clusters"})
            or (contract == "topology" and group in {"components", "real_dependencies", "standup_notes"})
            or (contract == "personas" and group == "personas")
            or (contract == "access-matrix" and group == "cells")
        )
        locator_refs = contract == "docs" and group in {
            "corpus",
            "sources_available",
            "unavailable_sources",
            "deferred",
        }
        if isinstance(value, dict):
            for ref in value.get("source_refs", []) if corpus_refs else []:
                matches = [item for item in self.corpus if item["id"] == ref["corpus_id"]]
                exact = _value(ref)
                if matches:
                    resolutions = "".join(
                        "<li>"
                        + _e(item["locator"])
                        + " · "
                        + _e(item["title"])
                        + " · authority: "
                        + _e(item["authority"])
                        + " · read: "
                        + _e(item["read"])
                        + "</li>"
                        for item in matches
                    )
                    exact += "<p>Corpus resolution" + (" (ambiguous duplicate identifier)" if len(matches) > 1 else "")
                    exact += f":</p><ul>{resolutions}</ul>"
                else:
                    exact += "<p>Unresolved corpus identifier.</p>"
                refs.append(exact)
            for ref in value.get("evidence", []) if file_refs else []:
                refs.append(_e(ref))
            for ref in value.get("doc_evidence", []) if contract == "access-matrix" and group == "cells" else []:
                refs.append(_e(ref))
            if locator_refs and "locator" in value:
                refs.append(_e(value["locator"]))
        if contract == "journeys" and group == "sources_read" and isinstance(value, str):
            refs.append(_e(value))
        source = (
            "<ul>" + "".join(f"<li>{ref}</li>" for ref in refs) + "</ul>"
            if refs
            else ("<p>Original-source attribution not supplied for this record.</p>")
        )
        return "<h3>Original source references</h3>" + source + '<p class="muted">source excerpt not supplied</p>'

    def fact(self, contract: str, key: str, label: str | None = None) -> str:
        data = self.bundle.contracts[contract].data
        value = data.get(key, _MISSING)
        provenance = (
            self.provenance(contract, _pointer(key), value)
            if value is not _MISSING
            else (self.provenance(contract, "", data))
        )
        return f"<dt>{_e(label or _label(key))}</dt><dd>{_value(value)} {provenance}</dd>"

    def records(
        self,
        contract: str,
        key: str,
        heading: str,
        columns: tuple[str, ...],
        fields: tuple[str, ...] = (),
        collapsed: bool = False,
        indices: list[int] | None = None,
        derived: dict[str, Callable[[dict], str]] | None = None,
        row_attrs: Callable[[object], str] | None = None,
    ) -> str:
        """Render a record table. `indices` selects records by original index; `derived` adds computed text
        columns; `row_attrs` returns trusted extra attributes for a row."""
        data = self.bundle.contracts[contract].data
        values = data.get(key, _MISSING)
        if indices is not None and isinstance(values, list):
            if not indices:
                return f"<h3>{_e(heading)}</h3><p>none recorded</p>"
            entries = [(index, values[index]) for index in indices]
        elif isinstance(values, list):
            entries = list(enumerate(values))
        else:
            entries = []
        if values is _MISSING or not values:
            return (
                f"<h3>{_e(heading)}</h3><p>{_value(values)} "
                + (
                    self.provenance(contract, _pointer(key), values)
                    if values is not _MISSING
                    else self.provenance(contract, "", data)
                )
                + "</p>"
            )
        rows = []
        derived = derived or {}
        for index, item in entries:
            pointer = _pointer(key, index)
            evidence = self.provenance(contract, pointer, item)
            if isinstance(item, dict):
                cells = "".join(f"<td>{_e(_plain(item.get(column, _MISSING)))}</td>" for column in columns)
                cells += "".join(f"<td>{_e(compute(item))}</td>" for compute in derived.values())
                keys = list(dict.fromkeys((*fields, *item)))
                detail = (
                    "<dl>"
                    + "".join(
                        f"<dt>{_e(_label(field))}</dt><dd>{_value(item.get(field, _MISSING))}</dd>" for field in keys
                    )
                    + "</dl>"
                )
                if contract == "docs" and key == "requirements":
                    detail += f"<p>Requirement confidence: {_e(item['confidence'])}</p>"
                cells += f"<td>{_details('Record details', detail)}{evidence}</td>"
            else:
                cells = f"<td>{_value(item)}</td><td>{evidence}</td>"
            extra = row_attrs(item) if row_attrs else ""
            rows.append(f'<tr data-record="{_e(contract + pointer)}"{extra}>{cells}</tr>')
        headers = "".join(f'<th scope="col">{_e(_label(column))}</th>' for column in (*columns, *derived))
        if not isinstance(entries[0][1], dict):
            headers = '<th scope="col">Recorded value</th>'
        headers += '<th scope="col">Details &amp; evidence</th>'

        def table(contents):
            return (
                f'<div class="table-wrap"><table><caption>{_e(heading)}</caption>'
                f"<thead><tr>{headers}</tr></thead><tbody>{''.join(contents)}</tbody></table></div>"
            )

        if collapsed:
            return _details(f"{_e(heading)} ({len(rows)})", table(rows))
        visible = table(rows[:6])
        if len(rows) > 6:
            visible += _details(f"All remaining {len(rows) - 6} records", table(rows[6:]))
        return visible

    def journey_count(self) -> str:
        candidates = self.bundle.contracts["journeys"].data["candidates"]
        trimmed = sum(1 for node in candidates if _is_trimmed(node))
        kept = len(candidates) - trimmed
        return f"{kept} (+{trimmed} trimmed)" if trimmed else str(kept)

    def overview(self) -> str:
        stack = self.bundle.contracts["stack"].data
        docs = self.bundle.contracts["docs"].data
        journeys = self.bundle.contracts["journeys"].data
        topology = self.bundle.contracts["topology"].data
        metrics = [
            (
                "Primary language",
                _plain(stack["primary_language"]),
                "stack",
                "/primary_language",
                stack["primary_language"],
            ),
            ("Declared deployment", topology["shape"], "topology", "/shape", topology["shape"]),
            ("Documents / requirements", f"{len(docs['corpus'])} / {len(docs['requirements'])}", "docs", "", docs),
            ("Candidate journeys", self.journey_count(), "journeys", "/candidates", journeys["candidates"]),
        ]
        cards = "".join(
            f'<div class="metric"><span class="label">{_e(label)}</span><strong>{_e(value)}</strong>'
            f"{self.provenance(contract, pointer, raw)}</div>"
            for label, value, contract, pointer, raw in metrics
        )
        confidence = (
            f'<div class="confidence"><span class="badge">Stack confidence: {_e(stack["confidence"])}</span>'
            f'<span class="badge">Docs coverage confidence: {_e(docs["coverage_confidence"])}</span></div>'
            '<p class="muted">Stack/docs scale: high / partial / low. '
            "Requirement scale: high / medium / low. These scales are distinct.</p>"
        )
        notices = []
        unknowns = stack.get("unknowns", _MISSING)
        if unknowns is _MISSING:
            notices.append("Stack unknowns: not supplied " + self.provenance("stack", "", stack))
        else:
            for index, unknown in enumerate(unknowns):
                notices.append(_e(unknown) + " " + self.provenance("stack", _pointer("unknowns", index), unknown))
        for key, label in [
            ("unavailable_sources", "unavailable sources"),
            ("deferred", "deferred documents"),
            ("open_questions", "open questions"),
        ]:
            values = docs.get(key, _MISSING)
            if values is _MISSING:
                notices.append(f"{_e(label.capitalize())}: not supplied " + self.provenance("docs", "", docs))
            elif values:
                notices.append(f"{len(values)} {_e(label)} " + self.provenance("docs", _pointer(key), values))
        if topology["assumptions"]:
            notices.append(
                f"{len(topology['assumptions'])} unconfirmed deployment assumptions "
                + self.provenance("topology", "/assumptions", topology["assumptions"])
            )
        notices += [_e(item) for item in self.bundle.diagnostics]
        if notices:
            first = "".join(f"<li>{item}</li>" for item in notices[:5])
            remainder = f"<p>{len(notices) - 5} more recorded gaps below.</p>" if len(notices) > 5 else ""
            gaps = '<div class="notice"><h3>Evidence gaps</h3><ul>' + first + "</ul>" + remainder
            gaps += '<a href="#gaps">Inspect all gaps and assumptions</a></div>'
        else:
            gaps = (
                '<p class="muted">No gaps recorded in the supplied gap fields; '
                "this is not a completeness guarantee.</p>"
            )
        return '<div class="metrics">' + cards + "</div>" + confidence + gaps

    def stack(self) -> str:
        data = self.bundle.contracts["stack"].data
        rows = []
        for index, language in enumerate(data["languages"]):
            share = language["share"]
            # Visual length is bounded by the meter; the unmodified recorded value stays explicit.
            bounded = max(0.0, min(1.0, share)) if math.isfinite(share) else 0
            percent = format(share * 100, ".12g")
            rows.append(
                f'<tr data-record="stack/languages/{index}"><td class="language-name">{_e(language["name"])}</td>'
                f"<td>{_e(language['files'])}</td><td>{_e(percent)}% (share {_e(share)})"
                f'<meter min="0" max="1" value="{_e(bounded)}" aria-label="{_e(language["name"])} share">'
                f"{_e(percent)}%</meter></td><td>"
                f"{self.provenance('stack', _pointer('languages', index), language)}</td></tr>"
            )
        languages = (
            '<div class="table-wrap"><table><caption>Recorded language mix</caption><thead><tr>'
            '<th scope="col">Language</th><th scope="col">Files</th><th scope="col">Share</th>'
            '<th scope="col">Evidence</th></tr></thead><tbody>' + "".join(rows) + "</tbody></table></div>"
            if rows
            else "<p>Languages: none recorded " + self.provenance("stack", "/languages", []) + "</p>"
        )
        return (
            '<p class="section-intro">Recorded build tooling and language inventory. Proportions are not renormalized; '
            "the meter uses a 0-100% scale and clips values outside that scale.</p>"
            + languages
            + "<dl>"
            + "".join(
                self.fact("stack", key)
                for key in ("primary_language", "package_managers", "runtimes", "build_commands", "monorepo")
            )
            + "</dl>"
            + _details(
                "Full inventory",
                _value(data.get("inventory", _MISSING))
                + " "
                + self.provenance("stack", "/inventory", data["inventory"])
                if "inventory" in data
                else "<p>not supplied</p>" + self.provenance("stack", "", data),
            )
        )

    def docs(self) -> str:
        return (
            '<p class="section-intro">Requirements are documentary obligations, not passing tests. '
            "Authority and read depth describe the supplied corpus, not independent validation.</p>"
            + self.records(
                "docs",
                "requirements",
                "Documentary requirements",
                ("id", "statement", "modality", "confidence"),
                (
                    "id",
                    "statement",
                    "modality",
                    "actors",
                    "acceptance_criteria",
                    "preconditions_stated",
                    "source_refs",
                    "staleness",
                    "confidence",
                ),
            )
            + self.records(
                "docs",
                "corpus",
                "Document corpus",
                ("id", "title", "authority", "read"),
                ("last_modified",),
                collapsed=True,
            )
            + self.records(
                "docs",
                "journey_evidence",
                "Documentary journey evidence",
                ("narrative", "actor"),
                ("narrative", "actor", "entry_point_hint", "source_refs"),
                collapsed=True,
            )
            + self.records(
                "docs", "glossary", "Domain glossary", ("term", "definition"), ("source_refs",), collapsed=True
            )
            + self.records("docs", "domain_invariants", "Domain invariants", (), collapsed=True)
            + self.records(
                "docs", "sources_available", "Available source channels", ("kind", "locator"), collapsed=True
            )
        )

    def persona_name(self, item: dict) -> str:
        """The persona's name when personas.json resolves the id, else the id, else the actor."""
        persona_id = item.get("persona_id")
        if isinstance(persona_id, str):
            return self.persona_names().get(persona_id, persona_id)
        return _plain(item.get("actor", _MISSING))

    def persona_names(self) -> dict[str, str]:
        if "personas" not in self.bundle.contracts:
            return {}
        names = {}
        for persona in self.bundle.contracts["personas"].data["personas"]:
            names.setdefault(persona["id"], persona["name"])
        return names

    def journey_groups(self) -> list[tuple[dict | None, list[int]]]:
        """Kept journeys grouped by cluster: (cluster or None for flat/unclustered, original indices)."""
        data = self.bundle.contracts["journeys"].data
        nodes = data["candidates"]
        kept = [index for index, node in enumerate(nodes) if not _is_trimmed(node)]
        if "clusters" not in data:
            return [(None, kept)]
        first_index: dict[str, int] = {}
        for index in kept:
            first_index.setdefault(nodes[index]["id"], index)
        groups: list[tuple[dict | None, list[int]]] = []
        placed: set[int] = set()
        for cluster in data["clusters"]:
            # A journey listed in several clusters (reported as a diagnostic) renders only in the first.
            members = [first_index[jid] for jid in dict.fromkeys(cluster["journey_ids"]) if jid in first_index]
            members = [index for index in members if index not in placed]
            placed.update(members)
            groups.append((cluster, members))
        loose = [index for index in kept if index not in placed]
        if loose:
            groups.append((None, loose))
        return groups

    def journey_table(self, heading: str, indices: list[int]) -> str:
        return self.records(
            "journeys",
            "candidates",
            heading,
            ("rank", "name", "business_criticality", "entry_point"),
            (
                "id",
                "name",
                "actor",
                "persona_id",
                "narrative",
                "entry_point",
                "evidence",
                "business_criticality",
                "rank",
                "rationale",
                "depends_on",
            ),
            indices=indices,
            derived={"persona": self.persona_name},
            row_attrs=lambda item: ' data-status="kept"',
        )

    def journeys(self) -> str:
        data = self.bundle.contracts["journeys"].data
        nodes = data["candidates"]
        kept_nodes = [node for node in nodes if not _is_trimmed(node)]
        intro = '<p class="section-intro">These are unconfirmed candidates. Rank and business criticality are recorded '
        intro += "judgments. Arrows run from a candidate to the candidate it depends on.</p>"
        graph = self.journey_graph(kept_nodes)
        rows = []
        kept_ids = {node["id"] for node in kept_nodes}
        all_ids = {node["id"] for node in nodes}
        for index, node in enumerate(nodes):
            if _is_trimmed(node):
                continue
            for edge_index, dependency in enumerate(node.get("depends_on", [])):
                if dependency in kept_ids:
                    resolved = "declared"
                elif dependency in all_ids:
                    resolved = "depends on a trimmed journey"
                else:
                    resolved = "unresolved dependency identifier"
                evidence = self.provenance(
                    "journeys", _pointer("candidates", index, "depends_on", edge_index), dependency
                )
                rows.append(
                    f'<tr data-edge="declared"><td>{_e(node["id"])}</td><td>{_e(dependency)}</td>'
                    f"<td>{resolved}</td><td>{evidence}</td></tr>"
                )
        edges = (
            '<div class="table-wrap"><table><caption>Complete declared dependency edges · candidate depends on target'
            '</caption><thead><tr><th scope="col">Candidate</th><th scope="col">Depends on</th>'
            '<th scope="col">Reference status</th><th scope="col">Evidence</th></tr></thead><tbody>'
            + "".join(rows)
            + "</tbody></table></div>"
            if rows
            else "<p>No dependency edges recorded.</p>"
        )
        listing = ""
        for cluster_index, (cluster, indices) in enumerate(self.journey_groups()):
            if cluster is None and "clusters" not in data:
                listing += self.journey_table("Candidate journeys", indices)
            elif cluster is None:
                listing += (
                    '<div class="cluster" data-unclustered="true"><h3>Unclustered</h3>'
                    "<p>Kept journeys that no cluster lists.</p>"
                    + self.journey_table("Unclustered journeys", indices)
                    + "</div>"
                )
            else:
                evidence = self.provenance("journeys", _pointer("clusters", cluster_index), cluster)
                listing += (
                    f'<div class="cluster" data-cluster="{_e(cluster["id"])}"><h3>{_e(cluster["name"])}</h3>'
                    f"<p>{_e(cluster['description'])}</p><p>Rationale: {_e(cluster['rationale'])} {evidence}</p>"
                    + self.journey_table(f"{cluster['name']} journeys", indices)
                    + "</div>"
                )
        trimmed = [index for index, node in enumerate(nodes) if _is_trimmed(node)]
        if trimmed:
            listing += self.records(
                "journeys",
                "candidates",
                "Trimmed journeys",
                ("name", "status", "trim_reason"),
                (
                    "id",
                    "name",
                    "actor",
                    "persona_id",
                    "narrative",
                    "entry_point",
                    "evidence",
                    "business_criticality",
                    "rank",
                    "rationale",
                    "depends_on",
                    "status",
                    "trim_reason",
                ),
                collapsed=True,
                indices=trimmed,
                derived={"persona": self.persona_name},
                row_attrs=lambda item: ' data-status="trimmed"',
            )
        return (
            intro
            + "<dl>"
            + self.fact("journeys", "surface_coverage")
            + "</dl>"
            + graph
            + listing
            + _details("All declared dependency edges", edges)
            + self.records("journeys", "sources_read", "Sources read", (), collapsed=True)
        )

    def personas(self) -> str:
        if "personas" not in self.bundle.contracts:
            return (
                '<p class="section-intro">Personas were not supplied: personas.json was not present, '
                "so no persona analysis is shown and journey actors appear as recorded.</p>"
            )
        people = self.bundle.contracts["personas"].data["personas"]
        sections = []
        for kind, heading in (("human", "Human personas"), ("automation", "Automation personas")):
            indices = [index for index, person in enumerate(people) if person["kind"] == kind]
            sections.append(
                self.records(
                    "personas",
                    "personas",
                    heading,
                    ("id", "name", "description"),
                    ("id", "name", "kind", "description", "use_cases", "roles", "authentication", "evidence"),
                    indices=indices,
                    derived={"use cases": lambda item: str(len(item["use_cases"]))},
                )
            )
        return (
            '<p class="section-intro">Personas are recorded actors, each with the use cases and evidence that '
            "support it. An unconfirmed persona is listed under gaps and assumptions.</p>"
            + "".join(sections)
            + self.records("personas", "sources_read", "Sources read", (), collapsed=True)
        )

    def access_cell(self, persona_id: str, journey_id: str, found: tuple[int, dict] | None) -> str:
        attrs = f' data-persona="{_e(persona_id)}" data-journey="{_e(journey_id)}"'
        if found is None:
            return f'<td class="access-unknown" data-access="unknown"{attrs}>unknown (no cell recorded)</td>'
        index, cell = found
        access = cell["access"] if cell.get("access") in ("allowed", "denied", "conditional", "unknown") else None
        if access is None:
            access = "unknown"
            text = f"unknown (unrecognized value recorded: {_e(_plain(cell.get('access', _MISSING)))})"
        elif access == "conditional":
            text = f"conditional: {_e(_plain(cell.get('condition', _MISSING), 400))}"
        else:
            text = access
        if cell.get("basis") == "docs":
            text += " (documented only)"
        conflict = cell.get("doc_code_conflict")
        if isinstance(conflict, dict) and access == "unknown":
            text += " (inconsistent conflict record; see Gaps)"
        elif isinstance(conflict, dict):
            text += (
                f" (docs and code disagree: docs say {_e(_plain(conflict.get('docs_say', _MISSING)))}, "
                f"code says {_e(_plain(conflict.get('code_says', _MISSING)))})"
            )
        evidence = self.provenance("access-matrix", _pointer("cells", index), cell)
        return f'<td class="access-{access}" data-access="{access}"{attrs}>{text} {evidence}</td>'

    def access_matrix(self) -> str:
        if "access-matrix" not in self.bundle.contracts:
            return (
                '<p class="section-intro">The access matrix was not supplied: access-matrix.json was not '
                "present, so no per-persona access verdicts are shown.</p>"
            )
        cells = self.bundle.contracts["access-matrix"].data["cells"]
        nodes = self.bundle.contracts["journeys"].data["candidates"]
        lookup: dict[tuple[str, str], tuple[int, dict]] = {}
        for index, cell in enumerate(cells):
            lookup.setdefault((cell["persona_id"], cell["journey_id"]), (index, cell))
        if "personas" in self.bundle.contracts:
            persona_ids = list(
                dict.fromkeys(person["id"] for person in self.bundle.contracts["personas"].data["personas"])
            )
        else:
            persona_ids = list(dict.fromkeys(cell["persona_id"] for cell in cells))
        names = self.persona_names()
        tables = []
        for cluster, indices in self.journey_groups():
            if not indices:
                continue
            title = "Unclustered" if cluster is None and "clusters" in self.bundle.contracts["journeys"].data else None
            if cluster is not None:
                title = cluster["name"]
            caption = f"Access by persona and journey · {title}" if title else "Access by persona and journey"
            head = "".join(
                f'<th scope="col">{_e(nodes[i]["id"])} · {_e(_plain(nodes[i]["name"], 60))}</th>' for i in indices
            )
            body = []
            for persona_id in persona_ids:
                row = "".join(
                    self.access_cell(persona_id, nodes[i]["id"], lookup.get((persona_id, nodes[i]["id"])))
                    for i in indices
                )
                body.append(f'<tr><th scope="row">{_e(names.get(persona_id, persona_id))}</th>{row}</tr>')
            tables.append(
                f'<div class="table-wrap"><table class="access-matrix"><caption>{_e(caption)}</caption>'
                f'<thead><tr><th scope="col">Persona</th>{head}</tr></thead>'
                f"<tbody>{''.join(body)}</tbody></table></div>"
            )
        if "personas" in self.bundle.contracts:
            strays = sorted(
                {(cell["persona_id"], cell["journey_id"]) for cell in cells if cell["persona_id"] not in names}
            )
            if strays:
                listed = ", ".join(f"{_e(persona)} / {_e(journey)}" for persona, journey in strays)
                tables.append(
                    '<p class="muted" data-note="unlisted-persona">Cells not shown because personas.json does not '
                    f"list their persona: {listed}.</p>"
                )
        return (
            '<p class="section-intro">Each cell is a recorded verdict, not a tested one. '
            "Unknown means no evidence settles the pair; it is never read as allowed.</p>"
            + ("".join(tables) or "<p>No kept journeys to cross with personas.</p>")
            + self.records("access-matrix", "sources_read", "Sources read", (), collapsed=True)
        )

    def journey_graph(self, nodes: list[dict]) -> str:
        if not nodes:
            return "<p>No candidate nodes recorded.</p>"
        if len(nodes) > 24:
            return '<p class="muted">Diagram omitted above 24 nodes; complete candidate and edge tables are below.</p>'
        if len({node["id"] for node in nodes}) != len(nodes):
            return (
                '<p class="muted">Diagram omitted for duplicate identifiers; '
                "complete records and edges remain below.</p>"
            )
        columns = min(4, len(nodes))
        width = columns * 210
        height = math.ceil(len(nodes) / columns) * 116 + 30
        positions = {node["id"]: (25 + (i % columns) * 210, 30 + (i // columns) * 116) for i, node in enumerate(nodes)}
        paths = []
        for node in nodes:
            x, y = positions[node["id"]]
            for dependency in node.get("depends_on", []):
                if dependency not in positions:
                    continue
                tx, ty = positions[dependency]
                # Curves above boxes keep direction visible, including cycles and self-dependencies.
                start_x, end_x = x + 86, tx + 86
                bend = min(y, ty) - 27
                path = f"M {start_x} {y} C {start_x} {bend}, {end_x} {bend}, {end_x} {ty}"
                paths.append(
                    f'<path class="edge" data-dependency="declared" d="{path}" marker-end="url(#journey-arrow)"/>'
                )
        boxes = []
        for index, node in enumerate(nodes):
            x, y = positions[node["id"]]
            label = _plain(node["name"], 24)
            boxes.append(
                f"<g><title>{_e(node['id'])}: {_e(node['name'])}</title>"
                f'<rect class="node" x="{x}" y="{y}" width="172" height="64" rx="7"/>'
                f'<text x="{x + 10}" y="{y + 23}">#{index + 1} · {_e(_plain(node["id"], 18))}</text>'
                f'<text x="{x + 10}" y="{y + 44}">{_e(label)}</text></g>'
            )
        return (
            '<figure class="graph"><svg xmlns="http://www.w3.org/2000/svg" role="img" '
            f'aria-labelledby="journey-graph-title journey-graph-desc" viewBox="0 0 {width} {height}">'
            '<title id="journey-graph-title">Declared journey dependencies</title>'
            '<desc id="journey-graph-desc">Each arrow means candidate depends on target. '
            "All edges, including unresolved references, are in the complete table below.</desc>"
            '<defs><marker id="journey-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" '
            'markerHeight="6" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#6b808a"/>'
            "</marker></defs>" + "".join(paths) + "".join(boxes) + "</svg>"
            "<figcaption>Only explicit depends_on edges are drawn. Cycles are retained. "
            "Unresolved targets remain in the complete edge table.</figcaption></figure>"
        )

    def deployment(self) -> str:
        data = self.bundle.contracts["topology"].data
        groups = []
        for key, heading, descriptor in [
            ("components", "Components", "role"),
            ("real_dependencies", "Infrastructure dependencies", "kind"),
            ("external_third_parties", "Third parties", "used_for"),
        ]:
            values = data.get(key, _MISSING)
            items = (
                "".join(
                    "<li>"
                    + _e(item["name"])
                    + " · "
                    + _e(item[descriptor])
                    + " "
                    + self.provenance("topology", _pointer(key, index), item)
                    + "</li>"
                    for index, item in enumerate(values)
                )
                or "<li>none recorded</li>"
                if values is not _MISSING
                else "<li>not supplied</li>"
            )
            groups.append(f'<div class="deployment-group"><h3>{heading}</h3><ul>{items}</ul></div>')
        sequence = data.get("startup_sequence", _MISSING)
        if isinstance(sequence, list) and sequence:
            startup = (
                '<ol class="startup">'
                + "".join(
                    '<li data-record="startup">'
                    + _e(item)
                    + " "
                    + self.provenance("topology", _pointer("startup_sequence", index), item)
                    + "</li>"
                    for index, item in enumerate(sequence)
                )
                + "</ol>"
            )
        else:
            startup = "<dl>" + self.fact("topology", "startup_sequence") + "</dl>"
        return (
            '<p class="section-intro">Declared configuration, not live runtime state. Groups indicate membership; '
            "the artifact declares no topology edges. Declared external reachability is not a successful probe.</p>"
            '<div class="deployment-groups">' + "".join(groups) + "</div>"
            "<dl>"
            + "".join(self.fact("topology", key) for key in ("shape", "config_mechanism", "ports_and_endpoints"))
            + "</dl><h3>Declared startup order</h3>"
            + startup
            + self.records("topology", "components", "Component details", ("name", "role"), collapsed=True)
            + self.records(
                "topology",
                "real_dependencies",
                "Infrastructure details",
                ("name", "kind", "how_started"),
                ("config_source",),
                collapsed=True,
            )
            + self.records(
                "topology", "external_third_parties", "Third-party details", ("name", "used_for"), collapsed=True
            )
            + self.records(
                "topology",
                "standup_notes",
                "Standup notes",
                ("component", "standup_difficulty", "externally_reachable"),
                ("component", "standup_difficulty", "config_needed", "externally_reachable", "evidence"),
            )
        )

    def gaps(self) -> str:
        diagnostics = "".join(f"<li>{_e(item)}</li>" for item in self.bundle.diagnostics)
        return (
            '<p class="section-intro">Recorded limits and unresolved references remain open. '
            "Absence of a recorded gap does not establish completeness or runtime correctness.</p>"
            "<h3>Reference diagnostics</h3>"
            + (f"<ul>{diagnostics}</ul>" if diagnostics else "<p>none recorded</p>")
            + self.records("stack", "unknowns", "Stack unknowns", ())
            + self.records(
                "docs", "unavailable_sources", "Unavailable sources", ("locator", "reason", "suggested_remedy")
            )
            + self.records("docs", "deferred", "Deferred documents", ("locator", "rank", "why_deferred"))
            + self.records("docs", "open_questions", "Open questions", ())
            + self.records("topology", "assumptions", "Unconfirmed assumptions", ("claim", "why_unconfirmed"))
            + "<h3>Optional contracts not supplied</h3>"
            + (
                "<ul>" + "".join(f"<li>{_e(name)}</li>" for name in self.bundle.absent) + "</ul>"
                if self.bundle.absent
                else "<p>none recorded</p>"
            )
            + (
                self.records(
                    "personas", "assumptions", "Persona assumptions", ("claim", "why_unconfirmed", "persona_ids")
                )
                if "personas" in self.bundle.contracts
                else ""
            )
            + (
                self.records(
                    "access-matrix",
                    "assumptions",
                    "Access matrix assumptions",
                    ("claim", "why_unconfirmed", "persona_id", "journey_id"),
                )
                if "access-matrix" in self.bundle.contracts
                else ""
            )
        )

    @staticmethod
    def artifact(artifact: Artifact, identifier: str, supporting: bool = False) -> str:
        label = "Supporting material" if supporting else "Saved contract"
        body = f"<p>{label} · {_e(artifact.media_type)}</p>"
        body += f'<p>SHA-256: <code class="hash">{_e(artifact.sha256)}</code></p>'
        body += '<p class="muted">Exact supplied UTF-8 text, including unknown fields. '
        body += "Source locators are inert text; no sources were retrieved.</p>"
        body += f"<pre><code>{_e(artifact.text)}</code></pre>"
        return _details(_e(artifact.name), body, identifier)

    def evidence(self) -> str:
        return (
            '<p class="section-intro">Artifact provenance identifies where an assertion was recorded. '
            "Original source references are preserved separately. Original text is absent unless explicitly supplied "
            "as supporting material; source excerpt not supplied. Support contains recorded assertions and is not "
            "independently verified by this renderer. No runtime-proof status is conferred.</p>"
            "<h3>Saved input artifacts</h3>"
            + "".join(
                self.artifact(artifact, self.artifact_ids[key]) for key, artifact in self.bundle.contracts.items()
            )
            + "<h3>Optional supporting material</h3>"
            + (
                "".join(
                    self.artifact(artifact, f"support-{index}", True)
                    for index, artifact in enumerate(self.bundle.support)
                )
                or "<p>not supplied</p>"
            )
            + '<h3>Record evidence</h3><p class="muted">Follow an Evidence link to its artifact, SHA-256, JSON pointer '
            "and original source references. Expand the matching panel manually if JavaScript is disabled.</p>"
            + "".join(self.panels)
        )


def render_report(bundle: ProfileBundle, title: str | None = None) -> str:
    """Render a validated bundle deterministically, without I/O or interpreting its content."""
    report = _Report(bundle)
    bodies = [
        report.overview(),
        report.stack(),
        report.docs(),
        report.personas(),
        report.journeys(),
        report.access_matrix(),
        report.deployment(),
        report.gaps(),
        report.evidence(),
    ]
    heading = title if title is not None else f"Automated Profile of {_software_name(bundle)}"
    return render_page(
        title=heading,
        eyebrow="Saved artifact profile",
        intro=[
            "A readable map of the recorded stack, documentary obligations, "
            "candidate journeys and declared deployment.",
            "Evidence stays in this file. Discovery and runtime verification were not performed by this renderer.",
        ],
        sections=[(key, name, body) for (key, name), body in zip(_SECTIONS, bodies, strict=True)],
        footer="Offline, self-contained report · Supplied evidence only · Expand details for complete recorded values "
        "and source attribution.",
    )
