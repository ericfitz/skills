"""Mechanical health derivation over depgraph.py's output.

Implements the failability test in references/definitions.md as far as the
layer-1 envelopes record it. The test itself is "can this fail independently
while the process is up"; the envelopes answer it only through category,
`details.kind`, `details.mechanism`, `details.loading_sites`, and lifecycle,
so those fields are the approximation used here -- not the rule. A `run`
package with a recorded loading site is dynamically loaded and contributes a
`presence` condition citing each site's file:line. A package with no recorded
site is still treated as bundled, which diverges from the real test exactly
where the `package` skill could tie no site to a package; the skill records
that gap.

`required_for` is filled from the graph: a service anchor's conditions name the
components with a depends_on edge to it (the service skill's `used_by`); a
component's own conditions name that component. Judgment stays in the skill,
which may add ids static evidence supports.
"""

import re

KIND_RANK = {"presence": 0, "bound": 1, "upstream_health": 2}
RESOURCE_LIMITS = frozenset({"cpu", "memory", "disk", "gpu"})
FIXED_PLATFORM = frozenset({"runtime-version", "os", "arch"})


class InvalidLoadingSiteError(ValueError):
    """A package's `details.loading_sites` is malformed."""


LOADING_KINDS = frozenset({"dynamic-import", "native-library", "reflective-class", "jdbc-driver"})
_FILE_LINE = re.compile(r".+:\d+")


def _loading_evidence(dep):
    """Sorted, unique file:line strings across the entry's loading sites;
    empty when none are recorded."""
    sites = (dep.get("details") or {}).get("loading_sites")
    if sites is None:
        return []
    if not isinstance(sites, list):
        raise InvalidLoadingSiteError(f"{dep['id']}: loading_sites is not a list: {sites!r}")
    if not sites:
        return []
    found = set()
    for site in sites:
        evidence = site.get("evidence") if isinstance(site, dict) else None
        if not isinstance(evidence, list) or not evidence:
            raise InvalidLoadingSiteError(f"{dep['id']}: loading site has no evidence list: {site!r}")
        if site.get("kind") not in LOADING_KINDS:
            raise InvalidLoadingSiteError(f"{dep['id']}: unknown loading site kind: {site.get('kind')!r}")
        for item in evidence:
            if not isinstance(item, str) or not _FILE_LINE.fullmatch(item):
                raise InvalidLoadingSiteError(f"{dep['id']}: evidence is not file:line: {item!r}")
            found.add(item)
    return sorted(found)


def is_anchor(node):
    """A node that gets a health entry: a `run` service, or a first-party
    component from the topology contract (#83)."""
    if node["category"] == "component":
        return True
    return node["category"] == "service" and node["lifecycle"] == "run"


def _kind_for(dep, category):
    """The condition kind a dependency contributes to an anchor, or None when
    it cannot fail while the process is up (a bundled package, a build-only
    dependency, a runtime version baked into the image)."""
    if dep.get("lifecycle") == "build":
        return None
    if category == "package":
        return "presence" if _loading_evidence(dep) else None
    if category == "service":
        return "upstream_health"
    if category == "platform":
        kind = (dep.get("details") or {}).get("kind")
        if kind in RESOURCE_LIMITS:
            return "bound"
        if kind in FIXED_PLATFORM:
            return None
    return "presence"


def stands_alone(dep, category):
    """Failable with no service link: an env/file/flag config key is read at
    startup and cannot change under a running process; remote config can."""
    if _kind_for(dep, category) is None:
        return False
    if category == "config":
        return (dep.get("details") or {}).get("mechanism") == "remote"
    return True


def _declared(value, evidence):
    return {"value": value, "evidence": list(evidence or [])}


def _neighbor_condition(dep, category):
    kind = _kind_for(dep, category)
    if kind is None:
        return None
    evidence = _loading_evidence(dep) if category == "package" else list(dep.get("evidence") or [])
    expectation = None
    if kind == "bound":
        declared = (dep.get("details") or {}).get("declared_value")
        if declared:
            expectation = _declared(declared, evidence)
    return {"kind": kind, "subject_id": dep["id"], "expectation": expectation, "required_for": [], "evidence": evidence}


