"""The free check before a paid look: made-up screen text, fake Excel, a fake clock.
Nothing here reads the real screen, calls Claude or touches vault\\ or data\\."""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secondbrain.gate import TextGate, excel_fingerprint, tokens  # noqa: E402
from secondbrain.watcher import Pacer  # noqa: E402

WORDS = ("market valuation growth margin revenue capital equity discount terminal cash "
         "flow model analyst forecast pricing demand supply startup founder product "
         "customer channel retention churn funnel budget strategy merger acquisition "
         "board report quarter annual ratio leverage interest coupon bond yield spread "
         "risk premium beta portfolio index sector consumer brand loyalty segment").split()


def article(start: int, n: int) -> list[str]:
    """n lines of a made-up article, each line different (line numbers start..start+n)."""
    out = []
    for i in range(start, start + n):
        rng = np.random.default_rng(i)
        out.append(" ".join(rng.choice(WORDS, size=9)))
    return out


def pic(seed: int) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, 255, size=(108, 192)).astype(np.int16)


def make() -> TextGate:
    return TextGate(min_new_words=12, min_new_share=0.3, min_share_words=4, min_words=6,
                    big_change=0.30, line_seen=0.6)


class TokensTest(unittest.TestCase):
    def test_clock_times_and_ages_are_dropped(self):
        self.assertEqual(tokens("Sent 12:41 PM"), ["sent"])
        self.assertEqual(tokens("updated 5 min ago"), ["updated"])
        self.assertEqual(tokens("Meeting at 09:30:15"), ["meeting", "at"])

    def test_single_letters_and_short_numbers_are_dropped(self):
        self.assertEqual(tokens("a b 7 42 1999 Q3"), ["1999", "q3"])


