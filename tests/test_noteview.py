"""A saved note opens inside the panel ("Why does the open note thing
in the Second Brain not open right there?"). Qt runs offscreen: nothing is shown."""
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

from PySide6.QtWidgets import QApplication  # noqa: E402

from secondbrain import config, noteview  # noqa: E402
from secondbrain.panel import Bus, Panel  # noqa: E402

app = QApplication.instance() or QApplication([])

NOTE = """---
id: abc123
kind: article
title: "Terminal value"
url: https://example.com/tv
---

# Terminal value

## Summary

Growth **above GDP** is a red flag.

## Key points

- Cap it at 4%
- <img src="x.png"> <a href="http://evil.test">click</a>

## Text

The first paragraph
runs over two lines.
"""


class RenderTest(unittest.TestCase):
    def test_front_matter_is_not_shown(self):
        out = noteview.render(NOTE)
        self.assertNotIn("abc123", out)
        self.assertNotIn("kind:", out)

    def test_headings_bullets_and_bold_are_formatted_not_raw(self):
        out = noteview.render(NOTE)
        for words in ("Terminal value", "Summary", "Cap it at 4%", "above GDP"):
            self.assertIn(words, out)
        self.assertNotIn("##", out)
        self.assertNotIn("**", out)
        self.assertIn(chr(0x2022), out)

    def test_nothing_in_a_note_becomes_a_tag(self):
        out = noteview.render(NOTE)
        self.assertNotIn("<img", out)
        self.assertNotIn("<a ", out)
        self.assertIn("&lt;img", out)

    def test_lines_of_one_paragraph_are_joined(self):
        self.assertIn("The first paragraph runs over two lines.", noteview.render(NOTE))

    def test_a_file_without_front_matter_still_shows(self):
        self.assertIn("just text", noteview.render("just text"))


class PanelNoteTest(unittest.TestCase):
    def setUp(self):
        self.cfg = config.load(Path("does-not-exist.toml"))
        self.panel = Panel(self.cfg, Bus())
        self.tmp = tempfile.TemporaryDirectory()
        self.note = Path(self.tmp.name) / "a.md"
        self.note.write_text(NOTE, encoding="utf-8")

    def tearDown(self):
        self.panel.deleteLater()
        app.processEvents()
        self.tmp.cleanup()

    def open_and_showing(self):
        return not self.panel.note_view.isHidden(), not self.panel.scroll.isHidden()

    def test_the_note_takes_the_cards_place_and_back_returns_them(self):
        ok, _ = self.panel.show_note(str(self.note))
        self.assertTrue(ok)
        self.assertEqual(self.open_and_showing(), (True, False))
        self.assertIn("Cap it at 4%", self.panel.note_view.text.toPlainText())
        self.panel.note_view.back.click()
        self.assertEqual(self.open_and_showing(), (False, True))

    def test_a_missing_note_or_another_kind_of_file_is_refused(self):
        other = Path(self.tmp.name) / "a.txt"
        other.write_text("x", encoding="utf-8")
        for path in ("", str(other), str(self.note) + ".gone.md"):
            ok, message = self.panel.show_note(path)
            self.assertFalse(ok, path)
            self.assertTrue(message)
        self.assertEqual(self.open_and_showing(), (False, True))

    def test_a_new_card_is_announced_while_a_note_is_open(self):
        self.panel.show_note(str(self.note))
        self.panel.add_card({"id": "c1", "kind": "fix", "headline": "H", "points": []})
        self.assertIn("1 new", self.panel.note_view.back.text())
        self.panel.note_view.back.click()
        self.panel.show_note(str(self.note))
        self.assertNotIn("new", self.panel.note_view.back.text())

    def test_presenter_mode_closes_the_note_and_refuses_to_open_it(self):
        self.panel.show_note(str(self.note))
        self.panel.set_presenter(True)
        self.assertEqual(self.open_and_showing(), (False, True))
        ok, message = self.panel.show_note(str(self.note))
        self.assertFalse(ok)
        self.assertIn("present", message)

    def test_a_long_note_does_not_widen_the_panel(self):
        self.note.write_text("x" * 4000, encoding="utf-8")
        self.panel.show_note(str(self.note))
        self.panel.layout().invalidate()
        self.assertLessEqual(self.panel.minimumSizeHint().width(), int(self.cfg.panel.width))

    def test_a_remember_card_opens_its_note_inside_the_panel(self):
        # Spaced recall (rule 41 path): the REMEMBER card's Open asks for the note by its
        # path, and the panel shows it in place of the cards.
        from datetime import date
        from secondbrain import recall
        it = recall.Item(id="n1", title="Bond yields", key_points=["Yields fell"],
                         first_read=date(2026, 3, 1), path=str(self.note))
        card = recall.card([recall.Group(it)], date(2026, 3, 2))
        asked = []
        self.panel.open_note.connect(asked.append)
        self.panel.add_card(card)
        app.processEvents()
        from PySide6.QtWidgets import QPushButton
        opens = [b for b in self.panel.findChildren(QPushButton) if b.text() == "Open"]
        self.assertEqual(len(opens), 1)
        opens[0].click()
        self.assertEqual(asked[-1]["note_path"], str(self.note))
        ok, _ = self.panel.show_note(asked[-1]["note_path"])
        self.assertTrue(ok)
        self.assertEqual(self.open_and_showing(), (True, False))


if __name__ == "__main__":
    unittest.main()
