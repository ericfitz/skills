# tests/test_openapi_coupling.py
import json
import sys
import unittest
from pathlib import Path

import yaml

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "test-api-workflows" / "scripts"))

import arazzo_lint

INIT = REPO / "test-api-workflows" / "skills" / "init" / "SKILL.md"
ARAZZO = REPO / "test-api-workflows" / "skills" / "arazzo" / "SKILL.md"
AUTHORING = REPO / "test-api-workflows" / "references" / "arazzo-authoring.md"


class TestInitSkill(unittest.TestCase):
    def test_init_documents_the_pointer_file_and_idempotence(self):
        text = INIT.read_text(encoding="utf-8")
        self.assertIn(".local/openapi/config.yaml", text)
        self.assertIn("openapi_spec", text)
        self.assertIn("arazzo_spec", text)
        # exists -> print and stop
        self.assertIn("already exists", text)

    def test_init_runs_the_discovery_script_and_offers_three_choices(self):
        text = INIT.read_text(encoding="utf-8")
        self.assertIn("${CLAUDE_PLUGIN_ROOT}/scripts/find_specs.py", text)
        lower = text.lower()
        self.assertIn("accept", lower)
        self.assertIn("type a path", lower)
        self.assertIn("cancel", lower)

    def test_init_never_finishes_without_a_verified_spec(self):
        lower = INIT.read_text(encoding="utf-8").lower()
        self.assertIn("never finish without", lower)

    def test_init_handles_gitignore_and_offers_apis_yaml(self):
        text = INIT.read_text(encoding="utf-8")
        self.assertIn(".gitignore", text)
        self.assertIn("apis.yaml", text)

    def test_init_reads_cats_config_as_hint_only(self):
        text = " ".join(INIT.read_text(encoding="utf-8").split())
        self.assertIn('"<local>/cats/config.yaml"', text)
        self.assertIn("additional hint", text)
        self.assertNotIn("cats_tool.py", text)


