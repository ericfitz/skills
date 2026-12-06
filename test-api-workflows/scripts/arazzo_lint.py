#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml"]
# ///
"""Lint an Arazzo document with vacuum and separate known auth-header noise from every other finding.

An OpenAPI spec that models auth through components.securitySchemes cannot declare the credential header as a
parameter, so vacuum's arazzo-parameter rule reports every step that passes it. This script classifies each
finding of a vacuum JSON report as known noise (an arazzo-parameter finding on a header that carries a security
scheme of the step's target operation) or as "other". Anything it cannot positively attribute is "other".

Usage:
    uv run --script arazzo_lint.py [TARGET] --run RUN_ID [--force]

The OpenAPI and Arazzo documents are the ``openapi_spec`` and ``arazzo_spec`` that the target's
``.local/openapi/config.yaml`` names (written by test-api-workflows:init). The vacuum report is the run's sealed
``arazzo.vacuum.json`` when there is one; without it the script runs vacuum itself. The classified findings are
always written to the run as ``arazzo.lint.json``; a second lint in one run needs --force.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

import runfiles

_EPILOG = """\
Exit codes:
  0  No finding other than known auth-header noise. One JSON summary on stdout.
  1  At least one other finding. One JSON summary on stdout.
  2  Usage or input error, or vacuum failed. One {"error": "..."} JSON line on stderr.
  3  vacuum is not on PATH and the run has no sealed arazzo.vacuum.json. One {"error": "..."} JSON line on stderr.
