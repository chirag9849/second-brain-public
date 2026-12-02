"""Look at the frosted-glass panel over a busy background, without the owner's windows.

Puts a striped backdrop with text on one screen, the panel (with sample cards) on top of
it, and takes a picture of the backdrop's rectangle. For this test only, the panel is
made visible to screenshots; the real app keeps it hidden from them.

Run:  .venv\\Scripts\\python.exe scripts\\check_glass.py <picture.png>
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from secondbrain import capture, config, winapi  # noqa: E402
from secondbrain.panel import SAMPLE_CARDS, Bus, Panel, qt_screen  # noqa: E402


class Busy(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

    def paintEvent(self, event):
        p = QPainter(self)
        colours = ["#ffffff", "#f4f4f4", "#1e88e5", "#ffffff", "#e53935", "#fdd835", "#ffffff"]
        for i in range(0, self.height(), 46):
            p.fillRect(0, i, self.width(), 46, QColor(colours[(i // 46) % len(colours)]))
        p.setPen(QColor("#111111"))
        p.setFont(QFont("Segoe UI", 15))
        for i in range(0, self.height(), 46):
            p.drawText(20, i + 30, "A busy page with lines of dark text behind the panel, "
                                   "row %d of a spreadsheet or an article." % (i // 46 + 1))
        p.end()


def pump(app, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def main() -> int:
    out = next((a for a in sys.argv[1:] if not a.startswith("--")), "glass.png")
    app = QApplication(sys.argv[:1])
    cfg = config.load()
    mons = winapi.monitors(cfg.screens.by_refresh)
    mon = next((m for m in mons if m["number"] == int(cfg.panel.screen)), mons[0])
    screen = qt_screen(mon)
    panel = Panel(cfg, Bus())
    now = time.time()
    for i, card in enumerate(SAMPLE_CARDS):
        panel.add_card(dict(card, ts=now - 60 * (len(SAMPLE_CARDS) - i) ** 2))
        if card["kind"] == "fix":
            panel._order[-1].toggle_keep()          # a kept card stays open
    heard = next(c for c in panel._order if c.data["kind"] == "heard")
    heard.remove.emit(heard)                        # shows "Removed 1 card  Bring back"
    box = None
    if "--search" in sys.argv:
        # A SEARCH card from made-up passages, and the search box drawn where it opens
        # (shown without taking the keyboard, and visible to this picture only).
        from types import SimpleNamespace as P
        from secondbrain.search import SearchBox, hits_card
        text = ("Analysts cap the terminal growth rate at the long run nominal growth of "
                "the economy, because a firm growing faster forever would become the economy.")
        found = [P(title="Why terminal growth decides most of a DCF", topic="Valuation and "
                   "corporate finance", last_read="2026-11-18T21:04", path="x", text=text),
                 P(title="Damodaran on mature company growth", topic="Valuation and corporate "
                   "finance", last_read="2026-11-12T09:40", path="y",
                   text="Mature companies should see growth converge to the risk free rate.")]
        panel.add_card(hits_card("terminal growth", found))
        box = SearchBox(panel.font())
        box.edit.setText("terminal growth")
        box.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    panel.set_status("watching", "Watching Excel")
    panel.set_spend("Rs 3.40 of Rs 200 today")
    panel.place(mon)
    back = Busy()
    back.setScreen(screen)
    back.setGeometry(panel.geometry().adjusted(-140, -20, 20, 20))
    back.show()
    pump(app, 0.3)
    panel.show()
    pump(app, 0.5)
    panel._scroll_to_end()
    pump(app, 0.3)
    if box is not None:
        g = panel.geometry()
        box.setScreen(screen)
        box.setGeometry(g.left() + 10, g.top() + panel.header.geometry().bottom() + 6,
                        g.width() - 20, box.sizeHint().height())
        box.show()
        pump(app, 0.3)
    winapi.user32.SetWindowDisplayAffinity(int(panel.winId()), winapi.WDA_NONE)
    pump(app, 0.5)
    img = capture.grab(winapi.window_rect(int(back.winId())))
    img.save(out)
    print("glass on:", panel._glass, "| picture", img.size, "saved to", out)
    panel.release()
    panel.hide()
    back.hide()
    if box is not None:
        box.hide()
    pump(app, 0.1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