class TextGateTest(unittest.TestCase):
    def test_a_new_window_is_always_looked_at(self):
        g = make()
        d = g.decide("w1", lines=article(0, 20))
        self.assertTrue(d.look)
        self.assertEqual(d.why, "new window")

    def test_the_same_text_is_skipped(self):
        g = make()
        g.record("w1", lines=article(0, 20), thumb=pic(1))
        d = g.decide("w1", lines=article(0, 20), thumb=pic(1))
        self.assertFalse(d.look)
        self.assertEqual(d.why, "same text")

    def test_a_clock_or_cursor_is_not_new_text(self):
        g = make()
        base = article(0, 20)
        g.record("w1", lines=base + ["Inbox 12:41 PM"], thumb=pic(1))
        d = g.decide("w1", lines=base + ["Inbox 12:42 PM"], thumb=pic(1))
        self.assertFalse(d.look)

    def test_scrolling_a_few_lines_is_skipped(self):
        g = make()
        g.record("w1", lines=article(0, 30))
        d = g.decide("w1", lines=article(1, 30))      # one new line at the bottom
        self.assertFalse(d.look)
        self.assertEqual(d.new_words, 9)

    def test_a_new_screenful_of_an_article_is_looked_at(self):
        g = make()
        g.record("w1", lines=article(0, 30))
        d = g.decide("w1", lines=article(25, 30))     # scrolled most of a page
        self.assertTrue(d.look)
        self.assertGreaterEqual(d.new_words, 12)

    def test_slow_scrolling_adds_up_to_a_look(self):
        # The text at the last paid look is kept, so small scrolls add up.
        g = make()
        g.record("w1", lines=article(0, 30))
        looked_at = None
        for step in range(1, 10):
            d = g.decide("w1", lines=article(step, 30))
            if d.look:
                looked_at = step
                break
        self.assertEqual(looked_at, 2)               # 2 new lines = 18 new words

    def test_scrolling_back_to_text_already_seen_is_skipped(self):
        g = make()
        g.record("w1", lines=article(0, 30))
        g.record("w1", lines=article(30, 30))        # he read on, and it was looked at
        d = g.decide("w1", lines=article(0, 30), thumb=pic(5))
        self.assertFalse(d.look)

    def test_ocr_jitter_on_one_word_doesnt_count(self):
        g = make()
        lines = article(0, 20)
        g.record("w1", lines=lines)
        jittered = list(lines)
        words = jittered[3].split()
        words[4] = words[4][:-1] + "x"               # one misread character
        jittered[3] = " ".join(words)
        self.assertFalse(g.decide("w1", lines=jittered).look)

    def test_a_short_window_with_a_real_change_is_looked_at(self):
        g = make()
        g.record("w1", lines=["Reply to Priya", "Thanks for the deck review"])
        d = g.decide("w1", lines=["Reply to Priya", "Thanks for the deck review",
                                  "Moving the board meeting to Friday"])
        self.assertTrue(d.look)                      # 6 new words of 15, a big share

    def test_little_text_lets_the_pixels_decide(self):
        g = make()
        g.record("w1", lines=["Photos"], thumb=pic(1))
        d = g.decide("w1", lines=["Photos"], thumb=pic(2))
        self.assertTrue(d.look)
        self.assertEqual(d.why, "little text")

    def test_same_words_but_a_big_picture_change_is_looked_at(self):
        g = make()
        lines = article(0, 20)
        g.record("w1", lines=lines, thumb=pic(1))
        d = g.decide("w1", lines=lines, thumb=pic(2))   # a chart redrawn, same labels
        self.assertTrue(d.look)
        self.assertEqual(d.why, "big picture change")

    def test_no_ocr_means_no_text_check(self):
        g = make()
        g.record("w1", lines=None)
        d = g.decide("w1", lines=None)
        self.assertTrue(d.look)
        self.assertEqual(d.why, "no text check")

    def test_excel_cells_decide_when_known(self):
        g = make()
        g.record("xl", lines=article(0, 10), excel="fp1")
        moved = article(0, 10) + ["D7 =SUM(D2:D6) quarterly revenue growth by segment"]
        d = g.decide("xl", lines=moved, excel="fp1")    # only the selection moved
        self.assertFalse(d.look)
        self.assertEqual(d.why, "excel cells same")
        d = g.decide("xl", lines=article(0, 10), excel="fp2")
        self.assertTrue(d.look)
        self.assertEqual(d.why, "excel cells changed")

    def test_excel_scrolling_back_to_a_seen_part_is_skipped(self):
        g = make()
        g.record("xl", lines=None, excel="top")
        g.record("xl", lines=None, excel="bottom")
        self.assertFalse(g.decide("xl", lines=None, excel="top").look)

    def test_excel_busy_falls_back_to_text(self):
        g = make()
        g.record("xl", lines=article(0, 10), excel="fp1")
        d = g.decide("xl", lines=article(0, 10), excel=None)    # Excel didn't answer
        self.assertFalse(d.look)
        self.assertEqual(d.why, "same text")

    def test_windows_are_remembered_separately_and_bounded(self):
        g = make()
        for i in range(TextGate.WINDOWS_MAX + 3):
            g.record(f"w{i}", lines=article(i, 5))
        self.assertFalse(g.knows("w0"))
        self.assertTrue(g.knows(f"w{TextGate.WINDOWS_MAX + 2}"))
        self.assertEqual(g.decide("w0", lines=article(0, 5)).why, "new window")

    def test_stats_and_summary_hold_counts_only(self):
        g = make()
        secret = ["quarterly plan for Acme and its board review"] + article(0, 3)
        g.decide("w1", lines=secret)
        g.record("w1", lines=secret)
        g.decide("w1", lines=secret)
        s = g.summary()
        self.assertIn("1 looks, 1 skipped", s)
        self.assertNotIn("acme", s.lower())


class FakeRange:
    def __init__(self, address, formula, value):
        self.Address, self.Formula, self.Value2 = address, formula, value


class FakeExcel:
    def __init__(self, hwnd=100):
        self.Hwnd = hwnd
        self.ActiveWorkbook = type("WB", (), {"FullName": "C:\\m\\model.xlsx"})()
        sheet = type("WS", (), {})()
        sheet.Name = "Valuation"
        sheet.UsedRange = FakeRange("$A$1:$H$40", None, None)
        self.ActiveSheet = sheet
        self.ActiveWindow = type("W", (), {})()
        self.ActiveWindow.Hwnd = hwnd
        self.ActiveWindow.VisibleRange = FakeRange("$A$1:$H$30", (("=B2*2", "x"),), ((4.0, "x"),))


