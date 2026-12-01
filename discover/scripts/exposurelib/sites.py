"""Dependency sites from a synthesis document (Design Change 3)."""

from __future__ import annotations

STATUSES = ("discovered", "not-applicable", "failed")
LIFECYCLES = ("build", "run")


class SynthesisInputError(ValueError):
    """The synthesis document cannot be trusted as a dependency universe."""


def _obj(value: object, where: str) -> dict:
    if not isinstance(value, dict):
        raise SynthesisInputError(f"{where}: expected an object, got {type(value).__name__}")
    return value


def _list(value: object, where: str) -> list:
    """A list; anything else (null included) is malformed. Callers pass [] as the default for an absent field."""
    if not isinstance(value, list):
        raise SynthesisInputError(f"{where}: expected a list, got {type(value).__name__}")
    return value


def _strings(value: object, where: str) -> list[str]:
    items = _list(value, where)
    if not all(isinstance(s, str) for s in items):
        raise SynthesisInputError(f"{where}: expected a list of strings")
    return items


def _category(synthesis: dict, name: str) -> list[dict]:
    categories = _obj(_obj(synthesis.get("inventory"), "inventory").get("categories"), "inventory.categories")
    if name not in categories:
        raise SynthesisInputError(
            f"inventory.categories.{name} is absent: the {name} scan did not run, so its sites are unknown, "
            f"not empty; run discover:{name} and synthesize again"
        )
    cat = _obj(categories[name], f"inventory.categories.{name}")
    status = cat.get("status")
    if status not in STATUSES:
        raise SynthesisInputError(f"inventory.categories.{name}.status {status!r} is not one of {list(STATUSES)}")
    if status == "failed":
        raise SynthesisInputError(
            f"inventory.categories.{name}.status is 'failed': an empty list from a failed scan is not "
            f"'no dependencies'; rerun discover:{name}"
        )
    deps = _list(cat.get("dependencies"), f"inventory.categories.{name}.dependencies")
    return [_obj(d, f"inventory.categories.{name}.dependencies[{i}]") for i, d in enumerate(deps)]


def _details(dep: dict) -> dict:
    return _obj(dep.get("details", {}), f"{dep.get('id')}.details")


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
        found[dep_id] = list(dict.fromkeys(sites))

    for dep in _category(synthesis, "service"):
        if dep.get("lifecycle") not in LIFECYCLES:
            raise SynthesisInputError(
                f"{dep.get('id')}.lifecycle {dep.get('lifecycle')!r} is not one of {list(LIFECYCLES)}"
            )
        if dep["lifecycle"] != "run":
            continue
        sites = list(_strings(dep.get("evidence", []), f"{dep.get('id')}.evidence"))
        for i, use in enumerate(_list(_details(dep).get("used_by", []), f"{dep.get('id')}.details.used_by")):
            use = _obj(use, f"{dep.get('id')}.details.used_by[{i}]")
            sites += _strings(use.get("evidence", []), f"{dep.get('id')}.details.used_by[{i}].evidence")
        add(dep.get("id"), "service", sites)

    for dep in _category(synthesis, "package"):
        sites = []
        loads = _list(_details(dep).get("loading_sites", []), f"{dep.get('id')}.details.loading_sites")
        for i, load in enumerate(loads):
            load = _obj(load, f"{dep.get('id')}.details.loading_sites[{i}]")
            sites += _strings(load.get("evidence", []), f"{dep.get('id')}.details.loading_sites[{i}].evidence")
        if sites:
            add(dep.get("id"), "package", sites)

    return [{"id": i, "sites": found[i]} for i in sorted(found)]
