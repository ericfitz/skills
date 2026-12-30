"""The sealed synthesis and resilience documents as the data of the dependency HTML page.

Every join and every fact about a single item is decided here; the page's script only draws,
filters, rolls up and navigates. Lists are sorted, so two runs give the same bytes.
"""

from pathlib import PurePosixPath

from depgraphlib.health import adjacency, onward, stands_alone
from resiliencelib.modes import HANDLING_KINDS

TYPES = ("package", "ospkg", "buildtool", "service", "config", "security", "network", "platform")
# The page type of a `package` entry by its ecosystem; any other ecosystem is an app library. The contract has one
# category for all three, so links and health logic stay keyed on the category.
PACKAGE_TYPES = {
    **dict.fromkeys(("apk", "deb", "rpm"), "ospkg"),
    **dict.fromkeys(("github-actions", "terraform"), "buildtool"),
}
STAGES = ("build", "startup", "runtime")
# The handling kinds of each protection column, in column order. `other` has none.
COLUMNS = (
    ("timeout", "deadline", "retry", "circuit-breaker"),
    ("fallback", "validation"),
    ("metric", "log"),
    ("health_check",),
    ("alarm",),
)
# A declaration under `resilience` in synthesis: its handling kind and the field that describes it.
DECLARED = (
    ("timeout", "value"),
    ("retry", "description"),
    ("fallback", "description"),
    ("health_check", "description"),
)
SHOWN_IMPORTS = 5
# The results of a call, the one that decides first.
ERROR_RESULTS = ("uncaught", "ignored", "not_determined", "caught")


def build_model(synthesis: dict, resilience: dict, modes: list[dict]) -> dict:
    """The page data for two schema-valid documents of one run; `modes` is load_modes()."""
    categories = synthesis["inventory"]["categories"]
    deps, category_of = {}, {}
    for category, block in categories.items():
        for d in block.get("dependencies") or []:
            deps[d["id"]] = d
            category_of[d["id"]] = category
    type_of = {i: _page_type(deps[i], category) for i, category in category_of.items()}
    profiles = (synthesis.get("package_graph") or {}).get("profiles", [])
    relationships = {p["id"]: p["relationships"] for p in profiles}
    parts = sorted(synthesis.get("components") or [], key=lambda p: p["id"])
    part_ids = [p["id"] for p in parts]
    edges = synthesis["graph"]["edges"]
    adjacent = adjacency(edges, deps)
    roots, arrows, lockfiles, through = _libraries(synthesis, part_ids, deps, category_of, adjacent)

    needs, related = {}, {}
    for e in edges:
        a, b = e["from"], e["to"]
        if a not in deps or b not in deps or a == b:
            continue
        if e["kind"] == "relates_to":
            related.setdefault(a, set()).add(b)
            related.setdefault(b, set()).add(a)
        elif not (category_of[a] == category_of[b] == "package"):
            needs.setdefault(a, set()).add(b)
    for profile_arrows in arrows.values():
        for a, targets in profile_arrows.items():
            needs.setdefault(a, set()).update(targets - {a})

    routes = {}  # item -> (length, route, profile), the smallest wins
    reached_by = {}  # item -> parts that rely on it

    def offer(part, item, route, profile=""):
        reached_by.setdefault(item, set()).add(part)
        candidate = (len(route), route, profile)
        if item not in routes or candidate < routes[item]:
            routes[item] = candidate

    def others(part, node):
        """What a part, a service or a network path leads to, libraries aside."""
        return [
            n
            for n in onward(node, adjacent, category_of, node == part or category_of[node] == "service")
            if category_of[n] != "package"
        ]

    for part in part_ids:
        for item, route in _walk(part, lambda n, p=part: others(p, n)).items():
            offer(part, item, route)
        for profile in sorted(arrows):
            # The links no lockfile holds, in the unnamed profile, go on from a pinned library too.
            leads_to = {
                a: arrows[""].get(a, set()) | arrows[profile].get(a, set()) for a in {*arrows[""], *arrows[profile]}
            }
            leads_to[part] = roots.get((profile, part), {})
            for item, route in _walk(part, lambda n, to=leads_to: to.get(n, ())).items():
                offer(part, item, route, profile)

    findings = {}
    for f in sorted(resilience["findings"], key=lambda f: f["id"]):
        findings.setdefault(f["dependency_id"], []).append(f)
    floor = {m["mode"]: set(m["floor_kinds"]) for m in modes}
    errors = {entry["dependency_id"]: _errors(entry) for entry in resilience.get("errors", [])}

    items = []
    for item_id, dep in sorted(deps.items()):
        category = category_of[item_id]
        _, route, profile = routes.get(item_id, (0, None, ""))
        page_type = type_of[item_id]
        can_fail = stands_alone(dep, category)
        handling = _handling(dep, findings.get(item_id, []))
        item = {
            "id": item_id,
            "type": page_type,
            "name": dep["name"],
            "stages": _stages(dep, category, page_type),
            "parts": sorted(reached_by.get(item_id, ())),
            "can_fail": can_fail,
            "needs": sorted(needs.get(item_id, ())),
            "related": sorted(related.get(item_id, ())),
            "record": dep,
            "route": route,
            "protection": _protection(handling, findings.get(item_id, []), floor) if can_fail else None,
            "other_handling": [h for h in handling if h["kind"] == "other"],
            "needs_unknown": category == "service",
            "errors": errors.get(item_id),
        }
        if category == "package":
            sites = roots.get((profile, route[0]), {}).get(route[1], {}) if route else {}
            files = sites.get("imports") or sites.get("declares") or {}
            item["imports"] = {"shown": [files[f] for f in sorted(files)][:SHOWN_IMPORTS], "total": len(files)}
            item["lockfiles"] = sorted(lockfiles.get(item_id, ()))
            if page_type != "buildtool" and not any(category_of[n] == "package" for n in needs.get(item_id, ())):
                pinned_by = item["lockfiles"]
                item["needs_unknown"] = (
                    all(relationships[p] == "unavailable" for p in pinned_by)
                    if pinned_by
                    else not (dep.get("details") or {}).get("purl")
                )
        items.append(item)

    part_needs = {}
    for part in part_ids:
        direct = {i for i in adjacent.get(part, ()) if category_of[i] != "package"}
        for profile in arrows:
            direct.update(roots.get((profile, part), {}))
        part_needs[part] = sorted(direct)

    checks, checks_left_out = _checks(synthesis, deps, category_of, type_of)
    ref = synthesis.get("ref")
    run_id = synthesis["run_id"]
    return {
        "system": {
            "name": PurePosixPath(synthesis["target"]).name,
            "run_id": run_id,
            "ref": {"name": ref["name"], "commit": ref["commit"]} if ref else None,
            "summary": (synthesis.get("system_summary") or {}).get("paragraphs", []),
            "image": synthesis.get("scanned_image"),
        },
        "types": _types(synthesis, set(type_of.values())),
        "parts": [{k: p[k] for k in ("id", "name", "role", "evidence")} for p in parts],
        "items": items,
        "part_needs": part_needs,
        "through": through,
        "checks": checks,
        "checks_left_out": checks_left_out,
        "errors_analyzed": "errors" in resilience,
        "cycles": sorted(c for c in synthesis["graph"]["cycles"] if all(i in deps or i in part_ids for i in c)),
        "findings": {
            "total": len(resilience["findings"]),
            "low_confidence": sum(f["confidence"] == "low" for f in resilience["findings"]),
        },
        "assumptions": _assumptions(synthesis, resilience),
    }


