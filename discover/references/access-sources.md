# Access sources

Reference for `discover:access-matrix`: where authorization is decided, how to map a
check to a persona, how to decide a cell, and what counts as a conflict between
documentation and code.

## Where authorization is decided

- **Router-level middleware.** Authentication and authorization middleware registered on
  a router or route group. Note its scope: which routes it covers and which are
  registered outside it.
- **Per-handler guards, decorators and annotations.** Role, scope and permission checks
  on a single handler or controller.
- **Policy engines and their rule files.** OPA or Rego, Casbin, Cedar and similar:
  read the rules, not only the call that invokes them.
- **Role and permission tables.** Role enums, permission maps, seed data and migrations
  that grant a role its permissions.
- **Gateway and ingress configuration.** Route rules, JWT or scope requirements and
  allow lists at an API gateway, reverse proxy or ingress.
- **Database row-level security.** Policies that restrict which rows a role can read or
  write, regardless of the application code.
- **Kubernetes RBAC and cloud IAM.** Roles, bindings and policies, for automation
  personas that act through a service account or workload identity.

## Mapping a check to a persona

1. Match the roles, scopes or groups a check tests against the persona's `roles[]`.
2. When `roles[]` does not decide it, use the persona's `evidence` and `authentication`:
   a check on "service account X" maps to the persona whose evidence names X.
3. A check that tests a role no persona carries maps to no persona; do not invent one.
   Note it in `assumptions[]`.

## Deciding a cell

| `access` | Evidence it needs | `basis` |
|---|---|---|
| `allowed` | Code shows the grant (a role check the persona passes, or a route demonstrably outside the authentication middleware), or a document states it and no code contradicts it | `code`, `docs` or `code_and_docs` |
| `denied` | Code shows the persona is refused (a role check it fails, an explicit deny rule), or a document states it | `code`, `docs` or `code_and_docs` |
| `conditional` | The grant depends on a condition (ownership, tenancy, a scope, a flag); `condition` states it in a sentence | `code`, `docs` or `code_and_docs` |
| `unknown` | No evidence, or only an inference; add an `assumptions[]` entry | `none` |

The absence of a check is never `allowed`: an unguarded handler may be protected by a
layer you did not read.

## The documented-only case

When a document states who may do something and the code shows no check either way, the
cell takes the documented verdict with `basis: docs`, `evidence` empty and
`doc_evidence` filled. When code evidence also exists and agrees, the basis is
`code_and_docs`.

## What counts as a conflict

A conflict is a cell where a document and the code give different verdicts: the
document says an `admin` may delete, the code lets any authenticated user. Record
`doc_code_conflict` as `{docs_say, code_says, note}`, where each reading is `allowed`,
`denied` or `conditional`. Set `access` to `code_says`, set `basis` to `code_and_docs`,
and do not adjudicate which side is right. A document that is merely silent is not a
conflict, and neither is a code check that no document mentions.

## Required fields

Every cell carries every key, always: `condition` (null unless the cell is
`conditional`), `evidence` (`[]` when there is none), `doc_evidence` (`[]` when there is
none) and `doc_code_conflict` (null when there is no conflict). A conflict whose
`code_says` is `conditional` also needs `condition` on the cell, because `access` takes
the code's reading. Each `assumptions[]` entry needs a `claim` and a `why_unconfirmed`.

## The closing rule

No evidence, no verdict: the cell is `unknown`.