"""

RULE = "arazzo-parameter"
REPORT_KEY = "arazzo.vacuum.json"
FINDINGS_KEY = "arazzo.lint.json"
VACUUM_ARGV = ("vacuum", "lint", "-b", "-q", "--no-update-check", "--fail-severity", "none", "--format", "json")
VACUUM_TIMEOUT_SECONDS = 120
MAX_LISTED = 20
SEVERITIES = {0: "error", 1: "warn", 2: "info", 3: "hint"}
HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
_MESSAGE = re.compile(r'^parameter "(?P<name>[^"]+)" in header is not declared by the target operation$')
_OPERATION_PATH = re.compile(r"^\{\$sourceDescriptions\.(?P<source>[^.}]+)\.url\}#(?P<pointer>/.*)$")
_QUALIFIED_ID = re.compile(r"^\$sourceDescriptions\.(?P<source>[^.]+)\.(?P<id>.+)$")


class LintError(Exception):
    """A usage, input or tool error: exit 2."""


class VacuumMissing(Exception):
    """vacuum is not on PATH: exit 3."""


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise LintError(f"usage: {message}")


def _load_document(path, label):
    try:
        text = runfiles.read_regular_text(path)
        doc = json.loads(text) if str(path).endswith(".json") else yaml.safe_load(text)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise LintError(f"cannot read {label} {path}: {(str(exc).splitlines() or [type(exc).__name__])[0]}") from exc
    if not isinstance(doc, dict):
        raise LintError(f"{label} {path}: expected a mapping at the top level")
    return doc


def run_vacuum(arazzo_path):
    """Run vacuum on the Arazzo document and return its stdout (a JSON array of findings)."""
    if shutil.which("vacuum") is None:
        raise VacuumMissing(
            "vacuum is not on PATH; install it (brew install daveshanley/vacuum/vacuum) or seal a vacuum report "
            "as arazzo.vacuum.json in the run"
        )
    try:
        proc = subprocess.run(
            [*VACUUM_ARGV, str(arazzo_path)], capture_output=True, text=True, timeout=VACUUM_TIMEOUT_SECONDS
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise LintError(f"vacuum failed to run: {exc}") from exc
    if proc.returncode != 0:
        lines = (proc.stderr or proc.stdout).strip().splitlines()
        detail = lines[0] if lines else "no output"
        raise LintError(f"vacuum exited {proc.returncode}: {detail}")
    return proc.stdout


def parse_report(text, label):
    """Validate a vacuum (Spectral-shaped) JSON report and return its findings."""
    try:
        report = json.loads(text)
    except ValueError as exc:
        raise LintError(f"{label}: not JSON: {exc}") from exc
    if not isinstance(report, list):
        raise LintError(f"{label}: expected a JSON array of findings, got {type(report).__name__}")
    for i, entry in enumerate(report):
        where = f"{label}[{i}]"
        if not isinstance(entry, dict):
            raise LintError(f"{where}: expected an object")
        if not isinstance(entry.get("code"), str) or not entry["code"]:
            raise LintError(f"{where}.code: expected a non-empty string")
        if not isinstance(entry.get("message"), str):
            raise LintError(f"{where}.message: expected a string")
        path = entry.get("path")
        if not isinstance(path, list) or not all(_is_key(part) for part in path):
            raise LintError(f"{where}.path: expected an array of strings and integers")
        if not _is_index(entry.get("severity")) or entry["severity"] not in SEVERITIES:
            raise LintError(f"{where}.severity: unrecognized severity {entry.get('severity')!r}")
    return report


def _is_index(part):
    return isinstance(part, int) and not isinstance(part, bool)


def _is_key(part):
    return isinstance(part, str) or _is_index(part)


def _walk(doc, keys):
    """Follow keys through nested mappings and lists; None when any step does not resolve."""
    node = doc
    for key in keys:
        in_mapping = isinstance(node, dict) and isinstance(key, str) and key in node
        in_list = isinstance(node, list) and _is_index(key) and 0 <= key < len(node)
        if not (in_mapping or in_list):
            return None
        node = node[key]
    return node


def _operation(step, openapi, source_name):
    """The OpenAPI operation object a step targets, or None when it cannot be resolved to exactly one."""
    operation_id = step.get("operationId")
    if isinstance(operation_id, str):
        qualified = _QUALIFIED_ID.match(operation_id)
        if qualified and qualified.group("source") != source_name:
            return None
        wanted = qualified.group("id") if qualified else operation_id
        paths = openapi.get("paths")
        found = [
            item[method]
            for item in (paths.values() if isinstance(paths, dict) else [])
            if isinstance(item, dict)
            for method in HTTP_METHODS
            if isinstance(item.get(method), dict) and item[method].get("operationId") == wanted
        ]
        return found[0] if len(found) == 1 else None
    operation_path = step.get("operationPath")
    if isinstance(operation_path, str):
        match = _OPERATION_PATH.match(operation_path)
        if not match or match.group("source") != source_name:
            return None
        keys = [part.replace("~1", "/").replace("~0", "~") for part in match.group("pointer").split("/")[1:]]
        if len(keys) != 3 or keys[0] != "paths" or keys[2] not in HTTP_METHODS:
            return None
        target = _walk(openapi, keys)
        return target if isinstance(target, dict) else None
    return None


def _scheme_header(scheme):
    """The request header a security scheme travels in, or None when it is not one this script recognizes."""
    if not isinstance(scheme, dict):
        return None
    if scheme.get("type") == "http" and str(scheme.get("scheme", "")).lower() in ("bearer", "basic"):
        return "Authorization"
    if scheme.get("type") in ("oauth2", "openIdConnect"):
        return "Authorization"  # RFC 6750: OAuth 2.0 and OIDC tokens travel as "Authorization: Bearer"
    if scheme.get("type") == "apiKey" and scheme.get("in") == "header" and isinstance(scheme.get("name"), str):
        return scheme["name"]
    return None


def auth_headers(operation, openapi):
    """{lowercased header: (header, [scheme names])} for the operation's effective security."""
    security = operation["security"] if "security" in operation else openapi.get("security", [])
    schemes = _walk(openapi, ["components", "securitySchemes"])
    names = []
    for requirement in security if isinstance(security, list) else []:
        for name in requirement if isinstance(requirement, dict) else []:
            if isinstance(name, str) and name not in names:
                names.append(name)
    headers = {}
    for name in sorted(names):
        header = _scheme_header(schemes.get(name) if isinstance(schemes, dict) else None)
        if header is not None:
            headers.setdefault(header.lower(), (header, []))[1].append(name)
    return headers


def classify(findings, arazzo, openapi, arazzo_name):
    """Split findings into (noise, other). noise items are (finding, scheme label, header)."""
    noise, other = [], []
    sources = arazzo.get("sourceDescriptions")
    single_source = isinstance(sources, list) and len(sources) == 1
    source = sources[0] if single_source else None
    if not isinstance(source, dict) or source.get("type", "openapi") != "openapi":
        single_source = False
    for finding in findings:
        match = _known_noise(finding, arazzo, openapi, arazzo_name) if single_source else None
        if match is None:
            other.append(finding)
        else:
            noise.append((finding, *match))
    return noise, other


