#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Render the run's synthesis and resilience contracts as the offline dependency HTML page.

Usage:
    uv run --script dependency_report.py --run RUN_ID

Reads the run's sealed synthesis.json and resilience.json, validates each against its schema and writes
dependencies.html in the run (path printed; a second run replaces it). Nothing is written into the target.
Exit 0 on success, 2 on any failure, reported as one {"error": ...} JSON object on stderr; an existing report
is then left untouched.
"""

import datetime
import json
import re
import sys
from pathlib import Path

from deppagelib.model import build_model
from reportlib.html import e
from reportlib.inputs import ReportInputError, require_valid
from reportlib.page import render_page

import contractrefs
import runfiles
from jsonargs import JsonErrorParser
from resiliencelib.modes import load_modes

REPORT_KEY = "dependencies.html"
ASSETS = Path(__file__).resolve().parent / "deppagelib"
VENDOR = ASSETS / "vendor"
# cytoscape first: cytoscape-dagre registers itself on the global it leaves.
LIBRARIES = ("cytoscape.min.js", "cytoscape-dagre.min.js")
LICENSES = ("LICENSE-cytoscape", "LICENSE-cytoscape-dagre", "LICENSE-dagre")
APP = ASSETS / "app.js"
FOOTER = "This report is only as free of secrets as the contracts it was made from."


KEY_HTML = "".join(
    f'<span><i class="pg {css}"></i>{label}</span>'
    for css, label in (
        ("ok", "Found"),
        ("part", "Partly found"),
        ("none", "Not found"),
        ("unk", "Could not check"),
        ("na", "Does not apply"),
    )
)


def _confidence(findings: dict) -> str:
    """The note on how many of the analysis's findings are low confidence; nothing when none are."""
    low, total = findings["low_confidence"], findings["total"]
    if not low:
        return ""
    return (
        f" {low} of the analysis's {total} findings {'is' if low == 1 else 'are'} low confidence: such a result rests "
        "on the model reading the code or on a doubtful match, not on a pattern the scan recognizes."
    )


def _sections(model: dict) -> list[tuple[str, str, str]]:
    """The (key, heading, body) of each section; app.js fills the containers."""
    name = e(model["system"]["name"])
    # A JSON block is data to the browser; with <, > and & escaped it cannot end its own element.
    data = json.dumps(model, separators=(",", ":"))
    data = data.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    licenses = "\n\n".join(f"{n}\n\n{(VENDOR / n).read_text(encoding='utf-8')}" for n in LICENSES)
    kinds = (
        f'<script type="application/json" id="data">{data}</script>'
        '<span id="__________cytoscape_stylesheet" hidden></span>'
        '<p class="sec-p">Every item in this report is one of these. Choose a type to list its items.</p>'
        '<div class="kinds" id="kindCards"></div>'
    )
    who = (
        f'<p class="sec-p">Each row is one part of {name}. Each number is how many conditions of that type the '
        "part relies on, directly or through something else it uses. Choose a number to list them.</p>"
        '<div class="tbl-scroll" id="whoBox" tabindex="0" role="region" aria-label="Who needs what">'
        '<table class="who" id="whoTable"></table></div>'
    )
    explore = (
        f'<p class="sec-p">Read the graph from left to right: the parts of {name}, then what they need, then what '
        "those need in turn. It starts with one closed box per group. Open a box to see what is inside, and choose "
        "any item or arrow to read about it.</p>"
        '<div class="stage" id="stage"><div class="filters">'
        '<div class="frow"><label>Group by <select id="fGroup"><option value="type">type</option>'
        '<option value="life">lifecycle</option><option value="parts">how many parts rely on it</option>'
        '<option value="prot">protection found</option></select></label>'
        '<span class="flab">Lifecycle</span><span class="frow" id="lifeBtns" role="group" aria-label="Lifecycle">'
        '</span></div><div class="frow" id="catBtns" role="group" aria-label="Type"></div>'
        '<div class="frow"><label>Used by <select id="fComp"></select></label>'
        '<label>Relied on by <select id="fParts"><option value="">any number of parts</option>'
        '<option value="1">one part only</option><option value="2">two or more parts</option>'
        '<option value="0">no part</option></select></label>'
        '<label>Protection <select id="fProt"><option value="">any</option>'
        '<option value="none">something not found</option><option value="partial">partly found at worst</option>'
        '<option value="unknown">could not check at worst</option><option value="found">all found</option>'
        '<option value="na">does not apply</option><optgroup label="Missing one kind">'
        '<option value="no:0">no time limits or retries</option><option value="no:1">no error handling</option>'
        '<option value="no:2">no logging or metrics</option><option value="no:3">no health check</option>'
        '<option value="no:4">no alarms</option></optgroup></select></label>'
        '<label><input type="checkbox" id="fWatch"> Can fail while running</label></div></div>'
        '<div class="gwrap"><div class="graph-box"><div id="cy" role="img"></div>'
        '<div class="gtools"><button class="gbtn" id="gOpen">Open every box</button>'
        '<button class="gbtn" id="gClose">Close everything</button><span class="sp"></span>'
        '<button class="gbtn" id="gIn" aria-label="Zoom in">+</button>'
        '<button class="gbtn" id="gOut" aria-label="Zoom out">&minus;</button>'
        '<button class="gbtn" id="gFit">Fit</button></div></div>'
        '<aside class="detail" id="detail" aria-label="About the selection" aria-live="polite" tabindex="-1" hidden>'
        '</aside></div><p class="ghint" id="openNote" hidden>An arrow to a box counts what is inside it. Choose a part '
        "or an item to see its own arrows. Libraries you open through a T are drawn as a tree.</p>"
        '<div class="keyrow"><span><svg width="26" height="10" aria-hidden="true"><line x1="0" y1="5" x2="20" y2="5" '
        'stroke="currentColor"/><path d="M20 1l6 4-6 4z" fill="currentColor"/></svg>needs</span>'
        '<span><svg width="26" height="10" aria-hidden="true"><line x1="0" y1="5" x2="26" y2="5" '
        'stroke="currentColor" stroke-dasharray="4 3"/></svg>two facts about the same thing</span>'
        "<span>A number on an arrow counts what the part relies on in that box</span>"
        "<span>T after a library: it needs other libraries. Click it to show them, click again to hide them.</span>"
        "<span>Dashed T: this report cannot see what the item depends on.</span>"
        "<span>Filled circle: a library used while running. Hollow circle: a library used only to build and test."
        "</span></div>"
        '<div class="keyrow"><span>A wheel is an item that can fail while running. Its five slices are the five '
        "kinds of protection, clockwise from the top in the order of the Protection table:</span>"
        f"{KEY_HTML}<span>The outline of a part or a closed box is the weakest result inside it, "
        "and the count beside it takes each item once per kind of protection that applies to it.</span></div>"
        '<p class="ghint">Drag to move. Click inside the graph, then scroll to zoom.</p></div>'
        '<div class="find"><h3>Find an item in a list</h3><p class="sec-p">Everything in the graph is also here. '
        "Choosing an item shows it in the graph and highlights how your code reaches it.</p></div>"
        '<input type="search" id="fQ" placeholder="Search by name, file or value" aria-label="Search">'
        '<div class="count" id="count" aria-live="polite"></div><div class="groups" id="list"></div>'
    )
    protect = (
        '<p class="sec-p">For everything that can fail while the app runs, the scan looked for five kinds of '
        "protection. Each row shows the weakest result beneath it, and how many of the items that kind applies to "
        "have that result. Open a row to find where it comes from.</p>"
        f'<div class="pkey">{KEY_HTML}</div><div class="ptree" id="protTree"></div>'
        '<p class="note">Not found means the scan did not see it in this repository. Alarms and dashboards that are '
        f"kept somewhere else will show as not found.{_confidence(model['findings'])}</p>"
    )
    watch = (
        '<p class="sec-p">A library that is built into the app cannot disappear after startup. A database, a '
        "credential or a memory limit can. These are the checks that must keep holding for each part to stay "
        "healthy.</p>"
        '<p class="note">This list comes from reading source code. It says what must hold, not whether it holds '
        "right now. Where it says no limit was found, the code may still have one that the scan did not "
        'recognize.</p><div id="watchList" class="groups"></div>'
    )
    gaps = (
        '<p class="sec-p">Where this report may be incomplete, and what it assumed without proof.</p>'
        '<div class="gaps" id="gapCols"></div>'
        '<details class="licenses"><summary>Licenses of the bundled libraries</summary>'
        f"<pre>{e(licenses)}</pre></details>"
    )
    return [
        ("kinds", "Eight types of condition", kinds),
        ("who", "Who needs what", who),
        ("explore", "Explore everything", explore),
        ("protect", "Protection found in the code", protect),
        ("watch", "What must stay true while the app runs", watch),
        ("gaps", "Gaps and open questions", gaps),
    ]


