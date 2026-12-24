"""Deciding when to look at the screen.

`Pacer` is the pure rule (no Windows calls, a fake clock in tests). `Watcher` is the
thread that feeds it the window in front and hands each look to the rest of the app.

The design rule: speak at natural pauses, and mid-task too. So a look
happens when the screen has settled after a change, and also every `busy_every_s` while
he keeps typing or scrolling."""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field

from . import capture, context, ocr, winapi
from .games import GameCheck
from .gate import TextGate, excel_fingerprint
from .privacy import R_PRIVATE, Verdict

log = logging.getLogger("secondbrain.watcher")


def overlaps(a, b) -> bool:
    """Do two (left, top, right, bottom) rectangles share any pixels?"""
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


class Pacer:
    def __init__(self, *, settle_s: float, min_gap_s: float, busy_every_s: float,
                 changed_fraction: float, max_looks_per_minute: int,
                 busy_input_s: float | None = None):
        self.settle_s = settle_s
        self.min_gap_s = min_gap_s
        self.busy_every_s = busy_every_s
        self.eps = changed_fraction
        self.max_per_minute = max_looks_per_minute
        # "Busy" looks only while he is really using the PC: a key press or mouse move
        # this recently (seconds; None = no such rule). A screen that changes by itself
        # (a reply streaming, a video) waits until it settles instead.
        self.busy_input_s = busy_input_s
        self.reset()
        self._last_look = float("-inf")
        self._looks: deque[float] = deque()
        # What each window looked like at its last look ("it shouldn't
        # just take images after every few seconds, rather whenever something changes").
        # Switching back to a window that hasn't changed since is not a new look.
        self._seen: dict = {}

    def reset(self) -> None:
        """Forget the window (it was blocked, or he went away). Look history is kept so
        the gap and the per-minute limit still hold."""
        self._key = None
        self._thumb = None
        self._looked_thumb = None
        self._last_change = 0.0
        self._dirty = False
        self._dirty_since = 0.0
        self._new_window = False

    @property
    def dirty(self) -> bool:
        return self._dirty

    def step(self, *, key, thumb, now: float, idle: float | None = None) -> str | None:
        """Feed one moment. Returns why to look now ("new window", "settled", "busy"),
        or None. `idle`: seconds since his last key press or mouse move, if known."""
        if key != self._key:
            self._key = key
            self._looked_thumb = self._seen.get(key)
            self._new_window = self._looked_thumb is None
            self._mark_dirty(now)
            self._last_change = now
        elif capture.changed_fraction(self._thumb, thumb) > self.eps:
            self._mark_dirty(now)
            self._last_change = now
        self._thumb = thumb
        if not self._dirty:
            return None

        settled = now - self._last_change >= self.settle_s
        if (settled and self._looked_thumb is not None
                and capture.changed_fraction(self._looked_thumb, thumb) <= self.eps):
            self._dirty = False         # back to exactly what was already seen
            return None
        while self._looks and now - self._looks[0] > 60.0:
            self._looks.popleft()
        if now - self._last_look < self.min_gap_s or len(self._looks) >= self.max_per_minute:
            return None
        if settled:
            return "new window" if self._new_window else "settled"
        if now - max(self._dirty_since, self._last_look) >= self.busy_every_s:
            if (self.busy_input_s is not None and idle is not None
                    and idle > self.busy_input_s):
                return None             # changing by itself: wait until it settles
            return "busy"
        return None

    @property
    def looked_thumb(self):
        """The picture this window had at its last look (or last skip), if any."""
        return self._looked_thumb

    def skipped(self, thumb, now: float) -> None:
        """The free check said this moment isn't worth a paid look (same words, or a
        secret on screen). Treat the picture as seen so the same moment isn't offered
        again, but don't count it as a look: the gap and the per-minute limit stay."""
        self._looked_thumb = thumb
        if self._key is not None:
            self._seen.pop(self._key, None)
            self._seen[self._key] = thumb
            while len(self._seen) > self.SEEN_MAX:
                self._seen.pop(next(iter(self._seen)))
        self._dirty = False
        self._new_window = False

    SEEN_MAX = 40       # windows remembered; the oldest is forgotten first

    def looked(self, thumb, now: float) -> None:
        self._last_look = now
        self._looks.append(now)
        self._looked_thumb = thumb
        if self._key is not None:
            self._seen.pop(self._key, None)
            self._seen[self._key] = thumb
            while len(self._seen) > self.SEEN_MAX:
                self._seen.pop(next(iter(self._seen)))
        self._dirty = False
        self._new_window = False

    def _mark_dirty(self, now: float) -> None:
        if not self._dirty:
            self._dirty = True
            self._dirty_since = now


