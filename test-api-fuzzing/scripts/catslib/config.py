"""Discovery, parsing and validation of .local/cats/config.yaml."""

from __future__ import annotations

import os
import shlex
import string
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

import runfiles

SUPPORTED_VERSIONS = {1}

TOP_LEVEL_KEYS = {
    "version",
    "spec",
    "server",
    "health_url",
    "false_positives",
    "retain_raw_report",
    "allow_suppressing_5xx",
    "identities",
    "default_identity",
    "auth",
    "hooks",
    "cats",
    "allow_port_forward",
    "max_connection_error_pct",
    "max_unauthenticated_pct",
    "keep_runs",
}
CATS_KEYS = {
    "http_methods",
    "max_requests_per_minute",
    "ref_data",
    "fixtures",
    "skip_field_format",
    "skip_field",
    "skip_fuzzers",
    "skip_fuzzers_for_extension",
    "skip_paths",
    "headers",
    "extra_args",
}
HOOK_KEYS = {"seed", "pre_run", "post_run"}
REQUIRED = ("spec", "server", "false_positives", "identities")


class ConfigError(Exception):
    """Raised with an actionable message when a config is missing or invalid."""


@dataclass(frozen=True)
class Identity:
    name: str
    token_cmd: str


@dataclass(frozen=True)
class Hooks:
    seed: str | None = None
    pre_run: str | None = None
    post_run: str | None = None


@dataclass(frozen=True)
class CatsOptions:
    # No field defaults here: `load_config` is the sole constructor and always
    # passes every field explicitly, applying its own defaults (mirrored in
    # render_init_config) for absent config keys. Defaults on both sides had
    # nothing keeping them in sync — editing this dataclass had no effect.
    http_methods: list[str]
    max_requests_per_minute: int
    ref_data: Path | None
    # Path to a fixture manifest describing the seeded ids this campaign
    # substitutes, and a GET that proves each is still alive. Optional: when
    # unset the fixture-integrity gates are skipped entirely, so a repo that
    # does not seed keeps working unchanged.
    fixtures: Path | None
    skip_field_format: list[str]
    skip_field: list[str]
    skip_fuzzers: list[str]
    skip_fuzzers_for_extension: list[dict[str, Any]]
    skip_paths: list[str]
    headers: dict[str, str]
    extra_args: list[str]


@dataclass(frozen=True)
class Config:
    repo_root: Path
    config_path: Path
    spec: Path
    server: str
    health_url: str
    results_dir: Path
    false_positives: Path
    retain_raw_report: bool
    allow_suppressing_5xx: bool
    allow_port_forward: bool
    max_connection_error_pct: float
    max_unauthenticated_pct: float
    keep_runs: int
    identities: dict[str, Identity]
    default_identity: str
    auth_header: str
    auth_template: str
    hooks: Hooks
    cats: CatsOptions

    def identity(self, name: str | None) -> Identity:
        key = name or self.default_identity
        if key not in self.identities:
            raise ConfigError(f"{self.config_path}: unknown identity {key!r}; configured: {sorted(self.identities)}")
        return self.identities[key]


def _reject_unknown(section: Any, allowed: set[str], where: str, path: Path) -> None:
    if not isinstance(section, dict):
        raise ConfigError(f"{path}: '{where}' must be a mapping")
    unknown = sorted(str(k) for k in set(section) - allowed)
    if unknown:
        raise ConfigError(f"{path}: unknown key(s) in {where}: {', '.join(unknown)}")


def _require_str(value: Any, key: str, path: Path) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{path}: '{key}' must be a string, got {type(value).__name__}")
    return value


def _require_list(value: Any, key: str, path: Path) -> list:
    if not isinstance(value, list):
        raise ConfigError(f"{path}: '{key}' must be a list, got {type(value).__name__}")
    return value


def _require_bool(value: Any, key: str, path: Path, default: bool) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ConfigError(f"{path}: '{key}' must be a boolean, got {type(value).__name__}")
    return value


def _require_pct(value: Any, key: str, path: Path, default: float) -> float:
    if value is None:
        return default
    try:
        pct = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{path}: '{key}' must be a number, got {value!r}") from exc
    if not 0.0 <= pct <= 100.0:
        raise ConfigError(f"{path}: '{key}' must be between 0 and 100, got {pct!r}")
    return pct


