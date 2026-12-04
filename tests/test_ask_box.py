"""Design note: the Ask box "quickly goes away"; it should stay until he presses
Enter, have a clear Enter button, show loading until the reply, and answers may use a few
text styles and emoji "without overdoing it".

A fake Claude only: no network, no key, no real screen, temp folders. Qt offscreen."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError as _qt_err:      # e.g. a missing system library (libEGL) on Linux
    raise unittest.SkipTest(f"Qt widgets can't be loaded here: {_qt_err}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QFont, QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from secondbrain import brain as brain_mod  # noqa: E402
from secondbrain import config, marks, winapi  # noqa: E402
from secondbrain.panel import Bus, Card, Panel  # noqa: E402
from secondbrain.search import SearchBox  # noqa: E402
from test_cost import Base, card, reply  # noqa: E402

app = QApplication.instance() or QApplication([])


class _ZeroDLL:
    """Off Windows only: every window function answers 0 ("not done") instead of raising,
    so the box and panel logic (rules 41 and 42) runs offscreen in a cloud chat too. On
    Windows the real functions are used, as before."""

    def __getattr__(self, name):
        return lambda *a, **k: 0


_PATCHES = []
if sys.platform != "win32":
    _PATCHES = [mock.patch.object(winapi, "user32", _ZeroDLL()),
                mock.patch.object(winapi, "foreground", lambda: None),
                mock.patch.object(winapi, "in_screen_shares", lambda *a, **k: True),
                mock.patch.object(winapi, "make_companion", lambda *a, **k: []),
                mock.patch.object(winapi, "frosted_glass", lambda *a, **k: False),
                mock.patch.object(winapi, "keep_on_top", lambda *a, **k: None),
                mock.patch.object(winapi, "window_rect", lambda *a, **k: None),
                mock.patch.object(winapi, "set_window_rect", lambda *a, **k: None)]


def setUpModule():
    for p in _PATCHES:
        p.start()


TIP, WARN = chr(0x1F4A1), chr(0x26A0) + chr(0xFE0F)


class OtherWindow:
    hwnd, pid = 4242, -1


def click_away(box, to=None):
    """What Qt does when he clicks another window."""
    box.isActiveWindow = lambda: False
    with mock.patch.object(winapi, "foreground", lambda: to):
        box.changeEvent(QEvent(QEvent.Type.ActivationChange))
    del box.isActiveWindow


class BoxStaysTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(winapi, "foreground", lambda: None)
        p.start()
        self.addCleanup(p.stop)
        self.box = SearchBox(QFont(), "ask")
        self.sent = []
        self.box.search.connect(self.sent.append)
        self.box.open_at(0, 0, 400)
        self.addCleanup(self.box.hide)

    def test_clicking_elsewhere_keeps_it_open_and_remembers_that_window(self):
        click_away(self.box, OtherWindow())
        self.assertTrue(self.box.isVisible())
        self.assertEqual(self.box._prev, 4242)

    def test_empty_enter_keeps_it_open(self):
        self.box.edit.setText("   ")
        self.box._go()
        self.assertTrue(self.box.isVisible())
        self.assertEqual(self.sent, [])

    def test_the_draft_survives_pressing_ask_again(self):
        self.box.edit.setText("half a quest")
        self.box.open_at(0, 0, 400)
        self.assertEqual(self.box.edit.text(), "half a quest")

    def test_the_send_button_sends_and_the_next_box_is_empty(self):
        self.assertIn("Send", self.box.send_btn.text())
        self.assertFalse(self.box.send_btn.isEnabled())
        self.box.edit.setText("what is a beta?")
        self.assertTrue(self.box.send_btn.isEnabled())
        self.box.send_btn.click()
        self.assertEqual(self.sent, ["what is a beta?"])
        self.assertFalse(self.box.isVisible())
        self.assertEqual(self.box.edit.text(), "")

    def test_the_x_and_esc_close_it(self):
        self.box.close_btn.click()
        self.assertFalse(self.box.isVisible())
        self.box.open_at(0, 0, 400)
        self.box.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape,
                                         Qt.KeyboardModifier.NoModifier))
        self.assertFalse(self.box.isVisible())
        self.assertEqual(self.sent, [])

    def test_the_notes_search_box_still_closes_by_itself(self):
        search = SearchBox(QFont(), "search")
        search.open_at(0, 0, 400)
        click_away(search)
        self.assertFalse(search.isVisible())
        self.assertIsNone(search.send_btn)


class PanelWaitingTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(winapi, "foreground", lambda: None)
        p.start()
        self.addCleanup(p.stop)
        self.cfg = config.load(Path("does-not-exist.toml"))
        self.bus = Bus()
        self.panel = Panel(self.cfg, self.bus)
        self.asked = []
        self.panel.ask_requested.connect(self.asked.append)

    def tearDown(self):
        self.panel.release()
        self.panel.deleteLater()
        app.processEvents()

    def send(self, text="why is beta 1.2 here?"):
        self.panel.open_ask()
        self.panel._ask_box.edit.setText(text)
        self.panel._ask_box._go()

    def test_loading_shows_from_send_until_the_reply(self):
        self.assertTrue(self.panel.waiting.isHidden())
        self.send()
        self.assertFalse(self.panel.waiting.isHidden())
        self.assertEqual(self.asked, ["why is beta 1.2 here?"])
        self.assertIn("Sent", self.panel.waiting_title.text())
        self.assertIn("why is beta 1.2 here?", self.panel.waiting_text.text())
        first = self.panel.waiting_title.text()
        self.panel._tick_waiting()
        self.assertNotEqual(self.panel.waiting_title.text(), first)     # it moves
        self.bus.ask_done.emit()
        self.assertTrue(self.panel.waiting.isHidden())
        self.assertFalse(self.panel._waiting_timer.isActive())

    def test_two_questions_wait_for_two_replies(self):
        self.send("first one")
        self.send("second one")
        self.assertIn("1 more", self.panel.waiting_text.text())
        self.bus.ask_done.emit()
        self.assertFalse(self.panel.waiting.isHidden())
        self.assertIn("second one", self.panel.waiting_text.text())
        self.bus.ask_done.emit()
        self.assertTrue(self.panel.waiting.isHidden())
        self.bus.ask_done.emit()                                        # a stray one is harmless
        self.assertTrue(self.panel.waiting.isHidden())

    def test_presenting_hides_the_question_and_closes_an_open_box(self):
        self.send("my private question")
        self.panel.open_ask()
        self.panel.set_presenter(True)
        self.assertFalse(self.panel._ask_box.isVisible())
        self.assertNotIn("private question", self.panel.waiting_text.text())

    def test_the_open_box_follows_the_panel_and_hides_with_it(self):
        self.panel.show()
        self.panel.open_ask()
        before = self.panel._ask_box.pos()
        self.panel.move(self.panel.x() + 200, self.panel.y() + 40)
        app.processEvents()
        moved = self.panel._ask_box.pos() - before
        self.assertEqual((moved.x(), moved.y()), (200, 40))
        self.panel.hide()
        app.processEvents()
        self.assertFalse(self.panel._ask_box.isVisible())

    def test_the_panel_keeps_the_open_box_above_itself(self):
        self.panel.show()
        self.panel.open_ask()
        raised = []
        with mock.patch.object(winapi, "keep_on_top", raised.append):
            self.panel._stay_on_top()
        self.assertEqual(raised[-1], self.panel._ask_box.hwnd)

    def test_a_note_gives_way_to_the_answer_he_is_waiting_for(self):
        self.panel.note_view.show()
        self.send()
        self.panel.add_card({"id": "a", "kind": "answer", "headline": "h", "points": ["p"]})
        self.assertTrue(self.panel.note_view.isHidden())

    def test_the_waiting_strip_never_widens_the_panel(self):
        self.send("w" * 400)
        self.panel.layout().invalidate()
        self.assertLessEqual(self.panel.minimumSizeHint().width(), int(self.cfg.panel.width))


class EveryTypedQuestionEndsTest(Base):
    """The loading must always end, and with something he can read."""

    def setUp(self):
        super().setUp()
        self.done = []
        self.brain.ask_done = lambda: self.done.append(len(self.cards))

    def run_jobs(self):
        """The brain's own job loop, once, without starting its thread."""
        self.brain._wake.set()
        self.brain.restore_status = self.brain._halt.set
        self.brain.run()

    def test_a_good_answer_then_done(self):
        self.claude.queues["answer"].append(reply(card(headline="x", points=["y"])))
        self.brain.ask("what is a beta?", typed=True)
        self.run_jobs()
        self.assertEqual(self.done, [1])                    # after the card, once

    def test_a_spoken_question_ends_no_loading(self):
        self.claude.queues["answer"].append(reply(card(headline="x", points=["y"])))
        self.brain.ask("what is a beta?")
        self.run_jobs()
        self.assertEqual(self.done, [])

    def test_a_crash_still_says_so(self):
        self.brain.answer = mock.Mock(side_effect=ValueError("boom"))
        self.brain.ask("what is a beta?", typed=True)
        with self.assertLogs("secondbrain.brain", level="ERROR"):
            self.run_jobs()
        self.assertEqual(self.done, [1])
        self.assertEqual(self.cards[-1]["headline"], "I couldn't answer that")

    def test_a_private_typed_question_gets_a_reply_and_is_not_sent(self):
        self.brain.answer("my card is 4111 1111 1111 1111, ok?", typed=True)
        self.assertEqual(self.claude.calls, [])
        self.assertIn("didn't send", self.cards[-1]["points"][0])
        self.assertNotIn("4111", str(self.cards[-1]))

    def test_a_connection_problem_gets_a_reply(self):
        def fail(*a, **kw):
            raise brain_mod.Stop("Can't reach Claude.", pause_s=60)
        self.brain._write_card = fail
        self.brain.answer("what is a beta?", typed=True)
        self.assertEqual(self.cards[-1]["kind"], "answer")
        self.assertIn("Can't reach Claude.", self.cards[-1]["points"][0])


