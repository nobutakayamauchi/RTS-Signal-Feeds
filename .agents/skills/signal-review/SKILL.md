---
name: signal-review
description: Create sourced daily or weekly RTS Signal Feeds reports, resume prior research, compare changed limits and costs, or follow up conflicting evidence. 日次・週次レポート、差分検索、条件の改善・悪化、調査再開に使う。
---

Work from the RTS-Signal-Feeds repository root with Python 3.10+. Codex and Claude Code use the same runner. Keep real snapshots in the user's working directory outside the public repository. Keep one timestamped JSON file per research pass, with a stable topic, item, field, unit and source identity. Give different listings or different effective dates distinct identities when their conditions are not comparable.

1. Read the supplied snapshots or use the two fictional files in `examples/signal-review/` for the demo. Use `python3 scripts/signal_report.py --next /path/to/history/*.json` on prior history. This returns the search terms, sources, last checks, and outstanding discrepancies. On a first run, start with the user's scope and target sources.
2. For a research request, use the host's available authorized search tools or the evidence the user supplies. For a report-only request, just render the existing records. On a follow-up, check both sources of a discrepancy for the same item, unit, terms, and effective date. Record which sources were searched or blocked. With no access, record the gap. Write a new snapshot with a unique timestamp. Keep previous files intact. Include an old observation as current only when checked again.
3. Follow the field definitions in `README.md`. Assign `verified` only to a reading supported by that source. Record a missing value as `null` with `unknown`. Use comparable numeric units and the user's definition of better. Use `neutral` when a higher limit could have mixed consequences. Use individual source readings to preserve disagreement.
4. Run `python3 scripts/signal_report.py --period daily /path/to/history/*.json` or `--period weekly` with all snapshots of this topic. For a historical report add `--end YYYY-MM-DD`. Present the Markdown in the user's session or save it in a new, dated Markdown file. Include both references when sources disagree. A zero-run day is a gap in coverage. Only supplied Discovery Sweep evidence can establish a sweep decision.

Try: 「架空の求人サンプルを日次レポートにして。上限が良くなった点、悪くなった点、次に調べる条件を見せて」.
