"""Single-host v1 watch storage. Only the signed host owns these directories.

Every caller must use this broker. Never share the managed file with an external
SQLite writer. Import a closed, private backup, not a live or WAL-mode database.
"""
import fcntl
import os
import re
import sqlite3
import stat
import time
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


MAX_DB = 16 << 20
LOCK_SECONDS = 3
NAME = "watch.sqlite3"
WRITES = {"save", "record", "demo"}
READS = {"list", "targets", "fit", "changes"}
SCHEMA = {
    "watches": "CREATE TABLE watches (name TEXT PRIMARY KEY, settings TEXT NOT NULL)",
    "passes": ("CREATE TABLE passes (watch TEXT NOT NULL REFERENCES watches(name), "
               "checked_at TEXT NOT NULL, evidence TEXT NOT NULL, PRIMARY KEY (watch, checked_at))"),
}


def _require(condition):
    if not condition:
        raise ValueError("invalid local watch store")


def _directory(path):
    info = path.lstat()
    _require(path.is_absolute() and path.resolve(strict=True) == path
             and info.st_uid == os.geteuid() and info.st_mode == stat.S_IFDIR | 0o700)
    return info.st_dev, info.st_ino


@contextmanager
def _lock(folder):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        deadline = time.monotonic() + LOCK_SECONDS
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                _require(time.monotonic() < deadline)
                time.sleep(.01)
        yield fd
    finally:
        os.close(fd)


def _identity(path):
    # Reject links, SQLite journals, WALs, unknown files and oversized imports.
    entries = os.listdir(path.parent)
    if not entries:
        return None
    _require(entries == [NAME])
    info = path.lstat()
    _require(info.st_mode == stat.S_IFREG | 0o600 and info.st_nlink == 1
             and info.st_uid == os.geteuid() and 0 < info.st_size <= MAX_DB)
    return info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns


def _uri(path):
    return path.as_uri() + "?mode=ro&immutable=1"


def _tokens(sql):
    _require(sql is None or (type(sql) is str and len(sql) < 1024))
    return tuple(re.findall(r"\w+|[^\s\w]", (sql or "").lower()))


def _validate(path, previous=None, action=None):
    with path.open("rb") as stream:
        header = stream.read(20)
        _require(header[:16] == b"SQLite format 3\0" and header[18:20] == b"\x01\x01")
    with closing(sqlite3.connect(_uri(path), uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        _require(db.execute("PRAGMA user_version").fetchone() == (0,))
        expected = {("table", name, name, _tokens(sql)) for name, sql in SCHEMA.items()}
        expected.update(("index", f"sqlite_autoindex_{name}_1", name, ()) for name in SCHEMA)
        rows = db.execute("SELECT type, name, tbl_name, sql FROM sqlite_schema LIMIT 5")
        actual = [(kind, name, table, _tokens(sql))
                  for kind, name, table, sql in rows]
        _require(len(actual) == len(expected) and set(actual) == expected)
        _require(db.execute("PRAGMA integrity_check(1)").fetchone() == ("ok",))
        _require(db.execute("PRAGMA foreign_key_check").fetchone() is None)
        if action in WRITES:
            if previous:
                db.execute("ATTACH DATABASE ? AS prior", (_uri(previous),))
            # No committed operation may rewrite prior settings or observations.
            limits = {"save": (1, 0), "record": (0, 1), "demo": (1, 4)}[action]
            for table, limit in zip(("watches", "passes"), limits):
                if previous:
                    _require(db.execute(f"SELECT * FROM prior.{table} EXCEPT "
                                        f"SELECT * FROM main.{table} LIMIT 1").fetchone() is None)
                query = f"SELECT count(*) FROM main.{table}"
                if previous:
                    query = f"SELECT ({query}) - (SELECT count(*) FROM prior.{table})"
                _require(0 <= db.execute(query).fetchone()[0] <= limit)


def _copy(source, target):
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW), "rb") as src:
        data = src.read(MAX_DB + 1)
        _require(len(data) <= MAX_DB)
    with os.fdopen(os.open(target, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600), "wb") as out:
        out.write(data)


def transact(root: Path, demo: bool, action: str, invoke, *, publish_guard=None) -> str:
    """Invoke only against a private copy. Publish successful writes by rename."""
    _require(type(demo) is bool and action in WRITES | READS)
    if action in WRITES:
        _require(demo == (action == "demo"))
    folder = root / ("demo" if demo else "buyer")
    live = folder / NAME
    try:
        _directory(root)
        owner = _directory(folder)
        with _lock(folder) as fd, TemporaryDirectory(prefix=f".pending-{folder.name}-", dir=root) as temp:
            _require(owner == _directory(folder))
            stage = Path(temp) / NAME
            before = _identity(live)
            if before:
                _copy(live, stage)
                _validate(stage)
                if action in WRITES:
                    # A copied database must not have an active SQLite writer.
                    # Never attempt journal recovery or wait on an external lock.
                    with closing(sqlite3.connect(live.as_uri() + "?mode=rw", uri=True, timeout=0)) as db:
                        db.execute("PRAGMA trusted_schema=OFF")
                        db.execute("BEGIN IMMEDIATE")
                        db.rollback()
            else:
                _require(action in {"list", "save", "demo"})
            _require(before == _identity(live))
            staged = _identity(stage)
            result = invoke(stage)
            _require(type(result) is str and owner == _directory(folder)
                     and before == _identity(live))
            if action in READS:
                _require(_identity(stage) == staged)
                return result
            _require(_identity(stage) is not None)
            _validate(stage, live if before else None, action)
            with stage.open("rb") as data:
                os.fsync(data.fileno())
            _require(owner == _directory(folder) and before == _identity(live))
            def publish():
                os.replace(stage, NAME, dst_dir_fd=fd)
                os.fsync(fd)

            if publish_guard is None:
                publish()
            else:
                # The authority owns the final check AND the actual publication.
                publish_guard(stage, publish)
            return result
    except (OSError, sqlite3.Error, UnicodeError, RuntimeError) as error:
        raise ValueError("local watch storage unavailable") from error
