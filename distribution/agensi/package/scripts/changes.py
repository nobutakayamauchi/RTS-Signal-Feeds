"""RTS Signal Feeds • marketplace edition. Run this script independently."""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
from operator import eq, ge, le
from pathlib import Path
import re
import sqlite3
import sys
from urllib.parse import urlsplit

JST = timezone(timedelta(hours=9))
COVERAGE = {"checked":"確認済み", "blocked":"取得不可", "pending":"未調査"}
CERTAINTY = {"verified":"出典で確認", "unknown":"未確認", "assumption":"仮定", "risk":"リスク"}

def plain(value):
    if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
        raise ValueError("expected nonempty single-line text")
    return value.strip()


def md(value):
    return re.sub(r"([\\`*_{}\[\]()<>|#!])", r"\\\1", str(value))


def rows(obj, key):
    value = obj[key]
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise ValueError(f"{key} must be a list of objects")
    return value


def timestamp(value):
    stamp = datetime.fromisoformat(plain(value).replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("checked_at needs a timezone")
    return stamp.astimezone(JST)


def reference_url(value):
    url = plain(value)
    parts = urlsplit(url)
    if (parts.scheme not in {"https", "http"} or not parts.hostname or parts.username is not None
            or re.search(r"[\s<>\\]", url)):
        raise ValueError("expected HTTP(S) source URL")
    return url


@dataclass(frozen=True)
class Search:
    name: str
    query: str
    status: str
    url: str
    at: datetime

    def link(self):
        return f"[{md(self.name)}](<{self.url}>)"


@dataclass(frozen=True)
class Reading:
    source: Search
    value: object
    unit: str
    better: str
    certainty: str

    def show(self):
        value = "記載なし" if self.value is None else md(self.value) + md(self.unit)
        day = self.source.at.strftime("%Y-%m-%d %H:%M")
        return f"{value}（{CERTAINTY[self.certainty]}、{self.source.link()}、{day}）"


@dataclass
class Snapshot:
    topic: str
    at: datetime
    searches: dict
    readings: dict
    sweep: dict | None


def parse_snapshot(data):
    if not isinstance(data, dict) or data.get("schema") != "rts.signal-review/v1":
        raise ValueError("expected rts.signal-review/v1 snapshot")
    topic, at = plain(data["topic"]), timestamp(data["checked_at"])
    searches = {}
    for row in rows(data, "searches"):
        name, status = plain(row["source"]), plain(row["status"])
        url = reference_url(row["url"])
        if status not in COVERAGE or name in searches:
            raise ValueError(f"{name}: invalid or duplicate search")
        searches[name] = Search(name, plain(row["query"]), status, url, at)
    if not searches:
        raise ValueError("record at least one checked, pending or blocked search")
    readings = defaultdict(dict)
    for row in rows(data, "observations"):
        key = (plain(row["item"]), plain(row["field"]))
        name = plain(row["source"])
        if name not in searches or searches[name].status != "checked" or name in readings[key]:
            raise ValueError(f"{key}: duplicate reading or source not checked")
        certainty, better = plain(row["certainty"]), plain(row["better"])
        value, unit = row["value"], row["unit"]
        if certainty not in CERTAINTY or better not in {"higher", "lower", "neutral"}:
            raise ValueError(f"{key}: invalid certainty or comparison direction")
        if not isinstance(unit, str) or (unit and unit != plain(unit)):
            raise ValueError(f"{key}: invalid unit")
        if value is None:
            if certainty == "verified":
                raise ValueError(f"{key}: verified reading needs a value")
        elif type(value) in (Decimal, int):
            if not Decimal(value).is_finite():
                raise ValueError(f"{key}: numeric reading must be finite")
        elif better != "neutral" or not isinstance(value, str) or value != plain(value):
            raise ValueError(f"{key}: directional metrics need numbers, text uses neutral")
        readings[key][name] = Reading(searches[name], value, unit, better, certainty)
    if "discovery" in data:
        raise ValueError("This listing accepts research observations; omit advanced Discovery Sweep payloads.")
    return Snapshot(topic, at, searches, dict(readings), None)

def assess(readings, at, expected=()):
    values = {(r.value, r.unit, r.better) for r in readings if r.value is not None}
    current = [r for r in readings if r.source.at == at]
    if len({(r.value, r.unit, r.better) for r in current if r.value is not None}) > 1:
        return "出典間の相違"
    if len(current) != len(readings) or set(expected).difference(r.source.name for r in current):
        return "未再確認の出典あり"
    if len(values) != 1 or any(r.certainty != "verified" for r in current):
        return "要確認"
    return "確認済み"


def change(old, new):
    if old is None:
        return "初回確認"
    if (old.unit, old.better) != (new.unit, new.better):
        return "比較条件変更"
    if old.value == new.value:
        return "変化なし"
    if new.better == "neutral":
        return "変更（良否未設定）"
    improved = (new.value > old.value) == (new.better == "higher")
    return "改善" if improved else "悪化"


def line_list(lines):
    return [f"- {line}" for line in lines] or ["- 該当なし"]

@dataclass
class Discrepancy:
    key: tuple[str, str]
    opened: datetime
    opening: tuple[Reading, ...]
    latest: tuple[Reading, ...]
    closed: datetime | None = None

    def evidence(self, readings):
        return " ／ ".join(r.show() for r in readings)

    def summary(self):
        title = "／".join(md(word) for word in self.key)
        opened = f"{self.opened:%Y-%m-%d %H:%M} 発見 · {self.evidence(self.opening)}"
        if self.closed:
            return f"**解消** · {title} · {opened} → {self.closed:%Y-%m-%d %H:%M} 全出典で一致 · {self.evidence(self.latest)}"
        return f"**未解消** · {title} · {opened} · 直近の記録 {self.evidence(self.latest)}"

    def followup(self):
        queries = " ／ ".join(f"{r.source.link()}「{md(r.source.query)}」" for r in self.latest)
        return f"出典間の相違（{self.opened:%Y-%m-%d} から未解消） · 「{md(self.key[0])} {md(self.key[1])}」を再照合 · {queries}"


def discrepancies(history, required_sources=None):
    """Replay incidents, retaining the participating sources across partial searches."""
    required_sources = required_sources or {}
    groups, active, incidents = defaultdict(dict), {}, []
    for snap in history:
        for key, updates in sorted(snap.readings.items()):
            groups[key].update(updates)
            readings = tuple(groups[key][name] for name in sorted(groups[key]))
            state = assess(readings, snap.at, required_sources.get(key, ()))
            issue = active.get(key)
            if issue:
                issue.latest = readings
                if state == "確認済み":
                    issue.closed = snap.at
                    del active[key]
            elif state == "出典間の相違":
                issue = Discrepancy(key, snap.at, readings, readings)
                active[key] = issue
                incidents.append(issue)
    return incidents


def render(history, period="daily", end=None, next_only=False, required_sources=None):
    if not history or len({s.topic for s in history}) != 1:
        raise ValueError("provide snapshots of one topic")
    ordered = sorted(history, key=lambda s: s.at)
    if len({s.at for s in ordered}) != len(ordered):
        raise ValueError("duplicate snapshot timestamp for this topic")
    end = end or ordered[-1].at.date()
    start = end - timedelta(days=6 if period == "weekly" else 0)
    snapshots = [s for s in ordered if s.at.date() <= end]
    if not snapshots:
        raise ValueError("no history on or before requested date")
    latest = snapshots[-1]
    required_sources = required_sources or {}
    sources, book, baseline = {}, defaultdict(dict), {}
    changes, coverage = [], []
    totals, last_changes = Counter(), {}
    for snap in snapshots:
        in_period = snap.at.date() >= start
        stamp = snap.at.strftime("%Y-%m-%d %H:%M")
        sources.update(snap.searches)
        if in_period:
            for entry in sorted(snap.searches.values(), key=lambda s: s.name):
                coverage.append(f"{stamp} · {entry.link()} · {COVERAGE[entry.status]} · {md(entry.query)}")
        for key, updates in sorted(snap.readings.items()):
            book[key].update(updates)
            readings = [book[key][source] for source in sorted(book[key])]
            assessment = assess(readings, snap.at, required_sources.get(key, ()))
            state = assessment
            old = baseline.get(key)
            previous_state = last_changes.get(key)
            if state == "確認済み":
                state = change(old, readings[0])
                baseline[key] = readings[0]
            last_changes[key] = state
            if in_period:
                totals[state] += 1
                details = " ／ ".join(r.show() for r in readings)
                if old and state in {"改善", "悪化", "変更（良否未設定）", "比較条件変更"}:
                    details = f"{old.show()} → {details}"
                if previous_state in {"出典間の相違", "未再確認の出典あり", "要確認"} and assessment == "確認済み":
                    details += f"（前回の{previous_state}を解消）"
                changes.append(f"{stamp} · **{state}** · {md(key[0])}／{md(key[1])} — {details}")

    incidents = discrepancies(snapshots, required_sources)
    open_keys = {issue.key for issue in incidents if not issue.closed}
    plan = [issue.followup() for issue in incidents if not issue.closed]
    follow_changes = []
    for key, group in sorted(book.items()):
        if key in open_keys:
            continue
        readings = [group[name] for name in sorted(group)]
        state = assess(readings, latest.at, required_sources.get(key, ()))
        if state != "確認済み" or latest.at.date() < start:
            refs = " ／ ".join(r.show() for r in readings)
            label = state if latest.at.date() >= start else "対象期間は再確認なし"
            plan.append(f"{label} · 「{md(key[0])} {md(key[1])}」を出典ごとに再照合 — {refs}")
        elif last_changes[key] in {"改善", "悪化", "比較条件変更", "変更（良否未設定）"}:
            refs = " ／ ".join(r.show() for r in readings)
            follow_changes.append(f"変更後の条件を再確認 · 「{md(key[0])} {md(key[1])}」 — {refs}")
    for source in sorted(sources.values(), key=lambda s: s.name):
        if source.status != "checked" or source.at != latest.at or latest.at.date() < start:
            plan.append(f"{source.link()}で「{md(source.query)}」を再検索"
                        f"（前回 {source.at:%Y-%m-%d %H:%M}、{COVERAGE[source.status]}）")
    sweep_snapshot = next((s for s in reversed(snapshots) if s.sweep), None)
    sweep = sweep_snapshot.sweep if sweep_snapshot else None
    if sweep:
        for item in sweep["blocking_states"] + sweep["unresolved_frontier_candidate_ids"] + sweep["unresolved_unknown_candidate_ids"]:
            plan.append(f"Discovery Sweep の未解決項目を再調査 · {md(item)}")
        if sweep["decision"] == "CONTINUE_SWEEP":
            plan.append("Discovery Sweep の条件に従って次の調査ラウンドを実施")
    plan.extend(follow_changes)
    if not plan:
        for source in sorted(sources.values(), key=lambda s: s.name):
            plan.append(f"定点確認 · {source.link()}で「{md(source.query)}」の更新を確認")
    focus = ["## 次回の差分検索", "", *line_list(dict.fromkeys(plan))]
    kind = "週次" if period == "weekly" else "日次"
    header = [f"# {md(latest.topic)} · {kind}レポート",
              "", f"対象 {start} 〜 {end}（日本時間）／最終記録 {latest.at:%Y-%m-%d %H:%M}", ""]
    if next_only:
        return "\n".join(header + focus) + "\n"
    summary = f"期間内の調査 {sum(s.at.date() >= start for s in snapshots)} 回、対象項目の記録 {len(changes)} 件。"
    if totals:
        summary += " " + "、".join(f"{label} {count} 件" for label, count in totals.items()) + "。"
    lines = header + [summary, "", "## 確認結果と前回差分", "", *line_list(changes),
                      "", "## 調べた範囲", "", *line_list(coverage), ""]
    if incidents:
        lines += ["## 相違の履歴", "", *line_list(issue.summary() for issue in incidents), ""]
    if sweep:
        lines += [f"Discovery Sweep（{sweep_snapshot.at:%Y-%m-%d %H:%M}） · `{sweep['decision']}`", ""]
    return "\n".join(lines + focus) + "\n"

def open_db(path, write=False):
    path = Path(path).expanduser().resolve()
    if write:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    mode = "rwc" if write else "ro"
    return sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=15)


