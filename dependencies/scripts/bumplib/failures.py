"""Shared reporting of a failed tool run: a masked error tail and a stderr warning."""

import re
import sys


def mask(text: str) -> str:
    """`text` with the credential of any URL and any secret query value masked: text a
    tool printed (a mirror URL, a request line) may carry one."""
    text = re.sub(r"://[^/\s]*@", "://***@", str(text))
    return re.sub(r"(?i)([?&](?:token|access_token|key|password|secret)=)[^&\s\"']*", r"\1***", text)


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
