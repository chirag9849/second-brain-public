"""Design note: "I have been reading a few slides and it has still not given me any
suggestion or extra information on top so I can learn from it", and an Ask box ("AI
search") apart from the notes search, answered by at least Sonnet with what is on the
screen and what he read lately.

A fake Claude only: no network, no key, no real screen, temp folders. Qt offscreen."""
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
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from secondbrain import brain as brain_mod  # noqa: E402
from secondbrain import config  # noqa: E402
from secondbrain.journal import TodayCounts  # noqa: E402
from secondbrain.panel import KINDS, Bus, Panel  # noqa: E402
from secondbrain.search import ASK_MAX, MAX_QUERY, SearchBox  # noqa: E402
from test_cost import SILENT, Base, card, obs, page, reply  # noqa: E402

app = QApplication.instance() or QApplication([])


def slides(**extra):
    return page(url="https://example.edu/finance/week3-cost-of-capital.pdf", **extra)


class LearnCardTest(Base):
    def read(self, learn="why a 5-year beta is used for the 8% WACC", card_reply=None,
             activity="reading", ob=None, **over):
        self.look(ob or slides(), card_reply=card_reply, activity=activity, learn=learn,
                  is_article=True, article_title="Week 3: Cost of capital", **over)

    def learn_card(self, **over):
        base = dict(type="learn", headline="Betas are measured over 5 years",
                    points=["Fewer years make the **beta** jumpy"])
        base.update(over)
        return card(**base)

    def test_reading_slides_gets_a_learn_card(self):
        self.read(card_reply=self.learn_card())
        self.assertEqual(self.claude.kinds(), ["look", "card"])
        sent = self.sent_text(1)
        self.assertIn(brain_mod.LEARN_NOTE + "why a 5-year beta", sent)
        self.assertEqual(self.cards[-1]["kind"], "learn")
        self.assertEqual(self.rows()[1]["detail"]["gate"], "learn")

    def test_one_learn_card_per_two_minutes(self):
        self.read(card_reply=self.learn_card())
        self.now[0] += 60
        self.read(learn="what the equity risk premium of 6% is based on")
        self.assertEqual(self.claude.kinds().count("card"), 1)          # the learn gap
        self.now[0] += 61
        self.read(learn="what the equity risk premium of 6% is based on",
                  card_reply=self.learn_card(headline="The 6% premium is a long-run average",
                                             points=["From **100 years** of US returns"]))
        self.assertEqual(self.claude.kinds().count("card"), 2)

    def test_no_learn_card_while_working_or_when_switched_off(self):
        self.read(activity="working")
        self.assertEqual(self.claude.kinds(), ["look"])
        self.cfg["suggest"]["learn"] = False
        self.now[0] += 1000
        self.read()
        self.assertEqual(self.claude.kinds(), ["look", "look"])

    def test_nothing_to_add_means_no_call(self):
        self.read(learn="")
        self.assertEqual(self.claude.kinds(), ["look"])

    def test_a_silent_learn_is_not_paid_for_again(self):
        self.read(card_reply=SILENT)
        self.now[0] += 1000
        self.read()                                         # the same thing to add
        self.assertEqual(self.claude.kinds().count("card"), 1)

    def test_an_error_idea_comes_before_learning(self):
        self.read(idea="The slide's WACC adds the tax shield twice.", idea_strength=5,
                  card_reply=card(type="fix", headline="Tax shield counted twice",
                                  points=["Remove one"]))
        self.assertNotIn(brain_mod.LEARN_NOTE, self.sent_text(1))
        self.assertEqual(self.cards[-1]["kind"], "fix")

    def test_the_prompts_know_about_learning_and_slides(self):
        self.assertIn("learn", brain_mod.see_schema(["Unsorted"])["properties"])
        self.assertIn("learn", brain_mod.CARD_TYPES)
        self.assertIn("slides the user is studying", brain_mod.SEE_SYSTEM)
        self.assertIn('"learn"', brain_mod.CARD_SYSTEM)
        self.assertIn("LEARN", KINDS["learn"][0])


