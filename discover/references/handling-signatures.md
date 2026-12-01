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