class AnswerStyleTest(Base):
    def test_only_answers_are_told_they_may_use_styles(self):
        self.claude.queues["answer"].append(reply(card(headline="x", points=["y"])))
        self.brain.answer("what is a beta?", typed=True)
        sent = "\n".join(b.get("text", "")
                         for b in self.claude.calls[-1][1]["messages"][0]["content"])
        self.assertIn(brain_mod.ANSWER_STYLE, sent)
        self.assertNotIn("sub-heading", brain_mod.CARD_SYSTEM)

    def test_headings_do_not_use_up_the_eight_lines(self):
        points = ["## One"] + [f"line {i}" for i in range(5)] + ["## Two"] + \
                 [f"more {i}" for i in range(6)] + ["## Three"]
        self.claude.queues["answer"].append(reply(card(headline="x", points=points)))
        self.brain.answer("tell me everything", typed=True)
        got = self.cards[-1]["points"]
        self.assertEqual([p for p in got if p.startswith("## ")], ["## One", "## Two"])
        self.assertEqual(len([p for p in got if not p.startswith("## ")]), 8)
        self.assertFalse(got[-1].startswith("## "))

    def test_line_kinds(self):
        self.assertEqual(marks.line_kind("## Why it matters"), ("head", "", "Why it matters"))
        self.assertEqual(marks.line_kind("2. Open **WACC**"), ("step", "2", "Open **WACC**"))
        self.assertEqual(marks.line_kind(TIP + " Try this"), ("icon", TIP, "Try this"))
        self.assertEqual(marks.line_kind(WARN + " Careful"), ("icon", WARN, "Careful"))
        for plain in ("5.5% growth is high", "2025. was a good year", "#1 in India", "Beta"):
            self.assertEqual(marks.line_kind(plain), ("point", "", plain))

    def labels(self, kind, points):
        c = Card({"kind": kind, "headline": "h", "points": points})
        return {(w.objectName(), w.text()) for w in c.findChildren(QLabel)}

    def test_an_answer_card_shows_headings_steps_and_emoji(self):
        got = self.labels("answer", ["## Steps", "1. Do **this**", TIP + " A tip"])
        names = {n for n, _ in got}
        self.assertTrue({"subhead", "stepmark", "iconmark"} <= names)
        text = " ".join(t for _, t in got)
        self.assertNotIn("## ", text)
        self.assertNotIn("**", text)

    def test_other_cards_are_drawn_as_before(self):
        got = self.labels("check", ["## not a heading here"])
        self.assertNotIn("subhead", {n for n, _ in got})

    def test_model_text_is_still_escaped_in_every_style(self):
        got = self.labels("answer", ["## <img src=x>", "1. <a href=y>z</a>", TIP + " <b>b</b>"])
        text = " ".join(t for n, t in got if n in ("subhead", "point"))
        self.assertNotIn("<img", text)
        self.assertNotIn("<a ", text)
        self.assertNotIn("<b>", text)

    def test_the_pointer_bubble_skips_a_heading(self):
        self.assertEqual(marks.first_line(["## Title", "1. Open **C4**"]), "Open **C4**")
        self.assertEqual(marks.first_line(["## Only a title"]), "Only a title")


if __name__ == "__main__":
    unittest.main()


def tearDownModule():
    """Close and delete every window before Python exits. Without this, Qt can crash at exit
    on Linux (offscreen), after all tests passed."""
    for w in app.topLevelWidgets():
        w.close()
        w.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    for p in reversed(_PATCHES):
        p.stop()
