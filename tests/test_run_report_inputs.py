"""Input loading, recognition and validation for the run report."""

import json
import shutil
import sys
from pathlib import Path

import pytest
import yaml

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "report" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from run_report_fixtures import FULL, SIDE_FILES, SCHEMAS, load
from runreport import inputs
from runreport.inputs import InputSpec, ReportInputError, load_bundle
from runreport.model import build_model

DISCOVER = REPO / "discover" / "references" / "contracts"
JSON_KINDS = [k for k in inputs.KINDS if k in inputs.SIGNATURES]


def copy_full(dest, names=None):
    """Copy loose fixture files into ``dest`` for the path loader, which still reads the journeys document and specs."""
    dest.mkdir(parents=True, exist_ok=True)
    for name in names if names is not None else sorted(p.name for p in FULL.iterdir()):
        shutil.copyfile(FULL / name, dest / name)
    return dest


def pairs(directory, names=None):
    """(file, producer schema or None) for each non-OpenAPI, non-summaries file present."""
    wanted = set(names) if names is not None else None
    return [
        (path, SCHEMAS.get(path.name))
        for path in sorted(directory.iterdir())
        if path.is_file() and path.name not in SIDE_FILES and (wanted is None or path.name in wanted)
    ]


def _load(directory, names=None, openapi=True):
    specs = [InputSpec(p, s) for p, s in pairs(directory, names)]
    api = directory / "openapi.yaml" if openapi and (directory / "openapi.yaml").exists() else None
    return load_bundle(specs, api)


def _edit_json(path, fn):
    data = json.loads(path.read_text(encoding="utf-8"))
    fn(data)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_full_set_loads_validated_with_no_diagnostics(tmp_path):
    bundle = load(tmp_path, openapi="openapi.yaml")
    assert bundle.diagnostics == []
    assert bundle.unrecognized == []
    assert bundle.absent() == []
    for kind, loaded in bundle.inputs.items():
        assert loaded.validated is (kind not in ("arazzo", "openapi")), kind
        # a contract and the plan carry their run's id; the journeys document and the specs belong to no run
        assert (loaded.run_id is None) is (kind in ("arazzo", "openapi", "journeys-doc")), kind
    assert len({loaded.run_id for loaded in bundle.inputs.values()} - {None}) == 1
    assert set(inputs.KINDS) - {"discovery"} <= set(bundle.inputs)


def test_contractrefs_copy_is_identical():
    copy = REPO / "report" / "scripts" / "runreport" / "contractrefs.py"
    assert copy.read_bytes() == (REPO / "discover" / "scripts" / "contractrefs.py").read_bytes()


def test_signatures_match_the_producer_schemas():
    names = {kind: name for name, kind in inputs.FILE_NAMES.items()}
    for kind in JSON_KINDS:
        schema = DISCOVER / "discovery.schema.json" if kind == "discovery" else SCHEMAS[names[kind]]
        required = json.loads(schema.read_text(encoding="utf-8"))["required"]
        assert inputs.SIGNATURES[kind] == tuple(required), kind


def test_missing_schema_marks_not_validated(tmp_path):
    copy_full(tmp_path, ["stack.json"])
    bundle = load_bundle([InputSpec(tmp_path / "stack.json", None)])
    assert bundle.inputs["stack"].validated is False


def test_unrecognized_inputs_are_listed(tmp_path):
    (tmp_path / "notes.txt").write_text("hi", encoding="utf-8")
    (tmp_path / "extra.json").write_text('{"a": 1}', encoding="utf-8")
    (tmp_path / "other.md").write_text("# hi", encoding="utf-8")
    bundle = load_bundle([InputSpec(p) for p in sorted(tmp_path.iterdir())])
    assert sorted(p.name for p in bundle.unrecognized) == ["extra.json", "notes.txt", "other.md"]
    assert bundle.inputs == {}


