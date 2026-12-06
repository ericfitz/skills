"""Render a journey exposure contract as one offline HTML page.

Every contract string passes through `reportlib.html.e` (or a helper built on
it) before it reaches the page, so contract text is never markup. Section keys
are positional (`journey-1`), never contract text, so no contract string lands
in an attribute.
"""

from pathlib import PurePosixPath

from .assets import STYLE
from .html import details as _details
from .html import e
from .page import render_page

EXPOSURE_STYLE = r"""
.status{display:inline-block;padding:.12rem .6rem;border-radius:20px;font-size:.8rem;font-weight:650;
border:1px solid currentColor;background:var(--paper)}
.status-reachable{color:#a12a2a}.status-not_reached{color:#8a5a00}.status-unresolved{color:#5b4b8a}
.evidence-item{border-top:1px solid var(--line);padding:.5rem 0}.evidence-item:first-child{border-top:0}
.evidence-item pre{margin:.3rem 0}
"""

_SOURCES = {
    "confirmed": "Journeys were confirmed by a person (docs/journeys.md).",
    "candidate": "Journeys are unconfirmed candidates from discover:journeys; treat every link as provisional.",
}
_STATUS = {
    "reachable": "Reachable",
    "not_reached": "Not reached (no path found)",
    "unresolved": "Unresolved (possibly exposed)",
}
_STATUS_ORDER = {"reachable": 0, "not_reached": 1, "unresolved": 2}
_REVIEW = {
    "none": "Not reviewed",
    "corroborated": "Corroborated: reviewer found no route",
    "uncorroborated": "Uncorroborated: reviewer found or suspects a route",
}
_OUTCOME = {"path": "path found", "no_path": "no path found", "unresolved": "unresolved"}
_NO_REASON = "no reason recorded"
_CRITICALITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count} {singular if count == 1 else (plural or singular + 's')}"


def _choice(table: dict, value: object, field: str) -> str:
    if not isinstance(value, str) or value not in table:
        raise ValueError(f"unrecognized {field} {value!r}; expected one of {', '.join(table)}")
    return value  # type: ignore[return-value]


def _badge(status: str) -> str:
    return f'<span class="status status-{e(status)}">{e(_STATUS[status])}</span>'


def _unresolved_text(link: dict) -> str:
    unresolved = link.get("unresolved")
    if not unresolved:
        return _NO_REASON
    return f"{unresolved['end']}: {unresolved['reason']}"


def _banner(data: dict, links: list[dict]) -> str:
    unresolved = [link for link in links if link["status"] == "unresolved"]
    not_reached = sum(link["status"] == "not_reached" for link in links)
    items = [
        _SOURCES[data["journey_source"]],
        "Not reached means no path found in the static call graph. It is not proof that a journey is free of the "
        "dependency: dynamic dispatch, reflection, queues and code in unscanned languages are not edges.",
        "Unresolved means an end could not be found in the code graph. Treat it as possibly exposed.",
        "Only run-lifecycle services and packages with a loading site are analyzed. A dependency with no link here "
        "was not in the analyzed universe; absence of a link is not evidence of non-exposure.",
        f"{_plural(not_reached, 'not_reached link')} are possibly exposed as well."
        if not_reached != 1
        else "1 not_reached link is possibly exposed as well.",
    ]
    if unresolved:
        items.append(f"{_plural(len(unresolved), 'unresolved link')}, all possibly exposed:")
    body = "".join(f"<li>{e(item)}</li>" for item in items)
    if unresolved:
        listed = "".join(
            f"<li>{e(link['journey_id'])} to {e(link['dependency_id'])} ({e(_unresolved_text(link))})</li>"
            for link in unresolved
        )
        body += f"<li><ul>{listed}</ul></li>"
    return f'<div class="notice"><h3>How far to trust this report</h3><ul>{body}</ul></div>'


def _card(label: str, value: object) -> str:
    return f'<div class="metric"><span class="label">{e(label)}</span><strong>{e(value)}</strong></div>'


def _summary(data: dict, links: list[dict]) -> str:
    stats = data["statistics"]
    cards = "".join(
        _card(label, value)
        for label, value in (
            ("Total links", stats["links"]["total"]),
            ("Reachable links", stats["links"]["reachable"]),
            ("Not reached links", stats["links"]["not_reached"]),
            ("Unresolved links", stats["links"]["unresolved"]),
            ("Journeys resolved", stats["journeys"]["resolved"]),
            ("Journeys unresolved", stats["journeys"]["unresolved"]),
        )
    )
    sites = stats["sites"]
    lines = [
        f"{_plural(stats['journeys']['total'], 'journey')} considered.",
        f"{_plural(sites['total'], 'dependency call site')}: {sites['resolved']} resolved, "
        f"{sites['unresolved']} unresolved, {sites['skipped_non_code']} skipped as non-code.",
    ]
    listed = "<ul>" + "".join(f"<li>{e(line)}</li>" for line in lines) + "</ul>"
    return f'<div class="metrics">{cards}</div>{listed}{_banner(data, links)}'


