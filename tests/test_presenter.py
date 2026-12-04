"""Presenter mode (presenter.py): finding a share from made-up window lists, the switch,
the panel while presenting, and the pointer's bubble (also the tour's Next and Stop).
Qt runs offscreen; the Windows calls of the pointer are replaced, so no real window is
touched and no picture is taken."""
import logging
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError as _qt_err:      # e.g. a missing system library (libEGL) on Linux
    raise unittest.SkipTest(f"Qt widgets can't be loaded here: {_qt_err}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtGui import QAction, QFont, QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

from secondbrain import config, spotlight  # noqa: E402
from secondbrain.panel import VEILS, Bus, Panel, presenter_style  # noqa: E402
from secondbrain.presenter import AutoSwitch, Presenter, Win, find_share  # noqa: E402

app = QApplication.instance() or QApplication([])


def setUpModule():
    logging.disable(logging.CRITICAL)


def tearDownModule():
    logging.disable(logging.NOTSET)


# --- finding a share ---------------------------------------------------------------------------

EVERYDAY = [Win("chrome.exe", "Chrome_WidgetWin_1", "Inbox - Gmail - Google Chrome"),
            Win("zoom.exe", "ZPContentViewWndClass", "Zoom Meeting"),
            Win("ms-teams.exe", "TeamsWebView", "Chat | Priya | Microsoft Teams"),
            Win("excel.exe", "XLMAIN", "DCF.xlsx - Excel")]


class FindShareTest(unittest.TestCase):
    def test_nothing_shared(self):
        self.assertIsNone(find_share(EVERYDAY))
        self.assertIsNone(find_share([]))

    def test_zoom(self):
        self.assertEqual(find_share(EVERYDAY + [Win("zoom.exe", "ZPFloatToolbarClass", "")]),
                         "Zoom")
        self.assertEqual(find_share([Win("zoom.exe", "Other", "You are screen sharing")]),
                         "Zoom")

    def test_teams(self):
        self.assertEqual(find_share([Win("ms-teams.exe", "TeamsWebView",
                                         "Sharing control bar | Microsoft Teams")]), "Teams")

    def test_meet_in_a_browser_and_firefox(self):
        self.assertEqual(find_share([Win("brave.exe", "Chrome_WidgetWin_1",
                                         "meet.google.com is sharing your screen.")]),
                         "the browser")
        self.assertEqual(find_share([Win("msedge.exe", "Chrome_WidgetWin_1",
                                         "teams.microsoft.com is sharing a window.")]),
                         "the browser")
        self.assertEqual(find_share([Win("firefox.exe", "MozillaDialogClass",
                                         "Firefox - Sharing Indicator")]), "the browser")

    def test_a_page_about_sharing_is_not_a_share(self):
        # Found by this test: a tab's title is the browser window's title, so searching
        # the web for this phrase turned presenter mode on.
        for title in ("Is sharing your screen safe? - Google Search - Brave",
                      "Why Zoom is sharing your screen data - Google Chrome",
                      "what happens when someone is sharing your screen - Bing"):
            self.assertIsNone(find_share([Win("brave.exe", "Chrome_WidgetWin_1", title)]),
                              title)

    def test_the_right_words_in_another_app_are_not_a_share(self):
        self.assertIsNone(find_share([Win("notepad.exe", "Notepad", "you are sharing.txt"),
                                      Win("excel.exe", "XLMAIN", "ZPFloatToolbarClass")]))

    def test_extra_titles_any_app_and_a_bad_pattern_is_skipped(self):
        wins = [Win("webex.exe", "X", "Webex: You're presenting")]
        self.assertIsNone(find_share(wins))
        self.assertEqual(find_share(wins, ["(unclosed", r"you're presenting"]), "webex.exe")


class AutoSwitchTest(unittest.TestCase):
    def test_a_share_turns_it_on_and_off(self):
        s = AutoSwitch(end_after_s=6)
        self.assertTrue(s.observe(True, 0))
        self.assertIsNone(s.observe(True, 2))
        self.assertIsNone(s.observe(False, 4))          # gone for a moment
        self.assertIsNone(s.observe(True, 6))           # back: the clock starts again
        self.assertIsNone(s.observe(False, 8))
        self.assertIsNone(s.observe(False, 13))
        self.assertFalse(s.observe(False, 14))
        self.assertFalse(s.on)
        self.assertIsNone(s.observe(False, 30))

    def test_what_he_turned_on_stays_on(self):
        s = AutoSwitch(end_after_s=6)
        self.assertTrue(s.manual(True))
        self.assertIsNone(s.observe(True, 0))           # already on
        self.assertIsNone(s.observe(False, 2))
        self.assertIsNone(s.observe(False, 20))
        self.assertTrue(s.on)

    def test_turned_off_during_a_share_holds_until_that_share_ends(self):
        s = AutoSwitch(end_after_s=6)
        self.assertTrue(s.observe(True, 0))
        self.assertFalse(s.manual(False))
        self.assertIsNone(s.observe(True, 2))
        self.assertIsNone(s.observe(False, 3))          # a flicker
        self.assertIsNone(s.observe(True, 4))
        self.assertFalse(s.on)
        self.assertIsNone(s.observe(False, 10))
        self.assertIsNone(s.observe(False, 17))         # that share ended
        self.assertTrue(s.observe(True, 30))            # the next one turns it on

    def test_manual_none_switches(self):
        s = AutoSwitch()
        self.assertTrue(s.manual(None))
        self.assertFalse(s.manual(None))


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class PresenterTest(unittest.TestCase):
    def setUp(self):
        self.cfg = config.load(Path("does-not-exist.toml"))
        self.applied = []
        self.wins = []
        self.clock = FakeClock()
        self.p = Presenter(self.cfg, lambda on, why: self.applied.append((on, why)),
                           windows=self.list_windows, clock=self.clock)
        self.listed = 0

    def list_windows(self):
        self.listed += 1
        if isinstance(self.wins, Exception):
            raise self.wins
        return self.wins

    def test_set_by_voice_and_tray(self):
        self.assertTrue(self.p.set("on"))
        self.assertTrue(self.p.set("ON "))             # no change: applied once
        self.assertFalse(self.p.set("off"))
        self.assertTrue(self.p.set(""))                 # switch
        self.assertFalse(self.p.set("presenter mode"))  # not on or off: switch
        self.assertEqual(self.applied, [(True, "asked"), (False, "asked"), (True, "asked"),
                                        (False, "asked")])

    def test_poll_follows_the_share(self):
        self.wins = [Win("zoom.exe", "ZPFloatToolbarClass", "")]
        self.p.poll()
        self.assertEqual(self.p.app_sharing, "Zoom")
        self.wins = []
        self.clock.t = 3
        self.p.poll()
        self.clock.t = 10
        self.p.poll()
        self.assertEqual(self.applied, [(True, "share found"), (False, "share ended")])
        self.assertIsNone(self.p.app_sharing)

    def test_no_auto_detect_reads_no_windows(self):
        self.cfg["presenter"]["auto_detect"] = False
        self.p.poll()
        self.assertEqual(self.listed, 0)

    def test_a_failed_read_changes_nothing(self):
        self.p.set("on")
        self.wins = OSError("EnumWindows failed")
        with self.assertLogs("secondbrain.presenter", "ERROR") as logs:
            logging.disable(logging.NOTSET)
            try:
                self.p.poll()
                self.p.poll()                           # logged once, not every poll
            finally:
                logging.disable(logging.CRITICAL)
        self.assertEqual(len(logs.records), 1)
        self.assertTrue(self.p.on)
        self.assertEqual(self.applied, [(True, "asked")])


# --- the panel while presenting ------------------------------------------------------------------

def card(cid, kind, **over):
    data = {"id": cid, "kind": kind, "feedback": True, "ts": time.time(),
            "headline": f"Headline of {cid}", "points": [f"**Point** of {cid}"]}
    data.update(over)
    return data


QUOTE = "Terminal growth should not beat the economy's long run growth."
HITS = [{"title": "Why terminal growth decides a DCF", "topic": "Valuation", "date":
         "2026-11-18", "path": "x.md", "snippet": "cap **terminal growth** at GDP"}]


class PanelPresenterTest(unittest.TestCase):
    def setUp(self):
        self.cfg = config.load(Path("does-not-exist.toml"))
        self.cfg["panel"]["fold_older"] = False
        self.panel = Panel(self.cfg, Bus())
        for data in (card("fix", "fix", quote=QUOTE, source_title="Mint, 18 Nov"),
                     card("link", "link", quote=QUOTE, source_title="Damodaran"),
                     card("search", "search", points=[], hits=HITS),
                     card("heard", "heard", points=["what is a good wacc"]),
                     card("noted", "noted", headline="Call Zara about the margin"),
                     card("review", "review", headline="Today: 3 h in Excel")):
            self.panel.add_card(data)
        self.cards = {c.data["id"]: c for c in self.panel._order}

    def tearDown(self):
        self.panel.deleteLater()
        app.processEvents()

    def labels(self, c):
        return [w.text() for w in c.findChildren(QLabel) if w.isVisibleTo(c)]

    def test_quotes_hits_and_feedback_hide(self):
        self.panel.set_presenter(True)
        for cid in ("fix", "link"):
            text = " ".join(self.labels(self.cards[cid]))
            self.assertNotIn("Terminal growth should not", text, cid)
            self.assertNotIn("From:", text, cid)
            self.assertIn(f"Headline of {cid}", text)
            self.assertIn(f"of {cid}", text)            # the points stay
        visible = [b.text() for b in self.cards["fix"].findChildren(QPushButton)
                   if b.isVisibleTo(self.cards["fix"])]
        self.assertNotIn("Useful", visible)

    def test_private_cards_are_a_title_only(self):
        self.panel.set_presenter(True)
        for cid in ("search", "heard", "noted", "review"):
            c = self.cards[cid]
            self.assertTrue(c.body.isHidden(), cid)
            self.assertFalse(c.mini.isHidden(), cid)
            self.assertEqual(c.mini.text(), VEILS.get(cid, "Hidden while you present"))
            self.assertNotIn(f"Headline of {cid}", " ".join(self.labels(c)))
        self.assertNotIn("Zara", " ".join(self.labels(self.cards["noted"])))
        self.assertNotIn("terminal growth", " ".join(self.labels(self.cards["search"])))

    def test_better_message_prompt_and_recall_hide_whatever_the_config_says(self):
        # Check M2 (2026-12-04): hidden in code, not only by the default private_kinds list.
        self.cfg["presenter"]["private_kinds"] = []
        panel = Panel(self.cfg, Bus())
        try:
            for kind in ("better", "better_msg", "recall"):
                panel.add_card(card("x_" + kind, kind, headline="His draft text " + kind))
            panel.set_presenter(True)
            for c in panel._order:
                self.assertTrue(c.body.isHidden(), c.data["kind"])
                self.assertNotIn("His draft text", " ".join(self.labels(c)))
            self.assertFalse(panel._is_private({"kind": "fix"}))
        finally:
            panel.deleteLater()
            app.processEvents()

    def test_each_private_kind_says_what_is_hidden(self):
        for kind in ("heard", "search", "noted", "review", "jot", "journal", "better"):
            self.assertIn(kind, self.cfg.presenter.private_kinds)
            self.assertIn(kind, VEILS)
            self.assertIn(kind, spotlight.PRIVATE_IN_BUBBLE)

    def test_folding_a_private_card_keeps_it_veiled(self):
        self.panel.set_presenter(True)
        c = self.cards["noted"]
        c.set_folded(True, by_hand=True)
        c.set_folded(False, by_hand=True)
        self.assertTrue(c.body.isHidden())
        self.assertNotIn("Zara", c.mini.text())

    def test_badge_text_size_and_back(self):
        self.panel.spend.setText("Rs 3.40 of Rs 200 today")
        self.panel.set_presenter(True)
        self.assertFalse(self.panel.badge.isHidden())
        self.assertTrue(self.panel.spend.isHidden())
        self.assertIn(presenter_style(float(self.cfg.presenter.scale)),
                      self.panel.styleSheet())
        self.panel.set_presenter(False)
        self.assertTrue(self.panel.badge.isHidden())
        self.assertFalse(self.panel.spend.isHidden())
        self.assertNotIn(presenter_style(float(self.cfg.presenter.scale)),
                         self.panel.styleSheet())
        self.assertIn("Terminal growth should not", " ".join(self.labels(self.cards["fix"])))
        c = self.cards["noted"]
        self.assertFalse(c.body.isHidden())
        self.assertEqual(c.mini.text(), "Call Zara about the margin")

    def test_a_card_that_arrives_while_presenting(self):
        self.panel.set_presenter(True)
        self.panel.add_card(card("heard2", "heard", points=["my salary is"]))
        self.panel.add_card(card("fix2", "fix", quote=QUOTE))
        new = {c.data["id"]: c for c in self.panel._order}
        self.assertTrue(new["heard2"].body.isHidden())
        self.assertNotIn("my salary", " ".join(self.labels(new["heard2"])))
        self.assertNotIn("Terminal growth should not", " ".join(self.labels(new["fix2"])))

    def test_tray_switch_follows_without_echo(self):
        action = QAction("Presenter mode")
        action.setCheckable(True)
        echoed = []
        action.toggled.connect(echoed.append)
        self.panel.presenter_action = action
        self.panel.set_presenter(True)
        self.assertTrue(action.isChecked())
        self.assertEqual(echoed, [])

    def test_never_wider_than_set_while_presenting(self):
        self.panel.set_status("watching", "Watching Excel" + " and more" * 20)
        self.panel.set_paused(True)
        self.panel.add_card(card("long", "fix", headline="Terminal growth of 6% beats the "
                                 "economy's long run growth" + " and more" * 10,
                                 where="Screen 1 · Excel · DCF_Reliance_FY26_final.xlsx",
                                 action={"kind": "excel_set", "label": "Set C4",
                                         "workbook": "x", "sheet": "Assumptions",
                                         "cell": "C4", "value": "4%"}, target=(1, 2, 3, 4)))
        self.panel.set_presenter(True)
        self.assertLessEqual(self.panel.minimumSizeHint().width(), int(self.cfg.panel.width))
        self.cfg["presenter"]["scale"] = 2.0            # the largest presenter_style allows
        self.panel._apply_look(glass=self.panel._glass)
        self.assertLessEqual(self.panel.minimumSizeHint().width(), int(self.cfg.panel.width))

    def test_presenter_mode_never_takes_the_keyboard(self):
        from PySide6.QtCore import Qt
        self.panel.set_presenter(True)
        self.assertTrue(self.panel.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
        for b in self.panel.findChildren(QPushButton):
            self.assertEqual(b.focusPolicy(), Qt.FocusPolicy.NoFocus)


# --- the pointer's bubble ------------------------------------------------------------------------

def screen_mon():
    g = QGuiApplication.primaryScreen().geometry()
    rect = (g.left(), g.top(), g.left() + g.width(), g.top() + g.height())
    return {"rect": rect, "work": rect, "device": QGuiApplication.primaryScreen().name(),
            "number": 1, "handle": 1}


class SpotlightTest(unittest.TestCase):
    def setUp(self):
        self.cfg = config.load(Path("does-not-exist.toml"))
        self.patches = [mock.patch.object(spotlight, "_no_focus"),
                        mock.patch.object(spotlight.winapi, "frosted_glass"),
                        mock.patch.object(spotlight.winapi, "keep_on_top")]
        for p in self.patches:
            p.start()
        self.spot = spotlight.Spotlight(self.cfg, QFont())
        self.mon = screen_mon()

    def tearDown(self):
        self.spot.hide()
        for p in self.patches:
            p.stop()
        self.spot.ring.deleteLater()
        self.spot.bubble.deleteLater()
        app.processEvents()

    def show(self, data, **kw):
        ok = self.spot.show_for(data, self.mon, **kw)
        # The last card's widgets are deleted later; let that happen before looking.
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        return ok

    def labels(self):
        return [w for w in self.spot.bubble.findChildren(QLabel)
                if w.isVisibleTo(self.spot.bubble)]

    def bubble_text(self):
        return [w.text() for w in self.labels()]

    def buttons(self):
        return {b.text(): b for b in self.spot.bubble.findChildren(QPushButton)}

    def test_a_link_cards_line_hides_while_presenting(self):
        data = card("link", "link", target=(100, 100, 200, 130), quote=QUOTE)
        self.assertTrue(self.show(data))
        self.assertIn("point", [w.objectName() for w in self.labels()])   # shown
        self.spot.hide()
        self.spot.presenter = True
        self.assertTrue(self.show(data))
        self.assertNotIn("point", [w.objectName() for w in self.labels()])
        text = " ".join(self.bubble_text())
        self.assertIn("Headline of link", text)
        self.assertNotIn("Terminal growth should not", text)

    def test_noted_review_and_search_lines_hide_too(self):
        self.spot.presenter = True
        for kind in ("noted", "review", "search", "heard", "saved"):
            self.assertTrue(self.show(card(kind, kind, target=(100, 100, 200, 130),
                                           points=[f"secret line {kind}"])))
            self.assertNotIn(f"secret line {kind}", " ".join(self.bubble_text()), kind)
            self.assertEqual(len(self.buttons()), 1, kind)          # Dismiss only

    def test_tour_bubble_next_and_stop(self):
        nexts, stops, closed = [], [], []
        self.spot.tour_next.connect(lambda: nexts.append(1))
        self.spot.tour_stop.connect(lambda: stops.append(1))
        self.spot.closed.connect(lambda: closed.append(1))
        self.spot.presenter = True                  # the tour's own line still shows
        data = {"id": "t1", "kind": "tour", "tour": True, "headline": "WACC",
                "points": ["Cash flows are discounted at **9.5%** a year"],
                "cell": "DCF!B6", "step": "3 of 8", "target": (100, 100, 164, 120)}
        self.assertTrue(self.show(data, seconds=14))
        text = " ".join(self.bubble_text())
        for want in ("3 of 8", "WACC", "DCF!B6", "9.5%"):
            self.assertIn(want, text)
        self.assertEqual(self.spot.bubble.width(), spotlight.TOUR_W)
        self.assertGreaterEqual(self.spot.bubble.height(),
                                self.spot.bubble.frame.minimumSizeHint().height())
        b = self.buttons()
        self.assertEqual(set(b), {"Next", "Stop"})
        b["Next"].click()
        self.assertEqual(nexts, [1])
        self.assertTrue(self.spot.visible)          # Next keeps it up until the next stop
        b["Stop"].click()
        self.assertEqual(stops, [1])
        self.assertFalse(self.spot.visible)
        self.assertEqual(closed, [1])
        self.assertEqual(self.spot._timer.isActive(), False)

    def test_the_ordinary_bubble_is_unchanged(self):
        data = card("fix", "fix", target=(100, 100, 200, 130),
                    action={"kind": "copy", "label": "Copy", "text": "t"})
        self.assertTrue(self.show(data))
        self.assertEqual(set(self.buttons()), {"Copy", "Dismiss"})
        self.assertEqual(self.spot.bubble.width(), spotlight.BUBBLE_W)

    def test_no_screen_or_no_target(self):
        self.assertFalse(self.spot.show_for(card("fix", "fix"), self.mon))
        far = dict(self.mon, rect=(99999, 99999, 100100, 100100), device="none")
        self.assertFalse(self.spot.show_for(card("fix", "fix", target=(1, 1, 5, 5)), far))


if __name__ == "__main__":
    unittest.main()
