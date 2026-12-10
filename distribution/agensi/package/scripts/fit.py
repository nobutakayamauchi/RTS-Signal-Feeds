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

OPERATORS = {"eq": ("=", eq), "gte": ("≥", ge), "lte": ("≤", le)}
YES, NO, UNKNOWN = "候補", "条件外", "要確認"

def numeric(value):
    return type(value) in (int, Decimal) and Decimal(value).is_finite()


@dataclass(frozen=True)
class Target:
    item: str
    name: str
    url: str
    query: str
    fields: tuple

    def link(self):
        return f"[{md(self.name)}](<{self.url}>)"


@dataclass(frozen=True)
class Rule:
    field: str
    unit: str
    op: str
    value: object
    level: str
    subtract: str | None

    def label(self):
        metric = md(self.field)
        if self.subtract:
            metric += " − " + md(self.subtract)
        level = "必須" if self.level == "required" else "希望"
        return f"{level} · {metric} {OPERATORS[self.op][0]} {md(self.value)}{md(self.unit)}"


@dataclass
class Watch:
    topic: str
    targets: dict[str, Target]
    rules: list[Rule]

    @classmethod
    def parse(cls, data):
        if not isinstance(data, dict) or data.get("schema") != "rts.watch/v1":
            raise ValueError("expected rts.watch/v1 settings")
        targets = {}
        for row in rows(data, "targets"):
            name = plain(row["source"])
            fields = row.get("fields", [])
            if name in targets or not isinstance(fields, list):
                raise ValueError("duplicate target or invalid fields")
            targets[name] = Target(plain(row["item"]), name, reference_url(row["url"]),
                                   plain(row["query"]), tuple(plain(f) for f in fields))
        rules = []
        for row in rows(data, "rules"):
            field, op = plain(row["field"]), plain(row["op"])
            level, value, unit = plain(row["level"]), row["value"], row["unit"]
            subtract = plain(row["subtract"]) if "subtract" in row else None
            if not isinstance(unit, str) or (unit and unit != plain(unit)):
                raise ValueError("invalid rule unit")
            if op not in OPERATORS or level not in {"required", "preferred"} or subtract == field:
                raise ValueError("invalid operation, level or subtraction")
            if not numeric(value) and not (op == "eq" and not subtract and isinstance(value, str)
                                           and value == plain(value)):
                raise ValueError("numeric threshold or exact text required")
            rules.append(Rule(field, unit, op, value, level, subtract))
        if not targets or not any(r.level == "required" for r in rules):
            raise ValueError("provide at least one target and one required condition")
        return cls(plain(data["topic"]), targets, rules)

    def expected_sources(self):
        fields = defaultdict(set)
        for t in self.targets.values():
            for field in t.fields:
                fields[t.item, field].add(t.name)
        return fields

    def validate_snapshot(self, snap):
        if self.topic != snap.topic:
            raise ValueError("snapshot topic differs from saved watch")
        for name, search in snap.searches.items():
            if name not in self.targets or search.url != self.targets[name].url:
                raise ValueError(f"unregistered source or changed target URL: {name}")
        for (item, field), updates in snap.readings.items():
            if any(self.targets[name].item != item for name in updates):
                raise ValueError(f"observation from another target: {item} / {field}")

def field_value(watch, book, item, field, unit, at):
    readings = book.get((item, field), {})
    expected = {t.name for t in watch.targets.values() if t.item == item and field in t.fields}
    missing = expected.difference(readings)
    details = [r.show() for _, r in sorted(readings.items())]
    details.extend(f"{watch.targets[name].link()} に記録なし" for name in sorted(missing))
    evidence = " ／ ".join(details) or "記録なし"
    if missing or not readings:
        return None, evidence
    if assess(list(readings.values()), at) != "確認済み":
        return None, evidence
    reading = next(iter(readings.values()))
    if reading.unit != unit:
        return None, f"単位が異なる · {evidence}"
    return reading.value, evidence


