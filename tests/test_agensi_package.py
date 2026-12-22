"""Exercise the files that a buyer receives, one isolated script at a time."""

import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "distribution" / "agensi"
ZIP = RELEASE / "rts-signal-feeds-agensi-v1.0.0.zip"


class AgensiPackageTests(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory()
        self.addCleanup(self.workspace.cleanup)
        self.db = Path(self.workspace.name) / "buyer.sqlite3"
        self.archive = ZipFile(ZIP)
        self.addCleanup(self.archive.close)

    def run_script(self, name, *args, payload=None):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "download.py"
            script.write_bytes(self.archive.read(f"scripts/{name}.py"))
            result = subprocess.run(
                [sys.executable, "-I", "-S", "-B", str(script), "--db", str(self.db), *args],
                input=json.dumps(payload) if payload is not None else None,
                cwd=directory,
                capture_output=True,
                text=True,
                timeout=15,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_remote_execution_stays_on_hold(self):
        entry = self.archive.read("SKILL.md")
        self.assertEqual(entry, (RELEASE / "package" / "SKILL.md").read_bytes())
        guide = entry.decode("utf-8")
        self.assertIn("Remote script execution is on hold", guide)
        self.assertIn("separately approved SHA-256 digest", guide)
        self.assertIn("Stop without running code or writing data", guide)
        self.assertNotRegex(guide, r"(?i)get_skill|fetch scripts/|python3 TEMP|run the delivered text")
        fingerprint = hashlib.sha256(ZIP.read_bytes()).hexdigest()
        self.assertIn(f"Local review draft: `{fingerprint}`", (ROOT / "README.md").read_text(encoding="utf-8"))

    def test_rebuild_matches_seller_zip(self):
        output = Path(self.workspace.name) / "rebuilt.zip"
        subprocess.run([sys.executable, str(RELEASE / "build.py"), str(output)], check=True)
        self.assertEqual(output.read_bytes(), ZIP.read_bytes())

    def test_four_rechecks_match_reference_report(self):
        self.assertEqual(self.run_script("watch", "list"), "")
        for day, verdict in enumerate(("候補", "条件外", "要確認", "候補"), start=1):
            with self.subTest(day=day):
                self.run_script("watch", "demo", "--through", str(day))
                self.assertIn(f"A17 · {verdict}", self.run_script("fit"))
                if day == 3:
                    self.assertIn("取得不可", self.run_script("changes", "--next"))
        fit = self.run_script("fit", "--period", "weekly")
        changes = self.run_script("changes", "--period", "weekly")
        reference = (ROOT / "examples" / "saved-watch" / "report.md").read_text(encoding="utf-8")
        self.assertEqual((fit + changes).split(), reference.split())

    def test_buyer_can_record_the_documented_input_and_resume(self):
        reference = self.archive.read("references/input.md").decode("utf-8")
        config, reading = [json.loads(block) for block in re.findall(r"```json\n(.*?)\n```", reference, re.S)]
        self.run_script("watch", "save", "--name", "manual", payload=config)
        self.run_script("watch", "record", "--name", "manual", payload=reading)
        self.assertIn("Care home A / A17 · 候補", self.run_script("fit", "--name", "manual"))


if __name__ == "__main__":
    unittest.main()
