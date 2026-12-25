"""dependency_report.py: the offline dependency page, its command and its script in a real browser (#196)."""

import base64
import json
import re
import shutil
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

import pytest

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(TESTS.parent / "discover" / "scripts"))

import dependency_report
import resilience_fixtures
import runfiles
from runfiles_fixtures import install, new_run
from test_dependency_page_model import API, WEB, dep, edge, finding, model, synthesis

HOSTILE = '</script><img src=x onerror="window.pwned=1"><!--\u2028&'
SECRET_KINDS = ("secret", "permission", "role", "policy", "certificate-ref")


class Page(HTMLParser):
    """Every start tag with its attributes, and the text of each script element."""

    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.tags, self.scripts, self._script = [], [], False
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        if tag == "script":
            self._script = True
            self.scripts.append("")

    def handle_endtag(self, tag):
        if tag == "script":
            self._script = False

    def handle_data(self, data):
        if self._script:
            self.scripts[-1] += data


def system():
    """A small system with every shape the page draws: a related pair, two libraries, untied secrets of
    five kinds, a failed scan."""
    a, b, pg, cache, host = (
        "package:a@1.0.0",
        "package:b@1.0.0",
        "service:pg",
        "service:cache",
        "network:pg-host",
    )
    document = synthesis(
        dep(a, details={"version": "1.0.0", "direct": True}),
        dep(b, details={"version": "1.0.0", "direct": False}),
        dep(pg, on_path=["request"], details={"used_by": [{"component_id": API, "evidence": ["a:2"]}]}),
        dep(cache, on_path=["request"]),
        dep(host, on_path=["request"]),
        dep("config:MODE", on_path=["startup"], details={"mechanism": "env"}),
        *(dep(f"security:{k}", details={"kind": k}) for k in SECRET_KINDS),
        parts=(API, WEB),
        edges=[edge(API, a), edge(a, b), edge(API, pg), edge(pg, host, "relates_to"), edge(WEB, cache)],
    )
    document["inventory"]["categories"]["platform"] = {"status": "failed", "dependencies": []}
    document["system_summary"] = {"paragraphs": [f"Shop {HOSTILE}"], "evidence": ["README.md:1"]}
    document["inventory"]["categories"]["service"]["dependencies"][1]["name"] = HOSTILE
    data = model(
        document,
        finding("high_latency", "covered", ("timeout", "a:1"), item=pg),
        finding("high_latency", "gap", item=cache),
    )
    # The import site is the one of the route's first library, a, not of b.
    next(i for i in data["items"] if i["id"] == b)["imports"] = {"shown": ["server.js:1"], "total": 1}
    return data


def test_hostile_names_stay_inert_and_nothing_is_loaded():
    html = dependency_report.page_html(system())
    page = Page(html)
    assert len(page.scripts) == 2  # the data block and the page's own script
    data = json.loads(page.scripts[0])
    assert HOSTILE in [i["name"] for i in data["items"]]
    assert not set("<>&\u2028\u2029") & set(page.scripts[0])
    assert "<img" not in html.replace(page.scripts[1], "")
    assert not {"link", "img", "iframe", "object", "embed", "base"} & {tag for tag, _ in page.tags}
    assert not [a for _, a in page.tags if "src" in a or (a.get("href") or "#")[0] != "#"]
    assert "default-src 'none'" in next(a["content"] for _, a in page.tags if a.get("http-equiv"))
    assert "sourceMappingURL" not in page.scripts[1]


@pytest.fixture
def run(tmp_path):
    """A run holding the example synthesis and resilience contracts, sealed."""
    root = tmp_path / "repo"
    root.mkdir()
    run = new_run(root)
    install(run, "synthesis.json", resilience_fixtures.synthesis(root.resolve()))
    install(run, "resilience.json", resilience_fixtures.contract(root.resolve()))
    return run


def report(run):
    return run.directory / f"dependencies.{run.run_id}.html"


def invalid(run, key):
    path = runfiles.sealed_path(run, key)
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["contract_version"]
    path.chmod(0o600)
    path.write_text(json.dumps(data), encoding="utf-8")


def other_run(run, key):
    path = runfiles.sealed_path(run, key)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["run_id"] = "20261206T141503Z-3fa9c1"
    path.chmod(0o600)
    path.write_text(json.dumps(data), encoding="utf-8")


def missing(run, key):
    runfiles.sealed_path(run, key).unlink()


@pytest.mark.parametrize("key", ["synthesis.json", "resilience.json"])
@pytest.mark.parametrize("damage", [invalid, other_run, missing])
def test_a_bad_input_exits_2_and_leaves_the_earlier_report(run, capsys, key, damage):
    assert dependency_report.main(["--run", run.run_id]) == 0
    assert str(report(run)) in capsys.readouterr().out
    before = report(run).read_bytes()
    damage(run, key)
    assert dependency_report.main(["--run", run.run_id]) == 2
    assert key.removesuffix(".json") in json.loads(capsys.readouterr().err)["error"]
    assert report(run).read_bytes() == before


