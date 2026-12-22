"""Operator-owned release controls. No key generation or automatic approvals."""
from dataclasses import dataclass
import json
from pathlib import Path
import re
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from rts_foundation import one_shot, skill_gate
from rts_foundation.criteria import unique_keys
from rts_foundation.skill_gate import digest, encode, identifier, HEX

from . import bundle, storage


def require(condition):
    if not condition:
        raise ValueError("local authorization refused")


def parse(data):
    return json.loads(data.decode("ascii"), object_pairs_hook=unique_keys)


def version(value):
    require(isinstance(value, str) and re.fullmatch(
        r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}", value))
    return tuple(map(int, value.split(".")))


def verify(key, signature, signed):
    require(identifier(key, HEX) and type(signature) is bytes and len(signature) == 64)
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(key)).verify(signature, signed)
    except InvalidSignature:
        raise ValueError("signature refused") from None


def target(commit):
    return dict(source=bundle.SOURCE, path="distribution/local", commit=commit,
                scope="rts-local-executable-v1")


def propose(archive, commit, *, inspector, approver, issued, expires, approval, revoked):
    """Return the manifest and proposed short-lived policy for independent review.

    Key identities, time and acquisition context must be provided by the operator.
    Each reviewer must reconstruct this proposal using their own trusted copy.
    """
    manifest, _ = bundle.inspect(archive, commit)
    policy = dict(version=bundle.VERSION, target=target(commit), digest=digest(manifest),
                  keys=dict(inspector=inspector, approver=approver), issued=issued,
                  expires=expires, approval=approval, revoked=revoked)
    review(manifest, policy, issued)
    return manifest, policy


def review(manifest, policy, now):
    """Same two independent roles as ai-foundation. A different signature domain.

    This is a dedicated decision for one fixed executable inventory. It does not
    change skill_gate.package or accept a document-only approval.
    """
    record = parse(manifest)
    require(record["schema"] == bundle.EDITION and policy["version"] == record["version"])
    try:
        decision = skill_gate.statement(target(record["commit"]), policy, digest(manifest), now)
    except skill_gate.Block:
        raise ValueError("release policy refused") from None
    return dict(decision, schema="rts-executable-review-v1")


def publishing_input(manifest, policy, receipts, now):
    decision = review(manifest, policy, now)
    try:
        skill_gate.verify(policy, decision, receipts)
    except skill_gate.Block:
        raise ValueError("review refused") from None
    return encode(dict(schema="rts-publisher-v1", manifest=parse(manifest),
                       decision=decision, receipts=receipts))


def provision(ledger):
    """Operator only. Use a dedicated one_shot ledger, never a measurement ledger."""
    domain = one_shot.initialize(ledger)
    with one_shot.transaction(ledger, domain) as db:
        db.execute("""CREATE TABLE release(
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), epoch INTEGER,
            active INTEGER, evidence BLOB)""")
        db.execute("INSERT INTO release VALUES(1,0,0,NULL)")
        db.execute("CREATE TABLE snapshots(demo INTEGER PRIMARY KEY, content TEXT)")
        db.executemany("INSERT INTO snapshots VALUES(?,NULL)", [(0,), (1,)])
        db.execute("CREATE TABLE refusals(reason TEXT PRIMARY KEY, count INTEGER)")
    return domain


@dataclass(frozen=True)
class Host:
    """Trusted deployment configuration. Never construct from a product or request."""
    ledger: Path
    domain: str
    workspace: Path
    inspector: str
    approver: str
    publisher: str
    owner: str
    actor: str
    minimum: str = "1.2.0"

    def __post_init__(self):
        keys = (self.inspector, self.approver, self.publisher, self.owner)
        require(len(set(keys)) == 4 and all(identifier(k, HEX) for k in keys))
        require(one_shot.named(self.actor) and identifier(self.domain, HEX))
        require(self.workspace.resolve(strict=True) == self.workspace
                and self.ledger.resolve(strict=True) == self.ledger
                and not self.ledger.is_relative_to(self.workspace))
        require(version(self.minimum) >= (1, 2, 0))

    def transaction(self):
        return one_shot.transaction(self.ledger, self.domain)

    def _checked(self, db, archive, evidence, now):
        manifest, members = bundle.inspect(archive, evidence["commit"])
        policy = evidence["policy"]
        require(policy["keys"] == {"inspector": self.inspector, "approver": self.approver})
        require(version(policy["version"]) >= version(self.minimum))
        message = publishing_input(manifest, policy, evidence["receipts"], now)
        verify(self.publisher, bytes.fromhex(evidence["signature"]), message)
        # Includes the archive hash, not just the separately signed manifest digest.
        for value in (self.publisher, self.owner, self.inspector, self.approver,
                      digest(archive), digest(manifest), evidence["commit"], policy["approval"],
                      policy["version"]):
            require(value not in policy["revoked"])
            require(not db.execute("SELECT 1 FROM revoked WHERE id=?",
                                   (release_id(value),)).fetchone())
        return members

    def activate(self, archive, commit, policy, receipts, signature):
        """Operator installs externally verified evidence, never an inline trust root."""
        raw = encode(dict(commit=commit, policy=policy, receipts=receipts, signature=signature.hex()))
        require(len(raw) <= 65536)
        new = parse(raw)
        with self.transaction() as db:
            self._checked(db, archive, new, int(time.time()))
            active, prior = db.execute("SELECT active,evidence FROM release").fetchone()
            if prior is not None:
                last = parse(prior)["policy"]
                candidate = new["policy"]
                # Same-version renewal requires the same approved artifact, later
                # issuance and an active predecessor. A stop requires a new version.
                require(version(candidate["version"]) > version(last["version"]) or
                        (active and candidate["version"] == last["version"]
                         and candidate["digest"] == last["digest"]
                         and candidate["issued"] > last["issued"]))
            db.execute("UPDATE release SET epoch=epoch+1,active=1,evidence=?", (raw,))

    def adopt_restore(self, demo, *, expected):
        """Operator only, after an offline restore with all callers stopped.

        A restore changes the authority epoch even for byte-identical content.
        No caller-provided path or automatic trust on first access.
        """
        def pin(stage):
            # A reconciled empty store (e.g. first save interrupted) is explicit.
            observed = digest(stage.read_bytes()) if stage.is_file() else None
            require(observed == expected)
            with self.transaction() as db:
                db.execute("UPDATE release SET epoch=epoch+1")
                db.execute("UPDATE snapshots SET content=? WHERE demo=?",
                           (observed, demo))
            return "adopted"

        return storage.transact(self.workspace, demo, "list", pin)

    def stop(self):
        with self.transaction() as db:
            db.execute("UPDATE release SET active=0,epoch=epoch+1")

    def revoke_release(self, value):
        one_shot.revoke(self.ledger, self.domain, release_id(value))

    def current(self, db, archive, now):
        epoch, active, raw = db.execute("SELECT epoch,active,evidence FROM release").fetchone()
        require(active == 1 and raw is not None)
        evidence = parse(raw)
        files = self._checked(db, archive, evidence, now)
        return epoch, evidence, files


def release_id(value):
    return digest(encode(["rts-release-revocation", value]))
