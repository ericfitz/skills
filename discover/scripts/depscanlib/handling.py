"""Instrumentation and fallback call matching for Go, Python and JS/TS.

Only the callee is recorded, never the argument text. Documented for humans in
references/handling-signatures.md; keep the two in step.
"""

import re

_GO_LOGGERS = r"(?:slog|log|logger|zap|logrus)"

# (compiled pattern with exactly one capture group for the callee, kind).
INSTRUMENTATION_PATTERNS = {
    "go": [
        (re.compile(r"\b((?:prometheus|promauto)\.New(?:Counter|Gauge|Histogram|Summary)(?:Vec)?)\s*\("), "metric"),
        (re.compile(r"\b(otel\.Meter)\s*\("), "metric"),
        (re.compile(r"\b(" + _GO_LOGGERS + r"\.(?:Error|Errorf|Errorw|Warn|Warnf|Warnw|Fatal|Fatalf))\s*\("), "log"),
    ],
    "python": [
        (re.compile(r"\b(prometheus_client)\b"), "metric"),
        (re.compile(r"\b(statsd\.(?:incr|increment|gauge|timing|histogram))\s*\("), "metric"),
        (re.compile(r"\b(get_meter)\s*\("), "metric"),
        (re.compile(r"\b((?:logger|logging|log)\.(?:error|exception|warning|critical))\s*\("), "log"),
    ],
    "js": [
        (re.compile(r"""['"](prom-client)['"]"""), "metric"),
        (re.compile(r"\bnew\s+((?:[\w$]+\.)*(?:Counter|Gauge|Histogram|Summary))\s*\("), "metric"),
        (re.compile(r"\b((?:logger|log|console)\.(?:error|warn))\s*\("), "log"),
    ],
}
INSTRUMENTATION_PATTERNS["ts"] = INSTRUMENTATION_PATTERNS["js"]

FALLBACK_PATTERNS = {
    "go": [
        (re.compile(r"\b(hystrix\.(?:Do|Go))\s*\("), "fallback"),
        (re.compile(r"\b(fallback\.[A-Z]\w*)\s*\("), "fallback"),
    ],
    "python": [(re.compile(r"\b(fallback_function)\s*=(?!=)"), "fallback")],
    "js": [(re.compile(r"\.(fallback)\s*\("), "fallback")],
}
FALLBACK_PATTERNS["ts"] = FALLBACK_PATTERNS["js"]


def _match(patterns, path, language, number, line, out):
    for pattern, kind in patterns.get(language, []):
        for match in pattern.finditer(line):
            out.append({"kind": kind, "call": match.group(1), "file": path, "line": number, "language": language})


def scan_handling_line(path, language, number, line, instrumentation_out, fallback_out):
    """Append instrumentation and fallback records for one source line."""
    _match(INSTRUMENTATION_PATTERNS, path, language, number, line, instrumentation_out)
    _match(FALLBACK_PATTERNS, path, language, number, line, fallback_out)
