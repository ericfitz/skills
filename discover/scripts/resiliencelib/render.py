"""Render a resilience contract as one offline HTML page.

Every contract string passes through `reportlib.html.e` (or a helper built on
it) before it reaches the page, so contract text is never markup.
"""

from collections import defaultdict
from pathlib import PurePosixPath

from reportlib.assets import STYLE
from reportlib.html import details as _details
from reportlib.html import e
from reportlib.inputs import Artifact
from reportlib.page import render_page

from depscanlib.alarms import HEALTH_CHECK_FORMATS

RESILIENCE_STYLE = r"""
.status{display:inline-block;padding:.12rem .6rem;border-radius:20px;font-size:.8rem;font-weight:650;
border:1px solid currentColor;background:var(--paper)}
.status-covered{color:#1d6b3a}.status-partial{color:#8a5a00}.status-gap{color:#a12a2a}
.status-not_assessable{color:#4b5a66}.status-proposed{color:#5b4b8a}
.finding{border-top:1px solid var(--line);padding:.6rem 0}.finding h4{margin:.2rem 0;font-size:.98rem}
.finding p{margin:.3rem 0}.remediation-item{border-left:3px solid var(--line);padding:.2rem .9rem;margin:.7rem 0}
"""

_STATUSES = (("covered", "Covered"), ("partial", "Partial"), ("gap", "Gap"), ("not_assessable", "Not assessable"))
_STATUS_LABEL = dict(_STATUSES)


CHECKED_LINE = "Checked against the worklist and the scan index (the resilience_check.py rules): passed."
UNCHECKED_LINE = (
    "Validated against the schema only, not against the worklist. Run resilience_check.py before relying on it."
)


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count} {singular if count == 1 else (plural or singular + 's')}"


def _badge(status: str) -> str:
    label = _STATUS_LABEL.get(status, status)
    return f'<span class="status status-{e(status)}">{e(label)}</span>'


def _proposed_note(count: int) -> str:
    return f" (plus {count} in proposed modes)" if count else ""


def _banner(data: dict) -> str:
    findings = data["findings"]
    scored = [f for f in findings if not f["proposed"]]
    coverage = data["coverage"]
    items = []
    scan = data["inputs"]["scan"]
    if scan["confidence"] != "high":
        skipped = ", ".join(f"{s['language']} ({_plural(s['count'], 'file')})" for s in coverage["skipped"])
        items.append(
            f"Scan confidence is {scan['confidence']}; languages skipped: {skipped or 'none recorded'}. "
            "Call sites in a skipped language were not seen."
        )
    for name, state in coverage["categories"].items():
        if state["status"] in ("failed", "not-run"):
            items.append(
                f"{name}: {state['status']}. No findings exist for this category; "
                "that is not a finding that nothing needs fixing."
            )
    formats = coverage["alarm_formats"]
    alarm_formats = [f for f in formats if f not in HEALTH_CHECK_FORMATS]
    check_formats = [f for f in formats if f in HEALTH_CHECK_FORMATS]
    if alarm_formats:
        items.append(f"Alarm formats scanned: {', '.join(alarm_formats)}. An alarm in any other format was not seen.")
    else:
        items.append("The scan recorded no alarm format it understands. No alarm definition was seen.")
    if check_formats:
        items.append(f"Health-check formats scanned: {', '.join(check_formats)}. Any other health check was not seen.")
    unassessable = sum(f["status"] == "not_assessable" for f in scored)
    if unassessable:
        items.append(
            f"{_plural(unassessable, 'finding')} not assessable: the evidence needed to decide was out of reach. "
            "These are not gaps and not clean."
        )
    proposed = [f for f in findings if f["proposed"]]
    low = sum(f["confidence"] == "low" for f in scored)
    low_proposed = sum(f["confidence"] == "low" for f in proposed)
    if low or low_proposed:
        items.append(
            f"{_plural(low, 'finding')} with low confidence{_proposed_note(low_proposed)}; "
            "read the cited evidence before acting."
        )
    swept = sum(any(h["source"] == "llm" for h in f["handling"]) for f in scored)
    swept_proposed = sum(any(h["source"] == "llm" for h in f["handling"]) for f in proposed)
    if swept or swept_proposed:
        items.append(
            f"{_plural(swept, 'finding')}{_proposed_note(swept_proposed)} cite handling read by the analysis (llm) "
            "that no scan pattern matched."
        )
    for entry in coverage["sweep"]["swept"]:
        if not entry["files"]:
            items.append(
                f"Sweep for {entry['dependency_id']} swept zero files, so handling may be missed "
                "and a gap there is low confidence."
            )
        if entry["truncated"]:
            items.append(
                f"Sweep truncated for {entry['dependency_id']}: the run limit of "
                f"{coverage['sweep']['total_limit']} files cut it short, so handling may be missed."
            )
    body = "".join(f"<li>{e(item)}</li>" for item in items)
    return f'<div class="notice"><h3>Coverage limits</h3><ul>{body}</ul></div>'


