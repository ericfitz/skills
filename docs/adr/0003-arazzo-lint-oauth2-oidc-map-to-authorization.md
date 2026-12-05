# ADR-0003: arazzo lint maps oauth2 and openIdConnect schemes to the Authorization header

Status: accepted (human decision, Eric Fitzgerald, 2026-12-05, confirming a ruling made during #143)

## Decision
`_scheme_header` in test-api-workflows/scripts/arazzo_lint.py maps oauth2 and openIdConnect security schemes to the
`Authorization` header (RFC 6750: such tokens travel as `Authorization: Bearer`). This goes beyond the #143 spec's literal
mapping (http bearer/basic and header apiKey only).

## Consequences
For operations secured by OAuth 2.0 or OIDC, vacuum lint noise about a missing Authorization header is classified as
known auth-header noise, not an unclassified finding.
