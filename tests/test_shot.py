"""`python -m secondbrain --shot PNG`: the panel and the pointer bubble drawn into picture
files from the sample cards. Qt runs offscreen; nothing on the real screen is touched or
captured, and no data folder outside a temp one is written."""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError as _qt_err:      # e.g. a missing system library (libEGL) on Linux
    raise unittest.SkipTest(f"Qt widgets can't be loaded here: {_qt_err}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secondbrain import app, config  # noqa: E402


@unittest.skipIf(sys.platform == "win32", "on Windows the panel makes real window calls")
class ShotTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sb_shot_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        patches = [mock.patch.object(config, "DATA", self.tmp / "data"),
                   mock.patch.object(config, "CONFIG_FILE", self.tmp / "none.toml")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_png_and_pointer_picture(self):
        out = self.tmp / "panel.png"
        self.assertEqual(app.main(["--shot", str(out)]), 0)
        self.assertGreater(out.stat().st_size, 1000)
        self.assertTrue((self.tmp / "panel-pointer.png").is_file())

    def test_name_without_ending_gets_png(self):
        self.assertEqual(app.main(["--shot", str(self.tmp / "panel")]), 0)
        self.assertTrue((self.tmp / "panel.png").is_file())
        self.assertTrue((self.tmp / "panel-pointer.png").is_file())
        self.assertFalse((self.tmp / "p-pointer.png").exists())

    def test_missing_folder_is_a_clear_refusal(self):
        self.assertEqual(app.main(["--shot", str(self.tmp / "no" / "x.png")]), 2)

    def test_other_commands_still_refuse_off_windows(self):
        self.assertEqual(app.main(["--demo"]), 2)


if __name__ == "__main__":
    unittest.main()
