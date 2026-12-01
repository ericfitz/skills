"""Alarm definitions and compose health checks, read line by line.

Text, not a parse (depscanlib is stdlib-only). Only the declaration is
recorded: the resource, alert or service name and where it is, never an
expression, threshold, or health-check command.
ponytail: a Terraform alarm built with `for_each` over a map is one record
for the block; alarms in formats outside ALARM_FORMATS are not seen.
"""

import re

from repowalk import read_text

from depscanlib.k8s import doc_kind_and_name, split_docs

TERRAFORM_ALARM_TYPES = (
    "aws_cloudwatch_metric_alarm",
    "aws_cloudwatch_composite_alarm",
    "google_monitoring_alert_policy",
    "azurerm_monitor_metric_alert",
    "datadog_monitor",
    "grafana_rule_group",
)
HEALTH_CHECK_FORMATS = ("compose-healthcheck",)

TF_RESOURCE_RE = re.compile(r'^\s*resource\s+"([^"]+)"\s+"([^"]+)"')
ALERT_RE = re.compile(r'^\s*-\s+alert:\s*["\']?([^"\'\s#]+)')
SERVICES_RE = re.compile(r"^services:\s*(?:#.*)?$")
SERVICE_RE = re.compile(r"^  ([\w][\w.\-]*):\s*(?:#.*)?$")
HEALTHCHECK_RE = re.compile(r"^(\s+)healthcheck:\s*(?:#.*)?$")
DISABLE_RE = re.compile(r"^\s+disable:\s*[\"']?true[\"']?\s*(?:#.*)?$", re.IGNORECASE)


def _terraform(root, files):
    out = []
    for path in sorted(p for p in files.get("iac", []) if p.endswith(".tf")):
        for number, line in enumerate(read_text(root, path).splitlines(), start=1):
            m = TF_RESOURCE_RE.match(line)
            if m and m.group(1) in TERRAFORM_ALARM_TYPES:
                out.append(
                    {
                        "kind": "alarm",
                        "format": "terraform",
                        "resource_type": m.group(1),
                        "name": m.group(2),
                        "file": path,
                        "line": number,
                    }
                )
    return out


def _prometheus_rule(root, files):
    out = []
    for path in sorted(files.get("k8s", [])):
        for base, doc in split_docs(read_text(root, path).splitlines()):
            kind, name = doc_kind_and_name(doc)
            if kind != "PrometheusRule":
                continue
            for i, line in enumerate(doc):
                m = ALERT_RE.match(line)
                if m:
                    out.append(
                        {
                            "kind": "alarm",
                            "format": "prometheus-rule",
                            "resource": name,
                            "name": m.group(1),
                            "file": path,
                            "line": base + i,
                        }
                    )
    return out


ALARM_FORMATS = {"terraform": _terraform, "prometheus-rule": _prometheus_rule}


def _compose_services(lines):
    """Yield (name, first, last, [(index, line)...]) per service, one-indexed lines."""
    in_services, current = False, None
    for number, line in enumerate(lines, start=1):
        if line.strip() and not line[0].isspace() and not line.startswith("#"):
            if current:
                yield current
                current = None
            in_services = bool(SERVICES_RE.match(line))
            continue
        if not in_services:
            continue
        m = SERVICE_RE.match(line)
        if m:
            if current:
                yield current
            current = [m.group(1), number, number, []]
        elif current is not None:
            current[3].append((number, line))
            if line.strip() and not line.lstrip().startswith("#"):
                current[2] = number
    if current:
        yield current


def _compose(root, files):
    out = []
    for path in sorted(files.get("compose", [])):
        for name, first, last, body in _compose_services(read_text(root, path).splitlines()):
            for pos, (number, line) in enumerate(body):
                m = HEALTHCHECK_RE.match(line)
                if not m:
                    continue
                indent = len(m.group(1))
                disabled = False
                for _, nxt in body[pos + 1 :]:
                    if nxt.strip() and len(nxt) - len(nxt.lstrip()) <= indent:
                        break
                    if DISABLE_RE.match(nxt):
                        disabled = True
                if not disabled:
                    out.append(
                        {
                            "kind": "health_check",
                            "format": "compose-healthcheck",
                            "component": name,
                            "file": path,
                            "line": number,
                            "block_start": first,
                            "block_end": last,
                        }
                    )
    return out


def scan_alarms(root, files):
    """Return {"alarm_defs": [...], "health_checks": [...]}, each sorted by (file, line)."""
    alarms = [rec for scan in ALARM_FORMATS.values() for rec in scan(root, files)]
    checks = _compose(root, files)
    key = lambda r: (r["file"], r["line"])  # noqa: E731
    return {"alarm_defs": sorted(alarms, key=key), "health_checks": sorted(checks, key=key)}
