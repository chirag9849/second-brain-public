"""Faults found on a second look (2026-12-22): notes that merged or lost text, searches that
missed, and questions that ended without their answer. No network, no key, temp folders."""
import logging
import sys
import tempfile
import time
import unittest
from pathlib import Path

import anthropic
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import test_brain as tb  # noqa: E402
import test_watcher_gate as tw  # noqa: E402
from secondbrain import context, savings, store  # noqa: E402
from secondbrain.meaning import Meaning  # noqa: E402


def setUpModule():
    logging.disable(logging.CRITICAL)


def tearDownModule():
    logging.disable(logging.NOTSET)


class NotesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.v = store.Vault(Path(self.tmp.name) / "vault", ["Markets and investing"])

    def tearDown(self):
        self.v.close()
        self.tmp.cleanup()

    def screen(self, title, text):
        return self.v.save_article(title=title, text=text, source="screen")

    def test_long_titles_that_differ_only_at_the_end_are_two_notes(self):
        base = "Corporate Finance Lecture 4 - Cost of Capital and Capital Structure Part "
        a = self.screen(base + "1", "Beta and the market premium for equity.")
        b = self.screen(base + "2", "Tax shields and the cost of distress.")
        self.assertNotEqual(a.id, b.id)
        self.assertNotIn("distress", self.v.get(a.id).text)
        self.assertEqual(self.v.get(b.id).title, base + "2")
        self.assertEqual(self.screen(base + "2", "More on distress.").id, b.id)

    def test_hindi_titles_that_share_an_english_word_are_two_notes(self):
        a = self.screen("भारत की GDP", "पहला पाठ")
        b = self.screen("चीन की GDP", "दूसरा पाठ")
        self.assertNotEqual(a.id, b.id)

    def test_a_note_saved_under_the_old_key_is_still_the_same_note(self):
        title = "Corporate Finance Lecture 4 - Cost of Capital and Capital Structure Part 1"
        old = store.Note(id=store._old_title_id(title), kind="article", title=title, url=None,
                         topic="Unsorted", entities=[], source="screen", summary="",
                         key_points=[], text="Saved before.", first_read="2026-11-20T10:00",
                         last_read="2026-11-20T10:00", visits=1, path=Path())
        self.v._write(old, [], move=True)
        again = self.screen(title, "A new screenful of the same deck.")
        self.assertEqual(again.id, old.id)
        self.assertEqual(self.v.stats()["notes"], 1)

    def test_short_ascii_titles_keep_their_id(self):
        self.assertEqual(store._note_id(None, "What is EBITDA?"),
                         store._old_title_id("What is EBITDA?"))

    def test_like_sentences_with_other_figures_are_all_kept(self):
        lines = [f"The company reported revenue of Rs {r} crore and EBITDA of Rs {e} crore in "
                 f"the quarter ended {q} 2026." for r, e, q in
                 (("1,240", 310, "March"), ("1,385", 352, "June"), ("1,410", 371, "September"))]
        n = self.v.save_article(title="Results", text="\n\n".join(lines), url="https://x.com/r")
        self.assertEqual(n.text.count("reported revenue"), 3)

    def test_a_misread_digit_in_a_long_paragraph_is_no_new_paragraph(self):
        para = ("Terminal value usually makes up most of a discounted cash flow valuation, so "
                "the growth rate you pick, here 4.5 per cent, matters more than any other "
                "single number in the whole model you hand in to your manager.")
        self.assertEqual(store._merge_paragraphs([para], [para.replace("4.5", "4.6")])[1], 0)

    def test_a_paragraph_cut_by_the_screen_is_replaced_by_the_whole_one(self):
        whole = ("Terminal value usually makes up most of a discounted cash flow valuation, so "
                 "the growth rate you pick matters more than any other number.")
        n = self.screen("Terminal value", whole[:80])
        self.assertEqual(self.v.append_text(n.id, whole), 1)
        self.assertEqual(self.v.get(n.id).text, whole)

    def test_finance_shorthand_is_found(self):
        self.screen("Deals this year", "M&A volumes fell while R&D budgets rose. The S&P 500 "
                                       "trades at a P/E of 22 and a D/E of 0.8.")
        self.screen("Cricket", "A tour match at the ground in Mumbai.")
        for q in ("M&A", "R&D", "S&P", "P/E", "what is a good P/E", ["M&A"], ["D/E"]):
            self.assertEqual([p.title for p in self.v.search(q)][:1], ["Deals this year"], q)
        self.assertEqual(savings.keyword_hits(["M&A"], "The M&A market"), (1, True))
        self.assertEqual(savings.keyword_hits(["Porter's five forces"],
                                              "Using Porter's Five Forces here"), (1, True))
        self.assertEqual(savings.keyword_hits(["a"], "a b"), (0, False))

    def test_new_text_on_the_newest_note_reaches_the_meaning_search(self):
        class Embedder:
            def embed(self, texts):
                return [np.array([1.0, 0.0]) if "inventory" in t else np.array([0.0, 1.0])
                        for t in texts]
        n = self.screen("Working capital", "Receivables are money customers still owe you.")
        m = Meaning(self.v, embedder=Embedder())
        self.assertTrue(m.load())
        q = np.array([1.0, 0.0], dtype=np.float32)
        self.assertEqual(m.search(q, floor=0.5), [])
        self.v.append_text(n.id, "Days of inventory tell how long stock sits in the shop.")
        self.assertEqual([p.title for p in m.search(q, floor=0.5)], ["Working capital"])
        sig = self.v.chunk_signature()
        self.assertEqual(sig, self.v.chunk_signature())     # nothing changed: no reload


