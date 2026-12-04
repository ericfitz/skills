"""The shared report page shell and HTML helpers, plus a byte-identity pin on the profile report."""

import hashlib
import inspect
import json
import re
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "discover" / "scripts"
sys.path.insert(0, str(SCRIPTS))
from reportlib.assets import SCRIPT, STYLE
from reportlib.inputs import Artifact, ProfileBundle
from reportlib.render import render_report

PINNED_PROFILE_SHA256 = "e2e27603c450b77ca32a36f7709ff8ad1e85b43b4a4841b74419050d13ea9ad1"


def _artifact(name, data):
    text = json.dumps(data, ensure_ascii=False, indent=2)
    return Artifact(
        name, Path("/synthetic") / name, hashlib.sha256(text.encode()).hexdigest(), "application/json", text, data
    )


def _example_bundle():
    directory = SCRIPTS.parent / "references" / "contracts" / "examples"
    contracts = {}
    for name in ("stack", "docs", "journeys", "topology"):
        data = json.loads((directory / f"{name}.example.json").read_text())
        contracts[name] = _artifact(f"{name}.json", data)
    return ProfileBundle(contracts, [], [])


def _page(**overrides):
    from reportlib.page import render_page

    args = {
        "title": "T",
        "eyebrow": "Eye",
        "intro": ["one", "two"],
        "sections": [("a", "Alpha", "<p>A</p>"), ("b", "Beta", "<p>B</p>")],
        "footer": "foot",
    }
    args.update(overrides)
    return render_page(**args)


def test_profile_report_bytes_are_unchanged():
    digest = hashlib.sha256(render_report(_example_bundle()).encode()).hexdigest()
    assert digest == PINNED_PROFILE_SHA256


def test_render_page_shell():
    page = _page()
    assert page.startswith("<!doctype html>")
    assert page.count("<title>") == 1
    assert '<main id="main">' in page
    for key in ("a", "b"):
        assert f'<section id="{key}"' in page
        assert f'<a href="#{key}">' in page


def test_csp_hashes_follow_the_style_passed():
    default = _page()
    custom = _page(style=STYLE + ".x{}")
    pattern = r"style-src &#x27;sha256-([^&]+)&#x27;"
    assert re.search(pattern, default).group(1) != re.search(pattern, custom).group(1)
    assert f"<style>{STYLE}.x{{}}</style>" in custom


def test_title_and_intro_are_escaped():
    page = _page(title="<b>t</b>", intro=["<script>x</script>"])
    assert "<b>t</b>" not in page
    assert "&lt;b&gt;t&lt;/b&gt;" in page
    assert "<p>&lt;script&gt;x&lt;/script&gt;</p>" in page


def test_helpers_are_public():
    from reportlib.html import details, e

    assert e("<") == "&lt;"
    assert details("s", "b", "i") == '<details id="i"><summary>s</summary><div class="detail-body">b</div></details>'


def test_section_key_and_heading_are_escaped():
    page = _page(sections=[('k"><x', "<img src=x onerror=1>", "<p>B</p>")])
    assert "<img src=x onerror=1>" not in page
    assert '"><x' not in page
    assert "&lt;img src=x onerror=1&gt;" in page
    assert "k&quot;&gt;&lt;x" in page


def test_details_names_its_trusted_arguments_and_escapes_the_identifier():
    from reportlib.html import details

    assert list(inspect.signature(details).parameters) == ["summary_html", "body_html", "identifier"]
    assert details("<b>s</b>", "<p>b</p>", 'x"><y').startswith(
        '<details id="x&quot;&gt;&lt;y"><summary><b>s</b></summary>'
    )


def test_csp_hashes_follow_the_script_passed():
    default, custom = _page(), _page(script=SCRIPT + "//x")
    pattern = r"script-src &#x27;sha256-([^&]+)&#x27;"
    assert re.search(pattern, default).group(1) != re.search(pattern, custom).group(1)
    assert f"<script>{SCRIPT}//x</script>" in custom


def test_navigation_links_sit_in_the_nav_in_section_order():
    nav = re.search(r'<nav aria-label="Report sections">(.*?)</nav>', _page()).group(1)
    assert nav == '<a href="#a">Alpha</a><a href="#b">Beta</a>'
