"""Shared reporting of a failed tool run: a masked error tail and a stderr warning."""

import re
import sys

# `name=`, `name: ` or `"name": `; its quote is escaped when the JSON is itself inside a JSON string.
_ASSIGN = r"(?:\\*[\"'])?[ \t]*[:=][ \t]*"
# A name that ends in one of these holds a credential, also with a suffix (`password_hash`, `SECRET_KEY_BASE`,
# `API_KEY_STAGING`), or as a plural unless its value is a count or a version (`max_tokens: 4096`, the npm package
# `js-tokens`). Any case, except the bare `_KEY` of an environment variable.
_NAME = (
    r"(?:(?<!unexpected )(?<!jsonweb)token|token(?==)"
    r"|(?:api|access|secret|private|signing|encryption|auth|license)[_-]?key"
    r"|password|passwd|secret|_auth|(?-i:_KEY))"
    rf"(?:s(?!{_ASSIGN}(?:\\*[\"'])?[\^~<>=v]{{0,3}}\d+(?:\.\d+){{0,2}}(?:-(?:alpha|beta|rc)[\d.]{{0,10}})?"
    r",?(?:[\s\"'\\)\]}]|$)))?"
    r"(?:(?-i:(?:_[A-Z0-9]{1,20}){1,4})|[_-]?(?:base|value|hash|\d{1,3}))?"
)
# Any other key name; a cache key is not a credential.
_OTHER_KEY = r"(?<!cache)(?:[_-]key|(?<=[a-z0-9])(?-i:Key))"
# The `name=` that starts a cookie's value.
_PAIR = r"[\w$][\w.!#$%&*+^|~-]{0,200}="
# A header that holds a credential. `cookie` is also an npm package: only where the value starts as `name=`.
_HEADER = rf"(?:authorization|cookie(?={_ASSIGN}(?:\\*[\"'])?{_PAIR}))"
# The inside of a string whose opening quote is group 2, up to its own closing quote or the end of the line.
_STRING = r"(?:\\.|(?!\2)[^\\\r\n])+"

# Applied in order. No pattern may rescan far from each start: `mask` reads a tool's whole output.
# shortcut: these stay readable: a form split over lines, an unquoted value after its first space, a dotted token
# before a raw `/` in URL userinfo, a password that reads as a port and a path, an object that holds a `}` in a quoted
# value or a second level inside it, what follows the first inner `]` of a list, a `*_key` value that is short or has
# no digit, a key name that runs on (`stripekey`) or is only `key`, any `*cache_key`, a name and value pair other than
# the Authorization and Cookie headers, and a netrc password that is quoted with a space, has no other netrc word
# before it or belongs to the login `with`. An npm package named like a credential (`csrf-token`) is masked. Upgrade
# when a tool in the bump flow prints one.
_MASKS = [
    (re.compile(p), r)
    for p, r in (
        # URL userinfo; then userinfo with a raw `/` in its password, but not a port whose path has `/@scope` or `/@me`
        (r"://[^/\s]*@", "://***@"),
        (r"://[^/\s:@]*:(?!\d{1,5}(?:/[^\s\"@]{0,1000})?/@)[^\s\"@]{0,1000}@", "://***@"),
        # a token with a raw `/` and no colon: only where the first segment cannot be a host, nor the end a version
        (r"://(?!localhost/)[^/\s:@.\"']+/[^\s\"'@]{0,1000}(?<!/)@(?!\d+\.\d+\.\d+(?![\d.]))", "://***@"),
        # a list, whatever is in it
        (rf"(?i)((?:authorization|cookie|{_NAME})(?:\\*[\"'])?\s{{0,20}}[:=]\s{{0,20}})\[[^\]]{{0,4000}}", r"\1[***"),
        # an object that starts with a key, with at most one level inside it; `{noop}x` is an unquoted value, below
        (
            rf"(?i)({_NAME}(?:\\*[\"'])?\s{{0,20}}[:=]\s{{0,20}})\{{(?=\s{{0,200}}(?:\\*[\"']|[\w-]{{1,100}}\s{{0,20}}[:=]))"
            r"[^{}]{0,4000}(?:\{[^{}]{0,4000}\}[^{}]{0,4000}){0,20}\}(?![^\s,;)}\]\"'\\])",
            r'\1"***"',
        ),
        # an Authorization or Cookie header, unquoted to the end of the line; a quoted one is with the names below
        (rf"(?i)({_HEADER}{_ASSIGN})(?!\\*[\"'])[^\s\[][^\r\n]*", r"\1***"),
        # the same header as a name and value pair: `['Set-Cookie', 'sid=...']`
        (
            rf"(?i)([\"'](?:(?:proxy-)?authorization|(?:set-)?cookie(?=[\"'],\s{{0,20}}b?[\"']{_PAIR}))"
            rf"[\"'],\s{{0,20}}b?([\"'])){_STRING}",
            r"\1***",
        ),
        # netrc, on one line or several; not the prose `login with password failed`
        (r"(\b(?:machine|login|account)\s{1,20}(?!with\s)\S{1,200}\s{1,20}password\s{1,20})(?![:=])\S+", r"\1***"),
        (r"(?i)\b(bearer[ \t]+)[\w.~+/=-]{16,}", r"\1***"),
        # bare tokens by prefix: GitHub, npm, GitLab, PyPI
        (r"(?:gh[pousr]_|github_pat_|glpat-)[\w-]{16,}|npm_[A-Za-z0-9]{20,}|pypi-[\w-]{40,}", "***"),
        # a URL query parameter, which ends at `&`
        (rf"(?i)([?&](?:[\w.-]{{0,100}}(?:{_NAME}|signature)|key|sig)=)[^&\s\"']*", r"\1***"),
        # a quoted value: escaped, where a deeper escape does not end it, then plain
        (rf"(?i)((?:{_NAME}|{_HEADER}){_ASSIGN}(\\+[\"']))(?:(?!(?<!\\)\2)[^\r\n])+", r"\1***"),
        (rf"(?i)((?:{_NAME}|{_HEADER}){_ASSIGN}([\"'])){_STRING}", r"\1***"),
        # an unquoted value, unless it is masked already
        (
            rf"(?i)({_NAME}{_ASSIGN})(?!\*\*\*(?:[&\s\"'\\]|$))"
            r"(?:[^\s\"'\\]|\\(?!\\*[\"']))(?:[^\s\"'\\]|\\(?![\"']))*",
            r"\1***",
        ),
        # any other `*_key`, `*Key` or `--*-key`, where the value is long and has a digit: `sort_key: created_at` stays
        (
            rf"(?i)((?:{_OTHER_KEY}{_ASSIGN}|(?<![\w-])--[\w-]{{0,100}}{_OTHER_KEY}(?:[\"'],[ \t]*|[ \t]+))"
            r"(?:\\*[\"'])?)"
            r"(?=[^\s\"'\\]{0,200}\d)[^\s\"'\\]{16,}",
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
