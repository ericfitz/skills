"""HTML helpers shared by the report renderers. Everything that reaches the page goes through `e`."""

from __future__ import annotations

import json
from html import escape


def e(value: object) -> str:
    return escape(str(value), quote=True).replace("\r", "&#13;")


def clip(text: str, limit: int) -> str:
    """text, or its first limit - 1 characters and an ellipsis when it is longer than limit. Not escaped."""
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


def details(summary_html: str, body_html: str, identifier: str | None = None) -> str:
    """A closed <details>. Both arguments are already-escaped HTML."""
    ident = f' id="{e(identifier)}"' if identifier else ""
    return f"<details{ident}><summary>{summary_html}</summary>{body_html}</details>"


def evidence_of(record: object) -> list[str]:
    """Evidence strings of a record: entries of `evidence` and `doc_evidence`; a dict entry contributes its site."""
    if not isinstance(record, dict):
        return []
    out: list[str] = []
    for key in ("evidence", "doc_evidence"):
        entries = record.get(key)
        for entry in entries if isinstance(entries, list) else []:
            if isinstance(entry, str):
                out.append(entry)
            elif isinstance(entry, dict) and isinstance(entry.get("site"), str):
                out.append(entry["site"])
    return out


class RawData:
    """The only place contract JSON, contract names, pointers and file:line evidence reach the page."""

    def control(self, record: object, contract: str, pointer: str, note: str | None = None) -> str:
        evidence = evidence_of(record)
        listing = (
            '<ul class="raw-evidence">' + "".join(f"<li>{e(item)}</li>" for item in evidence) + "</ul>"
            if evidence
            else ""
        )
        source = " · ".join(e(part) for part in (contract, pointer, note) if part is not None)
        body = json.dumps(record, indent=2, ensure_ascii=False, default=str)
        return (
            '<details class="raw"><summary>Raw data</summary><div class="raw-body">'
            f'<p class="raw-src">{source}</p>{listing}<pre>{e(body)}</pre></div></details>'
        )
