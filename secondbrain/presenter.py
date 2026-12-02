"""Presenter mode: while he shares his screen in Meet, Zoom or Teams, the panel is
readable from across a room and his private notes stay private.

Design note: "Build ... presenter mode and model tour (make sure they work
properly)". He likes what looks good when he shares his screen, and hates irritating
pop-ups, so turning on and off by itself makes no card: the panel shows a small
PRESENTING badge, nothing more.

How a share is found: the sharing bars these apps open are ordinary windows, so their
class names and titles are read (no pictures). Zoom's floating share toolbar, Teams'
sharing control bar, and the browser's "meet.google.com is sharing your screen" bar.
These names come from the apps, not from Microsoft or Google documentation, and can
change with an update: the tray switch and "Hey Jarvis, presenter mode" always work, and
`[presenter] extra_share_titles` in config.toml adds a title the list misses.

Nothing here takes a picture or changes another program."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import re
import time
from dataclasses import dataclass

log = logging.getLogger("secondbrain.presenter")


@dataclass(frozen=True)
class Win:
    """One visible top-level window, as far as share detection needs it."""
    exe: str            # lower-case file name
    cls: str
    title: str


BROWSERS = frozenset({"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe",
                      "vivaldi.exe", "arc.exe"})
ZOOM = frozenset({"zoom.exe"})
TEAMS = frozenset({"ms-teams.exe", "teams.exe", "msteams.exe"})

# (what to call it, the apps it belongs to, a class name pattern, a title pattern).
# A window matches when its app is in the set and the class OR the title matches.
SIGNATURES: list[tuple[str, frozenset, re.Pattern | None, re.Pattern | None]] = [
    # Zoom: the floating meeting controls that appear only while he shares, and the
    # "You are screen sharing" toolbar.
    ("Zoom", ZOOM, re.compile(r"^(ZPToolBarParentWndClass|ZPFloatToolbarClass|"
                              r"ZPShareToolBarWndClass)$"),
     re.compile(r"(?i)sharing toolbar|you are (screen )?sharing|share toolbar")),
    # Teams (new and classic): the sharing control bar at the top of the screen.
    ("Teams", TEAMS, None,
     re.compile(r"(?i)sharing control bar|sharing toolbar|presenter toolbar|"
                r"you're sharing|you are sharing")),
    # Chrome, Edge, Brave (Meet and any web call): "<site> is sharing your screen."
    # Firefox opens a "Sharing Indicator" window. A browser window's title is its open
    # tab's title, so the site's name must start the title and the indicator must end
    # it: a search for "is sharing your screen" is not a share.
    ("the browser", BROWSERS, None,
     re.compile(r"(?i)^[\w-]+(\.[\w-]+)+(:\d+)? is sharing (your screen|your entire screen|"
                r"a window|a tab|this tab|your screen and audio)\b|sharing indicator$")),
]


def find_share(windows, extra_titles=()) -> str | None:
    """Which app is sharing the screen, from the open windows, or None."""
    extra = []
    for pattern in extra_titles or ():
        try:
            extra.append(re.compile(str(pattern), re.I))
        except re.error:
            log.warning("presenter: extra_share_titles has a pattern that can't be read")
    for w in windows:
        for name, apps, cls_re, title_re in SIGNATURES:
            if w.exe not in apps:
                continue
            if (cls_re is not None and cls_re.search(w.cls or "")) or \
                    (title_re is not None and title_re.search(w.title or "")):
                return name
        if w.title and any(p.search(w.title) for p in extra):
            return w.exe or "a window"
    return None


class AutoSwitch:
    """When presenter mode is on, and whether he or the share turned it on. Pure.

    - A share found turns it on (unless it is on already).
    - The share gone for `end_after_s` turns it off, but only if the share turned it on:
      what he turned on himself stays on.
    - If he turns it off while a share is going on, it stays off until that share ends."""

    def __init__(self, end_after_s: float = 6.0):
        self.end_after_s = float(end_after_s)
        self.on = False
        self.auto = False           # on because a share was found
        self.declined = False       # he turned it off during this share
        self.sharing = False
        self._gone_at: float | None = None

    def manual(self, want: bool | None) -> bool:
        """He asked: True on, False off, None switch. Returns the new state."""
        want = (not self.on) if want is None else bool(want)
        self.on = want
        self.auto = False
        self.declined = (not want) and self.sharing
        return self.on

    def observe(self, sharing: bool, now: float) -> bool | None:
        """One check of the windows. Returns True or False when the mode must change."""
        if sharing:
            self._gone_at = None
            started = not self.sharing
            self.sharing = True
            if started:
                self.declined = False
            if not self.on and not self.declined:
                self.on, self.auto = True, True
                return True
            return None
        if not self.sharing:
            return None
        if self._gone_at is None:
            self._gone_at = now
        if now - self._gone_at < self.end_after_s:
            return None
        self.sharing = False
        self.declined = False
        self._gone_at = None
        if self.on and self.auto:
            self.on, self.auto = False, False
            return False
        return None


# --- reading the open windows ----------------------------------------------------------

from .winapi import WINFUNCTYPE as _WINFUNCTYPE, load_dll as _load_dll
_user32 = _load_dll("user32")
_ENUMPROC = _WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
_EnumWindows = _user32.EnumWindows
_EnumWindows.restype = wt.BOOL
_EnumWindows.argtypes = [_ENUMPROC, wt.LPARAM]
_IsWindowVisible = _user32.IsWindowVisible
_IsWindowVisible.restype = wt.BOOL
_IsWindowVisible.argtypes = [wt.HWND]
_GetClassNameW = _user32.GetClassNameW
_GetClassNameW.restype = ctypes.c_int
_GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
_GetWindowThreadProcessId = _user32.GetWindowThreadProcessId
_GetWindowThreadProcessId.restype = wt.DWORD
_GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]

WATCHED = BROWSERS | ZOOM | TEAMS


def open_windows(all_apps: bool = False) -> list[Win]:
    """The visible top-level windows of the meeting apps and browsers (of every app with
    all_apps). Titles are read from Windows' own copy, so a hung app can't block this."""
    from . import winapi
    hwnds: list[int] = []

    def cb(hwnd, _):
        if _IsWindowVisible(hwnd):
            hwnds.append(hwnd)
        return True

    if not _EnumWindows(_ENUMPROC(cb), 0):
        log.error("presenter: EnumWindows failed (error %d)", ctypes.get_last_error())
        return []
    out: list[Win] = []
    buf = ctypes.create_unicode_buffer(256)
    for hwnd in hwnds:
        pid = wt.DWORD(0)
        _GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe = winapi.exe_name(int(pid.value))
        if not all_apps and exe not in WATCHED:
            continue
        _GetClassNameW(hwnd, buf, 256)
        out.append(Win(exe=exe, cls=buf.value, title=winapi.window_title(hwnd)))
    return out


class Presenter:
    """Presenter mode for the app: the switch, and the check for a share every few
    seconds. `apply(on, why)` makes the change in the panel and the pointer; it runs on
    the Qt thread (this is driven by a QTimer and by voice and the tray)."""

    def __init__(self, cfg, apply, *, windows=open_windows, clock=time.monotonic):
        self.cfg = cfg
        self.apply = apply
        self.windows = windows
        self.clock = clock
        self.switch = AutoSwitch(float(cfg.presenter.end_after_s))
        self.app_sharing: str | None = None
        self._failed = False

    @property
    def on(self) -> bool:
        return self.switch.on

    def set(self, text: str = "") -> bool:
        """Voice or tray: "on", "off", or "" to switch."""
        word = (text or "").strip().lower()
        want = True if word in ("on", "start", "true", "1") else \
            False if word in ("off", "stop", "false", "0") else None
        before = self.switch.on
        now = self.switch.manual(want)
        if now != before:
            self.apply(now, "asked")
        log.info("presenter: %s (asked)", "on" if now else "off")
        return now

    def poll(self) -> None:
        if not bool(self.cfg.presenter.auto_detect):
            return
        try:
            found = find_share(self.windows(), self.cfg.presenter.extra_share_titles)
            self._failed = False
        except Exception:
            if not self._failed:            # once, not every two seconds
                log.exception("presenter: reading the open windows failed")
            self._failed = True
            return
        if found != self.app_sharing:
            log.info("presenter: share %s", f"found ({found})" if found else "gone")
            self.app_sharing = found
        change = self.switch.observe(found is not None, self.clock())
        if change is not None:
            self.apply(change, "share found" if change else "share ended")
