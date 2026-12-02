"""A live check of the on-screen pointer (ring, arrow, bubble) on a plain backdrop.

For each screen it puts up a backdrop with one drawn "cell", points at that cell, takes
a picture of the backdrop only (nothing of the owner's windows is in it), and checks the
ring is around the cell, the bubble is inside the screen, and nothing took the keyboard.
The picture for each screen is saved next to this script's output folder so the layout
can be looked at.

Run:  .venv\\Scripts\\python.exe scripts\\check_pointer.py <folder for pictures>
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from secondbrain import capture, config, winapi  # noqa: E402
from secondbrain.panel import SAMPLE_CARDS, qt_screen  # noqa: E402
from secondbrain.spotlight import Spotlight  # noqa: E402

BACK = (18, 52, 86)
CELL = (230, 230, 230)
results = []


def check(ok, text):
    results.append(bool(ok))
    print(("PASS  " if ok else "FAIL  ") + text)


def pump(app, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


class Backdrop(QWidget):
    """A flat colour with one light rectangle (the "cell") at a known place."""

    def __init__(self, cell_rect):
        super().__init__()
        self.cell = cell_rect
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(*BACK))
        p.fillRect(*self.cell, QColor(*CELL))
        p.end()


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    app = QApplication(sys.argv[:1])
    cfg = config.load()
    mons = winapi.monitors(cfg.screens.by_refresh)
    spot = Spotlight(cfg, app.font())
    clicked = []
    spot.implement.connect(clicked.append)
    stole = []
    card = dict(SAMPLE_CARDS[1])

    for m in mons:
        screen = qt_screen(m)
        s = float(screen.devicePixelRatio())
        g = screen.availableGeometry()
        # Backdrop: 900 x 520 in Qt units, a little in from the screen's corner. Once near
        # the right edge too, so the bubble has to go to the left of the ring.
        for name, bx, cell in (("left", g.left() + 60, (300, 220, 160, 30)),
                               ("right", g.right() - 960, (700, 220, 160, 30))):
            back = Backdrop(cell)
            back.setScreen(screen)
            back.setGeometry(bx, g.top() + 60, 900, 520)
            back.show()
            pump(app, 0.4)
            brect = winapi.window_rect(int(back.winId()))
            # The cell in real pixels.
            target = (round(brect[0] + cell[0] * s), round(brect[1] + cell[1] * s),
                      round(brect[0] + (cell[0] + cell[2]) * s),
                      round(brect[1] + (cell[1] + cell[3]) * s))
            card["target"] = target
            shown = spot.show_for(card, m)
            pump(app, 0.7)
            front = winapi.foreground()
            stole.append(bool(front and front.pid == winapi.own_pid()))
            img = capture.grab(brect)
            img.save(out / f"pointer-screen{m['number']}-{name}.png")
            px = np.asarray(img).astype(int)
            tag = f"screen {m['number']} ({s:.2f}x), {name}"
            check(shown, f"{tag}: pointer shown")
            # Ring: coloured pixels just outside the cell on all four sides, and the
            # cell itself untouched in its middle.
            x0, y0 = target[0] - brect[0], target[1] - brect[1]
            x1, y1 = target[2] - brect[0], target[3] - brect[1]
            pad = round(8 * s)

            def reddish(yy, xx):
                r, gg, b = px[yy, xx]
                return r > 150 and r - b > 40           # the fix card's colour, not backdrop
            mid_y, mid_x = (y0 + y1) // 2, (x0 + x1) // 2
            sides = [any(reddish(mid_y, x0 - pad + d) for d in range(-4, 5)),
                     any(reddish(mid_y, x1 + pad + d) for d in range(-4, 5)),
                     any(reddish(y0 - pad + d, mid_x) for d in range(-4, 5)),
                     any(reddish(y1 + pad + d, mid_x) for d in range(-4, 5))]
            check(all(sides), f"{tag}: ring is around the cell (left, right, top, bottom: {sides})")
            check(tuple(px[mid_y, mid_x]) == CELL, f"{tag}: the cell itself is not covered")
            bub = winapi.window_rect(int(spot.bubble.winId()))
            check(winapi.clip(bub, m["work"]) == bub, f"{tag}: bubble is inside the screen {bub}")
            overlaps = winapi.clip(bub, (target[0] - pad, target[1] - pad,
                                         target[2] + pad, target[3] + pad))
            check(overlaps is None, f"{tag}: bubble doesn't cover the cell")
            want_w = round(320 * s)
            check(abs((bub[2] - bub[0]) - want_w) <= 4,
                  f"{tag}: bubble width {bub[2] - bub[0]} px (wanted {want_w})")
            spot.hide()
            pump(app, 0.15)
            check(not spot.visible and not spot.bubble.isVisible(), f"{tag}: hides")
            back.hide()
            back.deleteLater()
            pump(app, 0.1)

    check(not any(stole), "our windows never took the keyboard")
    spot.show_for(card, mons[0])
    pump(app, 0.2)
    spot._do()
    pump(app, 0.1)
    check(len(clicked) == 1 and not spot.visible, "Implement on the bubble reports the card and closes it")
    print(f"\n{sum(results)} of {len(results)} checks passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