def check_rule(watch, book, item, rule, at):
    value, evidence = field_value(watch, book, item, rule.field, rule.unit, at)
    if rule.subtract:
        fee, source = field_value(watch, book, item, rule.subtract, rule.unit, at)
        evidence += f" ／ 控除 {source}"
        value = value - fee if numeric(value) and numeric(fee) else None
        if value is not None:
            evidence = f"差引 {value}{md(rule.unit)} · {evidence}"
    if value is None or numeric(rule.value) != numeric(value):
        return UNKNOWN, evidence
    return ("適合" if OPERATORS[rule.op][1](value, rule.value) else "不適合"), evidence


def candidate_views(watch, history, since):
    book, prior, last_decided, ever_eligible = defaultdict(dict), {}, {}, set()
    current, events = [], []
    last_values, problems = {}, {}
    required_sources = watch.expected_sources()
    rule_fields = {name for rule in watch.rules for name in (rule.field, rule.subtract) if name}
    items = sorted({t.item for t in watch.targets.values()})
    for snap in history:
        changed_fields = defaultdict(list)
        for key, updates in snap.readings.items():
            book[key].update(updates)
            observed = list(book[key].values())
            if assess(observed, snap.at, required_sources.get(key, ())) == "確認済み":
                reading = observed[0]
                before = last_values.get(key)
                if before and change(before, reading) != "変化なし":
                    changed_fields[key[0]].append((key[1], before, reading))
                last_values[key] = reading
        current = []
        for item in items:
            checks = [(rule, *check_rule(watch, book, item, rule, snap.at)) for rule in watch.rules]
            required = {result for rule, result, _ in checks if rule.level == "required"}
            state = NO if "不適合" in required else UNKNOWN if UNKNOWN in required else YES
            previous = prior.get(item)
            if state != previous:
                label = state
                if state == YES:
                    label = "候補に戻った" if item in ever_eligible else "初めて条件を満たした"
                    ever_eligible.add(item)
                elif state == NO and last_decided.get(item) == YES:
                    label = "候補から外れた"
                if snap.at.date() >= since:
                    reasons = [(r, result, evidence) for r, result, evidence in checks
                               if r.level == "required" and (result != "適合" or r in problems.get(item, ()))]
                    details = " ／ ".join(f"{r.label()}（{result}） · {evidence}" for r, result, evidence in reasons)
                    events.append(f"{snap.at:%Y-%m-%d %H:%M} · **{label}** · {md(item)}"
                                  + (f" — {details}" if details else ""))
            elif changed_fields[item] and snap.at.date() >= since:
                events.append(f"{snap.at:%Y-%m-%d %H:%M} · **判断は変化なし** · {md(item)}（{state}）")
            if snap.at.date() >= since:
                for field, before, reading in changed_fields[item]:
                    if field not in rule_fields:
                        events.append(f"{snap.at:%Y-%m-%d %H:%M} · 応募条件の対象外 · {md(item)}／{md(field)}"
                                      f" · {before.show()} → {reading.show()}")
            problems[item] = {r for r, result, _ in checks if r.level == "required" and result != "適合"}
            prior[item] = state
            if state != UNKNOWN:
                last_decided[item] = state
            current.append(f"### {md(item)} · {state}\n")
            for rule, result, evidence in checks:
                current.append(f"- {rule.label()} · **{result}** · {evidence}")
            current.append("")
    summary = [f"**{state}** · " + "、".join(md(item) for item in items if prior[item] == state)
               for state in (YES, NO, UNKNOWN) if state in prior.values()]
    return ["## 保存条件での応募判断", "", *line_list(summary), "", *current, "## 候補の推移", "", *line_list(events), ""]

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
    p = arguments("Check required and preferred conditions and candidate transitions.")
    p.add_argument("--period", choices=("daily", "weekly"), default="daily")
    p.add_argument("--end", type=date.fromisoformat)
    args = p.parse_args()
    with closing(open_db(args.db)) as db, db:
        db.execute("BEGIN")
        watch = Watch.parse(settings(db, args.name))
        history = snapshots(db, args.name, args.end)
    if not history:
        print("No observations in this window. Read the saved targets to begin.")
        return
    end = args.end or history[-1].at.date()
    since = end - timedelta(days=6 if args.period == "weekly" else 0)
    print(f"# {md(watch.topic)} · 条件照合\n\n判定の基準時刻 {history[-1].at:%Y-%m-%d %H:%M JST}\n")
    print("\n".join(candidate_views(watch, history, since)))


if __name__ == "__main__":
    run(main)
