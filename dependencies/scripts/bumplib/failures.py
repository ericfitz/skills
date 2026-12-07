"""Shared reporting of a failed tool run: a masked error tail and a stderr warning."""

import re
import sys


def error_tail(result, *, stdout_fallback: bool = True) -> str:
    """The last 300 characters of stderr (stdout when stderr is empty and
    `stdout_fallback` is true), with the credential of any URL masked: a
    database mirror URL may carry one."""
    text = result.stderr.strip()
    if not text and stdout_fallback:
        text = result.stdout.strip()
    text = re.sub(r"://[^/\s]*@", "://***@", text)
    text = re.sub(r"(?i)([?&](?:token|access_token|key|password|secret)=)[^&\s\"']*", r"\1***", text)
    return text[-300:]


def warn(text: str) -> None:
    """One `warning: ` line on stderr; the verb's stdout contract is unchanged."""
    print(f"warning: {text}", file=sys.stderr)
