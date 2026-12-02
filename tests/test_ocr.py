"""Windows' own OCR on pictures drawn in memory (text on a plain background). Never a
screen capture. Skipped if Windows OCR isn't available on this PC."""
import sys
import threading
import time
import unittest
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secondbrain import ocr  # noqa: E402


def font(size: int):
    for name in ("segoeui.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def page(width: int = 1280, lines=None, size: int = 18) -> Image.Image:
    lines = lines or ["Discounted cash flow model for the quarter",
                      "Terminal growth rate looks too high at six percent",
                      "Revenue grew faster than the market expected"]
    img = Image.new("RGB", (width, int(width * 9 / 16)), "white")
    d = ImageDraw.Draw(img)
    f = font(size)
    for i, text in enumerate(lines):
        d.text((40, 40 + i * (size * 2)), text, fill="black", font=f)
    return img


@unittest.skipUnless(ocr.available(), f"Windows OCR not available: {ocr.why_not()}")
class OcrTest(unittest.TestCase):
    def test_reads_the_words(self):
        res = ocr.read(page())
        self.assertIsNotNone(res)
        low = res.text.lower()
        for word in ("discounted", "terminal", "revenue", "market"):
            self.assertIn(word, low)
        self.assertGreaterEqual(res.words, 20)

    def test_line_boxes_are_in_the_picture_that_is_sent(self):
        big = page(1920, size=27)
        res = ocr.read(big, size=(1280, 720))
        self.assertIsNotNone(res)
        self.assertEqual(res.size, (1280, 720))
        first = res.lines[0]
        text, (x, y, w, h) = first
        self.assertIn("discounted", text.lower())
        # drawn at (40, 40) on the 1920-wide picture: (26.7, 26.7) on the 1280-wide one
        self.assertAlmostEqual(x, 27, delta=6)
        self.assertAlmostEqual(y, 27, delta=8)
        self.assertGreater(w, 200)
        self.assertLess(h, 40)
        for _, (bx, by, bw, bh) in res.lines:
            self.assertTrue(0 <= bx and 0 <= by and bx + bw <= 1280 and by + bh <= 720)

    def test_a_blank_picture_has_no_text(self):
        res = ocr.read(Image.new("RGB", (800, 450), "white"))
        self.assertIsNotNone(res)
        self.assertEqual(res.text, "")
        self.assertEqual(res.lines, [])

    def test_safe_from_several_threads_at_once(self):
        # The watcher's thread is a single-threaded COM apartment (UI Automation sets it
        # up that way), where waiting on Windows' OCR is not allowed. read() must still
        # work there, and two callers at once must not clash.
        results, errors = [], []

        def sta_caller():
            try:
                import pythoncom
                pythoncom.CoInitialize()
                try:
                    results.append(ocr.read(page()))
                finally:
                    pythoncom.CoUninitialize()
            except Exception as exc:            # pragma: no cover
                errors.append(exc)

        def plain_caller():
            try:
                results.append(ocr.read(page()))
            except Exception as exc:            # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=sta_caller), threading.Thread(target=plain_caller),
                   threading.Thread(target=sta_caller)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(20)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 3)
        self.assertTrue(all(r is not None and "terminal" in r.text.lower() for r in results))

    def test_fast_enough_for_every_look(self):
        img = page(1280, lines=[f"Line {i}: the quick brown fox jumps over the lazy dog"
                                for i in range(25)], size=16)
        ocr.read(img)                               # warm up
        t0 = time.perf_counter()
        for _ in range(3):
            res = ocr.read(img)
        ms = (time.perf_counter() - t0) * 1000 / 3
        self.assertIsNotNone(res)
        self.assertLess(ms, 1000)


class OcrOffTest(unittest.TestCase):
    def test_off_means_none_not_an_error(self):
        saved = (ocr._engine.ok, ocr._engine.why, ocr._engine._ready.is_set(),
                 ocr._engine._thread)
        try:
            ocr._engine._ready.set()
            ocr._engine._thread = object()          # pretend it started and failed
            ocr._engine.ok = False
            ocr._engine.why = "no OCR language is installed in Windows"
            self.assertFalse(ocr.available())
            self.assertIsNone(ocr.read(page()))
            self.assertIn("language", ocr.why_not())
        finally:
            ocr._engine.ok, ocr._engine.why = saved[0], saved[1]
            ocr._engine._thread = saved[3]
            if not saved[2]:
                ocr._engine._ready.clear()


if __name__ == "__main__":
    unittest.main()
