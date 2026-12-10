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

def decode(raw):
    return json.loads(raw, parse_float=Decimal)


def setup(db):
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS watches (name TEXT PRIMARY KEY, settings TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS passes (
            watch TEXT NOT NULL REFERENCES watches(name),
            checked_at TEXT NOT NULL, evidence TEXT NOT NULL,
            PRIMARY KEY (watch, checked_at)
        );
    """)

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

def put_settings(db, name, raw):
    config = decode(raw)
    Watch.parse(config)
    row = db.execute("SELECT settings FROM watches WHERE name=?", (name,)).fetchone()
    if row is None:
        db.execute("INSERT INTO watches VALUES (?,?)", (name, raw))
    elif decode(row[0]) != config:
        raise ValueError("This name has a different rule set. Pick a new name to preserve both.")


def put_pass(db, name, watch, raw):
    data = decode(raw)
    snap = parse_snapshot(data)
    watch.validate_snapshot(snap)
    stamp = snap.at.isoformat(timespec="microseconds")
    row = db.execute("SELECT evidence FROM passes WHERE watch=? AND checked_at=?", (name, stamp)).fetchone()
    if row is None:
        db.execute("INSERT INTO passes VALUES (?,?,?)", (name, stamp, raw))
    elif decode(row[0]) != data:
        raise ValueError("Different evidence already exists at this timestamp.")
    return stamp


def show_targets(db, name):
    watch = Watch.parse(settings(db, name))
    checked = {}
    for snap in snapshots(db, name):
        checked.update(snap.searches)
    print(f"# {md(name)} — {md(watch.topic)}")
    for rule in watch.rules:
        print("-", rule.label())
    for target in watch.targets.values():
        last = checked.get(target.name)
        mark = f"{last.at:%Y-%m-%d %H:%M JST} / {last.status}" if last else "pending"
        print(f"- {md(target.item)} / {target.link()} / {md(target.query)} / {mark} / "
              + ", ".join(md(field) for field in target.fields))

def fictional_data():
    item, official, board = "架空A施設・夜勤A17", "施設公式", "求人票"
    unit = "円/勤務"
    fields = ["市区町村", "勤務区分", "募集状況", "確定報酬", "駐車料金", "交通費上限"]
    query = "A17 介護夜勤 募集要項 報酬 駐車料金 交通費"
    targets = [dict(item=item, source=source, url="https://example.invalid/" + page, query=query, fields=items)
               for source, page, items in [(official, "facility/a17", fields), (board, "board/a17", [fields[-1]])]]
    fixed = ["瀬戸市", "介護夜勤", "募集中", 25000, 0]
    rules = [dict(field=field, op="gte" if field == "確定報酬" else "eq", unit=unit if i >= 3 else "",
                  value=value, level="required") for i, (field, value) in enumerate(zip(fields, fixed))]
    rules.append(dict(field="確定報酬", unit=unit, op="gte", value=25000, level="preferred", subtract="駐車料金"))
    topic = "瀬戸市の介護夜勤・架空例"
    data = [dict(schema="rts.watch/v1", topic=topic, targets=targets, rules=rules)]
    for day, cap, fee, travel, board_travel in [
        (7, 30000, 0, 1000, 1000), (8, 32000, 500, 1200, 1000),
        (9, 32000, None, 1200, None), (10, 32000, 0, 1200, 1200),
    ]:
        searches = [dict(source=t["source"], url=t["url"], query=query,
                         status="blocked" if t["source"] == board and board_travel is None else "checked")
                    for t in targets]
        values = [(fields[0], fixed[0], "", "neutral"), (fields[1], fixed[1], "", "neutral"),
                  (fields[2], fixed[2], "", "neutral"), (fields[3], 25000, unit, "higher"),
                  ("報酬上限", cap, unit, "higher"), (fields[4], fee, unit, "lower"),
                  (fields[5], travel, unit, "higher")]
        observations = [dict(item=item, field=f, source=official, value=v, unit=u, better=b,
                             certainty="unknown" if v is None else "verified") for f, v, u, b in values]
        if board_travel is not None:
            observations.append(dict(item=item, field=fields[5], source=board, value=board_travel, unit=unit,
                                     better="higher", certainty="verified"))
        data.append(dict(schema="rts.signal-review/v1", topic=topic, checked_at=f"2026-12-{day:02}T10:00:00+09:00",
                         searches=searches, observations=observations))
    return data

def main():
    p = arguments("Save buyer settings, capture one research pass or resume a watch.")
    p.add_argument("action", choices=("list", "save", "record", "targets", "demo"))
    p.add_argument("--through", type=int, choices=range(1, 5), default=4, help="number of fictional demo passes")
    args = p.parse_args()
    name = plain(args.name)
    writing = args.action in {"save", "record", "demo"}
    if args.action == "list" and not args.db.expanduser().exists():
        return
    with closing(open_db(args.db, writing)) as db, db:
        if writing:
            setup(db)
            db.execute("BEGIN IMMEDIATE")
        if args.action == "list":
            for row in db.execute("SELECT name FROM watches ORDER BY name"):
                print(row[0])
        elif args.action == "targets":
            show_targets(db, name)
        elif args.action == "save":
            put_settings(db, name, sys.stdin.read())
            print("Saved watch:", name)
        elif args.action == "record":
            stamp = put_pass(db, name, Watch.parse(settings(db, name)), sys.stdin.read())
            print("Recorded:", name, stamp)
        else:
            if name != "demo-seto-night":
                raise ValueError("Demo runs use the demo-seto-night watch.")
            demo = fictional_data()
            put_settings(db, name, json.dumps(demo[0], ensure_ascii=False))
            watch = Watch.parse(demo[0])
            for row in demo[1:args.through + 1]:
                put_pass(db, name, watch, json.dumps(row, ensure_ascii=False))
            print(f"Fictional job exercise: {args.through} passes replayed. Later saved passes are retained.")


if __name__ == "__main__":
    run(main)
