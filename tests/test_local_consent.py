"""Trusted callback contract, using temporary signers and fictitious inputs."""
from dataclasses import replace
from datetime import datetime
import json
from unittest.mock import Mock, patch

from rts_foundation import one_shot
from rts_foundation.skill_gate import digest
from distribution.local import consent, isolation, runner
from local_fixture import LocalCase


class ConsentTests(LocalCase):
    def setUp(self):
        super().setUp()
        self.sign = Mock(wraps=self.keys[3].sign)
        self.req = self.request("demo", through=1)

    def perform(self, confirm):
        return consent.perform(self.host, self.archive, self.req, confirm=confirm, sign=self.sign)

    def state(self):
        row = one_shot.observation(self.host.ledger, self.host.domain, runner.PROJECT,
                                   self.req.job, self.req.trial)
        return row and row["state"]

    def test_full_input_matches_the_ticket_and_only_one_run(self):
        config = json.loads(self.files["references/input.md"].split(b"```json")[1].split(b"```")[0])
        config["topic"] = "A17 <example> 変更"
        self.req = self.request("save", name="夜勤", payload=config)
        views = []

        def confirm(view):
            self.sign.assert_not_called()
            with self.assertRaises(TypeError):
                view["action"] = "list"
            self.assertEqual(view["sends"], ())
            views.append(view)
            return view["ticket_sha256"]

        self.assertIn("Saved watch", self.perform(confirm))
        self.sign.assert_called_once()
        ticket, = self.sign.call_args.args
        view, = views
        self.assertEqual(view["ticket_sha256"], digest(ticket))
        self.assertEqual(view["commit"], self.commit)
        self.assertEqual(view["approval"], self.policy["approval"])
        self.assertEqual(view["payload"].encode(), self.req.payload)
        self.assertEqual(view["input"], digest(self.req.payload))
        self.assertEqual(view["database_label"], "購入者用")
        self.assertEqual(view["action_label"], "条件を保存")
        self.assertEqual(datetime.fromisoformat(view["expires_jst"]).timestamp(), view["expires"])
        for k, value in runner.confirmation(ticket).items():
            self.assertEqual(view[k], tuple(value) if k == "sends" else value)
        self.assertEqual(self.state(), "DONE")
        with self.assertRaises(ValueError):
            self.perform(confirm)
        self.sign.assert_called_once()
        self.assertEqual(len(views), 1)

    def test_only_current_confirmation_can_call_the_signer(self):
        with patch.object(isolation, "preflight") as probe:
            for value in (False, None, True, 1, "yes", {"approved": True}):
                self.assertIsNone(self.perform(lambda view: value))
            self.sign.assert_not_called()
            probe.assert_not_called()
        self.assertIsNone(self.state())
        self.assertFalse(self.demo_db.exists())

    def test_expired_while_waiting(self):
        def confirm(view):
            self.enterContext(patch("time.time", return_value=view["expires"]))
            return view["ticket_sha256"]

        with self.assertRaises(ValueError):
            self.perform(confirm)
        self.sign.assert_not_called()
        self.assertIsNone(self.state())

    def test_stop_while_waiting(self):
        def confirm(view):
            self.host.stop()
            return view["ticket_sha256"]

        with self.assertRaises(ValueError):
            self.perform(confirm)
        self.sign.assert_not_called()
        self.assertIsNone(self.state())

    def test_payload_changed_after_display(self):
        def confirm(view):
            # Simulate a broken adapter mutating a normally frozen request.
            object.__setattr__(self.req, "payload", b"changed")
            return view["ticket_sha256"]

        with self.assertRaises(ValueError):
            self.perform(confirm)
        self.sign.assert_not_called()
        self.assertIsNone(self.state())

    def test_stopped_while_signing_and_mismatched_signature(self):
        self.sign.side_effect = lambda ticket: self.keys[3].sign(ticket + b" ")
        with self.assertRaises(ValueError):
            self.perform(lambda view: view["ticket_sha256"])
        self.assertIsNone(self.state())

        def stop(ticket):
            self.host.stop()
            return self.keys[3].sign(ticket)

        self.sign.side_effect = stop
        with self.assertRaises(ValueError):
            self.perform(lambda view: view["ticket_sha256"])
        self.assertIsNone(self.state())
        self.assertFalse(self.demo_db.exists())

    def test_signer_interruption_and_unknown_outcome_never_retry(self):
        self.sign.side_effect = InterruptedError
        with self.assertRaises(InterruptedError):
            self.perform(lambda view: view["ticket_sha256"])
        self.sign.assert_called_once()
        self.assertIsNone(self.state())
        self.sign.reset_mock(side_effect=True)
        with patch.object(isolation, "run", side_effect=InterruptedError) as dispatch:
            with self.assertRaises(ValueError):
                self.perform(lambda view: view["ticket_sha256"])
            self.assertEqual(self.state(), "UNKNOWN")
            with self.assertRaises(ValueError):
                self.perform(lambda view: view["ticket_sha256"])
            dispatch.assert_called_once()
        self.sign.assert_called_once()
        self.assertFalse(self.demo_db.exists())

    def test_stale_confirmation_does_not_sign_a_fresh_request(self):
        earlier = []
        self.assertIsNone(self.perform(lambda view: earlier.append(view["ticket_sha256"])))
        self.assertIsNone(self.perform(lambda view: earlier[0]))
        self.sign.assert_not_called()
        self.assertIsNone(self.state())

    def test_other_caller_finished_while_displayed(self):
        def confirm(view):
            runner.execute(self.host, self.archive, self.req, *self.signed(self.req))
            return view["ticket_sha256"]

        with self.assertRaises(ValueError):
            self.perform(confirm)
        self.sign.assert_not_called()
        self.assertEqual(self.state(), "DONE")

    def test_unknown_job_blocks_new_trial_before_consent(self):
        with patch.object(isolation, "run", side_effect=InterruptedError), self.assertRaises(ValueError):
            runner.execute(self.host, self.archive, self.req, *self.signed(self.req))
        self.req = replace(self.req, trial="trial-2")
        confirm = Mock()
        with self.assertRaises(ValueError):
            self.perform(confirm)
        confirm.assert_not_called()
        self.sign.assert_not_called()

    def test_inert_mobile_page_displays_exact_untrusted_text(self):
        from html import escape
        from distribution.local.confirmation_page import render
        config = json.loads(self.files["references/input.md"].split(b"```json")[1].split(b"```")[0])
        config["topic"] = "</pre><img src=sample> & 確認"
        self.req = self.request("save", name="<button>OK</button>", payload=config)
        pages = []

        def display(view):
            pages.append(render(view))
            return None

        self.assertIsNone(self.perform(display))
        page, = pages
        self.assertIn(escape(self.req.payload.decode()), page)
        self.assertIn(escape(self.req.name), page)
        self.assertIn("default-src 'none'", page)
        self.assertNotRegex(page, r"(?i)<(img|script|button|form|a |input|iframe|svg)")
        self.sign.assert_not_called()
        self.assertFalse(self.db.exists())
