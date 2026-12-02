"""The free check before every paid look (lever 1 in research/cost.md).

Design note: "You can do the ones that you do to cut the cost further". The
pixel check in `watcher.Pacer` says "the screen changed and settled". This asks a
cheaper second question before paying for a look: are there words on screen that
weren't there at the last look at this window?

- A new window is always looked at.
- Text: each window remembers the word pairs it showed at its paid looks. A line counts
  as new when most of its word pairs were never seen in this window. A look happens when
  enough words are on new lines (a new screenful of an article, a reply that finished, a
  paragraph he wrote). A cursor blink, a clock, a hover, scrolling a few lines, or
  scrolling back to text already looked at is skipped.
- A big change in the picture with the same words (a chart, a photo) still gets a look.
- Too little text to judge (a picture, a game-like app): the pixel check decides alone.
- Excel: the formulas and values in view are read through COM and fingerprinted. A look
  happens when cells really changed or he moved to a part of the sheet not looked at
  yet; moving the selection box doesn't count. If Excel can't answer (he is typing in a
  cell), the text check decides.

`TextGate` is pure (no Windows calls) so it can be tested with made-up text. It never
keeps a picture of the screen, only word pairs, a small grey thumbnail and hashes, and
nothing it holds is logged: the log gets counts and reasons only."""
from __future__ import annotations

import hashlib
import logging
import re
from collections import Counter, OrderedDict, deque
from dataclasses import dataclass, field

from . import capture

log = logging.getLogger("secondbrain.gate")

# Text that changes by itself and means nothing: clock times and "5 min ago".
_TIME = re.compile(r"\b\d{1,2}[:.]\d{2}(?:[:.]\d{2})?\s*(?:[ap]\.?m\.?)?(?![\w.:])", re.I)
_AGO = re.compile(r"\b(?:\d+\s*(?:s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?|d|days?|"
                  r"w|wks?|weeks?)\s+ago|just now|a (?:few seconds|minute|moment) ago)\b", re.I)
_TOKEN = re.compile(r"[^\W_]+", re.U)


def tokens(line: str) -> list[str]:
    """The words of a line that carry meaning, lower-cased: at least two characters with
    a letter, or a number of three digits or more. Clock times are dropped."""
    line = _AGO.sub(" ", _TIME.sub(" ", line.lower()))
    out = []
    for t in _TOKEN.findall(line):
        if any(c.isalpha() for c in t):
            if len(t) >= 2:
                out.append(t)
        elif len(t) >= 3:
            out.append(t)
    return out


def _pairs(toks: list[str]) -> list[str]:
    if len(toks) == 1:
        return [toks[0]]
    return [f"{a} {b}" for a, b in zip(toks, toks[1:])]


@dataclass
class Decision:
    look: bool
    why: str                    # short, for the log: "12 new words", "same text" ...
    new_words: int = 0
    words: int = 0


@dataclass
class _Memory:
    pairs: "OrderedDict[str, None]" = field(default_factory=OrderedDict)
    last_lines: frozenset = frozenset()
    words: int = 0
    thumb: object = None
    excel: deque = field(default_factory=lambda: deque(maxlen=12))


