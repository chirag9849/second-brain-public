"""The watcher with the free check wired in. Windows calls, the screen grab and OCR are
all replaced by fakes: the "screen" is a picture drawn in memory, no real window is
captured, no Claude call is made, nothing is written to vault\\ or data\\."""
import sys
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secondbrain import config, winapi  # noqa: E402
from secondbrain.ocr import OcrLine, OcrResult  # noqa: E402
from secondbrain.privacy import Privacy  # noqa: E402
from secondbrain.watcher import Observation, Watcher  # noqa: E402

WIN = winapi.Window(hwnd=111, title="Notes - Notepad", exe="notepad.exe", pid=4242,
                    cls="Notepad", rect=(0, 0, 1600, 900), monitor=1, minimized=False)


def drawn(seed: int) -> Image.Image:
    """A made-up "screen": stripes that differ by seed, so the pixel check sees change."""
    img = Image.new("RGB", (1600, 900), "white")
    d = ImageDraw.Draw(img)
    for i in range(0, 900, 30):
        d.rectangle((0, i, 1600, i + 12), fill=((seed * 53 + i) % 256, 80, 120))
    return img


def result(lines: list[str]) -> OcrResult:
    items = [OcrLine(t, (10, 10 + 20 * i, 300, 16)) for i, t in enumerate(lines)]
    return OcrResult(text="\n".join(lines), lines=items,
                     words=sum(len(t.split()) for t in lines), ms=40.0, size=(1280, 720))


ARTICLE = [f"paragraph {i} about discount rates terminal growth and the cost of capital"
           for i in range(12)]
NEW_PAGE = [f"section {i} on customer retention cohorts churn and lifetime value models"
            for i in range(12)]


class Harness:
    """A Watcher whose world is fake. `screen` and `text` say what it sees next."""

    def __init__(self, **gate):
        cfg = config.load(Path("does-not-exist.toml"))
        cfg["watch"]["settle_s"] = 0.0
        cfg["watch"]["min_gap_s"] = 0.0
        cfg["games"]["check"] = False
        cfg["gate"].update(gate)
        self.looks: list[Observation] = []
        self.status: list[tuple[str, str]] = []
        self.w = Watcher(config.Section(cfg), privacy=Privacy(),
                         on_look=self.looks.append,
                         on_status=lambda s, t: self.status.append((s, t)))
        self.t = 0.0
        self.w.clock = lambda: self.t
        self.screen = drawn(1)
        self.text = result(ARTICLE)
        self.ocr_calls = 0
        self.excel = None

        def fake_read(img, *, size=None, timeout=3.0):
            self.ocr_calls += 1
            return self.text
        self.w.read_text = fake_read
        self.w.excel_print = lambda hwnd: self.excel
        self.win = WIN
        self.patches = [
            mock.patch.object(winapi, "foreground", lambda: self.win),
            mock.patch.object(winapi, "idle_seconds", lambda: 0.2),
            mock.patch.object(winapi, "monitor_rect", lambda m: (0, 0, 1920, 1080)),
            mock.patch.object(winapi, "own_pid", lambda: 1),
            mock.patch("secondbrain.capture.grab", lambda rect: self.screen),
        ]
        for p in self.patches:
            p.start()

    def close(self):
        for p in self.patches:
            p.stop()

    def tick(self, n: int = 2, dt: float = 1.0):
        for _ in range(n):
            self.t += dt
            self.w._tick()


