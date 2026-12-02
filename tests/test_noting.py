"""'Hey Jarvis, note this': temp vault, fake windows, fake Excel.
Never touches vault\\ or data\\, never calls Claude, never captures a window."""
import shutil
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from secondbrain import noting
from secondbrain.privacy import Privacy
from secondbrain.store import Vault


def win(title, exe="brave.exe", hwnd=7, pid=10):
    return SimpleNamespace(hwnd=hwnd, title=title, exe=exe, pid=pid, minimized=False,
                           is_shell=False)


class NotingTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="sb_note_test_"))
        self.vault = Vault(self.dir, ["Markets and investing"],
                           clock=lambda: datetime(2026, 11, 20, 12, 55, 3))
        self.privacy = Privacy()

    def tearDown(self):
        self.vault.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def brain(self, w, url="https://example.com/a", age=5):
        obs = SimpleNamespace(window=w, url=url, ts=time.time() - age)
        see = {"what": "Reading about re-rating", "is_article": True,
               "article_title": "Why multiples re-rate",
               "visible_text": "The multiple re-rated because growth returned."}
        return SimpleNamespace(_last_obs=obs, _last_see=see)

    def test_words_and_screen_saved_apart_and_searchable(self):
        w = win("Why multiples re-rate - Brave")
        m = noting.gather(w, brain=self.brain(w))
        card = noting.note("this is why the multiple re-rated", m, vault=self.vault,
                           privacy=self.privacy)
        self.assertEqual(card["kind"], "noted")
        self.assertEqual(card["headline"], "this is why the multiple re-rated")
        raw = Path(card["note_path"]).read_text(encoding="utf-8")
        self.assertIn("## You said\n\nthis is why the multiple re-rated\n", raw)
        self.assertIn("- Address: https://example.com/a", raw)
        self.assertIn("Second Brain saw (its words, not yours)", raw)
        n = self.vault.get(card["note_id"])
        self.assertEqual((n.kind, n.summary, n.url), ("noted", "this is why the multiple re-rated",
                                                     None))
        self.assertTrue(self.vault.search("re-rated multiple"))
        self.assertIsNone(self.vault.find_by_url("https://example.com/a"))
        self.assertEqual(self.vault.topics_in_use(), {})

    def test_note_this_alone_and_another_window(self):
        w = win("Other page - Brave", hwnd=8)
        m = noting.gather(w, brain=self.brain(win("Why multiples re-rate - Brave")))
        self.assertEqual(m.excerpt, "")              # the look was of another window
        card = noting.note("", m, vault=self.vault, privacy=self.privacy)
        self.assertEqual(card["headline"], "Noted what was on your screen")
        self.assertEqual(self.vault.get(card["note_id"]).summary, "")

    def test_blocked_window_keeps_only_his_words(self):
        w = win("Sign in - Google Accounts - Brave")
        m = noting.gather(w, brain=self.brain(w, url="https://accounts.google.com/x"))
        card = noting.note("call the bank", m, vault=self.vault, privacy=self.privacy)
        raw = Path(card["note_path"]).read_text(encoding="utf-8")
        self.assertNotIn("accounts.google.com", raw)
        self.assertNotIn("Sign in", raw.split("## On screen")[1])
        self.assertIn("Nothing from the screen was kept", raw)
        empty = noting.note("", noting.gather(w), vault=self.vault, privacy=self.privacy)
        self.assertEqual(empty["kind"], "note")       # nothing saved

    def test_secret_words_not_saved(self):
        card = noting.note("card 4111 1111 1111 1111", noting.gather(None), vault=self.vault,
                           privacy=self.privacy)
        self.assertEqual(card["kind"], "error")
        self.assertFalse((self.dir / "Noted").exists())

    def test_excel_cell(self):
        cell = SimpleNamespace(Formula="=B4/2", Value=0.04, Address="$C$4")
        excel = SimpleNamespace(ActiveWorkbook=SimpleNamespace(Name="Model.xlsx",
                                                               FullName=r"E:\x\Model.xlsx"),
                                ActiveSheet=SimpleNamespace(Name="Valuation"), ActiveCell=cell)
        x = noting.excel_selection(excel=excel)
        self.assertEqual(x["cell"], "C4")
        m = noting.gather(win("Model.xlsx - Excel", exe="excel.exe"))
        m.excel = x
        card = noting.note("check beta", m, vault=self.vault, privacy=self.privacy)
        self.assertIn("Model.xlsx · Valuation!C4", card["points"])
        raw = Path(card["note_path"]).read_text(encoding="utf-8")
        self.assertIn("cell C4 = 0.04 (=B4/2)", raw)

    def test_reloads_from_disk(self):
        card = noting.note("keep this", noting.gather(None), vault=self.vault,
                           privacy=self.privacy)
        self.assertEqual(self.vault.reindex(), 1)
        self.assertEqual(self.vault.get(card["note_id"]).summary, "keep this")


if __name__ == "__main__":
    unittest.main()
