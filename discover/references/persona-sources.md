# Persona sources

Reference for `discover:personas`: where evidence of a system's users comes from,
strongest first, how to find automation personas, how to merge names, and what does
not qualify as a persona at all.

## Source priority

1. **The `docs` contract's actors.** `requirements[].actors`, `journey_evidence[].actor`
   and `glossary[]` record who the project's own documents say uses the system, in its
   own words. Use those names.
2. **Role and permission definitions.** Role enums, permission tables, policy files and
   scope lists name the kinds of user the code distinguishes.
3. **Authorization middleware and guards.** A guard that tests a role or scope shows who
   is expected to reach the code behind it.
4. **Route groups and UI areas.** An `/admin` route group or a separate operator console
   implies a kind of user even when no role is named.
5. **CLI commands.** Commands scoped to operators or maintainers imply the persona that
   runs them.

## The automation pass

Run this pass on every repository; it may not be skipped. One bullet per kind, with
where to look:

- **CI pipelines.** Workflow files (`.github/workflows`, `.gitlab-ci.yml`, Jenkinsfiles,
  pipeline definitions) that call the system's API or CLI, publish to it, or deploy it.
- **Service accounts and workload identities.** Kubernetes ServiceAccounts, IAM roles,
  managed identities and workload identity bindings that the system's callers run as.
- **Integrations.** Handlers for a webhook or an integration, and OAuth client
  registrations: each names an external system that starts interactions.
- **Scheduled jobs.** Cron entries, Kubernetes CronJobs and scheduler registrations that
  call into the system from outside it.
- **API clients.** API-key and client-credential handling, SDK client constructors, and
  token-issuance code for machine callers.
- **Agents and bots.** Agent and bot definitions, tool and MCP server registrations, and
  chat or ticket-bot handlers.

## Merging rules

- Two names for one role are one persona ("administrator" and "admin").
- One role used by a human and by a job is two personas: the human and the automation
  differ in how they authenticate and what they use the system for.

## What is not a persona

- A library or SDK the system imports.
- An internal function or module.
- The system itself. An in-app scheduler is the system, not a persona; only external
  callers count.
- A CI workflow that only builds or tests the system and never interacts with it.
- A downstream dependency the system calls (a database, a payment provider the system
  invokes). Callers of the system are personas; callees are not.

## Evidence rule

Every persona carries direct `file:line` evidence, or an entry in `assumptions[]` naming
it and saying why it is unconfirmed. A persona with neither does not ship. Record
credentials by name and location only, never by value.

## Closing rule

*A persona is someone or something outside the system that starts an interaction with it.*
