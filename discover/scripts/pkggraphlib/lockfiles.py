"""Exact package-to-package links, read from a lockfile itself: syft's are wrong for pnpm and npm, and count
Poetry's extras. Nothing is resolved or installed."""

import functools
import json
import posixpath
import re
import tomllib
from itertools import count
from typing import NamedTuple

Pin = tuple[str, str]  # (name, version), as the lockfile writes them

# A `key:` or `key: value` line of pnpm's regular YAML layout.
_YAML_KEY = re.compile(r"""( *)('[^']*'|"[^"]*"|[^\s'"].*?):(?: +(.*))?$""")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_WITH_EXTRAS = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*\[([^\]]*)\]")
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
    direct: dict[str, dict[str, Pin]]  # manifest path in the repo -> {declared name: what it resolved}
    own: frozenset[str]  # names of the repository's own workspace packages


def _manifest(lockfile: str, directory: str) -> str:
    return posixpath.normpath(posixpath.join(posixpath.dirname(lockfile), directory, "package.json"))


def _pnpm_pin(name: str, value: str) -> Pin:
    """The package a pnpm dependency line means; under an alias it reads `alias: real@version`."""
    version = value.partition("(")[0]
    at = version.find("@", 1)
    alias = at > 0 and ":" not in version[:at]  # not the `@` inside a URL
    pin = (version[:at], version[at + 1 :]) if alias else (name, version)
    _bounded(*pin)
    return pin


def _pnpm(path: str, text: str, project: str) -> Lock | None:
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
                _tally(collected)
                direct.setdefault(_manifest(path, importer), {})[name] = _pnpm_pin(name, value)
            case ["snapshots", snapshot, group, name] if group in _LINKED:
                if value.startswith("link:"):
                    own.add(name)
                    continue
                _tally(collected)
                links.add((snapshot, _pnpm_pin(name, value)))
    if version != "9.0" or not importers:
        return None
    return Lock(frozenset(links), direct, frozenset(own))


def _npm(path: str, text: str, project: str) -> Lock | None:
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
        # npm installs a peer beside its dependent; one that is not there is an optional peer nothing asked for.
        for group in (*(_LINKED if installed else _DIRECT), "peerDependencies"):
            for name in entry.get(group, {}):
                _bounded(name)
                _tally(collected)
                at = find(key, name)
                if at is None or packages[at].get("link"):
                    continue  # an optional dependency that was not installed, or the repository's own package
                if installed:
                    links.add((dependent, pin_of(at)))
                else:
                    direct.setdefault(_manifest(path, key), {})[name] = pin_of(at)
    return Lock(frozenset(links), direct, frozenset(own))


def _asked_extras(node):
    """Yield (name, extra) for every `name[extra]` requirement and `name = {extras = [...]}` entry under `node`."""
    if isinstance(node, dict):
        for name, spec in node.items():
            for entry in spec if isinstance(spec, list) else [spec]:
                if isinstance(entry, dict):
                    yield from ((name, extra) for extra in entry.get("extras") or [] if isinstance(extra, str))
            yield from _asked_extras(spec)
    elif isinstance(node, list):
        for entry in node:
            yield from _asked_extras(entry)
    elif isinstance(node, str) and len(node) <= _MAX_LENGTH and (found := _WITH_EXTRAS.match(node)):
        yield from ((found.group(1), extra.strip()) for extra in found.group(2).split(","))


def _poetry(path: str, text: str, project: str) -> Lock:
    data = tomllib.loads(text)
    data["metadata"]  # every poetry.lock has it
    packages = data.get("package", [])
    pins = {}  # name -> every version pinned
    for package in packages:
        _bounded(package["name"], package["version"])
        pins.setdefault(match_key("python", package["name"]), []).append((package["name"], package["version"]))
    # An optional dependency is needed only when the project or a package asks for an extra that names it.
    key = functools.partial(match_key, "python")
    try:
        asked = tomllib.loads(project)
    except (ValueError, RecursionError):
        asked = {}
    wanted = {(key(n), key(e)) for n, e in _asked_extras([asked, *(p.get("dependencies", {}) for p in packages)])}
    links = set()
    collected = count()
    for package in packages:
        extras = {
            key(found.group())
            for extra, names in package.get("extras", {}).items()
            if (key(package["name"]), key(extra)) in wanted
            for requirement in names
            if (found := _NAME.match(requirement))
        }
        for name, spec in package.get("dependencies", {}).items():
            entries = spec if isinstance(spec, list) else [spec]
            if all(isinstance(e, dict) and e.get("optional") for e in entries) and key(name) not in extras:
                continue
            for pin in pins.get(key(name), []):
                _tally(collected)
                links.add(((package["name"], package["version"]), pin))
    return Lock(frozenset(links), {}, frozenset())


_READERS = {"pnpm-lock.yaml": _pnpm, "package-lock.json": _npm, "poetry.lock": _poetry}
READS = frozenset(_READERS)


def parse_lock(path: str, text: str, project: str = "") -> Lock | None:
    """What the lockfile at `path` records, or None when its version is unsupported or it does not parse.

    `project` is the text of the pyproject.toml beside it, which says the extras a poetry.lock was asked for."""
    try:
        return _READERS[posixpath.basename(path)](path, text, project)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return None
