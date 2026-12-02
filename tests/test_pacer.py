"""When the watcher looks. Pure logic: a fake clock and made-up pictures."""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secondbrain.watcher import Pacer  # noqa: E402


def pic(seed: int) -> np.ndarray:
    """A small grey picture; different seeds differ everywhere."""
    return np.random.default_rng(seed).integers(0, 255, size=(108, 192)).astype(np.int16)


def nudge(p: np.ndarray, rows: int = 1) -> np.ndarray:
    """The same picture with a thin strip changed (a cursor, a clock)."""
    q = p.copy()
    q[:rows, :8] = 255 - q[:rows, :8]
    return q


def make() -> Pacer:
    return Pacer(settle_s=1.5, min_gap_s=6.0, busy_every_s=20.0,
                 changed_fraction=0.012, max_looks_per_minute=8)


class PacerTest(unittest.TestCase):
    def test_new_window_looks_once_it_is_still(self):
        p, a = make(), pic(1)
        self.assertIsNone(p.step(key="w1", thumb=a, now=0.0))
        self.assertIsNone(p.step(key="w1", thumb=a, now=1.0))
        self.assertEqual(p.step(key="w1", thumb=a, now=1.6), "new window")

    def test_no_second_look_at_an_unchanged_screen(self):
        p, a = make(), pic(1)
        p.step(key="w1", thumb=a, now=0.0)
        self.assertEqual(p.step(key="w1", thumb=a, now=2.0), "new window")
        p.looked(a, 2.0)
        for t in (3.0, 10.0, 60.0, 600.0):
            self.assertIsNone(p.step(key="w1", thumb=a, now=t))
        self.assertFalse(p.dirty)

    def test_cursor_blink_is_not_a_change(self):
        p, a = make(), pic(1)
        p.step(key="w1", thumb=a, now=0.0)
        p.step(key="w1", thumb=a, now=2.0)
        p.looked(a, 2.0)
        for i in range(40):
            thumb = nudge(a) if i % 2 else a
            self.assertIsNone(p.step(key="w1", thumb=thumb, now=10.0 + i))

    def test_scroll_then_pause_looks(self):
        p, a, b = make(), pic(1), pic(2)
        p.step(key="w1", thumb=a, now=0.0)
        p.step(key="w1", thumb=a, now=2.0)
        p.looked(a, 2.0)
        self.assertIsNone(p.step(key="w1", thumb=b, now=10.0))      # just scrolled
        self.assertIsNone(p.step(key="w1", thumb=b, now=11.0))      # not still long enough
        self.assertEqual(p.step(key="w1", thumb=b, now=11.6), "settled")

    def test_min_gap_holds_back_a_quick_second_look(self):
        p, a, b = make(), pic(1), pic(2)
        p.step(key="w1", thumb=a, now=0.0)
        p.step(key="w1", thumb=a, now=2.0)
        p.looked(a, 2.0)
        p.step(key="w1", thumb=b, now=3.0)
        self.assertIsNone(p.step(key="w1", thumb=b, now=5.0))       # settled, but 3 s since look
        self.assertEqual(p.step(key="w1", thumb=b, now=8.1), "settled")

    def test_keeps_looking_while_he_keeps_typing(self):
        # Design note: "it should also keep suggesting mid-task".
        p = make()
        p.step(key="w1", thumb=pic(0), now=0.0)
        p.step(key="w1", thumb=pic(0), now=2.0)
        p.looked(pic(0), 2.0)
        reasons = []
        t = 2.0
        for i in range(1, 100):         # the screen changes every half second, never still
            t = 2.0 + i * 0.5
            r = p.step(key="w1", thumb=pic(i), now=t)
            if r:
                reasons.append((round(t, 1), r))
                p.looked(pic(i), t)
        self.assertEqual([r for _, r in reasons], ["busy", "busy"])
        self.assertAlmostEqual(reasons[0][0], 22.5, delta=0.6)
        self.assertAlmostEqual(reasons[1][0] - reasons[0][0], 20.0, delta=0.6)

    def test_going_back_to_what_was_seen_is_not_a_look(self):
        p, a, b = make(), pic(1), pic(2)
        p.step(key="w1", thumb=a, now=0.0)
        p.step(key="w1", thumb=a, now=2.0)
        p.looked(a, 2.0)
        p.step(key="w1", thumb=b, now=10.0)         # a menu opened
        p.step(key="w1", thumb=a, now=10.5)         # and closed again
        self.assertIsNone(p.step(key="w1", thumb=a, now=13.0))
        self.assertFalse(p.dirty)

    def test_per_minute_limit(self):
        p = Pacer(settle_s=0.0, min_gap_s=0.0, busy_every_s=20.0,
                  changed_fraction=0.012, max_looks_per_minute=3)
        looks = 0
        for i in range(30):                         # a new window every second
            t = float(i)
            if p.step(key=f"w{i}", thumb=pic(i), now=t):
                p.looked(pic(i), t)
                looks += 1
        self.assertEqual(looks, 3)
        self.assertIsNotNone(p.step(key="later", thumb=pic(99), now=100.0))

    def test_switching_windows_resets_the_wait(self):
        p, a, b = make(), pic(1), pic(2)
        p.step(key="w1", thumb=a, now=0.0)
        self.assertIsNone(p.step(key="w2", thumb=b, now=1.0))       # switched before the look
        self.assertIsNone(p.step(key="w2", thumb=b, now=2.0))
        self.assertEqual(p.step(key="w2", thumb=b, now=2.6), "new window")

    def test_reset_keeps_the_gap(self):
        p, a = make(), pic(1)
        p.step(key="w1", thumb=a, now=0.0)
        p.step(key="w1", thumb=a, now=2.0)
        p.looked(a, 2.0)
        p.reset()                                   # a blocked window came in front
        b = pic(2)
        p.step(key="w2", thumb=b, now=3.0)
        self.assertIsNone(p.step(key="w2", thumb=b, now=5.0))       # only 3 s since the look
        self.assertEqual(p.step(key="w2", thumb=b, now=8.5), "new window")

    # Design note: look "whenever something changes on the screen", not more.

    def test_switching_back_to_an_unchanged_window_is_not_a_new_look(self):
        p, a, b = make(), pic(1), pic(2)
        p.step(key="excel", thumb=a, now=0.0)
        self.assertEqual(p.step(key="excel", thumb=a, now=2.0), "new window")
        p.looked(a, 2.0)
        p.step(key="claude", thumb=b, now=10.0)
        self.assertEqual(p.step(key="claude", thumb=b, now=12.0), "new window")
        p.looked(b, 12.0)
        for t in (20.0, 22.0, 30.0, 60.0):                      # back to Excel, as it was
            self.assertIsNone(p.step(key="excel", thumb=a, now=t))
        self.assertFalse(p.dirty)

    def test_switching_back_to_a_changed_window_looks_again(self):
        p, a, b = make(), pic(1), pic(2)
        p.step(key="excel", thumb=a, now=0.0)
        p.looked(a, 2.0)
        p.step(key="claude", thumb=b, now=10.0)
        p.looked(b, 12.0)
        changed = pic(3)                                         # the sheet is different now
        p.step(key="excel", thumb=changed, now=20.0)
        self.assertEqual(p.step(key="excel", thumb=changed, now=22.0), "settled")

    def test_only_so_many_windows_are_remembered(self):
        p = make()
        for i in range(Pacer.SEEN_MAX + 5):
            p.step(key=f"w{i}", thumb=pic(i), now=i * 10.0)
            p.looked(pic(i), i * 10.0 + 2)
        self.assertEqual(len(p._seen), Pacer.SEEN_MAX)
        self.assertNotIn("w0", p._seen)                         # the oldest went first
        self.assertIn(f"w{Pacer.SEEN_MAX + 4}", p._seen)

    def test_small_changes_dont_count_at_the_new_setting(self):
        from secondbrain import config
        from pathlib import Path
        w = config.load(Path("does-not-exist.toml")).watch
        p = Pacer(settle_s=w.settle_s, min_gap_s=w.min_gap_s, busy_every_s=w.busy_every_s,
                  changed_fraction=w.changed_fraction,
                  max_looks_per_minute=w.max_looks_per_minute)
        a = pic(1)
        p.step(key="w1", thumb=a, now=0.0)
        p.looked(a, 4.0)
        typed = nudge(a, rows=3)                                 # a few characters typed
        for t in (20.0, 25.0, 40.0):
            self.assertIsNone(p.step(key="w1", thumb=typed, now=t))

    def test_different_size_counts_as_changed(self):
        p = make()
        p.step(key="w1", thumb=pic(1), now=0.0)
        small = np.zeros((50, 100), dtype=np.int16)
        self.assertIsNone(p.step(key="w1", thumb=small, now=1.0))
        self.assertTrue(p.dirty)


if __name__ == "__main__":
    unittest.main()