def _provenance(system: dict) -> str:
    ref = system["ref"]
    where = f"branch {ref['name']} at commit {ref['commit'][:7]}" if ref else "the working tree"
    date = datetime.datetime.strptime(system["run_id"][:8], "%Y%m%d")
    image = system.get("image")
    if image:
        where += f" and from the image {image['ref']} ({image['digest']})"
    untouched = "Nothing was started; the image was read" if image else "Nothing was started or contacted"
    return (
        f"Run {system['run_id']}. Read from the source code of {where}, {date:%B} {date.day}, {date.year}. "
        f"{untouched} to produce this report, so it describes what the code asks for, not "
        "whether those things are available right now."
    )


def page_html(model: dict) -> str:
    """The whole page for build_model's data: one file that makes no requests."""
    libraries = [re.sub(r"//# sourceMappingURL=\S+", "", (VENDOR / n).read_text(encoding="utf-8")) for n in LIBRARIES]
    system = model["system"]
    return render_page(
        title=f"What {system['name']} needs in order to run",
        eyebrow="Dependency report",
        intro=[*system["summary"], _provenance(system)],
        sections=_sections(model),
        footer=FOOTER,
        style=(ASSETS / "app.css").read_text(encoding="utf-8"),
        script="\n;\n".join([*libraries, APP.read_text(encoding="utf-8")]),
    )


def _contract(run: runfiles.Run, name: str) -> dict:
    """The run's sealed `name`.json, refused unless it is this run's and matches its schema."""
    data = runfiles.read_json(run, f"{name}.json")
    require_valid(name, data)
    return data


def main(argv: list[str] | None = None) -> int:
    parser = JsonErrorParser(prog="dependency_report.py", description=__doc__.splitlines()[0])
    parser.add_argument("--run", required=True, help="run id from `runfiles.py open`")
    args = parser.parse_args(argv)
    try:
        run = runfiles.load_run(args.run, script=__file__)
        synthesis = _contract(run, "synthesis")
        errors = contractrefs.package_graph_errors(synthesis)
        if errors:
            raise ReportInputError(f"synthesis.json: package_graph is inconsistent: {'; '.join(errors[:5])}")
        model = build_model(synthesis, _contract(run, "resilience"), load_modes())
        output = runfiles.write_text(run, REPORT_KEY, page_html(model))
    except (runfiles.RunFilesError, OSError, ValueError, RuntimeError) as exc:
        json.dump({"error": str(exc)}, sys.stderr)
        sys.stderr.write("\n")
        return 2
    print(f"Report saved: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
