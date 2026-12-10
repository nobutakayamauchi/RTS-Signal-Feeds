import copy
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

from scripts.signal_report import parse_snapshot, render

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples/signal-review"
FILES = sorted(DEMO.glob("*.json"))


class SignalReportTests(unittest.TestCase):
    def setUp(self):
        self.first, self.second = [json.loads(p.read_text()) for p in FILES]
        self.third = copy.deepcopy(self.second)
        self.third["checked_at"] = "2026-12-11T10:00:00+09:00"

    def report(self, *data, **kwargs):
        return render([parse_snapshot(d) for d in data], **kwargs)

    def test_real_cli_matches_reviewable_sample(self):
        text = subprocess.check_output([sys.executable, "scripts/signal_report.py", *reversed(FILES)],
                                       text=True, cwd=ROOT)
        self.assertEqual(text, (DEMO / "daily.md").read_text())
        self.assertIn("改善 1 件", text)
        self.assertIn("悪化 1 件", text)
        self.assertIn("出典間の相違 1 件", text)
        self.assertIn("2026-12-09 10:00", text)
        self.assertIn("example.invalid/facility/a17", text)
        self.assertIn("example.invalid/board/a17", text)

    def test_agent_entry_points_share_instructions(self):
        for folder in (".agents", ".claude"):
            manifest = ROOT / folder / "skills/signal-review/SKILL.md"
            self.assertIn("python3 scripts/signal_report.py", manifest.read_text())
        self.assertTrue((ROOT / ".agents/skills/signal-review/SKILL.md").samefile(
                        ROOT / ".claude/skills/signal-review/SKILL.md"))

    def test_week_includes_baseline_day_and_next_plan_prioritizes_disagreement(self):
        report = self.report(self.first, self.second, period="weekly")
        self.assertIn("2026-12-04 〜 2026-12-10", report)
        self.assertIn("初回確認 3 件", report)
        plan = self.report(self.first, self.second, next_only=True)
        self.assertNotIn("## 調べた範囲", plan)
        self.assertLess(plan.index("出典間の相違"), plan.index("変更後の条件"))

    def test_empty_day_and_missing_sources_carry_forward_history(self):
        self.third["searches"] = [self.third["searches"][0]]
        self.third["searches"][0]["status"] = "blocked"
        self.third["observations"] = []
        plan = self.report(self.first, self.second, self.third, next_only=True)
        self.assertIn("取得不可", plan)
        self.assertIn("未再確認", plan)
        self.assertIn("交通費上限", plan)
        report = self.report(self.first, self.second, end=date(2026, 12, 12))
        self.assertIn("期間内の調査 0 回", report)
        self.assertIn("対象期間は再確認なし", report)

    def test_unresolved_conflict_needs_both_sources_to_resolve(self):
        self.third["observations"] = [self.third["observations"][2]]
        report = self.report(self.first, self.second, self.third)
        self.assertIn("**未再確認の出典あり**", report)
        self.assertNotIn("**改善**", report)
        resolved = copy.deepcopy(self.second)
        resolved["checked_at"] = "2026-12-12T10:00:00+09:00"
        resolved["observations"][3]["value"] = 1200
        report = self.report(self.first, self.second, self.third, resolved)
        self.assertIn("**改善** · A施設 求人A17／交通費上限", report)
        self.assertIn("を解消", report)

    def test_uncertain_values_do_not_replace_last_verified_baseline(self):
        for certainty in ("unknown", "assumption", "risk"):
            with self.subTest(certainty=certainty):
                self.second["observations"][0].update(value=None, certainty=certainty)
                report = self.report(self.first, self.second)
                self.assertIn("**要確認** · A施設 求人A17／報酬上限", report)
                follow = self.report(self.first, self.second, self.third)
                self.assertIn("**改善** · A施設 求人A17／報酬上限", follow)
                self.assertIn("30000円", follow)

    def test_unit_and_preference_changes_hold_direction(self):
        for key, value in (("unit", "円/時"), ("better", "lower")):
            updated = copy.deepcopy(self.second)
            updated["observations"][0][key] = value
            report = self.report(self.first, updated)
            self.assertIn("**比較条件変更** · A施設 求人A17／報酬上限", report)

    def test_zero_and_neutral_changes(self):
        for obj, value in ((self.first, "募集中"), (self.second, "終了")):
            obj["observations"][0].update(value=value, better="neutral", unit="")
        report = self.report(self.first, self.second)
        self.assertIn("**変更（良否未設定）**", report)
        self.assertIn("0円/勤務", report)
        self.assertIn("**悪化**", report)

    def test_day_boundary_and_exclusion_of_future(self):
        self.first["checked_at"] = "2026-12-09T14:59:59Z"
        self.second["checked_at"] = "2026-12-09T15:00:00Z"
        self.assertIn("改善 1 件", self.report(self.first, self.second, end=date(2026, 12, 10)))
        prior = self.report(self.first, self.second, end=date(2026, 12, 9))
        self.assertNotIn("32000円", prior)
        self.assertIn("初回確認 3 件", prior)

    def test_separate_topics_and_duplicate_instants_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.report(self.first, self.first)
        self.second["topic"] = "different scope"
        with self.assertRaisesRegex(ValueError, "one topic"):
            self.report(self.first, self.second)

    def test_invalid_numbers_sources_dates(self):
        for key, value in (("value", False), ("value", "30"), ("value", None), ("source", "missing")):
            current = copy.deepcopy(self.first)
            current["observations"][0][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                parse_snapshot(current)
        self.first["checked_at"] = "2026-12-09"
        with self.assertRaisesRegex(ValueError, "timezone"):
            parse_snapshot(self.first)

    def test_malformed_cli_input_has_no_partial_report(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "bad.json")
            path.write_text('{"schema":"rts.signal-review/v1"}')
            result = subprocess.run([sys.executable, "scripts/signal_report.py", *FILES, path],
                                    cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("bad.json", result.stderr)

    def test_discovery_decision_and_open_questions_survive_next_snapshot(self):
        at = self.first["checked_at"]
        self.first["discovery"] = {
            "request": {"sweep_id":"s", "subject":self.first["topic"],"frozen_workload_ref":"job",
                        "reference_time":at, "source_classes":[{"id":"facility","required":True,"max_age_seconds":86400}]},
            "evidence":{"rounds":[{"round":1,"queries":[{"source_class":"facility","query":"pay",
                         "status":"BLOCKED","searched_at":at,"derived_from_candidate_ids":[]}],"hits":[]}]}}
        report = self.report(self.first, self.second)
        self.assertIn("BLOCKED_COVERAGE_OR_UNKNOWN", report)
        self.assertIn("REQUIRED", report.split("## 次回の差分検索")[1])
        self.first["discovery"]["request"]["subject"] = "unrelated"
        with self.assertRaisesRegex(ValueError, "subject/time"):
            self.report(self.first)