def _summary(data: dict) -> str:
    scored = [f for f in data["findings"] if not f["proposed"]]
    proposed = len(data["findings"]) - len(scored)
    counts = {status: sum(f["status"] == status for f in scored) for status, _ in _STATUSES}
    cards = "".join(
        f'<div class="metric"><span class="label">{e(label)}</span><strong>{counts[status]}</strong></div>'
        for status, label in _STATUSES
    )
    excluded = data["coverage"]["excluded"]
    lines = [
        f"{_plural(excluded['package'], 'package')} excluded (packages get no findings)",
        f"{_plural(excluded['build'], 'build-lifecycle dependency', 'build-lifecycle dependencies')} excluded",
        f"{excluded['not_applicable']} not applicable (fixed platform facts)",
        f"{_plural(proposed, 'proposed finding')} not counted above (see Proposed modes)",
    ]
    excluded_html = "<ul>" + "".join(f"<li>{e(line)}</li>" for line in lines) + "</ul>"
    return f'<div class="metrics">{cards}</div>{excluded_html}{_banner(data)}'


def _finding(f: dict) -> str:
    handling = "".join(
        _details(
            f'{e(h["kind"])} · <code>{e(h["evidence"])}</code> · <span class="badge">{e(h["source"])}</span>',
            f"<p>{e(h['description'])}</p>" if h.get("description") else '<p class="muted">No description.</p>',
        )
        for h in f["handling"]
    )
    if not f["handling"]:
        handling = '<p class="muted">No handling found. That is not a claim that none exists.</p>'
    conditions = ""
    if f["requirement"]["conditions"]:
        conditions = (
            '<p class="muted">Conditions: '
            + e(
                "; ".join(
                    f"{c['kind']} ({c['anchor_id']} -> {c['subject_id']})" for c in f["requirement"]["conditions"]
                )
            )
            + "</p>"
        )
    journeys = (
        f'<p class="muted">Journeys proven to reach it (a lower bound; unresolved or not-reached links '
        f"may also be exposed): {e(', '.join(f['journeys']))}</p>"
        if f.get("journeys")
        else ""
    )
    return (
        f'<div class="finding"><h4>{_badge(f["status"])} {e(f["failure_mode"])} '
        f'<span class="muted">confidence {e(f["confidence"])}</span></h4>'
        f"<p><strong>Requirement ({e(f['requirement']['source'])}):</strong> {e(f['requirement']['description'])}</p>"
        f"{conditions}{journeys}{handling}</div>"
    )


def _dependencies(data: dict) -> str:
    groups: dict[str, list[dict]] = defaultdict(list)
    for f in data["findings"]:
        if not f["proposed"]:
            groups[f["dependency_id"]].append(f)
    if not groups:
        return '<p class="muted">No findings.</p>'
    blocks = []
    for dependency_id in sorted(groups):
        items = groups[dependency_id]
        blocks.append(
            f"<h3>{e(items[0]['dependency_name'])} "
            f'<span class="muted">{e(items[0]["category"])} · {e(dependency_id)}</span></h3>'
            + "".join(_finding(f) for f in items)
        )
    return "".join(blocks)


def _remediation_item(f: dict, r: dict) -> str:
    where = r["where"]
    place = e(where["path"]) + (f":{where['line']}" if where["line"] is not None else "")
    new = ' <span class="badge">new file</span>' if where["new_file"] else ""
    signal = r["expected_signal"]
    conventions = "".join(
        f"<li>{e(c['description'])} <code>{e(c['evidence'])}</code></li>" for c in signal["conventions"]
    )
    conventions_html = f"<p>Conventions to follow:</p><ul>{conventions}</ul>" if conventions else ""
    return (
        f'<div class="remediation-item"><p><code>{place}</code>{new} '
        f'<span class="muted">for {e(f["id"])}</span></p>'
        f"<p><strong>Action:</strong> {e(r['action'])}</p>"
        f"<p><strong>Expected signal ({e(signal['kind'])}):</strong> {e(signal['description'])}</p>"
        f"{conventions_html}</div>"
    )


def _remediation(data: dict) -> str:
    groups: dict[str, list[tuple[dict, dict]]] = defaultdict(list)
    for f in data["findings"]:
        if f["proposed"]:
            continue
        for r in f["remediation"]:
            groups[r["where"]["path"]].append((f, r))
    if not groups:
        return '<p class="muted">No remediation items.</p>'
    intro = (
        '<p class="section-intro">Grouped by file, for hand-off. Each item names the signal that shows it worked.</p>'
    )
    return intro + "".join(
        f"<h3>{e(path)}</h3>" + "".join(_remediation_item(f, r) for f, r in groups[path]) for path in sorted(groups)
    )


def _proposed(data: dict) -> str:
    proposed = [f for f in data["findings"] if f["proposed"]]
    if not proposed:
        return '<p class="muted">No proposed modes.</p>'
    blocks = []
    for f in proposed:
        items = "".join(_remediation_item(f, r) for r in f["remediation"])
        blocks.append(
            f'<div class="finding"><h4><span class="status status-proposed">Proposed</span> '
            f'{e(f["failure_mode"])} <span class="muted">{e(f["dependency_name"])} · {e(f["id"])}</span></h4>'
            f"<p><strong>Why it applies:</strong> {e(f.get('proposed_reason', 'not given'))}</p>"
            f"<p><strong>Requirement:</strong> {e(f['requirement']['description'])}</p>{items}</div>"
        )
    return '<p class="section-intro">Proposed modes are not counted as gaps.</p>' + "".join(blocks)


