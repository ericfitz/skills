"""Where a failing dependency's error goes, from the synthesis and the call graph tables (#204).

For each run-time dependency: the calls into its client package, and every end of the call chains from them that no
handler in the syntax covers. Pure but for `classify_path`; it holds no verdict, which the model gives per path.
"""

import sys
from collections import defaultdict
from pathlib import PurePosixPath
from typing import NamedTuple

from depscanlib.pathclass import classify_path
from resiliencelib.evidence import LINE_RE, EvidenceError

# shortcut: at most 20 open paths per dependency and 200 per run go to the model, the rest are "limit"; raise them when
# a real repository has more
PATHS_PER_DEPENDENCY = 20
PATHS_PER_RUN = 200

# What can become of an error is one int: these flags, then one bit per open end.
_CAUGHT, _CALLER, _HANDLING, _FIRST_END = 1, 2, 4, 3

_FAMILIES = {"python": "python", "go": "go", "javascript": "js", "typescript": "js", "tsx": "js"}
_OUTCOMES = {"resolved", "ambiguous", "external", "unresolved"}
_FATES = {None, "caught", "ignored", "stops", "unclear"}
_CONSTRUCTORS = {"__init__", "constructor"}

# The standard library packages that reach outside the process; no other one is a dependency's client.
_REACHES_OUTSIDE = {
    "go": {"net", "net/http", "net/smtp", "net/rpc", "database/sql", "crypto/tls", "os/exec"},
    "python": {"socket", "ssl", "http.client", "urllib.request", "xmlrpc.client", "sqlite3", "subprocess"}
    | {"smtplib", "imaplib", "poplib", "ftplib"},
    "js": {"node:http", "node:https", "node:http2", "node:net", "node:tls", "node:dgram", "node:dns"}
    | {"node:child_process"}
    | {f"<global>.{name}" for name in ("fetch", "XMLHttpRequest", "WebSocket", "EventSource")},
}

_TEXT, _INT, _OPTIONAL_TEXT = (str,), (int,), (str, type(None))
_COLUMNS = {
    "definitions": (_INT, _TEXT, _TEXT, _TEXT, _TEXT, _INT, _INT),
    "calls": (_INT, _INT, _TEXT, _INT, _INT, _OPTIONAL_TEXT, _TEXT, _OPTIONAL_TEXT),
    "call_targets": (_INT, _INT),
    "call_facts": (_INT, _OPTIONAL_TEXT, _OPTIONAL_TEXT, (int, type(None))),
}


class _Definition(NamedTuple):
    family: str
    kind: str
    name: str
    file: str
    line: int


class _Call(NamedTuple):
    id: int
    caller: int
    file: str
    line: int
    callee: str | None
    outcome: str
    package: str | None
    fate: str | None
    fate_line: int | None


def _at(call: _Call) -> tuple[str, int, int]:
    return call.file, call.line, call.id


def _bad(what: str) -> EvidenceError:
    return EvidenceError(f"the run's call graph holds {what}; start a new run")


def _rows(tables: dict, name: str) -> list[tuple]:
    types = _COLUMNS[name]
    for row in tables[name]:
        if len(row) != len(types) or any(type(cell) not in kinds for cell, kinds in zip(row, types, strict=True)):
            raise _bad(f"a row of {name} of the wrong type")
    return tables[name]


def _load(tables: dict, scan_root) -> tuple[dict[int, _Definition], list[_Call], dict[int, list[int]]]:
    """The definitions, the calls in first-party files and each call's targets."""
    definitions = {}
    for number, language, kind, name, file, line, _ in _rows(tables, "definitions"):
        if language not in _FAMILIES:
            raise _bad("an unknown language")
        definitions[number] = _Definition(_FAMILIES[language], kind, name, file, line)
    facts = {}
    for number, package, fate, line in _rows(tables, "call_facts"):
        if fate not in _FATES or (fate and line is None):
            raise _bad("an unknown fate, or a fate without a line")
        facts[number] = package, fate, line
    targets = defaultdict(list)
    for number, target in _rows(tables, "call_targets"):
        if target not in definitions:
            raise _bad("a target that is no definition")
        targets[number].append(target)
    first_party, calls = {}, []
    for number, caller, file, line, _, callee, outcome, _ in _rows(tables, "calls"):
        if outcome not in _OUTCOMES or caller not in definitions:
            raise _bad("a call with an unknown outcome or caller")
        if file not in first_party:
            if PurePosixPath(file).is_absolute() or ".." in PurePosixPath(file).parts or "\0" in file:
                raise _bad("a file that is not a path in the repository")
            first_party[file] = classify_path(scan_root, file) == "first-party"
        if first_party[file]:
            calls.append(_Call(number, caller, file, line, callee, outcome, *facts.get(number, (None, None, None))))
    return definitions, calls, targets