def _walk(part, step):
    """{item: shortest route} from one part; step(node) is what a node leads to."""
    routes = {part: [part]}
    queue = [part]
    for node in queue:  # grows while it is walked
        for item in sorted(step(node)):
            if item not in routes:
                routes[item] = [*routes[node], item]
                queue.append(item)
    del routes[part]
    return routes


def _libraries(synthesis, part_ids, deps, category_of, adjacent):
    """The library graph between inventory ids, one per profile (lockfile), so no walk joins two.

    Returns roots {(profile, part): {item: {"imports"|"declares": {file: file:line}}}},
    arrows {profile: {item: items it needs}}, {item: profiles that pin it} and through
    {from: {to: [names]}}, the packages with no inventory entry between two ends that no profile
    joins directly. The items no profile pins, which is all of them without a package_graph, take their links from
    graph.edges, as one unnamed profile with no sites.
    """
    roots, arrows, lockfiles = {}, {}, {}
    graph = synthesis.get("package_graph") or {"profiles": [], "nodes": [], "edges": []}
    libraries = {i for i, c in category_of.items() if c == "package"}
    by_purl, by_version = {}, {}
    for item_id in sorted(libraries):
        details = deps[item_id].get("details") or {}
        if details.get("purl"):
            by_purl.setdefault(details["purl"], []).append(item_id)
        if details.get("version"):
            by_version.setdefault((deps[item_id]["name"], details["version"].removeprefix("v")), []).append(item_id)

    def match(node):
        """The items of a package node: by purl, else by name and version unless their purls are of two types."""
        same = by_version.get((node["name"], node.get("version", "").removeprefix("v")), [])
        kind = node["id"].partition("/")[0]
        return by_purl.get(node["id"]) or [
            i for i in same if (deps[i]["details"].get("purl") or node["id"]).partition("/")[0] == kind
        ]

    matched = {n["id"]: match(n) for n in graph["nodes"] if n["kind"] == "package"}
    names = {n["id"]: n["name"] for n in graph["nodes"]}
    for n in graph["nodes"]:
        for item_id in matched.get(n["id"], ()):
            lockfiles.setdefault(item_id, set()).update(n.get("profiles") or [])

    unpinned = {i for i in libraries if not lockfiles.get(i)}
    for part in part_ids:
        roots["", part] = {i: {} for i in adjacent.get(part, set()) & unpinned}
    arrows[""] = {}
    for e in synthesis["graph"]["edges"]:
        a, b = e["from"], e["to"]
        if e["kind"] == "depends_on" and a in libraries and b in libraries and (a in unpinned or b in unpinned):
            arrows[""].setdefault(a, set()).add(b)

    successors, holder = {}, {}
    for e in graph["edges"]:
        if e["kind"] == "depends_on":
            successors.setdefault((e["profile"], e["from"]), []).append(e["to"])
        elif e["kind"] == "contains":
            holder.setdefault(e["to"], []).append(e["from"])

    def items_at(profile, node):
        """{item: names passed through} for a package node; one with no inventory entry passes through."""
        found, queue, seen = {}, [(node, ())], set()
        for node, via in queue:  # grows while it is walked, nearest first
            if matched.get(node):
                for item_id in matched[node]:
                    found.setdefault(item_id, via)
            elif node not in seen:
                seen.add(node)
                queue += [(n, (*via, names[node])) for n in successors.get((profile, node), ())]
        return found

    passed = {}  # (from, to) -> the names between them, the fewest any profile has

    def note(a, b, via):
        passed[a, b] = min(passed.get((a, b), via), via, key=lambda v: (len(v), v))

    for profile in graph["profiles"]:
        arrows[profile["id"]] = {}
    for (profile, node), targets in successors.items():
        if not matched.get(node):
            continue
        for item_id, via in (pair for t in targets for pair in items_at(profile, t).items()):
            for a in matched[node]:
                arrows[profile].setdefault(a, set()).add(item_id)
                note(a, item_id, via)
    for e in graph["edges"]:
        if e["kind"] not in ("imports", "declares"):
            continue
        path = e["from"].removeprefix("file:")
        line = e["evidence"][0] if e["evidence"] else path
        for part in holder.get(e["from"], ()):
            for item_id, via in items_at(e["profile"], e["to"]).items():
                note(part, item_id, via)
                sites = roots.setdefault((e["profile"], part), {}).setdefault(item_id, {})
                sites.setdefault(e["kind"], {}).setdefault(path, line)
    through = {}
    for (a, b), via in sorted(passed.items()):
        if via and a != b:
            through.setdefault(a, {})[b] = list(via)
    return roots, arrows, lockfiles, through


