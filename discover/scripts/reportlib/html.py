"""HTML and value-rendering helpers shared by the report renderers."""

import json
from html import escape

MISSING = object()


def e(value: object) -> str:
    return escape(str(value), quote=True).replace("\r", "&#13;")


def label(key: str) -> str:
    return key.replace("_", " ").capitalize()


def plain(value: object, limit: int = 170) -> str:
    if value is MISSING:
        return "not supplied"
    if value is None:
        return "null (recorded)"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        text = ", ".join(plain(item) for item in value) if value else "none recorded"
    elif isinstance(value, dict):
        text = json.dumps(value, ensure_ascii=False)
    else:
        text = str(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def value(value: object) -> str:
    return _render_value(value)


def _render_value(item: object) -> str:
    if item is MISSING:
        return '<span class="muted">not supplied</span>'
    if item is None:
        return '<span class="muted">null (recorded)</span>'
    if isinstance(item, dict):
        if not item:
            return '<span class="muted">empty object (recorded)</span>'
        return "<dl>" + "".join(f"<dt>{e(label(k))}</dt><dd>{_render_value(v)}</dd>" for k, v in item.items()) + "</dl>"
    if isinstance(item, list):
        if not item:
            return '<span class="muted">none recorded</span>'
        return "<ul>" + "".join(f"<li>{_render_value(entry)}</li>" for entry in item) + "</ul>"
    if isinstance(item, bool):
        return "true" if item else "false"
    return e(item)


def details(summary_html: str, body_html: str, identifier: str | None = None) -> str:
    """Build a <details> element.

    summary_html and body_html are trusted HTML: the caller escapes anything
    untrusted. identifier is plain text and is escaped here.
    """
    attribute = f' id="{e(identifier)}"' if identifier else ""
    return f'<details{attribute}><summary>{summary_html}</summary><div class="detail-body">{body_html}</div></details>'