def _vocabulary(modes: list[dict]) -> str:
    rows = "".join(
        f"<tr><td>{e(m['mode'])}</td><td>{e(', '.join(m['categories']))}</td><td>{e(m['observation'])}</td>"
        f"<td>{e(m['baseline'])}</td><td>{e(', '.join(m['floor_kinds']))}</td></tr>"
        for m in modes
    )
    return (
        '<div class="table-wrap"><table><caption>Failure modes (references/failure-modes.json)</caption><thead><tr>'
        "<th>Mode</th><th>Applies to</th><th>Observation</th><th>Baseline</th><th>Floor handling kinds</th>"
        f"</tr></thead><tbody>{rows}</tbody></table></div>"
    )


def _assumptions(data: dict) -> str:
    if not data["assumptions"]:
        return '<p class="muted">No assumptions recorded.</p>'
    items = "".join(
        f"<li><strong>{e(a['claim'])}</strong><br>Unconfirmed because: {e(a['why_unconfirmed'])}"
        + (f'<br><span class="muted">Findings: {e(", ".join(a["finding_ids"]))}</span>' if a.get("finding_ids") else "")
        + "</li>"
        for a in data["assumptions"]
    )
    return f"<ul>{items}</ul>"


def _coverage(data: dict) -> str:
    c = data["coverage"]
    categories = "".join(
        f"<tr><td>{e(name)}</td><td>{e(s['status'])}</td><td>{e(s['confidence'] or 'none')}</td></tr>"
        for name, s in c["categories"].items()
    )
    skipped = "".join(f"<li>{e(s['language'])}: {s['count']} · {e(s['reason'])}</li>" for s in c["skipped"])
    swept = "".join(
        f"<li>{e(s['dependency_id'])}: {_plural(len(s['files']), 'file')}"
        f"{' (truncated)' if s['truncated'] else ''}<br><code>{e(', '.join(s['files']))}</code></li>"
        for s in c["sweep"]["swept"]
    )
    skipped_html = f"<ul>{skipped}</ul>" if skipped else '<p class="muted">None.</p>'
    swept_html = f"<ul>{swept}</ul>" if swept else '<p class="muted">No dependency swept.</p>'
    alarm_formats = e(", ".join(f for f in c["alarm_formats"] if f not in HEALTH_CHECK_FORMATS) or "none")
    check_formats = e(", ".join(f for f in c["alarm_formats"] if f in HEALTH_CHECK_FORMATS) or "none")
    limits = f"{c['sweep']['per_dependency_limit']} per dependency, {c['sweep']['total_limit']} total"
    return (
        '<div class="table-wrap"><table><caption>Inventory categories</caption><thead><tr>'
        "<th>Category</th><th>Status</th><th>Confidence</th></tr></thead>"
        f"<tbody>{categories}</tbody></table></div>"
        f"<h3>Skipped languages</h3>{skipped_html}"
        f"<h3>Alarm formats scanned</h3><p>{alarm_formats}</p>"
        f"<h3>Health-check formats scanned</h3><p>{check_formats}</p>"
        f"<h3>Sweep (limits {limits})</h3>{swept_html}"
    )


def _run_note(data: dict) -> str:
    run_id = data.get("run_id")
    return f" · Run <code>{e(run_id)}</code>" if isinstance(run_id, str) else ""


def _contract(artifact: Artifact) -> str:
    return f"<p>File: <code>{e(artifact.name)}</code>{_run_note(artifact.data)}</p><pre>{e(artifact.text)}</pre>"


def render_resilience(artifact: Artifact, modes: list[dict], title: str | None = None, *, checked: bool = False) -> str:
    data = artifact.data
    target = PurePosixPath(str(data["target"]).replace("\\", "/")).name or str(data["target"])
    sections = [
        ("summary", "Summary", _summary(data)),
        ("dependencies", "Dependencies", _dependencies(data)),
        ("remediation", "Remediation", _remediation(data)),
        ("proposed", "Proposed modes", _proposed(data)),
        ("vocabulary", "Failure-mode vocabulary", _vocabulary(modes)),
        ("assumptions", "Assumptions", _assumptions(data)),
        ("coverage", "Coverage", _coverage(data)),
        ("contract", "Contract", _contract(artifact)),
    ]
    return render_page(
        title=title or f"Resilience gap analysis: {target}",
        eyebrow="discover:resilience",
        intro=[
            "A gap means no handling was found in the scanned code, not that none exists.",
            f"Contract version {data['contract_version']}.",
            CHECKED_LINE if checked else UNCHECKED_LINE,
        ],
        sections=sections,
        footer=f"Generated offline from {artifact.name}"
        + (f" (run {data['run_id']})." if isinstance(data.get("run_id"), str) else "."),
        style=STYLE + RESILIENCE_STYLE,
    )
