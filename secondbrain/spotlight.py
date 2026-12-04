"""The pointer on the screen he is working on: a ring around the thing a card is about,
an arrow, and a small bubble with the headline and one button.

Design note: "a very small floating screen on my main screen (if I allow it to
show which part, where, and what needs what change, with some arrow or something) ...
an implement button which I can instantly click, but it should also not be very
irritating, continuously appearing". And: "very flashy to show when I screen share".

So it appears by itself only for an important fix, at most once every couple of minutes,
fades away after a few seconds, and can be switched off. Any card with a place on the
screen has a "Show me" button that brings it up on demand. Unlike the panel it is left
visible in screen shares; the watcher doesn't look while it is up, so Second Brain never
studies its own pointer.

The ring lets clicks through to the window under it. Neither window takes the keyboard."""
from __future__ import annotations

import ctypes
import logging

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from . import actions, marks, winapi
from .panel import (GLASS_TINT, KINDS, _button, _plain, _rich, chip, paint_grain,
                    qt_screen, see_through)

log = logging.getLogger("secondbrain.spotlight")

PAD = 8             # the ring sits this far outside the thing it circles
GAP = 46            # room for the arrow between ring and bubble
BUBBLE_W = 320
TOUR_W = 370        # the model tour's bubble: larger type, read by people in a call
WS_EX_TRANSPARENT = 0x00000020
# In presenter mode the bubble shows no line from these cards: they come from his notes
# or from what he said. Quotes are never shown in the bubble at all.
PRIVATE_IN_BUBBLE = {"link", "saved", "heard", "search", "jot", "noted", "review", "journal", "better", "better_msg"}

BUBBLE_STYLE = """
#bubble { background: @BUBBLE@; border: 1px solid rgba(120, 175, 255, 170);
          border-radius: 12px; }
QLabel { color: #e6ebf5; background: transparent; }
#headline { font-size: 11pt; font-weight: 700; color: #ffffff; }
#change { color: #ffffff; font-family: "Cascadia Mono", Consolas, monospace; font-size: 9.5pt; }
#point { font-size: 9.5pt; color: #dbe2ef; }
QPushButton#primary { background: #2f7de1; color: #ffffff; border: none; border-radius: 7px;
                      padding: 5px 14px; font-size: 9.5pt; font-weight: 700; }
QPushButton#primary:hover { background: #4da2ff; }
QPushButton#second { background: #131d30; color: #cdd8ec; border: 1px solid #25385c;
                     border-radius: 7px; padding: 4px 12px; font-size: 9pt; }
QPushButton#second:hover { background: #1b2a47; color: #ffffff; }
#tourhead { font-size: 13pt; font-weight: 700; color: #ffffff; }
#tourpoint { font-size: 11pt; color: #e6ebf5; }
#step { color: #9fb0cc; font-size: 8.5pt; font-weight: 700; }
"""


def _floating(widget: QWidget) -> None:
    widget.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                          | Qt.WindowType.WindowStaysOnTopHint
                          | Qt.WindowType.WindowDoesNotAcceptFocus)
    widget.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)


def _no_focus(hwnd: int, *, click_through: bool, hide_from_capture: bool) -> None:
    style = winapi.user32.GetWindowLongPtrW(hwnd, winapi.GWL_EXSTYLE)
    want = style | winapi.WS_EX_NOACTIVATE | winapi.WS_EX_TOOLWINDOW | winapi.WS_EX_TOPMOST
    if click_through:
        want |= WS_EX_TRANSPARENT
    if want != style:
        ctypes.set_last_error(0)
        if winapi.user32.SetWindowLongPtrW(hwnd, winapi.GWL_EXSTYLE, want) == 0 \
                and ctypes.get_last_error():
            log.error("spotlight: couldn't set the window style (error %d)",
                      ctypes.get_last_error())
    winapi.keep_on_top(hwnd)
    if hide_from_capture and not winapi.user32.SetWindowDisplayAffinity(
            hwnd, winapi.WDA_EXCLUDEFROMCAPTURE):
        log.error("spotlight: couldn't hide it from screenshots (error %d)",
                  ctypes.get_last_error())


