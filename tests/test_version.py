"""The version the app reports matches the newest release in CHANGELOG.md."""
import contextlib
import io
import re
import unittest
from pathlib import Path

import secondbrain
from secondbrain import app

ROOT = Path(__file__).resolve().parent.parent


class VersionTests(unittest.TestCase):
    def test_matches_changelog(self):
        text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        newest = re.search(r"(?m)^## v(\d+\.\d+\.\d+)\b", text)
        self.assertIsNotNone(newest, "CHANGELOG.md has no '## vX.Y.Z' heading")
        self.assertEqual(secondbrain.__version__, newest.group(1))

    def test_version_flag(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as done:
            app.main(["--version"])
        self.assertEqual(done.exception.code, 0)
        self.assertEqual(out.getvalue().strip(), "Second Brain " + secondbrain.__version__)


if __name__ == "__main__":
    unittest.main()
