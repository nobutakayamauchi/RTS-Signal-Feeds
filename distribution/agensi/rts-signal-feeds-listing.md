# RTS Signal Feeds · Agensi出品原稿

**撤回済み・提出不可**　以下は旧版の記録。添付・転記しない。旧ファイルは `rts-signal-feeds-agensi-v1.0.0.zip`。価格欄の案は **買い切り US$9.99**。販売価格・支払設定・申請は未確定。表示名の空きと類似名の判定は提出フォームで確認する。以下は当時の英文で、署名付きローカル版には適用しない。

## Name

RTS Signal Feeds Job Change Watch

## Summary

Save your job criteria and source pages, then see which openings still qualify, what changed and which terms need another check.

## What it does

- Save the postings, source pages and conditions you want to revisit.
- Check required terms separately from preferences, including guaranteed pay after a known fee.
- Show which listings qualify, fall outside your conditions or need more evidence.
- Track a disagreement until the relevant sources agree in a fresh check.
- Generate a sourced daily or seven-day report and a short list of things to check next.

## Who it’s for

- **Shift workers** — Compare what you would actually receive. Try “Show which night shifts still meet my pay and parking conditions.”
- **Remote job seekers** — Check location and working hours separately. Try “I need remote work and cannot keep US Eastern business hours. Does this role fit?”
- **People revisiting a shortlist** — Pick up where you stopped. Try “What changed in my saved shortlist since the last check?”

## Description

A posting can still say “remote” while requiring hours you cannot work. A higher advertised pay ceiling can sit beside an unchanged guaranteed amount. Save the conditions that decide whether a job is worth your time, and see the source behind each verdict.

### How it works

Give your agent the source pages or dated listing excerpts and the terms that matter to you. It saves a named watch. On the next check, it compares fresh readings with the previous ones, identifies missing or conflicting details, and shows why each job qualifies, drops out or needs another look.

### Frameworks and tools

The skill runs locally through a command-capable agent with Python and SQLite. Public pages can be read using a source reader already available to the agent. You can also supply dated excerpts and their source addresses.

### Why use it for a repeat check?

Your must-haves, original amounts, source addresses and observation times survive the conversation in your own database. An unavailable page leaves a question open. A later agreement records when the discrepancy was resolved.

### Use cases

Recheck a shift after a parking fee changes. Compare remote roles with mandatory working hours. Review a week of changes before deciding which openings to follow up on.

### Known limitations

You choose the jobs and sources. Page access depends on the host, and pages behind a login may need a dated excerpt from you. The skill checks on request. A saved watch can be resumed wherever you have its database. Day boundaries use Japan Standard Time. The scripts produce Japanese working reports; your agent can present the result in your language.

## Technical details and compatibility

Requires an Agensi-connected agent with local command execution, Python 3.10 or later with the standard sqlite3 module, and writable storage for the buyer’s SQLite file. Designed for shell-capable Codex and Claude Code sessions. Each delivered Python file runs independently as a temporary script. No third-party Python packages, paid data connectors or external accounts are required for the included exercise. No new program installation is performed by the skill.

## See it in action · buyer request

I can work remotely, but I cannot keep US Eastern business hours. Check the Program Delivery Coordinator contract against both the employer’s openings list and the full posting. What changes when you read the detail?

## See it in action · buyer-facing result

**Outside your conditions.** The Program Delivery Coordinator contract, posting 8367429, meets your remote-work requirement. The detailed posting also requires availability during US Eastern business hours, which conflicts with your second must-have.

The first pass used the employer’s openings list. That list described the role as remote. At that point the working-hours requirement still needed checking, so the watch kept the decision open. The next pass checked both the list and the detailed posting. The two pages agreed on remote work; the detail supplied the additional scheduling requirement. That new evidence changed your decision from “needs checking” to “outside your conditions.” It does not establish that the employer changed the role between the two passes.

Sources checked on 11 December 2026, Japan Standard Time. The employer’s openings list and the full posting are two pages of the same recruitment channel. On your next pass, recheck the hours clause on the full posting. The watch retains your criteria and the source references.

Example source data for this result: https://job-boards.greenhouse.io/wikimedia and https://job-boards.greenhouse.io/wikimedia/jobs/8367429

## FAQ

**Can I try this with sample jobs?** Yes. Ask for the four-check night-shift example. It follows pay, parking and travel reimbursement using fictional data.

**Will it send applications or run while my agent is closed?** Checks run when you ask. You decide whether to apply.

**Can I use two agents?** Point both at the same private database. If they are on different devices or isolated sessions, make the buyer database available to the second one.

## Categories, tags and use cases

- Primary category: Productivity
- Additional categories: Research & Analysis, HR & Recruiting
- Tags: job search, change tracking, source verification, job comparison, saved watch
- Use cases: Review shift terms; compare work arrangements; follow up a discrepancy.
- Agensi tool selection: None required for this edition.

---

販売者用メモ。上記の実例は公開求人を使った検証結果の英語版。求人の継続募集や応募資格を保証する表現は含めていない。価格は専用欄に入力する。ZIP、表示名、英文概要、機能5点、説明、カテゴリ、動作条件、作例をプレビューで確認する。有料出品時は出品者側の受取設定も必要。プラットフォームの審査・承認は提出後に行われる。

[公式の出品フォーム](https://www.agensi.io/dashboard/submit) · [入力項目](https://www.agensi.io/docs/submit-on-the-website) · [パッケージ仕様](https://www.agensi.io/docs/packaging) · [購入後の配信](https://www.agensi.io/docs/how-agents-load-skills)
