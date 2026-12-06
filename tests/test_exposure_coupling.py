"""The exposure SKILL.md prose and registration, and the resolve-link-review-enrich-report chain through the real CLIs."""

import json
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from exposure_fixture import FIXTURE_FILES, RECORDED_GRAPH, fixture_journeys, fixture_synthesis, write_scan

REPO = Path(__file__).resolve().parents[1]
PLUGIN = REPO / "discover"
SKILL = PLUGIN / "skills" / "exposure" / "SKILL.md"
SCRIPTS = PLUGIN / "scripts"
ROOT_REF = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}(/[A-Za-z0-9_./-]+)")
RUN = "uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/"


def collapse_ws(text):
    return re.sub(r"\s+", " ", text)


def skill_text():
    return SKILL.read_text(encoding="utf-8")


def prose():
    return collapse_ws(skill_text())


def test_skill_names_its_contract_example_and_scripts():
    text = skill_text()
    for token in (
        "references/contracts/exposure.schema.json",
        "references/contracts/examples/exposure.example.json",
        "scripts/exposure.py",
        "scripts/exposure_report.py",
        "scripts/validate.py",
    ):
        assert token in text, token
    for ref in ROOT_REF.findall(text):
        assert (PLUGIN / ref.lstrip("/")).exists(), f"dangling plugin-root reference {ref}"


def test_skill_invokes_synthesize_and_journeys_by_name():
    text = skill_text()
    assert "discover:synthesize" in text and "discover:journeys" in text
    assert "scripts/depgraph.py" not in text and "profile_inventory.py" not in text


def test_skill_states_read_only_and_not_proof():
    text = prose().lower()
    for phrase in (
        "read-only",
        "nothing is written into the target",
        "`not_reached` is never proof",
        "never rewritten to `reachable`",
        "cross-service paths are not followed",
        "`method:constructor` links only, so reaching a class reaches its constructor",
        "such a link is `not_reached`, with a structural hint",
        "never a secret value",
    ):
        assert phrase in text, phrase


def test_skill_reads_the_confirmed_journeys_doc():
    assert "docs/journeys.md" in skill_text()


def test_skill_runs_the_four_stages_in_order():
    text = skill_text()
    order = [text.index(f"exposure.py {stage}") for stage in ("resolve", "link", "review", "enrich")]
    assert order == sorted(order)


def test_skill_never_tells_graphify_to_write_into_the_target():
    assert "graphify update" not in skill_text()


def test_skill_has_no_subagent_wording():
    assert not re.search(r"sub-?agent", skill_text(), re.IGNORECASE)


def test_every_script_command_uses_the_full_uv_form():
    text = skill_text()
    for script in ("exposure.py", "exposure_report.py", "validate.py", "depscan.py"):
        for match in re.finditer(rf"(?<![\w/]){script} ", text):
            lead = text[max(0, match.start() - len(RUN) - len("scripts/")) : match.start()]
            line_start = text.rfind("\n", 0, match.start()) + 1
            line = text[line_start : match.start()]
            if "`" in line and line.count("`") % 2 == 1:
                continue  # a prose mention inside inline code, not a command line
            assert lead.endswith(RUN), (
                f"{script} used without the full uv form: {text[line_start : match.end() + 30]!r}"
            )


def test_skill_names_every_field_the_validators_require():
    text = prose()
    for token in (
        "`node_id`",
        "`resolved_by`",
        '"llm"',
        "`reason`",
        "`candidates`",
        '{"reviews": [',
        "`journey_id`",
        "`dependency_id`",
        "`review`",
        "`note`",
        "`corroborated`",
        "`uncorroborated`",
        "`structural_hint`",
        "`root`",
        "`--force`",
        "exits 2",
        "`exposure.resolution.json`",
        "exposure.review.json",
        "`synthesis.exposure.json`",
        "`exposure.html`",
    ):
        assert token in text, token


def test_skill_points_site_resolution_at_graph_json_fields():
    text = prose()
    for phrase in (
        "`<run_dir>/graphify-out/graph.json`",
        "`nodes[].id`",
        "`label`",
        "`source_file`",
        "usually has no node whose `source_file` equals its file",
        "leave them null",
        "search it with `rg` or `jq`",
        "Overlapping runs in one run dir are not supported",
        "`graph.calls.json`",
        "`cache/last_query_stamp`",
    ):
        assert phrase in text, phrase
    assert "file's neighbors" not in text


