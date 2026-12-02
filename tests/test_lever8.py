"""Two more cost cuts from research/cost.md ("Run whatever is
pending here in my second brain").

  Lever 8   an automatic card about text is written from the text the PC read, without
            the picture; its arrow is placed from the OCR lines or Excel's cell position.
  Lever 2b  no paid look while he scrolls a page already saved in full from its address.

A fake Claude, fake OCR lines and a fake Excel only: no network, no key, no real screen,
no real Excel, temp folders."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from secondbrain import config, savings, tour  # noqa: E402
from secondbrain.privacy import Privacy  # noqa: E402
from secondbrain.watcher import Watcher  # noqa: E402
from test_cost import (BODY1, BODY2, SILENT, WB_TEXT, Base, card, obs, ocr_lines,  # noqa: E402
                       page, reply)


def email(**extra):
    return obs(app="Outlook", kind="email", exe="outlook.exe", title="Re: the model - Outlook",
               hwnd=33, **extra)


def kinds_sent(call) -> list[str]:
    return [b["type"] for b in call[1]["messages"][0]["content"]]


# --- placing words from the OCR lines (pure) ---

class TextBoxTest(unittest.TestCase):
    LINE = ("Please send the revised model by Friday noon", (100, 200, 440, 20))

    def test_words_in_one_line_get_their_share_of_the_line(self):
        x, y, w, h = savings.text_box("revised model", [self.LINE])
        t = "please send the revised model by friday noon"
        self.assertEqual((x, y, h), (round(100 + 440 * 16 / len(t)), 200, 20))
        self.assertEqual(w, round(440 * 13 / len(t)))

    def test_the_cut_bars_move_the_box_up(self):
        top = ("Tab strip text that was cut away", (0, 10, 300, 20))
        self.assertEqual(savings.text_box("revised model", [top, self.LINE], crop=50)[1], 150)
        self.assertIsNone(savings.text_box("strip text that was", [top, self.LINE], crop=50))

    def test_the_same_words_twice_is_no_place(self):
        twice = [self.LINE, ("The revised model is attached", (100, 260, 300, 20))]
        self.assertIsNone(savings.text_box("revised model", twice))

    def test_short_or_missing_words_are_no_place(self):
        for target in ("", "the", "C4", "by", "not on the screen at all"):
            self.assertIsNone(savings.text_box(target, [self.LINE]), target)

    def test_words_over_two_lines_get_both(self):
        lines = [("Revenue grows at nine percent", (50, 100, 300, 20)),
                 ("a year until the terminal year", (50, 122, 320, 20)),
                 ("Unrelated footer line here", (50, 400, 300, 20))]
        box = savings.text_box("Revenue grows at nine percent a year until the terminal year",
                               lines)
        self.assertEqual(box, (50, 100, 320, 42))

    def test_lines_apart_are_no_place(self):
        lines = [("Revenue grows at nine percent", (50, 100, 300, 20)),
                 ("Something else in between", (50, 122, 300, 20)),
                 ("a year until the terminal year", (50, 144, 320, 20))]
        self.assertIsNone(savings.text_box(
            "Revenue grows at nine percent a year until the terminal year", lines))

    def test_tiny_text_gets_a_box_big_enough_to_point_at(self):
        x, y, w, h = savings.text_box("revised model", [("revised model", (10, 10, 40, 6))])
        self.assertEqual((w, h), (40, 10))
        self.assertEqual(y, 8)

    def test_quote_styles_and_case_do_not_matter(self):
        line = ("He said " + chr(0x201C) + "Ship It Today" + chr(0x201D), (0, 0, 200, 20))
        self.assertIsNotNone(savings.text_box('"ship it today"', [line]))

    def test_other_line_shapes(self):
        named = SimpleNamespace(text=self.LINE[0], box=self.LINE[1])
        self.assertIsNotNone(savings.text_box("revised model", [named]))
        self.assertIsNone(savings.text_box("revised model", ["revised model, no box"]))

    def test_cell_ref(self):
        self.assertEqual(savings.cell_ref("C4"), ("C4", ""))
        self.assertEqual(savings.cell_ref("$c$4"), ("C4", ""))
        self.assertEqual(savings.cell_ref("DCF!B12"), ("B12", "DCF"))
        self.assertEqual(savings.cell_ref("'DCF Model'!$B$12"), ("B12", "DCF Model"))
        for no in ("", "revenue", "B1:B5", "C4 and C5"):
            self.assertEqual(savings.cell_ref(no), ("", ""), no)


# --- the card without the picture ---

class CardWithoutPictureTest(Base):
    def lines(self):
        return ocr_lines([BODY1, BODY2])

    def test_an_email_card_goes_without_the_picture_and_still_points(self):
        self.look(email(ocr_lines=self.lines()), idea="The yields line has no source.",
                  idea_strength=5, card_reply=card(target_text="bond yields followed them up"))
        self.assertEqual(kinds_sent(self.claude.calls[0]), ["image", "text"])  # the look
        self.assertEqual(kinds_sent(self.claude.calls[1]), ["text"])           # the card
        sent = self.claude.calls[1][1]["messages"][0]["content"][0]["text"]
        self.assertIn("No picture this time", sent)
        self.assertNotIn("Picture size", sent)
        self.assertIn("bond yields followed them up", sent)
        self.assertFalse(self.rows()[1]["detail"]["picture"])
        # "slow inflation, and bond yields ..." is the second line, at y 142 in the
        # picture; the picture is 1.5 real pixels per pixel, so 213 to 240 on the screen.
        target = self.cards[-1]["target"]
        self.assertEqual((target[1], target[3]), (213, 240))
        self.assertTrue(300 < target[0] < target[2] < 1500)

    def test_words_not_on_the_screen_give_no_arrow(self):
        self.look(email(ocr_lines=self.lines()), idea="x", idea_strength=5,
                  card_reply=card(target_text="words the model made up entirely"))
        self.assertIsNone(self.cards[-1]["target"])
        self.assertEqual(kinds_sent(self.claude.calls[1]), ["text"])

    def test_a_picture_box_is_not_trusted_without_a_picture(self):
        self.look(email(ocr_lines=self.lines()), idea="x", idea_strength=5,
                  card_reply=card(target={"found": True, "x": 100, "y": 100, "w": 50,
                                          "h": 20}, target_text=""))
        self.assertIsNone(self.cards[-1]["target"])

    def test_visual_work_keeps_the_picture(self):
        cases = [
            (email(ocr_lines=self.lines()), {"what": "Looking at a chart of bond yields"}),
            (email(ocr_lines=self.lines()), {"idea": "The logo colour clashes."}),
            (obs(app="PowerPoint", kind="slides", exe="powerpnt.exe", title="Deck",
                 ocr_lines=self.lines()), {}),
            (obs(app="Acrobat", kind="pdf", exe="acrobat.exe", title="Report.pdf",
                 ocr_lines=self.lines()), {}),
            (email(ocr_lines=[("Too few words here", (10, 10, 200, 18))]), {}),
            (email(), {}),                                  # no OCR at all
        ]
        for i, (ob, over) in enumerate(cases):
            self.now[0] += 1000                             # past the card gap
            over = dict({"idea": "Something to check.", "idea_strength": 5}, **over)
            self.look(ob, card_reply=SILENT, **over)
            self.assertEqual(kinds_sent(self.claude.calls[-1])[0], "image", i)

    def test_switched_off_keeps_the_picture(self):
        self.cfg["cost"]["card_text_only"] = False
        self.look(email(ocr_lines=self.lines()), idea="x", idea_strength=5, card_reply=SILENT)
        self.assertEqual(kinds_sent(self.claude.calls[1])[0], "image")
        self.assertTrue(self.rows()[1]["detail"]["picture"])

    def test_a_question_out_loud_keeps_the_picture(self):
        self.look(email(ocr_lines=self.lines()), card_reply=None)
        self.claude.queues["answer"].append(reply(card(type="check")))
        self.brain.answer("What is this email asking for?")
        self.assertEqual(self.claude.kinds()[-1], "answer")
        self.assertEqual(kinds_sent(self.claude.calls[-1])[0], "image")


class ExcelCardTest(Base):
    def setUp(self):
        super().setUp()
        self.asked = []
        self.placed = (400, 300, 480, 320)

        def cell_box(path, cell, sheet=""):
            self.asked.append((path, cell, sheet))
            return self.placed
        self.brain.cell_box = cell_box
        self.workbook = SimpleNamespace(ok=True, why="ok", path=r"C:\path\to\DCF.xlsx",
                                        kind="workbook", truncated=False, text=WB_TEXT,
                                        view="$A$1:$H$30", selection="$C$3")

    def test_the_card_gets_the_formulas_not_the_picture_and_excel_places_the_cell(self):
        self.look(idea="C3 growth looks low.", idea_strength=5,
                  card_reply=card(target_text="DCF!C3"))
        self.assertEqual(kinds_sent(self.claude.calls[1]), ["text", "text"])
        self.assertIn("C3: 0.035", self.claude.calls[1][1]["messages"][0]["content"][0]["text"])
        self.assertEqual(self.asked, [(r"C:\path\to\DCF.xlsx", "C3", "DCF")])
        self.assertEqual(self.cards[-1]["target"], self.placed)

    def test_the_implement_cell_is_used_when_no_place_was_given(self):
        action = {"kind": "excel_set", "label": "Set C3 to 4%", "sheet": "DCF", "cell": "C3",
                  "value": "0.04", "text": ""}
        self.look(idea="C3 growth looks low.", idea_strength=5,
                  card_reply=card(type="fix", target_text="", action=action))
        self.assertEqual(self.asked, [(r"C:\path\to\DCF.xlsx", "C3", "DCF")])
        self.assertEqual(self.cards[-1]["target"], self.placed)

    def test_a_cell_off_the_screen_gives_no_arrow(self):
        self.placed = None
        self.look(idea="C3 growth looks low.", idea_strength=5,
                  card_reply=card(target_text="C3"))
        self.assertIsNone(self.cards[-1]["target"])

    def test_words_instead_of_a_cell_give_no_arrow(self):
        self.look(idea="C3 growth looks low.", idea_strength=5,
                  card_reply=card(target_text="the growth rate"))
        self.assertEqual(self.asked, [])
        self.assertIsNone(self.cards[-1]["target"])

    def test_excel_can_be_kept_on_the_picture(self):
        self.cfg["cost"]["card_text_excel"] = False
        self.look(idea="C3 growth looks low.", idea_strength=5, card_reply=SILENT)
        self.assertEqual(kinds_sent(self.claude.calls[1])[0], "image")

    def test_without_the_formulas_excel_keeps_the_picture(self):
        self.workbook = SimpleNamespace(ok=False, why="error: Excel not running", path="",
                                        text="", kind="workbook", truncated=False)
        self.look(idea="C3 growth looks low.", idea_strength=5, card_reply=SILENT)
        self.assertEqual(kinds_sent(self.claude.calls[1])[0], "image")


class CellOnScreenTest(unittest.TestCase):
    """The model tour's maths, reused for one cell. A fake Excel."""

    def excel(self, path=r"C:\path\to\DCF.xlsx", sheet="DCF"):
        pane = SimpleNamespace(
            VisibleRange=SimpleNamespace(Row=1, Column=1, Rows=SimpleNamespace(Count=40),
                                         Columns=SimpleNamespace(Count=12)),
            PointsToScreenPixelsX=lambda p: 100 + p * 96 / 72,
            PointsToScreenPixelsY=lambda p: 200 + p * 96 / 72)
        # `win.Panes` is used as both `.Count` and `(i)`: a small callable object.
        class Panes:
            Count = 1

            def __call__(self, i):
                return pane
        win = SimpleNamespace(Panes=Panes(), Zoom=100)
        rng = SimpleNamespace(Left=96.0, Top=30.0, Width=48.0, Height=15.0)
        return SimpleNamespace(
            ActiveWorkbook=SimpleNamespace(FullName=path),
            ActiveSheet=SimpleNamespace(Name=sheet, Range=lambda cell: rng),
            ActiveWindow=win, Hwnd=5)

    def rects(self, hwnd):
        return (0, 0, 1920, 1080), (0, 0, 1920, 1080), 96

    def test_a_showing_cell_is_placed(self):
        got = tour.cell_on_screen(r"C:\path\to\DCF.xlsx", "C3", "DCF", excel=self.excel(),
                                  rects=self.rects)
        self.assertEqual(got, (228, 240, 292, 260))

    def test_the_sheet_in_front_is_used_when_none_is_named(self):
        self.assertIsNotNone(tour.cell_on_screen(r"C:\path\to\DCF.xlsx", "C3", excel=self.excel(),
                                                 rects=self.rects))

    def test_another_workbook_or_sheet_or_no_cell_is_no_place(self):
        self.assertIsNone(tour.cell_on_screen(r"C:\path\to\Other.xlsx", "C3", "DCF",
                                              excel=self.excel(), rects=self.rects))
        self.assertIsNone(tour.cell_on_screen(r"C:\path\to\DCF.xlsx", "C3", "Inputs",
                                              excel=self.excel(), rects=self.rects))
        self.assertIsNone(tour.cell_on_screen(r"C:\path\to\DCF.xlsx", "growth", "DCF",
                                              excel=self.excel(), rects=self.rects))
        self.assertIsNone(tour.cell_on_screen("", "C3", "DCF", excel=self.excel(),
                                              rects=self.rects))


