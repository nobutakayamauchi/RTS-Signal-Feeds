"""Storage fault injection with fabricated v1 data, never a real buyer database."""
from contextlib import closing
import errno
import fcntl
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from distribution.local import storage


def saved(path):
    path.touch(mode=0o600)
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE watches (name TEXT PRIMARY KEY, settings TEXT NOT NULL);
            CREATE TABLE passes (watch TEXT NOT NULL REFERENCES watches(name),
                checked_at TEXT NOT NULL, evidence TEXT NOT NULL, PRIMARY KEY (watch, checked_at));
            INSERT INTO watches VALUES ('test', '{}');
            INSERT INTO passes VALUES ('test', '2026-12-08', '{"status":"open"}');
        """)
    return "saved"


def record(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT OR IGNORE INTO passes VALUES ('test','2026-12-10','{}')")
    return "recorded"


class StorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        for name in ("buyer", "demo"):
            (self.root / name).mkdir(mode=0o700)
        self.db = self.root / "buyer/watch.sqlite3"

    def run_action(self, operation, invoke, demo=False):
        return storage.transact(self.root, demo, operation, invoke)

    def test_s10_read_only_and_missing(self):
        self.assertEqual(self.run_action("list", lambda db: ""), "")
        self.assertFalse(self.db.exists())
        saved(self.db)
        initial = self.db.read_bytes()
        for action in ("list", "targets", "fit", "changes"):
            with self.subTest(action=action):
                with self.assertRaises(ValueError):
                    self.run_action(action, record)
                self.assertEqual(initial, self.db.read_bytes())

    def test_s11_reject_links_public_mode_and_sidecars(self):
        old = self.root / "old"
        saved(old)
        for setup in (lambda: self.db.symlink_to(old), lambda: self.db.hardlink_to(old),
                      lambda: self.db.touch(mode=0o644), lambda: self.db.mkdir()):
            setup()
            run = Mock()
            with self.assertRaises(ValueError):
                self.run_action("save", run)
            run.assert_not_called()
            if self.db.is_dir():
                self.db.rmdir()
            else:
                self.db.unlink()
        self.db.with_suffix(".sqlite3-wal").touch()
        with self.assertRaises(ValueError):
            self.run_action("save", run)
        run.assert_not_called()

    def test_s11_folder_and_partition(self):
        run = Mock()
        for action, demo in (("demo", False), ("save", True), ("record", True)):
            with self.assertRaises(ValueError):
                self.run_action(action, run, demo)
        self.db.parent.rmdir()
        self.db.parent.symlink_to(self.root / "demo")
        with self.assertRaises(ValueError):
            self.run_action("save", run)
        run.assert_not_called()

    def test_s12_save_cannot_insert_records_or_touch_demo(self):
        with self.assertRaises(ValueError):
            self.run_action("save", saved)
        self.assertFalse(self.db.exists())
        self.assertEqual(self.run_action("demo", saved, demo=True), "saved")
        self.assertFalse(self.db.exists())
        self.assertTrue((self.root / "demo" / "watch.sqlite3").is_file())

    def test_s12_no_partial_initialization(self):
        run = Mock()
        with self.assertRaises(ValueError):
            self.run_action("record", run)
        run.assert_not_called()

        def fail_after_setup(path):
            saved(path)
            raise ValueError("invalid settings")

        with self.assertRaises(ValueError):
            self.run_action("save", fail_after_setup)
        self.assertFalse(self.db.exists())
        self.assertEqual(set(self.root.iterdir()), {self.root / "demo", self.root / "buyer"})

    def test_s15_interrupted_capacity_and_fresh_retry(self):
        saved(self.db)
        initial = self.db.read_bytes()

        def interrupted(path):
            record(path)
            raise SystemExit(1)

        with self.assertRaises(SystemExit):
            self.run_action("record", interrupted)
        self.assertEqual(initial, self.db.read_bytes())
        with patch.object(os, "replace", side_effect=OSError(errno.ENOSPC, "full")):
            with self.assertRaises(ValueError):
                self.run_action("record", record)
        self.assertEqual(initial, self.db.read_bytes())
        for _ in range(2):
            self.assertEqual(self.run_action("record", record), "recorded")
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(db.execute("SELECT count(*) FROM passes").fetchone(), (2,))

    def test_s15_cooperative_writer_lock_timeout(self):
        saved(self.db)
        initial = self.db.read_bytes()
        run = Mock()
        fd = os.open(self.db.parent, os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with patch.object(storage, "LOCK_SECONDS", .02), self.assertRaises(ValueError):
                self.run_action("record", run)
        finally:
            os.close(fd)
        run.assert_not_called()
        self.assertEqual(initial, self.db.read_bytes())
        self.assertEqual(self.run_action("record", record), "recorded")

    def test_s15_host_exit_never_publishes_pending_copy(self):
        saved(self.db)
        initial = self.db.read_bytes()
        script = """