class BrainBase(unittest.TestCase):
    """test_brain's fake Claude and helpers, without its tests."""
    locals().update({k: v for k, v in vars(tb.BrainTest).items()
                     if not k.startswith(("test_", "__"))})


class QuestionsTest(BrainBase):
    """A question always ends in its answer, or in a plain line that says why not."""

    def test_an_answer_that_is_one_line_is_shown(self):
        self.claude.queues["answer"].append(tb.reply(tb.card(headline="Yes, use 9.8%",
                                                             points=[], why="")))
        self.brain.answer("Is 9.8% the right WACC?", typed=True)
        self.assertEqual([c["headline"] for c in self.cards], ["Yes, use 9.8%"])

    def test_a_bare_headline_nobody_asked_for_is_still_dropped(self):
        self.claude.queues["look"].append(tb.reply(tb.see(idea="B12 looks off.")))
        self.claude.queues["card"].append(tb.reply(tb.card(points=[], why="")))
        self.brain.process(tb.obs())
        self.assertEqual(self.cards, [])

    def test_a_failed_call_says_why(self):
        for error, words in ((tb._error(anthropic.RateLimitError, 429), "too many requests"),
                             (tb._error(anthropic.InternalServerError, 500), "having trouble"),
                             (tb._error(anthropic.APIConnectionError), "internet")):
            self.claude.queues["answer"].append(error)
            self.brain.answer("What is WACC?", typed=True)
            self.assertIn(words, self.cards[-1]["points"][0])
            self.now[0] += 100
        self.assertIn("too long", savings.why_no_answer(tb._error(anthropic.APITimeoutError)))

    def test_an_answer_gets_time_and_room_to_think(self):
        self.claude.queues["answer"].append(tb.reply(tb.card(points=["p"])))
        self.brain.answer("What is WACC?")
        kw = self.claude.calls[-1][1]
        self.assertGreaterEqual(kw["timeout"].read, 100)
        self.assertLessEqual(kw["timeout"].connect, 15)
        self.assertGreaterEqual(kw["max_tokens"], 3000 + savings.THINK_ROOM)

    def test_a_model_name_the_api_does_not_know_is_said_once(self):
        self.claude.queues["look"].append(tb._error(anthropic.NotFoundError, 404, "model: x"))
        self.brain.process(tb.obs())
        self.brain.process(tb.obs())
        self.assertEqual(self.kinds(), ["error"])
        self.assertIn(self.cfg.models.watch, self.cards[0]["text"])
        self.assertEqual(len(self.claude.calls), 1)