# --- no paid look while scrolling a saved page ---

class SavedPagesTest(Base):
    def test_a_fetched_page_is_known_saved_and_others_are_not(self):
        url = "https://news.example.com/saved"
        self.vault.save_article(title="Saved story", url=url, text=BODY1, source="fetched")
        self.assertFalse(self.brain.is_saved_page(url))         # not met yet this session
        self.look(page(url=url), activity="reading", is_article=True,
                  article_title="Saved story")
        self.assertTrue(self.brain.is_saved_page(url))
        self.assertFalse(self.brain.is_saved_page("https://news.example.com/other"))
        self.assertFalse(self.brain.is_saved_page(None))

    def test_a_page_read_from_the_screen_is_not_skipped(self):
        url = "https://news.example.com/paid-story"
        self.look(page(url=url, ocr_lines=ocr_lines([BODY1, BODY2])), activity="reading",
                  is_article=True, article_title="A paid story")
        self.assertEqual(self.vault.recent(1)[0].source, "screen")
        self.assertFalse(self.brain.is_saved_page(url))


class WatcherScrollTest(unittest.TestCase):
    URL = "https://news.example.com/saved"
    KEY = (22, "Saved story - Brave")

    def setUp(self):
        cfg = config.load(Path("does-not-exist.toml"))
        cfg["games"]["check"] = False
        self.cfg = cfg
        self.w = Watcher(config.Section(cfg), privacy=Privacy(), on_look=lambda o: None,
                         on_status=lambda s, t: None)
        self.w._url = self.URL
        self.w._page_look = ((self.KEY, self.URL), 100.0)
        self.saved = True
        self.w.page_saved = lambda url: self.saved

    def test_scrolling_a_saved_page_soon_after_a_look_is_skipped(self):
        self.assertTrue(self.w._scrolling_saved_page(self.KEY, "settled", 150.0))
        self.assertTrue(self.w._scrolling_saved_page(self.KEY, "busy", 219.0))
        self.assertEqual(self.w.saved_skips, 2)

    def test_after_two_minutes_a_look_goes_through(self):
        self.assertFalse(self.w._scrolling_saved_page(self.KEY, "settled", 220.0))

    def test_a_new_tab_or_address_goes_through(self):
        self.assertFalse(self.w._scrolling_saved_page((23, "Other - Brave"), "settled", 150.0))
        self.assertFalse(self.w._scrolling_saved_page(self.KEY, "new window", 150.0))
        self.w._url = self.URL + "/part-2"
        self.assertFalse(self.w._scrolling_saved_page(self.KEY, "settled", 150.0))

    def test_an_unsaved_page_or_no_address_goes_through(self):
        self.saved = False
        self.assertFalse(self.w._scrolling_saved_page(self.KEY, "settled", 150.0))
        self.saved = True
        self.w._url = None
        self.assertFalse(self.w._scrolling_saved_page(self.KEY, "settled", 150.0))

    def test_a_failing_check_goes_through(self):
        def boom(url):
            raise RuntimeError("x")
        self.w.page_saved = boom
        self.assertFalse(self.w._scrolling_saved_page(self.KEY, "settled", 150.0))

    def test_it_can_be_switched_off_and_the_hold_is_a_setting(self):
        self.cfg["cost"]["saved_scroll_hold_s"] = 30
        w = Watcher(config.Section(self.cfg), privacy=Privacy(), on_look=lambda o: None,
                    on_status=lambda s, t: None)
        w._url, w._page_look, w.page_saved = self.URL, ((self.KEY, self.URL), 100.0), \
            (lambda url: True)
        self.assertFalse(w._scrolling_saved_page(self.KEY, "settled", 131.0))
        self.cfg["cost"]["skip_scroll_on_saved"] = False
        w = Watcher(config.Section(self.cfg), privacy=Privacy(), on_look=lambda o: None,
                    on_status=lambda s, t: None)
        w._url, w._page_look, w.page_saved = self.URL, ((self.KEY, self.URL), 100.0), \
            (lambda url: True)
        self.assertFalse(w._scrolling_saved_page(self.KEY, "settled", 101.0))


if __name__ == "__main__":
    unittest.main()
