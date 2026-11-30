# Dynamic-loading signatures reference

What `depscan.py` matches in source to populate `findings.dynamic_loads`: the
places where first-party code loads something at run time that a manifest does
not show. This document is the spec for `depscanlib/source.py`'s
`DYNAMIC_LOAD_PATTERNS` table; keep the two in step, because a pattern added to
one without the other is a coverage gap in one direction or a stale claim in
the other.

Each record is `{kind, call, file, line, language}`, and `build_scan` adds
`path_class`. `call` is the callee name as matched (`importlib.import_module`,
`Class.forName`), and `kind` is one of `dynamic-import`, `native-library`,
`reflective-class`, `jdbc-driver`.

**Arguments are never recorded.** A loading site's argument can be a connection
string, a credential or a path built from user input, and the scan index is
handed to every discovery skill and written to disk. The record carries the
callee and the location only; a skill that needs the argument opens the
`file:line` itself and decides what to say about it.

Matching is line-based. A call split across lines is a silent miss, and a call
inside a comment or a string is a possible false match. A computed `require` or
`import` is a site; a call whose only argument is one plain string literal on
the same line (`require("express")`, `import("./static.js")`) is not, because a
literal names its target and the manifest already shows it. `x.require(n)` and
`require.resolve(n)` are not sites.

Java, Kotlin, C and C++ are matched for this finding only. Their files stay
counted in `coverage.skipped`, because `env_refs` and `resilience_calls` still
do not cover them.

How `package` attributes a site to an inventory package is in
`skills/package/SKILL.md`. No site found never means a package is confirmed
bundled: it means no site matched these patterns.

## Python

| Pattern | `call` | `kind` |
|---|---|---|
| `importlib.import_module(...)` | `importlib.import_module` | `dynamic-import` |
| `__import__(...)` | `__import__` | `dynamic-import` |
| `CDLL(...)` (e.g. `ctypes.CDLL`) | `CDLL` | `native-library` |
| `cdll.LoadLibrary(...)` | `cdll.LoadLibrary` | `native-library` |

## Go

| Pattern | `call` | `kind` |
|---|---|---|
| `plugin.Open(...)` | `plugin.Open` | `native-library` |

## TypeScript / JavaScript

| Pattern | `call` | `kind` |
|---|---|---|
| `require(...)` with a computed argument | `require` | `dynamic-import` |
| `import(...)` with a computed argument | `import` | `dynamic-import` |
| `process.dlopen(...)` | `process.dlopen` | `native-library` |

## Java / Kotlin

| Pattern | `call` | `kind` |
|---|---|---|
| `Class.forName(...)` | `Class.forName` | `reflective-class` |
| `DriverManager.getConnection(...)` | `DriverManager.getConnection` | `jdbc-driver` |
| `DriverManager.registerDriver(...)` | `DriverManager.registerDriver` | `jdbc-driver` |

## C / C++

| Pattern | `call` | `kind` |
|---|---|---|
| `dlopen(...)` | `dlopen` | `native-library` |
