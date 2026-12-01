"""The shared offline page shell: document skeleton, navigation and hash-pinned CSP."""

import base64
import hashlib

from .assets import SCRIPT, STYLE
from .html import e


def _hash(text: str) -> str:
    return base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()


def render_page(
    *,
    title: str,
    eyebrow: str,
    intro: list[str],
    sections: list[tuple[str, str, str]],
    footer: str,
    style: str = STYLE,
    script: str = SCRIPT,
) -> str:
    """Wrap (key, heading, body_html) sections in the page shell; CSP hashes cover the style and script passed."""
    body = "".join(
        f'<section id="{e(key)}" aria-labelledby="heading-{e(key)}">'
        f'<h2 id="heading-{e(key)}">{e(heading)}</h2>{html}</section>'
        for key, heading, html in sections
    )
    navigation = "".join(f'<a href="#{e(key)}">{e(heading)}</a>' for key, heading, _ in sections)
    csp = (
        f"default-src 'none'; style-src 'sha256-{_hash(style)}'; script-src 'sha256-{_hash(script)}'; "
        "connect-src 'none'; img-src 'none'; object-src 'none'; frame-src 'none'; "
        "base-uri 'none'; form-action 'none'"
    )
    paragraphs = "".join(f"<p>{e(line)}</p>" for line in intro)
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<meta http-equiv="Content-Security-Policy" content="{e(csp)}">'
        f"<title>{e(title)}</title><style>{style}</style></head><body>"
        '<a class="skip" href="#main">Skip to report</a>'
        f'<header><div class="eyebrow">{e(eyebrow)}</div><h1>{e(title)}</h1>'
        f"{paragraphs}"
        f'<nav aria-label="Report sections">{navigation}</nav></header>'
        f'<main id="main">{body}</main>'
        f"<footer>{e(footer)}</footer>"
        f"<script>{script}</script></body></html>"
    )