def settings(db, name):
    row = db.execute("SELECT settings FROM watches WHERE name=?", (name,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown watch: {name}")
    return json.loads(row[0], parse_float=Decimal)


def snapshots(db, name, end=None):
    sql = "SELECT evidence FROM passes WHERE watch=?"
    args = [name]
    if end:
        sql += " AND substr(checked_at,1,10)<=?"
        args.append(end.isoformat())
    return [parse_snapshot(json.loads(row[0], parse_float=Decimal))
            for row in db.execute(sql + " ORDER BY checked_at", args)]


def arguments(description):
    p = argparse.ArgumentParser(description=description)
    p.add_argument("--db", type=Path, required=True, help="private buyer-owned SQLite path")
    p.add_argument("--name", default="demo-seto-night", help="saved watch name")
    return p


def run(main):
    try:
        main()
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, AttributeError) as exc:
        sys.exit(f"Signal Feeds: {exc}")

def main():
    p = arguments("Render sourced changes or a follow-up plan.")
    p.add_argument("--period", choices=("daily", "weekly"), default="daily")
    p.add_argument("--end", type=date.fromisoformat)
    p.add_argument("--next", action="store_true")
    args = p.parse_args()
    with closing(open_db(args.db)) as db, db:
        db.execute("BEGIN")
        config = settings(db, args.name)
        history = snapshots(db, args.name, args.end)
    if not history:
        print("No observations in this window. Read the saved targets to begin.")
        return
    required = defaultdict(set)
    for target in config["targets"]:
        for field in target.get("fields", []):
            required[target["item"], field].add(target["source"])
    sys.stdout.write(render(history, args.period, args.end, args.next, required))


if __name__ == "__main__":
    run(main)
