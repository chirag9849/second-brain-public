"""Design note: "it has again stopped giving me any ideas or suggestions when
I'm reading something on brave". He had moved the panel by hand; while it overlapped the
window he read, every look was skipped without a word in the log. Now our windows are
painted out of the picture and the look goes on; the panel learns where he put it; and
"move my second brain to my third monitor" works. Fakes only: no real screen."""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PIL import Image  # noqa: E402

from secondbrain import voice  # noqa: E402
from secondbrain.watcher import blank_out  # noqa: E402
from test_watcher_gate import Harness  # noqa: E402

FILL = (24, 28, 36)


class BlankOutTest(unittest.TestCase):
    def test_the_covered_part_is_painted_and_the_rest_kept(self):
        img = Image.new("RGB", (100, 50), "white")
        out = blank_out(img, (1000, 500, 1100, 550), [(1080, 500, 1200, 600)])
        self.assertEqual(out.getpixel((90, 10)), FILL)
        self.assertEqual(out.getpixel((70, 10)), (255, 255, 255))
        self.assertEqual(img.getpixel((90, 10)), (255, 255, 255))     # original untouched

    def test_a_shrunk_picture_is_painted_in_the_right_place(self):
        img = Image.new("RGB", (100, 50), "white")       # 200 x 100 real pixels, halved
        out = blank_out(img, (0, 0, 200, 100), [(100, 0, 200, 100)])
        self.assertEqual(out.getpixel((60, 25)), FILL)
        self.assertEqual(out.getpixel((40, 25)), (255, 255, 255))

    def test_a_window_elsewhere_changes_nothing(self):
        img = Image.new("RGB", (100, 50), "white")
        out = blank_out(img, (0, 0, 100, 50), [(500, 500, 600, 600)])
        self.assertEqual(list(out.getdata()), list(img.getdata()))


class CoveredLookTest(unittest.TestCase):
    def setUp(self):
        self.h = Harness()

    def tearDown(self):
        self.h.close()

    def test_a_look_goes_on_with_the_panel_over_the_window(self):
        self.h.w.own_rects = lambda: [(1490, 30, 1920, 710)]     # the panel, on top
        with self.assertLogs("secondbrain.watcher", level="INFO") as logs:
            self.h.tick()
        self.assertEqual(len(self.h.looks), 1)                   # used to be 0, forever
        img = self.h.looks[0].image
        # The window is 1600 wide on a 1920 screen: x 1490 to 1600 is under the panel.
        px = round(1550 * img.width / 1600)
        self.assertEqual(img.getpixel((px, round(300 * img.height / 900))), FILL)
        self.assertTrue(any("our panel covers part of" in m for m in logs.output))

    def test_status_changes_reach_the_log(self):
        with self.assertLogs("secondbrain.watcher", level="INFO") as logs:
            self.h.tick()
        self.assertTrue(any("watcher: Watching" in m for m in logs.output))


class ScreenRequestTest(unittest.TestCase):
    def test_his_words_name_the_screen(self):
        said = {
            "Shift my second brain to my third monitor.": 3,          # 2026-11-25 18:31
            "Move my second brain screen to my third monitor.": 3,    # 18:18
            "move second brain to screen 2": 2,
            "put the second brain on the first display": 1,
            "Move my second brain to the projector": 3,
        }
        for text, number in said.items():
            self.assertEqual(voice.screen_request(text), number, text)

    def test_other_sentences_are_not_moves(self):
        for text in ("Shift my second monitor thing to my third monitor. What?",
                     "what is on my third monitor", "open second brain", ""):
            self.assertEqual(voice.screen_request(text), 0, text)


class HomeScreenTest(unittest.TestCase):
    """The app's choice of screen, with a fake app around the real method."""

    def setUp(self):
        from secondbrain import app as app_mod
        self.app_mod = app_mod
        self.placed, self.cards = [], []
        screens = [{"number": 1, "handle": 11}, {"number": 2, "handle": 22},
                   {"number": 3, "handle": 33}]
        self.fake = SimpleNamespace(
            cfg=SimpleNamespace(panel=SimpleNamespace(screen=1), screens=SimpleNamespace(
                by_refresh=[144, 240, 60])),
            args=SimpleNamespace(demo=True, shot=None),          # demo: nothing written
            panel=SimpleNamespace(where=11, place=self.placed.append),
            bus=SimpleNamespace(card=SimpleNamespace(emit=self.cards.append)),
            _screens=screens, _hop_votes=5, SCREEN_FILE="panel_screen.json")
        self.fake._screen = lambda n: next((m for m in screens if m["number"] == n), None)
        self.fake._home_number = lambda: app_mod.Controller._home_number(self.fake)
        self.fake._read_chosen_screen = lambda: 0
        self.fake.set_home_screen = lambda n, move=True: app_mod.Controller.set_home_screen(
            self.fake, n, move=move)
        from unittest import mock
        self.patch = mock.patch.object(app_mod.winapi, "monitors", lambda by: screens)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()

    def test_config_screen_until_he_chooses(self):
        self.assertEqual(self.fake._home_number(), 1)

    def test_by_voice_the_panel_goes_there_and_it_becomes_home(self):
        self.assertTrue(self.fake.set_home_screen(3))
        self.assertEqual(self.fake._home_number(), 3)
        self.assertEqual(self.placed, [{"number": 3, "handle": 33}])
        self.assertEqual(self.fake._hop_votes, 0)

    def test_a_missing_screen_says_so(self):
        self.assertFalse(self.fake.set_home_screen(4))
        self.assertIn("no screen 4", self.cards[-1]["headline"])
        self.assertEqual(self.fake._home_number(), 1)

    def test_dragged_to_another_screen_becomes_home_without_moving_it(self):
        self.fake.panel.where = 33
        self.app_mod.Controller.on_moved_by_hand(self.fake)
        self.assertEqual(self.fake._home_number(), 3)
        self.assertEqual(self.placed, [])                        # left where he put it


if __name__ == "__main__":
    unittest.main()