def _require_nonneg_int(value: Any, key: str, path: Path, default: int) -> int:
    if value is None:
        return default
    # bool is an int subclass in Python (isinstance(True, int) is True), so a
    # naive isinstance(value, int) check would silently accept `keep_runs: true`
    # as 1 — reject bools explicitly before the int check.
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{path}: '{key}' must be a non-negative integer, got {value!r}")
    if value < 0:
        raise ConfigError(f"{path}: '{key}' must be a non-negative integer, got {value!r}")
    return value


def _validate_auth_template(template: str, path: Path) -> None:
    """Reject any replacement field other than 'token' before it ever reaches
    `.format(token=token)` at call time — an unknown field name raises an
    uncaught KeyError there, and a bare `{}` raises IndexError."""
    for _literal, field_name, _spec, _conversion in string.Formatter().parse(template):
        if field_name is not None and field_name != "token":
            raise ConfigError(
                f"{path}: 'auth.template' has unsupported placeholder {{{field_name}}}; only {{token}} is allowed"
            )


def _refuse_tracked(path: Path) -> None:
    """Refuse a file git tracks, or a link to one: it came with the repository, and the config names shell commands.

    So does a file reached through a tracked link in place of `.local/` or a directory below it.
    """
    parts = path.parts
    depth = len(parts) - parts.index(".local") - 1 if ".local" in parts else 0
    for candidate in (path, path.resolve(), *list(path.parents)[:depth]):
        tracked = runfiles.tracked_file(candidate)
        if tracked is not None:
            raise ConfigError(
                f"{path} is not used: git tracks {tracked}, so it came with the repository. If it is yours, "
                "`git rm --cached` that file and ignore `.local/`."
            )


