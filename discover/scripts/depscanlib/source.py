"""Source-literal extraction for Go, TypeScript/JavaScript, and Python.

Per D9 these ecosystems are the whole scope of env_refs and resilience_calls:
per-language literal matching does not generalise the way manifest detection
does. Every other language's source files are counted and reported in
coverage.skipped so the gap lands in the contract instead of vanishing.

dynamic_loads has its own language set (those four plus Java, Kotlin, C and
C++): it records only the callee name and its location, never the arguments.
Java, Kotlin, C and C++ files are matched for it alone and stay in skipped.

instrumentation_calls and fallback_calls are scanned by depscanlib/handling.py
in the same pass.
"""

import re
from collections import Counter

from repowalk import read_text

from depscanlib.handling import scan_handling_line

SOURCE_LANGUAGES = {
    ".go": "go",
    ".ts": "ts",
    ".tsx": "ts",
    ".js": "js",
    ".jsx": "js",
    ".mjs": "js",
    ".cjs": "js",
    ".py": "python",
    ".pyi": "python",
}

# Languages we can name but deliberately do not scan. Anything not listed
# here and not in SOURCE_LANGUAGES is not source, so it is not "skipped".
OTHER_LANGUAGES = {
    ".rs": "rust",
    ".java": "java",
    ".kt": "kotlin",
    ".rb": "ruby",
    ".php": "php",
    ".cs": "csharp",
    ".swift": "swift",
    ".scala": "scala",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".hpp": "cpp",
    ".ex": "elixir",
    ".exs": "elixir",
    ".erl": "erlang",
    ".dart": "dart",
    ".pl": "perl",
    ".lua": "lua",
    ".r": "r",
    ".m": "objc",
}

SKIP_REASON = "env_refs and resilience_calls scanning covers go, js, python, and ts only"

# raw text captured by the end-of-line resilience patterns is attacker/bundle
# controlled (a minified vendor file's single line can run tens of KB) — cap
# it so one match can't blow up the findings payload.
RAW_MAX_LEN = 200

# `raw` is cut before anything that is not the call: the first `;` (a following
# statement on the same line) and the language's line-comment marker. Both can
# carry a same-line secret that the end-of-line patterns would otherwise sweep
# into the scan index.
COMMENT_MARKERS = {"go": "//", "python": "#", "js": "//", "ts": "//"}


def _trim_raw(text, language):
    """Return the call text cut at `;` and the comment marker, then capped."""
    for marker in (";", COMMENT_MARKERS.get(language)):
        if marker:
            text = text.split(marker, 1)[0]
    return text.strip()[:RAW_MAX_LEN]


_IDENT = r"[A-Za-z_][A-Za-z0-9_]*"


def _extract_single(match):
    return [match.group(1)]


def _extract_destructured(match):
    """Pull every bound name out of a `{ A, B: renamed, C = default }` group.

    The env var name is what's destructured *from* process.env, i.e. the
    left side of a `:` rename or `=` default — not the local binding.
    """
    names = []
    for part in match.group(1).split(","):
        name = re.split(r"[:=]", part, maxsplit=1)[0].strip()
        if re.fullmatch(_IDENT, name):
            names.append(name)
    return names


ENV_PATTERNS = {
    "go": [
        (re.compile(r'os\.(?:Getenv|LookupEnv)\(\s*"([A-Za-z_][A-Za-z0-9_]*)"'), _extract_single),
    ],
    "python": [
        (re.compile(r'(?:os\.)?\benviron\[\s*["\']([A-Za-z_][A-Za-z0-9_]*)["\']'), _extract_single),
        (re.compile(r'(?:os\.)?\benviron\.get\(\s*["\']([A-Za-z_][A-Za-z0-9_]*)["\']'), _extract_single),
        (re.compile(r'os\.getenv\(\s*["\']([A-Za-z_][A-Za-z0-9_]*)["\']'), _extract_single),
    ],
    "js": [
        (re.compile(r"process\.env\.([A-Za-z_][A-Za-z0-9_]*)"), _extract_single),
        (re.compile(r"process\.env\?\.([A-Za-z_][A-Za-z0-9_]*)"), _extract_single),
        (re.compile(r'process\.env\[\s*["\']([A-Za-z_][A-Za-z0-9_]*)["\']'), _extract_single),
        (re.compile(r"\{\s*([^{}]+)\}\s*=\s*process\.env\b"), _extract_destructured),
    ],
}
ENV_PATTERNS["ts"] = ENV_PATTERNS["js"]

