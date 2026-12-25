"""Keep the old fixture inert. Test delivery only via the signed local host."""
import hashlib
import json
from pathlib import Path
import re
from zipfile import ZipFile

from distribution.agensi.build import build as rebuild_fixture
from distribution.local import bundle
from local_fixture import LocalCase

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "distribution" / "agensi"
ZIP = RELEASE / "rts-signal-feeds-agensi-v1.0.0.zip"


class AgensiPackageTests(LocalCase):
    def test_remote_execution_stays_on_hold(self):
        with ZipFile(ZIP) as archive:
            entry = archive.read("SKILL.md")
        self.assertEqual(entry, (RELEASE / "package" / "SKILL.md").read_bytes())
        guide = entry.decode("utf-8")
        self.assertIn("Remote script execution is on hold", guide)
        self.assertIn("separately approved SHA-256 digest", guide)
        self.assertIn("Stop without running code or writing data", guide)
        self.assertNotRegex(guide, r"(?i)get_skill|fetch scripts/|python3 TEMP|run the delivered text")
        fingerprint = hashlib.sha256(ZIP.read_bytes()).hexdigest()
        self.assertIn(f"Local review draft: `{fingerprint}`", (ROOT / "README.md").read_text(encoding="utf-8"))
        with self.assertRaises(ValueError):
            bundle.inspect(ZIP.read_bytes(), self.commit)

    def test_rebuild_matches_seller_zip(self):
        fixture = self.root / "rebuild.zip"
        rebuild_fixture(fixture)
        self.assertEqual(fixture.read_bytes(), ZIP.read_bytes())
        output = bundle.save(self.root)
        self.assertNotEqual(output.name, ZIP.name)
        self.assertEqual(output.read_bytes(), self.archive)
        self.assertEqual(bundle.inspect(output.read_bytes(), self.commit)[0], self.manifest)
        with self.assertRaises(FileExistsError):
            bundle.save(self.root)

    def test_four_rechecks_match_reference_report(self):
        self.assertEqual(self.call("list"), "")
        for day, verdict in enumerate(("候補", "条件外", "要確認", "候補"), start=1):
            with self.subTest(day=day):
                self.call("demo", through=day)
                self.assertIn(f"A17 · {verdict}", self.call("fit", demo=True))
                if day == 3:
                    self.assertIn("取得不可", self.call("changes", demo=True, next_only=True))
        reports = [self.call(action, demo=True, period="weekly") for action in ("fit", "changes")]
        reference = (ROOT / "examples" / "saved-watch" / "report.md").read_text(encoding="utf-8")
        self.assertEqual([line for text in reports for line in text.splitlines() if line],
                         [line for line in reference.splitlines() if line])

    def test_buyer_can_record_the_documented_input_and_resume(self):
        reference = self.files["references/input.md"].decode("utf-8")
        config, reading = [json.loads(block) for block in re.findall(r"```json\n(.*?)\n```", reference, re.S)]
        self.call("save", name="manual", payload=config)
        self.call("record", name="manual", payload=reading)
        self.assertIn("Care home A / A17 · 候補", self.call("fit", name="manual"))
