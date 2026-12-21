"""PEP 440 version ordering with the standard library only.

`version_key` gives the same order as `packaging.version.Version` for every valid version:
epoch, release, pre-release (a/b/rc and their aliases), post-release (`.post1` and the
implicit `1.0-1`), dev-release (also on a pre or post release) and local version, with a
leading `v` allowed.
"""

import re

_VERSION = re.compile(
    r"""
    v?
    (?:(?P<epoch>[0-9]+)!)?
    (?P<release>[0-9]+(?:\.[0-9]+)*)
    (?P<pre>[-_.]?(?P<pre_l>alpha|a|beta|b|preview|pre|c|rc)[-_.]?(?P<pre_n>[0-9]+)?)?
    (?P<post>(?:-(?P<post_n1>[0-9]+))|(?:[-_.]?(?P<post_l>post|rev|r)[-_.]?(?P<post_n2>[0-9]+)?))?
    (?P<dev>[-_.]?(?P<dev_l>dev)[-_.]?(?P<dev_n>[0-9]+)?)?
    (?:\+(?P<local>[a-z0-9]+(?:[-_.][a-z0-9]+)*))?
    """,
    re.VERBOSE | re.IGNORECASE,
)
_PRE_RANK = {"a": 0, "alpha": 0, "b": 1, "beta": 1, "c": 2, "rc": 2, "pre": 2, "preview": 2}
# The release prefix alone, for `lenient`: `v1.0.0.build5` reads as 1.0.0.
_PREFIX = re.compile(r"v?(?:([0-9]+)!)?([0-9]+(?:\.[0-9]+)*)(?!!)", re.IGNORECASE)


def _key(epoch, release, pre, post, dev, local):
    parts = [int(n) for n in release.split(".")]
    while parts and parts[-1] == 0:
        parts.pop()
    return epoch, tuple(parts), pre, post, dev, local


def version_key(v: str, lenient: bool = False):
    """Sort key `(epoch, release, pre, post, dev, local)`, or None when `v` is no version.

    Trailing zeros of the release do not count (`1.0` equals `1.0.0`). With `lenient`, a
    string that has a valid release prefix but is not a full PEP 440 version (`1.0.0.build5`)
    reads as that release. Anything without a leading number stays None.
    """
    text = v.strip()
    m = _VERSION.fullmatch(text)
    if not m:
        p = _PREFIX.match(text) if lenient else None
        return _key(int(p.group(1) or 0), p.group(2), (2,), (0,), (1,), (0,)) if p else None
    pre_l, post_n = m["pre_l"], m["post_n1"] or m["post_n2"]
    # a dev release with no pre or post part sorts below the pre-releases
    no_pre = (0,) if m["dev"] and not m["post"] else (2,)
    pre = (1, _PRE_RANK[pre_l.lower()], int(m["pre_n"] or 0)) if pre_l else no_pre
    post = (1, int(post_n or 0)) if m["post"] else (0,)
    dev = (0, int(m["dev_n"] or 0)) if m["dev"] else (1,)
    local = (0,)
    if m["local"]:
        segs = re.split(r"[-_.]", m["local"].lower())
        local = (1, tuple((1, int(s), "") if s.isdecimal() else (0, 0, s) for s in segs))
    return _key(int(m["epoch"] or 0), m["release"], pre, post, dev, local)
