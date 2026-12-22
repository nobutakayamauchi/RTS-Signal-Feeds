# RTS-Signal-Feeds

Review externally gathered signals, turn dated evidence into daily and weekly reports, and carry open questions into the next search. The source registry, scorecards and routing templates describe how reviewed signals could be used within RTS.

## Agensi buyer package

**Distribution and remote execution are on hold.** Do not use an earlier download or run scripts fetched through Agensi. The repository's local watch workflow below is unchanged.

The staged v1.0.0 ZIP is a review fixture. Its instructions now require a separately verified, read-only local copy and explicit permission. Stop if the host cannot enforce those conditions. The name alone cannot identify a copy. The following SHA-256 values identify the change for review and grant no execution authority.

- Earlier draft, withdrawn: `626098a26fdb556c9723eaceef5727c32a16c66d8cc5f1efce38a4b28e9ac88e`
- Local review draft: `d2581d7bbcde1a93744b589d14af4d5bca0c079cb7a21c2d21249c66ad36d2bb`

The [listing draft](distribution/agensi/rts-signal-feeds-listing.md) and [buyer test report](distribution/agensi/rts-signal-feeds-buyer-test.html) describe the earlier draft. Do not submit either draft. To reproduce the local review archive, run `python3 -I -S -B distribution/agensi/build.py /tmp/review.zip` from the repository root.

## Signed local review candidate

**Internal testing only. Distribution, remote execution and Agensi submission remain on hold.** The [signed local host](distribution/local/README.md) builds a separate five-file candidate from pinned sources. The host checks two independent review signatures, a publisher signature and a fresh owner approval for each operation. It requires a protected Linux environment. There is no public download, production key or purchase flow.

[Reproduce the isolated tests](distribution/local/README.md#verification) with the pinned ai-foundation files. The repository CLI below remains a separate workflow. Never use it to bypass a refused operation or to access a managed database.

## Save a watch and ask again

In Codex or Claude Code, give the agent the two listing URLs and say:

> この2件を「瀬戸夜勤」で覚えて。瀬戸市の介護夜勤で、確定報酬は1勤務25,000円以上、駐車場無料、募集中が必須。次回は「前回から変わった？」で同じ条件を調べて。

Next time ask **「瀬戸夜勤、前回から変わった？」**. The agent loads the stored URLs, rules, search terms and unresolved questions, uses its available research tools, records the pass, and reports which candidates entered, dropped out or need a check. With exactly one saved watch the name is optional. Both agents must use the same database to continue the same history.

[Open the four-pass fictional example](examples/saved-watch/report.md). It follows one job from eligible, to excluded after a parking charge, to unknown, to eligible again. Its pay ceiling rose while confirmed pay held steady. Two sources disagreed on travel reimbursement, one became unavailable, then both agreed.

Python CLI equivalent (from the repository root):

```sh
python3 scripts/signal_watch.py save 瀬戸夜勤デモ examples/saved-watch/conditions.json
python3 scripts/signal_watch.py resume 瀬戸夜勤デモ
python3 scripts/signal_watch.py record --watch 瀬戸夜勤デモ examples/saved-watch/passes/*.json
python3 scripts/signal_watch.py report 瀬戸夜勤デモ --period weekly
```

The database defaults to `$XDG_DATA_HOME/rts-signal-feeds/watches.sqlite3` or `~/.local/share/rts-signal-feeds/watches.sqlite3`. Set `--db PATH` before the command to choose a shared or temporary file. Use `list` to see saved names. A new name preserves an existing watch when changing its criteria. Record accepts prior v1 snapshots with matching item, topic, source ID and target URL. Retrying an identical pass is safe. A conflicting timestamp or invalid pass rolls back the batch.

Use a separate target ID for each item and source URL. Target `fields` names readings that this source needs to confirm; a missing required source keeps that field uncertain. Rules support exact text or numeric equality (`eq`), an inclusive minimum (`gte`), or an inclusive maximum (`lte`). `required` gates inclusion and `preferred` is reported separately. A rule with `subtract` deducts a confirmed same-unit expense. For a buyer who accepts paid parking, omit the zero-parking rule and use confirmed pay minus parking as the threshold. Use the actual offer field for a fixed-pay rule and keep any advertised ceiling in a separate field.

Eligibility is evaluated at each pass: one confirmed failed requirement excludes a candidate, otherwise an unresolved requirement leaves it pending. Each disagreement keeps its opening evidence and remains open through unavailable or partial passes until matching verified readings from every involved source are recorded together. Historical `report --end YYYY-MM-DD` replays only the records available by that date. Live page access depends on the calling agent.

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
