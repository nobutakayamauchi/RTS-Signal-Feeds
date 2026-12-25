"""Interpreter selection and the pre-claim boundary. Test keys and scratch DBs only."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from rts_foundation import one_shot
from distribution.local import bundle, isolation, runner
from local_fixture import LocalCase


class RuntimeTests(unittest.TestCase):
    def mapping(self, path, *, inode_delta=0):
        info = path.stat()
        dev = f"{os.major(info.st_dev):x}:{os.minor(info.st_dev):x}"
        data = f"0-ffffffffffffffff r-xp 0 {dev} {info.st_ino + inode_delta} {path}\n"
        return patch("builtins.open", return_value=io.BytesIO(os.fsencode(data)))

    def test_only_the_mapped_libpython_is_added(self):
        exe = Path(sys.executable).resolve()
        with self.mapping(exe):
            normal = isolation._runtime()
        with tempfile.TemporaryDirectory() as folder:
            version = f"{sys.version_info.major}.{sys.version_info.minor}{sys.abiflags}"
            lib = Path(folder) / f"libpython{version}.so.1.0"
            lib.touch()
            with self.mapping(lib):
                shared = isolation._runtime()
            start = shared.index(str(lib)) - 1
            self.assertEqual(shared[start:start+3], [
                "--ro-bind", str(lib), f"/lib/{os.uname().machine}-linux-gnu/{lib.name}"])
            self.assertEqual(shared[:start] + shared[start+3:], normal)
            self.assertNotIn(folder, shared)
            with self.mapping(lib, inode_delta=1), self.assertRaises(ValueError):
                isolation._runtime()

    def test_arm64_paths_only(self):
        # Check the plan only. This does not exercise the Arm loader or filter.
        lib = Path("/trusted/lib/libpython3.12.so.1.0")
        with patch.object(os, "uname") as uname, patch.object(
                isolation, "_libpython", return_value=lib):
            uname.return_value.machine = "aarch64"
            args = isolation._runtime()
        self.assertEqual(args[:3], ["--ro-bind", "/lib/ld-linux-aarch64.so.1",
                                    "/lib/ld-linux-aarch64.so.1"])
        index = args.index(str(lib))
        self.assertEqual(args[index-1:index+2], [
            "--ro-bind", str(lib), f"/lib/aarch64-linux-gnu/{lib.name}"])

    def test_unknown_mapping_and_architecture_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            other = Path(folder) / "libpython0.0.so.1.0"
            other.touch()
            with self.mapping(other), self.assertRaises(ValueError):
                isolation._runtime()
        with patch.object(os, "uname") as uname, self.assertRaises(ValueError):
            uname.return_value.machine = "unsupported"
            isolation._runtime()

    def test_real_probe_uses_the_requested_bind_and_no_product_data(self):
        for write in (False, True):
            with self.subTest(write=write), patch.object(
                    subprocess, "run", wraps=subprocess.run) as launch:
                isolation.preflight(write=write)
                launch.assert_called_once()
                cmd = launch.call_args.args[0]
                self.assertIn("--bind-fd" if write else "--ro-bind-fd", cmd)
                self.assertEqual(launch.call_args.kwargs["env"], {})
                self.assertIn("--clearenv", cmd)
                self.assertIn(isolation._BOOTSTRAP, cmd)
                self.assertEqual(json.loads(launch.call_args.kwargs["input"]),
                                 ["/state/probe.sqlite3" if write else ":memory:"])


class PreflightTests(LocalCase):
    def unspent(self, req, signed):
        with patch.object(isolation, "run") as dispatch:
            with self.assertRaises(ValueError):
                runner.execute(self.host, self.archive, req, *signed)
            dispatch.assert_not_called()
        with self.host.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM spent").fetchone(), (0,))
            self.assertEqual(db.execute("SELECT count(content) FROM snapshots").fetchone(), (0,))
        self.assertFalse(self.db.exists())
        self.assertFalse(self.demo_db.exists())

    def test_active_interpreter_before_claim_and_after_restoration(self):
        """Run under both a shared interpreter and one without a libpython dependency."""
        req = self.request("list")
        signed = self.signed(req)
        shared = isolation._libpython(Path(sys.executable).resolve())
        runtime = isolation._runtime()
        if shared is None:
            self.assertFalse(any(Path(arg).name.startswith("libpython") for arg in runtime))
        else:
            # Change only the libpython mount. Verify the actual loader error, not
            # just any refused operation (e.g. unavailable namespaces or bad keys).
            i = runtime.index(str(shared)) - 1
            self.assertEqual(runtime[i], "--ro-bind")
            without = runtime[:i] + runtime[i+3:]
            misplaced = runtime.copy()
            misplaced[i+2] = "/unsearched/" + shared.name
            original = subprocess.run
            errors = []

            def observe(*args, **kwargs):
                kwargs["stderr"] = subprocess.PIPE
                try:
                    return original(*args, **kwargs)
                except subprocess.CalledProcessError as exc:
                    errors.append((exc.returncode, exc.stderr))
                    raise

            for label, plan in (("absent", without), ("not searchable", misplaced)):
                errors.clear()
                with self.subTest(label=label), patch.object(isolation, "_runtime", return_value=plan), \
                        patch.object(subprocess, "run", side_effect=observe):
                    self.unspent(req, signed)
                    self.assertEqual(len(errors), 1)
                    self.assertEqual(errors[0][0], 127)
                    self.assertIn(b"libpython", errors[0][1])

        # The untouched interpreter must work with the original disposable ticket.
        with patch.object(isolation, "run", wraps=isolation.run) as dispatch:
            self.assertEqual(runner.execute(self.host, self.archive, req, *signed), "")
            with self.assertRaises(ValueError):
                runner.execute(self.host, self.archive, req, *signed)
            dispatch.assert_called_once()
        with self.host.transaction() as db:
            self.assertEqual(db.execute("SELECT state FROM spent").fetchall(), [("DONE",)])

    def test_unavailable_sandbox_and_missing_seccomp_do_not_spend(self):
        req = self.request("demo", through=1)
        signed = self.signed(req)
        for name, value in (("_BWRAP", "/absent"),
                            ("_BOOTSTRAP", isolation._BOOTSTRAP.replace(
                                "libseccomp.so.2", "missing.so")),
                            ("_PROBE", b"pass")):
            with self.subTest(name=name), patch.object(isolation, name, value):
                self.unspent(req, signed)
        self.assertIn("1 passes", runner.execute(self.host, self.archive, req, *signed))
        with patch.object(isolation, "preflight") as probe, self.assertRaises(ValueError):
            runner.execute(self.host, self.archive, req, *signed)
        probe.assert_not_called()

    def test_timeout_and_invalid_signature(self):
        req = self.request("list")
        ticket, signature = self.signed(req)
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("probe", 10)) as launch:
            self.unspent(req, (ticket, bytes(64)))
            launch.assert_not_called()
            self.unspent(req, (ticket, signature))
            launch.assert_called_once()

    def test_missing_mapping_or_ctypes_fails_closed(self):
        req = self.request("list")
        signed = self.signed(req)
        with patch.object(subprocess, "run") as launch:
            with patch.dict(sys.modules, {"ctypes": None}):
                self.unspent(req, signed)
            with patch.object(isolation, "open", create=True, side_effect=PermissionError):
                self.unspent(req, signed)
            launch.assert_not_called()

    def test_stop_during_probe_does_not_spend(self):
        req = self.request("demo")
        signed = self.signed(req)
        with patch.object(isolation, "preflight", side_effect=lambda **kw: self.host.stop()) as probe:
            self.unspent(req, signed)
        probe.assert_called_once_with(write=True)
        with self.host.transaction() as db:
            self.assertEqual(db.execute("SELECT active FROM release").fetchone(), (0,))

    def test_revocation_and_expiry_during_probe(self):
        req = self.request("list")
        signed = self.signed(req)
        token = json.loads(signed[0])

        def revoke(**kwargs):
            one_shot.revoke(self.host.ledger, self.host.domain, token["id"])

        with patch.object(isolation, "preflight", side_effect=revoke) as probe:
            self.unspent(req, signed)
        probe.assert_called_once_with(write=False)

        signed = self.signed(req)
        expires = json.loads(signed[0])["expires"]
        with patch("time.time", return_value=expires - 1) as clock:
            def expire(**kwargs):
                clock.return_value = expires

            with patch.object(isolation, "preflight", side_effect=expire) as probe:
                self.unspent(req, signed)
            probe.assert_called_once_with(write=False)

    def test_changed_build_before_claim_is_unspent(self):
        req = self.request("demo")
        signed = self.signed(req)
        changed = {**self.files, "scripts/fit.py": b"changed"}
        with patch.object(bundle, "sources", side_effect=[self.files, changed]) as builds:
            self.unspent(req, signed)
        self.assertEqual(builds.call_count, 2)

    def test_expired_at_claim_after_final_signature_check(self):
        req = self.request("list")
        signed = self.signed(req)
        expires = json.loads(signed[0])["expires"]
        verify = runner.verify
        with patch("time.time", return_value=expires - 1) as clock:
            def last_check(*args):
                verify(*args)
                clock.return_value = expires

            def probe(**kwargs):
                self.enterContext(patch.object(runner, "verify", side_effect=last_check))

            with patch.object(isolation, "preflight", side_effect=probe) as check:
                self.unspent(req, signed)
            check.assert_called_once_with(write=False)
            self.assertEqual(clock.return_value, expires)
