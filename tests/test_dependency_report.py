"""dependency_report.py: the offline dependency page, its command and its script in a real browser (#196)."""

import base64
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

import pytest

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(TESTS.parent / "discover" / "scripts"))

import dependency_report
import resilience_fixtures
import runfiles
from run_report_fixtures import Document
from runfiles_fixtures import install, new_run, plant
from test_dependency_page_model import (
    API,
    WEB,
    dep,
    edge,
    error_entry,
    error_path,
    finding,
    model,
    synthesis,
)

HOSTILE = '</script><img src=x onerror="window.pwned=1"><!--\u2028&'
TAG = "</script><b>x"
OSPKG = "package:apk-x"
SECRET_KINDS = ("secret", "permission", "role", "policy", "certificate-ref")


def system():
    """A small system with every shape the page draws: a related pair, four libraries (two that need each other, one
    shared with a part, one the project names that another library needs), an OS package, a build tool, untied secrets of five kinds, a failed scan."""
    a, b, c, d, pg, cache, host = (
        "package:a@1.0.0",
        "package:b@1.0.0",
        "package:c@1.0.0",
        "package:d@1.0.0",
        "service:pg",
        "service:cache",
        "network:pg-host",
    )
    document = synthesis(
        dep(a, details={"version": "1.0.0", "direct": True}),
        dep(b, details={"version": "1.0.0", "direct": False}),
        dep(c, details={"version": "1.0.0", "direct": True}),
        dep(d, lifecycle="build", details={"version": "1.0.0", "direct": True}),
        dep(OSPKG, details={"ecosystem": "apk", "direct": True}),
        dep("package:checkout@4", lifecycle="build", details={"ecosystem": "github-actions"}),
        dep(pg, on_path=["request"], details={"used_by": [{"component_id": API, "evidence": ["a:2"]}]}),
        dep(cache, on_path=["request"]),
        dep(host, on_path=["request"]),
        dep("config:MODE", on_path=["startup"], details={"mechanism": "env"}),
        *(dep(f"security:{k}", details={"kind": k}) for k in SECRET_KINDS),
        parts=(API, WEB),
        edges=[
            edge(API, a),
            edge(a, b),
            edge(b, a),
            edge(b, d),
            edge(a, c),
            edge(WEB, c),
            edge(API, pg),
            edge(pg, host, "relates_to"),
            edge(WEB, cache),
            edge(API, OSPKG, "relates_to"),
        ],
    )
    document["inventory"]["categories"]["platform"] = {"status": "failed", "dependencies": []}
    document["system_summary"] = {"paragraphs": [f"Shop {HOSTILE}"], "evidence": ["README.md:1"]}
    document["inventory"]["categories"]["service"]["dependencies"][1]["name"] = HOSTILE
    next(d for d in document["inventory"]["categories"]["package"]["dependencies"] if d["id"] == OSPKG)["name"] = TAG
    document["graph"]["cycles"] = [[API, pg]]
    document["health"] = [
        {
            "service_id": API,
            "conditions": [
                {"kind": "presence", "subject_id": s, "expectation": None, "evidence": ["x:1"]}
                for s in (API, "config:MODE")
            ],
        }
    ]
    data = model(
        document,
        finding("high_latency", "covered", ("timeout", "a:1"), item=pg),
        finding("high_latency", "gap", item=cache, confidence="low"),
        errors=[
            error_entry([(2, [HOSTILE], "caught", None)], error_path(HOSTILE, "uncaught", stops="job"), item=pg),
            error_entry([(0, [], "not_determined", r) for r in ("no-client-call", "a-new-reason")], item=cache),
            {**error_entry([], item="security:role"), "counted_at": [pg]},
        ],
    )
    # The import site is the one of the route's first library, a, not of b.
    next(i for i in data["items"] if i["id"] == b)["imports"] = {"shown": ["server.js:1"], "total": 1}
    data["through"] = {a: {b: ["hidden"]}}
    return data


