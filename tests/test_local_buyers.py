"""Buyer checklist B01–B19 for the independently approved local candidate."""

import ast
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import io
import json
from pathlib import Path
import re
import sqlite3
import stat
import sys
from threading import Barrier
from zipfile import ZipFile

from local_fixture import LocalCase


REFERENCE = Path(__file__).resolve().parents[1] / "examples/saved-watch/report.md"
SCRIPTS = ("scripts/watch.py", "scripts/fit.py", "scripts/changes.py")
SUPPORT = (*SCRIPTS, "references/input.md")
OFFICIAL = "[施設公式](<https://example.invalid/facility/a17>)"
BOARD = "[求人票](<https://example.invalid/board/a17>)"


def passes(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute("SELECT watch, checked_at, evidence FROM passes ORDER BY checked_at").fetchall()


class LocalBuyerTests(LocalCase):
    def save_sample(self):
        reference = self.files["references/input.md"].decode("utf-8")
        settings, reading = map(json.loads, re.findall(r"```json\n(.*?)\n```", reference, re.S))
        self.call("save", name="manual", payload=settings)
        return reading

    def test_b01_fixed_inventory(self):
        with ZipFile(io.BytesIO(self.archive)) as archive:
            self.assertCountEqual(archive.namelist(), ("SKILL.md", *SUPPORT))

    def test_b02_text_crc_modes_and_full_content(self):
        with ZipFile(io.BytesIO(self.archive)) as archive:
            self.assertEqual(sum(i.file_size for i in archive.infolist()),
                             sum(len(raw) for raw in self.files.values()))
            self.assertIsNone(archive.testzip())
            for entry in archive.infolist():
                with self.subTest(path=entry.filename):
                    self.assertEqual(entry.external_attr >> 16, stat.S_IFREG | 0o644)
                    raw = archive.read(entry)
                    self.assertEqual(entry.file_size, len(raw))
                    self.assertEqual(raw, self.files[entry.filename])
                    self.assertNotIn("\x00", raw.decode("utf-8"))

    def test_b03_individual_script_sizes(self):
        for path in SCRIPTS:
            with self.subTest(path=path):
                self.assertLessEqual(len(self.files[path]), 20_000)

    def test_b04_standalone_standard_library(self):
        for path in SCRIPTS:
            with self.subTest(path=path):
                tree = ast.parse(self.files[path], filename=path)
                compile(tree, path, "exec")
                modules = set()
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        modules.update(alias.name.split(".")[0] for alias in node.names)
                    elif isinstance(node, ast.ImportFrom):
                        self.assertEqual(node.level, 0)
                        modules.add(node.module.split(".")[0])
                self.assertFalse(modules - sys.stdlib_module_names)

    def test_b05_all_documented_paths(self):
        guide = self.files["SKILL.md"].decode("utf-8")
        paths = set(re.findall(r"[\w./-]+\.(?:md|py)\b", guide))
        self.assertEqual(paths - {"SKILL.md"}, set(SUPPORT))
        self.assertTrue(paths.issubset(self.files))

    def test_b06_empty_list_does_not_create_database(self):
        self.assertFalse(self.db.exists())
        self.assertEqual(self.call("list"), "")
        self.assertFalse(self.db.exists())

    def test_b07_first_check(self):
        self.call("demo", through=1)
        report = self.call("fit", demo=True)
        self.assertIn("A17 · 候補", report)
        self.assertIn("確定報酬 ≥ 25000円/勤務 · **適合** · 25000円/勤務", report)
        self.assertIn("駐車料金 = 0円/勤務 · **適合** · 0円/勤務", report)

    def test_b08_resume_both_urls(self):
        reading = self.save_sample()
        report = self.call("targets", name="manual")
        self.assertIn("# manual", report)
        self.assertCountEqual(re.findall(r"<(https://[^>]+)>", report),
                              [s["url"] for s in reading["searches"]])

    def test_b09_parking_excludes_despite_ceiling_increase(self):
        self.call("demo", through=2)
        report = self.call("fit", demo=True)
        self.assertIn("A17 · 条件外", report)
        self.assertIn("駐車料金 = 0円/勤務 · **不適合** · 500円/勤務", report)
        self.assertIn("確定報酬 ≥ 25000円/勤務 · **適合** · 25000円/勤務", report)
        changes = self.call("changes", demo=True)
        self.assertRegex(changes, r"報酬上限 — 30000円/勤務.* → 32000円/勤務")
        self.assertRegex(changes, r"\*\*変化なし\*\* .*／確定報酬 — 25000円/勤務")

    def test_b10_disagreement_preserves_both_amounts_and_sources(self):
        self.call("demo", through=2)
        report = self.call("changes", demo=True)
        line, = [s for s in report.splitlines() if "**出典間の相違**" in s]
        self.assertIn("交通費上限", line)
        for amount, source in ((1200, OFFICIAL), (1000, BOARD)):
            self.assertIn(f"{amount}円/勤務（出典で確認、{source}、2026-12-08 10:00）", line)

    def test_b11_blocked_source_needs_recheck(self):
        self.call("demo", through=3)
        self.assertIn("A17 · 要確認", self.call("fit", demo=True))
        self.assertIn("**未解消**", self.call("changes", demo=True))
        plan = self.call("changes", demo=True, next_only=True)
        self.assertIn("2026-12-08 から未解消", plan)
        self.assertIn("交通費上限", plan)
        self.assertIn(f"{BOARD}で", plan)
        self.assertIn("取得不可", plan)

    def test_b12_requalified_after_joint_confirmation(self):
        self.call("demo", through=4)
        report = self.call("fit", demo=True)
        self.assertIn("A17 · 候補", report)
        self.assertIn("駐車料金 = 0円/勤務 · **適合** · 0円/勤務", report)
        changes = self.call("changes", demo=True)
        line, = [s for s in changes.splitlines() if "**解消**" in s]
        resolution = line.split("2026-12-10 10:00 全出典で一致 · ")[1]
        for source in (OFFICIAL, BOARD):
            self.assertIn(f"1200円/勤務（出典で確認、{source}、2026-12-10 10:00）", resolution)

    def test_b13_historical_replay(self):
        self.call("demo", through=4)
        for action, expected in (("fit", "A17 · 要確認"), ("changes", "**未解消**")):
            replay = self.call(action, demo=True, end="2026-12-09")
            self.assertIn(expected, replay)
            self.assertNotIn("2026-12-10", replay)

    def test_b14_retry_demo_preserves_four_passes(self):
        self.call("demo", through=4)
        original = passes(self.demo_db)
        self.assertEqual(len(original), 4)
        self.call("demo", through=4)
        self.assertEqual(passes(self.demo_db), original)
        self.assertFalse(self.db.exists())

    def test_b15_weekly_report_ignoring_only_empty_lines(self):
        self.call("demo", through=4)
        reports = [self.call(action, demo=True, period="weekly") for action in ("fit", "changes")]
        actual = [line for report in reports for line in report.splitlines() if line]
        expected = [line for line in REFERENCE.read_text(encoding="utf-8").splitlines() if line]
        self.assertEqual(actual, expected)

    def test_b16_manual_input_from_reference(self):
        reading = self.save_sample()
        self.call("record", name="manual", payload=reading)
        self.assertEqual(self.call("list").splitlines(), ["manual"])
        self.assertIn("Care home A / A17 · 候補", self.call("fit", name="manual"))
        self.assertFalse(self.demo_db.exists())

    def test_b17_same_timestamp_cannot_overwrite(self):
        reading = self.save_sample()
        self.call("record", name="manual", payload=reading)
        original = passes(self.db)
        reading["observations"][0]["value"] = 24000
        with self.assertRaises(ValueError):
            self.call("record", name="manual", payload=reading)
        self.assertEqual(passes(self.db), original)
        self.assertIn("Care home A / A17 · 候補", self.call("fit", name="manual"))

    def test_b18_mismatched_source_url(self):
        reading = self.save_sample()
        url = reading["searches"][0]["url"]
        reading["searches"][0]["url"] = "https://example.invalid/other"
        with self.assertRaises(ValueError):
            self.call("record", name="manual", payload=reading)
        self.assertEqual(passes(self.db), [])
        reading["searches"][0]["url"] = url
        self.call("record", name="manual", payload=reading)
        self.assertEqual(len(passes(self.db)), 1)

    def test_b19_concurrent_retries_have_one_record(self):
        reading = self.save_sample()
        ready = Barrier(4, timeout=10)

        def retry():
            ready.wait()
            return self.call("record", name="manual", payload=reading)

        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(retry) for _ in range(4)]
            for future in futures:
                self.assertIn("Recorded:", future.result())
        row, = passes(self.db)
        self.assertEqual(row[0], "manual")
        self.assertEqual(json.loads(row[2]), reading)
