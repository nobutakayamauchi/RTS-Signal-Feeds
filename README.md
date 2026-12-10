# RTS-Signal-Feeds

Review externally gathered signals, turn dated evidence into daily and weekly reports, and carry open questions into the next search. The source registry, scorecards and routing templates describe how reviewed signals could be used within RTS.

## Try the job example

Open this repository in Codex or Claude Code and ask the **signal-review** skill:

> 架空の求人サンプルを日次レポートにして。前回から良くなった条件、悪くなった条件、次に調べる点を出して。

Or run the same local command with Python 3.10+:

```sh
python3 scripts/signal_report.py examples/signal-review/*.json
python3 scripts/signal_report.py --next examples/signal-review/*.json
python3 scripts/signal_report.py --period weekly --end 2026-12-10 examples/signal-review/*.json
```

[Read the fictional daily report](examples/signal-review/daily.md). Pay rises from ¥30,000 to ¥32,000 per shift, parking rises from ¥0 to ¥500, and two sources still disagree about the travel allowance. All example URLs use the reserved example.invalid domain.

Reports are Markdown on stdout. Redirect to a new dated file to save or share one. A day runs on Japan time and a weekly report covers seven consecutive JST dates ending on `--end` (default: the latest input date). Provide **all snapshots for one topic**, including the last checks before the window. Earlier records supply the baseline. Empty days stay visible as missing research when requested individually. Scheduling and source retrieval belong to the calling agent or another external tool.

## Continue research

Keep one immutable JSON file per pass in a private history directory outside this public repository. Both agents can resume from the same files. The corpus is append-only by convention. Re-running a report reads it without modifying it. The [two sample snapshots](examples/signal-review) show the full input.

| Field | Meaning |
| --- | --- |
| `schema`, `topic`, `checked_at` | Use `rts.signal-review/v1`, a stable research scope and an ISO timestamp with a timezone. |
| `searches` | Record the stable source ID in `source`, the query, reference URL and status (`checked`, `blocked`, `pending`). Use a distinct ID per search track if one site has several targets. A successful search can return zero observations. |
| `observations` | One record per item, field and checked source. Use the same item ID across repostings after checking identity. Keep different employers, shifts or effective terms separate. |
| `value`, `unit`, `better` | Use a number for a directional metric, or text with `neutral`. Include currency and basis in the unit (e.g. 円/勤務). Set `higher`, `lower` or `neutral` from the buyer's perspective. Unit/direction changes trigger a comparability notice. |
| `certainty` | `verified` describes what this specific source supports. Also available: `unknown`, `assumption`, `risk`. Use `null` for missing values. |
| Optional `discovery` | Embed the existing v0.2 evaluator's `request` and `evidence` objects to include its coverage decision and follow-up blockers. Match `subject` to `topic` and `reference_time` to `checked_at`. |

**Comparison rules.** Only comparable, confirmed observations from all previously recorded sources for a field can establish a direction. A missing listing or source is queued for another check. A disagreement lists both readings and holds the verdict until all relevant sources are checked. The last comparable confirmed value survives an unresolved pass. A changed text or a metric with unspecified preference receives a neutral change label. If a conflict had occurred, a later agreement is marked as resolved.

**Next search.** Run with `--next`; give the resulting queries to either agent with access to your chosen sources. Add the results as a new snapshot, then rerun the report. Review the exact source, last check and comparison unit before treating changes as facts. Use UTF-8 for both inputs and output.

## Other components

- [Discovery Sweep](scripts/discovery_sweep.py) evaluates submitted evidence for search coverage, freshness and follow-up.
- [Signal records and digest templates](templates/) capture candidate signals and routing proposals.
- [Status and boundaries](docs/STATUS.md) describe the local review scope.
