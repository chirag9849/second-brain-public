"""Tests for tools/fetch_models.py with a fake downloader. No network."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_models as fm  # noqa: E402


def make_model(models_dir: Path):
    snap = models_dir / "models--Qdrant--bge-small-en-v1.5-onnx-Q" / "snapshots" / "abc"
    snap.mkdir(parents=True)
    (snap / fm.CHECK_FILE).write_bytes(b"x")


class FetchModelsTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.dir = Path(self._t.name) / "models"
        self.lines, self.calls = [], []

    def tearDown(self):
        self._t.cleanup()

    def fake(self, models_dir):
        self.calls.append(models_dir)
        make_model(Path(models_dir))

    def go(self, argv=()):
        return fm.run(list(argv), models_dir=self.dir, downloader=self.fake, out=self.lines.append)

    def test_downloads_when_missing_and_shows_size_first(self):
        self.assertEqual(self.go(), 0)
        self.assertEqual(len(self.calls), 1)
        self.assertIn("67 MB", self.lines[0])
        self.assertTrue(fm.model_present(self.dir))

    def test_skips_when_model_exists(self):
        make_model(self.dir)
        self.assertEqual(self.go(), 0)
        self.assertEqual(self.calls, [])

    def test_list_never_downloads(self):
        self.assertEqual(self.go(["--list"]), 0)
        self.assertEqual(self.calls, [])

    def test_says_it_never_touches_your_files(self):
        self.go(["--list"])
        self.assertTrue(any("never reads or sends your notes" in x for x in self.lines))

    def test_failed_download_reports_and_returns_1(self):
        def boom(_):
            raise OSError("offline")
        r = fm.run([], models_dir=self.dir, downloader=boom, out=self.lines.append)
        self.assertEqual(r, 1)


if __name__ == "__main__":
    unittest.main()