def test_hostile_names_stay_inert_and_nothing_is_loaded():
    html = dependency_report.page_html(system())
    tags = Document(html).root.all()
    scripts = [t.text for t in tags if t.tag == "script"]
    assert len(scripts) == 2  # the data block and the page's own script
    data = json.loads(scripts[0])
    assert {HOSTILE, TAG} <= {i["name"] for i in data["items"]}
    assert not set("<>&\u2028\u2029") & set(scripts[0])
    assert "<img" not in html.replace(scripts[1], "")
    assert not {"link", "img", "iframe", "object", "embed", "base"} & {t.tag for t in tags}
    assert not [t for t in tags if "src" in t.attrs or (t.attrs.get("href") or "#")[0] != "#"]
    assert "default-src 'none'" in next(t.attrs["content"] for t in tags if t.attrs.get("http-equiv"))
    assert "sourceMappingURL" not in scripts[1]


def test_the_provenance_names_a_scanned_image():
    data = system()
    assert "Nothing was started or contacted" in dependency_report.page_html(data)
    data["system"]["image"] = {"ref": "demo:1", "digest": "sha256:" + "a" * 64}
    page = dependency_report.page_html(data)
    assert ">Eight types of condition<" in page
    assert f"the working tree and from the image demo:1 (sha256:{'a' * 64})" in page
    assert "Nothing was started; the image was read" in page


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


def rewrite(run, key, change):
    path = runfiles.sealed_path(run, key)
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    plant(run, key, json.dumps(data))


def invalid(run, key):
    rewrite(run, key, lambda data: data.pop("contract_version"))


def test_a_package_graph_edge_without_a_profile_is_an_error_object(run, capsys):
    ends = ("file:a.py", "pkg:pypi/a@1")
    graph = {
        "profiles": [],
        "nodes": [
            {"id": i, "kind": k, "name": "a", "evidence": ["a"]} for i, k in zip(ends, ("file", "package"), strict=True)
        ],
        "edges": [{"from": ends[0], "to": ends[1], "kind": "imports", "evidence": ["a.py:1"]}],
    }
    rewrite(run, "synthesis.json", lambda data: data.update(package_graph=graph))
    assert dependency_report.main(["--run", run.run_id]) == 2
    assert "is not a profile of package_graph" in json.loads(capsys.readouterr().err)["error"]


def other_run(run, key):
    rewrite(run, key, lambda data: data.update(run_id="20261206T141503Z-3fa9c1"))