import os, sys, sqlite3
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from distribution.local import storage

def stopped(stage):
    with sqlite3.connect(stage) as db:
        db.execute("INSERT INTO passes VALUES ('test','2026-12-10','{}')")
    os._exit(7)

storage.transact(Path(sys.argv[2]), False, 'record', stopped)
"""
        result = subprocess.run([sys.executable, "-I", "-B", "-S", "-c", script,
                                 Path(__file__).resolve().parents[1], self.root], timeout=5)
        self.assertEqual(result.returncode, 7)
        self.assertEqual(initial, self.db.read_bytes())
        pending, = self.root.glob(".pending-buyer-*")
        self.assertEqual(pending.stat().st_mode & 0o777, 0o700)
        # After reconciliation a newly authorized invocation ignores the leftover.
        self.assertEqual(self.run_action("record", record), "recorded")
        self.assertTrue(pending.is_dir())

    def test_s15_active_sqlite_writer(self):
        saved(self.db)
        initial = self.db.read_bytes()
        run = Mock()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("BEGIN IMMEDIATE")
            with self.assertRaises(ValueError):
                self.run_action("record", run)
        run.assert_not_called()
        self.assertEqual(initial, self.db.read_bytes())
        self.assertEqual(self.run_action("record", record), "recorded")

    def test_s15_detect_live_change(self):
        saved(self.db)

        def collision(staging):
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute("INSERT INTO watches VALUES ('other','{}')")
            return record(staging)

        with self.assertRaises(ValueError):
            self.run_action("record", collision)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM passes").fetchone(), (1,))
            self.assertEqual(db.execute("SELECT count(*) FROM watches").fetchone(), (2,))

    def test_s16_import_closed_snapshot_preserve_history_and_restore(self):
        old = self.root / "old"
        saved(old)
        initial = old.read_bytes()
        shutil.copy2(old, self.db)

        def history(stage):
            with closing(sqlite3.connect(stage)) as db:
                return repr(db.execute("SELECT * FROM passes WHERE checked_at<=?", ("2026-12-09",)).fetchall())

        expected = history(old)
        self.assertEqual(self.run_action("fit", history), expected)
        self.run_action("record", record)
        self.assertEqual(self.run_action("fit", history), expected)
        self.assertEqual(old.read_bytes(), initial)
        shutil.copy2(old, self.db)
        self.assertEqual(self.run_action("fit", history), expected)
        self.assertEqual(self.db.read_bytes(), initial)

    def test_s16_reject_incompatible_schema_before_launch(self):
        for sql in ("PRAGMA user_version=2", "DROP TABLE passes",
                    "CREATE TRIGGER extra AFTER INSERT ON watches BEGIN SELECT 1; END"):
            with self.subTest(sql=sql):
                saved(self.db)
                with closing(sqlite3.connect(self.db)) as db:
                    db.executescript(sql)
                run = Mock()
                with self.assertRaises(ValueError):
                    self.run_action("fit", run)
                run.assert_not_called()
                self.db.unlink()

    def test_s16_reject_rewrite_of_existing_evidence(self):
        saved(self.db)
        initial = self.db.read_bytes()

        def altered(stage):
            with closing(sqlite3.connect(stage)) as db, db:
                db.execute("UPDATE passes SET evidence='{}'")
            return "recorded"

        with self.assertRaises(ValueError):
            self.run_action("record", altered)
        self.assertEqual(self.db.read_bytes(), initial)
