"""Exact package-to-package links, read from a lockfile itself: syft's are wrong for pnpm and npm, and count
Poetry's extras. Nothing is resolved or installed."""

import json
import posixpath
import re
import tomllib
from typing import NamedTuple

Pin = tuple[str, str]  # (name, version), as the lockfile writes them

# A `key:` or `key: value` line of pnpm's regular YAML layout.
_YAML_KEY = re.compile(r"""( *)('[^']*'|"[^"]*"|[^\s'"].*?):(?: +(.*))?$""")
_DIRECT = ("dependencies", "devDependencies", "optionalDependencies")
_LINKED = ("dependencies", "optionalDependencies")


def match_key(ecosystem: str, name: str) -> str:
    """The form names are compared in: PEP 503 for Python, the name itself elsewhere."""
    return re.sub(r"[-_.]+", "-", name).lower() if ecosystem == "python" else name


class Lock(NamedTuple):
    links: frozenset[tuple[Pin, Pin]]  # (dependent, dependency)
    direct: dict[str, dict[str, str]]  # manifest path in the repo -> {name: resolved version}
    own: frozenset[str]  # names of the repository's own workspace packages


def _manifest(lockfile: str, directory: str) -> str:
    return posixpath.normpath(posixpath.join(posixpath.dirname(lockfile), directory, "package.json"))


def _pnpm(path: str, text: str) -> Lock | None:
    links, direct, own = set(), {}, set()
    keys = []  # the keys down to the current line
    version, importers = None, False
    for line in text.splitlines():
        if not line.strip() or line.startswith(("#", "---")):
            continue
        found = _YAML_KEY.match(line)
        if not found:
            if not line[0].isspace():
                raise ValueError("not pnpm's layout")  # a merge conflict marker, say
            continue
        indent, key, value = found.groups()
        del keys[len(indent) // 2 :]
        keys.append(key.strip("'\""))
        value = (value or "").strip().strip("'\"")
        match keys:
            case ["lockfileVersion"]:
                version = value
            case ["importers"]:
                importers = True
            case ["importers", importer, group, name, "version"] if group in _DIRECT:
                if value.startswith("link:"):
                    own.add(name)
                else:
                    direct.setdefault(_manifest(path, importer), {})[name] = value.partition("(")[0]
            case ["snapshots", snapshot, group, name] if group in _LINKED:
                if value.startswith("link:"):
                    own.add(name)
                else:
                    snapshot = snapshot.partition("(")[0]
                    at = snapshot.index("@", 1)  # a scoped name starts with one
                    links.add(((snapshot[:at], snapshot[at + 1 :]), (name, value.partition("(")[0])))
    if version != "9.0" or not importers:
        return None
    return Lock(frozenset(links), direct, frozenset(own))


def _npm(path: str, text: str) -> Lock | None:
    data = json.loads(text)
    if data["lockfileVersion"] not in (2, 3):
        return None
    packages = data["packages"]

    def name_of(key):
        return packages[key].get("name") or key.rpartition("node_modules/")[2]

    def find(key, name):
        """The entry `name` means to the entry at `key`, as Node looks it up."""
        while True:
            at = posixpath.join(key, "node_modules", name)
            if at in packages or not key:
                return at if at in packages else None
            key = key.rpartition("node_modules/")[0].rstrip("/")

    links, direct, own = set(), {}, set()
    for key, entry in packages.items():
        installed = "node_modules/" in key
        if entry.get("link"):
            own.add(name_of(key))
            continue
        for group in _LINKED if installed else _DIRECT:
            for name in entry.get(group, {}):
                at = find(key, name)
                if at is None or packages[at].get("link"):
                    continue  # an optional dependency that was not installed, or the repository's own package
                pin = (name_of(at), packages[at].get("version"))
                if installed:
                    links.add(((name_of(key), entry.get("version")), pin))
                else:
                    direct.setdefault(_manifest(path, key), {})[name] = pin[1]
    return Lock(frozenset(links), direct, frozenset(own))


def _poetry(path: str, text: str) -> Lock:
    data = tomllib.loads(text)
    data["metadata"]  # every poetry.lock has it
    packages = data.get("package", [])
    pins = {}  # name -> every version pinned
    for package in packages:
        pins.setdefault(match_key("python", package["name"]), []).append((package["name"], package["version"]))
    links = {
        ((package["name"], package["version"]), pin)
        for package in packages
        for name in package.get("dependencies", {})  # `extras` names what a package may need, not what it does
        for pin in pins.get(match_key("python", name), [])
    }
    return Lock(frozenset(links), {}, frozenset())


_READERS = {"pnpm-lock.yaml": _pnpm, "package-lock.json": _npm, "poetry.lock": _poetry}
READS = frozenset(_READERS)


def parse_lock(path: str, text: str) -> Lock | None:
    """What the lockfile at `path` records, or None when its version is unsupported or it does not parse."""
    try:
        return _READERS[posixpath.basename(path)](path, text)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return None