def _called_as(definition: _Definition) -> str:
    """The name a call of the definition would use: of a constructor, the class's."""
    parts = definition.name.split(".")
    if definition.kind == "method" and len(parts) > 1 and parts[-1] in _CONSTRUCTORS:
        return parts[-2]
    return parts[-1]


class _Graph:
    """What becomes of an error that leaves each function, and the ways up to each open end."""

    def __init__(self, definitions, calls, targets):
        self.ends: dict[tuple[str, int], int] = {}  # (file, line) of an open end -> its bit
        self.tops = defaultdict(list)  # end -> the functions it is, as ones nothing calls
        self.stopped = defaultdict(list)  # end -> (call, function) where the call ignores or stops its error
        self.passed = defaultdict(list)  # caller -> (call, function): the function's error goes on to the caller
        self.above = defaultdict(list)  # function -> the callers its error goes on to
        incoming, below, unresolved = defaultdict(list), defaultdict(list), set()
        for call in calls:
            if call.outcome == "unresolved" and call.callee:
                unresolved.add((definitions[call.caller].family, call.callee))
            elif call.outcome in ("resolved", "ambiguous"):
                for target in targets.get(call.id, ()):
                    incoming[target].append(call)
                    below[call.caller].append(target)
        self.mask, roots = {}, []
        for number, definition in definitions.items():
            callers = incoming.get(number, ())
            named = (definition.family, _called_as(definition)) in unresolved
            mask = _CALLER if named else 0
            if definition.kind == "module" or not (callers or named):
                key = definition.file, definition.line
                mask |= self.end(key)
                self.tops[key].append(number)
            if named or not callers:
                roots.append(number)
            for call in callers:
                if call.fate == "caught":
                    mask |= _CAUGHT
                elif call.outcome == "ambiguous":
                    mask |= _CALLER
                elif call.fate in ("ignored", "stops"):
                    mask |= self.end((call.file, call.fate_line))
                    self.stopped[call.file, call.fate_line].append((call, number))
                elif call.fate == "unclear":
                    mask |= _HANDLING
                else:
                    self.passed[call.caller].append((call, number))
                    self.above[number].append(call.caller)
            self.mask[number] = mask
        entered = set(roots)
        while roots:
            for target in below.get(roots.pop(), ()):
                if target not in entered:
                    entered.add(target)
                    roots.append(target)
        for number in definitions.keys() - entered:  # in or under a cycle that no outside caller enters
            self.mask[number] |= _CALLER
        pending = list(definitions)
        while pending:
            caller = pending.pop()
            for _, number in self.passed.get(caller, ()):
                if (mask := self.mask[number] | self.mask[caller]) != self.mask[number]:
                    self.mask[number] = mask
                    pending.append(number)

    def end(self, key: tuple[str, int]) -> int:
        return 1 << self.ends.setdefault(key, _FIRST_END + len(self.ends))

    def ways(self, call: _Call) -> int:
        """What can become of the error of a call: by its own fate, else by that of the function it is in."""
        if call.fate is None:
            return self.mask[call.caller]
        if call.fate in ("ignored", "stops"):
            return self.end((call.file, call.fate_line))
        return _CAUGHT if call.fate == "caught" else _HANDLING

    def path(self, key, calls: list[_Call], relevant: set[int]) -> tuple[list[tuple[str, int]], str]:
        """(steps, kind) of the shortest way from one of ``calls`` to the end ``key``; ties go by file and line."""
        step = {number: None for number in self.tops.get(key, ()) if number in relevant}  # function -> (call, caller)
        frontier = list(step)
        seeds = [(number, call, None) for call, number in self.stopped.get(key, ())]
        while frontier or seeds:
            found = {}
            upward = [(number, call, above) for above in frontier for call, number in self.passed.get(above, ())]
            for number, call, above in seeds + upward:
                if number not in relevant or number in step:
                    continue
                if number not in found or _at(call) < _at(found[number][0]):
                    found[number] = call, above
            step.update(found)
            frontier, seeds = list(found), []
        paths = []
        for first in calls:
            steps, kind, number = [(first.file, first.line)], first.fate, first.caller
            if first.fate is None:
                if number not in step:
                    continue
                kind = "top"
                while step[number]:
                    call, number = step[number]
                    steps.append((call.file, call.line))
                    if number is None:
                        kind = call.fate
                        break
            if steps[-1] != key:
                steps.append(key)
            paths.append((len(steps), steps, first.id, kind))
        _, steps, _, kind = min(paths)
        return steps, kind


def _bits(mask: int):
    """The end bits set in ``mask``."""
    mask >>= _FIRST_END
    while mask:
        low = mask & -mask
        yield low.bit_length() - 1 + _FIRST_END
        mask ^= low


def _cites(dependency: dict) -> list[str]:
    cites = list(dependency.get("evidence", []))
    for used in (dependency.get("details") or {}).get("used_by", []):
        cites += used.get("evidence", [])
    return cites


