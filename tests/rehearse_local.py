"""Run the offline suite in a clean, independently reviewed checkout.

From its root, with the private staged dependencies on PYTHONPATH:
    python3 -B tests/rehearse_local.py EXPECTED_COMMIT

Only temporary test credentials and databases are used. No release authority.
"""
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
REQUIRED = {
    "test_agensi_package", "test_discovery_sweep", "test_signal_report", "test_signal_watch",
    "test_local_authorization", "test_local_buyers", "test_local_isolation", "test_local_runtime",
    "test_local_storage", "test_stop_publication", "test_local_consent", "test_rehearse_local",
    "test_delivery_review",
}


def _git(*args):
    return subprocess.check_output(
        ["git", "--no-optional-locks", *args], cwd=ROOT, timeout=20,
        stderr=subprocess.DEVNULL).strip()


def _clean(commit):
    return (Path.cwd() == ROOT
            and _git("rev-parse", "--show-toplevel") == os.fsencode(ROOT)
            and _git("rev-parse", "--verify", "HEAD") == commit.encode("ascii")
            and all(row.startswith(b"H ") for row in _git("ls-files", "-v", "-z").split(b"\0") if row)
            and not _git("status", "--porcelain=v1", "--untracked-files=all", "--ignored"))


def _check_dependency(root, pins):
    # Re-check the externally staged *source* each time. This is not permission
    # to import from an untrusted Python environment or from the supplied ZIP.
    if root.is_symlink() or not root.is_dir():
        raise ValueError("invalid staging directory")
    for name, pin in {**pins, "__init__": sha256(b"").hexdigest()}.items():
        path = root / (name + ".py")
        if (path.is_symlink() or not path.is_file() or path.stat().st_size > 65536
                or sha256(path.read_bytes()).hexdigest() != pin):
            raise ValueError("staged sources changed")


def _candidate(commit):
    import cryptography
    from importlib.util import find_spec
    from distribution.local.stage_foundation import PINS

    package = Path(find_spec("rts_foundation").origin)
    if package.name != "__init__.py":
        raise ValueError("unrecognized staging layout")
    _check_dependency(package.parent, PINS)
    from distribution.local import bundle, isolation

    archive = bundle.build()
    manifest, _ = bundle.inspect(archive, commit)
    shared = isolation._libpython(Path(sys.executable).resolve(strict=True))
    version = subprocess.check_output([isolation._BWRAP, "--version"], timeout=5,
                                      stderr=subprocess.DEVNULL).strip()
    if not re.fullmatch(rb"bubblewrap [0-9]+(?:\.[0-9]+)+", version):
        raise ValueError("unrecognized bubblewrap version")
    return dict(version=bundle.VERSION, zip_sha256=sha256(archive).hexdigest(),
                manifest_sha256=sha256(manifest).hexdigest(), cryptography=cryptography.__version__,
                shared_python=shared is not None, bubblewrap=version.decode("ascii").split()[1])


class _Result(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.modules = set()

    def startTest(self, test):
        self.modules.add(type(test).__module__)
        super().startTest(test)


def _measure(suite):
    planned = suite.countTestCases()
    result = _Result()
    suite.run(result)
    missing = REQUIRED - result.modules
    passed = (planned > 0 and result.testsRun == planned and not missing
              and result.wasSuccessful() and not result.skipped and not result.expectedFailures)
    return dict(status="PASS" if passed else "FAIL", planned=planned, ran=result.testsRun,
                skipped=len(result.skipped), errors=len(result.errors), failures=len(result.failures),
                expected_failures=len(result.expectedFailures),
                unexpected_successes=len(result.unexpectedSuccesses), missing=sorted(missing))


def rehearse(commit):
    report = dict(status="HOLD", distribution="HOLD", submission="HOLD", approval="HOLD", release="HOLD",
                  started=datetime.now(timezone.utc).isoformat(), system=sys.platform,
                  machine=os.uname().machine, python=sys.version.split()[0],
                  sqlite=sqlite3.sqlite_version, read="NOT_RUN", write="NOT_RUN",
                  tests={"status": "NOT_RUN"}, checkout="NOT_VERIFIED")
    phase = "checkout"
    try:
        if not re.fullmatch("[a-f0-9]{40}", commit) or not _clean(commit):
            return report
        report.update(commit=commit, checkout="BEFORE_ONLY")
        phase = "candidate"
        report["candidate"] = _candidate(commit)
        from distribution.local import isolation

        for mode in ("read", "write"):
            try:
                isolation.preflight(write=mode == "write")
                report[mode] = "PASS"
            except (OSError, ValueError, RuntimeError):
                report[mode] = "FAIL"
        if report["read"] == report["write"] == "PASS":
            phase = "suite"
            report["tests"] = _measure(unittest.TestLoader().discover(str(ROOT / "tests")))
        phase = "recheck"
        if _clean(commit) and report["candidate"] == _candidate(commit):
            report["checkout"] = "MATCH"
            if report["tests"]["status"] == "PASS":
                report["status"] = "LOCAL_TESTS_PASSED"
        else:
            report["checkout"] = "CHANGED"
    except Exception:
        # Paths, test tracebacks and payloads must stay out of the portable record.
        report["error"] = phase
    return report


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"  # Also suppress caches in CLI subprocesses.
    sys.path.insert(0, str(ROOT))
    with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
        evidence = rehearse(sys.argv[1] if len(sys.argv) == 2 else "")
    print(json.dumps(evidence, sort_keys=True))
    sys.exit(0 if evidence["status"] == "LOCAL_TESTS_PASSED" else 1)