@pytest.mark.parametrize("name", ["missing.txt", "absent.bin", "stack.jsn"])
def test_nonexistent_input_is_unreadable_whatever_its_suffix(tmp_path, name):
    with pytest.raises(ReportInputError, match=r"cannot read input"):
        load_bundle([InputSpec(tmp_path / name)])


def test_existing_file_with_unrecognized_suffix_stays_unrecognized(tmp_path):
    (tmp_path / "blob.bin").write_bytes(b"\xff\xfe\x00")
    bundle = load_bundle([InputSpec(tmp_path / "blob.bin")])
    assert [p.name for p in bundle.unrecognized] == ["blob.bin"]


def test_unreadable_input_with_unrecognized_suffix_is_an_error(tmp_path):
    target = tmp_path / "locked.bin"
    target.write_bytes(b"x")
    target.chmod(0)
    try:
        with pytest.raises(ReportInputError, match=r"cannot read input"):
            load_bundle([InputSpec(target)])
    finally:
        target.chmod(0o600)


def test_missing_stray_markdown_is_unreadable(tmp_path):
    with pytest.raises(ReportInputError, match=r"cannot read input"):
        load_bundle([InputSpec(tmp_path / "gone.md")])


def test_non_utf8_stray_markdown_is_an_error(tmp_path):
    (tmp_path / "notes.md").write_bytes(b"# caf\xe9\n")
    with pytest.raises(ReportInputError, match=r"invalid UTF-8"):
        load_bundle([InputSpec(tmp_path / "notes.md")])


def test_recognized_by_keys_when_renamed(tmp_path):
    (tmp_path / "inventory.json").write_bytes((FULL / "stack.json").read_bytes())
    example = DISCOVER / "examples" / "config.example.json"
    (tmp_path / "deps-config.json").write_bytes(example.read_bytes())
    bundle = load_bundle([InputSpec(p) for p in sorted(tmp_path.iterdir())])
    assert bundle.inputs["stack"].name == "inventory.json"
    assert bundle.inputs["discovery"].name == "deps-config.json"
    assert bundle.unrecognized == []


def test_several_discovery_envelopes_do_not_collide(tmp_path):
    for name in ("config", "network"):
        (tmp_path / f"{name}.json").write_bytes((DISCOVER / "examples" / "config.example.json").read_bytes())
    bundle = load_bundle([InputSpec(p) for p in sorted(tmp_path.iterdir())])
    assert list(bundle.inputs) == ["discovery", "discovery-2"]


def _drop(key):
    return lambda d: d.pop(key)


def _set(key, value):
    return lambda d: d.__setitem__(key, value)


def _drop_candidate_name(d):
    del d["candidates"][0]["name"]


@pytest.mark.parametrize(
    "name,edit,schema,needle",
    [
        (
            "journeys.json",
            _drop_candidate_name,
            True,
            "journeys.json:$.candidates[0]: missing required property 'name'",
        ),
        ("stack.json", _set("confidence", "medium"), True, "stack.json:$.confidence: 'medium' not in enum"),
        ("docs.json", _drop("requirements"), True, "docs.json:$: missing required property 'requirements'"),
        ("personas.json", _drop("assumptions"), False, "personas.json:$: missing required property 'assumptions'"),
        ("topology.json", lambda d: d.update(shape="x") or d.pop("components"), False, "topology.json:$: missing"),
    ],
)
def test_invalid_recognized_input_names_file_and_field(tmp_path, name, edit, schema, needle):
    copy_full(tmp_path, [name])
    _edit_json(tmp_path / name, edit)
    spec = InputSpec(tmp_path / name, SCHEMAS[name] if schema else None)
    with pytest.raises(ReportInputError) as info:
        load_bundle([spec])
    assert needle in str(info.value)


def test_more_errors_are_counted(tmp_path):
    copy_full(tmp_path, ["stack.json"])
    _edit_json(tmp_path / "stack.json", lambda d: (d.pop("languages"), d.pop("confidence")))
    with pytest.raises(ReportInputError, match=r"stack\.json:\$: missing required property 'languages' \(and 1 more\)"):
        load_bundle([InputSpec(tmp_path / "stack.json", SCHEMAS["stack.json"])])


