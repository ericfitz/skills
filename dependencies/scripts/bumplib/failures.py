"""Shared reporting of a failed tool run: a masked error tail and a stderr warning."""

import re
import sys

# Applied in order. No pattern may rescan far from each start: `mask` reads a tool's whole output.
_MASKS = [
    (re.compile(p), r)
    for p, r in (
        # URL userinfo; then userinfo with a raw `/` in its password, but not `host:4873/@scope/pkg`
        (r"://[^/\s]*@", "://***@"),
        (r"://[^/\s:@]*:(?!\d{1,5}/@)[^\s\"@]{0,1000}@", "://***@"),
        # an Authorization header, to the end of its line or quoted string
        (r"(?i)(authorization[\"']?[ \t]*[:=][ \t]*[\"']?)[^\"'\r\n]+", r"\1***"),
        (r"(?i)\b(bearer[ \t]+)[\w.~+/=-]{16,}", r"\1***"),
        # bare tokens by prefix: GitHub, npm, GitLab, PyPI
        (r"(?:gh[pousr]_|github_pat_|glpat-)[\w-]{16,}|npm_[A-Za-z0-9]{20,}|pypi-[\w-]{40,}", "***"),
        # `name=value`, `name='value'` and `"name": "value"`, for any name ending in one of these
        (
            r"(?i)((?:[?&]key|token|api[_-]?key|password|passwd|secret|_auth)"
            r"(?:=[\"']?|[\"'][ \t]*:[ \t]*[\"']))[^&\s\"']*",
            r"\1***",
        ),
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