class WatcherGateTest(unittest.TestCase):
    def setUp(self):
        self.h = Harness()

    def tearDown(self):
        self.h.close()

    def test_observation_has_ocr_fields_with_defaults(self):
        obs = Observation(ts=0.0, reason="settled", window=WIN, kind="other", app="x",
                          url=None, image=None, tokens=0)
        self.assertIsNone(obs.ocr_text)
        self.assertEqual(obs.ocr_lines, [])

    def test_first_look_carries_the_ocr_text(self):
        self.h.tick()
        self.assertEqual(len(self.h.looks), 1)
        obs = self.h.looks[0]
        self.assertIn("discount rates", obs.ocr_text)
        self.assertEqual(len(obs.ocr_lines), 12)
        text, box = obs.ocr_lines[0]
        self.assertEqual(len(box), 4)

    def test_a_changed_picture_with_the_same_words_is_not_paid_for(self):
        self.h.tick()
        self.h.screen = drawn(2)                 # pixels changed (a hover, a selection)
        self.h.tick(3)
        self.assertEqual(len(self.h.looks), 1)
        self.assertEqual(self.h.w.gate.stats["skip: same text"], 1)
        self.assertFalse(self.h.w.pacer.dirty)   # the moment isn't offered again
        self.h.tick(3)
        self.assertEqual(self.h.ocr_calls, 2)    # no OCR while nothing changes

    def test_new_words_are_looked_at(self):
        self.h.tick()
        self.h.screen, self.h.text = drawn(2), result(NEW_PAGE)
        self.h.tick(3)
        self.assertEqual(len(self.h.looks), 2)
        self.assertIn("retention", self.h.looks[1].ocr_text)

    def test_a_card_number_on_screen_sends_nothing(self):
        self.h.text = result(ARTICLE + ["Card 4111 1111 1111 1111 exp 09/29"])
        self.h.tick(3)
        self.assertEqual(self.h.looks, [])
        self.assertIn(("blocked", "Not looking: card number on screen"), self.h.status)
        self.assertEqual(self.h.w.gate.stats["skip: secret on screen"], 1)
        # the status holds while that window is in front and unchanged
        self.h.tick(3)
        self.assertEqual(self.h.status[-1][0], "blocked")
        # once the number is gone, looking resumes
        self.h.screen, self.h.text = drawn(3), result(ARTICLE)
        self.h.tick(3)
        self.assertEqual(len(self.h.looks), 1)
        self.assertIsNone(self.h.w._held)
        self.assertNotIn("4111", self.h.looks[0].ocr_text)

    def test_an_api_key_on_screen_sends_nothing(self):
        self.h.text = result(ARTICLE + ["ANTHROPIC key sk-ant-api03-" + "a" * 90])
        self.h.tick(3)
        self.assertEqual(self.h.looks, [])

    def test_without_ocr_it_looks_as_before(self):
        self.h.text = None                       # OCR off or failed
        self.h.tick()
        self.h.screen = drawn(2)
        self.h.tick(3)
        self.assertEqual(len(self.h.looks), 2)
        self.assertIsNone(self.h.looks[0].ocr_text)
        self.assertEqual(self.h.looks[0].ocr_lines, [])

    def test_gate_off_pays_for_every_look_but_still_checks_secrets(self):
        self.h.close()
        self.h = Harness(on=False)
        self.h.tick()
        self.h.screen = drawn(2)
        self.h.tick(3)
        self.assertEqual(len(self.h.looks), 2)
        self.h.screen = drawn(3)
        self.h.text = result(["Card 4111 1111 1111 1111"] + ARTICLE)
        self.h.tick(3)
        self.assertEqual(len(self.h.looks), 2)

    def test_excel_uses_the_cells_not_the_text(self):
        self.h.win = winapi.Window(hwnd=222, title="model.xlsx - Excel", exe="excel.exe",
                                   pid=99, cls="XLMAIN", rect=(0, 0, 1600, 900), monitor=1,
                                   minimized=False)
        self.h.excel = "fp1"
        self.h.tick()
        self.assertEqual(len(self.h.looks), 1)
        # the selection moved: the formula bar text is new, the cells are not
        self.h.screen, self.h.text = drawn(2), result(NEW_PAGE)
        self.h.tick(3)
        self.assertEqual(len(self.h.looks), 1)
        # a cell really changed
        self.h.screen, self.h.excel = drawn(3), "fp2"
        self.h.tick(3)
        self.assertEqual(len(self.h.looks), 2)

    def test_a_game_stops_the_looking(self):
        class Game:
            def current(self, pid, exe):
                return "Counter-Strike 2"
        self.h.w.games = Game()
        self.h.tick(3)
        self.assertEqual(self.h.looks, [])
        self.assertEqual(self.h.status[-1],
                         ("blocked", "Not looking: a game is running (Counter-Strike 2)"))
        self.assertEqual(self.h.ocr_calls, 0)

    def test_the_log_never_holds_screen_text(self):
        with self.assertLogs("secondbrain", "INFO") as logs:
            self.h.tick()
            self.h.screen, self.h.text = drawn(2), result(NEW_PAGE)
            self.h.tick(3)
            self.h.screen = drawn(3)
            self.h.text = result(NEW_PAGE + ["Card 4111 1111 1111 1111"])
            self.h.tick(3)
        joined = "\n".join(logs.output)
        self.assertIn("gate: look", joined)
        for word in ("retention", "discount", "4111", "paragraph"):
            self.assertNotIn(word, joined)


if __name__ == "__main__":
    unittest.main()