# (compiled pattern, kind). Documented for humans in
# references/resilience-signatures.md — keep the two in step.
RESILIENCE_PATTERNS = {
    "go": [
        (re.compile(r"context\.WithTimeout\([^)]*\)"), "timeout"),
        (re.compile(r"context\.WithDeadline\([^)]*\)"), "deadline"),
        (re.compile(r"\bTimeout:\s*[^,\n}]+"), "timeout"),
        (re.compile(r"\b(?:backoff|retry)\.[A-Za-z]+\([^)]*\)"), "retry"),
        (re.compile(r"\bgobreaker\b[^\n]*"), "circuit-breaker"),
    ],
    "python": [
        (re.compile(r"\btimeout\s*=(?!=)\s*[^,)\n]+"), "timeout"),
        (re.compile(r"@retry\b[^\n]*"), "retry"),
        (re.compile(r"\btenacity\b[^\n]*"), "retry"),
        (re.compile(r"\bpybreaker\b[^\n]*"), "circuit-breaker"),
    ],
    "js": [
        (re.compile(r"AbortSignal\.timeout\([^)]*\)"), "timeout"),
        (re.compile(r"\btimeout\s*:\s*[^,\n}]+"), "timeout"),
        (re.compile(r"\bp-retry\b[^\n]*"), "retry"),
        (re.compile(r"\bopossum\b[^\n]*"), "circuit-breaker"),
    ],
}
RESILIENCE_PATTERNS["ts"] = RESILIENCE_PATTERNS["js"]


# Bounded so a huge single line (minified code, an unterminated quote) costs a
# constant per call site: a literal or comment over the bound reads as computed.
_BOUND = "{0,512}"
_PLAIN_LITERAL = r"""(?:"[^"\n]""" + _BOUND + r""""|'[^'\n]""" + _BOUND + r"""'|`[^`$\n]""" + _BOUND + r"""`)"""


# A block comment before the literal (`import(/* webpackChunkName: "x" */ "./a")`)
# does not make the argument computed.
_LEADING_COMMENT = r"(?:/\*(?:(?!\*/).)" + _BOUND + r"\*/\s*)*"


def _computed_call(name):
    """`name(` whose argument is not one plain string literal on the same line."""
    return re.compile(r"(?<![.\w$])(" + name + r")\s*\((?!\s*" + _LEADING_COMMENT + _PLAIN_LITERAL + r"\s*\))\s*[^\s)]")


# (compiled pattern with one capture group for the callee, kind). Only the
# callee is recorded, never the argument text. Documented for humans in
# references/dynamic-loading-signatures.md — keep the two in step.
DYNAMIC_LOAD_PATTERNS = {
    "python": [
        (re.compile(r"(?<![.\w])(importlib\.import_module|__import__|import_module)\s*\("), "dynamic-import"),
        (re.compile(r"\b(CDLL|cdll\.LoadLibrary|windll\.LoadLibrary)\s*\("), "native-library"),
    ],
    "go": [(re.compile(r"\b(plugin\.Open)\s*\("), "native-library")],
    "js": [
        (_computed_call("require"), "dynamic-import"),
        (_computed_call("import"), "dynamic-import"),
        (re.compile(r"\b(process\.dlopen)\s*\("), "native-library"),
    ],
    "java": [
        (re.compile(r"\b(Class\.forName)\s*\("), "reflective-class"),
        (re.compile(r"\b(DriverManager\.(?:getConnection|registerDriver))\s*\("), "jdbc-driver"),
    ],
    "c": [(re.compile(r"\b(dlopen)\s*\("), "native-library")],
}
DYNAMIC_LOAD_PATTERNS["ts"] = DYNAMIC_LOAD_PATTERNS["js"]
DYNAMIC_LOAD_PATTERNS["kotlin"] = DYNAMIC_LOAD_PATTERNS["java"]
DYNAMIC_LOAD_PATTERNS["cpp"] = DYNAMIC_LOAD_PATTERNS["c"]


# Struct-tag config (`env:"NAME,required"`, `envconfig:"NAME"`). Prefix-built
# names (`os.Getenv(prefix + "_X")`) stay out of scope: not statically a literal.
GO_TAG_RE = re.compile(r'\b(env|envconfig):"([A-Za-z_][A-Za-z0-9_]*)')


