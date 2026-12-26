"""Exact package-to-package links, read from a lockfile itself: syft's are wrong for pnpm and npm, and count
Poetry's extras. Nothing is resolved or installed."""

import json
import posixpath
import re
import tomllib
from itertools import count
from typing import NamedTuple

Pin = tuple[str, str]  # (name, version), as the lockfile writes them

# A `key:` or `key: value` line of pnpm's regular YAML layout.
_YAML_KEY = re.compile(r"""( *)('[^']*'|"[^"]*"|[^\s'"].*?):(?: +(.*))?$""")
_DIRECT = ("dependencies", "devDependencies", "optionalDependencies")
_LINKED = ("dependencies", "optionalDependencies")

# shortcut: a longer name, version or npm key, or more dependencies than this, leaves the whole lockfile to syft,
# so a hostile one cannot hang the reader. Real ones reach 895 characters and a few thousand dependencies; raise
# these when a listed repo's lockfile is past one.
_MAX_LENGTH = 1000
_MAX_LINKS = 100_000


def _bounded(*texts):
    if any(isinstance(text, str) and len(text) > _MAX_LENGTH for text in texts):
        raise ValueError("a name, version or key is too long")


def _tally(collected: count):
    if next(collected) >= _MAX_LINKS:
        raise ValueError("too many dependencies")


def match_key(ecosystem: str, name: str) -> str:
    """The form names are compared in: PEP 503 for Python, the name itself elsewhere."""
    return re.sub(r"[-_.]+", "-", name).lower() if ecosystem == "python" else name


class Lock(NamedTuple):
    links: frozenset[tuple[Pin, Pin]]  # (dependent, dependency)
    direct: dict[str, dict[str, str]]  # manifest path in the repo -> {name: resolved version}
    own: frozenset[str]  # names of the repository's own workspace packages


def _manifest(lockfile: str, directory: str) -> str:
    return posixpath.normpath(posixpath.join(posixpath.dirname(lockfile), directory, "package.json"))


def _pnpm_pin(name: str, value: str) -> tuple[Pin, bool]:
    """(the package a pnpm dependency line means, whether it is under an alias): `alias: real@version`."""
    version = value.partition("(")[0]
    at = version.find("@", 1)
    alias = at > 0 and ":" not in version[:at]  # not the `@` inside a URL
    pin = (version[:at], version[at + 1 :]) if alias else (name, version)
    _bounded(*pin)
    return pin, alias


def _pnpm(path: str, text: str) -> Lock | None:
    links, direct, own = set(), {}, set()
    collected = count()
    keys = []  # the keys down to the current line; a snapshot's is its pin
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
        key = key.strip("'\"")
        # Split and measured once here: doing it on every line below would be quadratic in the key's length.
        if keys == ["snapshots"]:
            key = key.partition("(")[0]  # the peer suffix, which may be long
            at = key.index("@", 1)  # a scoped name starts with one
            key = (key[:at], key[at + 1 :])
            _bounded(*key)
        elif keys == ["importers"]:
            _bounded(key)
        keys.append(key)
        value = (value or "").strip().strip("'\"")
        match keys:
            case ["lockfileVersion"]:
                version = value
            case ["importers"]:
                importers = True
            case ["importers", importer, group, name, "version"] if group in _DIRECT:
                if value.startswith("link:"):
                    own.add(name)
                    continue
                pin, alias = _pnpm_pin(name, value)
                _tally(collected)
                # shortcut: `direct` maps a declared name to a version of that name, so an alias is left out of
                # it; carry the real name there when a listed repo imports an aliased package.
                if not alias:
                    direct.setdefault(_manifest(path, importer), {})[name] = pin[1]
            case ["snapshots", snapshot, group, name] if group in _LINKED:
                if value.startswith("link:"):
                    own.add(name)
                    continue
                pin, _ = _pnpm_pin(name, value)
                _tally(collected)
                links.add((snapshot, pin))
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

    def pin_of(key):
        pin = (name_of(key), packages[key].get("version"))
        _bounded(*pin)
        return pin

    _bounded(*packages)
    links, direct, own = set(), {}, set()
    collected = count()  # looked up, found or not: each lookup costs up to the key's depth
    for key, entry in packages.items():
        installed = "node_modules/" in key
        if entry.get("link"):
            own.add(name_of(key))
            continue
        dependent = pin_of(key) if installed else None
        for group in _LINKED if installed else _DIRECT:
            for name in entry.get(group, {}):
                _bounded(name)
                _tally(collected)
                at = find(key, name)
                if at is None or packages[at].get("link"):
                    continue  # an optional dependency that was not installed, or the repository's own package
                if installed:
                    links.add((dependent, pin_of(at)))
                else:
                    direct.setdefault(_manifest(path, key), {})[name] = pin_of(at)[1]
    return Lock(frozenset(links), direct, frozenset(own))


def _poetry(path: str, text: str) -> Lock:
    data = tomllib.loads(text)
    data["metadata"]  # every poetry.lock has it
    packages = data.get("package", [])
    pins = {}  # name -> every version pinned
    for package in packages:
        _bounded(package["name"], package["version"])
        pins.setdefault(match_key("python", package["name"]), []).append((package["name"], package["version"]))
    links = set()
    collected = count()
    for package in packages:
        for name in package.get("dependencies", {}):  # `extras` names what a package may need, not what it does
            for pin in pins.get(match_key("python", name), []):
                _tally(collected)
                links.add(((package["name"], package["version"]), pin))
    return Lock(frozenset(links), {}, frozenset())


_READERS = {"pnpm-lock.yaml": _pnpm, "package-lock.json": _npm, "poetry.lock": _poetry}
READS = frozenset(_READERS)


def parse_lock(path: str, text: str) -> Lock | None:
    """What the lockfile at `path` records, or None when its version is unsupported or it does not parse."""
    try:
        return _READERS[posixpath.basename(path)](path, text)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return None
