"""The game check, with a made-up process list and a fake clock. Reads nothing real."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secondbrain.games import GameCheck  # noqa: E402


class FakeSources:
    def __init__(self, procs=(), paths=None, files=(), fullscreen=False):
        self.procs = list(procs)
        self.paths = dict(paths or {})
        self.files = set(files)
        self.fullscreen = fullscreen
        self.path_reads = 0

    def list_procs(self):
        return list(self.procs)

    def path_of(self, pid):
        self.path_reads += 1
        return self.paths.get(pid)

    def has_file(self, folder, name):
        return (folder.lower(), name) in self.files

    def fullscreen_d3d(self):
        return self.fullscreen


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def make(src, **kw):
    clock = Clock()
    g = GameCheck(sources=src, clock=clock, interval_s=2.0, hold_s=10.0, **kw)
    return g, clock


class GameCheckTest(unittest.TestCase):
    def test_nothing_running_is_no_game(self):
        g, _ = make(FakeSources([(1, "brave.exe"), (2, "EXCEL.EXE")]))
        self.assertIsNone(g.current(2, "excel.exe"))

    def test_a_known_game_counts_even_in_the_background(self):
        g, _ = make(FakeSources([(1, "brave.exe"), (7, "cs2.exe")]))
        self.assertEqual(g.current(1, "brave.exe"), "Counter-Strike 2")

    def test_an_unreal_build_counts(self):
        g, _ = make(FakeSources([(9, "Stalker2-Win64-Shipping.exe")]))
        self.assertEqual(g.current(None, ""), "Stalker2")

    def test_a_helper_with_a_shipping_name_does_not(self):
        g, _ = make(FakeSources([(9, "CrashReportClient-Win64-Shipping.exe")]))
        self.assertIsNone(g.current(None, ""))

    def test_the_program_in_front_from_a_steam_library(self):
        src = FakeSources([(5, "Hades2.exe")],
                          paths={5: r"D:\SteamLibrary\steamapps\common\Hades II\Hades2.exe"})
        g, _ = make(src)
        self.assertEqual(g.current(5, "hades2.exe"), "Hades II")

    def test_wallpaper_engine_in_steamapps_is_never_a_game(self):
        src = FakeSources([(5, "wallpaper64.exe")], paths={
            5: r"C:\Program Files (x86)\Steam\steamapps\common\wallpaper_engine\wallpaper64.exe"})
        g, _ = make(src)
        self.assertIsNone(g.current(5, "wallpaper64.exe"))

    @unittest.skipUnless(sys.platform == "win32",
                         "folder is found with os.path.dirname, which needs Windows paths")
    def test_engine_files_next_to_the_program_in_front(self):
        src = FakeSources([(5, "Indie.exe")], paths={5: r"C:\path\to\Indie\Indie.exe"},
                          files={(r"c:\path\to\indie", "unityplayer.dll")})
        g, _ = make(src)
        self.assertEqual(g.current(5, "indie.exe"), "Indie")

    def test_full_screen_direct3d_counts_and_sticks_through_alt_tab(self):
        src = FakeSources([(5, "Something.exe"), (6, "brave.exe")],
                          paths={5: r"C:\Program Files\Something\Something.exe"},
                          fullscreen=True)
        g, clock = make(src)
        self.assertEqual(g.current(5, "something.exe"), "Something")
        src.fullscreen = False
        clock.t = 30.0                              # he alt-tabs to Brave; the game runs on
        self.assertEqual(g.current(6, "brave.exe"), "Something")
        src.procs = [(6, "brave.exe")]              # the game exits
        clock.t = 32.0
        self.assertEqual(g.current(6, "brave.exe"), "Something")    # within the hold
        clock.t = 43.0
        self.assertIsNone(g.current(6, "brave.exe"))

    def test_a_browser_in_full_screen_is_not_a_game(self):
        g, _ = make(FakeSources([(6, "brave.exe")], fullscreen=True))
        self.assertIsNone(g.current(6, "brave.exe"))

    def test_extra_and_never_settings(self):
        g, _ = make(FakeSources([(3, "mygame.exe"), (4, "cs2.exe")]),
                    extra=["MyGame"], never=["cs2"])
        self.assertEqual(g.current(3, "mygame.exe"), "MyGame")
        g2, _ = make(FakeSources([(4, "cs2.exe")]), never=["cs2.exe"])
        self.assertIsNone(g2.current(4, "cs2.exe"))

    def test_checks_at_most_every_interval_and_reads_a_path_once(self):
        src = FakeSources([(5, "Tool.exe")], paths={5: r"C:\Tools\Tool.exe"})
        g, clock = make(src)
        for i in range(20):
            clock.t = i * 0.5
            g.current(5, "tool.exe")
        self.assertEqual(src.path_reads, 1)

    def test_a_failing_process_list_keeps_the_last_answer(self):
        src = FakeSources([(7, "cs2.exe")])
        g, clock = make(src)
        self.assertEqual(g.current(None, ""), "Counter-Strike 2")

        def boom():
            raise OSError("access denied")
        src.list_procs = boom
        clock.t = 5.0
        with self.assertLogs("secondbrain.games", "WARNING"):
            self.assertEqual(g.current(None, ""), "Counter-Strike 2")


if __name__ == "__main__":
    unittest.main()
