"""HTML building blocks for the chaos-plan report: escaping, pluralization, details, the page shell.

The plugin's own helpers; nothing here is imported from another plugin. Every plan-derived string must pass
through e() before it reaches markup, and no plan-derived string is ever placed in an attribute.
"""

import base64
import hashlib
from html import escape


def e(value: object) -> str:
    """Escape for text and attribute contexts; a bare carriage return becomes a character reference."""
    return escape(str(value), quote=True).replace("\r", "&#13;")


def plural(count: int, singular: str, plural_form: str | None = None) -> str:
    """'1 scenario', '2 scenarios', or '2 dependencies' given the irregular form."""
    word = singular if count == 1 else (plural_form if plural_form is not None else singular + "s")
    return f"{count} {word}"


def details(summary_html: str, body_html: str) -> str:
    return f'<details><summary>{summary_html}</summary><div class="detail-body">{body_html}</div></details>'


def _hash(text: str) -> str:
    return base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()


def page(*, title: str, intro: list[str], sections: list[tuple[str, str, str]], style: str) -> str:
    """Wrap (key, heading, body_html) sections in a script-free document with a hash-pinned CSP."""
    body = "".join(
        f'<section id="{e(key)}" aria-labelledby="heading-{e(key)}">'
        f'<h2 id="heading-{e(key)}">{e(heading)}</h2>{html}</section>'
        for key, heading, html in sections
    )
    navigation = "".join(f'<a href="#{e(key)}">{e(heading)}</a>' for key, heading, _ in sections)
    csp = f"default-src 'none'; style-src 'sha256-{_hash(style)}'; base-uri 'none'; form-action 'none'"
    paragraphs = "".join(f"<p>{e(line)}</p>" for line in intro)
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<meta http-equiv="Content-Security-Policy" content="{e(csp)}">'
        f"<title>{e(title)}</title><style>{style}</style></head><body>"
        f"<header><h1>{e(title)}</h1>{paragraphs}"
        f'<nav aria-label="Report sections">{navigation}</nav></header>'
        f"<main>{body}</main></body></html>"
    )
