# ADR-0001: discover:synthesize saves synthesis.json in its own run dir

Status: accepted (human decision, Eric Fitzgerald, 2026-12-05, #148). Partly superseded by ADR 0004 (#156): the run
dir is no longer keyed on repository and commit, a later run never replaces an earlier run's file, and chaos-plan no
longer passes `--synthesis`; the core below, that synthesize saves its contract and replies with a path, stands.

## Context
`discover:synthesize` replied with the whole synthesis contract, and its consumers (exposure, chaos-plan, resilience,
dependency-report, dependency-model) rewrote that reply into a file. #145 fixed the same problem for `discover:journeys`
by handing it a run dir. Synthesize differs: it always has its own depscan run dir, keyed on repository and commit.

## Decision
Option A: synthesize always saves and validates `<run_dir>/synthesis.json` in its own run dir and replies with the path
and a summary, never the contract text. Consumers take that path. chaos-plan passes it as `--synthesis` and hands the
same file to exposure, so exposure does not re-run synthesize.

Rejected: Option B (save only when handed a dir). It would have synthesize working across two directories in a chaos-plan
run, and consumers would keep rewriting the reply.

## Consequences
A standalone `/discover:synthesize` no longer prints the contract. A later synthesize run for the same repository and
commit replaces the file. Plan: docs/superpowers/plans/2026-12-05-148-synthesize-save-clause.md. Follow-ups: #154.
