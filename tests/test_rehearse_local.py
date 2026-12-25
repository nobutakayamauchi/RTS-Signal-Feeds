"""Exercise the report boundary without recursively running the repository suite."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from distribution.local import isolation
import rehearse_local as review


COMMIT = "1" * 40


class CheckoutTests(unittest.TestCase):
    def test_wrong_head_or_dirty_checkout(self):
        root = bytes(review.ROOT)
        for head, status, allowed in [(b"0" * 40, b"", False), (COMMIT.encode(), b"M x", False),
                                      (COMMIT.encode(), b"", True)]:
            with patch.object(review, "_git", side_effect=[root, head, b"H README.md", status]):
                self.assertEqual(review._clean(COMMIT), allowed)


    def test_partial_or_hidden_checkout(self):
        for flag in (b"h ", b"S "):
            with patch.object(review, "_git", side_effect=[
                bytes(review.ROOT), COMMIT.encode(), flag + b"README.md", b""
            ]):
                self.assertFalse(review._clean(COMMIT))

    def test_changed_dependency_stops_rehearsal(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "__init__.py").touch()
            (root / "sample.py").write_bytes(b"original")
            pins = {"sample": sha256(b"original").hexdigest()}
            review._check_dependency(root, pins)
            (root / "sample.py").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                review._check_dependency(root, pins)


class RehearsalTests(unittest.TestCase):
    def setUp(self):
        # A single synthetic test stands in for discovery, even in the success case.
        self.enterContext(patch.object(review, "REQUIRED", {"unittest.case"}))
        self.clean = self.enterContext(patch.object(review, "_clean", return_value=True))
        self.candidate = self.enterContext(patch.object(review, "_candidate", return_value={}))
        self.probe = self.enterContext(patch.object(isolation, "preflight"))
        self.discover = self.enterContext(patch.object(
            unittest.TestLoader, "discover", side_effect=lambda _: self.suite()))

    @staticmethod
    def suite():
        return unittest.TestSuite([unittest.FunctionTestCase(lambda: None)])

    def test_local_success_never_clears_external_actions(self):
        result = review.rehearse(COMMIT)
        self.assertEqual(result["status"], "LOCAL_TESTS_PASSED")
        self.assertEqual(result["tests"]["ran"], 1)
        self.assertEqual(result["checkout"], "MATCH")
        for key in ("approval", "distribution", "submission"):
            self.assertEqual(result[key], "HOLD")
        self.assertEqual(self.clean.call_count, 2)
        self.assertEqual(self.candidate.call_count, 2)

    def test_unpinned_or_unverified_checkout_stops_before_build(self):
        self.assertEqual(review.rehearse("main")["status"], "HOLD")
        self.clean.assert_not_called()
        self.clean.return_value = False
        self.assertEqual(review.rehearse(COMMIT)["status"], "HOLD")
        self.candidate.assert_not_called()

    def test_both_probes_required_before_suite(self):
        for failures in ([ValueError("private"), None], [None, OSError("private")]):
            self.probe.side_effect = failures
            result = review.rehearse(COMMIT)
            self.assertEqual(result["status"], "HOLD")
            self.assertEqual({result["read"], result["write"]}, {"PASS", "FAIL"})
            self.assertEqual(result["tests"]["status"], "NOT_RUN")
            self.assertNotIn("private", json.dumps(result))
        self.discover.assert_not_called()

    def test_changed_source_or_artifact_rejects_a_passing_run(self):
        self.clean.side_effect = [True, False]
        self.assertEqual(review.rehearse(COMMIT)["status"], "HOLD")
        self.clean.side_effect = None
        self.candidate.side_effect = [{"version": "a"}, {"version": "b"}]
        self.assertEqual(review.rehearse(COMMIT)["status"], "HOLD")

    def test_empty_missing_skipped_and_failing_tests(self):
        self.assertEqual(review._measure(unittest.TestSuite())["status"], "FAIL")
        with patch.object(review, "REQUIRED", {"test_missing"}):
            self.assertEqual(review._measure(self.suite())["missing"], ["test_missing"])
        for error, field in ((unittest.SkipTest, "skipped"), (AssertionError, "failures"),
                             (RuntimeError, "errors")):
            def failed():
                raise error("private")

            counts = review._measure(unittest.TestSuite([unittest.FunctionTestCase(failed)]))
            self.assertEqual(counts["status"], "FAIL")
            self.assertEqual(counts[field], 1)
            self.assertNotIn("private", json.dumps(counts))

    def test_runner_failure_redacts_exception(self):
        self.discover.side_effect = RuntimeError("private")
        result = review.rehearse(COMMIT)
        self.assertEqual(result["status"], "HOLD")
        self.assertEqual(result["error"], "suite")
        self.assertNotIn("private", json.dumps(result))
