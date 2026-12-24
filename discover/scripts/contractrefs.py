"""Id-reference and consistency checks for the personas, journeys,
access-matrix and synthesis contracts.

Pure functions over parsed JSON. Each returns a list of "<json path>: <message>"
strings (empty means consistent), quotes ids with repr, and never raises: a
value of the wrong type is one "<path>: expected <type>" error and is skipped,
and an absent required key is one "<path>: missing" error.
Schema validation stays in validate.py; these run after it passes.

Stdlib only, no imports from other project modules.
"""


def is_trimmed(candidate):
    """True only for a dict whose status is "trimmed"."""
    return isinstance(candidate, dict) and candidate.get("status") == "trimmed"


def _candidates(journeys):
    if isinstance(journeys, dict) and isinstance(journeys.get("candidates"), list):
        return journeys["candidates"]
    return []


def kept_journey_ids(journeys):
    """Ids of the candidates that are not trimmed, in order."""
    return [
        c["id"]
        for c in _candidates(journeys)
        if isinstance(c, dict) and isinstance(c.get("id"), str) and not is_trimmed(c)
    ]


def _nonempty_list(value):
    return isinstance(value, list) and len(value) > 0


def _persona_ids(personas):
    if isinstance(personas, dict) and isinstance(personas.get("personas"), list):
        return {p["id"] for p in personas["personas"] if isinstance(p, dict) and isinstance(p.get("id"), str)}
    return set()


def _absent_or(doc, key, expected):
    """The message for a required key with no usable value: "missing" when the key is absent."""
    return "missing" if key not in doc else f"expected {expected}"


def _list_field(doc, key, path, errors):
    """The list at doc[key], or None after recording a "missing" or "expected array" error."""
    value = doc.get(key)
    if not isinstance(value, list):
        errors.append(f"{path}.{key}: {_absent_or(doc, key, 'array')}")
        return None
    return value


def _string_id(entry, path, errors):
    """entry["id"] when it is a string; otherwise record the error and return None."""
    value = entry.get("id")
    if not isinstance(value, str):
        errors.append(f"{path}.id: {_absent_or(entry, 'id', 'string')}")
        return None
    return value


def persona_errors(personas, path="$"):
    if not isinstance(personas, dict):
        return [f"{path}: expected object"]
    errors = []
    entries = _list_field(personas, "personas", path, errors)
    named = set()
    assumptions = personas.get("assumptions", [])
    if not isinstance(assumptions, list):
        errors.append(f"{path}.assumptions: expected array")
        assumptions = []
    for i, assumption in enumerate(assumptions):
        if not isinstance(assumption, dict):
            errors.append(f"{path}.assumptions[{i}]: expected object")
            continue
        ids = assumption.get("persona_ids", [])
        if not isinstance(ids, list):
            errors.append(f"{path}.assumptions[{i}].persona_ids: expected array")
            continue
        for j, pid in enumerate(ids):
            if not isinstance(pid, str):
                errors.append(f"{path}.assumptions[{i}].persona_ids[{j}]: expected string")
            else:
                named.add(pid)
    seen = set()
    known = set()
    for i, entry in enumerate(entries or []):
        here = f"{path}.personas[{i}]"
        if not isinstance(entry, dict):
            errors.append(f"{here}: expected object")
            continue
        pid = _string_id(entry, here, errors)
        if pid is None:
            continue
        known.add(pid)
        if pid in seen:
            errors.append(f"{here}.id: duplicate persona id {pid!r}")
        seen.add(pid)
        if not _nonempty_list(entry.get("evidence")) and entry.get("user_supplied") is not True and pid not in named:
            errors.append(
                f"{here}.evidence: persona {pid!r} has no evidence, is not user_supplied and is in no assumption"
            )
    for i, assumption in enumerate(assumptions):
        ids = assumption.get("persona_ids") if isinstance(assumption, dict) else None
        if isinstance(ids, list):
            for j, pid in enumerate(ids):
                if isinstance(pid, str) and pid not in known:
                    errors.append(f"{path}.assumptions[{i}].persona_ids[{j}]: unknown persona id {pid!r}")
    return errors


