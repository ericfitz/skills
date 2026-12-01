"""Dependency sites from a synthesis document (Design Change 3)."""

from __future__ import annotations


class SynthesisInputError(ValueError):
    """The synthesis document cannot be trusted as a dependency universe."""


def _strings(value: object, where: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(s, str) for s in value):
        raise SynthesisInputError(f"{where}: expected a list of strings")
    return value


def _category(synthesis: dict, name: str) -> list[dict]:
    try:
        cat = synthesis["inventory"]["categories"].get(name)
    except (KeyError, TypeError, AttributeError) as exc:
        raise SynthesisInputError("synthesis has no inventory.categories object") from exc
    if cat is None:
        return []
    if cat.get("status") == "failed":
        raise SynthesisInputError(
            f"inventory.categories.{name}.status is 'failed': an empty list from a failed scan is not "
            f"'no dependencies'; rerun discover:{name}"
        )
    deps = cat.get("dependencies")
    if not isinstance(deps, list):
        raise SynthesisInputError(f"inventory.categories.{name}.dependencies is not a list")
    return deps


def _dedupe(sites: list[str]) -> list[str]:
    return list(dict.fromkeys(sites))


def dependency_sites(synthesis: dict) -> list[dict]:
    """Every run service plus every package with a loading site, as {"id", "sites"} ordered by id.

    Services contribute dependencies[].evidence and details.used_by[].evidence; packages contribute only
    details.loading_sites[].evidence. Strings pass through unfiltered; CodeGraph.site_node classifies them.
    """
    found: dict[str, list[str]] = {}

    def add(dep_id: object, category: str, sites: list[str]) -> None:
        if not isinstance(dep_id, str) or not dep_id.startswith(f"{category}:") or dep_id == f"{category}:":
            raise SynthesisInputError(f"{category} dependency id {dep_id!r} is not '{category}:<slug>'")
        if dep_id in found:
            raise SynthesisInputError(f"duplicate dependency id {dep_id!r}")
        found[dep_id] = _dedupe(sites)

    for dep in _category(synthesis, "service"):
        if dep.get("lifecycle") != "run":
            continue
        sites = list(_strings(dep.get("evidence", []), f"{dep.get('id')}.evidence"))
        for use in (dep.get("details") or {}).get("used_by", []):
            sites += _strings(use.get("evidence", []), f"{dep.get('id')}.details.used_by evidence")
        add(dep.get("id"), "service", sites)

    for dep in _category(synthesis, "package"):
        sites = []
        for load in (dep.get("details") or {}).get("loading_sites") or []:
            sites += _strings(load.get("evidence", []), f"{dep.get('id')}.details.loading_sites evidence")
        if sites:
            add(dep.get("id"), "package", sites)

    return [{"id": i, "sites": found[i]} for i in sorted(found)]
