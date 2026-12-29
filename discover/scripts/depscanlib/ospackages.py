"""The operating system packages each Dockerfile's RUN lines install.

The Dockerfile is read, never run, and it is untrusted: what is not plainly a
package name is reported as a gap, never guessed. A gap is only a file and a line:
the text there can hold a credential, so none of it enters the findings.
"""

# shortcut: a package installed and removed in the same RUN still counts; upgrade when a report
# misleads because of it.

import json
import re
from bisect import bisect_right
from itertools import pairwise
from pathlib import Path, PurePosixPath

from depscanlib.resources import _is_dockerfile_name
from pkggraphlib.packages import read_capped

_APT = ("install", "deb", {"-t", "--target-release", "-o", "-c"})
_APK = ("add", "apk", {"-t", "--virtual", "-X", "--repository", "-p", "--root"})
_RPM = (
    "install",
    "rpm",
    {
        "-c",
        "-x",
        "--exclude",
        "--repo",
        "--repoid",
        "--enablerepo",
        "--disablerepo",
        "--enableplugin",
        "--disableplugin",
        "--forcearch",
        "--installroot",
        "--releasever",
        "--setopt",
    },
)
INSTALLERS = {"apt-get": _APT, "apt": _APT, "apk": _APK} | dict.fromkeys(("dnf", "microdnf", "yum", "tdnf"), _RPM)

# An operator, or one shell word: quotes and substitutions keep their spaces.
_TOKEN = re.compile(
    r"""(?P<op>&>+|\d*[<>]+[&|]?|&&|\|\||[;|&()])|"""
    r"""(?:'[^']*'?|"(?:\\.|[^"\\])*"?|`[^`]*`?|\$\((?:[^()]|\([^()]*\))*\)?|\$\{[^}]*\}?|\\.|[^\s;|&<>()'"`\\])+"""
)
_PLAIN_WORD = re.compile(r"""[^\s"'`\[\],;|&()<>$]+""")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9+._-]*")
VERSION_CHARS = r"A-Za-z0-9.+~:_"  # and "-", which a character class takes last
_VERSION = re.compile(f"[{VERSION_CHARS}-]{{1,100}}")
_ARCH = re.compile(r":[a-z0-9-]+$")
_VARIABLE = re.compile(r"\$\{(\w+)(?::-([^}]*))?\}|\$(\w+)")  # ${NAME}, ${NAME:-default} and $NAME
_PRINTERS = {"echo", "printf"}
_KEYWORDS = {"then", "else", "do", "{", "!"}  # shell words that come before a command's first word
# shortcut: gaps past this many in one Dockerfile are dropped, upgrade when a real one reaches it.
MAX_GAPS = 1_000
# shortcut: packages past this many in one Dockerfile are dropped with a gap, upgrade when a real one reaches it.
MAX_PACKAGES = 5_000


def _mentions(text):
    return any(word.rsplit("/", 1)[-1] in INSTALLERS for word in _PLAIN_WORD.findall(text))


def _unquoted(word):
    return word.replace('"', "").replace("'", "")


def _tokens(text):
    """(operator or None, the token as written, offset) up to a shell comment."""
    for match in _TOKEN.finditer(text):
        if match.group().startswith("#"):
            return
        yield match.group("op"), match.group(), match.start()


def _instructions(text):
    """Yield (instruction, starts, tokens, heredoc body or None).

    starts is [(offset in the instruction, line number)] for each line joined into it.
    """
    lines = enumerate(text.removeprefix("\ufeff").splitlines(), start=1)
    parts, starts, length = [], [], 0
    for number, line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        continued = line.rstrip().endswith("\\")
        part = line.rstrip()[:-1] if continued else line
        starts.append((length, number))
        parts.append(part)
        length += len(part)
        if continued:
            continue
        yield _instruction("".join(parts), starts, lines)
        parts, starts, length = [], [], 0
    if parts:
        yield _instruction("".join(parts), starts, lines)


def _instruction(text, starts, lines):
    tokens = list(_tokens(text))
    body = None
    for (op, raw, start), (_, word, after) in pairwise(tokens):
        if op and op.lstrip("0123456789") == "<<" and after == start + len(raw):
            end = _unquoted(word.removeprefix("-"))
            body = body or []
            for _number, line in lines:  # consumes the document, so it is never read as instructions
                if line.strip() == end:
                    break
                body.append(line)
    return text, starts, tokens, None if body is None else "\n".join(body)


def _after_options(words, i, values):
    """The index of the first word from i that is neither an option nor an option's value."""
    while i < len(words) and words[i][1].startswith("-"):
        option = words[i][1]
        flag = option if option.startswith("--") else "-" + option[-1]  # -yt takes a value as -t does
        i += 2 if "=" not in option and flag in values else 1
    return i


def _installed(words):
    """(ecosystem, value options, the words after the verb) for a command that installs, else None.

    The ecosystem is None for an rpm group or module install, whose packages the command does not name.
    """
    i = 0
    while i < len(words):
        installer = INSTALLERS.get(words[i][1].rsplit("/", 1)[-1])
        i += 1
        if installer:
            verb, ecosystem, values = installer
            i = _after_options(words, i, values)  # never rescanned: the work stays linear
            if i >= len(words):  # an option may end the command without its value
                break
            if words[i][1] == verb:
                return ecosystem, values, words[i + 1 :]
            if ecosystem == "rpm":
                if words[i][1] in ("group", "module"):
                    i = _after_options(words, i + 1, values)
                    if i < len(words) and words[i][1] == verb:
                        return None, values, []
                elif words[i][1] == "groupinstall":
                    return None, values, []
    return None