class LooksTest(BrainBase):
    def test_the_cap_is_checked_before_the_card_too(self):
        self.claude.queues["look"].append(tb.reply(tb.see(idea="B12 looks off.")))
        self.ledger.daily_cap_inr = 0.0001              # the look itself passes it
        self.brain.process(tb.obs())
        self.assertEqual(self.claude.kinds(), ["look"])

    def test_what_was_said_an_hour_ago_is_no_longer_sent(self):
        self.brain._on_heard("the client is a cement maker")
        self.now[0] += 20 * 60
        self.brain._on_heard("the tax rate is 25%")
        self.now[0] += 15 * 60
        self.claude.queues["look"].append(tb.reply(tb.see()))
        self.brain.process(tb.obs())
        self.assertNotIn("cement", self.sent_text(0))
        self.assertIn("tax rate is 25%", self.sent_text(0))

    def test_one_pdf_is_one_note_however_the_title_is_worded(self):
        def read(title, text):
            self.claude.queues["look"].append(tb.reply(tb.see(
                is_article=True, article_title=title, visible_text=text)))
            self.brain.process(tb.obs(app="Acrobat", kind="pdf", exe="acrobat.exe", hwnd=5,
                                      title="Lecture 4.pdf - Adobe Acrobat"))
            self.now[0] += 60
        read("Cost of Capital", "Beta measures how a share moves with the market.")
        read("Lecture 4: Cost of Capital", "Tax shields make debt cheaper than equity.")
        read("Cost of Capital and WACC", "Weights use market values, not book values.")
        self.assertEqual(self.vault.stats()["notes"], 1)
        read("Capital Structure", "Distress costs rise with debt.")
        self.assertEqual(self.vault.stats()["notes"], 2)

    def test_two_numbered_chapters_are_two_documents(self):
        known = {}
        got = [savings.same_title(known, "Book.pdf", t) for t in
               ("Chapter 1 Valuation", "Chapter 2 Valuation", "Chapter 1: Valuation")]
        self.assertEqual(got, ["Chapter 1 Valuation", "Chapter 2 Valuation",
                               "Chapter 1 Valuation"])
        self.assertEqual(savings.same_title(known, "Other.pdf", "Valuation"), "Valuation")

    def test_a_share_secret_in_the_address_stays_on_the_pc(self):
        o = tb.obs()
        o.url = "https://files.example.com/deck?id=7&token=share-me-not#" + "x" * 400
        self.claude.queues["look"].append(tb.reply(tb.see()))
        self.brain.process(o)
        self.assertNotIn("share-me-not", self.sent_text(0))
        self.assertIn("https://files.example.com/deck?id=7", self.sent_text(0))
        self.assertNotIn("xxxxx", self.sent_text(0))

    def test_a_look_claude_could_not_take_is_tried_again(self):
        self.claude.queues["look"] += [tb._error(anthropic.RateLimitError, 429),
                                       tb.reply(tb.see())]
        o = tb.obs()
        self.front[0] = o.window.hwnd
        self.brain.process(o)
        self.assertIsNone(self.brain._take_missed())        # inside the pause
        self.now[0] += 61
        self.assertIs(self.brain._take_missed(), o)
        self.brain.process(o)
        self.assertEqual(len(self.claude.calls), 2)
        self.assertIsNone(self.brain._take_missed())        # done

    def test_pause_drops_a_picture_kept_for_another_try(self):
        """Nothing taken before he pressed Pause is sent after it, also when the look
        fails only once the pause has begun."""
        o = tb.obs()
        self.front[0] = o.window.hwnd
        self.claude.queues["look"] += [tb._error(anthropic.RateLimitError, 429),
                                       tb._error(anthropic.RateLimitError, 429)]
        self.brain.process(o)
        self.brain.hold(True)
        self.now[0] += 61
        self.assertIsNone(self.brain._take_missed())
        self.brain.process(o)                   # was already on its way when he paused
        self.now[0] += 61
        self.assertIsNone(self.brain._take_missed())
        self.brain.hold(False)
        self.assertIsNone(self.brain._take_missed())

    def test_the_brain_thread_picks_a_missed_look_up_by_itself(self):
        self.claude.queues["look"] += [tb._error(anthropic.RateLimitError, 429),
                                       tb.reply(tb.see())]
        self.brain.start()
        try:
            self.brain.submit(tb.obs())
            self.assertTrue(self.wait(lambda: self.brain._blocked_until > 0))
            self.now[0] += 61
            self.assertTrue(self.wait(lambda: self.ledger.calls_today() == 1))
        finally:
            self.brain.stop()
            self.brain.join(5)
        self.assertEqual(self.claude.kinds(), ["look", "look"])

    def wait(self, ready, for_s=5.0):
        end = time.monotonic() + for_s
        while not ready() and time.monotonic() < end:
            time.sleep(0.01)
        return ready()

    def test_opening_the_ask_box_is_not_leaving_the_window(self):
        from unittest import mock
        from secondbrain import app, winapi
        with mock.patch.object(winapi, "own_pid", lambda: 1), \
                mock.patch.object(winapi, "foreground", lambda: win):
            win = tw.WIN
            self.assertEqual(app.Controller._front_hwnd(), 111)
            win = tw.WIN.__class__(**{**tw.WIN.__dict__, "pid": 1})
            self.assertEqual(app.Controller._front_hwnd(), 0)

    def test_a_missed_look_is_dropped_after_three_tries_or_when_he_moved_on(self):
        self.claude.queues["look"] += [tb._error(anthropic.APIConnectionError)] * 4
        o = tb.obs()
        self.front[0] = o.window.hwnd
        self.brain.process(o)
        tries = 1
        while True:
            self.now[0] += 31
            if self.brain._take_missed() is None:
                break
            self.brain.process(o)
            tries += 1
        self.assertEqual(tries, 3)
        self.brain.process(o)
        self.now[0] += 31
        self.front[0] = 999
        self.assertIsNone(self.brain._take_missed())