class TestArazzoSkill(unittest.TestCase):
    def test_arazzo_preflight_offers_to_run_init_and_itest_design(self):
        text = ARAZZO.read_text(encoding="utf-8")
        self.assertIn("/test-api-workflows:init", text)
        self.assertIn("/test-integration:integration-test-plan", text)
        self.assertIn("offer", text.lower())

    def test_arazzo_reads_the_journeys_doc_itest_emits(self):
        # Cross-plugin consistency: same well-known path test-integration:integration-test-plan writes.
        arazzo = ARAZZO.read_text(encoding="utf-8")
        itest = (REPO / "test-integration" / "skills" / "integration-test-plan" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("docs/journeys.md", arazzo)
        self.assertIn("docs/journeys.md", itest)

    def test_the_journeys_document_has_one_path(self):
        arazzo = ARAZZO.read_text(encoding="utf-8")
        shortcut = (REPO / "test-api-workflows" / "skills" / "api-workflows" / "SKILL.md").read_text(encoding="utf-8")
        for name, text in (("arazzo", arazzo), ("api-workflows", shortcut)):
            with self.subTest(skill=name):
                self.assertNotIn("[journeys-doc-path]", text)
                self.assertIn("docs/journeys.md", text)
        self.assertNotIn("journeys-doc-path", shortcut.split("---", 2)[1])

    def test_a_ruleset_report_needs_a_new_run_after_the_document_is_fixed(self):
        text = " ".join(ARAZZO.read_text(encoding="utf-8").split())
        self.assertIn("The report seals once, so a `--force` rerun reads the same report", text)
        self.assertIn("a ruleset report needs a new run (`runfiles.py open`)", text)

    def test_arazzo_hands_the_report_its_own_run(self):
        text = " ".join(ARAZZO.read_text(encoding="utf-8").split())
        self.assertIn("handing it `[path] --run <run_id>`", text)
        self.assertNotIn("--run latest", text)

    def test_arazzo_documents_gate_version_and_overwrite_protection(self):
        text = ARAZZO.read_text(encoding="utf-8")
        lower = text.lower()
        self.assertIn("gate", lower)
        self.assertIn("arazzo: 1.0.1", text)
        self.assertIn("arazzo.yaml", text)
        self.assertIn("overwrit", lower)

    def test_arazzo_flags_non_api_journeys_instead_of_forcing(self):
        lower = ARAZZO.read_text(encoding="utf-8").lower()
        self.assertIn("not api-shaped", lower)

    def test_arazzo_reports_when_no_external_validator_ran(self):
        lower = " ".join(ARAZZO.read_text(encoding="utf-8").lower().split())
        self.assertIn("or that none did", lower)

    def test_arazzo_skips_trimmed_journeys_and_reads_older_docs(self):
        text = ARAZZO.read_text(encoding="utf-8")
        for word in ("trimmed", "cluster", "as before"):
            with self.subTest(word=word):
                self.assertIn(word, text)
        self.assertIn("trimmed", AUTHORING.read_text(encoding="utf-8"))

    def test_arazzo_prose_fallback_and_skip_criterion(self):
        text = " ".join(ARAZZO.read_text(encoding="utf-8").split())
        self.assertIn("skip the Personas and Trimmed journeys sections", text)
        self.assertIn("not the persona's kind", text)

    def test_arazzo_never_touches_cats_tooling(self):
        self.assertNotIn("cats_tool.py", ARAZZO.read_text(encoding="utf-8"))


def _section(text, start, end):
    return text[text.index(start) : text.index(end)]


def _flat(text):
    return " ".join(text.split())


class TestArazzoAuthLint(unittest.TestCase):
    """Issue #143: auth headers backed by a security scheme are known lint noise, everything else is a finding."""

    def setUp(self):
        self.skill = ARAZZO.read_text(encoding="utf-8")
        self.reference = AUTHORING.read_text(encoding="utf-8")

    def test_validation_runs_the_lint_script_and_requires_zero_other_findings(self):
        validation = _flat(_section(self.skill, "## Validation", "## Run report"))
        command = "uv run --script ${CLAUDE_PLUGIN_ROOT}/scripts/arazzo_lint.py [path] --run <run_id>"
        self.assertIn(command, validation)
        self.assertIn("Fallback validators apply only on exit 3 (vacuum absent)", _flat(self.skill))
        self.assertTrue((REPO / "test-api-workflows" / "scripts" / "arazzo_lint.py").is_file())
        for needle in (
            "zero findings other than known auth-header noise",
            "a warning or a hint counts",
            "Never report success while `other.count` is above zero",
            "`known_noise.groups[]`",
            "`arazzo-parameter` findings are known noise: the `<header>`",
            "header carries the `<scheme>` security scheme",
            "never reclassify a finding by hand",
            "for a scheme the reference does not map is never known noise. Leave it in the document",
            "say that validation did not succeed for that reason",
            "`notes[]`",
            "rule (`code`)",
            "Only the first `other.listed` findings appear (the cap is `MAX_LISTED`, 20)",
            "all of them are in the run's `arazzo.lint.json`",
            "run the script again with `--force`",
            "Never strip an approved auth header to get a clean lint",
            "success needs zero findings",
            "Exit 2 is never success",
            "starts with `vacuum exited`",
            "Step 2 and step 3 do not apply to exit 2",
            "Only on exit 3 (no vacuum), validate with",
            "`runfiles.py seal [path] --run <run_id> arazzo.vacuum.json`",
            "run `vacuum lint --format json` with that ruleset yourself",
            "does not run vacuum",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, validation)

    def test_validation_names_every_exit_code_the_script_documents(self):
        validation = _section(self.skill, "## Validation", "## Run report")
        codes = [line.split()[0] for line in arazzo_lint._EPILOG.splitlines()[1:] if line.strip()]
        self.assertEqual(codes, ["0", "1", "2", "3"])
        for code in codes:
            with self.subTest(code=code):
                self.assertIn(f"- **{code}**:", validation)

    def test_summary_fields_the_skill_names_are_the_ones_the_script_prints(self):
        summary = arazzo_lint.summarize([], [], "a.yaml", "o.yaml", 1)
        self.assertEqual(set(summary["known_noise"]), {"count", "groups"})
        self.assertEqual(set(summary["other"]), {"count", "by_rule", "listed", "findings"})
        self.assertIn("notes", summary)

    def test_mapping_gate_and_emission_cover_credentials_and_linted_fields(self):
        mapping = _flat(_section(self.skill, "## Mapping", "## Human gate"))
        self.assertIn("Every step carries a non-empty `description`", mapping)
        self.assertIn('authoring reference\'s "Authentication" section', mapping)
        self.assertIn("never write a credential value into the document", mapping)
        self.assertIn("no effective security gets no credential parameter", mapping)
        self.assertIn("an oauth2 or openIdConnect scheme", mapping)
        self.assertIn("than bearer or basic such as digest, any other type) is called out at the gate", mapping)
        self.assertIn("pick one mapped scheme and name it at the gate", mapping)
        gate = _flat(_section(self.skill, "## Human gate", "## Emission"))
        self.assertIn("security scheme each workflow authenticates with", gate)
        emission = _flat(_section(self.skill, "## Emission", "## Validation"))
        self.assertIn("non-empty `summary` and `description`", emission)
        self.assertIn("exactly one `sourceDescriptions` entry", emission)

    def test_reference_authentication_section_matches_the_script(self):
        auth = _section(self.reference, "## Authentication", "## Mapping doctrine")
        for needle in (
            "components.securitySchemes",
            "| `type: http`, `scheme: bearer` | `Authorization`",
            "| `type: http`, `scheme: basic` | `Authorization`",
            "| `type: oauth2`, `type: openIdConnect` | `Authorization`",
            "| `type: apiKey`, `in: header` | the scheme's `name`",
            "(`apiKey` in query or cookie, `mutualTLS`, `http` with another scheme such as `digest`, an unrecognized type) | not mapped",
            "`security: []` means none",
            "`http` with another scheme such as `digest`",
            "its `source`, when present, names this Arazzo document",
            "### Known lint noise",
            "`arazzo-parameter`",
            "scripts/arazzo_lint.py",
            "exactly one source description, whose `type` is `openapi` or absent",
            "a qualified `operationId` or `operationPath` names that source description",
            "a remote `http(s)` url or a different file skips classification",
            "Only inline step-level header parameters classify",
            "emit auth headers inline on each step",
        ):
            with self.subTest(needle=needle):
                self.assertIn(_flat(needle), _flat(auth))
        quoted = 'parameter "authorization" in header is not declared by the target operation'
        self.assertIn(quoted, auth)
        self.assertIsNotNone(arazzo_lint._MESSAGE.match(quoted))
        self.assertEqual(arazzo_lint.RULE, "arazzo-parameter")
        mapped = (
            ({"type": "http", "scheme": "bearer"}, "Authorization"),
            ({"type": "http", "scheme": "basic"}, "Authorization"),
            ({"type": "oauth2"}, "Authorization"),
            ({"type": "openIdConnect"}, "Authorization"),
            ({"type": "apiKey", "in": "header", "name": "X-Api-Key"}, "X-Api-Key"),
        )
        for scheme, header in mapped:
            with self.subTest(scheme=scheme):
                self.assertEqual(arazzo_lint._scheme_header(scheme), header)
        unmapped = (
            {"type": "mutualTLS"},
            {"type": "apiKey", "in": "query", "name": "k"},
            {"type": "apiKey", "in": "cookie", "name": "k"},
            {"type": "http", "scheme": "digest"},
            {"type": "somethingNew"},
        )
        for scheme in unmapped:
            with self.subTest(scheme=scheme):
                self.assertIsNone(arazzo_lint._scheme_header(scheme))

    def test_reference_shapes_carry_the_fields_the_linter_requires(self):
        skeleton = _section(self.reference, "## Document skeleton", "## Step shape")
        self.assertIn("\n  summary: ", skeleton)
        self.assertIn("\n  description: ", skeleton)
        auth_example = yaml.safe_load(
            _section(self.reference, "## Authentication", "### Known lint noise").split("```yaml\n")[1].split("```")[0]
        )
        self.assertEqual(auth_example["steps"][0]["parameters"][0]["name"], "Authorization")
        self.assertTrue(auth_example["steps"][0]["description"])
        worked_section = self.reference[self.reference.index("### Worked example") :]
        worked = yaml.safe_load(worked_section.split("```yaml\n")[1].split("```")[0])
        for step in worked[0]["steps"]:
            self.assertTrue(step.get("description"), step["stepId"])

    def test_requirements_name_the_lint_script(self):
        data = json.loads((REPO / "test-api-workflows" / "requirements.json").read_text(encoding="utf-8"))
        why = {tool["name"]: tool["why"] for tool in data["tools"]}
        self.assertIn("scripts/arazzo_lint.py", why["uv"])
        self.assertIn("classifies auth-header lint noise", why["vacuum"])


if __name__ == "__main__":
    unittest.main()
