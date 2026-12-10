# RTS-Signal-Feeds Status

Status: BOUNDED LOCAL REVIEW / EXTERNAL ACQUISITION

RTS-Signal-Feeds remains a signal-intelligence skeleton for the RTS ecosystem. Two local operations are supported. Discovery Sweep validates current-landscape coverage, freshness and follow-up. Signal Report renders dated evidence and compares conditions across research passes.

### Reporting scope decision · 2026-12-11

Saved watches persist user criteria, target URLs and dated snapshots. Their local interface evaluates candidate eligibility and tracks disagreements through verified resolution. The report runner consumes snapshots and produces daily/weekly Markdown plus the next search plan. Codex and Claude Code call the same Python entry point. Evidence acquisition stays with external tools or the researcher. [Input format and usage](../README.md).

It is not RTS core.
It is not RTS-AGE.
It is not an ingestion runtime.
It is not a scraping or browser-crawling system.
It is not a publishing system.
It is not a source of truth.

## Current Position

The repository stays frozen except for concrete signal-review work and these local evaluation and reporting paths.

Actual acquisition remains external and replaceable: search engines, feeds, GitHub/package APIs, browser crawlers, official documentation search, human research, or AI-assisted research.

Allowed by default:
- clarify signal boundaries and templates;
- maintain source registry/scoring/routing metadata;
- separate confirmed facts, assumptions, unverified material, and risks;
- run or repair the bounded `scripts/discovery_sweep.py` evaluator and `scripts/signal_report.py` reporter;
- validate source-class coverage, evidence references, freshness, frontier follow-up, UNKNOWN resolution, and bounded saturation;
- preserve historical signal/discovery evidence.

Prohibited by default:
- implementing page fetching, scraping, browser automation, URL queues, retry/rate-limit infrastructure, or crawler bypass logic;
- adding scheduled/always-on ingestion;
- adding automatic publishing or SNS posting;
- adding API keys, secrets, credentials, or private links;
- storing canonical downstream manifests;
- treating external signals as facts without review;
- routing signals into live operations automatically;
- granting build, METEOR-win, or promotion authority from discovery output;
- turning this repository into RTS core, RTS-AGE, or a general runtime platform.

## Hard Boundary

`DISCOVERY EVALUATOR != ACQUISITION ENGINE`

`SEARCH_SATURATED_UNDER_CURRENT_EVIDENCE != COMPLETE_WEB_KNOWLEDGE`

`DISCOVERY != METEOR WIN != PROMOTION AUTHORITY`

## Freeze Definition

The repository is safely frozen when:
1. the signal-skeleton role and bounded evaluator exception are explicit;
2. external signals remain attention candidates, not truth;
3. runtime scraping/publishing/automatic routing remain prohibited;
4. Discovery Sweep owns only validation/control-plane glue, not acquisition;
5. future executable changes are limited to evidence-backed repair/regression or a separate explicit decision record.

## Current Decision

Limit executable work to the Discovery Sweep evaluator and the offline signal report and comparison runner.