def _known_noise(finding, arazzo, openapi, arazzo_name):
    if finding["code"] != RULE:
        return None
    message = _MESSAGE.match(finding["message"])
    if not message:
        return None
    source = finding.get("source")
    if source is not None and (not isinstance(source, str) or Path(source).name != arazzo_name):
        return None
    path = finding["path"]
    if len(path) < 6 or path[0] != "workflows" or path[2] != "steps" or path[4] != "parameters":
        return None
    step = _walk(arazzo, path[:4])
    parameter = _walk(arazzo, path[:6])
    if not isinstance(step, dict) or not isinstance(parameter, dict):
        return None
    name = parameter.get("name")
    if parameter.get("in") != "header" or not isinstance(name, str) or name.lower() != message.group("name").lower():
        return None
    operation = _operation(step, openapi, arazzo["sourceDescriptions"][0].get("name"))
    if operation is None:
        return None
    hit = auth_headers(operation, openapi).get(name.lower())
    if hit is None:
        return None
    header, schemes = hit
    return ", ".join(schemes), header


def _line(finding):
    line = _walk(finding, ["range", "start", "line"])
    return line + 1 if _is_index(line) else None


def _row(finding):
    return {
        "code": finding["code"],
        "severity": SEVERITIES[finding["severity"]],
        "message": finding["message"],
        "path": finding["path"],
        "line": _line(finding),
    }


_REMOTE_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")


def skip_reason(arazzo, arazzo_path, openapi_path):
    """Why auth classification must be skipped (every finding becomes "other"), or None when it may run."""
    sources = arazzo.get("sourceDescriptions")
    count = len(sources) if isinstance(sources, list) else 0
    if count != 1:
        return f"auth classification skipped: {count} source descriptions declared, exactly 1 required"
    source = sources[0]
    if not isinstance(source, dict) or source.get("type", "openapi") != "openapi":
        kind = source.get("type") if isinstance(source, dict) else None
        return f"auth classification skipped: the source description is not an openapi source (type {kind!r})"
    url = source.get("url")
    if not isinstance(url, str) or not url:
        return "auth classification skipped: the source description has no url to tie to openapi_spec"
    if _REMOTE_URL.match(url):
        return f"auth classification skipped: the source description url {url} is remote, not tied to openapi_spec"
    target = Path(arazzo_path).parent / url
    try:
        same = target.exists() and os.path.samefile(target, openapi_path)
    except OSError:
        same = False
    if not same:
        return (
            f"auth classification skipped: the source description url {url} is not the openapi_spec file {openapi_path}"
        )
    return None


def summarize(noise, other, arazzo_path, openapi_path, reason=None):
    groups = {}
    for _finding, scheme, header in noise:
        groups[(scheme, header)] = groups.get((scheme, header), 0) + 1
    by_rule = {}
    for finding in other:
        by_rule[finding["code"]] = by_rule.get(finding["code"], 0) + 1
    notes = [reason] if reason else []
    return {
        "validator": "vacuum",
        "arazzo": str(arazzo_path),
        "openapi": str(openapi_path),
        "total": len(noise) + len(other),
        "known_noise": {
            "count": len(noise),
            "groups": [
                {"scheme": scheme, "header": header, "count": count}
                for (scheme, header), count in sorted(groups.items(), key=lambda item: (-item[1], item[0]))
            ],
        },
        "other": {
            "count": len(other),
            "by_rule": dict(sorted(by_rule.items())),
            "listed": min(len(other), MAX_LISTED),
            "findings": [_row(finding) for finding in other[:MAX_LISTED]],
        },
        "notes": notes,
        "clean": not other,
    }


def _detail(noise, other):
    return {
        "known_noise": [{**_row(finding), "scheme": scheme, "header": header} for finding, scheme, header in noise],
        "other": [_row(finding) for finding in other],
    }


INIT_REMEDY = "run /test-api-workflows:init in the target repository"


def _inside_top(top, real_top, key, value):
    """``value`` joined to the git top level; an absolute path, or one that resolves outside it, is refused."""
    escape = f"config key {key} is {value!r}, which is outside the repository; give a path relative to its top level"
    if os.path.isabs(value) or value.startswith("~"):
        raise LintError(escape)
    joined = top / os.path.normpath(value)
    real = Path(os.path.realpath(joined))
    if not (real == real_top or real_top in real.parents) or not (joined == top or top in joined.parents):
        raise LintError(escape)
    return joined