class AskTest(Base):
    def test_a_typed_question_goes_to_sonnet_with_the_screen_and_recent_reading(self):
        self.look(slides(ts=time.time() - 20), activity="reading", is_article=True,
                  article_title="Week 3: Cost of capital",
                  what="Reading lecture slides on the cost of capital")
        self.claude.queues["answer"].append(reply(card(
            headline="Beta measures market risk", points=["It scales the **premium**"])))
        self.brain.answer("tell me more about beta here", typed=True)
        kind, kw = self.claude.calls[-1]
        self.assertEqual((kind, kw["model"]), ("answer", "claude-sonnet-5-5"))
        sent = "\n".join(b.get("text", "") for b in kw["messages"][0]["content"])
        self.assertIn("The user asked: tell me more about beta here", sent)
        self.assertIn("What the user looked at in the last 30 minutes", sent)
        self.assertIn("Reading lecture slides on the cost of capital", sent)
        self.assertIn('reading "Week 3: Cost of capital"', sent)
        self.assertRegex(sent, r"taken (20|21|22) seconds ago")
        self.assertNotIn("voice assistant", sent)               # he typed it
        self.assertEqual([b["type"] for b in kw["messages"][0]["content"]][0], "image")
        ans = self.cards[-1]
        self.assertEqual(ans["kind"], "answer")
        self.assertEqual(ans["where"], "You asked: tell me more about beta here")
        self.assertNotIn("heard", [c["kind"] for c in self.cards])

    def test_old_looks_are_left_out(self):
        self.look(obs(), what="Building a DCF")
        self.brain._recent[-1] = (time.time() - 3600,) + self.brain._recent[-1][1:]
        self.claude.queues["answer"].append(reply(card(headline="x", points=["y"])))
        self.brain.answer("what is this?")
        sent = "\n".join(b.get("text", "") for b in self.claude.calls[-1][1]["messages"][0]["content"])
        self.assertNotIn("What the user looked at in the last 30 minutes", sent)

    def test_without_any_look_it_still_answers(self):
        self.claude.queues["answer"].append(reply(card(headline="x", points=["y"])))
        self.brain.answer("what is a beta?", typed=True)
        sent = "\n".join(b.get("text", "") for b in self.claude.calls[-1][1]["messages"][0]["content"])
        self.assertIn("No picture of the user's screen yet", sent)
        self.assertEqual(self.cards[-1]["kind"], "answer")

    def test_the_saved_page_summary_is_given(self):
        url = "https://news.example.com/saved"
        self.vault.save_article(title="Saved story", url=url, text="Body text. " * 40,
                                summary="Rates rose all year.", source="fetched")
        self.look(page(url=url), activity="reading", is_article=True,
                  article_title="Saved story")
        self.claude.queues["answer"].append(reply(card(headline="x", points=["y"])))
        self.brain.answer("explain that more")
        sent = "\n".join(b.get("text", "") for b in self.claude.calls[-1][1]["messages"][0]["content"])
        self.assertIn('saved in their notes: "Saved story". Its summary: Rates rose all year.', sent)

    def test_ask_queues_a_typed_job(self):
        self.brain.ask("what is this", typed=True)
        self.assertEqual(self.brain._jobs[-1], ("ask", "what is this", True))


@unittest.skipUnless(sys.platform == "win32", "calls Win32 window functions (SetWindowDisplayAffinity, SetWindowPos)")
class AskBoxTest(unittest.TestCase):
    def setUp(self):
        self.cfg = config.load(Path("does-not-exist.toml"))
        self.panel = Panel(self.cfg, Bus())

    def tearDown(self):
        self.panel.deleteLater()
        app.processEvents()

    def test_two_boxes_look_different_and_send_to_different_places(self):
        ask, search = SearchBox(QFont(), "ask"), SearchBox(QFont(), "search")
        self.assertIn("Ask Claude", ask.edit.placeholderText())
        self.assertIn("notes only", search.edit.placeholderText())
        self.assertEqual((ask.edit.maxLength(), search.edit.maxLength()), (ASK_MAX, MAX_QUERY))
        self.assertEqual(SearchBox(QFont(), "nonsense").kind, "search")

    def test_the_panel_has_an_ask_bar_and_its_box_emits_ask_requested(self):
        self.assertIn("Ask Claude", self.panel.ask_bar.text())
        self.assertIn("Ctrl+Alt+A", self.panel.ask_bar.text())
        asked, searched = [], []
        self.panel.ask_requested.connect(asked.append)
        self.panel.search_requested.connect(searched.append)
        self.panel.open_ask()
        box = self.panel._ask_box
        self.assertEqual(box.kind, "ask")
        box.edit.setText("tell me more about this chart")
        box._go()
        self.assertEqual((asked, searched), (["tell me more about this chart"], []))
        self.assertFalse(box.isVisible())

    def test_opening_one_box_closes_the_other(self):
        self.panel.open_search()
        self.panel.open_ask()
        self.assertFalse(self.panel._search_box.isVisible())
        self.panel.open_search()
        self.assertFalse(self.panel._ask_box.isVisible())

    def test_the_share_switch_reaches_both_boxes(self):
        self.panel.open_ask()
        self.panel.set_in_shares(False)
        self.assertFalse(self.panel._ask_box.in_shares)

    def test_the_header_still_fits(self):
        self.panel.set_spend("Rs 187.45 of Rs 200 today " + chr(0xB7) + " 999 calls")
        self.panel.layout().invalidate()
        self.assertLessEqual(self.panel.minimumSizeHint().width(), int(self.cfg.panel.width))


class TodayLearnTest(unittest.TestCase):
    def test_learn_cards_count_as_ideas(self):
        t = TodayCounts(4)
        t.load([{"type": "card", "kind": "learn", "ts": time.time()}])
        self.assertEqual(t.plain(), "Today: 1 idea")


if __name__ == "__main__":
    unittest.main()
