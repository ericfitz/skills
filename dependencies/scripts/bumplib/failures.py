"""Shared reporting of a failed tool run: a masked error tail and a stderr warning."""

import re
import sys

# A name that ends in one of these holds a credential. Any case, except the bare `_KEY` of an environment variable.
_NAME = (
    r"(?:(?<!unexpected )(?<!jsonweb)token|token(?==)|(?:api|access|secret|private|signing|encryption|auth)[_-]?key"
    r"|password|passwd|secret|_auth|(?-i:_KEY))"
)
# `name=`, `name: ` or `"name": `; its quote is escaped when the JSON is itself inside a JSON string.
_ASSIGN = r"(?:\\*[\"'])?[ \t]*[:=][ \t]*"
# The inside of a string whose opening quote is group 2, up to its own closing quote or the end of the line.
_STRING = r"(?:\\.|(?!\2)[^\\\r\n])+"

# Applied in order. No pattern may rescan far from each start: `mask` reads a tool's whole output.
# shortcut: these stay readable: a form split over lines, an unquoted value after its first space, a dotted token
# before a raw `/` in URL userinfo, and a password that reads as a port and a path; upgrade when a tool in the bump
# flow prints one.
_MASKS = [
    (re.compile(p), r)
    for p, r in (
        # URL userinfo; then userinfo with a raw `/` in its password, but not a port whose path has `/@scope` or `/@me`
        (r"://[^/\s]*@", "://***@"),
        (r"://[^/\s:@]*:(?!\d{1,5}(?:/[^\s\"@]{0,1000})?/@)[^\s\"@]{0,1000}@", "://***@"),
        # a token with a raw `/` and no colon: only where the first segment cannot be a host, nor the end a version
        (r"://(?!localhost/)[^/\s:@.\"']+/[^\s\"'@]{0,1000}(?<!/)@(?!\d+\.\d+\.\d+(?![\d.]))", "://***@"),
        # an Authorization header: a list, or unquoted to the end of the line; a quoted one is with the names below
        (r"(?i)(authorization(?:\\*[\"'])?\s{0,20}[:=]\s{0,20})\[[^\]]{0,4000}", r"\1[***"),
        (rf"(?i)(authorization{_ASSIGN})(?!\\*[\"'])[^\s\[][^\r\n]*", r"\1***"),
        (r"(?i)\b(bearer[ \t]+)[\w.~+/=-]{16,}", r"\1***"),
        # bare tokens by prefix: GitHub, npm, GitLab, PyPI
        (r"(?:gh[pousr]_|github_pat_|glpat-)[\w-]{16,}|npm_[A-Za-z0-9]{20,}|pypi-[\w-]{40,}", "***"),
        # a URL query parameter, which ends at `&`
        (rf"(?i)([?&](?:[\w.-]{{0,100}}(?:{_NAME}|signature)|key|sig)=)[^&\s\"']*", r"\1***"),
        # a quoted value: escaped, where a deeper escape does not end it, then plain
        (rf"(?i)((?:{_NAME}|authorization){_ASSIGN}(\\+[\"']))(?:(?!(?<!\\)\2)[^\r\n])+", r"\1***"),
        (rf"(?i)((?:{_NAME}|authorization){_ASSIGN}([\"'])){_STRING}", r"\1***"),
        # an unquoted value, unless it is masked already
        (
            rf"(?i)({_NAME}{_ASSIGN})(?!\*\*\*(?:[&\s\"'\\]|$))"
            r"(?:[^\s\"'\\]|\\(?!\\*[\"']))(?:[^\s\"'\\]|\\(?![\"']))*",
            r"\1***",
        ),
        # `--password value`, and an argument list's `'--password', 'value'`
        (rf"(?i)((?<![\w-])--[\w-]{{0,100}}{_NAME}(?:[\"'],[ \t]*|[ \t]+)([\"'])){_STRING}", r"\1***"),
        (rf"(?i)((?<![\w-])--[\w-]{{0,100}}{_NAME}[ \t]+)[^\s\"'-][^\s\"']*", r"\1***"),
    )
]


def mask(text: str) -> str:
    """`text` with every credential form in `_MASKS` masked: text a tool printed (a mirror
    URL, a request header, an npmrc line) may carry one."""
    text = str(text)
    for pattern, replacement in _MASKS:
        text = pattern.sub(replacement, text)
    return text


def error_tail(result, *, stdout_fallback: bool = True) -> str:
    """The last 300 characters of stderr (stdout when stderr is empty and
    `stdout_fallback` is true), masked. Masking runs before the cut, so a cut cannot
    split a credential out of the mask's reach."""
    text = result.stderr.strip()
    if not text and stdout_fallback:
        text = result.stdout.strip()
    return mask(text)[-300:]


def output_tail(result) -> str:
    """The last 4000 characters of stdout then stderr, masked before the cut: what a
    failed apply step or a validate step prints, whole enough to read the failure."""
    return mask(result.stdout + result.stderr)[-4000:]


def exit_note(result, tail: str | None = None) -> str:
    """`(exit N)`, then `: <tail>` only when there is a tail: the one exit format of every
    failure message. `tail` defaults to the result's masked error tail."""
    if tail is None:
        tail = error_tail(result)
    return f"(exit {result.returncode})" + (f": {tail}" if tail else "")


def warn(text: str) -> None:
    """One `warning: ` line on stderr; the verb's stdout contract is unchanged."""
    print(f"warning: {text}", file=sys.stderr)