def missing(run, key):
    plant(run, key, None)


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
    out.cards = ["ospkg", "buildtool"].map(t => text(`.kind[data-type="${t}"] .kind-n`));
    out.splits = ["ospkg", "buildtool"].map(t => text(`.kind[data-type="${t}"] .kind-split`));
    out.chips = ["package", "ospkg", "buildtool"].map(t => text(`.kind[data-type="${t}"] .chip:last-child`));
    select("package:apk-x");
    out.tag = [text("#detail .d-name"), text('.row[data-id="package:apk-x"] .row-name'), [...document.querySelectorAll("b")].filter(b => b.textContent === "x").length];
    closePanel();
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
    showEdge(cy.getElementById("package:a@1.0.0" + SEP + "package:b@1.0.0"));
    out.through = text("#detail .d-say");
    select("package:b@1.0.0");
    out.checks = text("#watchList");
    out.gaps = text("#gapCols");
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
    select("service:cache");
    out.low = [text("#detail").includes("not found, low confidence"), text("#protect .note").includes("1 of the analysis's 2 findings is low confidence")];
    select("service:pg");
    out.fate = text("#detail");
    select("service:cache");
    out.nocall = [...document.querySelectorAll("#detail .d-block")].find(b => b.textContent.startsWith("What happens to its errors")).textContent;
    select("security:role");
    out.elsewhere = text("#detail");
    out.untied = text("#detail .d-say").split(" This report")[0];
    select("package:b@1.0.0");
    out.named = text("#detail").includes("a is named in server.js:1");
    cy.getElementById("grp:service").emit("tap");
    out.marked = document.querySelectorAll('.row[aria-current="true"]').length;
    closePanel(); select("package:a@1.0.0"); cy.getElementById("T:package:a@1.0.0").emit("tap"); choose("#fGroup", "life");
    out.regrouped = [...document.querySelectorAll("#detail .gbtn")].map(b => b.textContent).filter(t => t.includes("brings in"));
    cy.getElementById("grp:runtime").emit("tap"); choose("#fGroup", "type");
    out.boxPanel = $("detail").hidden;
    closePanel(); click("#gClose"); click("#gOpen");
    out.button = text("#gOpen");
    const say = () => document.querySelector("#detail [data-box]").textContent;
    showGroup("service"); out.boxSays = [say(), (click("#gClose"), say()), (click("#gOpen"), say())]; closePanel();
    out.order = cy.nodes('[t="box"],[t="type"]').sort((a, b) => a.position("y") - b.position("y")).map(n => n.data("g"));
    out.counted = cy.edges('[t="agg"]').map(e => e.target().data("t")).includes("box");
    out.ends = cy.edges('[t="agg"]').map(e => e.data("target") + e.data("tp"));
    out.quiet = cy.edges('[t="needs"]').filter(e => e.style("display") !== "none").length;
    const tee = id => cy.getElementById("T:" + id), has = id => cy.getElementById(id).length;
    const shownArrows = () => cy.edges('[t="needs"]').filter(e => e.style("display") !== "none").map(e => e.id()).sort();
    out.before = has("package:b@1.0.0"); tee("package:a@1.0.0").emit("tap");
    out.shown = has("package:b@1.0.0"); out.treeArrows = shownArrows();
    out.once = cy.nodes('[t="item"]').filter(n => n.id() === "package:c@1.0.0").length;
    tee("package:a@1.0.0").emit("mouseover"); out.hover = [$("cy").title];
    tee("service:pg").emit("mouseover"); out.hover.push($("cy").title);
    const under = () => shownArrows().includes("package:b@1.0.0" + SEP + "package:d@1.0.0");
    out.named2 = [has("package:d@1.0.0"), under()]; tee("package:b@1.0.0").emit("tap");
    out.hollow = cy.nodes(".buildonly").map(n => n.id());
    tee("package:c@1.0.0").emit("mouseover"); out.blindLib = $("cy").title;
    out.named2.push(cy.nodes('[t="item"]').filter(n => n.id() === "package:d@1.0.0").length, under()); tee("package:b@1.0.0").emit("tap");
    const item = cy.getElementById("package:a@1.0.0"), gap = () => tee(item.id()).position("x") - item.position("x");
    const dx = gap(); item.position({ x: item.position("x") + 40, y: item.position("y") + 7 });
    out.dragged = [gap() - dx, tee(item.id()).position("y") - item.position("y")];
    tee("package:a@1.0.0").emit("tap"); out.hidden = has("package:b@1.0.0");
    out.blind = [tee("service:pg").hasClass("blind"), (tee("service:pg").emit("tap"), text("#detail").includes("cannot see"))];
    out.floor = cy.zoom() >= 0.7;
    closePanel(); select("package:c@1.0.0"); out.near = shownArrows();
    const chosen = cy.nodes(".sel");
    out.clear = tee(chosen.id()).position("x") - 6.5 >= chosen.boundingBox({ includeLabels: true, includeOverlays: false }).x2;
    closePanel();
    choose("#fGroup", "parts");
    toggleGroup("1"); closePanel();
    out.apart = [has("package:c@1.0.0"), (tee("package:a@1.0.0").emit("tap"), has("package:c@1.0.0"))];
    closePanel(); click("#gClose"); select("package:b@1.0.0");
    out.revealed = [has("package:b@1.0.0"), tee("package:a@1.0.0").hasClass("on")];
    toggleGroup("2"); closePanel(); out.shut = [tee("package:a@1.0.0").hasClass("on"), shownArrows()];
    choose("#fGroup", "type"); select("package:b@1.0.0"); click("#gClose");
    [...document.querySelectorAll("#detail .gbtn")].find(b => b.textContent.includes("it brings in")).click();
    out.fromPanel = [has("package:a@1.0.0"), has("package:b@1.0.0")];
    closePanel(); click("#gClose");
    // Too short a graph to fit whole, with every box open and then with its lowest box brought into view and opened.
    const tall = h => { document.querySelector(".graph-box").style.cssText = `height:${h}px;min-height:0`; cy.resize(); };
    tall(300); click("#gOpen"); fitAll();
    out.parts = cy.nodes('[t="part"]').map(n => n.renderedPosition().y > 0 && n.renderedPosition().y < cy.height());
    out.stack = [cy.nodes().boundingBox().h, cy.height(), cy.zoom(), ...cy.nodes('[t="part"]').map(n => n.renderedPosition().y)];
    click("#gClose"); tall(200);
    const corner = () => cy.getElementById("grp:network").renderedBoundingBox({ includeLabels: false, includeOverlays: false });
    cy.panBy({ x: 0, y: 60 - corner().y1 });
    const was = corner(); cy.getElementById("grp:network").emit("tap");
    out.opened2 = cy.getElementById("network:pg-host").length;
    out.stayed = [corner().x1 - was.x1, corner().y1 - was.y1].map(Math.round);
    select("package:a@1.0.0"); click('#lifeBtns [data-v="build"]');
    out.stale = [...document.querySelectorAll("#detail .gbtn")].filter(b => b.textContent.includes("it brings in")).length;
    click('#lifeBtns [data-v=""]');
    D.system.image = { ref: "demo:1", digest: "sha256:0" }; $("kindCards").replaceChildren(); renderKinds();
    out.imaged = document.querySelectorAll('.kind[data-type="ospkg"] .chip').length;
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


