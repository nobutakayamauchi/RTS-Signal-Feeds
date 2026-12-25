"""Host API. Never expose the trusted Host, ledger, keys, or execution backend to an agent."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import wraps
import json
import secrets
import sqlite3
import time

from rts_foundation import one_shot
from rts_foundation.criteria import unique_keys
from rts_foundation.skill_gate import digest, encode, identifier, HEX
from scripts.signal_report import parse_snapshot
from scripts.watch_rules import Watch
from . import bundle, isolation, storage
from .release import parse, require, verify

PROJECT = "RTS-Signal-Feeds-local"
DEMO = "demo-seto-night"


@dataclass(frozen=True)
class Request:
    job: str
    trial: str
    action: str
    name: str = ""
    demo: bool = False
    period: str = "daily"
    end: str = ""
    next_only: bool = False
    through: int = 4
    payload: bytes = b""

    def validate(self):
        require(one_shot.named(self.job) and one_shot.named(self.trial))
        require(type(self.action) is str and self.action in storage.READS | storage.WRITES)
        require(type(self.demo) is bool and type(self.next_only) is bool)
        require(type(self.name) is str and len(self.name) <= 128 and self.name.isprintable()
                and self.name.strip() == self.name)
        if self.action == "list":
            require(not self.name)
        elif self.demo:
            require(self.name == DEMO)
        else:
            require(self.name and self.name != DEMO)
        if self.action in storage.WRITES:
            require(self.demo == (self.action == "demo"))
        require(type(self.through) is int and 1 <= self.through <= 4)
        require(self.through == 4 or self.action == "demo")
        require(self.period in ("daily", "weekly") and type(self.end) is str)
        require(not self.end or date.fromisoformat(self.end).isoformat() == self.end)
        require(self.action in ("fit", "changes") or (self.period == "daily" and not self.end))
        require(not self.next_only or self.action == "changes")
        require(type(self.payload) is bytes and len(self.payload) <= 1 << 20)
        if self.action in ("save", "record"):
            try:
                data = json.loads(self.payload.decode("utf-8"), object_pairs_hook=unique_keys,
                                  parse_float=Decimal, parse_constant=_invalid)
                _printable(data)
                require(type(data) is dict and "discovery" not in data)
                if self.action == "save":
                    Watch.parse(data)
                else:
                    parse_snapshot(data)
            except (ValueError, TypeError, KeyError, ArithmeticError, RecursionError, AttributeError):
                raise ValueError("invalid watch data") from None
        else:
            require(not self.payload)

    def command(self, path):
        report = self.action in ("fit", "changes")
        args = [] if report else [self.action]
        args.extend(["--db", str(path)])
        if self.name:
            args.append("--name=" + self.name)
        if self.action == "demo":
            args.extend(["--through", str(self.through)])
        if report:
            args.extend(["--period", self.period])
            if self.end:
                args.extend(["--end", self.end])
            if self.next_only:
                args.append("--next")
        return "scripts/" + (self.action if report else "watch") + ".py", args


def _printable(value):
    # Check decoded strings too: JSON escapes may hide control characters.
    if isinstance(value, str):
        require(value.isprintable())
    elif isinstance(value, list):
        for child in value:
            _printable(child)
    elif isinstance(value, dict):
        for key, child in value.items():
            _printable(key)
            _printable(child)


def _invalid(_):
    raise ValueError("not a JSON number")


def _envelope(host, db, archive, request, uid, issued, expires):
    now = int(time.time())
    require(type(issued) is type(expires) is int and 0 < issued <= now < expires
            and expires <= issued + one_shot.MAX_TTL and identifier(uid, HEX))
    require(not db.execute("SELECT 1 FROM revoked WHERE id=?", (uid,)).fetchone())
    epoch, evidence, members = host.current(db, archive, now)
    policy = evidence["policy"]
    require(expires <= policy["expires"])
    target = host.workspace / ("demo" if request.demo else "buyer")
    identity = target.lstat()
    require(target.resolve(strict=True) == target)
    approval = dict(schema="rts-watch-operation-v1", domain=host.domain, actor=host.actor,
                    id=uid, issued=issued, expires=expires, epoch=epoch, commit=evidence["commit"],
                    version=bundle.VERSION, manifest=policy["digest"], approval=policy["approval"],
                    workspace=digest(encode([str(target), identity.st_dev, identity.st_ino])),
                    database="demo" if request.demo else "buyer", project=PROJECT,
                    operation=dict(vars(request), payload=digest(request.payload)),
                    write=request.action in storage.WRITES, cost=0, sends=[], retries=0, max_starts=1)
    return encode(approval), members


def _audited(function):
    """Keep only bounded failure categories, never requests or exception text."""
    @wraps(function)
    def checked(host, *args, **kwargs):
        try:
            return function(host, *args, **kwargs)
        except (ValueError, OSError, sqlite3.Error, TypeError, OverflowError, RecursionError):
            try:
                with host.transaction() as db:
                    db.execute("INSERT INTO refusals VALUES(?,1) ON CONFLICT(reason) "
                               "DO UPDATE SET count=count+1", (function.__name__,))
            except (ValueError, OSError, sqlite3.Error):
                # A missing or locked control store never permits a fallback.
                pass
            raise ValueError("local operation refused or incomplete") from None
    return checked


@_audited
def prepare(host, archive, request, ttl=60):
    """Return canonical bytes for a separate owner-controlled confirmation screen."""
    require(type(request) is Request and type(ttl) is int and 0 < ttl <= one_shot.MAX_TTL)
    request.validate()
    with host.transaction() as db:
        now = int(time.time())
        return _envelope(host, db, archive, request, secrets.token_hex(32), now, now + ttl)[0]


def confirmation(ticket):
    """Text for the trusted owner UI. Only pass bytes returned directly by prepare."""
    body = parse(ticket)
    operation = body["operation"]
    return {
        "edition": body["version"], "hash": body["manifest"], "actor": body["actor"],
        "job": operation["job"], "trial": operation["trial"],
        "database": body["database"], "workspace": body["workspace"],
        "action": operation["action"], "watch": operation["name"],
        "change": "書き込み" if body["write"] else "読み取り",
        "period": operation["period"], "end": operation["end"],
        "next_only": operation["next_only"], "through": operation["through"],
        "input": operation["payload"], "expires": body["expires"],
        "cost": body["cost"], "sends": body["sends"], "starts": body["max_starts"],
        "retries": body["retries"],
    }


def _require_unspent(db, uid, request):
    """Shared by the consent display, signer and atomic dispatch checks."""
    require(not db.execute(
        "SELECT 1 FROM spent WHERE id=? OR "
        "(project=? AND job=? AND (trial=? OR state!='DONE'))",
        (uid, PROJECT, request.job, request.trial)).fetchone())


@_audited
def execute(host, archive, request, ticket, signature):
    """Consume before dispatch. Never retry an ambiguous outcome."""
    require(type(request) is Request and type(ticket) is bytes and len(ticket) <= 8192)
    request.validate()
    try:
        token = parse(ticket)
        args = (archive, request, token["id"], token["issued"], token["expires"])

        def eligible(db):
            expected, _ = _envelope(host, db, *args)
            require(ticket == expected)
            verify(host.owner, signature, ticket)
            _require_unspent(db, token["id"], request)

        # Don't start a probe for an invalid request or block stop/revocation
        # while it runs. Recheck the full authorization atomically with INSERT.
        with host.transaction() as db:
            eligible(db)
        isolation.preflight(write=request.action in storage.WRITES)
        with host.transaction() as db:
            eligible(db)
            claimed = int(time.time())
            require(token["issued"] <= claimed < token["expires"])
            db.execute("INSERT INTO spent VALUES(?,?,?,?,?,?,?,'UNKNOWN',NULL)",
                       (token["id"], PROJECT, request.job, request.trial, request.action,
                        digest(ticket), claimed))
    except (KeyError, TypeError, sqlite3.Error, RecursionError, OverflowError):
        raise ValueError("cannot consume local approval") from None

    def invoke(path):
        # Revalidate after acquiring the store lock. No worker is started if a
        # stop or expiry happened during the wait. Only the matched bytes run.
        with host.transaction() as db:
            current, members = _envelope(host, db, *args)
            expected = db.execute("SELECT content FROM snapshots WHERE demo=?",
                                  (request.demo,)).fetchone()
            observed = digest(path.read_bytes()) if path.exists() else None
            require(expected == (observed,))
            require(current == ticket and db.execute(
                "SELECT state FROM spent WHERE id=? AND permit_hash=?",
                (token["id"], digest(ticket))).fetchone() == ("UNKNOWN",))
        script, argv = request.command(path)
        require(token["issued"] <= int(time.time()) < token["expires"])
        return isolation.run(members[script], argv, request.payload, path.parent,
                             request.action in storage.WRITES)

    def publish_guard(stage, publish):
        # Keep BEGIN IMMEDIATE through rename AND directory fsync. Stop, release
        # renewal and permit/release revocation use the same ledger transaction.
        # A completed stop cannot be followed by a previously pending publication.
        failure = None
        with host.transaction() as db:
            current, _ = _envelope(host, db, *args)
            require(current == ticket)
            db.execute("UPDATE snapshots SET content=? WHERE demo=?",
                       (digest(stage.read_bytes()), request.demo))
            try:
                publish()
            except OSError as error:
                # Preserve the expected snapshot on an ordinary I/O failure:
                # an ambiguous rename must require explicit reconciliation.
                failure = error
        if failure is not None:
            raise failure

    output = storage.transact(host.workspace, request.demo, request.action, invoke,
                              publish_guard=publish_guard)
    with host.transaction() as db:
        updated = db.execute("UPDATE spent SET state='DONE', trace=? WHERE id=? AND state='UNKNOWN'",
                             (token["id"], token["id"]))
        require(updated.rowcount == 1)
    return output
