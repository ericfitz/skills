# Handling signatures reference

What `depscan.py` matches in source to populate `findings.instrumentation_calls`
(metrics and error-level logs) and `findings.fallback_calls` (fallback
declarations), the evidence the resilience analysis uses to decide whether a
failure mode is handled and observed. This document is the spec for
`depscanlib/handling.py`'s `INSTRUMENTATION_PATTERNS` and `FALLBACK_PATTERNS`
tables; keep them in step. `failure-modes.json` says what each `kind` satisfies.

Each record is `{kind, call, file, line, language}`. Only the callee is
recorded, never the argument text.

Matching covers Go, Python and TypeScript/JavaScript, the same boundary as
`coverage.skipped`: files in any other language are unscanned for these two
keys as well, and are reported in `coverage.skipped` (its reason text is
unchanged and names the older keys only).

Matching is line-based: a multi-line construct is a silent miss, with no
`coverage.skipped` signal. Treat an absent record as unconfirmed, never as
confirmed absence. Info-level and debug-level logs are deliberately not matched.

## Instrumentation: Go

| Pattern | `call` | `kind` |
|---|---|---|
| `prometheus.New*` / `promauto.New*` constructor (Counter, Gauge, Histogram, Summary, optional `Vec`) | `promauto.NewCounterVec` | `metric` |
| `otel.Meter` | `otel.Meter` | `metric` |
| error- or warn-level call on `slog`, `log`, `logger`, `zap`, `logrus` (`Error`, `Errorf`, `Errorw`, `Warn`, `Warnf`, `Warnw`, `Fatal`, `Fatalf`) | `slog.Error` | `log` |

## Instrumentation: Python

| Pattern | `call` | `kind` |
|---|---|---|
| `prometheus_client` | `prometheus_client` | `metric` |
| `statsd.incr`, `increment`, `gauge`, `timing`, `histogram` | `statsd.incr` | `metric` |
| `get_meter` | `get_meter` | `metric` |
| `error`, `exception`, `warning`, `critical` on `logger`, `logging`, `log` | `logger.exception` | `log` |

## Instrumentation: TypeScript / JavaScript

| Pattern | `call` | `kind` |
|---|---|---|
| `prom-client` | `prom-client` | `metric` |
| `new Counter`, `Gauge`, `Histogram`, `Summary`, optionally qualified | `client.Counter` | `metric` |
| `error` or `warn` on `logger`, `log`, `console` | `logger.error` | `log` |

## Fallback: Go

| Pattern | `call` | `kind` |
|---|---|---|
| `hystrix.Do` / `hystrix.Go` | `hystrix.Do` | `fallback` |
| `fallback.<Constructor>` (failsafe-go) | `fallback.WithResult` | `fallback` |

## Fallback: Python

| Pattern | `call` | `kind` |
|---|---|---|
| `fallback_function=` keyword | `fallback_function` | `fallback` |

## Fallback: TypeScript / JavaScript

| Pattern | `call` | `kind` |
|---|---|---|
| `.fallback(` method (opossum, cockatiel) | `fallback` | `fallback` |

## Alarm and health-check formats

What `depscan.py` matches to populate `findings.alarm_defs` (alarm
definitions) and `findings.health_checks` (compose health checks), and what
`coverage.alarm_formats` lists. Line-based; only the declaration's name and
location are recorded, never an expression, threshold or command. A new format
is one function registered in `ALARM_FORMATS` plus a row here.

| Format | What is matched | Record |
|---|---|---|
| `terraform` | `resource "<type>" "<name>"` in a `.tf` file (`files.iac`) where `<type>` is one of `aws_cloudwatch_metric_alarm`, `aws_cloudwatch_composite_alarm`, `google_monitoring_alert_policy`, `azurerm_monitor_metric_alert`, `datadog_monitor`, `grafana_rule_group` | `kind: alarm`, `resource_type`, `name`, `file`, `line` |
| `prometheus-rule` | each `- alert: <Name>` line in a Kubernetes document of kind `PrometheusRule` (`files.k8s`) | `kind: alarm`, `resource` (the object's `metadata.name` or null), `name`, `file`, `line` |
| `compose-healthcheck` | a `healthcheck:` key under a compose service, skipped when the block sets `disable: true` | `kind: health_check`, `component`, `file`, `line`, `block_start`, `block_end` |

`coverage.alarm_formats` is the same list for every scan: it names the formats
the scan looks for, not formats in which a definition was found.

### Compose scan limits

The compose scan is line-based and matches only a service declared as a
two-space-indented, unquoted name directly under a top-level `services:` key,
and a bare `healthcheck:` key on a line of its own. It records nothing for:

- a compose file indented by anything other than two spaces (for example four);
- a quoted service name (`"db":` or `'db':`);
- an inline `healthcheck: {...}` mapping.

Each gives zero records while `compose-healthcheck` still appears in
`coverage.alarm_formats`. The miss is on the safe side: no record means no floor
evidence, so the sweep reads the file. Treat an absent record as unconfirmed,
never as proof that no health check exists.

## Known over-matches

Matching has no import or usage context, so it over-reports on the safe side
(a record is evidence to read, never proof of handling). A bare `new Counter(`
and a `fallback_function=` parameter declaration both match without any import
or call that uses them. A match inside a string literal or a comment is
recorded too. Only the callee name is recorded, so the argument text that would
tell the cases apart is never kept.
