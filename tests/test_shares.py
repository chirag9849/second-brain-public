"""Showing the panel in screen shares without Second Brain ever
photographing its own panel. Qt offscreen; no real window is captured."""
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError as _qt_err:      # e.g. a missing system library (libEGL) on Linux
    raise unittest.SkipTest(f"Qt widgets can't be loaded here: {_qt_err}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication  # noqa: E402

from secondbrain import config  # noqa: E402
from secondbrain.panel import Bus, Panel  # noqa: E402
from secondbrain.watcher import overlaps  # noqa: E402

app = QApplication.instance() or QApplication([])


class OverlapTest(unittest.TestCase):
    def test_overlaps(self):
        win = (0, 0, 1920, 1080)
        self.assertTrue(overlaps(win, (1466, 24, 1896, 704)))          # panel on that screen
        self.assertFalse(overlaps(win, (3386, 30, 3816, 710)))         # panel on screen 1
        self.assertFalse(overlaps(win, (1920, 0, 2350, 680)))          # touching edges only
        self.assertFalse(overlaps(win, (-1920, 0, 0, 1080)))
        self.assertTrue(overlaps((100, 100, 200, 200), (150, 150, 160, 160)))   # inside


class SwitchTest(unittest.TestCase):
    def setUp(self):
        self.cfg = config.load(Path("does-not-exist.toml"))
        self.panel = Panel(self.cfg, Bus())

    def tearDown(self):
        self.panel.deleteLater()
        app.processEvents()

    def test_on_by_default(self):
        self.assertTrue(self.cfg.panel.in_screen_shares)
        self.assertTrue(self.panel.in_shares)

    def test_switch_reaches_the_search_box(self):
        from secondbrain.search import SearchBox
        self.panel._search_box = SearchBox(self.panel.font())
        self.panel.set_in_shares(False)
        self.assertFalse(self.panel.in_shares)
        self.assertFalse(self.panel._search_box.in_shares)
        self.panel.set_in_shares(True)
        self.assertTrue(self.panel._search_box.in_shares)

    def test_no_window_yet_means_nothing_to_avoid(self):
        self.assertEqual(self.panel.own_rects(), [])


if __name__ == "__main__":
    unittest.main()
