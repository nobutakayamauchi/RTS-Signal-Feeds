"""Save watch conditions, resume research and review candidate decisions."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
import sqlite3
import sys

if __package__:
    from . import signal_report as report
    from .watch_rules import Watch, candidate_views
else:
    import signal_report as report
    from watch_rules import Watch, candidate_views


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


def choose(db, name):
    if name is None:
        names = [row[0] for row in db.execute("SELECT name FROM watches ORDER BY name")]
        if not names:
            raise ValueError("保存済みの調査はありません。save で条件と対象URLを登録してください。")
        if len(names) != 1:
            raise ValueError("調査名を指定してください: " + "、".join(names))
        name = names[0]
    row = db.execute("SELECT settings FROM watches WHERE name=?", (name,)).fetchone()
    if not row:
        raise ValueError(f"未登録の調査: {name}")
    return name, Watch.parse(decode(row[0]))


def save(db, name, path):
    raw = path.read_text(encoding="utf-8")
    data = decode(raw)
    watch = Watch.parse(data)
    name = report.plain(name)
    db.execute("BEGIN IMMEDIATE")
    existing = db.execute("SELECT settings FROM watches WHERE name=?", (name,)).fetchone()
    if existing and decode(existing[0]) != data:
        raise ValueError("同名の異なる条件があります。新しい調査名を使ってください。")
    if not existing:
        db.execute("INSERT INTO watches VALUES (?,?)", (name, raw))
    return f"保存済み · {name} · {watch.topic} · 出典 {len(watch.targets)} 件\n"


def record(db, name, watch, paths):
    db.execute("BEGIN IMMEDIATE")
    for path in paths:
        try:
            raw = path.read_text(encoding="utf-8")
            data = decode(raw)
            snap = report.parse_snapshot(data)
            watch.validate_snapshot(snap)
            at = snap.at.isoformat(timespec="microseconds")
            existing = db.execute("SELECT evidence FROM passes WHERE watch=? AND checked_at=?",
                                  (name, at)).fetchone()
            if existing:
                if decode(existing[0]) != data:
                    raise ValueError("同じ調査時刻に異なる証拠が保存されています")
            else:
                db.execute("INSERT INTO passes VALUES (?,?,?)", (name, at, raw))
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise ValueError(f"{path}: {exc}") from exc


def history_for(db, name, end):
    sql = "SELECT evidence FROM passes WHERE watch=?"
    params = [name]
    if end:
        # Keys are normalized to JST at insertion, so local ISO dates sort chronologically.
        sql += " AND substr(checked_at, 1, 10) <= ?"
        params.append(end.isoformat())
    return [report.parse_snapshot(decode(row[0])) for row in db.execute(sql + " ORDER BY checked_at", params)]


def resume(name, watch, history):
    last_checks = {}
    for snap in history:
        last_checks.update(snap.searches)
    lines = [f"# {report.md(name)} · 調査再開", "", f"調査範囲 · {report.md(watch.topic)}",
             "", "## 保存した条件", "", *report.line_list(r.label() for r in watch.rules), ""]
    if history:
        lines += ["最終記録 " + history[-1].at.strftime("%Y-%m-%d %H:%M JST"), "", "## 優先して再照合する項目", "",
                  report.render(history, next_only=True, required_sources=watch.expected_sources()).split("## 次回の差分検索\n", 1)[1].strip(), ""]
    lines += ["## 再調査する対象と検索語", ""]
    for t in watch.targets.values():
        previous = last_checks.get(t.name)
        status = f"{previous.at:%Y-%m-%d %H:%M} {report.COVERAGE[previous.status]}" if previous else "未調査"
        fields = "、".join(report.md(f) for f in t.fields)
        lines.append(f"- {report.md(t.item)} · {t.link()} · 「{report.md(t.query)}」 · {status}"
                     + (f" · 照合項目 {fields}" if fields else ""))
    return "\n".join(lines) + "\n"


def review(watch, history, period, end):
    if not history:
        return f"# {report.md(watch.topic)}\n\n指定範囲に調査記録がありません。最初の調査を実行してください。\n"
    end = end or history[-1].at.date()
    since = end - timedelta(days=6 if period == "weekly" else 0)
    headline = [f"# {report.md(watch.topic)} · 条件照合", "",
                f"判定の基準時刻 {history[-1].at:%Y-%m-%d %H:%M JST}", ""]
    return "\n".join(headline + candidate_views(watch, history, since)) + "\n" + report.render(history, period, end, required_sources=watch.expected_sources())


def main():
    default_dir = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, default=default_dir / "rts-signal-feeds" / "watches.sqlite3")
    actions = p.add_subparsers(dest="action", required=True)
    init = actions.add_parser("save")
    init.add_argument("name")
    init.add_argument("settings", type=Path)
    actions.add_parser("list")
    plan = actions.add_parser("resume")
    plan.add_argument("name", nargs="?")
    ingest = actions.add_parser("record")
    ingest.add_argument("files", nargs="+", type=Path)
    ingest.add_argument("--watch", dest="name")
    show = actions.add_parser("report")
    show.add_argument("name", nargs="?")
    show.add_argument("--period", choices=("daily", "weekly"), default="daily")
    show.add_argument("--end", type=date.fromisoformat)
    args = p.parse_args()
    try:
        args.db.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(args.db, timeout=15)) as db, db:
            setup(db)
            if args.action == "save":
                output = save(db, args.name, args.settings)
            elif args.action == "list":
                output = "".join(f"{row[0]}\n" for row in db.execute("SELECT name FROM watches ORDER BY name"))
            else:
                name, watch = choose(db, args.name)
                if args.action == "record":
                    record(db, name, watch, args.files)
                end = getattr(args, "end", None)
                history = history_for(db, name, end)
                if args.action == "resume":
                    output = resume(name, watch, history)
                else:
                    output = review(watch, history, getattr(args, "period", "daily"), end)
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, AttributeError) as exc:
        p.exit(2, f"signal watch: {exc}\n")
    sys.stdout.write(output)


if __name__ == "__main__":
    main()