def _page_type(dep, category):
    if category != "package":
        return category
    return PACKAGE_TYPES.get((dep.get("details") or {}).get("ecosystem"), "package")


def _stages(dep, category, page_type):
    lifecycle = dep.get("lifecycle")
    if category == "package":
        return ["build"] if lifecycle == "build" or page_type == "buildtool" else ["runtime"]
    on_path = set((dep.get("resilience") or {}).get("on_path") or [])
    found = {
        "build": lifecycle == "build" or "build" in on_path,
        "startup": "startup" in on_path,
        "runtime": bool(on_path & {"request", "background"}),
    }
    return [s for s in STAGES if found[s]]


def _handling(dep, findings):
    """The handling found for one item: what its findings cite, and what synthesis declares
    under a kind no finding cites."""
    entries = {}
    for f in findings:
        for h in f["handling"]:
            key = (h["kind"], h["evidence"])
            entry = entries.setdefault(key, {"kind": h["kind"], "text": None, "evidence": [h["evidence"]]})
            entry["text"] = entry["text"] or h.get("description")
    cited = {kind for kind, _ in entries}
    declared = []
    for kind, field in DECLARED:
        record = (dep.get("resilience") or {}).get(kind)
        if record and kind not in cited:
            declared.append({"kind": kind, "text": record.get(field), "evidence": list(record.get("evidence") or [])})
    return sorted([*entries.values(), *declared], key=lambda h: (HANDLING_KINDS.index(h["kind"]), h["evidence"]))


