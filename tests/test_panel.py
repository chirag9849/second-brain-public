"""The panel's cards: folding, keeping, the X, Clear and Bring back. Qt runs offscreen:
no window is shown and nothing on the real screen is touched."""
import os
import sys
import time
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
from secondbrain.panel import Bus, Panel, age  # noqa: E402

app = QApplication.instance() or QApplication([])


def card(i, **over):
    data = {"id": f"c{i}", "kind": "fix", "feedback": True, "ts": time.time(),
            "headline": f"Card {i}", "points": [f"**Point** {i}"]}
    data.update(over)
    return data


class PanelCardsTest(unittest.TestCase):
    def setUp(self):
        self.cfg = config.load(Path("does-not-exist.toml"))       # the defaults only
        self.panel = Panel(self.cfg, Bus())
        self.removed = []
        self.restored = []
        self.panel.removed.connect(lambda cards, how: self.removed.append(([c["id"] for c in cards], how)))
        self.panel.restored.connect(lambda cards: self.restored.append([c["id"] for c in cards]))

    def tearDown(self):
        self.panel.deleteLater()
        app.processEvents()

    def add(self, n, **over):
        for _ in range(n):
            self.made = getattr(self, "made", 0) + 1
            self.panel.add_card(card(self.made, **over))
        return self.panel._order

    def test_new_card_is_open_and_older_ones_fold(self):
        cards = self.add(3)
        self.assertEqual([c.folded for c in cards], [True, True, False])
        self.assertTrue(cards[0].body.isHidden())
        self.assertFalse(cards[0].mini.isHidden())          # the headline stays readable
        self.assertEqual(cards[0].mini.text(), "Card 1")
        self.assertFalse(cards[2].body.isHidden())

    def test_folding_can_be_switched_off(self):
        self.cfg["panel"]["fold_older"] = False
        cards = self.add(3)
        self.assertEqual([c.folded for c in cards], [False, False, False])

    def test_a_kept_card_stays_open_and_survives_clear(self):
        cards = self.add(1)
        cards[0].toggle_keep()
        self.add(2)
        self.assertFalse(cards[0].folded)
        self.panel.clear_cards()
        self.assertEqual(self.panel.live_cards(), [cards[0].data])
        self.assertEqual(self.removed, [(["c2", "c3"], "cleared")])

    def test_the_x_removes_one_card_and_bring_back_restores_it(self):
        cards = self.add(3)
        cards[1].remove.emit(cards[1])
        self.assertFalse(self.panel.has_card("c2"))
        self.assertTrue(self.panel.has_card("c1"))
        self.assertTrue(cards[1].isHidden())
        self.assertFalse(self.panel.undo_bar.isHidden())
        self.assertEqual(self.panel.undo_text.text(), "Removed 1 card")
        self.assertEqual(self.removed, [(["c2"], "removed")])
        self.panel.bring_back()
        self.assertTrue(self.panel.has_card("c2"))
        self.assertFalse(cards[1].isHidden())
        self.assertTrue(self.panel.undo_bar.isHidden())
        self.assertEqual(self.restored, [["c2"]])
        self.assertEqual([c["id"] for c in self.panel.live_cards()], ["c1", "c2", "c3"])

    def test_removed_cards_are_forgotten_after_the_undo_time(self):
        self.add(3)
        self.panel.clear_cards()
        self.assertFalse(self.panel.empty.isHidden())       # "Nothing new" shows
        self.assertEqual(self.panel.undo_text.text(), "Cleared 3 cards")
        self.panel._forget_removed()                        # what the timer does
        self.assertEqual(self.panel._order, [])
        self.assertEqual(self.panel._cards, {})
        self.assertTrue(self.panel.undo_bar.isHidden())
        self.panel.bring_back()                             # nothing left to bring back
        self.assertEqual(self.restored, [])

    def test_removing_twice_adds_up_and_clear_skips_what_is_already_gone(self):
        cards = self.add(3)
        cards[0].remove.emit(cards[0])
        cards[0].remove.emit(cards[0])                     # a double click: once only
        self.panel.clear_cards()
        self.assertEqual(self.removed, [(["c1"], "removed"), (["c2", "c3"], "cleared")])
        self.assertEqual(self.panel.undo_text.text(), "Cleared 3 cards")

    def test_empty_message_only_when_no_cards(self):
        self.assertFalse(self.panel.empty.isHidden())
        self.add(1)
        self.assertTrue(self.panel.empty.isHidden())

    def test_a_result_opens_a_folded_card_and_marks_it_done(self):
        action = {"kind": "excel_set", "label": "Set C4", "workbook": "x", "sheet": "S",
                  "cell": "C4", "value": "4%"}
        cards = self.add(1, action=action)
        self.add(1)
        self.assertTrue(cards[0].folded)
        self.panel.set_card_result("c1", True, "C4 is now 4%.", True)
        self.assertFalse(cards[0].folded)
        self.assertFalse(cards[0].done.isHidden())
        self.assertEqual(cards[0].done.text(), "DONE")
        self.panel.set_card_result("c1", True, "C4 is back to 6.5%.", False)    # undone
        self.assertTrue(cards[0].done.isHidden())

    def test_copy_shows_copied(self):
        cards = self.add(1, action={"kind": "copy", "label": "Copy", "text": "t"})
        self.panel.set_card_result("c1", True, "Copied.", False)
        self.assertEqual(cards[0].done.text(), "COPIED")
        self.assertFalse(cards[0].done.isHidden())

    def test_oldest_unkept_cards_go_past_the_limit(self):
        self.panel.MAX_CARDS = 5
        cards = self.add(1)
        cards[0].toggle_keep()
        self.add(6)
        ids = [c["id"] for c in self.panel.live_cards()]
        self.assertEqual(len(ids), 5)
        self.assertIn("c1", ids)                           # kept
        self.assertNotIn("c2", ids)
        self.assertEqual(ids[-1], "c7")

    def test_fold_by_hand_and_back(self):
        cards = self.add(1)
        cards[0].set_folded(True, by_hand=True)
        self.assertTrue(cards[0].folded)
        cards[0].set_folded(False, by_hand=True)
        self.assertFalse(cards[0].folded)
        self.assertTrue(cards[0].fold_btn.on is False)

    def test_the_header_never_makes_the_panel_wider_than_set(self):
        # 15:42: with the Search button the top row pushed the panel to 479 pixels.
        # 2026-11-20: Qt keeps the first measure until the layout is redone, so this test
        # had measured an empty header; the spend line really made it 437. Measured fresh
        # after each change now.
        width = int(self.cfg.panel.width)
        for spend in ("Rs 187.45 of Rs 200 today " + chr(0xB7) + " 999 calls",
                      "Rs 1,234.56 today (no cap) " + chr(0xB7) + " 1234 calls"):
            for status in ("Starting", "Watching Excel" + " and more" * 20):
                self.panel.set_spend(spend)
                self.panel.set_status("watching", status)
                self.panel.set_paused(True)             # "Resume" is the longer word
                self.add(1)
                self.panel.layout().invalidate()
                self.assertLessEqual(self.panel.minimumSizeHint().width(), width,
                                     (spend, status[:20]))

    def test_age_reads_at_a_glance(self):
        now = 1_000_000.0
        self.assertEqual(age(now - 10, now), "just now")
        self.assertEqual(age(now - 50, now), "1 min ago")
        self.assertEqual(age(now - 600, now), "10 min ago")
        self.assertEqual(age(now - 7200, now), time.strftime("%H:%M", time.localtime(now - 7200)))


if __name__ == "__main__":
    unittest.main()