def journey_errors(journeys, personas=None):
    if not isinstance(journeys, dict):
        return ["$: expected object"]
    errors = []
    candidates = _list_field(journeys, "candidates", "$", errors)
    candidates = candidates or []

    embedded = personas is None and "personas" in journeys
    scope = journeys["personas"] if embedded else personas
    in_scope = personas is not None or embedded
    if embedded:
        errors.extend(persona_errors(scope, "$.personas"))

    ids = {}
    trimmed = set()
    for i, cand in enumerate(candidates):
        here = f"$.candidates[{i}]"
        if not isinstance(cand, dict):
            errors.append(f"{here}: expected object")
            continue
        cid = _string_id(cand, here, errors)
        if cid is None:
            continue
        if cid in ids:
            errors.append(f"{here}.id: duplicate journey id {cid!r}")
        ids[cid] = i
        if is_trimmed(cand):
            trimmed.add(cid)

    known_personas = _persona_ids(scope) if in_scope else set()
    for i, cand in enumerate(candidates):
        if not isinstance(cand, dict):
            continue
        here = f"$.candidates[{i}]"
        status = cand.get("status")
        reason = cand.get("trim_reason")
        if "status" in cand and status not in ("kept", "trimmed"):
            errors.append(f"{here}.status: {status!r} is not 'kept' or 'trimmed'")
        elif status == "trimmed":
            if not isinstance(reason, str) or not reason.strip():
                errors.append(f"{here}.trim_reason: a trimmed journey needs a non-empty trim_reason")
        elif reason not in (None, ""):
            errors.append(f"{here}.trim_reason: only a trimmed journey may have a trim_reason")
        if status != "trimmed":
            deps = cand.get("depends_on", [])
            for dep in deps if isinstance(deps, list) else []:
                if isinstance(dep, str) and dep in trimmed:
                    errors.append(f"{here}.depends_on: kept journey depends on trimmed journey {dep!r}")
        if in_scope:
            if "persona_id" not in cand:
                errors.append(f"{here}.persona_id: missing")
            elif not isinstance(cand["persona_id"], str):
                errors.append(f"{here}.persona_id: expected string")
            elif cand["persona_id"] not in known_personas:
                errors.append(f"{here}.persona_id: unknown persona id {cand['persona_id']!r}")

    if "clusters" in journeys:
        errors.extend(_cluster_errors(journeys["clusters"], candidates, set(ids)))
    elif in_scope:
        errors.append("$.clusters: missing")
    return errors


def _cluster_errors(clusters, candidates, candidate_ids):
    if not isinstance(clusters, list):
        return ["$.clusters: expected array"]
    errors = []
    seen = set()
    counts = {}
    for i, cluster in enumerate(clusters):
        here = f"$.clusters[{i}]"
        if not isinstance(cluster, dict):
            errors.append(f"{here}: expected object")
            continue
        cid = _string_id(cluster, here, errors)
        if cid is not None:
            if cid in seen:
                errors.append(f"{here}.id: duplicate cluster id {cid!r}")
            seen.add(cid)
        members = cluster.get("journey_ids")
        if not isinstance(members, list):
            errors.append(f"{here}.journey_ids: {_absent_or(cluster, 'journey_ids', 'array')}")
            continue
        for j, member in enumerate(members):
            if not isinstance(member, str):
                errors.append(f"{here}.journey_ids[{j}]: expected string")
            elif member not in candidate_ids:
                errors.append(f"{here}.journey_ids[{j}]: unknown journey id {member!r}")
            else:
                counts[member] = counts.get(member, 0) + 1
    for i, cand in enumerate(candidates):
        if not isinstance(cand, dict) or not isinstance(cand.get("id"), str):
            continue
        n = counts.get(cand["id"], 0)
        if n == 0:
            errors.append(f"$.candidates[{i}]: journey {cand['id']!r} is in no cluster")
        elif n > 1:
            errors.append(f"$.candidates[{i}]: journey {cand['id']!r} is in more than one cluster")
    return errors