def _protection(handling, findings, floor):
    """One {status, evidence, low_confidence} per column; the first matching rule decides."""
    columns = []
    for kinds in COLUMNS:
        evidence = [h for h in handling if h["kind"] in kinds]
        citing = [f for f in findings if any(h["kind"] in kinds for h in f["handling"])]
        covered = [f for f in citing if f["status"] == "covered"]
        # The findings whose failure mode makes this column apply.
        asking = [f for f in findings if not f["proposed"] and floor.get(f["failure_mode"], set()) & set(kinds)]
        deciding = []  # the findings the status rests on
        if covered:
            status, deciding = "found", covered
        elif evidence:
            status, deciding = "partial", citing
        elif not findings:
            status = "unknown"  # never analyzed: libraries, and types whose scan did not finish
        elif not asking:
            status = "na"
        elif all(f["status"] == "not_assessable" for f in asking):
            status, deciding = "unknown", asking
        else:
            status, deciding = "none", asking
        low = bool(deciding) and all(f["confidence"] == "low" for f in deciding)
        columns.append({"status": status, "evidence": evidence, "low_confidence": low})
    return columns


def _errors(entry):
    """What becomes of one dependency's errors: its calls by result, why some are not determined, and the paths
    that end uncaught or ignored. A call has the result of its group, the worst one any of its paths has."""
    paths = {p["id"]: p for p in entry["paths"]}
    results, reasons = dict.fromkeys(ERROR_RESULTS, 0), {}
    reaching = dict.fromkeys(paths, 0)
    for group in entry["groups"]:
        mine = [paths[i] for i in group["paths"]]
        found = {p["result"] for p in mine} | {group["rest"]}
        result = next(r for r in ERROR_RESULTS if r in found)
        results[result] += group["calls"]
        for p in mine:
            reaching[p["id"]] += group["calls"]
        if result == "not_determined":
            reason = (
                group["reason"] if group["rest"] == result else next(p["reason"] for p in mine if p["result"] == result)
            )
            reasons[reason] = reasons.get(reason, 0) + group["calls"]
    shown = sorted(
        (p for p in paths.values() if p["result"] in ("uncaught", "ignored")),
        key=lambda p: (ERROR_RESULTS.index(p["result"]), p["id"]),
    )
    return {
        "calls": sum(results.values()),
        "results": results,
        "reasons": dict(sorted(reasons.items())),
        "paths": [
            {**{k: p[k] for k in ("result", "cite", "stops", "steps", "through")}, "calls": reaching[p["id"]]}
            for p in shown
        ],
    }


def _checks(synthesis, deps, category_of, type_of):
    """(the health conditions to list, {type: how many were left out because their item cannot fail while running})."""
    checks, left_out = [], {}
    for entry in synthesis["health"]:
        for c in entry["conditions"]:
            subject = c["subject_id"]
            if subject in deps and not stands_alone(deps[subject], category_of[subject]):
                left_out[type_of[subject]] = left_out.get(type_of[subject], 0) + 1
                continue
            checks.append(
                {
                    "anchor": entry["service_id"],
                    "subject": subject,
                    "kind": c["kind"],
                    "limit": (c["expectation"] or {}).get("value"),
                    "evidence": c["evidence"],
                }
            )
    checks.sort(key=lambda c: (c["anchor"], c["subject"], c["kind"], c["limit"] or "", c["evidence"]))
    return checks, left_out


def _types(synthesis, listed):
    """One state per page type; `listed` holds the types that have items."""
    categories = synthesis["inventory"]["categories"]
    provenance = synthesis["inventory"].get("provenance") or {}
    scanned_as = dict.fromkeys(PACKAGE_TYPES.values(), "package")
    return [
        {
            "id": t,
            # OS packages also come from Dockerfiles and an image, so a failed library scan does not say they failed.
            "state": "discovered"
            if t == "ospkg" and t in listed and categories[c]["status"] == "failed"
            else categories[c]["status"]
            if c in categories
            else "missing",
            "confidence": (provenance.get(c) or {}).get("confidence"),
        }
        for t in TYPES
        for c in [scanned_as.get(t, t)]
    ]


def _assumptions(synthesis, resilience):
    sources = [(None, synthesis.get("assumptions"))]
    sources += [(t, block.get("assumptions")) for t, block in synthesis["inventory"]["categories"].items()]
    found = [
        {"type": t, "claim": a["claim"], "why": a["why_unconfirmed"], "from_protection": False}
        for t, listed in sources
        for a in listed or []
    ]
    found += [
        {"type": None, "claim": a["claim"], "why": a["why_unconfirmed"], "from_protection": True}
        for a in resilience["assumptions"]
    ]
    return sorted(found, key=lambda a: (a["from_protection"], a["type"] or "", a["claim"], a["why"]))
