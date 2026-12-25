"""Stop/publication ordering, using a synthetic worker and real ledger locking."""
from concurrent.futures import ThreadPoolExecutor
import sqlite3
import threading
from unittest.mock import patch

from distribution.local import isolation, runner, storage
from local_fixture import LocalCase
from test_local_storage import saved


def worker(_source, _args, _payload, folder, _write):
    return saved(folder / storage.NAME)


class StopPublicationTests(LocalCase):
    def setUp(self):
        super().setUp()
        # These synthetic worker tests must still run on hosts without bwrap.
        self.enterContext(patch.object(isolation, "preflight", return_value=None))

    def test_stop_wins_before_final_authorization(self):
        req = self.request("demo")
        signed = self.signed(req)

        def stop_then_return(*args):
            self.host.stop()
            return worker(*args)

        with patch.object(isolation, "run", side_effect=stop_then_return):
            with self.assertRaises(ValueError):
                runner.execute(self.host, self.archive, req, *signed)
        self.assertFalse(self.demo_db.exists())
        with self.host.transaction() as db:
            self.assertEqual(db.execute("SELECT active FROM release").fetchone(), (0,))
            self.assertEqual(db.execute("SELECT state FROM spent").fetchone(), ("UNKNOWN",))
            self.assertEqual(db.execute("SELECT content FROM snapshots WHERE demo=1").fetchone(), (None,))

    def test_pending_rename_and_stop_are_serialized(self):
        req = self.request("demo")
        signed = self.signed(req)
        original = storage.os.replace
        stop_started = threading.Event()
        stop_done = threading.Event()
        order = []
        locked = []

        def stop():
            stop_started.set()
            self.host.stop()
            order.append("stop")
            stop_done.set()

        with ThreadPoolExecutor(max_workers=1) as pool:
            def interleaved_rename(*args, **kwargs):
                # Probe the real cross-connection transaction without a sleep.
                with sqlite3.connect(self.host.ledger, timeout=0) as probe:
                    try:
                        probe.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError as exc:
                        if "locked" not in str(exc):
                            raise
                        locked.append(True)
                    else:
                        locked.append(False)
                        probe.rollback()
                future = pool.submit(stop)
                self.assertTrue(stop_started.wait(2))
                stop_done.wait(.25)
                original(*args, **kwargs)
                order.append("publish")
                return future

            with patch.object(isolation, "run", side_effect=worker), patch.object(
                    storage.os, "replace", side_effect=interleaved_rename):
                self.assertEqual(runner.execute(self.host, self.archive, req, *signed), "saved")
        self.assertEqual(locked, [True])
        self.assertEqual(order, ["publish", "stop"])
        self.assertTrue(self.demo_db.is_file())
        with self.host.transaction() as db:
            self.assertEqual(db.execute("SELECT active FROM release").fetchone(), (0,))
            self.assertEqual(db.execute("SELECT state FROM spent").fetchone(), ("DONE",))
        with self.assertRaises(ValueError):
            runner.prepare(self.host, self.archive, self.request("demo"))

    def test_failed_rename_requires_reconciliation(self):
        req = self.request("demo")
        with patch.object(isolation, "run", side_effect=worker), patch.object(
                storage.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(ValueError):
                runner.execute(self.host, self.archive, req, *self.signed(req))
        self.assertFalse(self.demo_db.exists())
        with self.host.transaction() as db:
            self.assertEqual(db.execute("SELECT state FROM spent").fetchone(), ("UNKNOWN",))
            self.assertIsNotNone(db.execute("SELECT content FROM snapshots WHERE demo=1").fetchone()[0])
        self.host.adopt_restore(True, expected=None)
        with patch.object(isolation, "run", side_effect=worker):
            req = self.request("demo")
            self.assertEqual(runner.execute(self.host, self.archive, req, *self.signed(req)), "saved")
