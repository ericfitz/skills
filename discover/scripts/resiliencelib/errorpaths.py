"""Where a failing dependency's error goes, from the synthesis and the call graph tables (#204).

For each run-time dependency: the calls into its client package, and every end of the call chains from them that no
handler in the syntax covers. Pure but for `classify_path`; it holds no verdict, which the model gives per path.
"""

import hashlib
import sys
from collections import defaultdict
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from watched import TooLarge, watched

from depscanlib.pathclass import classify_path
from resiliencelib.evidence import LINE_RE, EvidenceError

# shortcut: at most 150 open paths per dependency and 200 per run go to the model, those that can be uncaught or ignored
# first, the rest are "limit"; the most measured is 112 and 157 (tmi), so raise the limits when a repository needs more
PATHS_PER_DEPENDENCY = 150
PATHS_PER_RUN = 200

# What can become of an error is one int: these flags, then one bit per open end.
_CAUGHT, _CALLER, _HANDLING, _FIRST_END = 1, 2, 4, 3

_FAMILIES = {"python": "python", "go": "go", "javascript": "js", "typescript": "js"}
_OUTCOMES = {"resolved", "ambiguous", "external", "unresolved"}
_FATES = {None, "caught", "ignored", "named", "stops", "unclear"}
# the fates that end an open path, and its kind; `named` is a handler for some types, which the model reads
_ENDS = {"ignored": "ignored", "named": "handler", "stops": "stops"}
_CONSTRUCTORS = {"__init__", "constructor"}

# The categories whose records describe a service from another side: its port, its credential, its setting.
_OF_A_SERVICE = ("network", "security", "config")

# The standard library packages that reach outside the process; no other one is a dependency's client.
_REACHES_OUTSIDE = {
    "go": {"net", "net/http", "net/smtp", "net/rpc", "database/sql", "crypto/tls", "os/exec"},
    "python": {"socket", "ssl", "http.client", "urllib.request", "xmlrpc.client", "sqlite3", "subprocess"}
    | {"smtplib", "imaplib", "poplib", "ftplib"},
    "js": {"node:http", "node:https", "node:http2", "node:net", "node:tls", "node:dgram", "node:dns"}
    | {"node:child_process"}
    | {f"<global>.{name}" for name in ("fetch", "XMLHttpRequest", "WebSocket", "EventSource")},
}

# Methods that only text has: on what an outside call returned, one is no call into the client.
_OF_TEXT = {
    "python": frozenset(name for name in {*dir(str), *dir(bytes)} if not name.startswith("_"))
    - {"count", "decode", "encode", "find", "format", "index", "join", "replace", "translate"},
    "js": frozenset(["charAt", "charCodeAt", "endsWith", "includes", "localeCompare", "padEnd", "padStart", "split"])
    | {"startsWith", "substring", "toLowerCase", "toUpperCase", "trim", "trimEnd", "trimStart"},
}

