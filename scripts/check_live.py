"""A live check of the panel on the real screens, without looking at the owner's windows.

What it does, in about five seconds:
  1. Puts the panel on every screen in turn and checks it landed on the right screen,
     inside the work area, at the right size for that screen's scaling.
  2. Puts a plain coloured backdrop exactly behind the panel and takes a picture of that
     one rectangle. If the panel is hidden from screenshots, the picture is all backdrop.
     The backdrop is on top of everything else, so no other window is in the picture.
  3. Checks the window that had the keyboard still has it.
  4. Sends the panel its own pause-shortcut message and checks it reacts.

Run:  .venv\\Scripts\\python.exe scripts\\check_live.py
"""
import ctypes
import ctypes.wintypes as wt
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from secondbrain import capture, config, winapi  # noqa: E402
from secondbrain.panel import SAMPLE_CARDS, Bus, Panel, qt_screen  # noqa: E402

BACKDROP = (18, 52, 86)
PostMessageW = winapi.user32.PostMessageW
PostMessageW.restype = wt.BOOL
PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]

results: list[tuple[bool, str]] = []
stole: list[bool] = []      # at each step: was one of our own windows in front?


def check(ok: bool, text: str) -> None:
    results.append((bool(ok), text))
    print(("PASS  " if ok else "FAIL  ") + text)


def pump(app, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def main() -> int:
    app = QApplication(sys.argv[:1])
    cfg = config.load()
    front_before = int(winapi.user32.GetForegroundWindow() or 0)
    mons = winapi.monitors(cfg.screens.by_refresh)
    print("Screens:", [(m["number"], m["device"], f'{m["hz"]} Hz', m["rect"],
                        "main" if m["primary"] else "") for m in mons])

    bus = Bus()
    panel = Panel(cfg, bus)
    for card in SAMPLE_CARDS[:3]:
        panel.add_card(dict(card))
    panel.set_status("watching", "Live check")
    pauses = []
    panel.pause_toggled.connect(lambda: pauses.append(1))

    # 1. Placement on every screen.
    first = True
    for m in mons:
        found = panel.place(m)
        if first:
            panel.show()
            first = False
        pump(app, 0.9)
        front = winapi.foreground()
        stole.append(bool(front and front.pid == winapi.own_pid()))
        hwnd = int(panel.winId())
        rect = winapi.window_rect(hwnd)
        on = panel.monitor_handle()
        scale = qt_screen(m).devicePixelRatio()
        want_w = round(int(cfg.panel.width) * scale)
        inside = winapi.clip(rect, m["work"]) == rect
        check(found and on == m["handle"], f"screen {m['number']}: panel is on the right screen")
        check(inside, f"screen {m['number']}: panel is inside the work area {rect}")
        check(panel._target is not None and all(abs(a - b) <= 3 for a, b in zip(rect, panel._target)),
              f"screen {m['number']}: in its corner (wanted {panel._target})")
        check(abs((rect[2] - rect[0]) - want_w) <= 3,
              f"screen {m['number']}: width {rect[2] - rect[0]} px at {scale:.2f}x scaling "
              f"(wanted {want_w})")
    check(not panel.problems, "window styles and pause shortcut set"
          + (": " + "; ".join(panel.problems) if panel.problems else ""))

    # 2. Hidden from screenshots. Backdrop first, panel on top of it.
    home = next((m for m in mons if m["number"] == int(cfg.panel.screen)), mons[0])
    panel.hide()
    panel.place(home)
    backdrop = QWidget()
    backdrop.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.WindowDoesNotAcceptFocus)
    backdrop.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    backdrop.setStyleSheet("background: rgb(%d, %d, %d);" % BACKDROP)
    backdrop.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    backdrop.setScreen(qt_screen(home))
    backdrop.setGeometry(panel.geometry().adjusted(-20, -20, 20, 20))
    backdrop.show()
    pump(app, 0.4)
    panel.show()
    pump(app, 0.6)
    rect = winapi.window_rect(int(panel.winId()))
    inner = (rect[0] + 4, rect[1] + 4, rect[2] - 4, rect[3] - 4)

    def backdrop_share():
        px = np.asarray(capture.grab(inner))
        return float(np.all(px == np.array(BACKDROP, dtype=np.uint8), axis=2).mean())

    # In screen shares when the switch is on, left out when off.
    panel.set_in_shares(True)
    pump(app, 0.4)
    share = backdrop_share()
    check(share < 0.5, f"switch on: panel shows in screen capture ({share:.1%} backdrop)")
    check(rect in panel.own_rects(), "the panel tells the watcher where it is")
    panel.set_in_shares(False)
    pump(app, 0.4)
    share = backdrop_share()
    check(share > 0.98, f"switch off: panel is hidden from screenshots ({share:.1%} backdrop)")
    panel.set_in_shares(bool(cfg.panel.in_screen_shares))
    img = capture.grab(inner)
    shrunk = capture.shrink(img, 1280)
    check(capture.png_bytes(shrunk)[:4] == b"\x89PNG" and not capture.mostly_black(capture.thumb(img)),
          f"capture works: {img.size[0]}x{img.size[1]} px, {capture.image_tokens(shrunk.size)} tokens")
    del img, shrunk
    backdrop.hide()

    # 3. Focus.
    # The owner may switch windows himself while this runs, so the test is not "the same
    # window is in front" but "none of OUR windows ever got the keyboard".
    front = winapi.foreground()
    stole.append(bool(front and front.pid == winapi.own_pid()))
    check(not any(stole), "our windows never took the keyboard"
          + ("" if int(front.hwnd if front else 0) == front_before
             else " (the window in front changed, but not to ours)"))

    # 4. Pause shortcut path (the message Windows sends when the keys are pressed).
    PostMessageW(int(panel.winId()), winapi.WM_HOTKEY, 1, 0)
    pump(app, 0.3)
    check(len(pauses) == 1, "pause shortcut message reaches the panel")

    panel.release()
    panel.hide()
    pump(app, 0.1)
    failed = [t for ok, t in results if not ok]
    print(f"\n{len(results) - len(failed)} of {len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