def _own_bounds(dep):
    """timeout is always a bound (null expectation = no declaration found);
    retry only when declared."""
    res = dep.get("resilience") or {}
    conditions = []
    timeout, retry = res.get("timeout"), res.get("retry")
    if timeout:
        conditions.append(
            {
                "kind": "bound",
                "subject_id": dep["id"],
                "expectation": _declared(f"timeout: {timeout.get('value')}", timeout.get("evidence")),
                "required_for": [],
                "evidence": list(timeout.get("evidence") or []),
            }
        )
    else:
        conditions.append(
            {
                "kind": "bound",
                "subject_id": dep["id"],
                "expectation": None,
                "required_for": [],
                "evidence": list(dep.get("evidence") or []),
            }
        )
    if retry:
        conditions.append(
            {
                "kind": "bound",
                "subject_id": dep["id"],
                "expectation": _declared(f"retry: {retry.get('description')}", retry.get("evidence")),
                "required_for": [],
                "evidence": list(retry.get("evidence") or []),
            }
        )
    return conditions


def _sort_key(c):
    return (KIND_RANK[c["kind"]], c["subject_id"], (c["expectation"] or {}).get("value") or "")


def adjacency(edges, deps):
    """{node: ids of the dependencies it is directly linked to}: depends_on
    targets, and relates_to in either direction."""
    adjacent = {}
    for e in edges:
        pairs = [(e["from"], e["to"])]
        if e["kind"] == "relates_to":
            pairs.append((e["to"], e["from"]))
        for a, b in pairs:
            if b != a and b in deps:
                adjacent.setdefault(a, set()).add(b)
    return adjacent


def reach(anchor, adjacent, category_of):
    """{dependency: the node it was reached from} for an anchor's neighbors:
    the nodes its edges reach directly, plus the network paths reached from
    those through other network paths only. Breadth first, so following the
    values back to the anchor gives a shortest chain."""
    # ponytail: walks through every network node; a shared hub (one egress rule
    # many hosts relate to) would attach them all. Stop at details.direction
    # != "inbound", or at high-degree nodes, if that shows up in a real run.
    reached = dict.fromkeys(sorted(adjacent.get(anchor, ())), anchor)
    queue = [n for n in reached if category_of[n] == "network"]
    for node in queue:  # grows while it is walked
        for n in sorted(adjacent.get(node, ())):
            if n != anchor and n not in reached and category_of[n] == "network":
                reached[n] = node
                queue.append(n)
    return reached


def derive_health(document):
    """Return {"health": [...], "unattached": [...]} from depgraph.py output.

    `unattached` lists failable dependencies linked to no anchor: the contract
    keys health on an anchor id, so they have no entry to go in.

    An anchor's neighbours are the nodes its edges reach directly, plus the
    network paths reached from those through other network paths only: an
    ingress that fronts a listener is still the path to the component behind
    it. A component has no inventory entry, so it carries no own bounds and
    gets no entry when nothing links to it.
    """
    deps, category_of = {}, {}
    for category, block in document["inventory"]["categories"].items():
        for d in block.get("dependencies") or []:
            deps[d["id"]] = d
            category_of[d["id"]] = category
    nodes = {n["id"]: n for n in document["graph"]["nodes"]}
    anchors = {i for i, n in nodes.items() if is_anchor(n)}

    adjacent = adjacency(document["graph"]["edges"], deps)
    neighbors = {anchor: reach(anchor, adjacent, category_of) for anchor in anchors}

    required_for = {}
    for anchor in anchors:
        if nodes[anchor]["category"] == "component":
            required_for[anchor] = [anchor]
            continue
        required_for[anchor] = sorted(
            e["from"]
            for e in document["graph"]["edges"]
            if e["kind"] == "depends_on"
            and e["to"] == anchor
            and e["from"] in nodes
            and nodes[e["from"]]["category"] == "component"
        )

    health, linked = [], set()
    for anchor in sorted(anchors):
        conditions = _own_bounds(deps[anchor]) if anchor in deps else []
        for n in neighbors[anchor]:
            c = _neighbor_condition(deps[n], category_of[n])
            if c:
                conditions.append(c)
                linked.add(n)
        unique = {}
        for c in conditions:
            unique.setdefault(_sort_key(c), c)
        if unique:
            ordered = [unique[k] for k in sorted(unique)]
            for c in ordered:
                c["required_for"] = list(required_for[anchor])
            health.append({"service_id": anchor, "conditions": ordered})

    unattached = sorted(
        i for i, d in deps.items() if i not in anchors and i not in linked and stands_alone(d, category_of[i])
    )
    return {"health": health, "unattached": unattached}