_TEXT, _INT, _OPTIONAL_TEXT = (str,), (int,), (str, type(None))
_COLUMNS = {
    "definitions": (_INT, _TEXT, _TEXT, _TEXT, _TEXT, _INT, _INT),
    "calls": (_INT, _INT, _TEXT, _INT, _INT, _OPTIONAL_TEXT, _TEXT, _OPTIONAL_TEXT),
    "call_targets": (_INT, _INT),
    "call_facts": (_INT, _OPTIONAL_TEXT, _OPTIONAL_TEXT, (int, type(None))),
    "callbacks": (_INT, _INT),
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
    reason: str | None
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


def _load(tables: dict, scan_root) -> tuple[dict[int, _Definition], list[_Call], dict, dict]:
    """The definitions, the calls in first-party files, each call's targets and each call's callbacks."""
    definitions, inside = {}, set()  # the files that are paths in the repository
    for number, language, kind, name, file, line, _ in _rows(tables, "definitions"):
        if language not in _FAMILIES:
            raise _bad("an unknown language")
        if file not in inside:
            if PurePosixPath(file).is_absolute() or ".." in PurePosixPath(file).parts or "\0" in file:
                raise _bad("a file that is not a path in the repository")
            inside.add(file)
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
    callbacks = defaultdict(list)
    numbers = {row[0] for row in _rows(tables, "calls")}
    for definition, number in _rows(tables, "callbacks"):
        if definition not in definitions or number not in numbers:
            raise _bad("a callback of no definition or no call")
        callbacks[number].append(definition)
    first_party, calls = {}, []
    for number, caller, file, line, _, callee, outcome, reason in _rows(tables, "calls"):
        if outcome not in _OUTCOMES or caller not in definitions or file not in inside:
            raise _bad("a call with an unknown outcome, caller or file")
        if file not in first_party:
            first_party[file] = classify_path(scan_root, file) == "first-party"
        if first_party[file]:
            fact = facts.get(number, (None, None, None))
            calls.append(_Call(number, caller, file, line, callee, outcome, reason, *fact))
    return definitions, calls, targets, callbacks


def _called_as(definition: _Definition) -> set[str]:
    """The names a call of the definition would use: of a constructor, the class's, and a subclass's for its base's."""
    parts = definition.name.split(".")
    if definition.kind == "method" and len(parts) > 1 and parts[-1] in _CONSTRUCTORS:
        return {parts[-2], "__init__", "constructor", "super"}
    return {parts[-1]}


class _Graph:
    """What becomes of an error that leaves each function, and the ways up to each open end."""

    def __init__(self, definitions, calls, targets, callbacks):
        self.ends: dict[tuple, int] = {}  # (kind, file, line, function) of an open end -> its bit
        self.tops = {}  # end -> the function it is, as one nothing calls
        self.stopped = defaultdict(list)  # end -> (call, function, through) where the call drops or stops its error
        self.passed = defaultdict(list)  # caller -> (call, function, through): the error goes on to the caller
        incoming, below, unresolved = defaultdict(list), defaultdict(list), set()
        for call in calls:
            if call.outcome == "unresolved" and call.callee:
                unresolved.add((definitions[call.caller].family, call.callee))
            elif call.outcome in ("resolved", "ambiguous"):
                dispatch = call.outcome == "ambiguous" and call.reason == "dispatch"
                through = "interface" if dispatch else None
                followed = dispatch or call.outcome == "resolved"
                for target in targets.get(call.id, ()):
                    incoming[target].append((call, followed, through))
                    below[call.caller].append(target)
            for function in callbacks.get(call.id, ()):  # the call the function is written in gets its error
                incoming[function].append((call, True, "callback"))
                below[call.caller].append(function)
        self.mask, roots = {}, []
        for number, definition in definitions.items():
            callers = incoming.get(number, ())
            named = any((definition.family, name) in unresolved for name in _called_as(definition))
            mask = _CALLER if named else 0
            if definition.kind == "module" or not (callers or named):
                key = "top", definition.file, definition.line, number
                mask |= self.end(key)
                self.tops[key] = number
            if named or not callers:
                roots.append(number)
            for call, followed, through in callers:
                if call.fate == "caught":  # beyond a callback, the helper may have swallowed it
                    mask |= _CALLER if through == "callback" else _CAUGHT
                elif not followed:
                    mask |= _CALLER
                elif call.fate in _ENDS:
                    key = _ENDS[call.fate], call.file, call.fate_line, call.caller
                    mask |= self.end(key)
                    self.stopped[key].append((call, number, through))
                elif call.fate == "unclear":
                    mask |= _HANDLING
                else:
                    self.passed[call.caller].append((call, number, through))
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
            for _, number, through in self.passed.get(caller, ()):
                above = self.mask[caller]
                if through == "callback" and above & _CAUGHT:
                    above = above & ~_CAUGHT | _CALLER
                if (mask := self.mask[number] | above) != self.mask[number]:
                    self.mask[number] = mask
                    pending.append(number)

    def end(self, key: tuple) -> int:
        return 1 << self.ends.setdefault(key, _FIRST_END + len(self.ends))

    def ways(self, call: _Call) -> int:
        """What can become of the error of a call: by its own fate, else by that of the function it is in."""
        if call.fate is None:
            return self.mask[call.caller]
        if call.fate in _ENDS:
            return self.end((_ENDS[call.fate], call.file, call.fate_line, call.caller))
        return _CAUGHT if call.fate == "caught" else _HANDLING

    def through(self, key: tuple, calls: list[_Call]) -> list[str]:
        """What any way from one of ``calls`` to the end ``key`` goes through, not only the shortest."""
        stopped = [(number, through) for _, number, through in self.stopped.get(key, ())]
        below = {number for number, _ in stopped} | ({self.tops[key]} if key in self.tops else set())
        above, pending = defaultdict(list), list(below)  # the edges that lead to the end
        while pending:
            caller = pending.pop()
            for _, number, through in self.passed.get(caller, ()):
                above[number].append((caller, through))
                if number not in below:
                    below.add(number)
                    pending.append(number)
        reached = {call.caller for call in calls if call.fate is None} & below
        pending, found = list(reached), set()
        while pending:
            for caller, through in above.get(pending.pop(), ()):
                found.add(through)
                if caller not in reached:
                    reached.add(caller)
                    pending.append(caller)
        found.update(through for number, through in stopped if number in reached)
        return sorted(found - {None})

    def path(self, key: tuple, calls: list[_Call]) -> list[tuple[str, int]]:
        """The steps of the shortest way from one of ``calls`` to the end ``key``; ties go by file and line."""
        step = {self.tops[key]: None} if key in self.tops else {}  # function -> (call, caller)
        frontier = list(step)
        seeds = [(number, call, None) for call, number, _ in self.stopped.get(key, ())]
        wanted = {call.caller for call in calls if call.fate is None}
        while (frontier or seeds) and not wanted & step.keys():
            found = {}
            upward = [(number, call, above) for above in frontier for call, number, _ in self.passed.get(above, ())]
            for number, call, above in seeds + upward:
                if number not in step and (number not in found or _at(call) < _at(found[number][0])):
                    found[number] = call, above
            step.update(found)
            frontier, seeds = list(found), []
        paths = []
        for first in calls:
            steps, number = [(first.file, first.line)], first.caller
            if first.fate is None:
                if number not in step:
                    continue
                while step[number]:
                    call, number = step[number]
                    steps.append((call.file, call.line))
                    if number is None:
                        break
            if steps[-1] != key[1:3]:
                steps.append(key[1:3])
            paths.append((len(steps), steps, first.id))
        return min(paths)[1]


def _bits(mask: int):
    """The end bits set in ``mask``."""
    mask >>= _FIRST_END
    while mask:
        low = mask & -mask
        yield low.bit_length() - 1 + _FIRST_END
        mask ^= low


def _alike(ends: dict[int, tuple], definitions: dict, scan_root) -> dict[int, tuple]:
    """Each end -> a key that it shares with the same end in the copies of its file."""
    first, content = {}, {}  # file -> its lowest definition id, and a digest of what it holds
    for number, definition in definitions.items():
        first[definition.file] = min(number, first.get(definition.file, number))
    for file in {file for _, file, _, _ in ends.values()}:
        try:
            content[file] = hashlib.sha256((Path(scan_root) / file).read_bytes()).digest()
        except OSError:
            content[file] = file
    return {bit: (kind, content[file], line, at - first[file]) for bit, (kind, file, line, at) in ends.items()}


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
    if isinstance(library, str):
        named = {p for p in by_package if f"{p}/".startswith(f"{library}/")}
        named |= {  # in Python a submodule continues it too
            p
            for p, made in by_package.items()
            if p.startswith(f"{library}.") and definitions[made[0].caller].family == "python"
        }
        if named:
            return named
    found = set()
    for cite in _cites(dependency):
        if match := LINE_RE.fullmatch(cite):
            for call in by_line.get((match[1], int(match[2])), ()):
                if _reaches_outside(definitions[call.caller].family, call.package):
                    found.add(call.package)
    return found


def _leave_to_services(synthesis: dict, worklist: dict, packages: dict[str, set[str]]) -> dict[tuple[str, str], set]:
    """Take from each record's ``packages`` those that a service related to it, either way, has too; (service id,
    package) -> the records it was taken from."""
    category_of = {item["dependency_id"]: item["category"] for item in worklist["items"]}
    taken = defaultdict(set)
    for edge in synthesis["graph"]["edges"]:
        if edge["kind"] == "relates_to":
            for record, service in ((edge["from"], edge["to"]), (edge["to"], edge["from"])):
                if category_of.get(record) in _OF_A_SERVICE and category_of.get(service) == "service":
                    for name in packages[record] & packages[service]:
                        taken[service, name].add(record)
    for (_, name), records in taken.items():
        for record in records:
            packages[record].discard(name)
    return taken


def build_errors(synthesis: dict, worklist: dict, tables: dict, scan_root) -> list[dict]:
    """`_build_errors`, stopped when it takes too long or too much memory."""
    try:
        with watched("following the errors"):
            return _build_errors(synthesis, worklist, tables, scan_root)
    except TooLarge as exc:
        raise EvidenceError(str(exc)) from exc


def _build_errors(synthesis: dict, worklist: dict, tables: dict, scan_root) -> list[dict]:
    """One entry per dependency of ``worklist``: its client packages, its calls in groups and their open paths."""
    definitions, calls, targets, callbacks = _load(tables, scan_root)
    graph = _Graph(definitions, calls, targets, callbacks)
    wanted = {item["dependency_id"] for item in worklist["items"]}
    dependencies = {
        dependency["id"]: dependency
        for category in synthesis["inventory"]["categories"].values()
        for dependency in category.get("dependencies", [])
        if dependency["id"] in wanted
    }
    by_package, by_line = defaultdict(list), defaultdict(list)
    for call in calls:
        # a method on what an outside call returned, or on a value declared to be of an outside type
        method = call.reason in ("no-such-name", "declared")
        of_text = method and call.callee in _OF_TEXT.get(definitions[call.caller].family, ())
        if call.package and not of_text:
            by_package[call.package].append(call)
            if call.outcome == "external":
                by_line[call.file, call.line].append(call)
    packages = {i: _packages(d, by_package, by_line, definitions) for i, d in dependencies.items()}
    taken = _leave_to_services(synthesis, worklist, packages)
    counted_at = defaultdict(set)
    for (service, _), records in taken.items():
        for record in records:
            counted_at[record].add(service)
    files = {i: {LINE_RE.sub(r"\1", cite) for cite in _cites(d)} for i, d in dependencies.items()}
    sharers, cited = defaultdict(list), {}  # cited: (dependency id, package) -> files, a service's with its records'
    for identifier, names in packages.items():
        for name in names:
            sharers[name].append(identifier)
            cited[identifier, name] = files[identifier].union(*(files[r] for r in taken.get((identifier, name), ())))

    client = {}  # dependency id -> [(call, ways, whether the call is shared)]
    for identifier in sorted(dependencies):
        rows = client[identifier] = []
        for name in sorted(packages[identifier]):
            for call in by_package[name]:
                citing = [i for i in sharers[name] if call.file in cited[i, name]]
                shared = len(sharers[name]) > 1 and len(citing) != 1
                if len(sharers[name]) > 1 and not shared and citing != [identifier]:
                    continue
                rows.append((call, 0 if shared else graph.ways(call), shared))

    ends = {bit: key for key, bit in graph.ends.items()}
    alike = _alike(ends, definitions, scan_root)
    stands, counts = {}, {}  # dependency id -> {end -> the first of those alike that it reaches}, {such -> its calls}
    for identifier, rows in client.items():
        reached, first = {bit for _, ways, _ in rows for bit in _bits(ways)}, {}
        for bit in sorted(reached, key=ends.get):
            first.setdefault(alike[bit], bit)
        stands[identifier] = {bit: first[alike[bit]] for bit in reached}
        count = counts[identifier] = defaultdict(int)
        for _, ways, _ in rows:
            for bit in {stands[identifier][bit] for bit in _bits(ways)}:
                count[bit] += 1

    names, sharing = {}, defaultdict(int)  # end -> "kind:file:line", with ":2" and on for further ones on that line
    for key in sorted(graph.ends):
        sharing[key[:3]] += 1
        number = sharing[key[:3]]
        names[key] = f"{key[0]}:{key[1]}:{key[2]}" + (f":{number}" if number > 1 else "")
    candidates = []  # (a handler's, which is never uncaught; -calls, path id, dependency id, end bit)
    for identifier, count in counts.items():
        mine = sorted(
            (ends[b][0] == "handler", -n, f"{identifier}/{names[ends[b]]}", identifier, b) for b, n in count.items()
        )
        candidates += mine[:PATHS_PER_DEPENDENCY]

    kept = defaultdict(dict)  # dependency id -> end bit -> path id
    for *_, path, identifier, bit in sorted(candidates)[:PATHS_PER_RUN]:
        kept[identifier][bit] = path

    result = []
    for identifier in sorted(dependencies):
        rows = client[identifier]
        paths = []
        for bit, path in kept[identifier].items():
            reaching = [call for call, ways, _ in rows if ways >> bit & 1]
            steps = [f"{file}:{line}" for file, line in graph.path(ends[bit], reaching)]
            through = graph.through(ends[bit], reaching)
            paths.append({"id": path, "kind": ends[bit][0], "through": through, "steps": steps})
        groups = defaultdict(int)
        for _, ways, shared in rows:
            reached = {stands[identifier][bit] for bit in _bits(ways)}
            ids = tuple(sorted(kept[identifier][b] for b in reached if b in kept[identifier]))
            reason = None
            if shared:
                reason = "shared-package"
            elif ways & _CALLER:
                reason = "unclear-caller"
            elif ways & _HANDLING:
                reason = "unclear-handling"
            elif len(ids) < len(reached):
                reason = "limit"
            groups[ids, "not_determined" if reason else "caught", reason] += 1
        if not rows and identifier not in counted_at:
            groups[(), "not_determined", "no-client-call"] = 0
        entry = {
            "dependency_id": identifier,
            "packages": sorted(packages[identifier]),
            "groups": [
                {"calls": groups[key], "paths": list(key[0]), "rest": key[1], "reason": key[2]}
                for key in sorted(groups, key=lambda k: (k[0], k[1], k[2] or ""))
            ],
            "paths": sorted(paths, key=lambda p: p["id"]),
        }
        if identifier in counted_at:
            entry["counted_at"] = sorted(counted_at[identifier])
        result.append(entry)
    return result