def load_config(path: Path, repo_root: Path | None = None) -> Config:
    """Load *path*; *repo_root* defaults to the directory holding its `.local/`.

    Refused when git tracks it, or a file under `.local/` that it names.
    """
    _refuse_tracked(path)
    try:
        raw = yaml.safe_load(path.read_text()) or {}
    except OSError as exc:
        raise ConfigError(f"{path}: cannot read config: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise ConfigError(f"{path}: not valid UTF-8: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: invalid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: top level must be a mapping")

    version = raw.get("version", 1)
    if version not in SUPPORTED_VERSIONS:
        raise ConfigError(f"{path}: unsupported version {version!r}; supported: {sorted(SUPPORTED_VERSIONS)}")
    # The results directory sits beside the config, in the `.local/` that holds it
    # (the main checkout's, for a linked worktree); repo_root is the tree the spec,
    # rules and hooks resolve against (resolved: callers compare paths).
    local_root = path.parents[2].resolve()
    repo_root = local_root if repo_root is None else repo_root.resolve()
    fixed = local_root / ".local" / "cats" / "results"
    if "results_dir" in raw:
        value = raw["results_dir"]
        message = (
            f"{path}: 'results_dir' is no longer a setting: results are always written to {fixed}. Delete that line."
        )
        if isinstance(value, str) and value.strip():
            old = Path(os.path.normpath(local_root / value.strip()))
            # Offer the move only for a directory distinct from the fixed one and
            # neither containing it (".", "..") nor inside it: a blind mv there
            # would move the repository, its parent, or a directory onto itself.
            if old != fixed and not fixed.is_relative_to(old) and not old.is_relative_to(fixed):
                q_fixed, q_old = shlex.quote(str(fixed)), shlex.quote(str(old))
                message += (
                    f" If {old} holds earlier results, move them once: mkdir -p {q_fixed} && mv {q_old}/* {q_fixed}/"
                )
        raise ConfigError(message)
    _reject_unknown(raw, TOP_LEVEL_KEYS, "top level", path)
    for key in REQUIRED:
        if not raw.get(key):
            raise ConfigError(f"{path}: missing required key {key!r}")

    spec_raw = _require_str(raw["spec"], "spec", path)
    server_raw = _require_str(raw["server"], "server", path)
    false_positives_raw = _require_str(raw["false_positives"], "false_positives", path)

    health_url_value = raw.get("health_url")
    if health_url_value is not None:
        health_url_raw = _require_str(health_url_value, "health_url", path)
        if not health_url_raw:
            raise ConfigError(f"{path}: 'health_url' must not be empty; omit it to default to 'server'")
    else:
        health_url_raw = server_raw

    identities_raw = raw["identities"]
    if not isinstance(identities_raw, dict) or not identities_raw:
        raise ConfigError(f"{path}: 'identities' must be a non-empty mapping")
    identities: dict[str, Identity] = {}
    for name, spec in identities_raw.items():
        if not isinstance(spec, dict) or not spec.get("token_cmd"):
            raise ConfigError(f"{path}: identity {name!r} needs a 'token_cmd'")
        token_cmd = _require_str(spec["token_cmd"], f"identities.{name}.token_cmd", path)
        identities[name] = Identity(name=name, token_cmd=token_cmd)

    default_identity = raw.get("default_identity") or next(iter(identities))
    if default_identity not in identities:
        raise ConfigError(f"{path}: default_identity {default_identity!r} is not defined in 'identities'")

    auth = raw.get("auth") or {}
    _reject_unknown(auth, {"header", "template"}, "auth", path)
    auth_header = auth.get("header") or "Authorization"
    auth_template = auth.get("template") or "Bearer {token}"
    _validate_auth_template(auth_template, path)

    hooks_raw = raw.get("hooks") or {}
    _reject_unknown(hooks_raw, HOOK_KEYS, "hooks", path)
    hooks = Hooks(
        seed=hooks_raw.get("seed") or None,
        pre_run=hooks_raw.get("pre_run") or None,
        post_run=hooks_raw.get("post_run") or None,
    )

    cats_raw = raw.get("cats") or {}
    _reject_unknown(cats_raw, CATS_KEYS, "cats", path)

    http_methods_value = cats_raw.get("http_methods")
    http_methods = (
        _require_list(http_methods_value, "cats.http_methods", path)
        if http_methods_value is not None
        else ["POST", "PUT", "GET", "DELETE", "PATCH"]
    )

    mrpm_raw = cats_raw.get("max_requests_per_minute", 3000)
    try:
        max_requests_per_minute = int(mrpm_raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{path}: 'cats.max_requests_per_minute' must be an integer, got {mrpm_raw!r}") from exc

    ref_data_value = cats_raw.get("ref_data")
    if ref_data_value is not None:
        ref_data_str = _require_str(ref_data_value, "cats.ref_data", path)
        if not ref_data_str:
            raise ConfigError(f"{path}: 'cats.ref_data' must not be empty; omit it to leave unset")
        ref_data = repo_root / ref_data_str
    else:
        ref_data = None

    fixtures_value = cats_raw.get("fixtures")
    if fixtures_value is not None:
        fixtures_str = _require_str(fixtures_value, "cats.fixtures", path)
        if not fixtures_str:
            raise ConfigError(f"{path}: 'cats.fixtures' must not be empty; omit it to leave unset")
        fixtures = repo_root / fixtures_str
    else:
        fixtures = None

    skip_field_format = _require_list(cats_raw.get("skip_field_format", []), "cats.skip_field_format", path)
    skip_field = _require_list(cats_raw.get("skip_field", []), "cats.skip_field", path)
    skip_fuzzers = _require_list(cats_raw.get("skip_fuzzers", []), "cats.skip_fuzzers", path)
    skip_fuzzers_for_extension = _require_list(
        cats_raw.get("skip_fuzzers_for_extension", []), "cats.skip_fuzzers_for_extension", path
    )
    skip_paths = _require_list(cats_raw.get("skip_paths", []), "cats.skip_paths", path)
    extra_args = _require_list(cats_raw.get("extra_args", []), "cats.extra_args", path)

    headers_raw = cats_raw.get("headers") or {}
    if not isinstance(headers_raw, dict):
        raise ConfigError(
            f"{path}: 'cats.headers' must be a mapping of header name to value, got {type(headers_raw).__name__}"
        )
    headers: dict[str, str] = {}
    for name, value in headers_raw.items():
        if not isinstance(name, str):
            raise ConfigError(f"{path}: 'cats.headers' keys must be strings, got {name!r}")
        # These headers share one file with the auth header, so a name collision
        # would silently overwrite the bearer token and produce an entirely
        # unauthenticated campaign that still looks like it ran.
        if name.lower() == auth_header.lower():
            raise ConfigError(
                f"{path}: 'cats.headers' may not set {name!r} — that is 'auth.header', "
                "which the tool populates with the resolved bearer token"
            )
        headers[name] = _require_str(value, f"cats.headers.{name}", path)

    for entry in skip_fuzzers_for_extension:
        if not isinstance(entry, dict) or not {"extension", "fuzzers"} <= set(entry):
            raise ConfigError(f"{path}: each skip_fuzzers_for_extension entry needs 'extension' and 'fuzzers'")

    cats_opts = CatsOptions(
        http_methods=http_methods,
        max_requests_per_minute=max_requests_per_minute,
        ref_data=ref_data,
        fixtures=fixtures,
        skip_field_format=skip_field_format,
        skip_field=skip_field,
        skip_fuzzers=skip_fuzzers,
        skip_fuzzers_for_extension=skip_fuzzers_for_extension,
        skip_paths=skip_paths,
        headers=headers,
        extra_args=extra_args,
    )

    for named in (spec_raw, false_positives_raw, cats_raw.get("ref_data"), cats_raw.get("fixtures")):
        if named is not None and ".local" in Path(os.path.normpath(named)).parts:
            _refuse_tracked(repo_root / named)

    return Config(
        repo_root=repo_root,
        config_path=path,
        spec=repo_root / spec_raw,
        server=server_raw.rstrip("/"),
        health_url=health_url_raw.rstrip("/"),
        results_dir=fixed,
        false_positives=repo_root / false_positives_raw,
        retain_raw_report=_require_bool(raw.get("retain_raw_report"), "retain_raw_report", path, False),
        allow_suppressing_5xx=_require_bool(raw.get("allow_suppressing_5xx"), "allow_suppressing_5xx", path, False),
        allow_port_forward=_require_bool(raw.get("allow_port_forward"), "allow_port_forward", path, False),
        max_connection_error_pct=_require_pct(
            raw.get("max_connection_error_pct"), "max_connection_error_pct", path, 1.0
        ),
        max_unauthenticated_pct=_require_pct(raw.get("max_unauthenticated_pct"), "max_unauthenticated_pct", path, 5.0),
        keep_runs=_require_nonneg_int(raw.get("keep_runs"), "keep_runs", path, 5),
        identities=identities,
        default_identity=default_identity,
        auth_header=auth_header,
        auth_template=auth_template,
        hooks=hooks,
        cats=cats_opts,
    )


INITIAL_RULES_YAML = """# CATS false-positive rules.
#
# Rules are evaluated in file order; the FIRST match wins and its id is recorded
# on the test row. Only 'error' and 'warn' results are classified.
#
# Fields: result, response_code, fuzzer, path, contract_path, method, url, scenario,
#         result_reason, result_details, any_text (reason + details), response_body,
#         response_content_type, request_body, json_body.<dotted.path>,
#         request_header.<name>
# Operators: equals (bare scalar), in, not_equals, contains, contains_any,
#            contains_all, starts_with, starts_with_any, ends_with, matches, exists
# equals/in/not_equals are case-sensitive; the rest are case-insensitive.
version: 1
rules:
  - id: RATE_LIMIT_429
    why: Rate limiting is infrastructure protection, not API behavior under test.
    when: {response_code: 429}

  - id: CONNECTION_ERROR_999
    why: CATS reports 999 for transport/connection failures, not API defects.
    when: {response_code: 999}
"""


def render_init_config(*, spec: str, server: str, health_url: str, rules: str) -> str:
    return f"""# CATS tooling configuration (machine-local; not committed).
version: 1

spec: {spec}
server: {server}
health_url: {health_url}
false_positives: {rules}

# Delete the raw CATS report after a successful parse (it is large and redundant
# once results are in SQLite). Set to true to keep it.
retain_raw_report: false
# Refuse any rule that would suppress a 5xx response.
allow_suppressing_5xx: false
# Refuse to fuzz through a kubectl port-forward bound to `server`'s port — a
# userspace forward silently drops requests under load, producing a run that
# looks clean but never reached most of the API. Set to true only if you
# understand and accept that risk (or use `run --allow-port-forward`).
allow_port_forward: false
# Maximum percentage of tests that may fail with a connection error (CATS
# codes 953/999) before a completed run is considered invalid and latest.db
# is not updated to point at it.
max_connection_error_pct: 1.0
# Maximum percentage of tests that may get an unexpected 401 (CATS result error
# or warn, and no false-positive rule matches) before a completed run is
# considered invalid. A campaign that loses its credential
# partway through keeps making requests and keeps recording results, but every
# one of them exercises the unauthenticated path -- the run looks complete and
# is worthless. 401s that CATS expected (BypassAuthentication and friends fuzz
# the auth header on purpose) are recorded as success and not counted. See
# `cats.skip_paths` for the usual cause: an endpoint that revokes the caller's
# own token.
max_unauthenticated_pct: 5.0
# How many of the most recent per-run databases (cats-results.<run_id>.db) to
# keep; older ones are deleted after a successful run. Each run's database is
# roughly 1.4 GB, so the default keeps the results directory near 7 GB while
# still allowing run-over-run comparison across a normal fix-verify cycle.
# Set to 0 to disable pruning entirely. `latest.db`'s target is always kept
# regardless of this setting. A run that may still be in progress (unfinished,
# or still executing) is never pruned; one that has not changed for 24 hours is
# presumed crashed. Only a successful, uncontaminated run prunes —
# see `run --no-prune` to skip pruning for a single invocation.
keep_runs: 5

identities:
  default:
    # Command printing a bearer token on stdout. Nothing else may go to stdout.
    token_cmd: "echo REPLACE_ME"
default_identity: default
auth:
  header: Authorization
  template: "Bearer {{token}}"

# Shell commands run at pipeline stages, in the order pre_run -> seed -> fuzz
# -> post_run. pre_run comes FIRST so a repo can reset whatever the previous
# campaign left behind (cleared rate-limit keys, most obviously) before the
# seed's own burst of API calls, not after it.
# Each receives CATS_SERVER, CATS_SPEC, CATS_RESULTS_DIR, CATS_REPORT_DIR,
# CATS_RUN_ID and CATS_IDENTITY; post_run also gets CATS_DB and CATS_EXIT_CODE.
hooks:
  seed: ""
  pre_run: ""
  post_run: ""

cats:
  http_methods: [POST, PUT, GET, DELETE, PATCH]
  max_requests_per_minute: 3000
  # ref_data: test/cats/cats-test-data.yml
  # Fixture manifest written by the seed hook: the seeded ids this campaign
  # substitutes, each with a GET that proves it is still alive. Enables the
  # fixture-integrity gates -- one after seeding (fixtures must exist before
  # fuzzing starts) and one after the campaign (a fixture the campaign DELETEd
  # out from under itself makes the run contaminated, because every later test
  # nested under it ran against a 404). Omit to skip both gates.
  # fixtures: test/cats/cats-fixtures.json
  skip_field_format: []
  skip_field: []
  skip_fuzzers: []
  skip_fuzzers_for_extension: []
  # Paths excluded from the campaign entirely. Reserve this for endpoints that
  # destroy the campaign's own ability to keep testing -- above all anything
  # that revokes the caller's credential (a self-logout endpoint will happily
  # blacklist the bearer token CATS is fuzzing with, and every request after
  # that point runs unauthenticated). Fuzz those on their own instead:
  # `cats_tool.py run --path /me/logout`, where losing the token at the end
  # costs nothing.
  skip_paths: []
  # Extra request headers sent on every fuzz request, merged into the same
  # generated headers file as the bearer token. Use this rather than a -H in
  # extra_args. A header named the same as `auth.header` is rejected, so the
  # token can never be silently displaced.
  headers: {{}}
  # A file named in extra_args must be an absolute path: CATS runs in the run's
  # scratch directory, not in the directory you ran the command from.
  extra_args: ["--printExecutionStatistics"]
"""