@pytest.mark.parametrize(
    "kind,version,ok",
    [
        ("journeys", "1.1.0", True),
        ("stack", "1.1.0", False),
        ("scenarios", "1.1.0", True),
        ("synthesis", "1.0.0", True),
        ("exposure", "1.1.0", False),
    ],
)
def test_supported_versions(tmp_path, kind, version, ok):
    names = {k: n for n, k in inputs.FILE_NAMES.items()}
    name = names[kind]
    copy_full(tmp_path, [name])
    _edit_json(tmp_path / name, _set("contract_version", version))
    spec = InputSpec(tmp_path / name, None)
    if ok:
        assert load_bundle([spec]).inputs[kind].data["contract_version"] == version
    else:
        with pytest.raises(
            ReportInputError, match=r"\$\.contract_version: unsupported version '1\.1\.0'; expected one of"
        ):
            load_bundle([spec])


def test_unsupported_version_message_is_exact(tmp_path):
    copy_full(tmp_path, ["stack.json"])
    _edit_json(tmp_path / "stack.json", _set("contract_version", "9.9.9"))
    with pytest.raises(ReportInputError) as info:
        load_bundle([InputSpec(tmp_path / "stack.json")])
    assert str(info.value) == "stack.json:$.contract_version: unsupported version '9.9.9'; expected one of '1.0.0'"


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_nonstandard_json_numbers_fail(tmp_path, constant):
    (tmp_path / "stack.json").write_text(f'{{"x": {constant}}}', encoding="utf-8")
    with pytest.raises(ReportInputError, match=r"stack\.json: invalid JSON: nonstandard numeric constant"):
        load_bundle([InputSpec(tmp_path / "stack.json")])


