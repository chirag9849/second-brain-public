"""Design note: "give me the option to change the dimensions of my second
brain app ... resize it smaller or larger", an Ask bar always in view, nothing he says to
Jarvis shown, and the glass slightly more see-through. Qt offscreen, temp folders only:
no window is shown and nothing on the real screen is touched."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError as _qt_err:      # e.g. a missing system library (libEGL) on Linux
    raise unittest.SkipTest(f"Qt widgets can't be loaded here: {_qt_err}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from secondbrain import config  # noqa: E402
from secondbrain.panel import Bus, Panel  # noqa: E402

app = QApplication.instance() or QApplication([])


class ResizeTest(unittest.TestCase):
    def setUp(self):
        self.cfg = config.load(Path("does-not-exist.toml"))
        self.panel = Panel(self.cfg, Bus())
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / "panel_size.json"

    def tearDown(self):
        self.panel.deleteLater()
        app.processEvents()
        self.tmp.cleanup()

    def test_the_settings_size_until_he_drags_it(self):
        self.assertEqual(self.panel.panel_size(), (430, 680))
        self.panel.load_size(self.file)                         # no file yet
        self.assertEqual(self.panel.panel_size(), (430, 680))

    def test_a_dragged_size_is_saved_and_read_back(self):
        self.panel.load_size(self.file)
        self.panel.resize(520, 900)
        self.panel._resizing = True
        self.panel._save_size()
        self.assertEqual(json.loads(self.file.read_text(encoding="utf-8")),
                         {"width": 520, "height": 900})
        other = Panel(self.cfg, Bus())
        other.load_size(self.file)
        self.assertEqual(other.panel_size(), (520, 900))
        self.assertFalse(self.panel._resizing)
        other.deleteLater()

    def test_sizes_are_kept_within_limits(self):
        self.file.write_text(json.dumps({"width": 50, "height": 99999}), encoding="utf-8")
        self.panel.load_size(self.file)
        self.assertEqual(self.panel.panel_size(), (Panel.MIN_W, Panel.MAX_H))

    def test_a_broken_file_means_the_settings_size(self):
        self.file.write_text("not json", encoding="utf-8")
        self.panel.load_size(self.file)
        self.assertEqual(self.panel.panel_size(), (430, 680))

    def test_reset_goes_back_and_forgets(self):
        self.file.write_text(json.dumps({"width": 600, "height": 800}), encoding="utf-8")
        self.panel.load_size(self.file)
        self.panel.reset_size()
        self.assertEqual(self.panel.panel_size(), (430, 680))
        self.assertFalse(self.file.exists())

    def test_no_file_is_written_without_a_place_for_it(self):
        self.panel.resize(500, 700)
        self.panel._save_size()                                 # tests and demos
        self.assertEqual(self.panel.panel_size(), (500, 700))
        self.assertFalse(self.file.exists())

    def test_edges_are_found_near_the_border_only(self):
        self.panel.resize(430, 680)
        E = Qt.Edge
        self.assertEqual(self.panel.edges_at(QPoint(3, 300)), E.LeftEdge)
        self.assertEqual(self.panel.edges_at(QPoint(427, 300)), E.RightEdge)
        self.assertEqual(self.panel.edges_at(QPoint(200, 677)), E.BottomEdge)
        self.assertEqual(self.panel.edges_at(QPoint(2, 678)), E.LeftEdge | E.BottomEdge)
        self.assertEqual(self.panel.edges_at(QPoint(200, 300)), E(0))
        for edges, shape in Panel._CURSORS.items():
            self.assertIsInstance(edges, int)

    def test_place_uses_his_size(self):
        self.panel._own_size = (520, 600)
        mon = {"device": "", "handle": 0, "rect": (99999, 99999, 0, 0), "work": None}
        self.panel.place(mon)
        self.assertEqual((self.panel.width(), self.panel.height()), (520, 600))


@unittest.skipUnless(sys.platform == "win32", "calls Win32 window functions (SetWindowDisplayAffinity, SetWindowPos)")
class AskBarTest(unittest.TestCase):
    def setUp(self):
        self.cfg = config.load(Path("does-not-exist.toml"))
        self.panel = Panel(self.cfg, Bus())
        self.panel.resize(430, 680)
        self.panel.show()
        app.processEvents()

    def tearDown(self):
        self.panel.deleteLater()
        app.processEvents()

    def test_the_bar_is_in_view_and_opens_the_box_over_itself(self):
        bar = self.panel.ask_bar
        self.assertTrue(bar.isVisible())
        bar.click()
        box = self.panel._ask_box
        self.assertIsNotNone(box)
        self.assertTrue(box.isVisible())
        self.assertEqual(box.kind, "ask")
        g, b = self.panel.geometry(), bar.geometry()
        self.assertEqual(box.geometry().x(), g.left() + b.left())
        self.assertEqual(box.geometry().width(), b.width())
        box.close_box(give_back=False)

    def test_no_ask_button_left_in_the_header(self):
        self.assertFalse(hasattr(self.panel, "ask_btn"))

    def test_the_header_and_bar_still_fit_the_set_width(self):
        self.panel.layout().invalidate()
        self.assertLessEqual(self.panel.minimumSizeHint().width(), int(self.cfg.panel.width))


class GlassTest(unittest.TestCase):
    def test_slightly_more_see_through(self):
        cfg = config.load(Path("does-not-exist.toml"))
        self.assertLess(float(cfg.panel.opacity), 0.42)
        self.assertLess(float(cfg.panel.blur_tint), 0.28)
        real = config.load(config.ROOT / "config.toml")
        self.assertLess(float(real.panel.opacity), 0.42)


if __name__ == "__main__":
    unittest.main()
