# Agent instructions

Follow the global instructions in `~/.agents/AGENTS.md` before changing this repository.
Those rules apply here in full.

## This repository

Update `FLOW.md` when a change affects the end-to-end flow.
That includes a new or removed workflow stage, a different transition, or a different object doing the work.

Update `CONFIG.md` when a change affects the configuration schema.
That includes a new, removed, or renamed field, a different default, or a different validation rule.

Add further project-specific instructions below.

## Agent skills

### Issue tracker

Issues and specs live as GitHub issues on quoc-jordan-an/software-factory. See `docs/agents/issue-tracker.md`.

### Triage labels

Five labels, each string equal to its role name: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one root `GLOSSARY.md` and `docs/adr/`. See `docs/agents/domain.md`.