def _reaches_outside(family: str, package: str) -> bool:
    if family == "go":
        standard = "." not in package.split("/")[0]
    elif family == "python":
        standard = package.split(".")[0] in sys.stdlib_module_names
    else:
        standard = package.startswith(("node:", "<global>."))
    return not standard or package in _REACHES_OUTSIDE[family]


def _packages(dependency, by_package, by_line, definitions) -> set[str]:
    library = (dependency.get("details") or {}).get("client_library")
    if isinstance(library, str) and (named := {p for p in by_package if f"{p}/".startswith(f"{library}/")}):
        return named
    found = set()
    for cite in _cites(dependency):
        if match := LINE_RE.fullmatch(cite):
            for call in by_line.get((match[1], int(match[2])), ()):
                if _reaches_outside(definitions[call.caller].family, call.package):
                    found.add(call.package)
    return found


def build_errors(synthesis: dict, worklist: dict, tables: dict, scan_root) -> list[dict]:
    """One entry per dependency of ``worklist``: its client packages, its calls in groups and their open paths."""
    definitions, calls, targets = _load(tables, scan_root)
    graph = _Graph(definitions, calls, targets)
    wanted = {item["dependency_id"] for item in worklist["items"]}
    dependencies = {
        dependency["id"]: dependency
        for category in synthesis["inventory"]["categories"].values()
        for dependency in category.get("dependencies", [])
        if dependency["id"] in wanted
    }
    by_package, by_line = defaultdict(list), defaultdict(list)
    for call in calls:
        if call.package:
            by_package[call.package].append(call)
            if call.outcome == "external":
                by_line[call.file, call.line].append(call)
    packages = {i: _packages(d, by_package, by_line, definitions) for i, d in dependencies.items()}
    files = {i: {LINE_RE.sub(r"\1", cite) for cite in _cites(d)} for i, d in dependencies.items()}
    sharers = defaultdict(list)
    for identifier, names in packages.items():
        for name in names:
            sharers[name].append(identifier)

    client, counts = {}, {}  # dependency id -> [(call, ways, shared)]; end bit -> the calls that reach it
    for identifier in sorted(dependencies):
        rows, count = [], defaultdict(int)
        for name in sorted(packages[identifier]):
            for call in by_package[name]:
                citing = [i for i in sharers[name] if call.file in files[i]]
                shared = len(sharers[name]) > 1 and len(citing) != 1
                if len(sharers[name]) > 1 and not shared and citing != [identifier]:
                    continue
                ways = 0 if shared else graph.ways(call)
                rows.append((call, ways, shared))
                for bit in _bits(ways):
                    count[bit] += 1
        client[identifier], counts[identifier] = rows, count

    ends = {bit: key for key, bit in graph.ends.items()}
    candidates = []  # (-calls, path id, dependency id, end bit)
    for identifier, count in counts.items():
        mine = sorted((-n, f"{identifier}/{ends[b][0]}:{ends[b][1]}", identifier, b) for b, n in count.items())
        candidates += mine[:PATHS_PER_DEPENDENCY]

    kept = defaultdict(dict)  # dependency id -> end bit -> path id
    for _, path, identifier, bit in sorted(candidates)[:PATHS_PER_RUN]:
        kept[identifier][bit] = path

    result = []
    for identifier in sorted(dependencies):
        rows = client[identifier]
        relevant = {call.caller for call, _, shared in rows if not shared and call.fate is None}
        pending = list(relevant)
        while pending:
            for caller in graph.above.get(pending.pop(), ()):
                if caller not in relevant:
                    relevant.add(caller)
                    pending.append(caller)
        paths = []
        for bit, path in kept[identifier].items():
            reaching = [call for call, ways, _ in rows if ways >> bit & 1]
            steps, kind = graph.path(ends[bit], reaching, relevant)
            paths.append({"id": path, "kind": kind, "steps": [f"{file}:{line}" for file, line in steps]})
        groups = defaultdict(int)
        for _, ways, shared in rows:
            ids = tuple(sorted(kept[identifier][b] for b in _bits(ways) if b in kept[identifier]))
            reason = None
            if shared:
                reason = "shared-package"
            elif ways & _CALLER:
                reason = "unclear-caller"
            elif ways & _HANDLING:
                reason = "unclear-handling"
            elif len(ids) < sum(1 for _ in _bits(ways)):
                reason = "limit"
            groups[ids, "not_determined" if reason else "caught", reason] += 1
        if not rows:
            groups[(), "not_determined", "no-client-call"] = 0
        result.append(
            {
                "dependency_id": identifier,
                "packages": sorted(packages[identifier]),
                "groups": [
                    {"calls": groups[key], "paths": list(key[0]), "rest": key[1], "reason": key[2]}
                    for key in sorted(groups, key=lambda k: (k[0], k[1], k[2] or ""))
                ],
                "paths": sorted(paths, key=lambda p: p["id"]),
            }
        )
    return result
