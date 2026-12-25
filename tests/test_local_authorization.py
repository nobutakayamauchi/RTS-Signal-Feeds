"""Counterexamples and controls through the buyer-facing API, using test keys only."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import io
import json
from pathlib import Path
import re
import shutil
import stat
import threading
import time
import warnings
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from rts_foundation import one_shot, skill_gate
from rts_foundation.skill_gate import digest, encode
from distribution.local import bundle, isolation, release, runner, stage_foundation, storage
from local_fixture import LocalCase


class AuthorizationTests(LocalCase):
    def setUp(self):
        super().setUp()
        self.config, self.reading = map(json.loads, re.findall(
            r"```json\n(.*?)\n```", self.files["references/input.md"].decode(), re.S))

    def state(self, request):
        row = one_shot.observation(self.host.ledger, self.host.domain, runner.PROJECT,
                                   request.job, request.trial)
        return row["state"] if row else None

    def refused(self, req, signed, *, archive=None, host=None):
        def snapshot():
            return [p.read_bytes() if p.is_file() else None for p in (self.db, self.demo_db)]
        before = snapshot()
        with patch.object(isolation, "run", wraps=isolation.run) as backend:
            with self.assertRaises(ValueError):
                runner.execute(host or self.host, self.archive if archive is None else archive,
                               req, *signed)
            backend.assert_not_called()
        self.assertEqual(snapshot(), before)

    def test_s01_real_dispatch_then_replay(self):
        req = self.request("demo", through=1)
        signed = self.signed(req)
        display = runner.confirmation(signed[0])
        self.assertEqual((display["database"], display["change"], display["through"]),
                         ("demo", "書き込み", 1))
        self.assertEqual((display["starts"], display["cost"], display["sends"]), (1, 0, []))
        self.assertIsNone(self.state(req))
        self.assertFalse(self.demo_db.exists())
        self.assertIn("1 passes", runner.execute(self.host, self.archive, req, *signed))
        self.refused(req, signed)
        self.assertEqual(self.state(req), "DONE")
        self.assertFalse(self.db.exists())

    def test_s02_separate_publisher_and_trust_root(self):
        ledger = self.root / "empty"
        empty = replace(self.host, ledger=ledger, domain=release.provision(ledger))
        req = self.request("demo")
        signed = self.signed(req)
        self.refused(req, signed, host=empty)
        self.refused(req, signed, host=replace(self.host, publisher="a" * 64))
        with self.assertRaises(ValueError):
            empty.activate(self.archive, self.commit, self.policy, self.receipts, bytes(64))
        with self.assertRaises(ValueError):
            replace(self.host, owner=self.host.inspector)

    def test_s02_dependency_staging_uses_only_pinned_bytes(self):
        folder = self.root / "scripts"
        folder.mkdir()
        for name in stage_foundation.PINS:
            shutil.copy(Path(one_shot.__file__).with_name(name + ".py"), folder)
        staged = self.root / "trusted"
        stage_foundation.stage(self.root, staged)
        with self.assertRaises(FileExistsError):
            stage_foundation.stage(self.root, staged)
        (folder / "skill_gate.py").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            stage_foundation.stage(self.root, self.root / "changed")
        self.assertFalse((self.root / "changed").exists())

    def test_s03_every_member_and_container_are_bound(self):
        req = self.request("demo")
        signed = self.signed(req)
        for name, data in self.files.items():
            with self.subTest(path=name):
                self.refused(req, signed, archive=bundle._archive({**self.files, name: data + b" "}))
        self.refused(req, signed, archive=self.archive + b" ")
        self.refused(req, signed, archive=self.archive[:-1])
        self.refused(req, signed, archive=b"")

    def test_s03_s04_s08_missing_duplicate_mixed_and_recompressed(self):
        req = self.request("demo")
        signed = self.signed(req)
        worker = "scripts/watch.py"
        mixed = dict(self.files)
        mixed[worker] = (bundle.PACKAGE / worker).read_bytes()
        self.refused(req, signed, archive=bundle._archive(mixed))
        for variant in ("missing", "duplicate", "recompressed"):
            with self.subTest(variant=variant):
                buf = io.BytesIO()
                with ZipFile(buf, "w") as archive, ZipFile(io.BytesIO(self.archive)) as source:
                    for info in source.infolist():
                        raw = source.read(info)
                        if variant == "missing" and info.filename == worker:
                            continue
                        if variant == "recompressed":
                            info.compress_type = ZIP_DEFLATED
                        archive.writestr(info, raw)
                        if variant == "duplicate" and info.filename == worker:
                            with warnings.catch_warnings():
                                warnings.simplefilter("ignore", UserWarning)
                                archive.writestr(info, raw)
                self.refused(req, signed, archive=buf.getvalue())
        self.assertIn("4 passes", runner.execute(self.host, self.archive, req, *signed))

    def test_s04_exact_bytes_only_no_untrusted_path_resolution(self):
        req = self.request("demo")
        signed = self.signed(req)
        # Never extract or interpret these synthetic variants, even to a temp dir.
        for name, mode in (("../outside", stat.S_IFREG), ("/outside", stat.S_IFREG),
                           ("SKILL.MD", stat.S_IFREG), ("other", stat.S_IFREG),
                           ("link", stat.S_IFLNK), ("pipe", stat.S_IFIFO)):
            with self.subTest(name=name):
                buf = io.BytesIO(self.archive)
                with ZipFile(buf, "a") as z:
                    info = ZipInfo(name)
                    info.external_attr = (mode | 0o644) << 16
                    z.writestr(info, b"unused")
                self.refused(req, signed, archive=buf.getvalue())
        self.refused(req, signed, archive=b"0" * ((128 << 10) + 1))
        self.refused(req, signed, archive=self.archive * 2)

    def test_s05_changed_build_between_claim_and_invocation(self):
        req = self.request("demo")
        signed = self.signed(req)
        changed = dict(self.files, **{"scripts/fit.py": b"changed"})
        original = storage.transact

        def after_claim(*args, **kwargs):
            # Tie the change to the committed claim, not the number of checks.
            self.assertEqual(self.state(req), "UNKNOWN")
            with patch.object(bundle, "sources", return_value=changed):
                return original(*args, **kwargs)

        with patch.object(storage, "transact", side_effect=after_claim):
            self.refused(req, signed)
        self.assertEqual(self.state(req), "UNKNOWN")
        self.refused(req, signed)

    def test_s06_independent_roles_and_scope(self):
        now = int(time.time())
        decision = skill_gate.statement(self.policy["target"], self.policy, digest(self.manifest), now)
        # Even two otherwise valid text-gate signatures cannot authorize execution.
        plain = [dict(role=role, signature=key.sign(skill_gate.message(role, decision)).hex())
                 for role, key in zip(skill_gate.ROLES, self.keys)]
        skill_gate.verify(self.policy, decision, plain)
        for receipts in (plain, self.receipts[:1], self.receipts[::-1]):
            with self.assertRaises(ValueError):
                release.publishing_input(self.manifest, self.policy, receipts, now)
        for policy in [dict(self.policy, keys=dict.fromkeys(skill_gate.ROLES, self.host.inspector)),
                       dict(self.policy, target=dict(self.policy["target"], scope="read"))]:
            with self.assertRaises(ValueError):
                release.review(self.manifest, policy, now)

    def test_s07_revocations_separately(self):
        req = self.request("demo")
        signed = self.signed(req)
        for i, key in enumerate([self.host.publisher, self.host.owner, self.host.inspector,
                                 self.host.approver, self.commit, self.policy["approval"],
                                 bundle.VERSION, digest(self.archive), digest(self.manifest)]):
            with self.subTest(value=i):
                ledger = self.root / f"revoked-{i}"
                host = replace(self.host, ledger=ledger, domain=release.provision(ledger))
                host.activate(self.archive, self.commit, self.policy, self.receipts, self.signature)
                ticket = runner.prepare(host, self.archive, req)
                host.revoke_release(key)
                self.refused(req, (ticket, self.keys[3].sign(ticket)), host=host)
                with self.assertRaises(ValueError):
                    runner.prepare(host, self.archive, req)
        one_shot.revoke(self.host.ledger, self.host.domain, json.loads(signed[0])["id"])
        self.refused(req, signed)

    def test_s07_expiry_exact_boundary_and_handoff(self):
        req = self.request("list")
        signed = self.signed(req)
        self.refused(req, signed, host=replace(self.host, actor="replacement"))
        for clock in (0, json.loads(signed[0])["expires"], self.policy["expires"]):
            with patch.object(time, "time", return_value=clock):
                self.refused(req, signed)
        with patch.object(time, "time", return_value=self.policy["expires"]):
            with self.assertRaises(ValueError):
                runner.prepare(self.host, self.archive, req)
        with patch.object(time, "time", return_value=None):
            with self.assertRaises((TypeError, ValueError)):
                runner.prepare(self.host, self.archive, req)

    def test_s08_inert_old_archive_and_minimum(self):
        req = self.request("demo")
        signed = self.signed(req)
        held = (Path(__file__).resolve().parents[1] / "distribution/agensi"
                / "rts-signal-feeds-agensi-v1.0.0.zip").read_bytes()
        self.refused(req, signed, archive=held)
        self.refused(req, signed, host=replace(self.host, minimum="1.3.0"))
        with patch.object(bundle, "VERSION", "1.1.0"):
            with self.assertRaises(ValueError):
                self.install()

    def test_s09_tamper_then_valid_control(self):
        req = self.request("save", name="first", payload=self.config)
        signed = self.signed(req)
        for changed in (replace(req, name="other"), replace(req, payload=req.payload + b" "),
                        replace(req, trial="different"), replace(req, action="list", name="", payload=b"")):
            self.refused(changed, signed)
        self.refused(req, (signed[0], b""))
        self.refused(req, (signed[0], self.keys[0].sign(signed[0])))
        for k, v in (("cost", 1), ("retries", 1), ("sends", ["external"]), ("max_starts", 2)):
            wrong = encode(dict(json.loads(signed[0]), **{k: v}))
            self.refused(req, (wrong, self.keys[3].sign(wrong)))
        other = self.signed(req)
        self.assertIn("Saved watch", runner.execute(self.host, self.archive, req, *signed))
        self.refused(req, other)

    def test_s09_one_actual_start_out_of_eight(self):
        request = self.request("demo", through=1)
        signed = self.signed(request)
        ready = threading.Barrier(8, timeout=10)

        def go(_):
            ready.wait()
            try:
                return runner.execute(self.host, self.archive, request, *signed)
            except ValueError:
                return None

        with patch.object(isolation, "run", wraps=isolation.run) as start:
            with ThreadPoolExecutor(max_workers=8) as pool:
                outcomes = list(pool.map(go, range(8)))
            self.assertEqual(start.call_count, 1)
        self.assertEqual(outcomes.count(None), 7)
        self.assertEqual(self.state(request), "DONE")

    def test_s10_all_real_reads_preserve_content(self):
        self.call("demo")
        before = self.demo_db.read_bytes()
        for action in ("list", "targets", "fit", "changes"):
            self.call(action, demo=True)
        self.call("changes", demo=True, next_only=True)
        self.call("fit", demo=True, period="weekly", end="2026-12-09")
        self.assertEqual(before, self.demo_db.read_bytes())
        self.assertFalse(self.db.exists())

    def test_s11_bind_private_workspace_and_demo(self):
        req = self.request("list")
        signed = self.signed(req)
        self.refused(replace(req, demo=True), signed)
        outside = self.root / "other"
        outside.mkdir(mode=0o700)
        (outside / "buyer").mkdir(mode=0o700)
        self.refused(req, signed, host=replace(self.host, workspace=outside))
        self.assertEqual(self.call("list"), "")

    def test_s12_bad_input_before_dispatch(self):
        req = self.request("save", name="first", payload=self.config)
        for payload in (b"", b"{}", b"{", b'{"x":0,"x":1}', b" " * ((1 << 20) + 1),
                        encode(dict(self.config, rules=[])), b'{"value":NaN}'):
            with patch.object(isolation, "run") as launch, self.assertRaises(ValueError):
                runner.prepare(self.host, self.archive, replace(req, payload=payload))
            launch.assert_not_called()
            self.assertFalse(self.db.exists())

    def test_s14_text_stays_data_and_out_of_ledger(self):
        label = "PrivateItem-0007 [sample] $(no-action) | *"
        self.config["topic"] = label
        self.reading["topic"] = label
        self.call("save", name="--help", payload=self.config)
        self.call("record", name="--help", payload=self.reading)
        view = self.call("fit", name="--help")
        self.assertIn("PrivateItem-0007", view)
        self.assertIn("25000JPY/shift", view)
        self.assertIn("2026-12-07 10:00", view)
        self.assertNotIn(b"PrivateItem-0007", self.host.ledger.read_bytes())

    def test_s14_refusals_record_only_the_stage(self):
        req = self.request("save", name="PrivateTest", payload=self.config)
        ticket, _ = self.signed(req)
        self.refused(req, (ticket, b""))
        with self.assertRaises(ValueError):
            runner.prepare(self.host, self.archive, replace(req, payload=b"PrivateInput"))
        with self.host.transaction() as db:
            self.assertEqual(dict(db.execute("SELECT * FROM refusals")), {"execute": 1, "prepare": 1})
        for text in (b"PrivateTest", b"PrivateInput", b"Night shifts in Seto"):
            self.assertNotIn(text, self.host.ledger.read_bytes())

    def test_s15_loss_after_claim_no_unattended_retry(self):
        request = self.request("demo")
        signed = self.signed(request)
        with patch.object(isolation, "run", side_effect=InterruptedError):
            with self.assertRaises(ValueError):
                runner.execute(self.host, self.archive, request, *signed)
        self.assertEqual(self.state(request), "UNKNOWN")
        self.refused(request, signed)
        new_trial = replace(request, trial="replacement")
        self.refused(new_trial, self.signed(new_trial))
        self.assertFalse(self.demo_db.exists())

    def test_s15_interrupted_first_publication_cannot_be_auto_adopted(self):
        req = self.request("demo")
        signed = self.signed(req)
        with patch.object(storage.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(ValueError):
                runner.execute(self.host, self.archive, req, *signed)
        self.assertEqual(self.state(req), "UNKNOWN")
        self.assertFalse(self.demo_db.exists())
        retry = self.request("demo")
        pending = self.signed(retry)
        self.refused(retry, pending)
        self.host.adopt_restore(True, expected=None)
        self.refused(req, signed)
        self.call("demo")
        self.assertTrue(self.demo_db.exists())

    def test_s16_closed_v1_backup_replays_history(self):
        self.call("demo", through=3)
        snapshot = self.root / "closed-v1"
        shutil.copy2(self.demo_db, snapshot)
        earlier = self.call("changes", demo=True, end="2026-12-09")
        self.call("demo", through=4)
        self.assertIn("**解消**", self.call("changes", demo=True))
        self.assertEqual(earlier, self.call("changes", demo=True, end="2026-12-09"))
        shutil.copy2(snapshot, self.demo_db)
        self.host.adopt_restore(True, expected=digest(snapshot.read_bytes()))
        self.assertEqual(self.call("changes", demo=True), earlier)
        self.assertIn("**未解消**", earlier)
        self.assertEqual(snapshot.read_bytes(), self.demo_db.read_bytes())

    def test_s16_restore_rotates_authority(self):
        self.call("demo", through=1)
        backup = self.root / "backup"
        shutil.copy2(self.demo_db, backup)
        self.call("demo", through=3)
        req = self.request("changes", demo=True)
        pending = self.signed(req)
        shutil.copy2(backup, self.demo_db)
        self.refused(req, pending)
        with self.assertRaises(ValueError):
            self.call("fit", demo=True)
        req = self.request("changes", demo=True)
        pending = self.signed(req)
        with self.assertRaises(ValueError):
            self.host.adopt_restore(True, expected="0" * 64)
        self.host.adopt_restore(True, expected=digest(backup.read_bytes()))
        self.refused(req, pending)
        self.assertIn("A17 · 候補", self.call("fit", demo=True))
        self.assertEqual(self.demo_db.read_bytes(), backup.read_bytes())
        self.assertFalse(self.db.exists())

    def test_s14_reject_nonprintable_json_escapes(self):
        req = self.request("save", name="guard", payload=self.config)
        for escaped in (r"\ud800", r"\u001b", r"\u007f"):
            data = req.payload.replace(b"Night shifts in Seto", escaped.encode())
            with self.subTest(escaped=escaped), self.assertRaises(ValueError):
                runner.prepare(self.host, self.archive, replace(req, payload=data))
        self.assertFalse(self.db.exists())

    def test_s17_no_unchecked_fallback(self):
        self.call("demo")
        for req in (self.request("demo"), self.request("list"),
                    self.request("fit", demo=True), self.request("changes", demo=True)):
            ticket, _ = self.signed(req)
            self.refused(req, (ticket, bytes(64)))
        for action in ("shell", "download", "install"):
            with self.assertRaises(ValueError):
                runner.prepare(self.host, self.archive, self.request(action))

    def test_s18_stop_while_waiting_and_recover_at_higher_version(self):
        self.call("demo", through=1)
        req = self.request("demo", through=2)
        signed = self.signed(req)
        original = storage.transact

        def stop(*args, **kwargs):
            self.host.stop()
            return original(*args, **kwargs)

        with patch.object(storage, "transact", side_effect=stop):
            self.refused(req, signed)
        with self.assertRaises(ValueError):
            self.host.activate(self.archive, self.commit, self.policy, self.receipts, self.signature)
        old = self.archive
        with patch.object(bundle, "VERSION", "1.2.1"):
            self.install()
            self.assertIn("A17 · 候補", self.call("fit", demo=True))
            self.refused(req, signed, archive=old)
            self.call("demo", through=2)
            self.assertIn("A17 · 条件外", self.call("fit", demo=True))
        with self.assertRaises(ValueError):
            self.install()