class ExcelFingerprintTest(unittest.TestCase):
    def test_same_cells_same_print(self):
        a, b = FakeExcel(), FakeExcel()
        self.assertEqual(excel_fingerprint(100, excel=a), excel_fingerprint(100, excel=b))

    def test_a_changed_cell_changes_the_print(self):
        a, b = FakeExcel(), FakeExcel()
        b.ActiveWindow.VisibleRange = FakeRange("$A$1:$H$30", (("=B2*3", "x"),), ((6.0, "x"),))
        self.assertNotEqual(excel_fingerprint(100, excel=a), excel_fingerprint(100, excel=b))

    def test_scrolling_changes_the_print(self):
        a, b = FakeExcel(), FakeExcel()
        b.ActiveWindow.VisibleRange = FakeRange("$A$31:$H$60", (("=B2*2", "x"),), ((4.0, "x"),))
        self.assertNotEqual(excel_fingerprint(100, excel=a), excel_fingerprint(100, excel=b))

    def test_another_excel_window_gives_none(self):
        self.assertIsNone(excel_fingerprint(999, excel=FakeExcel(hwnd=100)))

    def test_busy_excel_gives_none(self):
        class Busy:
            Hwnd = 100

            @property
            def ActiveWorkbook(self):
                raise OSError(-2147418111, "Call was rejected by callee.")
        self.assertIsNone(excel_fingerprint(100, excel=Busy()))

    def test_the_print_holds_no_cell_text(self):
        fp = excel_fingerprint(100, excel=FakeExcel())
        self.assertRegex(fp, r"^[0-9a-f]{32}$")


class PacerAdditionsTest(unittest.TestCase):
    def make(self, busy_input_s=10.0):
        return Pacer(settle_s=3.0, min_gap_s=15.0, busy_every_s=60.0, changed_fraction=0.04,
                     max_looks_per_minute=4, busy_input_s=busy_input_s)

    def test_busy_looks_need_him_at_the_pc(self):
        p = self.make()
        p.step(key="w", thumb=pic(0), now=0.0)
        p.looked(pic(0), 4.0)
        reasons = []
        for i in range(1, 300):                     # the screen streams by itself
            t = 4.0 + i * 0.5
            r = p.step(key="w", thumb=pic(i), now=t, idle=t)     # he hasn't touched it
            if r:
                reasons.append(r)
        self.assertEqual(reasons, [])

    def test_busy_looks_still_happen_while_he_types(self):
        p = self.make()
        p.step(key="w", thumb=pic(0), now=0.0)
        p.looked(pic(0), 4.0)
        got = None
        for i in range(1, 300):
            t = 4.0 + i * 0.5
            r = p.step(key="w", thumb=pic(i), now=t, idle=0.3)
            if r:
                got = (r, t)
                break
        self.assertEqual(got[0], "busy")
        self.assertAlmostEqual(got[1], 64.5, delta=0.6)

    def test_the_old_rule_holds_without_idle(self):
        p = self.make(busy_input_s=None)
        p.step(key="w", thumb=pic(0), now=0.0)
        p.looked(pic(0), 4.0)
        got = None
        for i in range(1, 300):
            t = 4.0 + i * 0.5
            r = p.step(key="w", thumb=pic(i), now=t, idle=999.0)
            if r:
                got = r
                break
        self.assertEqual(got, "busy")

    def test_a_skip_is_not_a_look(self):
        p = self.make()
        a, b = pic(1), pic(2)
        p.step(key="w", thumb=a, now=0.0)
        self.assertEqual(p.step(key="w", thumb=a, now=3.5), "new window")
        p.looked(a, 3.5)
        p.step(key="w", thumb=b, now=20.0)
        self.assertEqual(p.step(key="w", thumb=b, now=23.5), "settled")
        p.skipped(b, 23.5)
        self.assertFalse(p.dirty)
        self.assertIs(p.looked_thumb, b)
        self.assertIsNone(p.step(key="w", thumb=b, now=30.0))   # not offered again
        c = pic(3)                                             # a real change later
        p.step(key="w", thumb=c, now=31.0)
        # the skip didn't start the gap: 15 s after the look at 3.5 has long passed
        self.assertEqual(p.step(key="w", thumb=c, now=34.5), "settled")
        self.assertEqual(len(p._looks), 1)


if __name__ == "__main__":
    unittest.main()
