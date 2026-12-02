"""The "today" line in the panel's header (parked idea, built 2026-11-20 after "Run
whatever is pending here in my second brain"). Counts from journal lines in memory; the
panel runs offscreen: no window is shown and nothing on the real screen is touched."""
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError as _qt_err:      # e.g. a missing system library (libEGL) on Linux
    raise unittest.SkipTest(f"Qt widgets can't be loaded here: {_qt_err}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication  # noqa: E402

from secondbrain import config, journal  # noqa: E402
from secondbrain.journal import Journal, TodayCounts  # noqa: E402
from secondbrain.panel import Bus, Panel  # noqa: E402

app = QApplication.instance() or QApplication([])
DOT = " " + chr(0xB7) + " "


def at(text: str) -> float:
    return datetime.strptime(text, "%Y-%m-%d %H:%M").timestamp()


class TodayCountsTest(unittest.TestCase):
    def setUp(self):
        self.now = [at("2026-11-20 17:30")]
        self.t = TodayCounts(4, clock=lambda: self.now[0])
        self.t.load([])

    def line(self, line_type, /, when="2026-11-20 12:00", **fields):
        return dict(fields, type=line_type, ts=at(when))

    def test_nothing_yet(self):
        self.assertEqual(self.t.plain(), "Today: nothing yet")
        self.assertEqual(self.t.parts(), [])

    def test_each_kind_is_counted(self):
        lines = [self.line("saved", title="A"), self.line("saved", title="B", reread=True),
                 self.line("card", kind="fix"), self.line("card", kind="fix"),
                 self.line("card", kind="check"), self.line("card", kind="link"),
                 self.line("card", kind="saved"), self.line("card", kind="heard"),
                 self.line("action", verdict="implemented"),
                 self.line("action", verdict="copied"),
                 self.line("action", verdict="undone"),
                 self.line("action", verdict="useful"),
                 self.line("look", app="Excel")]
        self.t.load(lines)
        self.assertEqual(self.t.plain(), "Today: 1 saved" + DOT + "2 fixes" + DOT
                         + "2 ideas" + DOT + "1 done")
        self.assertEqual([k for _, _, k in self.t.parts()], ["saved", "fix", "improve",
                                                              "faster"])

    def test_one_of_each_is_singular_and_failed_actions_do_not_count(self):
        for ln in (self.line("card", kind="fix"), self.line("card", kind="improve"),
                   self.line("action", verdict="implemented (failed)")):
            self.t.add(ln)
        self.assertEqual(self.t.plain(), "Today: 1 fix" + DOT + "1 idea")

    def test_undo_never_goes_below_zero(self):
        self.t.add(self.line("action", verdict="undone"))
        self.assertEqual(self.t.plain(), "Today: nothing yet")

    def test_the_day_starts_at_four_in_the_morning(self):
        self.t.load([self.line("card", kind="fix", when="2026-11-20 03:30"),   # last night
                     self.line("card", kind="fix", when="2026-11-20 04:10")])
        self.assertEqual(self.t.plain(), "Today: 1 fix")
        self.now[0] = at("2026-11-21 02:00")             # still the same day after midnight
        self.assertEqual(self.t.plain(), "Today: 1 fix")
        self.now[0] = at("2026-11-21 04:01")             # a new day starts at zero
        self.assertEqual(self.t.plain(), "Today: nothing yet")

    def test_add_says_whether_anything_changed(self):
        self.assertTrue(self.t.add(self.line("card", kind="fix")))
        self.assertFalse(self.t.add(self.line("look", app="Excel")))
        self.assertFalse(self.t.add({"type": "card", "kind": "fix", "ts": "not a time"}))

    def test_from_a_real_journal_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            j = Journal(Path(tmp) / "journal.jsonl", clock=lambda: self.now[0])
            for ln in ({"kind": "fix"}, {"kind": "check"}):
                self.t.add(j.add("card", **ln))
            self.t.add(j.add("saved", title="X", topic="Unsorted", reread=False))
            fresh = TodayCounts(4, clock=lambda: self.now[0])
            fresh.load(j.read(at("2026-11-20 04:00")))
            self.assertEqual(fresh.plain(), self.t.plain())
            self.assertEqual(fresh.plain(), "Today: 1 saved" + DOT + "1 fix" + DOT + "1 idea")


class PanelTodayTest(unittest.TestCase):
    def setUp(self):
        self.cfg = config.load(Path("does-not-exist.toml"))
        self.panel = Panel(self.cfg, Bus())

    def tearDown(self):
        self.panel.deleteLater()
        app.processEvents()

    def test_hidden_until_counted_then_coloured(self):
        self.assertTrue(self.panel.today.isHidden())
        self.panel.set_today([(4, "saved", "saved"), (2, "fixes", "fix")])
        self.assertFalse(self.panel.today.isHidden())
        text = self.panel.today.text()
        self.assertIn("#8b7bff", text)                   # SAVED's colour
        self.assertIn("#ff6b6b", text)                   # FIX's colour
        self.assertIn("4</span> saved", text)
        self.panel.set_today([])
        self.assertEqual(self.panel.today.text(), "Today: nothing yet")

    def test_words_are_escaped(self):
        self.panel.set_today([(1, "<b>x</b>", "fix")])
        self.assertIn("&lt;b&gt;", self.panel.today.text())

    def test_hidden_while_presenting(self):
        self.panel.set_today([(1, "fix", "fix")])
        self.panel.set_presenter(True)
        self.assertTrue(self.panel.today.isHidden())
        self.panel.set_today([(2, "fixes", "fix")])
        self.assertTrue(self.panel.today.isHidden())
        self.panel.set_presenter(False)
        self.assertFalse(self.panel.today.isHidden())

    def test_a_long_line_never_makes_the_panel_wider(self):
        self.panel.set_today([(1234, "saved", "saved"), (5678, "fixes", "fix"),
                              (9012, "ideas", "improve"), (3456, "done", "faster")] * 3)
        self.panel.set_spend("Rs 187.45 of Rs 200 today " + chr(0xB7) + " 999 calls")
        self.panel.layout().invalidate()
        self.assertLessEqual(self.panel.minimumSizeHint().width(), int(self.cfg.panel.width))

    def test_the_bus_reaches_it(self):
        bus = Bus()
        panel = Panel(self.cfg, bus)
        bus.today.emit([(3, "ideas", "improve")])
        app.processEvents()
        self.assertIn("3</span> ideas", panel.today.text())
        panel.deleteLater()


if __name__ == "__main__":
    unittest.main()
