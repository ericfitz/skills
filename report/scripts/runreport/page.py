"""The page shell: head with a hash-pinned CSP, header band, section nav, sections and footer."""

from __future__ import annotations

import base64
import hashlib

from .assets import SCRIPT, STYLE
from .html import e


def _pin(text: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii") + "'"


def render_page(
    *,
    title: str,
    headline: str,
    lede: str,
    figures: list[tuple[str, str]],
    sections: list[tuple[str, str, str]],
    footer_html: str,
    lede_source: str = "template",
) -> str:
    """sections are (key, heading, body_html); the header band carries id="overview"."""
    csp = (
        f"default-src 'none'; style-src {_pin(STYLE)}; script-src {_pin(SCRIPT)}; "
        "img-src 'none'; base-uri 'none'; form-action 'none'"
    )
    figs = "".join(
        f'<div><div class="fig-n">{e(value)}</div><div class="fig-l">{e(label)}</div></div>' for label, value in figures
    )
    links = [("overview", "Overview")] + [(key, heading) for key, heading, _ in sections]
    nav = "".join(f'<a href="#{e(key)}">{e(heading)}</a>' for key, heading in links)
    body = "".join(
        f'<section class="band" id="{e(key)}"><div class="wrap"><div class="sec-h"><h2>{e(heading)}</h2></div>'
        f"{html}</div></section>"
        for key, heading, html in sections
    )
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<meta http-equiv="Content-Security-Policy" content="{e(csp)}">'
        f"<title>{e(title)}</title><style>{STYLE}</style></head><body>"
        f'<header class="band top" id="overview"><div class="wrap"><h1>{e(headline)}</h1>'
        f'<p class="lede" data-source="{e(lede_source)}">{e(lede)}</p><div class="figs">{figs}</div></div></header>'
        f'<nav class="nav" aria-label="Sections">{nav}</nav><main>{body}</main>'
        f'<footer class="band"><div class="wrap">{footer_html}</div></footer>'
        f"<script>{SCRIPT}</script></body></html>\n"
    )