def test_unreadable_and_missing_inputs_fail(tmp_path):
    with pytest.raises(ReportInputError, match="cannot read input"):
        load_bundle([InputSpec(tmp_path / "nope.json")])
    (tmp_path / "bad.json").write_bytes(b"\xff\xfe")
    with pytest.raises(ReportInputError, match="invalid UTF-8"):
        load_bundle([InputSpec(tmp_path / "bad.json")])
    (tmp_path / "unknown.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(ReportInputError, match=r"unknown\.json: invalid JSON"):
        load_bundle([InputSpec(tmp_path / "unknown.json")])
    with pytest.raises(ReportInputError, match="cannot read input"):
        load_bundle([], openapi=tmp_path / "nope.yaml")


def test_unreadable_schema_fails(tmp_path):
    copy_full(tmp_path, ["stack.json"])
    with pytest.raises(ReportInputError, match="cannot read input"):
        load_bundle([InputSpec(tmp_path / "stack.json", tmp_path / "missing.schema.json")])


def test_duplicate_kind_is_rejected_naming_both(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    copy_full(a, ["stack.json"])
    copy_full(b, ["stack.json"])
    with pytest.raises(ReportInputError) as info:
        load_bundle([InputSpec(a / "stack.json"), InputSpec(b / "stack.json")])
    assert str(info.value) == f"duplicate stack input: {a / 'stack.json'} and {b / 'stack.json'}"


def test_journeys_doc_wins_and_keeps_trimmed_from_json(tmp_path):
    copy_full(tmp_path)
    bundle = _load(tmp_path)
    assert [c["id"] for c in bundle.journeys()["candidates"]] == ["J1", "J2", "J4"]
    assert [t["id"] for t in bundle.trimmed()] == ["J3"]
    assert "journeys: using journeys.md (confirmed); journeys.json supplies trimmed candidates only" in bundle.notes
    assert "personas: using the personas embedded in journeys.md (confirmed)" in bundle.notes
    assert len(bundle.personas()["personas"]) == 4


def test_only_journeys_doc_supplies_personas_too(tmp_path):
    copy_full(tmp_path, ["journeys.md"])
    bundle = _load(tmp_path, ["journeys.md"])
    assert len(bundle.personas()["personas"]) == 4
    assert "Personas" not in bundle.absent()
    assert "Confirmed journeys doc" not in bundle.absent()
    assert bundle.notes == []


def test_only_journeys_json_has_no_personas(tmp_path):
    copy_full(tmp_path, ["journeys.json"])
    bundle = _load(tmp_path, ["journeys.json"])
    assert bundle.personas() is None
    assert "Personas" in bundle.absent()
    assert len(bundle.journeys()["candidates"]) == 4
    assert [t["id"] for t in bundle.trimmed()] == ["J3"]


def test_journeys_doc_block_rules(tmp_path):
    doc = tmp_path / "journeys.md"
    block = (FULL / "journeys.md").read_text(encoding="utf-8")
    doc.write_text("# Journeys\n\nNo block here.\n", encoding="utf-8")
    with pytest.raises(ReportInputError, match=r"journeys\.md: no fenced json block"):
        load_bundle([InputSpec(doc)])
    doc.write_text(block.rsplit("```", 1)[0], encoding="utf-8")
    with pytest.raises(ReportInputError, match=r"journeys\.md: the last json block is unterminated"):
        load_bundle([InputSpec(doc)])
    doc.write_text('```json\n{"contract_version": "1.0.0"}\n```\n\n' + block, encoding="utf-8")
    bundle = load_bundle([InputSpec(doc, SCHEMAS["journeys.md"])])
    assert [c["id"] for c in bundle.journeys()["candidates"]] == ["J1", "J2", "J4"]
    assert bundle.inputs["journeys-doc"].validated is True


def test_journeys_doc_block_missing_keys_is_rejected(tmp_path):
    doc = tmp_path / "journeys.md"
    doc.write_text('```json\n{"contract_version": "1.0.0"}\n```\n', encoding="utf-8")
    with pytest.raises(ReportInputError, match=r"journeys\.md:\$: missing required property 'candidates'"):
        load_bundle([InputSpec(doc)])


def test_synthesis_exposure_is_preferred(tmp_path):
    copy_full(tmp_path, ["synthesis.json", "synthesis.exposure.json"])
    bundle = _load(tmp_path, ["synthesis.json", "synthesis.exposure.json"])
    assert bundle.synthesis() is bundle.data("synthesis-exposure")
    assert "synthesis: using synthesis.exposure.json" in bundle.notes
    only = _load(tmp_path, ["synthesis.json"])
    assert only.synthesis() is only.data("synthesis")
    assert only.notes == []


def test_arazzo_recognized_by_name_and_by_content(tmp_path):
    copy_full(tmp_path, ["shop.arazzo.yaml"])
    text = (FULL / "shop.arazzo.yaml").read_bytes()
    (tmp_path / "workflows.yaml").write_bytes(text)
    (tmp_path / "notes.yaml").write_text("- a\n- b\n", encoding="utf-8")
    bundle = load_bundle([InputSpec(tmp_path / "shop.arazzo.yaml")])
    assert bundle.inputs["arazzo"].name == "shop.arazzo.yaml"
    assert bundle.inputs["arazzo"].data == yaml.safe_load(text)
    bundle = load_bundle([InputSpec(tmp_path / "workflows.yaml"), InputSpec(tmp_path / "notes.yaml")])
    assert bundle.inputs["arazzo"].name == "workflows.yaml"
    assert [p.name for p in bundle.unrecognized] == ["notes.yaml"]
    (tmp_path / "arazzo.yaml").write_text("- a\n", encoding="utf-8")
    with pytest.raises(ReportInputError, match=r"arazzo\.yaml:\$: expected type object"):
        load_bundle([InputSpec(tmp_path / "arazzo.yaml")])
    (tmp_path / "broken.yaml").write_text("a: [1, 2\nb: {", encoding="utf-8")
    with pytest.raises(ReportInputError, match=r"broken\.yaml: invalid YAML"):
        load_bundle([InputSpec(tmp_path / "broken.yaml")])


def test_openapi_json_and_yaml_load_the_same_data():
    as_yaml = load_bundle([], FULL / "openapi.yaml").inputs["openapi"]
    as_json = load_bundle([], FULL / "openapi.json").inputs["openapi"]
    assert as_yaml.data == as_json.data
    assert as_yaml.kind == "openapi" and as_yaml.validated is False


def test_openapi_must_be_a_mapping(tmp_path):
    path = tmp_path / "openapi.yaml"
    path.write_text("- a\n", encoding="utf-8")
    with pytest.raises(ReportInputError, match=r"openapi\.yaml:\$: expected type object"):
        load_bundle([], path)


def test_schema_ref_resolves_inside_the_schema_directory(tmp_path):
    copy_full(tmp_path, ["synthesis.json"])
    bundle = load_bundle([InputSpec(tmp_path / "synthesis.json", SCHEMAS["synthesis.json"])])
    assert bundle.inputs["synthesis"].validated is True
    # an invalid nested category is reached through the $ref
    _edit_json(
        tmp_path / "synthesis.json",
        lambda d: d["inventory"]["categories"]["package"].__setitem__("status", "bogus"),
    )
    with pytest.raises(ReportInputError, match=r"synthesis\.json:\$\.inventory\.categories\.package\.status"):
        load_bundle([InputSpec(tmp_path / "synthesis.json", SCHEMAS["synthesis.json"])])
    schemas = tmp_path / "schemas"
    schemas.mkdir()
    (tmp_path / "outside.json").write_text("{}", encoding="utf-8")
    escaping = schemas / "synthesis.schema.json"
    escaping.write_text(
        '{"type": "object", "properties": {"inventory": {"$ref": "../outside.json"}}}', encoding="utf-8"
    )
    with pytest.raises(ReportInputError, match="resolves outside"):
        load_bundle([InputSpec(tmp_path / "synthesis.json", escaping)])


@pytest.mark.parametrize("name", ["shop.arazzo.yaml", "extra.json", "notes.txt"])
def test_a_schema_path_must_be_readable_for_every_input(tmp_path, name):
    if name == "shop.arazzo.yaml":
        copy_full(tmp_path, [name])
    else:
        (tmp_path / name).write_text('{"a": 1}', encoding="utf-8")
    with pytest.raises(ReportInputError, match=r"does-not-exist\.json: cannot read input"):
        load_bundle([InputSpec(tmp_path / name, tmp_path / "does-not-exist.json")])


def test_a_schema_that_cannot_be_applied_is_noted(tmp_path):
    copy_full(tmp_path, ["shop.arazzo.yaml"])
    (tmp_path / "extra.json").write_text('{"a": 1}', encoding="utf-8")
    schema = SCHEMAS["stack.json"]
    bundle = load_bundle([InputSpec(tmp_path / "shop.arazzo.yaml", schema), InputSpec(tmp_path / "extra.json", schema)])
    assert bundle.inputs["arazzo"].validated is False
    assert [p.name for p in bundle.unrecognized] == ["extra.json"]
    assert bundle.notes == [
        "shop.arazzo.yaml: schema stack.schema.json was not applied; Arazzo is read structurally, without a schema",
        "extra.json: schema stack.schema.json was not applied; the input was not recognized",
    ]


def test_journeys_doc_is_recognized_under_any_name(tmp_path):
    shutil.copyfile(FULL / "journeys.md", tmp_path / "customer-journeys.md")
    bundle = load_bundle([InputSpec(tmp_path / "customer-journeys.md", SCHEMAS["journeys.md"])])
    assert bundle.inputs["journeys-doc"].name == "customer-journeys.md"
    assert bundle.inputs["journeys-doc"].validated is True
    assert bundle.unrecognized == []
    copy_full(tmp_path, ["journeys.json", "personas.json"])
    bundle = load_bundle(
        [
            InputSpec(tmp_path / "customer-journeys.md"),
            InputSpec(tmp_path / "journeys.json"),
            InputSpec(tmp_path / "personas.json"),
        ]
    )
    assert (
        "journeys: using customer-journeys.md (confirmed); journeys.json supplies trimmed candidates only"
        in bundle.notes
    )
    assert "personas: using the personas embedded in customer-journeys.md (confirmed)" in bundle.notes


def test_renamed_journeys_doc_links_workflows(tmp_path):
    shutil.copyfile(FULL / "journeys.md", tmp_path / "customer-journeys.md")
    copy_full(tmp_path, ["shop.arazzo.yaml"])
    model = build_model(
        load_bundle([InputSpec(tmp_path / "customer-journeys.md"), InputSpec(tmp_path / "shop.arazzo.yaml")])
    )
    assert {w.workflow_id: w.journey_id for w in model.workflows} == {
        "J1": "J1",
        "J2-cancel-order": "J2",
        "J2-cancel-failure": "J2",
        "health-probe": None,
    }


@pytest.mark.parametrize(
    "body",
    [
        "# notes\nno block here\n",
        "```yaml\na: 1\n```\n",
        '```json\n{"a": 1}\n```\n',
        "```json\n[1]\n```\n",
        "```json\n{not json\n```\n",
        '```json\n{"candidates": []',
        '```json\n{"contract_version": "1.0.0", "candidates": []}\n```',
    ],
)
def test_other_markdown_stays_unrecognized(tmp_path, body):
    (tmp_path / "notes.md").write_text(body, encoding="utf-8")
    bundle = load_bundle([InputSpec(tmp_path / "notes.md")])
    assert [p.name for p in bundle.unrecognized] == ["notes.md"]


def test_a_recognized_renamed_doc_is_still_validated(tmp_path):
    block = json.dumps({"contract_version": "9.9.9", "candidates": [], "sources_read": []})
    (tmp_path / "customer-journeys.md").write_text(f"# J\n\n```json\n{block}\n```\n", encoding="utf-8")
    with pytest.raises(ReportInputError, match=r"customer-journeys\.md:\$\.contract_version: unsupported version"):
        load_bundle([InputSpec(tmp_path / "customer-journeys.md")])


def test_duplicate_journey_id_is_reported_once(tmp_path):
    copy_full(tmp_path, ["journeys.json"])
    _edit_json(tmp_path / "journeys.json", lambda d: d["candidates"].append(dict(d["candidates"][0])))
    bundle = _load(tmp_path, ["journeys.json"], openapi=False)
    assert len([d for d in bundle.diagnostics if "duplicate" in d and "'J1'" in d]) == 1


def test_reference_diagnostics_name_id_and_file(tmp_path):
    copy_full(tmp_path, ["journeys.json", "personas.json", "access-matrix.json"])
    _edit_json(tmp_path / "journeys.json", lambda d: d["candidates"][1].__setitem__("depends_on", ["J9"]))
    _edit_json(tmp_path / "access-matrix.json", lambda d: d["cells"][0].__setitem__("persona_id", "P99"))
    bundle = _load(tmp_path, openapi=False)
    assert "journeys.json:$.candidates[1].depends_on[0]: unresolved journey identifier 'J9'" in bundle.diagnostics
    assert any(d.startswith("access-matrix.json:$.cells[0].persona_id") and "'P99'" in d for d in bundle.diagnostics)
    assert len(bundle.diagnostics) == len(set(bundle.diagnostics))


def test_duplicate_and_dangling_docs_ids_are_reported(tmp_path):
    copy_full(tmp_path, ["docs.json"])

    def edit(d):
        d["requirements"].append(dict(d["requirements"][0]))
        d["requirements"][0]["source_refs"] = [{"corpus_id": "nope", "anchor": "x"}]

    _edit_json(tmp_path / "docs.json", edit)
    bundle = _load(tmp_path, ["docs.json"], openapi=False)
    assert any("duplicate requirement identifier" in d for d in bundle.diagnostics)
    assert any("unresolved corpus identifier 'nope'" in d for d in bundle.diagnostics)


def test_checks_run_only_when_their_contracts_are_present(tmp_path):
    copy_full(tmp_path, ["access-matrix.json"])
    assert _load(tmp_path, ["access-matrix.json"], openapi=False).diagnostics == []


def test_matrix_without_personas_notes_unchecked_ids(tmp_path):
    copy_full(tmp_path, ["journeys.json", "access-matrix.json"])
    bundle = _load(tmp_path, ["journeys.json", "access-matrix.json"], openapi=False)
    assert "access-matrix.json: persona ids not checked; personas.json not supplied" in bundle.diagnostics


def test_malformed_unvalidated_data_does_not_crash_diagnostics(tmp_path):
    copy_full(tmp_path, ["journeys.json", "docs.json"])
    _edit_json(tmp_path / "journeys.json", _set("candidates", "oops"))
    _edit_json(tmp_path / "docs.json", _set("corpus", 5))
    bundle = load_bundle([InputSpec(tmp_path / "journeys.json"), InputSpec(tmp_path / "docs.json")])
    assert any("candidates" in d for d in bundle.diagnostics)


def test_schema_ref_to_a_missing_sibling_is_a_report_error(tmp_path):
    copy_full(tmp_path, ["synthesis.json"])
    schema = tmp_path / "synthesis.schema.json"
    schema.write_text(
        '{"type": "object", "properties": {"inventory": {"$ref": "missing.schema.json"}}}', encoding="utf-8"
    )
    with pytest.raises(ReportInputError, match=r"synthesis\.schema\.json: .*missing\.schema\.json"):
        load_bundle([InputSpec(tmp_path / "synthesis.json", schema)])


def test_required_keys_are_checked_even_when_the_schema_is_permissive(tmp_path):
    copy_full(tmp_path, ["stack.json"])
    permissive = tmp_path / "permissive.schema.json"
    permissive.write_text("{}", encoding="utf-8")
    _edit_json(tmp_path / "stack.json", _drop("inventory"))
    with pytest.raises(ReportInputError, match=r"stack\.json:\$: missing required property 'inventory'"):
        load_bundle([InputSpec(tmp_path / "stack.json", permissive)])


def test_a_loose_file_names_the_run_it_says_it_belongs_to(tmp_path):
    copy_full(tmp_path, ["stack.json"])
    named = tmp_path / "stack.20261206T141503Z-3fa9c1.json"
    shutil.copyfile(tmp_path / "stack.json", named)
    assert load_bundle([InputSpec(named)]).inputs["stack"].run_id == "20261206T141503Z-3fa9c1"
    _edit_json(tmp_path / "stack.json", lambda d: d.update(run_id="20261206T141503Z-aaaaaa"))
    assert load_bundle([InputSpec(tmp_path / "stack.json")]).inputs["stack"].run_id == "20261206T141503Z-aaaaaa"


def test_an_input_that_is_not_a_regular_file_is_refused_without_blocking(tmp_path):
    import os
    import signal

    fifo = tmp_path / "stack.json"
    os.mkfifo(fifo)

    def _timeout(*_):
        raise TimeoutError("read blocked on a FIFO")

    previous = signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(5)
    try:
        with pytest.raises(ReportInputError, match="not a regular file"):
            load_bundle([InputSpec(fifo)])
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def test_a_summaries_draft_that_is_a_fifo_is_refused_without_blocking(tmp_path):
    import os
    import signal

    from runreport.summaries import schema_errors

    fifo = tmp_path / "summaries.json"
    os.mkfifo(fifo)

    def _timeout(*_):
        raise TimeoutError("read blocked on a FIFO")

    previous = signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(5)
    try:
        errors = schema_errors(fifo)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    assert errors and "not a regular file" in errors[0]


@pytest.mark.parametrize(
    ("exposure", "synthesis", "notes"),
    [
        ({}, {}, ["synthesis: using synthesis.exposure.json"]),
        ({}, [], ["synthesis: using synthesis.exposure.json"]),
        ([], {}, ["synthesis: using synthesis.json"]),
        ([], [], []),
    ],
)
def test_the_synthesis_note_names_the_file_in_use(tmp_path, exposure, synthesis, notes):
    loaded = {
        kind: inputs.LoadedInput(kind, name, tmp_path / name, None, data, False)
        for kind, name, data in (
            ("synthesis-exposure", "synthesis.exposure.json", exposure),
            ("synthesis", "synthesis.json", synthesis),
        )
    }
    assert inputs.assemble(loaded, [], []).notes == notes


@pytest.mark.parametrize(
    ("kind", "name"), [("synthesis-exposure", "synthesis.exposure.json"), ("synthesis", "synthesis.json")]
)
def test_the_synthesis_note_needs_both_files_loaded(tmp_path, kind, name):
    loaded = {kind: inputs.LoadedInput(kind, name, tmp_path / name, None, {}, False)}
    assert inputs.assemble(loaded, [], []).notes == []


def test_a_ref_run_reads_the_snapshots_journeys_document_not_the_working_trees(tmp_path):
    import runfiles
    from repobuilder import git_commit_all, git_init
    from runreport.runinputs import load_run_bundle

    block = (FULL / "journeys.md").read_text(encoding="utf-8")
    snapshot_doc = block.replace('"id": "J1"', '"id": "JSNAP"', 1)
    target = tmp_path / "project"
    (target / "docs").mkdir(parents=True)
    (target / "docs" / "journeys.md").write_text(snapshot_doc, encoding="utf-8")
    git_commit_all(git_init(target))
    (target / "docs" / "journeys.md").write_text(block, encoding="utf-8")  # the working tree moved on
    run = runfiles.open_run(target, skill="report:run-report", ref="HEAD")
    assert run.scan_root != target
    (run.scan_root / "docs").mkdir(parents=True)  # the checkout of the commit, as the scan step lays it down
    (run.scan_root / "docs" / "journeys.md").write_text(snapshot_doc, encoding="utf-8")
    doc_ids = [c["id"] for c in load_run_bundle(run).journeys()["candidates"]]
    assert "JSNAP" in doc_ids and "J1" not in doc_ids


def test_an_input_is_read_from_the_checked_descriptor(tmp_path, monkeypatch):
    import os

    copy_full(tmp_path, ["stack.json"])

    real_stat = os.stat
    watched = (tmp_path / "stack.json").resolve()

    def no_path_stat(path, *args, **kwargs):
        if isinstance(path, (str, os.PathLike)) and Path(path) == watched:
            raise AssertionError("a path-based stat was used on the input")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", no_path_stat)
    assert "stack" in load_bundle([InputSpec(tmp_path / "stack.json")]).inputs


def test_a_symlinked_journeys_document_is_refused_and_the_message_names_the_link(tmp_path):
    copy_full(tmp_path / "real", ["journeys.md"])
    link = tmp_path / "docs" / "journeys.md"
    link.parent.mkdir()
    link.symlink_to(tmp_path / "real" / "journeys.md")
    with pytest.raises(ReportInputError) as raised:
        load_bundle([InputSpec(link)])
    message = str(raised.value)
    assert f"{link} is a symbolic link" in message
    assert "the run reads only regular files: point it at the file itself" in message


def test_a_symlinked_openapi_spec_is_still_followed(tmp_path):
    # a spec path comes from .local/openapi/config.yaml, which keeps it inside the repository: a link there is the user's
    copy_full(tmp_path / "real", ["openapi.yaml"])
    link = tmp_path / "api" / "openapi.yaml"
    link.parent.mkdir()
    link.symlink_to(tmp_path / "real" / "openapi.yaml")
    bundle = load_bundle([], link)
    assert bundle.inputs["openapi"].name == "openapi.yaml"