def _evidence(link: dict) -> str:
    parts = []
    for item in link["evidence"]:
        outcome = _choice(_OUTCOME, item["outcome"], "outcome")
        node = item["node_id"]
        block = (
            f"<p><strong>Site:</strong> <code>{e(item['site'])}</code> · node "
            f"{f'<code>{e(node)}</code>' if node is not None else 'none'} · {e(_OUTCOME[outcome])}</p>"
        )
        path = item.get("path")
        if path:
            confidence = path["confidence"]
            block += (
                f"<p>Path: {e(_plural(path['hops'], 'hop'))}, confidence "
                f"{e(confidence) if confidence is not None else 'not given'}</p><pre>{e(path['text'])}</pre>"
            )
        if item.get("structural_hint") is not None:
            block += f"<p>Structural hint (raw graph, never a status):</p><pre>{e(item['structural_hint'])}</pre>"
        parts.append(f'<div class="evidence-item">{block}</div>')
    body = "".join(parts) or '<p class="muted">No call sites recorded for this link.</p>'
    if link.get("unresolved"):
        body += f"<p><strong>Unresolved end:</strong> {e(_unresolved_text(link))}</p>"
    if link.get("review_note") is not None:
        body += f"<p><strong>Review note:</strong> {e(link['review_note'])}</p>"
    return _details(e(f"Evidence: {_plural(len(link['evidence']), 'site')} checked"), body)


def _link_table(links: list[dict]) -> str:
    if not links:
        return '<p class="muted">No links recorded for this journey.</p>'
    rows = "".join(
        f"<tr><td>{e(link['dependency_id'])}</td><td>{_badge(link['status'])}</td>"
        f"<td>{e(_REVIEW[link['review']])}</td><td>{_evidence(link)}</td></tr>"
        for link in sorted(links, key=lambda x: (_STATUS_ORDER[x["status"]], x["dependency_id"]))
    )
    return (
        '<div class="table-wrap"><table><caption>Links</caption><thead><tr><th>Dependency</th><th>Status</th>'
        f"<th>Review</th><th>Evidence</th></tr></thead><tbody>{rows}</tbody></table></div>"
    )


def _journey(journey: dict, links: list[dict]) -> str:
    node = journey["resolved_node"]
    if node:
        resolved = (
            f"<p>Entry point resolved to <code>{e(node['label'])}</code> at <code>{e(node['location'])}</code> "
            f"(node <code>{e(node['id'])}</code>, matched by {e(node['resolved_by'])}).</p>"
        )
    else:
        reason = journey.get("unresolved_reason") or _NO_REASON
        resolved = f"<p>Entry point did not resolve: {e(reason)}</p>"
    return f"<p>Entry point: <code>{e(journey['entry_point'])}</code></p>{resolved}{_link_table(links)}"


def _unresolved_journeys(journeys: list[dict]) -> str:
    unresolved = [j for j in journeys if not j["resolved_node"]]
    if not unresolved:
        return '<p class="muted">Every journey entry point resolved.</p>'
    items = "".join(
        f"<li><strong>{e(j['id'])}</strong> {e(j['name'])}: {e(j.get('unresolved_reason') or _NO_REASON)}</li>"
        for j in unresolved
    )
    return (
        '<p class="section-intro">Links for these journeys are unresolved, which means possibly exposed.</p>'
        f"<ul>{items}</ul>"
    )


def _assumptions(data: dict) -> str:
    if not data["assumptions"]:
        return '<p class="muted">No assumptions recorded.</p>'
    items = "".join(
        f"<li><strong>{e(a['claim'])}</strong><br>Unconfirmed because: {e(a['why_unconfirmed'])}</li>"
        for a in data["assumptions"]
    )
    return f"<ul>{items}</ul>"


def render_exposure(contract: dict, title: str | None = None) -> str:
    data = contract
    _choice(_SOURCES, data["journey_source"], "journey_source")
    links = data["links"]
    for link in links:
        _choice(_STATUS, link["status"], "status")
        _choice(_REVIEW, link["review"], "review")
    journeys = sorted(
        data["journeys"],
        key=lambda j: (
            _CRITICALITY_ORDER[_choice(_CRITICALITY_ORDER, j["business_criticality"], "business_criticality")],
            j["id"],
        ),
    )
    known = {j["id"] for j in journeys}
    target = PurePosixPath(str(data["target"]).replace("\\", "/")).name or str(data["target"])
    sections = [("summary", "Summary", _summary(data, links))]
    for index, journey in enumerate(journeys, start=1):
        own = [link for link in links if link["journey_id"] == journey["id"]]
        heading = f"{journey['id']} · {journey['name']} ({journey['business_criticality']})"
        sections.append((f"journey-{index}", heading, _journey(journey, own)))
    orphans = [link for link in links if link["journey_id"] not in known]
    if orphans:
        grouped = "".join(
            f"<h3>{e(jid)}</h3>{_link_table([x for x in orphans if x['journey_id'] == jid])}"
            for jid in sorted({x["journey_id"] for x in orphans})
        )
        intro = '<p class="section-intro">These links name a journey the contract does not list.</p>'
        sections.append(("other-links", "Links for unlisted journeys", intro + grouped))
    sections.append(("unresolved-journeys", "Unresolved journeys", _unresolved_journeys(journeys)))
    sections.append(("assumptions", "Assumptions", _assumptions(data)))
    ref = data.get("ref")
    analyzed = f"ref {ref['name']} ({ref['commit']})" if ref else "the working tree"
    return render_page(
        title=title or f"Journey exposure: {target}",
        eyebrow="discover:exposure",
        intro=[
            _SOURCES[data["journey_source"]],
            f"Target {data['target']}, analyzed from {analyzed}.",
            *([f"Run {data['run_id']}."] if data.get("run_id") else []),
            f"Engine {data['engine']['tool']} {data['engine']['version']}, following relations "
            f"{', '.join(data['engine']['relations']) or 'none'}.",
            f"Contract version {data['contract_version']}.",
        ],
        sections=sections,
        footer=f"Generated offline from an exposure contract (version {data['contract_version']}).",
        style=STYLE + EXPOSURE_STYLE,
    )