def _spec_paths(target):
    """(openapi, arazzo) paths named by ``.local/openapi/config.yaml``, relative to the target's git top level."""
    path = runfiles.local_dir(target, "openapi") / "config.yaml"
    try:
        text = runfiles.read_regular_text(path)
    except FileNotFoundError:
        raise LintError(f"no spec configuration at {path}; {INIT_REMEDY}") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise LintError(f"cannot read {path}: {exc}; {INIT_REMEDY}") from exc
    try:
        config = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise LintError(f"{path} is not valid YAML ({type(exc).__name__}); {INIT_REMEDY}") from exc
    if not isinstance(config, dict):
        raise LintError(f"{path}: expected a mapping at the top level; {INIT_REMEDY}")
    top = runfiles.resolve_target(None, Path(target))
    real_top = Path(os.path.realpath(top))
    paths = []
    for key in ("openapi_spec", "arazzo_spec"):
        value = config.get(key)
        if not isinstance(value, str) or not value.strip():
            raise LintError(f"{path}: {key} must be a non-empty string; {INIT_REMEDY}")
        paths.append(_inside_top(top, real_top, key, value))
    return tuple(paths)


def _saved_report(run):
    """(text, label) of the run's sealed vacuum report, or None when the run has none (a draft is never read)."""
    sealed = runfiles.sealed_path(run, REPORT_KEY)
    if not sealed.exists():
        return None
    return runfiles.read_text(run, REPORT_KEY), sealed.name


def _run(argv):
    parser = _Parser(
        description=__doc__, epilog=_EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False
    )
    parser.add_argument(
        "target", nargs="?", default=None, help="the project holding .local/openapi (default: this one)"
    )
    parser.add_argument("--run", required=True, help="run id of the arazzo skill's run, or latest")
    parser.add_argument("--force", action="store_true", help="replace this run's findings file")
    args = parser.parse_args(argv)

    target = runfiles.cli_target(args.target)
    run = runfiles.join_run(target, args.run, script=__file__)
    final = runfiles.sealed_path(run, FINDINGS_KEY)
    if final.exists() and not args.force:
        raise LintError(
            f"run {run.run_id}: {final.name} already exists; start a new run, or pass --force to replace it"
        )
    openapi_path, arazzo_path = _spec_paths(target)
    arazzo = _load_document(arazzo_path, "arazzo_spec")
    openapi = _load_document(openapi_path, "openapi_spec")
    if not isinstance(arazzo.get("workflows"), list):
        raise LintError(f"arazzo_spec {arazzo_path}: not an Arazzo document (no workflows array)")
    if not isinstance(openapi.get("paths"), dict):
        raise LintError(f"openapi_spec {openapi_path}: not an OpenAPI document (no paths mapping)")
    saved = _saved_report(run)
    if args.force:
        final.unlink(missing_ok=True)  # a failed run must not leave a previous run's file looking current
    if saved is None:
        text, label = run_vacuum(arazzo_path), "vacuum output"
    else:
        text, label = saved
    findings = parse_report(text, label)
    reason = skip_reason(arazzo, arazzo_path, openapi_path)
    if reason is None:
        noise, other = classify(findings, arazzo, openapi, arazzo_path.name)
    else:
        noise, other = [], list(findings)
    summary = summarize(noise, other, arazzo_path, openapi_path, reason)
    summary["findings_file"] = str(runfiles.write_json(run, FINDINGS_KEY, _detail(noise, other), force=args.force))
    print(json.dumps(summary, indent=2))
    return 0 if summary["clean"] else 1


def main(argv=None):
    try:
        return _run(argv)
    except VacuumMissing as exc:
        code, message = 3, str(exc)
    except (LintError, runfiles.RunFilesError) as exc:
        code, message = 2, str(exc)
    except Exception as exc:  # exit 1 means "other findings", so no crash may reach it
        code, message = 2, f"unexpected {type(exc).__name__}: {(str(exc).splitlines() or [''])[0]}"
    json.dump({"error": message}, sys.stderr)
    sys.stderr.write("\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