@dataclass
class Observation:
    """One look at the screen, ready for the brain."""
    ts: float
    reason: str                 # "new window" | "settled" | "busy"
    window: winapi.Window
    kind: str                   # from context.app_kind
    app: str                    # name shown in the panel
    url: str | None
    image: object               # PIL image, already shrunk
    tokens: int                 # what the picture costs to send
    seq: int = 0
    rect: tuple | None = None   # the part of the screen the picture shows, in real pixels
    extra: dict = field(default_factory=dict)
    # Windows' OCR of this window, when it ran (None / empty otherwise). Each line is an
    # ocr.OcrLine: (text, (x, y, w, h)), the box in the pixels of `image` (the picture
    # that is sent). Already passed privacy.check_text.
    ocr_text: str | None = None
    ocr_lines: list = field(default_factory=list)


@dataclass
class TextMoment:
    """What the free text check read at one moment, for the helpers that need no picture
    (chat advice, the lab). Only built after the block list and the secrets check passed.
    `lines` are ocr.OcrLine items in the pixels of `size`; `idle` is seconds since his last
    key press or mouse move."""
    window: object
    app: str
    kind: str
    url: str | None
    reason: str
    idle: float | None
    text: str
    lines: list
    size: tuple


class Watcher(threading.Thread):
    """Checks the window in front a couple of times a second and calls `on_look` when
    the Pacer says so. `on_status(state, text)` reports what it is doing, in plain words.
    states: watching | paused | idle | blocked | capped | error."""

    def __init__(self, cfg, *, privacy, on_look, on_status, over_cap=lambda: False,
                 clock=time.monotonic):
        super().__init__(name="watcher", daemon=True)
        self.cfg = cfg
        self.privacy = privacy
        self.on_look = on_look
        self.on_status = on_status
        self.over_cap = over_cap
        self.clock = clock
        w = cfg.watch
        # The free check before each paid look, and the game check (
        # "You can do the ones that you do to cut the cost further").
        self.gcfg = g = _section(cfg, "gate")
        busy_input = float(g.busy_input_s)
        self.pacer = Pacer(settle_s=w.settle_s, min_gap_s=w.min_gap_s,
                           busy_every_s=w.busy_every_s, changed_fraction=w.changed_fraction,
                           max_looks_per_minute=w.max_looks_per_minute,
                           busy_input_s=busy_input if busy_input > 0 else None)
        self.gate = TextGate(min_new_words=int(g.min_new_words),
                             min_new_share=float(g.min_new_share),
                             min_share_words=int(g.min_share_words),
                             min_words=int(g.min_words), big_change=float(g.big_change),
                             line_seen=float(g.line_seen))
        self.read_text = ocr.read                   # fakes replace these in tests
        self.excel_print = excel_fingerprint
        # The local model check (modelcheck.attach sets this only when it is on):
        # called with Excel's window when its cell fingerprint changes. None = off.
        self.on_excel = None
        self.on_excel_due = None        # the check's trailing recheck, once per tick
        # Called with a TextMoment each time the text check read a window and found no
        # secret in it (chat advice, the lab). None = off. It must return quickly.
        self.on_text = None
        self._excel_last: dict = {}
        gm = _section(cfg, "games")
        self.games = (GameCheck(extra=gm.extra, never=gm.never, interval_s=gm.interval_s,
                                hold_s=gm.hold_s) if gm.check else None)
        self._held: tuple | None = None             # (window, status) while a secret shows
        self._covered = None                        # the window our panel last covered
        self._gate_checks = 0
        # Cost plan lever 2: no paid look while he scrolls a page already saved in full.
        # `page_saved(url)` comes from the brain (app.py); it only looks in a set.
        self.ccfg = _section(cfg, "cost")
        self.page_saved = lambda url: False
        self._page_look: tuple = (None, float("-inf"))     # ((window, address), when)
        self.saved_skips = 0
        self.paused = False
        self.hold_until = 0.0       # no looking before this time (our own pointer is up)
        # Where our own windows are (panel, search box). Now that they can show in screen
        # shares they also show in our own pictures, so a look that would include one is
        # skipped: the model must never read its own cards back.
        self.own_rects = lambda: []
        self.looks = 0
        self._halt = threading.Event()
        self._status = ("", "")
        self._ctx_key = None            # the window and its title, exactly
        self._seen_key = None           # the same without a title's status marks
        self._url: str | None = None
        self._private = False           # a private browser window is in front
        self._kind, self._app = "other", ""
        self._skip_apps = {a.lower() for a in w.skip_apps}
        self._skip_titles = [t.lower() for t in w.skip_titles]
        self._errors = 0

    def stop(self) -> None:
        self._halt.set()

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        if paused:
            self.pacer.reset()

    def run(self) -> None:
        log.info("watcher: started")
        uia = None
        try:
            import uiautomation as auto
            uia = auto.UIAutomationInitializerInThread()     # COM for this thread
        except Exception:
            log.warning("watcher: UI Automation didn't start; page addresses are off",
                        exc_info=True)
        if self.gcfg.ocr and not ocr.available():
            log.warning("watcher: no text check before looks (%s)", ocr.why_not())
        try:
            while not self._halt.wait(self.cfg.watch.tick_s):
                try:
                    self._tick()
                    self._errors = 0
                except Exception:
                    self._errors += 1
                    log.exception("watcher: a check failed")
                    if self._errors >= 5:
                        self._say("error", "Watching hit a problem. See data\\secondbrain.log")
        finally:
            del uia
            log.info("watcher: stopped after %d looks", self.looks)
            if self._gate_checks:
                log.info("gate: %s", self.gate.summary())

    def _say(self, state: str, text: str) -> None:
        if (state, text) != self._status:
            # In the log too (2026-11-25): a stop that only showed on the panel's status
            # line couldn't be found afterwards. App names and reasons only, never text
            # from the screen.
            if state != self._status[0] or state in ("blocked", "error", "capped"):
                log.info("watcher: %s (%s)", text, state)
            self._status = (state, text)
            try:
                self.on_status(state, text)
            except Exception:
                log.exception("watcher: status callback failed")

    def _tick(self) -> None:
        if self.paused:
            return self._say("paused", "Paused")
        if self.over_cap():
            return self._say("capped", "Daily spend cap reached. Not looking until tomorrow")
        if time.monotonic() < self.hold_until:
            return
        win = winapi.foreground()
        # Rule book: watching stops during games. Checked before anything else is read.
        if self.games is not None:
            game = self.games.current(win.pid if win else None, win.exe if win else "")
            if game:
                self.pacer.reset()
                return self._say("blocked", f"Not looking: a game is running ({game})")
        if win is None or win.is_shell or win.pid == winapi.own_pid() or win.minimized:
            return self._say("idle", "Nothing in front to watch")
        idle = winapi.idle_seconds()
        if idle >= self.cfg.watch.idle_pause_s:
            self.pacer.reset()
            return self._say("idle", "You're away. Not looking")

        # The address and the block list go by the title exactly as it is. What was already
        # looked at goes by the title without its status marks, or each one ("(3) WhatsApp",
        # an unsaved dot, a terminal's spinner) would be a new window and a paid look.
        titled = (win.hwnd, win.title)
        key = (win.hwnd, context.steady_title(win.title))
        new_title = titled != self._ctx_key
        new_context = key != self._seen_key
        self._seen_key = key
        if new_title:
            self._ctx_key = titled
            self._kind, self._app = context.app_kind(win.exe, win.title)
            self._url = (context.browser_url(win.hwnd)
                         if win.exe in context.BROWSERS else None)
            self._private = win.exe in context.BROWSERS and context.private_window(win.hwnd)

        # The block list is checked before any picture is taken.
        verdict = self.privacy.check(win.exe, win.title, self._url)
        if verdict.allowed and self._private:   # its title doesn't say so
            verdict = Verdict(False, R_PRIVATE, "window:private")
        if not verdict.allowed:
            if new_title:
                log.info("watcher: not looking (%s)", verdict.rule)
            self.pacer.reset()
            return self._say("blocked", f"Not looking: {verdict.reason}")
        if self.on_excel_due is not None and win.exe == "excel.exe":
            try:
                self.on_excel_due(win.hwnd)
            except Exception:
                log.warning("model check: the recheck failed", exc_info=True)
        title_l = win.title.lower()
        if win.exe in self._skip_apps or any(t in title_l for t in self._skip_titles):
            self.pacer.reset()
            return self._say("blocked", "Not looking: video or music")

        bounds = winapi.monitor_rect(win.monitor)
        rect = winapi.clip(win.rect, bounds) if bounds else None
        if rect is None or rect[2] - rect[0] < 240 or rect[3] - rect[1] < 160:
            return self._say("idle", "The window in front is too small to read")

        if self._held is not None and self._held[0] == key:
            self._say("blocked", self._held[1])     # a secret was on screen: still holding
        else:
            self._held = None
            self._say("watching", f"Watching {self._app}")
        # A screen nobody touches rarely changes: only take a picture when he has just
        # used the keyboard or mouse, the window is new, or a change is still settling.
        if not (new_context or self.pacer.dirty or idle < self.cfg.watch.tick_s * 3 + 1.0):
            return
        # Our own windows (panel, its boxes) can be over this window now that he can
        # move and resize the panel (2026-11-25). They used to stop every look silently
        # while they overlapped, for as long as he left them there. Now they are painted
        # out of the picture: the model never reads its own cards, and the look goes on.
        cover = [r for r in self.own_rects() if overlaps(rect, r)]
        if cover and key != self._covered:
            log.info("watcher: our panel covers part of %s; that part is blanked", self._app)
        self._covered = key if cover else None
        img = capture.grab(rect)
        if cover:
            img = blank_out(img, rect, cover)
        small = capture.thumb(img)
        if capture.mostly_black(small):
            self.pacer.reset()
            return self._say("blocked", "Not looking: this window is blank or protected")
        now = self.clock()
        reason = self.pacer.step(key=key, thumb=small, now=now, idle=idle)
        if reason is None:
            return
        # The address can change without the title changing (a slow page): read it again.
        if win.exe in context.BROWSERS and not new_title:
            self._url = context.browser_url(win.hwnd)
            verdict = self.privacy.check(win.exe, win.title, self._url)
            if not verdict.allowed:
                self.pacer.reset()
                return self._say("blocked", f"Not looking: {verdict.reason}")
        if self._scrolling_saved_page(key, reason, now):
            self.pacer.skipped(small, now)
            return
        shrunk = capture.shrink(img, self.cfg.watch.long_edge)
        go, text = self._judge(key, win, img, shrunk, small, reason)
        if not go:
            self.pacer.skipped(small, now)
            return
        self.pacer.looked(small, now)
        self._page_look = ((key, self._url), now)
        self.looks += 1
        obs = Observation(ts=time.time(), reason=reason, window=win, kind=self._kind,
                          app=self._app, url=self._url, image=shrunk,
                          tokens=capture.image_tokens(shrunk.size), seq=self.looks, rect=rect,
                          ocr_text=text.text if text is not None else None,
                          ocr_lines=list(text.lines) if text is not None else [])
        try:
            self.on_look(obs)
        except Exception:
            log.exception("watcher: the look handler failed")

    def _scrolling_saved_page(self, key, reason: str, now: float) -> bool:
        """Lever 2: the same tab, the same address, already saved in full from that
        address, and looked at less than `saved_scroll_hold_s` ago: more scrolling is
        nothing new to pay for. A new tab, a new address or the time running out lets the
        next look through. A page read from the screen (paywalled) is never skipped: its
        text is collected as he scrolls."""
        c = self.ccfg
        if not c.skip_scroll_on_saved or not self._url or reason == "new window":
            return False
        (seen, when) = self._page_look
        if seen != (key, self._url) or now - when >= float(c.saved_scroll_hold_s):
            return False
        try:
            saved = bool(self.page_saved(self._url))
        except Exception:
            return False
        if saved:
            self.saved_skips += 1
            if self.saved_skips == 1 or self.saved_skips % 20 == 0:
                log.info("watcher: %d looks skipped while scrolling saved pages",
                         self.saved_skips)
        return saved

    def _judge(self, key, win, img, shrunk, small, reason: str):
        """The free check before a paid look. Returns (look?, OCR result or None).

        1. Windows' OCR reads the window (in memory, on this PC).
        2. The text is checked for secrets (keys, card numbers) before any picture can
           leave the PC: if one shows, nothing is sent.
        3. The gate decides whether the words (or Excel's cells) changed enough.
        The log gets the app, the decision and its reason, never the screen's text."""
        g = self.gcfg
        text = None
        if g.ocr:
            try:
                text = self.read_text(img, size=shrunk.size, timeout=float(g.ocr_timeout_s))
            except Exception:
                log.warning("gate: OCR failed; this look goes ahead without it", exc_info=True)
                text = None
        if text is not None and g.secrets_check:
            verdict = self.privacy.check_text(text.text)
            if not verdict.allowed:
                self.gate.stats["skip"] += 1
                self.gate.stats["skip: secret on screen"] += 1
                log.info("gate: not sending %s, %s on screen (%s)", self._app, verdict.reason,
                         verdict.rule)
                self._held = (key, f"Not looking: {verdict.reason} on screen")
                self._say("blocked", self._held[1])
                return False, None
        self._held = None
        self._offer_text(win, reason, text)
        fp = _NO_PRINT
        if self.on_excel is not None and win.exe == "excel.exe":
            fp = self.excel_print(win.hwnd)
            self._excel_changed(win.hwnd, fp)
        if not g.on:
            return True, text
        if not (g.excel_cells and win.exe == "excel.exe"):
            fp = None
        elif fp is _NO_PRINT:
            fp = self.excel_print(win.hwnd)
        lines = [line.text for line in text.lines] if text is not None else None
        d = self.gate.decide(key, lines=lines, thumb=small, excel=fp)
        self._gate_checks += 1
        log.info("gate: %s %s (%s; %s%s)", "look" if d.look else "skip", self._app, d.why,
                 reason, f"; ocr {text.ms:.0f} ms" if text is not None else "")
        every = int(g.log_every)
        if every > 0 and self._gate_checks % every == 0:
            log.info("gate: so far %s", self.gate.summary())
        if d.look:
            self.gate.record(key, lines=lines, thumb=small, excel=fp)
        return d.look, text


    def _offer_text(self, win, reason: str, text) -> None:
        if self.on_text is None or text is None:
            return
        try:
            idle = winapi.idle_seconds()
        except Exception:
            idle = None
        try:
            self.on_text(TextMoment(window=win, app=self._app, kind=self._kind, url=self._url,
                                    reason=reason, idle=idle, text=text.text,
                                    lines=list(text.lines), size=tuple(text.size)))
        except Exception:
            log.warning("watcher: a text helper failed", exc_info=True)

    def _excel_changed(self, hwnd, fp) -> None:
        """Hands Excel's window to the model check when its cells changed. The check runs
        on its own thread; a failure here never stops the look."""
        if fp is None or self._excel_last.get(hwnd) == fp:
            return
        self._excel_last[hwnd] = fp
        try:
            self.on_excel(hwnd)
        except Exception:
            log.warning("model check: could not start", exc_info=True)


_NO_PRINT = object()


def blank_out(img, rect, cover, fill=(24, 28, 36)):
    """The picture of `rect` with the parts under our own windows (`cover`, screen
    rectangles) painted flat. Returns a new picture; the one given is left as it is."""
    from PIL import ImageDraw
    out = img.copy()
    draw = ImageDraw.Draw(out)
    sx = img.width / max(1, rect[2] - rect[0])
    sy = img.height / max(1, rect[3] - rect[1])
    for r in cover:
        x0, y0 = max(r[0], rect[0]), max(r[1], rect[1])
        x1, y1 = min(r[2], rect[2]), min(r[3], rect[3])
        if x1 <= x0 or y1 <= y0:
            continue
        draw.rectangle(((x0 - rect[0]) * sx, (y0 - rect[1]) * sy,
                        (x1 - rect[0]) * sx - 1, (y1 - rect[1]) * sy - 1), fill=fill)
    return out


def _section(cfg, name: str):
    """A settings section with every default filled in (an older config may lack it)."""
    from . import config
    merged = dict(config.DEFAULTS.get(name, {}))
    try:
        merged.update(dict(cfg.get(name) or {}))
    except AttributeError:
        pass
    return config.Section(merged)