class WindowTitleTest(unittest.TestCase):
    def test_marks_are_left_out_and_names_are_not(self):
        for title, want in (("(3) WhatsApp", "WhatsApp"), ("* notes.txt", "notes.txt"),
                            (chr(0x25CF) + " main.py - proj", "main.py - proj"),
                            (chr(0x2802) + " Claude Code", "Claude Code"),
                            ("Book1.xlsx - Saved - Excel", "Book1.xlsx - Excel"),
                            ("Model - Saved to this PC - Word", "Model - Word"),
                            ("2024 - Saving Private Ryan - Brave",) * 2,
                            ("(2025) Annual report.pdf",) * 2, ("Saved searches - Brave",) * 2,
                            ("***",) * 2, ("",) * 2):
            self.assertEqual(context.steady_title(title), want)

    def test_a_spinner_or_a_count_in_the_title_is_not_a_new_window(self):
        for titles in (["(1) WhatsApp", "WhatsApp", "(2) WhatsApp"],
                       [chr(0x2802) + " Task", chr(0x2810) + " Task", chr(0x2733) + " Task"],
                       ["m.xlsx - Excel", "m.xlsx - Saving... - Excel", "m.xlsx - Saved - Excel"]):
            with self.subTest(titles[0]):
                h = tw.Harness()
                try:
                    for t in titles * 2:
                        h.win = tw.WIN.__class__(**{**tw.WIN.__dict__, "title": t})
                        h.tick(3)
                    self.assertEqual(len(h.looks), 1)
                    h.win = tw.WIN.__class__(**{**tw.WIN.__dict__, "title": "Other - Excel"})
                    h.screen, h.text = tw.drawn(2), tw.result(tw.NEW_PAGE)
                    h.tick(3)
                    self.assertEqual(len(h.looks), 2)
                finally:
                    h.close()

    def test_the_block_list_still_sees_every_title_as_it_is(self):
        h = tw.Harness()
        try:
            seen = []
            real = h.w.privacy.check
            h.w.privacy.check = lambda exe, title, url: seen.append(title) or real(exe, title, url)
            for t in ("(1) Inbox", "(2) Inbox"):
                h.win = tw.WIN.__class__(**{**tw.WIN.__dict__, "title": t})
                h.tick(1)
            self.assertEqual(seen, ["(1) Inbox", "(2) Inbox"])
        finally:
            h.close()


if __name__ == "__main__":
    unittest.main()
