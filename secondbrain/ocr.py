"""Reading the words in a picture with Windows' own OCR (Windows.Media.Ocr).

Free and local: the picture stays in memory, nothing is written to disk, nothing is
sent anywhere, and it runs on the CPU (never the graphics card). The watcher uses it
before each paid look, to see whether the words on screen really changed and to check
them for secrets before any picture leaves the PC ("You can do the
ones that you do to cut the cost further").

How it is safe from any thread: Windows' OCR call is asynchronous, and waiting for it
is not allowed on a single-threaded COM apartment (the watcher's thread is one, because
UI Automation sets it up that way). So all OCR runs on one small thread of its own, in
the multi-threaded apartment, one picture at a time (the engine refuses two at once).
`read()` hands it a picture and waits for the answer, with a timeout.

If OCR can't start (no OCR language installed, the packages missing), `available()` is
False, `read()` returns None, and everything works as it did before."""
from __future__ import annotations

import logging
import queue
import threading
import time
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import NamedTuple

log = logging.getLogger("secondbrain.ocr")


class OcrLine(NamedTuple):
    text: str
    box: tuple[int, int, int, int]      # x, y, w, h in the pixels of the picture asked for


@dataclass
class OcrResult:
    text: str                           # the lines, one per row, top to bottom
    lines: list = field(default_factory=list)      # OcrLine items
    words: int = 0
    ms: float = 0.0                     # how long Windows took, for the log
    size: tuple[int, int] = (0, 0)      # the picture the boxes refer to


class _Engine:
    """The OCR thread. Started on first use; a daemon, so it never keeps the app open."""

    def __init__(self):
        self._jobs: queue.Queue = queue.Queue()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._start_lock = threading.Lock()
        self.ok = False
        self.why = "not started"
        self.language = ""

    def start(self, wait_s: float = 5.0) -> bool:
        with self._start_lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="ocr", daemon=True)
                self._thread.start()
        self._ready.wait(wait_s)
        return self.ok

    def _run(self) -> None:
        engine = None
        try:
            import winrt.runtime as rt
            try:
                rt.init_apartment(rt.MTA)
            except Exception:
                pass                    # already set up on this thread: fine
            from winrt.windows.graphics.imaging import (BitmapAlphaMode, BitmapPixelFormat,
                                                        SoftwareBitmap)
            from winrt.windows.media.ocr import OcrEngine
            from winrt.windows.storage.streams import Buffer
            engine = OcrEngine.try_create_from_user_profile_languages()
            if engine is None:
                from winrt.windows.globalization import Language
                for tag in ("en-US", "en-GB"):
                    try:
                        lang = Language(tag)
                        if OcrEngine.is_language_supported(lang):
                            engine = OcrEngine.try_create_from_language(lang)
                    except Exception:
                        engine = None
                    if engine is not None:
                        break
            if engine is None:
                self.why = "no OCR language is installed in Windows"
            else:
                self.language = str(engine.recognizer_language.language_tag)
                self.max_side = int(OcrEngine.max_image_dimension)
                self.ok = True
                self.why = ""
        except Exception as exc:
            self.why = f"Windows OCR didn't start ({type(exc).__name__}: {exc})"
        finally:
            self._ready.set()
        if not self.ok:
            log.warning("ocr: off, %s. Looks go ahead as before", self.why)
            return
        log.info("ocr: ready (%s)", self.language)

        def bitmap(img):
            data = img.convert("RGBA").tobytes("raw", "BGRA")
            buf = Buffer(len(data))
            buf.length = len(data)
            memoryview(buf)[:] = data
            return SoftwareBitmap.create_copy_from_buffer(
                buf, BitmapPixelFormat.BGRA8, img.width, img.height,
                BitmapAlphaMode.PREMULTIPLIED)

        while True:
            job = self._jobs.get()
            if job is None:
                return
            img, fut = job
            if not fut.set_running_or_notify_cancel():
                continue
            try:
                t0 = time.perf_counter()
                bmp = bitmap(img)
                try:
                    res = engine.recognize_async(bmp).get()
                finally:
                    try:
                        bmp.close()
                    except Exception:
                        pass
                lines = []
                for line in res.lines:
                    words = [(w.text, w.bounding_rect) for w in line.words]
                    if not words:
                        continue
                    x0 = min(r.x for _, r in words)
                    y0 = min(r.y for _, r in words)
                    x1 = max(r.x + r.width for _, r in words)
                    y1 = max(r.y + r.height for _, r in words)
                    lines.append((str(line.text), (x0, y0, x1, y1), len(words)))
                fut.set_result((lines, (time.perf_counter() - t0) * 1000))
            except BaseException as exc:            # never let the OCR thread die
                fut.set_exception(exc)

    def submit(self, img) -> Future:
        fut: Future = Future()
        self._jobs.put((img, fut))
        return fut


_engine = _Engine()


def available(wait_s: float = 5.0) -> bool:
    """Can Windows OCR read pictures here? Starts the OCR thread the first time."""
    return _engine.start(wait_s)


def why_not() -> str:
    """Why OCR is off, in plain words ("" when it works)."""
    return _engine.why


def language() -> str:
    return _engine.language


def read(img, *, size: tuple[int, int] | None = None, max_side: int = 2600,
         timeout: float = 3.0) -> OcrResult | None:
    """The words in a PIL picture. Line boxes are given in the pixels of `size` (the
    picture that is sent, which is usually a shrunk copy of `img`), else of `img`.
    None if OCR is off, failed or took longer than `timeout` seconds."""
    if not available():
        return None
    try:
        src = img
        longest = max(src.size)
        limit = min(max_side, getattr(_engine, "max_side", 10000))
        if longest > limit:                     # Windows refuses very large pictures
            from PIL import Image
            k = limit / longest
            src = src.resize((max(1, round(src.width * k)), max(1, round(src.height * k))),
                             Image.BILINEAR)
        fut = _engine.submit(src)
        try:
            lines, ms = fut.result(timeout=timeout)
            _engine.timeouts = 0
        except FutureTimeout:
            fut.cancel()
            _engine.timeouts = getattr(_engine, "timeouts", 0) + 1
            log.warning("ocr: no answer within %.1f s; this look goes ahead without it", timeout)
            if _engine.timeouts >= 3:           # stuck: stop asking, so looks aren't held up
                _engine.ok = False
                _engine.why = "Windows OCR stopped answering"
                log.warning("ocr: off until Second Brain restarts (%s)", _engine.why)
            return None
    except Exception:
        log.warning("ocr: reading a picture failed", exc_info=True)
        return None
    out_w, out_h = size or img.size
    sx, sy = out_w / max(1, src.width), out_h / max(1, src.height)
    items, words = [], 0
    for text, (x0, y0, x1, y1), n in lines:
        bx, by = int(round(x0 * sx)), int(round(y0 * sy))
        bw = max(1, int(round(x1 * sx)) - bx)
        bh = max(1, int(round(y1 * sy)) - by)
        items.append(OcrLine(text, (bx, by, bw, bh)))
        words += n
    return OcrResult(text="\n".join(t for t, _ in items), lines=items, words=words,
                     ms=ms, size=(out_w, out_h))
