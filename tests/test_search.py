"""Searching the notes from the panel: the words, the passages, the SEARCH card and the
box. Qt runs offscreen; no real window is touched and the real vault isn't used."""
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

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from secondbrain import config, marks  # noqa: E402
from secondbrain.panel import Bus, Panel  # noqa: E402
from secondbrain.search import SearchBox, hits_card, snippet, terms  # noqa: E402
from secondbrain.store import Vault  # noqa: E402

app = QApplication.instance() or QApplication([])
ELL = chr(0x2026)

LONG = ("Terminal value usually makes up most of a discounted cash flow valuation. "
        "A terminal growth rate above the growth rate of the economy implies the firm "
        "eventually becomes the economy, which cannot happen. ") * 3


class WordsTest(unittest.TestCase):
    def test_terms_drop_filler_and_repeats(self):
        self.assertEqual(terms("What did I read about terminal growth and Growth?"),
                         ["terminal", "growth"])
        self.assertEqual(terms("WACC 9.8%"), ["wacc", "9.8%"])
        self.assertEqual(terms(""), [])
        self.assertEqual(terms("x" * 500), ["x" * 120])          # long input is cut

    def test_snippet_centres_on_the_first_match_and_bolds_every_match(self):
        s = snippet(LONG, ["economy"], width=90)
        self.assertIn("**economy**", s)
        self.assertTrue(s.startswith(ELL))
        self.assertTrue(s.endswith(ELL))
        self.assertLessEqual(len(marks.plain(s)), 90 + 2)

    def test_snippet_from_the_start_has_no_leading_ellipsis(self):
        s = snippet("Terminal value matters. More text.", ["terminal"])
        self.assertEqual(s, "**Terminal** value matters. More text.")

    def test_a_note_cannot_add_its_own_marks_or_tags(self):
        s = snippet("A **fake** mark and __another__ and <b>tag</b> growth", ["growth"])
        self.assertNotIn("**fake**", s)
        self.assertNotIn("__another__", s)
        html = marks.rich(s, "#e88cf0")
        self.assertNotIn("<b>", html)
        self.assertIn("&lt;b&gt;", html)

    def test_snippet_with_no_match_or_no_text(self):
        self.assertEqual(snippet("", ["x"]), "")
        self.assertEqual(snippet("Plain words here", ["absent"]), "Plain words here")


class CardTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.vault = Vault(Path(self.dir.name), ["Valuation and corporate finance"])
        self.note = self.vault.save_article(title="Why terminal growth matters", text=LONG,
                                            url="https://example.com/tg",
                                            topic="Valuation and corporate finance")

    def tearDown(self):
        self.vault.close()
        self.dir.cleanup()

    def test_matches_become_one_card(self):
        found = self.vault.search("terminal growth", limit=5)
        c = hits_card("terminal growth", found, now=1000.0)
        self.assertEqual(c["kind"], "search")
        self.assertEqual(c["headline"], "terminal growth")
        self.assertEqual(c["where"], "1 match in your notes")
        hit = c["hits"][0]
        self.assertEqual(hit["title"], "Why terminal growth matters")
        self.assertEqual(hit["topic"], "Valuation and corporate finance")
        self.assertEqual(hit["path"], str(self.note.path))
        self.assertIn("**", hit["snippet"])
        self.assertEqual(c["points"], [])
        self.assertNotIn("feedback", c)                 # not a suggestion to rate

    def test_no_match_says_so(self):
        c = hits_card("zebra", self.vault.search("zebra", limit=5))
        self.assertEqual(c["hits"], [])
        self.assertEqual(c["where"], "Your notes")
        self.assertEqual(c["points"], ["Nothing you've read matches **zebra**"])

    def test_a_query_with_only_filler_asks_for_words(self):
        c = hits_card("what is the", [])
        self.assertEqual(c["points"], ["Type a word or two to search for"])

    def test_the_card_shows_matches_with_open_buttons(self):
        cfg = config.load(Path("does-not-exist.toml"))
        panel = Panel(cfg, Bus())
        opened = []
        panel.open_note.connect(opened.append)
        panel.add_card(hits_card("terminal growth", self.vault.search("terminal growth")))
        card = panel._order[-1]
        buttons = [b for b in card.findChildren(type(panel.clear_btn)) if b.text() == "Open"]
        self.assertEqual(len(buttons), 1)
        buttons[0].click()
        self.assertEqual(opened[0]["note_path"], str(self.note.path))
        panel.deleteLater()
        app.processEvents()


class BoxTest(unittest.TestCase):
    def test_enter_searches_and_esc_does_not(self):
        box = SearchBox(QFont())
        asked = []
        box.search.connect(asked.append)
        box.show()
        box.edit.setText("  terminal growth  ")
        QTest.keyClick(box.edit, Qt.Key.Key_Return)
        self.assertEqual(asked, ["terminal growth"])
        self.assertFalse(box.isVisible())
        box.show()
        box.edit.setText("abandoned")
        QTest.keyClick(box, Qt.Key.Key_Escape)
        self.assertEqual(asked, ["terminal growth"])
        self.assertFalse(box.isVisible())
        box.show()
        box.edit.setText("   ")
        QTest.keyClick(box.edit, Qt.Key.Key_Return)          # nothing typed: no search
        self.assertEqual(asked, ["terminal growth"])
        box.deleteLater()


if __name__ == "__main__":
    unittest.main()
