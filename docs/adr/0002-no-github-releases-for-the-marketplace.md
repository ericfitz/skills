# ADR-0002: no GitHub Releases for the marketplace

Status: accepted (human decision, Eric Fitzgerald, 2026-12-05)

## Context
Plugin versions in `<plugin>/.claude-plugin/plugin.json` had reached release-worthy numbers, and a handoff carried an
optional "create GitHub Releases" item.

## Decision
No GitHub Releases. Claude Code and Codex add this marketplace as `owner/repo` and clone the default branch. Plugin
versions come from each plugin.json, and users get updates by refreshing the marketplace. Releases and tags play no part
unless a user pins a ref, and the README does not suggest that.

## Consequences
Landing work means merging into `main` and pushing it. Revisit if users are told to pin refs.