def matrix_errors(matrix, personas, journeys):
    if not isinstance(matrix, dict):
        return ["$: expected object"]
    errors = []
    cells = _list_field(matrix, "cells", "$", errors)
    kept = kept_journey_ids(journeys)
    all_journeys = {c["id"] for c in _candidates(journeys) if isinstance(c, dict) and isinstance(c.get("id"), str)}
    resolve_personas = personas is not None
    known_personas = _persona_ids(personas)

    seen = set()
    for i, cell in enumerate(cells or []):
        here = f"$.cells[{i}]"
        if not isinstance(cell, dict):
            errors.append(f"{here}: expected object")
            continue
        pid = cell.get("persona_id")
        jid = cell.get("journey_id")
        pair_ok = True
        if not isinstance(pid, str):
            errors.append(f"{here}.persona_id: {_absent_or(cell, 'persona_id', 'string')}")
            pair_ok = False
        elif resolve_personas and pid not in known_personas:
            errors.append(f"{here}.persona_id: unknown persona id {pid!r}")
        if not isinstance(jid, str):
            errors.append(f"{here}.journey_id: {_absent_or(cell, 'journey_id', 'string')}")
            pair_ok = False
        elif jid not in all_journeys:
            errors.append(f"{here}.journey_id: unknown journey id {jid!r}")
        elif jid not in kept:
            errors.append(f"{here}.journey_id: journey {jid!r} is trimmed")
        if pair_ok:
            if (pid, jid) in seen:
                errors.append(f"{here}: duplicate cell for persona {pid!r} and journey {jid!r}")
            seen.add((pid, jid))
        errors.extend(_cell_errors(cell, here))

    if resolve_personas and cells is not None:
        persona_order = []
        if isinstance(personas, dict) and isinstance(personas.get("personas"), list):
            persona_order = [
                p["id"] for p in personas["personas"] if isinstance(p, dict) and isinstance(p.get("id"), str)
            ]
        for pid in dict.fromkeys(persona_order):
            for jid in kept:
                if (pid, jid) not in seen:
                    errors.append(f"$.cells: missing cell for persona {pid!r} and journey {jid!r}")

    assumptions = matrix.get("assumptions", [])
    if not isinstance(assumptions, list):
        errors.append("$.assumptions: expected array")
        assumptions = []
    for i, assumption in enumerate(assumptions):
        here = f"$.assumptions[{i}]"
        if not isinstance(assumption, dict):
            errors.append(f"{here}: expected object")
            continue
        pid = assumption.get("persona_id")
        jid = assumption.get("journey_id")
        if pid is not None:
            if not isinstance(pid, str):
                errors.append(f"{here}.persona_id: expected string")
            elif resolve_personas and pid not in known_personas:
                errors.append(f"{here}.persona_id: unknown persona id {pid!r}")
        if jid is not None:
            if not isinstance(jid, str):
                errors.append(f"{here}.journey_id: expected string")
            elif jid not in all_journeys:
                errors.append(f"{here}.journey_id: unknown journey id {jid!r}")
    return errors


def _cell_errors(cell, here):
    errors = []
    access = cell.get("access")
    basis = cell.get("basis")
    condition = cell.get("condition")
    has_condition = isinstance(condition, str) and condition.strip() != ""
    if access == "conditional" and not has_condition:
        errors.append(f"{here}.condition: a conditional cell needs a non-empty condition")
    elif access != "conditional" and condition not in (None, ""):
        errors.append(f"{here}.condition: only a conditional cell may have a condition")

    has_code = _nonempty_list(cell.get("evidence"))
    has_docs = _nonempty_list(cell.get("doc_evidence"))
    if basis == "code" and not has_code:
        errors.append(f"{here}.evidence: basis 'code' needs evidence")
    elif basis == "docs" and not has_docs:
        errors.append(f"{here}.doc_evidence: basis 'docs' needs doc_evidence")
    elif basis == "code_and_docs" and not (has_code and has_docs):
        errors.append(f"{here}.basis: basis 'code_and_docs' needs both evidence and doc_evidence")
    if (basis == "none") != (access == "unknown"):
        errors.append(
            f"{here}.basis: basis 'none' goes with access 'unknown' and no other (basis {basis!r}, access {access!r})"
        )

    conflict = cell.get("doc_code_conflict")
    if conflict is not None:
        if not isinstance(conflict, dict):
            errors.append(f"{here}.doc_code_conflict: expected object")
        else:
            docs_say = conflict.get("docs_say")
            code_says = conflict.get("code_says")
            if basis != "code_and_docs":
                errors.append(f"{here}.doc_code_conflict: a conflict needs basis 'code_and_docs'")
            if docs_say == code_says:
                errors.append(f"{here}.doc_code_conflict: docs_say and code_says must differ")
            if access != code_says:
                errors.append(f"{here}.doc_code_conflict: access {access!r} must equal code_says {code_says!r}")
    return errors


def package_graph_errors(synthesis):
    """Edges of the optional `package_graph` name its nodes, and all but `contains` name one of its profiles."""
    graph = synthesis.get("package_graph") if isinstance(synthesis, dict) else None
    if not isinstance(graph, dict):
        return []
    path, errors = "$.package_graph", []
    lists = {key: _list_field(graph, key, path, errors) or [] for key in ("nodes", "profiles", "edges")}
    nodes, profiles = (
        {e["id"] for e in lists[key] if isinstance(e, dict) and isinstance(e.get("id"), str)}
        for key in ("nodes", "profiles")
    )
    for i, edge in enumerate(lists["edges"]):
        at = f"{path}.edges[{i}]"
        if not isinstance(edge, dict):
            errors.append(f"{at}: expected object")
            continue
        for end in ("from", "to"):
            if not (isinstance(edge.get(end), str) and edge[end] in nodes):
                errors.append(f"{at}.{end}: {edge.get(end)!r} is not a node of package_graph")
        profile = edge.get("profile")
        if edge.get("kind") != "contains" and not (isinstance(profile, str) and profile in profiles):
            errors.append(f"{at}.profile: {profile!r} is not a profile of package_graph")
    return errors