def _split_version(word, ecosystem):
    if ecosystem == "rpm":
        return word, None
    name, *version = re.split("=~|~=|=|~" if ecosystem == "apk" else "=", word, maxsplit=1)
    if ecosystem == "deb":
        name = _ARCH.sub("", name)  # a URL or a path keeps its "/", so it is still no package name
    version = version[0] if version else ""
    return name, version if _VERSION.fullmatch(version) else None


def _scan_command(words, found, gap):
    """Add one command's packages to found as (name, version, ecosystem, offset); gap(offset) the rest."""
    first = next((word for _op, word, _start in words if word not in _KEYWORDS), "")
    if first.rsplit("/", 1)[-1] in _PRINTERS:
        return
    for _op, word, start in words:
        inner = _PLAIN_WORD.findall(word)
        if len(inner) > 1 and {"install", "add"} & set(inner) and _mentions(word):
            gap(start)  # an install inside a quoted string or a substitution
    installed = _installed(words)
    if not installed:
        return
    ecosystem, values, rest = installed
    if ecosystem is None:
        gap(words[0][2])
    i = _after_options(rest, 0, values)
    if i >= len(rest):  # the names come from elsewhere, such as xargs' input
        gap(words[0][2])
    while i < len(rest):
        _op, word, start = rest[i]
        name, version = _split_version(word, ecosystem)
        # apt's "name-" removes the package.
        removal = ecosystem == "deb" and word.endswith("-") and NAME.fullmatch(_split_version(word[:-1], "deb")[0])
        if word.endswith((".apk", ".rpm", ".deb")) or not NAME.fullmatch(name):
            gap(start)
        elif not removal:
            found.append((name, version, ecosystem, start))
        i = _after_options(rest, i + 1, values)


def _is_exec_form(text):
    try:
        return isinstance(json.loads(text), list)
    except (ValueError, RecursionError):
        return False


def _scan_dockerfile(text):
    """Return (packages, gaps) of one Dockerfile, without the file name."""
    stages, aliases = [], {}  # stages: (name, index of the stage it is built FROM or None)
    packages, gaps = [], {}  # gaps: the line numbers, each once
    defaults = {}  # of the ARGs before the first FROM, the only ones a FROM line sees
    for instruction, starts, tokens, body in _instructions(text):
        offsets = [offset for offset, _number in starts]

        def line(offset, offsets=offsets, starts=starts):
            return starts[bisect_right(offsets, offset) - 1][1]

        def gap(offset=0, line=line):
            if len(gaps) < MAX_GAPS:
                gaps[line(offset)] = None

        keyword = tokens[0][1].upper() if tokens else ""
        first = next((i for i in range(1, len(tokens)) if not tokens[i][1].startswith("--")), len(tokens))
        args = tokens[first:]
        if keyword == "ARG" and not stages:
            declared = (_unquoted(raw).partition("=") for _op, raw, _start in args)
            defaults |= {name: value for name, equals, value in declared if equals}
        if keyword == "FROM" and args:
            words = [_unquoted(raw) for _op, raw, _start in args]
            base = _VARIABLE.sub(lambda m, values=defaults: values.get(m[1] or m[3], m[2] or m[0]), words[0])
            name = words[2] if len(words) > 2 and words[1].upper() == "AS" else None
            label = name if name and NAME.fullmatch(name) else str(len(stages))
            stages.append((label, aliases.get(base.lower())))
            if name:
                aliases[name.lower()] = len(stages) - 1
        if keyword == "ONBUILD" and _mentions(instruction):
            gap()  # it runs in the builds of other images, so it is not listed as one of this image's packages
        if keyword != "RUN" or not args:
            continue
        exec_form = _is_exec_form(instruction[args[0][2] :])
        if exec_form or body is not None or not stages:
            if _mentions(instruction) or _mentions(body or ""):
                gap()
            continue
        command, found, target = [], [], False
        for op, raw, start in [*args, (";", ";", len(instruction))]:
            if op and ("<" in op or ">" in op):
                target = True  # the next word is the redirection's, and the command goes on after it
                continue
            if op:
                _scan_command(command, found, gap)
                command = []
            elif not target:
                command.append((op, _unquoted(raw), start))
            target = False
        stage = len(stages) - 1
        packages.extend((name, version, eco, stage, line(start)) for name, version, eco, start in found)

    if len(packages) > MAX_PACKAGES:
        gaps[packages[MAX_PACKAGES][-1]] = None
        del packages[MAX_PACKAGES:]
    shipped, stage = set(), len(stages) - 1 if stages else None
    while stage is not None:
        shipped.add(stage)
        stage = stages[stage][1]
    return [
        {
            "name": name,
            "version": version,
            "ecosystem": ecosystem,
            "stage": stages[stage][0],
            "lifecycle": "run" if stage in shipped else "build",
            "line": number,
        }
        for name, version, ecosystem, stage, number in packages
    ], [{"line": number} for number in sorted(gaps)]


def scan_os_packages(root, paths):
    """Return the os_packages and os_package_gaps findings of every Dockerfile in paths."""
    out = {"os_packages": [], "os_package_gaps": []}
    for path in sorted(paths):
        if not _is_dockerfile_name(PurePosixPath(path).name):
            continue
        text = read_capped(Path(root), path)
        if text is None:
            packages, gaps = [], [{"line": 1}]  # over MAX_BYTES, so not read
        else:
            packages, gaps = _scan_dockerfile(text)
        out["os_packages"].extend(record | {"file": path} for record in packages)
        out["os_package_gaps"].extend(record | {"file": path} for record in gaps)
    return out
