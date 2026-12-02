"""The Windows calls Second Brain needs, in one place. Every call has its argument and
return types set, and every return value that can fail is checked (a Jarvis lesson).

Rectangles are in physical pixels. That is only true when the process is per-monitor
scaling aware: Qt sets that for the app; `be_dpi_aware()` does it for tools and tests."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import os
import sys
from dataclasses import dataclass

import psutil

log = logging.getLogger("secondbrain.winapi")

class _NoFunction:
    """Stands in for a Windows function on another OS: it takes restype and argtypes
    like the real one, and raises a clear error when it is called."""
    restype = None
    argtypes = None

    def __init__(self, name: str):
        self.__name__ = name

    def __call__(self, *args, **kwargs):
        raise OSError(f"{self.__name__}: Windows only")


class _NoDLL:
    """Stands in for a Windows DLL on another OS, so modules import (and tests run)
    there. Any function can be looked up; calling it raises OSError("Windows only")."""

    def __init__(self, name: str):
        self._name = name
        self._funcs: dict = {}

    def __getattr__(self, attr: str):
        if attr.startswith("__"):
            raise AttributeError(attr)
        return self._funcs.setdefault(attr, _NoFunction(f"{self._name}.{attr}"))


def load_dll(name: str):
    """The Windows DLL `name`, or a stub that raises OSError when used (not on Windows)."""
    if sys.platform == "win32":
        return ctypes.WinDLL(name, use_last_error=True)
    return _NoDLL(name)


# A callback type for EnumWindows and the like. Windows has WINFUNCTYPE; elsewhere the
# plain C one stands in so the module still imports.
WINFUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)

user32 = load_dll("user32")
kernel32 = load_dll("kernel32")
dwmapi = load_dll("dwmapi")

LONG_PTR = ctypes.c_ssize_t
HMONITOR = ctypes.c_void_p


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    def tuple(self) -> tuple[int, int, int, int]:
        return (self.left, self.top, self.right, self.bottom)


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", RECT), ("rcWork", RECT),
                ("dwFlags", wt.DWORD), ("szDevice", ctypes.c_wchar * 32)]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


class DEVMODEW(ctypes.Structure):
    # Only as far as the refresh rate (the same cut Jarvis uses in control.py).
    _fields_ = [("dmDeviceName", ctypes.c_wchar * 32), ("dmSpecVersion", ctypes.c_ushort),
                ("dmDriverVersion", ctypes.c_ushort), ("dmSize", ctypes.c_ushort),
                ("dmDriverExtra", ctypes.c_ushort), ("dmFields", ctypes.c_ulong),
                ("dmPositionX", ctypes.c_long), ("dmPositionY", ctypes.c_long),
                ("dmDisplayOrientation", ctypes.c_ulong),
                ("dmDisplayFixedOutput", ctypes.c_ulong), ("dmColor", ctypes.c_short),
                ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short),
                ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short),
                ("dmFormName", ctypes.c_wchar * 32), ("dmLogPixels", ctypes.c_ushort),
                ("dmBitsPerPel", ctypes.c_ulong), ("dmPelsWidth", ctypes.c_ulong),
                ("dmPelsHeight", ctypes.c_ulong), ("dmDisplayFlags", ctypes.c_ulong),
                ("dmDisplayFrequency", ctypes.c_ulong)]


MONITORENUMPROC = WINFUNCTYPE(wt.BOOL, HMONITOR, wt.HDC, ctypes.POINTER(RECT), wt.LPARAM)


def _sig(fn, restype, *argtypes):
    fn.restype = restype
    fn.argtypes = list(argtypes)
    return fn


_sig(user32.GetForegroundWindow, wt.HWND)
_sig(user32.GetWindowTextLengthW, ctypes.c_int, wt.HWND)
_sig(user32.GetWindowTextW, ctypes.c_int, wt.HWND, wt.LPWSTR, ctypes.c_int)
_sig(user32.GetClassNameW, ctypes.c_int, wt.HWND, wt.LPWSTR, ctypes.c_int)
_sig(user32.GetWindowThreadProcessId, wt.DWORD, wt.HWND, ctypes.POINTER(wt.DWORD))
_sig(user32.GetWindowRect, wt.BOOL, wt.HWND, ctypes.POINTER(RECT))
_sig(user32.IsIconic, wt.BOOL, wt.HWND)
_sig(user32.IsWindow, wt.BOOL, wt.HWND)
_sig(user32.MonitorFromWindow, HMONITOR, wt.HWND, wt.DWORD)
_sig(user32.GetMonitorInfoW, wt.BOOL, HMONITOR, ctypes.POINTER(MONITORINFOEXW))
_sig(user32.EnumDisplayMonitors, wt.BOOL, wt.HDC, ctypes.POINTER(RECT), MONITORENUMPROC, wt.LPARAM)
_sig(user32.EnumDisplaySettingsW, wt.BOOL, wt.LPCWSTR, wt.DWORD, ctypes.POINTER(DEVMODEW))
_sig(user32.GetLastInputInfo, wt.BOOL, ctypes.POINTER(LASTINPUTINFO))
_sig(user32.GetWindowLongPtrW, LONG_PTR, wt.HWND, ctypes.c_int)
_sig(user32.SetWindowLongPtrW, LONG_PTR, wt.HWND, ctypes.c_int, LONG_PTR)
_sig(user32.SetWindowPos, wt.BOOL, wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
     ctypes.c_int, ctypes.c_int, wt.UINT)
_sig(user32.SetWindowDisplayAffinity, wt.BOOL, wt.HWND, wt.DWORD)
_sig(user32.RegisterHotKey, wt.BOOL, wt.HWND, ctypes.c_int, wt.UINT, wt.UINT)
_sig(user32.UnregisterHotKey, wt.BOOL, wt.HWND, ctypes.c_int)
_sig(user32.SetProcessDpiAwarenessContext, wt.BOOL, ctypes.c_void_p)
_sig(user32.GetDpiForWindow, wt.UINT, wt.HWND)
_sig(dwmapi.DwmGetWindowAttribute, ctypes.c_long, wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD)
_sig(dwmapi.DwmSetWindowAttribute, ctypes.c_long, wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD)
_sig(kernel32.GetTickCount, wt.DWORD)
_sig(kernel32.CreateMutexW, wt.HANDLE, ctypes.c_void_p, wt.BOOL, wt.LPCWSTR)
_sig(kernel32.CreateEventW, wt.HANDLE, ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR)
_sig(kernel32.OpenEventW, wt.HANDLE, wt.DWORD, wt.BOOL, wt.LPCWSTR)
_sig(kernel32.SetEvent, wt.BOOL, wt.HANDLE)
_sig(kernel32.ResetEvent, wt.BOOL, wt.HANDLE)
_sig(kernel32.WaitForSingleObject, wt.DWORD, wt.HANDLE, wt.DWORD)
_sig(kernel32.CloseHandle, wt.BOOL, wt.HANDLE)

ERROR_ALREADY_EXISTS = 183
WAIT_OBJECT_0 = 0
EVENT_MODIFY_STATE = 0x0002
SYNCHRONIZE = 0x00100000

GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
HWND_TOPMOST = -1
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010
WDA_NONE, WDA_EXCLUDEFROMCAPTURE = 0x00, 0x11
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_WINDOW_CORNER_PREFERENCE = 33
WM_HOTKEY = 0x0312
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 1, 2, 4, 8, 0x4000

# The desktop and the taskbar: nothing to watch there.
SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


def be_dpi_aware() -> bool:
    """Per-monitor scaling awareness (v2) for a process with no Qt. Must run before any
    window exists. Qt 6 does this itself, so the app never calls it."""
    ok = bool(user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)))
    if not ok:
        log.info("winapi: scaling awareness was already set (error %d)", ctypes.get_last_error())
    return ok


# --- the window in front -------------------------------------------------------------

@dataclass(frozen=True)
class Window:
    hwnd: int
    title: str
    exe: str            # lower-case file name, "" if it couldn't be read
    pid: int
    cls: str
    rect: tuple[int, int, int, int]      # left, top, right, bottom
    monitor: int        # monitor handle
    minimized: bool

    @property
    def is_shell(self) -> bool:
        return self.cls in SHELL_CLASSES

    @property
    def size(self) -> tuple[int, int]:
        return (self.rect[2] - self.rect[0], self.rect[3] - self.rect[1])


_exe_names: dict[int, str] = {}


def exe_name(pid: int) -> str:
    name = _exe_names.get(pid)
    if name is None:
        try:
            name = psutil.Process(pid).name().lower()
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            name = ""
        if len(_exe_names) > 500:
            _exe_names.clear()
        _exe_names[pid] = name
    return name


def window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """The visible frame (without the invisible resize border Windows adds)."""
    r = RECT()
    hr = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS,
                                      ctypes.byref(r), ctypes.sizeof(r))
    if hr != 0 and not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    return r.tuple()


def window_title(hwnd: int) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def foreground() -> Window | None:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    rect = window_rect(hwnd)
    if rect is None:
        return None
    cls = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, cls, 256)
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    mon = user32.MonitorFromWindow(hwnd, 2)          # 2 = nearest monitor
    return Window(hwnd=int(hwnd), title=window_title(hwnd), exe=exe_name(pid.value),
                  pid=int(pid.value), cls=cls.value, rect=rect, monitor=int(mon or 0),
                  minimized=bool(user32.IsIconic(hwnd)))


def idle_seconds() -> float:
    """Seconds since the last key press or mouse move."""
    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    # Both are 32-bit tick counts that wrap after 49.7 days: subtract as unsigned.
    delta = (kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF
    if delta > 0x7FFFFFFF:      # a tick from the future (injected input): treat as now
        return 0.0
    return delta / 1000.0


# --- screens -------------------------------------------------------------------------

def _refresh(device: str) -> int:
    dm = DEVMODEW()
    dm.dmSize = ctypes.sizeof(DEVMODEW)
    if user32.EnumDisplaySettingsW(device, 0xFFFFFFFF, ctypes.byref(dm)):   # current mode
        return int(dm.dmDisplayFrequency)
    return 0


def monitors(by_refresh: list[int] | tuple[int, ...] = ()) -> list[dict]:
    """The screens with the owner's numbers: the first screen with each refresh rate in
    `by_refresh` takes that place, the rest follow left to right. Each: number, handle,
    device, rect, work (physical pixels), primary, hz."""
    found: list[dict] = []

    def cb(hmon, hdc, rect, data):
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(mi)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            found.append({"handle": int(hmon), "device": mi.szDevice,
                          "rect": mi.rcMonitor.tuple(), "work": mi.rcWork.tuple(),
                          "primary": bool(mi.dwFlags & 1)})
        return 1

    if not user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(cb), 0):
        log.error("winapi: EnumDisplayMonitors failed (error %d)", ctypes.get_last_error())
    found.sort(key=lambda m: (m["rect"][0], m["rect"][1]))
    order = [int(h) for h in by_refresh]
    used: set[int] = set()
    keys = {}
    for m in found:
        m["hz"] = _refresh(m["device"])
        if m["hz"] in order and m["hz"] not in used:
            used.add(m["hz"])
            keys[m["handle"]] = (0, order.index(m["hz"]), 0)
        else:
            keys[m["handle"]] = (1, m["rect"][0], m["rect"][1])
    found.sort(key=lambda m: keys[m["handle"]])
    for i, m in enumerate(found):
        m["number"] = i + 1
    return found


def monitor_rect(handle: int) -> tuple[int, int, int, int] | None:
    mi = MONITORINFOEXW()
    mi.cbSize = ctypes.sizeof(mi)
    if not handle or not user32.GetMonitorInfoW(handle, ctypes.byref(mi)):
        return None
    return mi.rcMonitor.tuple()


def clip(rect, bounds) -> tuple[int, int, int, int] | None:
    """`rect` cut down to `bounds`, or None when nothing is left."""
    l, t = max(rect[0], bounds[0]), max(rect[1], bounds[1])
    r, b = min(rect[2], bounds[2]), min(rect[3], bounds[3])
    return (l, t, r, b) if r > l and b > t else None


# --- our own window ------------------------------------------------------------------

def in_screen_shares(hwnd: int, visible: bool) -> bool:
    """Show a window to screen capture (Meet, Zoom, screenshots) or leave it out."""
    ok = bool(user32.SetWindowDisplayAffinity(hwnd, WDA_NONE if visible
                                              else WDA_EXCLUDEFROMCAPTURE))
    if not ok:
        log.error("winapi: couldn't %s the window in screen capture (error %d)",
                  "show" if visible else "hide", ctypes.get_last_error())
    return ok


def make_companion(hwnd: int, *, in_shares: bool = False) -> list[str]:
    """Make our panel a window that never takes the keyboard and stays on top. It is left
    out of screenshots and screen shares unless `in_shares` (
    "visible on a screen share ... in Google Meet or Zoom"). Returns what failed."""
    problems: list[str] = []
    ctypes.set_last_error(0)
    style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    want = style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST
    if want != style:
        ctypes.set_last_error(0)
        if user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, want) == 0 and ctypes.get_last_error():
            problems.append(f"couldn't set the no-focus style (error {ctypes.get_last_error()})")
    if not user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                               SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE):
        problems.append(f"couldn't keep the panel on top (error {ctypes.get_last_error()})")
    if not in_screen_shares(hwnd, in_shares):
        problems.append(f"couldn't {'show' if in_shares else 'hide'} the panel in screen "
                        f"shares (error {ctypes.get_last_error()})")
    corner = ctypes.c_int(2)        # rounded corners (Windows 11); harmless if unsupported
    dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE,
                                 ctypes.byref(corner), ctypes.sizeof(corner))
    for p in problems:
        log.error("winapi: %s", p)
    return problems


class _AccentPolicy(ctypes.Structure):
    _fields_ = [("AccentState", ctypes.c_int), ("AccentFlags", ctypes.c_int),
                ("GradientColor", ctypes.c_uint), ("AnimationId", ctypes.c_int)]


class _CompositionData(ctypes.Structure):
    _fields_ = [("Attribute", ctypes.c_int), ("Data", ctypes.c_void_p),
                ("SizeOfData", ctypes.c_size_t)]


def frosted_glass(hwnd: int, rgb: tuple[int, int, int], strength: float = 0.6) -> bool:
    """Blur whatever is behind the window and tint it, like frosted glass (Windows calls
    it acrylic). The window itself must have a see-through background. Returns False if
    this Windows can't do it, so the caller can fall back to a solid colour.

    Uses SetWindowCompositionAttribute, which Windows doesn't document but has shipped
    since Windows 10 1803 and which works for windows that never become active."""
    try:
        fn = user32.SetWindowCompositionAttribute
    except AttributeError:
        return False
    fn.restype = wt.BOOL
    fn.argtypes = [wt.HWND, ctypes.POINTER(_CompositionData)]
    alpha = round(255 * min(1.0, max(0.0, strength)))
    policy = _AccentPolicy()
    policy.AccentState = 4                  # blur behind, acrylic
    policy.AccentFlags = 2
    policy.GradientColor = (alpha << 24) | (rgb[2] << 16) | (rgb[1] << 8) | rgb[0]   # AABBGGRR
    data = _CompositionData()
    data.Attribute = 19                     # accent policy
    data.Data = ctypes.cast(ctypes.pointer(policy), ctypes.c_void_p)
    data.SizeOfData = ctypes.sizeof(policy)
    ok = bool(fn(hwnd, ctypes.byref(data)))
    if not ok:
        log.warning("winapi: frosted glass isn't available (error %d)", ctypes.get_last_error())
    corner = ctypes.c_int(2)                # keep the blur inside rounded corners
    dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE,
                                 ctypes.byref(corner), ctypes.sizeof(corner))
    return ok


def set_window_rect(hwnd: int, rect: tuple[int, int, int, int]) -> bool:
    """Move and size a window in real pixels, without giving it the keyboard."""
    ok = bool(user32.SetWindowPos(hwnd, None, rect[0], rect[1], rect[2] - rect[0],
                                  rect[3] - rect[1], 0x0004 | SWP_NOACTIVATE))   # NOZORDER
    if not ok:
        log.error("winapi: SetWindowPos failed (error %d)", ctypes.get_last_error())
    return ok


def keep_on_top(hwnd: int) -> None:
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)


def parse_hotkey(text: str) -> tuple[int, int] | None:
    """'ctrl+alt+b' -> (modifiers, virtual key), or None if it can't be read."""
    mods, vk = MOD_NOREPEAT, 0
    names = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT,
             "shift": MOD_SHIFT, "win": MOD_WIN}
    for part in (p.strip().lower() for p in text.split("+")):
        if part in names:
            mods |= names[part]
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
        elif part.startswith("f") and part[1:].isdigit() and 1 <= int(part[1:]) <= 24:
            vk = 0x70 + int(part[1:]) - 1
        elif part == "space":
            vk = 0x20
        elif part == "pause":
            vk = 0x13
        else:
            return None
    if not vk or mods == MOD_NOREPEAT:
        return None         # a bare key with no Ctrl / Alt / Win would swallow that key
    return mods, vk


