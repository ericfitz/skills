"""The sealed synthesis and resilience documents as the data of the dependency HTML page.

Every join and every fact about a single item is decided here; the page's script only draws,
filters, rolls up and navigates. Lists are sorted, so two runs give the same bytes.
"""

from pathlib import PurePosixPath

from depgraphlib.health import adjacency, onward, stands_alone
from resiliencelib.modes import HANDLING_KINDS

TYPES = ("package", "service", "config", "security", "network", "platform")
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


def build_model(synthesis: dict, resilience: dict, modes: list[dict]) -> dict:
    """The page data for two schema-valid documents of one run; `modes` is load_modes()."""
    categories = synthesis["inventory"]["categories"]
    deps, category_of = {}, {}
    for category, block in categories.items():
        for d in block.get("dependencies") or []:
            deps[d["id"]] = d
            category_of[d["id"]] = category
    parts = sorted(synthesis.get("components") or [], key=lambda p: p["id"])
    part_ids = [p["id"] for p in parts]
    edges = synthesis["graph"]["edges"]
    adjacent = adjacency(edges, deps)
    roots, arrows, lockfiles = _libraries(synthesis, part_ids, deps, category_of, adjacent)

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
            leads_to = {**arrows[profile], part: roots.get((profile, part), {})}
            for item, route in _walk(part, lambda n, to=leads_to: to.get(n, ())).items():
                offer(part, item, route, profile)

    findings = {}
    for f in sorted(resilience["findings"], key=lambda f: f["id"]):
        findings.setdefault(f["dependency_id"], []).append(f)
    floor = {m["mode"]: set(m["floor_kinds"]) for m in modes}

    items = []
    for item_id, dep in sorted(deps.items()):
        category = category_of[item_id]
        _, route, profile = routes.get(item_id, (0, None, ""))
        can_fail = stands_alone(dep, category)
        handling = _handling(dep, findings.get(item_id, []))
        item = {
            "id": item_id,
            "type": category,
            "name": dep["name"],
            "stages": _stages(dep, category),
            "parts": sorted(reached_by.get(item_id, ())),
            "can_fail": can_fail,
            "needs": sorted(needs.get(item_id, ())),
            "related": sorted(related.get(item_id, ())),
            "record": dep,
            "route": route,
            "protection": _protection(handling, findings.get(item_id, []), floor) if can_fail else None,
            "other_handling": [h for h in handling if h["kind"] == "other"],
        }
        if category == "package":
            sites = roots.get((profile, route[0]), {}).get(route[1], {}) if route else {}
            files = sites.get("imports") or sites.get("declares") or {}
            item["imports"] = {"shown": [files[f] for f in sorted(files)][:SHOWN_IMPORTS], "total": len(files)}
            item["lockfiles"] = sorted(lockfiles.get(item_id, ()))
        items.append(item)

    part_needs = {}
    for part in part_ids:
        direct = {i for i in adjacent.get(part, ()) if category_of[i] != "package"}
        for profile in arrows:
            direct.update(roots.get((profile, part), {}))
        part_needs[part] = sorted(direct)

    checks, startup_checks = _checks(synthesis, deps, category_of)
    ref = synthesis.get("ref")
    run_id = synthesis["run_id"]
    return {
        "system": {
            "name": PurePosixPath(synthesis["target"]).name,
            "run_id": run_id,
            "ref": {"name": ref["name"], "commit": ref["commit"]} if ref else None,
            "summary": (synthesis.get("system_summary") or {}).get("paragraphs", []),
        },
        "types": _types(synthesis),
        "parts": [{k: p[k] for k in ("id", "name", "role", "evidence")} for p in parts],
        "items": items,
        "part_needs": part_needs,
        "checks": checks,
        "startup_checks": startup_checks,
        "cycles": sorted(c for c in synthesis["graph"]["cycles"] if all(i in deps for i in c)),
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
    arrows {profile: {item: items it needs}} and {item: profiles that pin it}. Without a
    package_graph there is one unnamed profile, taken from graph.edges, with no sites.
    """
    roots, arrows, lockfiles = {}, {}, {}
    graph = synthesis.get("package_graph")
    if graph is None:
        libraries = {i for i, c in category_of.items() if c == "package"}
        for part in part_ids:
            roots["", part] = {i: {} for i in adjacent.get(part, set()) & libraries}
        for e in synthesis["graph"]["edges"]:
            if e["kind"] == "depends_on" and e["from"] in libraries and e["to"] in libraries:
                arrows.setdefault(e["from"], set()).add(e["to"])
        return roots, {"": arrows}, lockfiles

    by_purl, by_version = {}, {}
    for item_id, category in category_of.items():
        if category != "package":
            continue
        details = deps[item_id].get("details") or {}
        if details.get("purl"):
            by_purl.setdefault(details["purl"], []).append(item_id)
        if details.get("version"):
            by_version.setdefault((deps[item_id]["name"], details["version"].removeprefix("v")), []).append(item_id)
    matched = {
        n["id"]: by_purl.get(n["id"]) or by_version.get((n["name"], n.get("version", "").removeprefix("v")), [])
        for n in graph["nodes"]
        if n["kind"] == "package"
    }
    for n in graph["nodes"]:
        for item_id in matched.get(n["id"], ()):
            lockfiles.setdefault(item_id, set()).update(n.get("profiles") or [])

    successors, holder = {}, {}
    for e in graph["edges"]:
        if e["kind"] == "depends_on":
            successors.setdefault((e["profile"], e["from"]), []).append(e["to"])
        elif e["kind"] == "contains":
            holder.setdefault(e["to"], []).append(e["from"])

    def items_at(profile, node):
        """The items a package node stands for; one with no inventory entry passes through."""
        found, stack, seen = set(), [node], set()
        while stack:
            node = stack.pop()
            if matched.get(node):
                found.update(matched[node])
            elif node not in seen:
                seen.add(node)
                stack += successors.get((profile, node), ())
        return found

    for profile in graph["profiles"]:
        arrows[profile["id"]] = {}
    for (profile, node), targets in successors.items():
        below = set().union(*(items_at(profile, t) for t in targets))
        for item_id in matched.get(node, ()):
            arrows[profile].setdefault(item_id, set()).update(below)
    for e in graph["edges"]:
        if e["kind"] not in ("imports", "declares"):
            continue
        path = e["from"].removeprefix("file:")
        line = e["evidence"][0] if e["evidence"] else path
        for part in holder.get(e["from"], ()):
            for item_id in items_at(e["profile"], e["to"]):
                sites = roots.setdefault((e["profile"], part), {}).setdefault(item_id, {})
                sites.setdefault(e["kind"], {}).setdefault(path, line)
    return roots, arrows, lockfiles


def _stages(dep, category):
    lifecycle = dep.get("lifecycle")
    on_path = set((dep.get("resilience") or {}).get("on_path") or [])
    library = category == "package"
    found = {
        "build": lifecycle == "build" or "build" in on_path or library,
        "startup": "startup" in on_path or (library and lifecycle == "run"),
        "runtime": bool(on_path & {"request", "background"})
        or (library and bool((dep.get("details") or {}).get("loading_sites"))),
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


def _checks(synthesis, deps, category_of):
    """(the health conditions to list, how many startup settings were left out)."""
    checks, startup = [], 0
    for entry in synthesis["health"]:
        for c in entry["conditions"]:
            subject = c["subject_id"]
            if subject in deps and not stands_alone(deps[subject], category_of[subject]):
                startup += category_of[subject] == "config"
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
    return checks, startup


def _types(synthesis):
    categories = synthesis["inventory"]["categories"]
    provenance = synthesis["inventory"].get("provenance") or {}
    return [
        {
            "id": t,
            "state": categories[t]["status"] if t in categories else "missing",
            "confidence": (provenance.get(t) or {}).get("confidence"),
        }
        for t in TYPES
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