def test_graph_json_fields_named_by_the_skill_exist_in_a_real_graph():
    node = json.loads(RECORDED_GRAPH.read_text(encoding="utf-8"))["nodes"][0]
    assert {"id", "label", "source_file"} <= set(node)


def test_skill_distinguishes_validate_exit_one_from_script_exit_two():
    text = prose()
    assert "`validate.py` exits 1 on an invalid document" in text
    assert "On exit 1" in text.split("10. Validate", 1)[1].split("11. Report", 1)[0]


def test_skill_says_rerunning_link_redoes_steps_8_through_11():
    assert "redo steps 8 through 11" in prose()


def test_skill_reads_the_synthesis_that_synthesize_saved():
    step2 = prose().split("2. Obtain the `synthesis` contract", 1)[1].split("3. Journeys:", 1)[0]
    for phrase in (
        "invoke `discover:synthesize` by name with `--run <run_id>` and the target",
        "seals its contract as `synthesis.json` in the run",
        "`runfiles.py path [path] --run <run_id> synthesis.json` prints",
        "never rewrite the contract from the reply",
        "`<synthesis>` is that file (unless it is already the run's)",
        "write it with the file-writing tool as exact JSON",
        "exits 2 when the run's scan (`depscan.<run_id>.json`) is missing or its `ref` is not the contract's",
        "re-run `discover:synthesize` on the current ref",
    ):
        assert phrase in step2, phrase
    assert "`synthesize` saves its envelopes" not in step2
    assert "take what it emits" not in step2
    assert step2.count("file-writing tool") == 1


def test_skill_hands_journeys_the_run_dir_and_reads_the_saved_file():
    text = prose()
    step3 = text.split("3. Journeys:", 1)[1].split("4. Resolve:", 1)[0]
    for phrase in (
        "invoke `discover:journeys` by name with `--run <run_id>` and `<scan_root>` as its path",
        "for a `--ref` run that is the snapshot, never the live tree",
        "saves its contract as `journeys.json` in the run",
        "`runfiles.py path [path] --run <run_id> journeys.json`",
        "never rewrite the contract from the reply",
        "reported as candidates, not confirmed journeys",
    ):
        assert phrase in step3, phrase
    assert "file-writing tool" not in step3
    intro = text.split("## Usage", 1)[0]
    assert "`synthesis.json`, `journeys.json` and whatever `discover:journeys` saves beside it" in intro


def test_skill_vocabulary_matches_the_validators():
    from exposurelib.contract import (
        JOURNEY_RESOLVERS,
        REVIEW_VALUES,
        SITE_RESOLVERS,
        SITE_UNRESOLVED_REASONS,
        _review_rows,
    )

    text = prose()
    for value in REVIEW_VALUES + JOURNEY_RESOLVERS:
        if value in ("heuristic",):
            continue  # set by the script, never by the LLM
        assert f"`{value}`" in text or f'"{value}"' in text, value
    assert "llm" in SITE_RESOLVERS and "llm" in JOURNEY_RESOLVERS
    for reason in SITE_UNRESOLVED_REASONS:
        assert f"`{reason}`" in text, reason
    example = re.search(r'\{"reviews": \[.*?\]\}', skill_text()).group(0)
    rows = _review_rows(json.loads(example))
    assert rows[0]["review"] in REVIEW_VALUES


def test_skill_states_the_enforced_status_rules():
    text = prose().replace("Only a", "only a")
    for phrase in (
        "only a `not_reached` link can be reviewed",
        "reviewed more than once",
        "replaces `exposure.json` and resets every review to `none`",
        "a null `node_id` needs a `reason`",
    ):
        assert phrase in text, phrase


def test_requirements_declare_graphify_required_with_argv_probe():
    data = json.loads((PLUGIN / "requirements.json").read_text(encoding="utf-8"))
    entry = next(t for t in data["tools"] if t["name"] == "graphify")
    assert entry["required"] is True
    assert entry["probe"] == ["graphify", "--version"]
    assert entry["min_version"] == "0.9.123"
    assert re.search(entry["version_pattern"], "graphify 0.9.123").group(1) == "0.9.123"
    assert entry["install"]["macos"] == "uv tool install graphifyy"
    assert not any(t["name"] == "sem" for t in data["tools"])