CHROME = next(
    filter(
        None,
        [
            shutil.which("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            shutil.which("google-chrome"),
            shutil.which("chromium"),
        ],
    ),
    None,
)

# Runs after the page's own script, uses the page as a reader would and writes what it saw.
DRIVER = r"""
;addEventListener("load", () => {
  const out = {}, click = s => document.querySelector(s).click(), text = s => document.querySelector(s).textContent;
  const choose = (s, v) => { const e = document.querySelector(s); e.value = v; e.dispatchEvent(new Event("change")); };
  try {
    out.lede = text(".lede");
    out.box = cy.getElementById("grp:service").data("label");
    out.failed = text('.kind[data-type="platform"] .kind-n');
    cy.getElementById("grp:service").emit("tap");
    out.opened = cy.getElementById("service:pg").length;
    click('#lifeBtns [data-v="startup"]');
    out.filtered = text("#count");
    click('#lifeBtns [data-v=""]');
    choose("#fGroup", "prot");
    out.pivot = cy.nodes('[t="type"]').map(n => n.data("g")).sort();
    choose("#fGroup", "type");
    out.rollup = document.querySelector("#protTree button.lvl0 [data-roll='0']").textContent;
    click('.row[data-id="package:b@1.0.0"]');
    out.route = text("#detail .pathline");
    out.highlighted = cy.edges(".path").length;
    out.zoom = cy.zoom();
    const v = cy.extent(), at = cy.nodes(".sel").position();
    out.inView = at.x > v.x1 && at.x < v.x2 && at.y > v.y1 && at.y < v.y2;
    click('.row[data-id="network:pg-host"]');
    out.related = text("#detail .pathline");
    out.both = cy.edges(".path").map(e => e.data("t")).sort();
    out.hostile = [...document.querySelectorAll(".row-name")].map(e => e.textContent);
    out.width = [document.documentElement.scrollWidth, innerWidth];
    out.secretKinds = document.querySelectorAll('.kind[data-type="security"] .kind-split > span').length;
    out.undefinedIn = [...D.parts, ...D.items].map(x => x.id).filter(id => { select(id); return text("#detail").includes("undefined"); });
    select("security:role");
    out.untied = text("#detail .d-say").split(" This report")[0];
    select("package:b@1.0.0");
    out.named = text("#detail").includes("a is named in server.js:1");
    cy.getElementById("grp:service").emit("tap");
    out.marked = document.querySelectorAll('.row[aria-current="true"]').length;
  } catch (e) { __seen.push("threw " + e.stack); }
  out.errors = __seen.concat(window.pwned ? ["hostile text ran"] : []);
  const pre = document.createElement("pre");
  pre.id = "RESULT";
  pre.textContent = btoa(encodeURIComponent(JSON.stringify(out)));
  document.body.append(pre);
});
"""
LISTENERS = (
    'const __seen = []; addEventListener("error", e => __seen.push("error " + e.message));'
    'addEventListener("securitypolicyviolation", e => __seen.push("policy " + e.violatedDirective));\n'
)


@pytest.mark.skipif(CHROME is None, reason="Chrome is not installed")
def test_the_page_works_in_a_browser(tmp_path, monkeypatch):
    app = tmp_path / "app.js"
    app.write_text(LISTENERS + dependency_report.APP.read_text(encoding="utf-8") + DRIVER, encoding="utf-8")
    monkeypatch.setattr(dependency_report, "APP", app)
    page = tmp_path / "page.html"
    page.write_text(dependency_report.page_html(system()), encoding="utf-8")
    command = [CHROME, "--headless", "--disable-gpu", "--no-first-run", "--window-size=500,900"]
    command += [f"--user-data-dir={tmp_path / 'profile'}", "--dump-dom", page.as_uri()]
    dom = subprocess.run(command, capture_output=True, text=True, timeout=90, check=True).stdout
    found = re.search(r'<pre id="RESULT">([^<]*)</pre>', dom)
    assert found, "the page's script did not finish"
    out = json.loads(unquote(base64.b64decode(found.group(1)).decode()))
    assert out["errors"] == []
    assert out["lede"].startswith("At least 11 conditions") and "(scan failed)" in out["lede"]
    assert out["failed"] == "Scan failed"
    assert out["opened"] == 1
    assert out["box"] == "External services\n2\nprotection not found: 1 of 2"
    assert out["filtered"].startswith("Showing 3 of 11")  # the two libraries and the setting
    assert out["pivot"] == ["found", "na", "none", "unknown"]
    assert out["rollup"] == "1 of 2"  # api: pg found, its network path never analyzed
    assert "needs" in out["route"] and out["highlighted"] == 2
    assert out["inView"] and out["zoom"] <= 1.2
    assert "linked to" in out["related"] and out["both"] == ["needs", "rel"]
    assert HOSTILE.replace("\u2028", "") in [n.replace("\u2028", "") for n in out["hostile"]]
    assert out["width"][0] <= out["width"][1]
    assert {k: out[k] for k in ("undefinedIn", "secretKinds", "untied", "named", "marked")} == {
        "undefinedIn": [],
        "secretKinds": len(SECRET_KINDS),
        "untied": "A secret or permission. No part of the system was found to rely on it. It must be granted.",
        "named": True,
        "marked": 0,
    }