class TextGate:
    """Decides whether a look the pixel check asked for is worth paying for."""

    WINDOWS_MAX = 40            # windows remembered; the oldest is forgotten first
    PAIRS_MAX = 20000           # word pairs remembered per window

    def __init__(self, *, min_new_words: int = 12, min_new_share: float = 0.3,
                 min_share_words: int = 4, min_words: int = 6, big_change: float = 0.30,
                 line_seen: float = 0.6, same_text: float = 0.9):
        self.min_new_words = min_new_words
        self.min_new_share = min_new_share
        self.min_share_words = min_share_words
        self.min_words = min_words
        self.big_change = big_change
        self.line_seen = line_seen
        self.same_text = same_text
        self._mem: "OrderedDict[object, _Memory]" = OrderedDict()
        self.stats: Counter = Counter()

    def forget(self, key) -> None:
        self._mem.pop(key, None)

    def knows(self, key) -> bool:
        return key in self._mem

    def decide(self, key, *, lines: list[str] | None, thumb=None,
               excel: str | None = None) -> Decision:
        d = self._decide(key, lines, thumb, excel)
        self.stats["look" if d.look else "skip"] += 1
        self.stats[("look: " if d.look else "skip: ") + re.sub(r"^\d+ ", "", d.why)] += 1
        return d

    def _decide(self, key, lines, thumb, excel) -> Decision:
        mem = self._mem.get(key)
        if mem is None:
            return Decision(True, "new window")
        if excel is not None and mem.excel:
            if excel in mem.excel:
                return Decision(False, "excel cells same")
            return Decision(True, "excel cells changed")
        if lines is None:
            return Decision(True, "no text check")
        toks = [tokens(t) for t in lines]
        words = sum(len(t) for t in toks)
        if words < self.min_words and mem.words < self.min_words:
            return Decision(True, "little text", words=words)
        new = 0
        for t in toks:
            if not t:
                continue
            p = _pairs(t)
            seen = sum(1 for x in p if x in mem.pairs)
            if seen / len(p) < self.line_seen:
                new += len(t)
        if new >= self.min_new_words:
            return Decision(True, f"{new} new words", new, words)
        if new >= self.min_share_words and new / max(1, words) >= self.min_new_share:
            return Decision(True, f"{new} new words of {words}", new, words)
        now_lines = frozenset(" ".join(t) for t in toks if t)
        union = now_lines | mem.last_lines
        same = len(now_lines & mem.last_lines) / len(union) if union else 1.0
        if (same >= self.same_text and thumb is not None and mem.thumb is not None
                and capture.changed_fraction(mem.thumb, thumb) >= self.big_change):
            return Decision(True, "big picture change", new, words)
        if new == 0:
            return Decision(False, "same text", 0, words)
        return Decision(False, f"{new} new words, too few", new, words)

    def record(self, key, *, lines: list[str] | None, thumb=None,
               excel: str | None = None) -> None:
        """Remember what a paid look showed."""
        mem = self._mem.pop(key, None) or _Memory()
        self._mem[key] = mem
        while len(self._mem) > self.WINDOWS_MAX:
            self._mem.popitem(last=False)
        mem.thumb = thumb
        if excel is not None:
            mem.excel.append(excel)
        if lines is None:
            return
        toks = [tokens(t) for t in lines]
        mem.words = sum(len(t) for t in toks)
        mem.last_lines = frozenset(" ".join(t) for t in toks if t)
        for t in toks:
            for p in (_pairs(t) if t else ()):
                mem.pairs.pop(p, None)
                mem.pairs[p] = None
        while len(mem.pairs) > self.PAIRS_MAX:
            mem.pairs.popitem(last=False)

    def summary(self) -> str:
        """Counts only, for the log."""
        looks, skips = self.stats["look"], self.stats["skip"]
        parts = [f"{k}={v}" for k, v in sorted(self.stats.items())
                 if k not in ("look", "skip")]
        return f"{looks} looks, {skips} skipped ({', '.join(parts) or 'none'})"


# --- Excel -----------------------------------------------------------------------------

def excel_fingerprint(hwnd: int | None = None, *, excel=None) -> str | None:
    """A hash of what the Excel window in front shows: workbook, sheet, the cells in
    view (formulas and values) and the used range. None when Excel can't answer (busy,
    in the middle of a cell edit, another Excel instance owns the window). Read only:
    attaches to the running Excel, never starts one, and lets go of it at once.
    `excel` is a fake Application for tests."""
    if excel is not None:
        return _fingerprint(excel, hwnd)
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        return None
    com_ready = False
    try:
        pythoncom.CoInitialize()
        com_ready = True
    except Exception:
        pass                            # COM is already set up on this thread in another mode
    try:
        try:
            app = win32com.client.GetActiveObject("Excel.Application")
        except Exception:
            return None                 # Excel isn't running
        try:
            return _fingerprint(app, hwnd)
        finally:
            app = None                  # let go of Excel before COM is closed below
    finally:
        if com_ready:
            try:
                pythoncom.CoUninitialize()
            except Exception:
                pass


def _fingerprint(excel, hwnd) -> str | None:
    try:
        if hwnd is not None and int(hwnd) not in _excel_hwnds(excel):
            return None                 # the window in front belongs to another Excel
        wb = excel.ActiveWorkbook
        if wb is None:
            return None
        ws = excel.ActiveSheet
        view = excel.ActiveWindow.VisibleRange
        h = hashlib.blake2b(digest_size=16)
        for part in (wb.FullName, ws.Name, view.Address, view.Formula, view.Value2,
                     ws.UsedRange.Address):
            h.update(repr(part).encode("utf-8", "replace"))
            h.update(b"\x00")
        return h.hexdigest()
    except Exception as exc:
        log.debug("gate: Excel didn't answer (%s)", type(exc).__name__)
        return None


def _excel_hwnds(excel) -> set[int]:
    out = set()
    for get in (lambda: excel.Hwnd, lambda: excel.ActiveWindow.Hwnd):
        try:
            out.add(int(get()))
        except Exception:
            pass
    return out
