"""Saved research scopes and evidence-backed decisions about their candidates."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from operator import eq, ge, le

if __package__:
    from . import signal_report as report
else:
    import signal_report as report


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
        return f"[{report.md(self.name)}](<{self.url}>)"


@dataclass(frozen=True)
class Rule:
    field: str
    unit: str
    op: str
    value: object
    level: str
    subtract: str | None

    def label(self):
        metric = report.md(self.field)
        if self.subtract:
            metric += " − " + report.md(self.subtract)
        level = "必須" if self.level == "required" else "希望"
        return f"{level} · {metric} {OPERATORS[self.op][0]} {report.md(self.value)}{report.md(self.unit)}"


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
        for row in report.rows(data, "targets"):
            name = report.plain(row["source"])
            fields = row.get("fields", [])
            if name in targets or not isinstance(fields, list):
                raise ValueError("duplicate target or invalid fields")
            targets[name] = Target(report.plain(row["item"]), name, report.reference_url(row["url"]),
                                   report.plain(row["query"]), tuple(report.plain(f) for f in fields))
        rules = []
        for row in report.rows(data, "rules"):
            field, op = report.plain(row["field"]), report.plain(row["op"])
            level, value, unit = report.plain(row["level"]), row["value"], row["unit"]
            subtract = report.plain(row["subtract"]) if "subtract" in row else None
            if not isinstance(unit, str) or (unit and unit != report.plain(unit)):
                raise ValueError("invalid rule unit")
            if op not in OPERATORS or level not in {"required", "preferred"} or subtract == field:
                raise ValueError("invalid operation, level or subtraction")
            if not numeric(value) and not (op == "eq" and not subtract and isinstance(value, str)
                                           and value == report.plain(value)):
                raise ValueError("numeric threshold or exact text required")
            rules.append(Rule(field, unit, op, value, level, subtract))
        if not targets or not any(r.level == "required" for r in rules):
            raise ValueError("provide at least one target and one required condition")
        return cls(report.plain(data["topic"]), targets, rules)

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
    if report.assess(list(readings.values()), at) != "確認済み":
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
            evidence = f"差引 {value}{report.md(rule.unit)} · {evidence}"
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
            if report.assess(observed, snap.at, required_sources.get(key, ())) == "確認済み":
                reading = observed[0]
                before = last_values.get(key)
                if before and report.change(before, reading) != "変化なし":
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
                    events.append(f"{snap.at:%Y-%m-%d %H:%M} · **{label}** · {report.md(item)}"
                                  + (f" — {details}" if details else ""))
            elif changed_fields[item] and snap.at.date() >= since:
                events.append(f"{snap.at:%Y-%m-%d %H:%M} · **判断は変化なし** · {report.md(item)}（{state}）")
            if snap.at.date() >= since:
                for field, before, reading in changed_fields[item]:
                    if field not in rule_fields:
                        events.append(f"{snap.at:%Y-%m-%d %H:%M} · 応募条件の対象外 · {report.md(item)}／{report.md(field)}"
                                      f" · {before.show()} → {reading.show()}")
            problems[item] = {r for r, result, _ in checks if r.level == "required" and result != "適合"}
            prior[item] = state
            if state != UNKNOWN:
                last_decided[item] = state
            current.append(f"### {report.md(item)} · {state}\n")
            for rule, result, evidence in checks:
                current.append(f"- {rule.label()} · **{result}** · {evidence}")
            current.append("")
    summary = [f"**{state}** · " + "、".join(report.md(item) for item in items if prior[item] == state)
               for state in (YES, NO, UNKNOWN) if state in prior.values()]
    return ["## 保存条件での応募判断", "", *report.line_list(summary), "", *current, "## 候補の推移", "", *report.line_list(events), ""]
