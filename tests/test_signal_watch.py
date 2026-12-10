import copy
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from scripts.signal_report import discrepancies, parse_snapshot
from scripts.signal_watch import resume, review
from scripts.watch_rules import Watch

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples/saved-watch"
FILES = sorted((DEMO / "passes").glob("*.json"))


class SavedWatchTests(unittest.TestCase):
    def setUp(self):
        self.settings = json.loads((DEMO / "conditions.json").read_text())
        self.watch = Watch.parse(self.settings)
        self.data = [json.loads(path.read_text()) for path in FILES]
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.db = Path(self.directory.name) / "saved.sqlite"

    def cli(self, *args, ok=True):
        result = subprocess.run([sys.executable, "scripts/signal_watch.py", "--db", str(self.db),
                                 *map(str, args)], cwd=ROOT, text=True, capture_output=True)
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
        return result.stdout if ok else result.stderr

    def evaluate(self, data, watch=None):
        history = [parse_snapshot(obj) for obj in data]
        return review(watch or self.watch, history, "weekly", history[-1].at.date())

    def source_file(self, name, data):
        path = Path(self.directory.name, name)
        path.write_text(json.dumps(data, ensure_ascii=False))
        return path

    def test_full_flow_across_processes(self):
        self.cli("save", "瀬戸夜勤", DEMO / "conditions.json")
        first = self.cli("resume")
        self.assertIn("必須 · 駐車料金 = 0", first)
        self.assertIn("未調査", first)
        for path in FILES:
            self.cli("record", path)
        weekly = self.cli("report", "--period", "weekly")
        self.assertEqual(weekly, (DEMO / "report.md").read_text())
        for label in ("初めて条件を満たした", "候補から外れた", "候補に戻った", "要確認", "応募条件の対象外"):
            self.assertIn(label, weekly)
        historical = self.cli("report", "--end", "2026-12-09")
        self.assertIn("**未解消**", historical)
        self.assertNotIn("2026-12-10", historical)
        self.assertIn("調査記録がありません", self.cli("report", "--end", "2026-12-06"))

    def test_save_retries_and_ambiguous_watch(self):
        self.cli("resume", ok=False)
        self.cli("save", "A", DEMO / "conditions.json")
        self.cli("save", "A", DEMO / "conditions.json")
        self.settings["rules"][-1]["value"] = 24999
        error = self.cli("save", "A", self.source_file("other.json", self.settings), ok=False)
        self.assertIn("異なる条件", error)
        self.cli("save", "B", DEMO / "conditions.json")
        self.assertEqual(self.cli("list").splitlines(), ["A", "B"])
        self.assertIn("A、B", self.cli("resume", ok=False))
        self.assertIn("調査再開", self.cli("resume", "B"))
        self.assertIn("未登録", self.cli("report", "C", ok=False))

    def test_atomic_batch_retry_and_collision(self):
        self.cli("save", "A", DEMO / "conditions.json")
        collision = copy.deepcopy(self.data[0])
        collision["observations"][0]["value"] = "別"
        bad = self.source_file("collision.json", collision)
        self.assertIn("同じ調査時刻", self.cli("record", FILES[0], bad, ok=False))
        self.assertIn("調査記録がありません", self.cli("report"))
        first = self.cli("record", FILES[0])
        self.assertEqual(self.cli("record", FILES[0]), first)
        self.assertIn("同じ調査時刻", self.cli("record", bad, ok=False))
        self.assertEqual(self.cli("report"), first)

    def test_concurrent_and_out_of_order_recording(self):
        self.cli("save", "A", DEMO / "conditions.json")
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda p: self.cli("record", p), (FILES[1], FILES[0], FILES[1], FILES[2])))
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM passes").fetchone()[0], 3)
        self.assertIn("**未解消**", self.cli("report"))

    def test_scope_and_binding_are_enforced(self):
        for field in ("topic", "url", "item"):
            bad = copy.deepcopy(self.data[0])
            if field == "topic":
                bad["topic"] += "別"
            elif field == "url":
                bad["searches"][0]["url"] += "/other"
            else:
                bad["observations"][0]["item"] += "別"
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.watch.validate_snapshot(parse_snapshot(bad))

    def test_disagreement_persists_reopens_and_is_cited(self):
        reopen = copy.deepcopy(self.data[1])
        reopen["checked_at"] = "2026-12-11T10:00:00+09:00"
        hist = [parse_snapshot(x) for x in [*self.data, reopen]]
        first, second = discrepancies(hist)
        self.assertEqual(first.opened.date(), date(2026, 12, 8))
        self.assertEqual(first.closed.date(), date(2026, 12, 10))
        self.assertEqual(second.opened.date(), date(2026, 12, 11))
        self.assertIsNone(second.closed)
        plan = resume("a", self.watch, hist[:3])
        self.assertIn("12-08 から未解消", plan)
        self.assertIn("取得不可", plan)
        for target in self.watch.targets.values():
            self.assertIn(target.url, first.summary())
            self.assertIn(target.url, first.followup())
        self.assertIn("12-11 から未解消", resume("a", self.watch, hist))
        self.assertNotIn("12-08 から未解消", resume("a", self.watch, hist))

    def test_unseen_expected_third_source_keeps_incident_open(self):
        self.settings["targets"].append(dict(self.settings["targets"][1], source="第三出典"))
        watch = Watch.parse(self.settings)
        hist = [parse_snapshot(x) for x in self.data]
        issue, = discrepancies(hist, watch.expected_sources())
        self.assertIsNone(issue.closed)
        result = review(watch, hist, "daily", date(2026, 12, 10))
        self.assertIn("**未解消**", result)
        self.assertNotIn("**解消**", result)

    def test_report_only_and_no_observation_do_not_close_conflict(self):
        gap = copy.deepcopy(self.data[2])
        gap["observations"] = []
        hist = [parse_snapshot(x) for x in self.data[:2] + [gap]]
        self.assertIsNone(discrepancies(hist)[0].closed)
        view = review(self.watch, hist, "daily", date(2026, 12, 9))
        self.assertIn("**未解消**", view)
        self.assertIn("· 要確認", view)

    def test_unverified_agreement_does_not_close(self):
        self.data[3]["observations"][-1]["certainty"] = "assumption"
        hist = [parse_snapshot(x) for x in self.data]
        self.assertIsNone(discrepancies(hist)[0].closed)

    def test_paid_parking_optional_and_net_threshold(self):
        self.settings["rules"] = [r for r in self.settings["rules"] if r["field"] != "駐車料金"]
        checked = self.evaluate(self.data[:2], Watch.parse(self.settings))
        self.assertIn("差引 24500円/勤務", checked)
        self.assertIn("判断は変化なし", checked)
        self.assertNotIn("候補から外れた", checked)
        self.settings["rules"][-1]["level"] = "required"
        hard = self.evaluate(self.data[:2], Watch.parse(self.settings))
        self.assertIn("候補から外れた", hard)
        self.assertIn("応募条件の対象外", hard)

    def test_ceiling_cannot_substitute_for_fixed_pay_and_units_must_match(self):
        for replacement in (None, "円/時"):
            current = copy.deepcopy(self.data[0])
            obs = current["observations"]
            row = next(r for r in obs if r["field"] == "確定報酬")
            if replacement is None:
                obs.remove(row)
            else:
                row["unit"] = replacement
            view = self.evaluate([current])
            self.assertIn("A17 · 要確認", view)
            self.assertNotIn("初めて条件を満たした", view)

    def test_required_source_missing_in_first_pass(self):
        self.settings["targets"][1]["fields"].append("確定報酬")
        output = self.evaluate(self.data[:1], Watch.parse(self.settings))
        self.assertIn("A17 · 要確認", output)
        self.assertIn("に記録なし", output)

    def test_items_tracked_independently_and_empty_item_stays_unknown(self):
        self.settings["targets"].append(dict(self.settings["targets"][0], source="B公式", item="B施設"))
        report = self.evaluate(self.data[:1], Watch.parse(self.settings))
        self.assertIn("A17 · 候補", report)
        self.assertIn("B施設 · 要確認", report)

    def test_validation_of_condition_types(self):
        for field, value in (("op", "other"), ("level", "optional"), ("value", True), ("subtract", "確定報酬")):
            settings = copy.deepcopy(self.settings)
            settings["rules"][-1][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                Watch.parse(settings)
