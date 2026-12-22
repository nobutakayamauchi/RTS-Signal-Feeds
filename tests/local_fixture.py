"""Ephemeral test signers. No production keys, permissions or live buyer data."""
import json
from pathlib import Path
import secrets
import tempfile
import time
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from rts_foundation import skill_gate
from distribution.local import bundle, release, runner


def public(key):
    return key.public_key().public_bytes_raw().hex()


class LocalCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        workspace = self.root / "data"
        workspace.mkdir(mode=0o700)
        self.db = workspace / "buyer" / "watch.sqlite3"
        self.demo_db = workspace / "demo" / "watch.sqlite3"
        for path in (self.db, self.demo_db):
            path.parent.mkdir(mode=0o700)
        self.keys = [Ed25519PrivateKey.generate() for _ in range(4)]
        ledger = self.root / "control.sqlite3"
        self.host = release.Host(ledger, release.provision(ledger), workspace,
                                 *map(public, self.keys), "tester")
        self.commit = "1" * 40  # synthetic acquisition record
        self.install()

    def install(self):
        self.archive = bundle.build()
        self.manifest, self.files = bundle.inspect(self.archive, self.commit)
        now = int(time.time())
        manifest, self.policy = release.propose(
            self.archive, self.commit, inspector=self.host.inspector, approver=self.host.approver,
            issued=now, expires=now + 3600, approval=secrets.token_hex(12), revoked=[])
        self.assertEqual(manifest, self.manifest)
        decision = release.review(self.manifest, self.policy, now)
        self.receipts = [
            dict(role=role, signature=key.sign(skill_gate.message(role, decision)).hex())
            for role, key in zip(skill_gate.ROLES, self.keys)
        ]
        message = release.publishing_input(self.manifest, self.policy, self.receipts, now)
        self.signature = self.keys[2].sign(message)
        self.host.activate(self.archive, self.commit, self.policy, self.receipts, self.signature)

    def request(self, action, name="", demo=False, payload=None, **options):
        demo = demo or action == "demo"
        if demo and action != "list" and not name:
            name = runner.DEMO
        data = b"" if payload is None else json.dumps(payload).encode()
        return runner.Request(secrets.token_hex(12), "trial-1", action, name, demo,
                              payload=data, **options)

    def signed(self, request):
        ticket = runner.prepare(self.host, self.archive, request)
        return ticket, self.keys[3].sign(ticket)

    def call(self, action, **options):
        request = self.request(action, **options)
        return runner.execute(self.host, self.archive, request, *self.signed(request))