def _suffix(path):
    dot = path.rfind(".")
    return path[dot:].lower() if dot > 0 else ""


# A string (one left open runs to the end of the line) or a comment marker. A `//` after `:` or a backslash is taken
# for a URL or a regex: a comment kept is a false match, which the skill checks, but a call dropped is a silent miss.
_STRING_OR_COMMENT = {
    marker: re.compile(r""""(?:\\.|[^"\\])*(?:"|$)|'(?:\\.|[^'\\])*(?:'|$)|`(?:\\.|[^`\\])*(?:`|$)|""" + comment)
    for marker, comment in (("#", "(#)"), ("//", r"(?<![:\\])(//)"))
}


def _comment_start(line, language):
    """Where the line's `#` or `//` comment starts, or its length."""
    tokens = _STRING_OR_COMMENT["#" if language == "python" else "//"].finditer(line)
    return next((token.start() for token in tokens if token.group(1)), len(line))


def _scan_dynamic_loads_line(path, language, number, line, out):
    comment = None
    for pattern, kind in DYNAMIC_LOAD_PATTERNS.get(language, []):
        for match in pattern.finditer(line):
            if comment is None:
                comment = _comment_start(line, language)
            if match.start() > comment:
                break
            out.append({"kind": kind, "call": match.group(1), "file": path, "line": number, "language": language})


def _scan_dynamic_loads(root, path, language, out):
    text = read_text(root, path)
    if not text:
        return
    for number, line in enumerate(text.splitlines(), start=1):
        _scan_dynamic_loads_line(path, language, number, line, out)


def _scan_file(root, path, language, env_out, resilience_out, dynamic_out, instrumentation_out, fallback_out):
    text = read_text(root, path)
    if not text:
        return
    for number, line in enumerate(text.splitlines(), start=1):
        _scan_dynamic_loads_line(path, language, number, line, dynamic_out)
        scan_handling_line(path, language, number, line, instrumentation_out, fallback_out)
        for pattern, extractor in ENV_PATTERNS.get(language, []):
            for match in pattern.finditer(line):
                for name in extractor(match):
                    env_out.append({"name": name, "file": path, "line": number})
        if language == "go":
            for match in GO_TAG_RE.finditer(line):
                env_out.append(
                    {
                        "name": match.group(2),
                        "file": path,
                        "line": number,
                        "mechanism": f"go-struct-tag:{match.group(1)}",
                    }
                )
        for pattern, kind in RESILIENCE_PATTERNS.get(language, []):
            for match in pattern.finditer(line):
                raw = _trim_raw(match.group(0), language)
                resilience_out.append({"kind": kind, "raw": raw, "file": path, "line": number, "language": language})


def scan_source(root, paths):
    """Return ({"env_refs", "resilience_calls", "dynamic_loads",
    "instrumentation_calls", "fallback_calls"}, skipped).

    skipped carries one record per out-of-scope language actually present,
    so each skill can turn it into a named assumption. A skipped language
    that has DYNAMIC_LOAD_PATTERNS is still matched for dynamic_loads only.
    """
    env_refs, resilience_calls, dynamic_loads = [], [], []
    instrumentation_calls, fallback_calls = [], []
    unscanned = Counter()

    for path in sorted(paths):
        suffix = _suffix(path)
        language = SOURCE_LANGUAGES.get(suffix)
        if language:
            _scan_file(
                root, path, language, env_refs, resilience_calls, dynamic_loads, instrumentation_calls, fallback_calls
            )
        elif suffix in OTHER_LANGUAGES:
            unscanned[OTHER_LANGUAGES[suffix]] += 1
            if OTHER_LANGUAGES[suffix] in DYNAMIC_LOAD_PATTERNS:
                _scan_dynamic_loads(root, path, OTHER_LANGUAGES[suffix], dynamic_loads)

    skipped = [
        {"reason": SKIP_REASON, "language": language, "count": count} for language, count in sorted(unscanned.items())
    ]
    return {
        "env_refs": env_refs,
        "resilience_calls": resilience_calls,
        "dynamic_loads": dynamic_loads,
        "instrumentation_calls": instrumentation_calls,
        "fallback_calls": fallback_calls,
    }, skipped