def test_verify_script_lists_exposure_and_both_scripts():
    text = (REPO / "scripts" / "verify-marketplace.sh").read_text(encoding="utf-8")
    assert "dependency-report,docs,exposure,journeys,network" in text
    assert '"discover/scripts/exposure.py"' in text and '"discover/scripts/exposure_report.py"' in text


def test_readme_and_architecture_document_exposure():
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    arch = (REPO / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    lines = readme.splitlines()
    bullet = next(i for i, line in enumerate(lines) if line.startswith("- **exposure**"))
    assert lines[bullet - 1].startswith("- **dependency-report**")
    assert "`exposure` also requires `graphify`" in collapse_ws(readme)
    assert 'x_expo["exposure"]' in arch
    for edge in (
        'x_synth -- "synthesis" --> x_expo',
        'p_journeys -- "journeys" --> x_expo',
        'i_design -. "docs/journeys.md" .-> x_expo',
        'x_expo -. "synthesis.exposure.json, optional" .-> x_res',
    ):
        assert edge in arch, edge
    row = next(line for line in arch.splitlines() if line.startswith("| `exposure` |"))
    for token in ("`exposure` contract", "synthesis.exposure.json", "exposure.html", "`synthesis`", "docs/journeys.md"):
        assert token in row, token
    assert "exposure enrich" in row and "discover:resilience" in row
    assert any(
        line.startswith("| Find which journeys reach which dependencies | `/discover:exposure`")
        for line in arch.splitlines()
    )
    assert "used_by" in arch and "ids.json" in arch
    assert "journey ids in `required_for` come only from `exposure`" in collapse_ws(arch).lower()


# ------------------------------------------------------------------ the real CLIs end to end

# The stub models only what the pipeline needs: it ignores the `update` root (always copies the recorded graph),
# prints a one-line synthetic path for `path`, and has no `explain`. Real-graphify coverage lives in
# test_exposure_gate.py (test_live_graphify_agrees_with_bfs_runner_on_the_fixture).
STUB = textwrap.dedent(
    """\
    #!{python}
    import json, os, shutil, sys
    from pathlib import Path

    sys.path.insert(0, {tests!r})
    sys.path.insert(0, {scripts!r})
    from exposure_fixture import bfs_runner

    args = sys.argv[1:]
    if args == ["--version"]:
        print("graphify 0.9.123")
    elif args[0] == "update":
        out = Path(os.environ["GRAPHIFY_OUT"])
        out.mkdir(parents=True, exist_ok=True)
        shutil.copyfile({graph!r}, out / "graph.json")
    elif args[0] == "path":
        result = bfs_runner(args[1], args[2], Path(args[args.index("--graph") + 1]))
        if result.outcome == "no_node":
            sys.exit(4)
        if result.outcome == "no_path":
            print("No directed path found")
        else:
            print(f"Shortest path ({{result.hops}} hops):")
            print(f"  {{args[1]}} --calls--> {{args[2]}}")
            print("Path confidence: EXTRACTED")
    else:
        sys.exit(64)
    """
)


@pytest.fixture
def env(tmp_path):
    """A stub `graphify` first on PATH: the recorded graph and a breadth-first `path`, so no real graphify is needed."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "graphify"
    stub.write_text(
        STUB.format(
            python=sys.executable,
            tests=str(Path(__file__).resolve().parent),
            scripts=str(SCRIPTS),
            graph=str(RECORDED_GRAPH),
        ),
        encoding="utf-8",
    )
    stub.chmod(0o755)
    return {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "PYTHONDONTWRITEBYTECODE": "1"}


@pytest.fixture
def work(tmp_path):
    root = tmp_path / "repo"
    for rel, text in FIXTURE_FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    run_dir = write_scan(tmp_path / "run")
    synthesis = run_dir / "synthesis.json"
    synthesis.write_text(json.dumps(fixture_synthesis()), encoding="utf-8")
    journeys = run_dir / "journeys.json"
    journeys.write_text(json.dumps(fixture_journeys()), encoding="utf-8")
    return root, run_dir


def script(env, name, *args):
    return subprocess.run(
        [sys.executable, str(SCRIPTS / name), *map(str, args)], capture_output=True, text=True, env=env
    )


def listing(root):
    return sorted(str(p.relative_to(root)) for p in Path(root).rglob("*"))


class TestPipeline:
    def test_resolve_link_review_enrich_report_through_the_cli_scripts(self, env, work, tmp_path):
        root, run_dir = work
        before = listing(root)
        resolve = script(
            env, "exposure.py", "resolve", "--root", root, "--synthesis", run_dir / "synthesis.json",
            "--run-dir", run_dir, "--journeys", run_dir / "journeys.json",
        )  # fmt: skip
        assert resolve.returncode == 0, resolve.stderr
        resolution_path = Path(resolve.stdout.strip())
        assert resolution_path == run_dir / "exposure.resolution.json"
        resolution = json.loads(resolution_path.read_text(encoding="utf-8"))
        assert resolution["root"] == str(root)
        unresolved = [j for j in resolution["journeys"] if j["node_id"] is None]
        assert [j["id"] for j in unresolved] == ["J6"]

        # A second resolve never replaces a file that may hold LLM edits.
        again = script(
            env, "exposure.py", "resolve", "--root", root, "--synthesis", run_dir / "synthesis.json",
            "--run-dir", run_dir, "--journeys", run_dir / "journeys.json",
        )  # fmt: skip
        assert again.returncode == 2 and "--force" in again.stderr

        # An LLM edit that names a node outside the graph is rejected by link, naming the offender.
        broken = json.loads(json.dumps(resolution))
        broken["journeys"][-1].update(node_id="no_such_node", resolved_by="llm")
        bad = run_dir / "bad.resolution.json"
        bad.write_text(json.dumps(broken), encoding="utf-8")
        refused = script(env, "exposure.py", "link", bad)
        assert refused.returncode == 2 and "no_such_node" in refused.stderr

        link = script(env, "exposure.py", "link", resolution_path)
        assert link.returncode == 0, link.stderr
        exposure_path = Path(link.stdout.strip())
        assert exposure_path == run_dir / "exposure.json"
        exposure = json.loads(exposure_path.read_text(encoding="utf-8"))
        reached = [(x["journey_id"], x["dependency_id"]) for x in exposure["links"] if x["status"] == "reachable"]
        assert ("J1", "service:postgres") in reached and ("J3", "service:postgres") not in reached
        not_reached = [x for x in exposure["links"] if x["status"] == "not_reached"]
        assert not_reached

        target = not_reached[0]
        review_path = run_dir / "exposure.review.json"
        review_path.write_text(
            json.dumps(
                {
                    "reviews": [
                        {
                            "journey_id": target["journey_id"],
                            "dependency_id": target["dependency_id"],
                            "review": "corroborated",
                            "note": "app/orders.py:5 was read and calls no client for this dependency; no route.",
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        reviewed = script(env, "exposure.py", "review", exposure_path, review_path)
        assert reviewed.returncode == 0, reviewed.stderr
        after = json.loads(exposure_path.read_text(encoding="utf-8"))
        row = next(
            x
            for x in after["links"]
            if (x["journey_id"], x["dependency_id"]) == (target["journey_id"], target["dependency_id"])
        )
        assert row["review"] == "corroborated" and row["status"] == "not_reached"

        # Reviewing a reachable link is refused: reviews never change a status.
        reach = next(x for x in after["links"] if x["status"] == "reachable")
        review_path.write_text(
            json.dumps(
                {
                    "reviews": [
                        {
                            "journey_id": reach["journey_id"],
                            "dependency_id": reach["dependency_id"],
                            "review": "corroborated",
                            "note": "x",
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        refusal = script(env, "exposure.py", "review", exposure_path, review_path)
        assert refusal.returncode == 2 and "only a not_reached link can be reviewed" in refusal.stderr

        enrich = script(env, "exposure.py", "enrich", exposure_path, run_dir / "synthesis.json")
        assert enrich.returncode == 0, enrich.stderr
        enriched_path = Path(enrich.stdout.strip())
        assert enriched_path == run_dir / "synthesis.exposure.json"
        enriched = json.loads(enriched_path.read_text(encoding="utf-8"))
        required_for = {r for h in enriched["health"] for c in h["conditions"] for r in c["required_for"]}
        assert "journey:J1" in required_for
        original = json.loads((run_dir / "synthesis.json").read_text(encoding="utf-8"))
        assert not any(
            r.startswith("journey:") for h in original["health"] for c in h["conditions"] for r in c["required_for"]
        )

        for kind, path in (("exposure", exposure_path), ("synthesis", enriched_path)):
            proc = script(env, "validate.py", kind, path)
            assert proc.returncode == 0, proc.stdout + proc.stderr

        out = tmp_path / "out" / "exposure.html"
        out.parent.mkdir()
        report = script(env, "exposure_report.py", exposure_path, "--out", out)
        assert report.returncode == 0, report.stderr
        html = out.read_text(encoding="utf-8")
        assert "J1" in html and "service:postgres" in html
        assert listing(root) == before, "a stage wrote into the scan root"


# ------------------------------------------------------------------ the direction of a review, pinned by meaning


def schema_text():
    return (PLUGIN / "references" / "contracts" / "exposure.schema.json").read_text(encoding="utf-8")


def test_skill_defines_the_review_values_by_what_the_reviewer_found():
    text = prose()
    assert "`corroborated` (the code was read and agrees there is no route" in text
    assert "`uncorroborated` (the code shows a route, or one is suspected" in text
    assert "an `uncorroborated` note says the code shows a route the graph missed" in text
    assert "a `corroborated` note says the code shows a path" not in text


def test_skill_example_row_value_agrees_with_its_note():
    row = json.loads(re.search(r'\{"reviews": \[(\{.*?\})\]\}', skill_text()).group(1))
    assert "calls" in row["note"]  # the note reports a route
    assert row["review"] == "uncorroborated"


def test_schema_states_the_direction_of_a_review():
    schema = json.loads(schema_text())
    top = schema["description"]
    assert "`corroborated` means the reviewer read the code and agrees there is no route" in top
    assert "`uncorroborated` means the reviewer did not confirm it" in top
    review = schema["properties"]["links"]["items"]["properties"]["review"]["description"]
    assert "corroborated when the reviewer read the code and agrees there is no route" in review
    assert "uncorroborated when the reviewer did not confirm it" in review


def test_report_labels_state_the_direction_of_a_review():
    from reportlib.exposure import _REVIEW

    assert "no route" in _REVIEW["corroborated"]
    assert "route" in _REVIEW["uncorroborated"] and "no route" not in _REVIEW["uncorroborated"]


# ------------------------------------------------------------------ the analyzed universe, stated where it is read

UNIVERSE = "absence of a link is not evidence of non-exposure"


def test_skill_states_the_analyzed_universe():
    text = prose()
    assert "Links cover only run-lifecycle services and packages that have a loading site" in text
    assert "absence is not evidence of non-exposure" in text


def test_schema_states_the_analyzed_universe():
    schema = json.loads(schema_text())
    assert UNIVERSE in schema["description"]
    links = schema["properties"]["links"]["description"]
    assert "run-lifecycle services and packages that have a loading site" in links
    assert "absence is not evidence of non-exposure" in links


def test_report_banner_states_the_analyzed_universe():
    from reportlib.exposure import render_exposure

    doc = json.loads(
        (PLUGIN / "references" / "contracts" / "examples" / "exposure.example.json").read_text(encoding="utf-8")
    )
    html = collapse_ws(render_exposure(doc, None))
    assert "was not in the analyzed universe; absence of a link is not evidence of non-exposure" in html


# ------------------------------------------------------------------ the shipped example passes through the CLIs


def test_example_passes_check_contract_enrich_and_review(tmp_path):
    from exposurelib.contract import check_contract

    contracts = PLUGIN / "references" / "contracts" / "examples"
    example = json.loads((contracts / "exposure.example.json").read_text(encoding="utf-8"))
    assert check_contract(example) == []
    exposure = tmp_path / "exposure.json"
    exposure.write_text(json.dumps(example), encoding="utf-8")
    synthesis = tmp_path / "synthesis.json"
    synthesis.write_text((contracts / "synthesis.example.json").read_text(encoding="utf-8"), encoding="utf-8")
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    enriched = script(env, "exposure.py", "enrich", exposure, synthesis)
    assert enriched.returncode == 0, enriched.stderr
    review = tmp_path / "review.json"
    not_reached = next(x for x in example["links"] if x["status"] == "not_reached")
    review.write_text(
        json.dumps(
            {
                "reviews": [
                    {
                        "journey_id": not_reached["journey_id"],
                        "dependency_id": not_reached["dependency_id"],
                        "review": "corroborated",
                        "note": "internal/x.go:1 read, no route",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    reviewed = script(env, "exposure.py", "review", exposure, review)
    assert reviewed.returncode == 0, reviewed.stderr
