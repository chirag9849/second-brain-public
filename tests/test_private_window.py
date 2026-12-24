"""A private browser window is never looked at, also on a page whose title doesn't say so.
Chrome and Brave title such a page like any other ("My report - Brave"), checked with
Chromium 2026-12-22. UI Automation is a fake here; no real window is read."""
import sys
import types
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from secondbrain import context  # noqa: E402
from test_watcher_gate import WIN, Harness  # noqa: E402

T = types.SimpleNamespace(WindowControl=1, PaneControl=2, ButtonControl=3, TabItemControl=4,
                          DocumentControl=5, EditControl=6)


class Ctl:
    def __init__(self, kind, name="", cls="", kids=()):
        self.ControlType, self.Name, self.ClassName, self._kids = kind, name, cls, list(kids)

    def GetChildren(self):
        return self._kids


def browser(name, button, *extra):
    bar = Ctl(T.PaneControl, kids=[*extra, Ctl(T.EditControl, "Address and search bar"),
                                   Ctl(T.ButtonControl, button, "AvatarToolbarButton")])
    page = Ctl(T.DocumentControl, "page", kids=[Ctl(T.ButtonControl, "Private", "AvatarX")])
    return Ctl(T.WindowControl, name, kids=[page, Ctl(T.PaneControl, kids=[bar])])


def fake(root):
    return types.SimpleNamespace(ControlType=T, ControlFromHandle=lambda hwnd: root)


class PrivateWindowTest(unittest.TestCase):
    def setUp(self):
        context._private.clear()
        self.addCleanup(context._private.clear)

    def ask(self, root):
        context._private.clear()
        return context.private_window(7, auto=fake(root))

    def test_the_marks(self):
        self.assertTrue(self.ask(browser("My report - Brave (Private)", "x")))
        self.assertTrue(self.ask(browser("My report - Google Chrome (Incognito)", "x")))
        self.assertTrue(self.ask(browser("My report - Brave", "Private")))
        self.assertTrue(self.ask(browser("My report - Google Chrome", "Incognito (2)")))

    def test_a_normal_window_is_not_private(self):
        tab = Ctl(T.TabItemControl, "Private")
        mark = Ctl(T.ButtonControl, "Private", "BookmarkButton")
        self.assertFalse(self.ask(browser("private equity primer - Brave", "You", tab, mark)))
        self.assertFalse(self.ask(browser("What incognito really does - Brave", "Profile 1")))

    def test_no_answer_is_asked_again(self):
        self.assertFalse(context.private_window(7, budget_s=-1, auto=fake(browser("a - Brave", "Private"))))
        self.assertTrue(context.private_window(7, auto=fake(browser("a - Brave", "Private"))))

    def test_the_watcher_takes_no_picture_of_one(self):
        h = Harness()
        self.addCleanup(h.close)
        h.win = replace(WIN, title="My health report - Brave", exe="brave.exe", hwnd=7)
        with mock.patch.object(context, "browser_url", lambda hwnd: "example.com/report"), \
                mock.patch.object(context, "private_window", lambda hwnd: hwnd == 7, create=True), \
                mock.patch("secondbrain.capture.grab", side_effect=AssertionError("picture")):
            h.tick(3)
        self.assertEqual(h.looks, [])
        self.assertEqual(h.status[-1], ("blocked", "Not looking: private window"))
        # the normal window next to it is looked at
        h.win = replace(h.win, hwnd=8)
        with mock.patch.object(context, "browser_url", lambda hwnd: "example.com/report"), \
                mock.patch.object(context, "private_window", lambda hwnd: hwnd == 7, create=True):
            h.tick(3)
        self.assertEqual(len(h.looks), 1)


if __name__ == "__main__":
    unittest.main()