class _Ring(QWidget):
    """A transparent window that draws the ring and the arrow. Clicks go through it."""

    def __init__(self):
        super().__init__()
        _floating(self)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.colour = QColor("#4da2ff")
        self.ring = QRectF()
        self.arrow: tuple[QPointF, QPointF] | None = None
        self.glow = 1.0

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        soft = QColor(self.colour)
        soft.setAlphaF(0.10 + 0.22 * self.glow)
        p.setPen(QPen(soft, 9))
        p.drawRoundedRect(self.ring, 8, 8)
        line = QColor(self.colour)
        line.setAlphaF(0.75 + 0.25 * self.glow)
        p.setPen(QPen(line, 2.5))
        p.drawRoundedRect(self.ring, 8, 8)
        if self.arrow:
            start, tip = self.arrow
            p.setPen(QPen(line, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(start, tip)
            dx, dy = tip.x() - start.x(), tip.y() - start.y()
            length = max(1.0, (dx * dx + dy * dy) ** 0.5)
            ux, uy = dx / length, dy / length
            back = QPointF(tip.x() - ux * 11, tip.y() - uy * 11)
            head = QPolygonF([tip, QPointF(back.x() - uy * 6, back.y() + ux * 6),
                              QPointF(back.x() + uy * 6, back.y() - ux * 6)])
            p.setBrush(line)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawPolygon(head)
        p.end()


class _GlassFrame(QFrame):
    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        paint_grain(self)


class _Bubble(QWidget):
    def __init__(self, font: QFont, opacity: float = 0.74):
        super().__init__()
        _floating(self)
        self.setFont(font)
        self.setStyleSheet(BUBBLE_STYLE.replace("@BUBBLE@", see_through((10, 13, 19), opacity)))
        self.frame = _GlassFrame(self)
        self.frame.setObjectName("bubble")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.frame)
        self.box = QVBoxLayout(self.frame)
        self.box.setContentsMargins(14, 12, 14, 12)
        self.box.setSpacing(7)

    def fill(self, card: dict, on_do, on_close, *, presenter: bool = False,
             on_next=None) -> None:
        while self.box.count():
            item = self.box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                while item.layout().count():
                    w = item.layout().takeAt(0).widget()
                    if w:
                        w.deleteLater()
        top = QHBoxLayout()
        top.addWidget(chip(card.get("kind", "fix")))
        top.addStretch(1)
        if card.get("tour"):
            self._fill_tour(card, top, on_next, on_close)
            return
        self.box.addLayout(top)
        hidden = presenter and bool(card.get("model_check"))
        self.box.addWidget(_plain("Hidden while you present" if hidden
                                  else card.get("headline", ""), "headline"))
        action = card.get("action")
        if action:
            self.box.addWidget(_plain(actions.describe(action), "change"))
        elif card.get("points") and not (presenter and (card.get("kind") in PRIVATE_IN_BUBBLE
                                                      or card.get("model_check"))):
            colour = KINDS.get(card.get("kind", "fix"), ("", "#4da2ff"))[1]
            self.box.addWidget(_rich(marks.first_line(card["points"]), "point", colour))
        row = QHBoxLayout()
        row.setSpacing(6)
        if action:
            row.addWidget(_button("Implement" if action["kind"] == "excel_set" else "Copy",
                                  "primary", on_do))
        row.addWidget(_button("Dismiss", "second", on_close))
        row.addStretch(1)
        self.box.addLayout(row)
        self.setFixedWidth(BUBBLE_W)
        self.adjustSize()

    def _fill_tour(self, card: dict, top, on_next, on_stop) -> None:
        """One stop of the model tour: "3 of 7", the cell's name and address, one line,
        then Next and Stop."""
        top.addWidget(_plain(card.get("step", ""), "step", wrap=False))
        self.box.addLayout(top)
        self.box.addWidget(_plain(card.get("headline", ""), "tourhead"))
        if card.get("cell"):
            self.box.addWidget(_plain(card["cell"], "change"))
        if card.get("points"):
            self.box.addWidget(_rich(card["points"][0], "tourpoint", KINDS["tour"][1]))
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(_button("Next", "primary", on_next or (lambda: None)))
        row.addWidget(_button("Stop", "second", on_stop))
        row.addStretch(1)
        self.box.addLayout(row)
        self.setFixedWidth(TOUR_W)
        self.adjustSize()


class Spotlight(QObject):
    implement = Signal(dict)
    closed = Signal()
    tour_next = Signal()        # the model tour's Next button (tour.py)
    tour_stop = Signal()        # its Stop button

    def __init__(self, cfg, font: QFont):
        super().__init__()
        self.cfg = cfg
        self.presenter = False  # presenter mode: no line from his notes in the bubble
        self.ring = _Ring()
        self.bubble = _Bubble(font, float(cfg.spotlight.opacity))
        self.card: dict | None = None
        self._styled = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self._pulse = QVariantAnimation(self)
        self._pulse.setStartValue(0.0)
        self._pulse.setKeyValueAt(0.5, 1.0)
        self._pulse.setEndValue(0.0)
        self._pulse.setDuration(1400)
        self._pulse.setLoopCount(-1)
        self._pulse.valueChanged.connect(self._on_pulse)

    @property
    def visible(self) -> bool:
        return self.card is not None

    def _on_pulse(self, value) -> None:
        self.ring.glow = float(value)
        self.ring.update()

    def show_for(self, card: dict, mon: dict, *, seconds: float | None = None) -> bool:
        """Point at card['target'] (a rectangle in real screen pixels) on screen `mon`.
        It goes by itself after `seconds` (the [spotlight] setting when not given). A
        card with "tour" set gets the tour's bubble: Next and Stop."""
        target = card.get("target")
        screen = qt_screen(mon)
        if not target or screen is None:
            return False
        self.hide()
        s = float(screen.devicePixelRatio())
        g = screen.geometry()
        area = screen.availableGeometry()

        def to_qt(px: float, py: float) -> tuple[float, float]:
            # Real pixels to Qt's units on this screen (they differ on a scaled screen).
            return (g.left() + (px - mon["rect"][0]) / s, g.top() + (py - mon["rect"][1]) / s)

        l, t = to_qt(target[0], target[1])
        r, b = to_qt(target[2], target[3])
        ring = QRectF(l - PAD, t - PAD, (r - l) + 2 * PAD, (b - t) + 2 * PAD)

        if card.get("tour"):
            self.bubble.fill(card, self._do, self._end_tour, presenter=self.presenter,
                             on_next=self.tour_next.emit)
        else:
            self.bubble.fill(card, self._do, self.hide, presenter=self.presenter)
        bw, bh = self.bubble.width(), self.bubble.height()
        # Bubble to the right of the ring if it fits, else left, else below, else above.
        cy = ring.center().y()
        by = min(max(area.top() + 8, cy - bh / 2), area.bottom() - bh - 8)
        if ring.right() + GAP + bw <= area.right() - 8:
            bx, side = ring.right() + GAP, "right"
        elif ring.left() - GAP - bw >= area.left() + 8:
            bx, side = ring.left() - GAP - bw, "left"
        else:
            bx = min(max(area.left() + 8, ring.center().x() - bw / 2), area.right() - bw - 8)
            if ring.bottom() + GAP + bh <= area.bottom() - 8:
                by, side = ring.bottom() + GAP, "below"
            else:
                by, side = max(area.top() + 8, ring.top() - GAP - bh), "above"

        # The ring window covers the ring and the arrow's path to the bubble.
        if side == "right":
            start, tip = QPointF(bx - 4, by + bh / 2), QPointF(ring.right() + 5, cy)
        elif side == "left":
            start, tip = QPointF(bx + bw + 4, by + bh / 2), QPointF(ring.left() - 5, cy)
        elif side == "below":
            start, tip = (QPointF(bx + bw / 2, by - 4),
                          QPointF(ring.center().x(), ring.bottom() + 5))
        else:
            start, tip = (QPointF(bx + bw / 2, by + bh + 4),
                          QPointF(ring.center().x(), ring.top() - 5))
        cover = ring.adjusted(-8, -8, 8, 8).united(QRectF(start, tip).normalized()
                                                   .adjusted(-10, -10, 10, 10))
        origin = cover.topLeft()
        self.ring.ring = ring.translated(-origin)
        self.ring.arrow = (start - origin, tip - origin)
        self.ring.colour = QColor(KINDS.get(card.get("kind", "fix"), ("", "#4da2ff"))[1])
        for w, rect in ((self.ring, cover), (self.bubble, QRectF(bx, by, bw, bh))):
            if w.windowHandle() is not None:
                w.windowHandle().setScreen(screen)
            else:
                w.setScreen(screen)
            w.setGeometry(round(rect.left()), round(rect.top()),
                          round(rect.width()), round(rect.height()))
            w.show()
        if not self._styled:
            hide = not bool(self.cfg.spotlight.in_screen_shares)
            _no_focus(int(self.ring.winId()), click_through=True, hide_from_capture=hide)
            _no_focus(int(self.bubble.winId()), click_through=False, hide_from_capture=hide)
            winapi.frosted_glass(int(self.bubble.winId()), GLASS_TINT,
                                 float(self.cfg.panel.blur_tint))
            self._styled = True
        else:
            winapi.keep_on_top(int(self.ring.winId()))
            winapi.keep_on_top(int(self.bubble.winId()))
        self.card = card
        self._pulse.start()
        wait = float(self.cfg.spotlight.seconds) if seconds is None else float(seconds)
        self._timer.start(int(wait * 1000))
        log.info("spotlight: shown for a %s card, bubble %s of the ring", card.get("kind"), side)
        return True

    def _do(self) -> None:
        card = self.card
        self.hide()
        if card is not None:
            self.implement.emit(card)

    def _end_tour(self) -> None:
        self.hide()
        self.tour_stop.emit()

    def hide(self) -> None:
        if self.card is None:
            return
        self.card = None
        self._timer.stop()
        self._pulse.stop()
        self.ring.hide()
        self.bubble.hide()
        self.closed.emit()
