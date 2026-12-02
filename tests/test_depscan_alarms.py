# tests/test_depscan_alarms.py
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from depscanlib import alarms, resources
from depscanlib.alarms import TERRAFORM_ALARM_TYPES
from depscanlib.report import build_scan
from repobuilder import build_repo

TF = "".join(f'resource "{t}" "r{i}" {{\n}}\n' for i, t in enumerate(TERRAFORM_ALARM_TYPES)) + (
    'resource "aws_s3_bucket" "b" {\n}\n'
)

RULES = """\
apiVersion: apps/v1
kind: Deployment
metadata:
  name: web
---
apiVersion: monitoring.coreos.com/v1
kind: PrometheusRule
metadata:
  name: db-rules
spec:
  groups:
    - name: db
      rules:
        - alert: PostgresDown
          expr: up == 0
        - alert: PostgresSlow
          expr: slow > 1
"""

CONFIGMAP = """\
apiVersion: v1
kind: ConfigMap
metadata:
  name: cm
data:
  rules: |
    - alert: X
"""

COMPOSE = """\
services:
  api:
    image: api:1
  postgres:
    image: postgres:16
    healthcheck:
      test: ["CMD", "mysqladmin", "ping", "-phunter2"]
      interval: 5s

volumes:
  data: {}
"""

COMPOSE_DISABLED = """\
services:
  db:
    image: postgres:16
    healthcheck:
      disable: true
"""


class AlarmScanTest(unittest.TestCase):
    def scan(self, files):
        with tempfile.TemporaryDirectory() as tmp:
            return build_scan(build_repo(tmp, files))

    def test_terraform_alarm_resources(self):
        got = self.scan({"infra/alarms.tf": TF})["findings"]["alarm_defs"]
        self.assertEqual(len(got), 6)
        self.assertEqual([r["resource_type"] for r in got], list(TERRAFORM_ALARM_TYPES))
        self.assertEqual([r["line"] for r in got], [1, 3, 5, 7, 9, 11])
        self.assertEqual(got[0]["name"], "r0")
        self.assertEqual({r["format"] for r in got}, {"terraform"})

    def test_tfvars_and_bicep_are_not_scanned(self):
        line = 'resource "aws_cloudwatch_metric_alarm" "a" {\n}\n'
        got = self.scan({"x.tfvars": line, "x.bicep": line})["findings"]["alarm_defs"]
        self.assertEqual(got, [])

    def test_prometheus_rule_alerts(self):
        got = self.scan({"k8s/rules.yml": RULES})["findings"]["alarm_defs"]
        self.assertEqual(
            [(r["name"], r["resource"], r["line"]) for r in got],
            [("PostgresDown", "db-rules", 14), ("PostgresSlow", "db-rules", 16)],
        )
        self.assertEqual({r["format"] for r in got}, {"prometheus-rule"})

    def test_alert_key_outside_a_prometheus_rule_is_ignored(self):
        self.assertEqual(self.scan({"k8s/cm.yml": CONFIGMAP})["findings"]["alarm_defs"], [])

    def test_compose_healthcheck_block(self):
        got = self.scan({"docker-compose.yml": COMPOSE})["findings"]["health_checks"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["component"], "postgres")
        self.assertEqual((got[0]["line"], got[0]["block_start"], got[0]["block_end"]), (6, 4, 8))

    def test_disabled_healthcheck_is_skipped(self):
        self.assertEqual(self.scan({"compose.yml": COMPOSE_DISABLED})["findings"]["health_checks"], [])

    def test_healthcheck_command_is_never_recorded(self):
        findings = self.scan({"docker-compose.yml": COMPOSE})["findings"]
        self.assertNotIn("hunter2", json.dumps(findings))
        self.assertEqual(
            set(findings["health_checks"][0]),
            {"kind", "format", "component", "file", "line", "block_start", "block_end", "path_class"},
        )

    def test_coverage_names_the_alarm_formats(self):
        cov = self.scan({"docker-compose.yml": COMPOSE})["coverage"]
        self.assertEqual(cov["alarm_formats"], ["compose-healthcheck", "prometheus-rule", "terraform"])
        self.assertEqual(cov["confidence"], "high")

    def test_records_carry_path_class(self):
        got = self.scan({"infra/a.tf": TF, "tests/b.tf": TF, "docker-compose.yml": COMPOSE})["findings"]
        self.assertEqual(
            {r["file"]: r["path_class"] for r in got["alarm_defs"]}, {"infra/a.tf": "first-party", "tests/b.tf": "test"}
        )
        self.assertEqual(got["health_checks"][0]["path_class"], "first-party")


class TestSharedPatterns(unittest.TestCase):
    def test_service_re_is_the_one_in_resources(self):
        self.assertIs(alarms.SERVICE_RE, resources.SERVICE_RE)


if __name__ == "__main__":
    unittest.main()