def run_chrome(page, tmp_path):
    """What the page's script wrote. On a loaded machine Chrome can hang while it shuts down, after it has printed
    the page, so a printed result counts however Chrome ended."""
    quiet = ("background-networking", "component-update", "default-apps", "extensions", "gpu", "sync")
    options = [*(f"--disable-{q}" for q in quiet), "--no-first-run", "--use-mock-keychain", "--window-size=500,900"]
    command = [CHROME, "--headless", *options, f"--user-data-dir={tmp_path / 'profile'}", "--dump-dom", page.as_uri()]
    try:
        chrome = subprocess.run(command, capture_output=True, timeout=60, check=False)
        how = f"exited {chrome.returncode}"
    except subprocess.TimeoutExpired as exc:
        chrome, how = exc, "timed out"
    stdout, stderr = ((b or b"").decode(errors="replace") for b in (chrome.stdout, chrome.stderr))
    found = re.search(r'<pre id="RESULT">([^<]*)</pre>', stdout)
    assert found, f"the page's script did not finish; Chrome {how}, {len(stdout)} characters of page: {stderr[-3000:]}"
    return json.loads(unquote(base64.b64decode(found.group(1)).decode()))


@pytest.mark.skipif(CHROME is None, reason="Chrome is not installed")
def test_the_page_works_in_a_browser(tmp_path, monkeypatch):
    app = tmp_path / "app.js"
    app.write_text(LISTENERS + dependency_report.APP.read_text(encoding="utf-8") + DRIVER, encoding="utf-8")
    monkeypatch.setattr(dependency_report, "APP", app)
    page = tmp_path / "page.html"
    page.write_text(dependency_report.page_html(system()), encoding="utf-8")
    out = run_chrome(page, tmp_path)
    assert out["errors"] == []
    assert out["lede"].startswith(
        "At least 15 conditions must be satisfied for shop to work. 4 are app libraries, code written by others. "
        "1 is a tool that builds and deploys it. The other 10 must be provided from outside: services, settings, "
        "secrets, network connections, compute and operating system packages."
    )
    assert "(scan failed)" in out["lede"]
    assert out["failed"] == "Scan failed"
    assert out["opened"] == 1
    assert out["box"] == "External services\n2\nprotection not found: 1 of 2"
    assert out["filtered"].startswith("Showing 1 of 15")  # the setting: no library is needed to start
    assert out["cards"] == ["1", "1"]
    assert out["chips"] == [
        "List complete; search for libraries loaded by name completeness not recorded",
        "Dockerfile installs only",
        "Scan complete",
    ]
    assert out["splits"] == ["Installed by a Dockerfile1", "GitHub Actions1"]
    assert out["tag"] == [TAG, TAG, 0]
    assert out["pivot"] == ["found", "na", "none", "unknown"]
    assert out["rollup"] == "1 of 2"  # api: pg found, its network path never analyzed
    assert "needs, through hidden," in out["route"] and "goes through hidden," in out["through"]
    assert API not in out["checks"] and "Part of the system" in out["checks"]
    assert "1 check on settings read at startup is left out." in out["checks"]
    assert "1 circular reference was recorded" in out["gaps"]
    assert out["highlighted"] == 2
    assert out["inView"] and out["zoom"] <= 1.2
    assert "linked to" in out["related"] and out["both"] == ["needs", "rel"]
    assert HOSTILE.replace("\u2028", "") in [n.replace("\u2028", "") for n in out["hostile"]]
    assert out["width"][0] <= out["width"][1]
    assert {k: out[k] for k in ("undefinedIn", "secretKinds", "untied", "named", "marked", "low")} == {
        "low": [True, True],
        "undefinedIn": [],
        "secretKinds": len(SECRET_KINDS),
        "untied": "A secret or permission. No part of the system was found to rely on it. It must be granted.",
        "named": True,
        "marked": 0,
    }
    assert "Of the 2 calls found: 2 uncaught." in out["fate"]
    assert f"Uncaught: stops the job (2 calls) {HOSTILE}.go:1" in out["fate"]
    assert "Not determined: a-new-reason; no call to it was found." in out["nocall"] and "caught" not in out["nocall"]
    assert "Calls through the same package are counted at pg." in out["elsewhere"]
    assert out["regrouped"] == ["Show in the graph the 2 libraries it brings in"]
    assert out["boxPanel"]
    assert out["parts"] == [True, True], out["stack"]
    assert out["button"] == "Open every box"
    assert out["boxSays"] == [f"{verb} this box in the graph" for verb in ("Close", "Open", "Close")]
    assert out["order"] == ["package", "ospkg", "buildtool", "service", "config", "security", "network"]
    assert out["counted"] and len(set(out["ends"])) == len(out["ends"])
    assert out["quiet"] == 0
    assert (out["before"], out["shown"], out["hidden"]) == (0, 1, 0)
    assert out["treeArrows"] == ["package:a@1.0.0\u0001package:b@1.0.0", "package:a@1.0.0\u0001package:c@1.0.0"]
    assert out["once"] == 1
    assert out["named2"] == [1, False, 1, True]  # a library the project names is at the top until a T draws it
    assert out["stale"] == 0  # the inspector's button follows the filters
    assert out["hollow"] == ["package:d@1.0.0"]  # used only to build and test
    assert out["blindLib"] == "This report cannot see what c depends on."
    assert out["imaged"] == 0  # a scanned image: OS packages carry no "Dockerfile installs only" chip
    assert out["hover"] == [
        "Hide the 2 libraries a needs",
        "pg has dependencies of its own, but this report cannot see what they are.",
    ]
    assert out["dragged"] == [0, 0]
    assert out["blind"] == [True, True]
    assert out["floor"]
    assert out["clear"]  # the T moves past a chosen item's wider label
    assert out["near"] == [f"{WEB}\u0001package:c@1.0.0"]
    assert out["apart"] == [0, 1]  # grouped by parts, the shared library's box opens with the T
    assert out["revealed"] == [1, True]  # revealing through a T opens it whole
    assert out["shut"] == [False, []]  # a box closed by hand closes the T, and its arrows go
    assert out["fromPanel"] == [1, 1]  # b, behind a closed T, is drawn too
    assert out["opened2"] == 1 and out["stayed"] == [0, 0]
