"""S13: exercise the real local sandbox with synthetic probes, no live network."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from distribution.local import isolation


class IsolationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.stage = self.root / "private"
        self.stage.mkdir(mode=0o700)
        self.db = self.stage / "watch.sqlite3"

    def probe(self, source, *, write=False, payload=b""):
        return isolation.run(source.encode(), ["--db", str(self.db)], payload, self.stage, write)

    def test_sqlite_write_and_read_control(self):
        result = self.probe("""
import sqlite3, sys
db = sqlite3.connect(sys.argv[2])
db.execute("CREATE TABLE sample(value TEXT)")
db.execute("INSERT INTO sample VALUES (?)", (sys.stdin.read(),))
db.commit()
db.close()
print(__file__, sys.argv[0], sys.executable)
""", write=True, payload="架空".encode())
        self.assertEqual(result, "/product.py /product.py /runtime/bin/python3\n")
        self.assertEqual(self.db.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.probe("""
import sqlite3, sys
print(sqlite3.connect(sys.argv[2]).execute("SELECT value FROM sample").fetchone()[0])
"""), "架空\n")
        before = self.db.read_bytes()
        with self.assertRaises(ValueError):
            self.probe("import sys; open(sys.argv[2], 'wb').close()")
        self.assertEqual(self.db.read_bytes(), before)

    def test_no_host_data_or_inherited_secrets(self):
        outside = self.root / "unmounted"
        outside.write_text("private")
        with patch.dict(os.environ, {"TEST_HOST_ONLY": "private"}):
            result = self.probe("""
import os, sys
print(os.getenv("TEST_HOST_ONLY"), os.path.exists(sys.stdin.read()))
print(os.path.exists("/proc"), os.path.exists("/etc"), os.listdir("/state"))
for fd in range(3, 32):
    try:
        os.fstat(fd)
    except OSError:
        continue
    raise AssertionError("inherited descriptor")
""", payload=os.fsencode(outside))
        self.assertEqual(result, "None False\nFalse False []\n")

    def test_arguments_and_data_stay_off_command_line(self):
        args = ["--db", str(self.db), "--name=架空日勤"]
        with patch.object(isolation.subprocess, "run", wraps=isolation.subprocess.run) as launch:
            result = isolation.run(b"import sys; print(sys.argv[3], sys.stdin.read())",
                                   args, b"private data", self.stage, False)
        self.assertEqual(result, "--name=架空日勤 private data\n")
        command = " ".join(launch.call_args.args[0])
        for private in (str(self.db), args[2], "private data"):
            self.assertNotIn(private, command)

    def test_no_sockets_fork_or_exec(self):
        # Socket creation only. Never connect or invoke a live executable.
        result = self.probe("""
import errno, os, socket
for probe in (socket.socket, os.fork, lambda: os.execv("/absent", ["absent"])):
    try:
        probe()
    except OSError as error:
        print(error.errno == errno.EPERM)
    else:
        os._exit(1)
""", write=True)
        self.assertEqual(result, "True\n" * 3)

    def test_read_only_source_and_root_even_during_write(self):
        result = self.probe("""
import errno
for path in ("/product.py", "/unapproved"):
    try:
        open(path, "wb")
    except OSError as error:
        print(error.errno == errno.EROFS)
""", write=True)
        self.assertEqual(result, "True\nTrue\n")

    def test_no_fallback_when_isolation_is_unavailable(self):
        marker = "import sys; open(sys.argv[2], 'wb').close()"
        for key, value in (("_BWRAP", "/absent"),
                           ("_BOOTSTRAP", isolation._BOOTSTRAP.replace("libseccomp.so.2", "missing.so"))):
            with self.subTest(key=key), patch.object(isolation, key, value):
                with self.assertRaises(ValueError):
                    self.probe(marker, write=True)
                self.assertFalse(self.db.exists())

    def test_reject_oversized_io_and_unexpected_files(self):
        with self.assertRaises(ValueError):
            self.probe("print('x' * (1 << 20))")
        with self.assertRaises(ValueError):
            self.probe("print(1)", payload=b"x" * (1 << 20) + b"x")
        (self.stage / "unrelated").touch(mode=0o600)
        with self.assertRaises(ValueError):
            self.probe("print(1)")