# --- one copy at a time, and a clean stop ----------------------------------------------

MUTEX_NAME = "Local\\SecondBrainRunning"
STOP_EVENT = "Local\\SecondBrainStop"

_handles: list = []      # kept for the life of the process


def claim_single_instance(name: str = MUTEX_NAME) -> bool:
    """True if this is the only copy. Windows frees the claim if we crash."""
    ctypes.set_last_error(0)
    h = kernel32.CreateMutexW(None, False, name)
    already = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
    if not h:
        log.error("winapi: CreateMutex failed (error %d)", ctypes.get_last_error())
        return True         # don't refuse to start over a lock we couldn't make
    if already:
        kernel32.CloseHandle(h)
        return False
    _handles.append(h)
    return True


def is_running(name: str = MUTEX_NAME) -> bool:
    ctypes.set_last_error(0)
    h = kernel32.CreateMutexW(None, False, name)
    already = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
    if h:
        kernel32.CloseHandle(h)
    return already


def create_stop_event(name: str = STOP_EVENT):
    h = kernel32.CreateEventW(None, True, False, name)      # manual reset, not set
    if not h:
        log.error("winapi: CreateEvent failed (error %d)", ctypes.get_last_error())
        return None
    kernel32.ResetEvent(h)
    _handles.append(h)
    return h


def stop_requested(handle) -> bool:
    return bool(handle) and kernel32.WaitForSingleObject(handle, 0) == WAIT_OBJECT_0


def request_stop(name: str = STOP_EVENT) -> bool:
    """Ask the running copy to close. False if none is running."""
    h = kernel32.OpenEventW(EVENT_MODIFY_STATE, False, name)
    if not h:
        return False
    ok = bool(kernel32.SetEvent(h))
    kernel32.CloseHandle(h)
    return ok


def own_pid() -> int:
    return os.getpid()
