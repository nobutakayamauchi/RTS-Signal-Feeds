"""G02. Simulated guide/index and separate text replies, never loaded as code.

The local candidate is a control, not an Agensi listing or a transport format.
"""
from collections import Counter
import time

from distribution.local import bundle, release, runner
from local_fixture import LocalCase


class DeliveryReviewTests(LocalCase):
    def setUp(self):
        super().setUp()
        # Synthetic responses. Preserve repeated paths and exact UTF-8 bytes.
        texts = {name: data.decode("utf-8") for name, data in self.files.items()}
        self.guide = texts.pop("SKILL.md")
        self.index = list(texts)
        self.replies = list(texts.items())

    def matches(self, guide, index, replies):
        # Use the host's independently signed inventory, never response metadata.
        with self.host.transaction() as db:
            _, _, expected = self.host.current(db, self.archive, int(time.time()))
        if guide.encode("utf-8") != expected.pop("SKILL.md"):
            return False
        return (Counter(index) == Counter(expected.keys())
                and Counter((name, text.encode("utf-8")) for name, text in replies)
                == Counter(expected.items()))

    def test_g02_complete_text_and_index_only(self):
        self.assertEqual(len(self.index), 4)
        self.assertTrue(self.matches(self.guide, self.index, self.replies[::-1]))
        self.assertFalse(self.matches(self.guide, self.index, []))
        for index in (self.index[:-1], self.index + self.index[:1], self.index + ["extra"]):
            self.assertFalse(self.matches(self.guide, index, self.replies))
        self.assertFalse(self.matches("Licence\n" + self.guide, self.index, self.replies))

    def test_g02_same_index_different_replies(self):
        for i, (name, text) in enumerate(self.replies):
            rest = self.replies[:i] + self.replies[i+1:]
            for kind, changed in (
                ("missing", []), ("duplicate", [(name, text)] * 2),
                ("truncated", [(name, text[:-1])]), ("appended", [(name, text + "\nNote")]),
                ("changed", [(name, "!" + text[1:])]),
            ):
                with self.subTest(path=name, case=kind):
                    self.assertFalse(self.matches(self.guide, self.index, rest + changed))

    def test_g02_switch_after_guide(self):
        # A later revision may change one file without changing any path.
        later = {**dict(self.replies), "scripts/fit.py": "# revised\n"}
        self.assertEqual(list(later), self.index)
        mixed = [(name, later[name] if name == "scripts/fit.py" else text)
                 for name, text in self.replies]
        self.assertFalse(self.matches(self.guide, self.index, mixed))
        self.assertTrue(self.matches(self.guide, self.index, self.replies))

    def test_g02_identical_text_cannot_prove_revision_or_owner_consent(self):
        other, files = bundle.inspect(self.archive, "2" * 40)
        self.assertEqual(files, self.files)
        self.assertNotEqual(other, self.manifest)
        with self.assertRaises(ValueError):
            release.review(other, self.policy, int(time.time()))
        ticket = runner.prepare(self.host, self.archive, self.request("list"))
        with self.assertRaises(ValueError):
            release.verify(self.host.owner, self.signature, ticket)
        with self.host.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM spent").fetchone(), (0,))
