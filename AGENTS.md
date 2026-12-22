# AGENTS Instructions for RTS-Signal-Feeds

## Status
**EXPLICIT REFERENCE ONLY / BOUNDED LOCAL EVIDENCE REVIEW**

This repository describes a signal-intelligence skeleton for candidate external signals. It is not an ingestion runtime, publishing system, execution layer, or source of truth.

For an explicit reporting or differential research request, use the repository-local
`signal-review` skill and the shared CLI documented in README.md. The local report
runner, its saved-watch interface, and the Discovery Sweep evaluator support local evidence review.

## Load rule
Do not include this repository in ordinary cross-repository implementation discovery.

Open it only when the task explicitly concerns:
- historical/current signal-feed schema or routing concepts;
- candidate-attention classification, sourced digests, or follow-up comparison;
- review of whether this frozen skeleton should be revived, replaced, or retired.

External signals are candidate inputs, not truth. Do not load feed artifacts merely because another repository mentions external discovery.

## Hard boundaries
- Keep Agensi distribution and remote script execution on hold, including demos and resumed tasks. Do not run fetched code. Follow the [review-only package boundary](README.md#agensi-buyer-package).
- Do not add executable ingestion/scraping by default.
- Do not add API keys, credentials, private links, SNS publishing, or automatic live routing.
- Do not treat this repository as RTS core, RTS-AGE, or canonical project truth.
- Do not embed canonical manifests from Skills, Talent Registry, MCP Packs, Hermes Drive, or RTS records.

## Stop condition
If the active task does not explicitly concern Signal Feeds, stop reading this repository and use the task's current canonical source instead.