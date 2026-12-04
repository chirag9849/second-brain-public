"""The panel: a small always-on-top window on a screen the owner isn't working on.

It never takes the keyboard (clicks on its buttons still work), it is left out of its
own screenshots, and it shows text only: what a model wrote is never rendered as a link
or a picture.

A card says which screen and app it is about, what kind of thing it is (colour and
label), a headline, a few points, the quote it rests on, and, when there is one, the
exact change an Implement button will make."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import html
import logging
import sys
import time
from pathlib import Path

from PySide6.QtCore import (QAbstractNativeEventFilter, QObject, QPointF, QRectF, Qt, QTimer,
                            Signal)
from PySide6.QtGui import (QColor, QFont, QGuiApplication, QIcon, QImage, QPainter,
                           QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import (QAbstractButton, QApplication, QFrame, QHBoxLayout, QLabel,
                               QMenu, QPushButton, QScrollArea, QSizePolicy, QSystemTrayIcon,
                               QVBoxLayout, QWidget)

from . import actions, marks, winapi

log = logging.getLogger("secondbrain.panel")

# kind -> (label on the chip, colour). One colour per kind, used for the chip, the
# stripe down the card's left edge and the bullets, so a glance tells them apart.
KINDS = {
    "fix": ("FIX", "#ff6b6b"),
    "check": ("CHECK", "#f2c14e"),
    "improve": ("IMPROVE", "#4da2ff"),
    "faster": ("FASTER WAY", "#6fe3b2"),
    "link": ("FROM YOUR NOTES", "#a99cff"),
    "learn": ("LEARN", "#7fd8ff"),         # something on top of what he reads (2026-11-25)
    "answer": ("ANSWER", "#5ad1e6"),
    "saved": ("SAVED", "#8b7bff"),
    "heard": ("YOU SAID", "#c9a15a"),
    "error": ("PROBLEM", "#ff8585"),
    "note": ("SECOND BRAIN", "#8fa3c4"),
    "search": ("SEARCH", "#e88cf0"),
    "noted": ("NOTED", "#e0b866"),     # "Hey Jarvis, note this" (2026-11-20)
    "review": ("REVIEW", "#b5e655"),       # day and week in review (review.py)
    "tour": ("MODEL TOUR", "#ffb86b"),     # walking through the model (tour.py)
    "better": ("BETTER PROMPT", "#ffd479"),    # the draft he is typing in Claude (2026-11-28)
    "better_msg": ("BETTER MESSAGE", "#ffc27a"),   # the message he is writing in WhatsApp
    "recall": ("REMEMBER", "#9ee6c9"),     # spaced recall (recall.py), on by default
}

# Kinds that quote his drafts or his notes: a title only in presenter mode and during a
# screen share, whatever `presenter.private_kinds` in his config.toml says (check, 2026-12-04).
ALWAYS_PRIVATE = frozenset({"better", "better_msg", "recall"})

# @PANEL@ and @CARD@ are filled in from the settings: the backgrounds are see-through
# ("slightly transparent") while the text stays solid.
STYLE = """
#panel { background: @PANEL@; border: 1px solid rgba(255, 255, 255, 46);
         border-radius: 12px; }
QLabel { color: #e6ebf5; background: transparent; }
#title { color: #6f7c96; font-size: 8.5pt; font-weight: 700; }
#status { font-weight: 600; }
#spend, #hint, #today { color: #7f8aa3; font-size: 8.5pt; }
QPushButton#askbar { background: rgba(14, 20, 32, 150); color: #8fa0bd; text-align: left;
                     border: 1px solid #2c5f6b; border-radius: 9px; padding: 6px 10px;
                     font-size: 9pt; min-width: 0px; }
QPushButton#askbar:hover { border-color: #5ad1e6; color: #c9d6ea; }
#waiting { background: rgba(14, 32, 44, 225); border: 1px solid #5ad1e6;
           border-radius: 9px; }
#waittitle { color: #5ad1e6; font-size: 9.5pt; font-weight: 700; }
#waittext { color: #c9d6ea; font-size: 9pt; }
#subhead { font-size: 9pt; font-weight: 800; }
#stepmark { font-size: 10pt; font-weight: 800; }
#iconmark { font-size: 10pt; }
#rule { background: #162238; max-height: 1px; min-height: 1px; }
QPushButton#icon { background: transparent; color: #9fb0cc; border: none; min-width: 0px;
                   padding: 2px 7px; font-size: 9pt; border-radius: 6px; }
QPushButton#icon:hover { color: #ffffff; background: #16233b; }
#card { background: @CARD@; border: 1px solid #1a2740; border-radius: 10px; }
#important { color: #0a0d13; background: #ff6b6b; border-radius: 4px; padding: 1px 6px;
             font-size: 7.5pt; font-weight: 800; }
#when { color: #8390a8; font-size: 8pt; }
#mini { font-size: 10pt; font-weight: 600; color: #e6ebf5; }
#hittitle { font-size: 9.5pt; font-weight: 700; color: #ffffff; }
QPushButton#openhit { background: #131d30; color: #cdd8ec; border: 1px solid #25385c;
                      border-radius: 6px; padding: 1px 9px; font-size: 8.5pt; }
QPushButton#openhit:hover { background: #1b2a47; color: #ffffff; }
#done { color: #0a0d13; background: #6fe3b2; border-radius: 4px; padding: 1px 6px;
        font-size: 7.5pt; font-weight: 800; }
#presenting { color: #0a0d13; background: #ff5d73; border-radius: 4px; padding: 1px 7px;
              font-size: 7.5pt; font-weight: 800; }
#empty { color: #8390a8; font-size: 9.5pt; }
#undobar { background: rgba(20, 30, 48, 220); border: 1px solid #25385c; border-radius: 8px; }
#undotext { color: #cdd8ec; font-size: 9pt; }
#where { color: #7f8aa3; font-size: 8.5pt; }
#headline { font-size: 11.5pt; font-weight: 700; color: #ffffff; }
#point { font-size: 10pt; color: #dbe2ef; }
#why { color: #9aa7bf; font-size: 9pt; }
#quotebox { background: #0c1220; border-left: 2px solid #a99cff; border-radius: 4px; }
#quote { color: #c5cde0; font-size: 9pt; font-style: italic; }
#source { color: #8fa3c4; font-size: 8.5pt; }
#actionbox { background: #0b1626; border: 1px solid #1f3558; border-radius: 8px; }
#change { color: #ffffff; font-family: "Cascadia Mono", Consolas, monospace; font-size: 9.5pt; }
#result { color: #6fe3b2; font-size: 8.5pt; }
#result[bad="true"] { color: #ff8585; }
QPushButton#primary { background: #2f7de1; color: #ffffff; border: none; border-radius: 7px;
                      padding: 5px 14px; font-size: 9.5pt; font-weight: 700; }
QPushButton#primary:hover { background: #4da2ff; }
QPushButton#primary:disabled { background: #1a2740; color: #6f7c96; }
QPushButton#second { background: #131d30; color: #cdd8ec; border: 1px solid #25385c;
                     border-radius: 7px; padding: 4px 12px; font-size: 9pt; }
QPushButton#second:hover { background: #1b2a47; color: #ffffff; }
QPushButton#fb { background: transparent; color: #6f7c96; border: none; padding: 1px 6px;
                 font-size: 8pt; }
QPushButton#fb:hover { color: #ffffff; }
QPushButton#fb:disabled { color: #4da2ff; }
QScrollArea, #feed { border: none; background: transparent; }
QTextBrowser#notetext { background: @CARD@; border: 1px solid #25385c; border-radius: 10px;
                        color: #cdd8ec; font-size: 9.5pt; padding: 4px 8px; }
QScrollBar:vertical { width: 8px; background: transparent; margin: 2px; }
QScrollBar::handle:vertical { background: #22345a; border-radius: 3px; min-height: 28px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
"""

DOT = {"watching": "#3ddc97", "thinking": "#4da2ff", "paused": "#f2c14e",
       "idle": "#5d6a84", "blocked": "#5d6a84", "capped": "#f2c14e", "error": "#ff6b6b"}
FEEDBACK = [("useful", "Useful"), ("not now", "Not now"), ("never here", "Never for this app")]


class Bus(QObject):
    """How worker threads talk to the panel. Emitting a signal from any thread is safe;
    touching a widget from one is not."""
    status = Signal(str, str)               # state, text
    card = Signal(dict)
    card_result = Signal(str, bool, str, bool)      # card id, ok, message, can undo
    spend = Signal(str)
    hint = Signal(str)
    today = Signal(object)                  # [(count, words, card kind)], journal.TodayCounts
    ask_done = Signal()                     # a typed question got its reply: end the loading


def see_through(rgb: tuple[int, int, int], opacity: float) -> str:
    """A colour for a style sheet, with how solid it is (0.3 to 1)."""
    alpha = round(255 * min(1.0, max(0.3, float(opacity))))
    return f"rgba({rgb[0]}, {rgb[1]}, {rgb[2]}, {alpha})"


# Presenter mode (presenter.py): the cards' text sizes, larger, so people in a call can
# read them. Laid over STYLE: the same names, later in the sheet, win.
PRESENTER_SIZES = {"headline": 11.5, "point": 10.0, "mini": 10.0, "where": 8.5,
                   "why": 9.0, "change": 9.5, "hittitle": 9.5, "subhead": 9.0,
                   "stepmark": 10.0, "iconmark": 10.0}
# What a private card shows instead of its text while presenting.
VEILS = {"heard": "What you said is hidden while you present",
         "search": "Search results are hidden while you present",
         "noted": "Your note is hidden while you present",
         "jot": "Your note is hidden while you present",
         "review": "Your review is hidden while you present",
         "journal": "Your review is hidden while you present",
         "better": "Your prompt is hidden while you present",
         "better_msg": "Your message is hidden while you present",
         "recall": "Your notes are hidden while you present"}


def presenter_style(scale: float) -> str:
    s = max(1.0, min(2.0, float(scale)))
    return "\n".join(f"#{name} {{ font-size: {pt * s:.1f}pt; }}"
                     for name, pt in PRESENTER_SIZES.items())


GLASS_TINT = (10, 13, 19)
_grain = None


def grain() -> QPixmap:
    """A fine speckle laid over the glass ("glass morph and slight
    noise in the background"). Made once; the same pattern every run."""
    global _grain
    if _grain is None:
        import numpy as np
        rng = np.random.default_rng(7)
        n = 128
        shade = rng.integers(0, 256, (n, n), dtype=np.uint8)
        alpha = rng.integers(0, 15, (n, n), dtype=np.uint8)         # barely there
        pixels = np.dstack([shade, shade, shade, alpha])            # blue, green, red, alpha
        image = QImage(pixels.tobytes(), n, n, 4 * n, QImage.Format.Format_ARGB32)
        _grain = QPixmap.fromImage(image.copy())
    return _grain


def paint_grain(widget: QWidget, radius: float = 12.0) -> None:
    p = QPainter(widget)
    path = QPainterPath()
    path.addRoundedRect(QRectF(widget.rect()), radius, radius)
    p.setClipPath(path)
    p.drawTiledPixmap(widget.rect(), grain())
    p.end()


def _plain(text: str, name: str, *, wrap: bool = True) -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)        # never rich text from a model
    label.setWordWrap(wrap)
    label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
    return label


def _rich(text: str, name: str, colour: str) -> QLabel:
    """A line with its emphasis shown: bold key words in the card's colour, the thing to
    change underlined. The HTML comes from marks.rich, which escapes everything the
    model wrote, and the label can't open links."""
    label = QLabel(marks.rich(text, colour))
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setOpenExternalLinks(False)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
    label.setWordWrap(True)
    label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
    return label


def card_style(colour: str, alpha: float) -> str:
    """Each kind of card is washed in its own colour: a tinted background, a border in
    that colour and a thick stripe, so the kind is clear before a word is read."""
    c = QColor(colour)
    base = (16, 22, 31)
    mix = [round(0.84 * b + 0.16 * k) for b, k in zip(base, (c.red(), c.green(), c.blue()))]
    return (f"#card {{ background: {see_through(tuple(mix), alpha)}; "
            f"border: 1px solid rgba({c.red()}, {c.green()}, {c.blue()}, 90); "
            f"border-left: 4px solid {colour}; border-radius: 10px; }}")


def _button(text: str, name: str, slot) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName(name)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    b.clicked.connect(lambda _=False: slot())
    return b


class IconButton(QAbstractButton):
    """A small drawn icon: "close" (an X), "keep" (a bookmark, filled when on) or "fold"
    (a chevron, pointing down when the card is folded). Drawn rather than taken from a
    font, so it looks the same on every Windows."""

    def __init__(self, shape: str, slot, *, colour: str = "#ffffff", tip: str = ""):
        super().__init__()
        self.shape = shape
        self.on = False
        self.colour = QColor(colour)
        self.setFixedSize(22, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if tip:
            self.setToolTip(tip)
        self.clicked.connect(lambda _=False: slot())

    def set_on(self, on: bool) -> None:
        self.on = on
        self.update()

    def enterEvent(self, event) -> None:
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        hover = self.underMouse()
        if hover:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 34))
            p.drawRoundedRect(r, 5, 5)
        col = QColor("#ffffff") if hover else (self.colour if self.on else QColor("#8d9ab3"))
        pen = QPen(col, 1.7)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        c = r.center()
        x, y = c.x(), c.y()
        if self.shape == "close":
            k = 3.8
            p.drawLine(QPointF(x - k, y - k), QPointF(x + k, y + k))
            p.drawLine(QPointF(x - k, y + k), QPointF(x + k, y - k))
        elif self.shape == "keep":
            path = QPainterPath()
            path.moveTo(x - 3.6, y - 5)
            path.lineTo(x + 3.6, y - 5)
            path.lineTo(x + 3.6, y + 5)
            path.lineTo(x, y + 2)
            path.lineTo(x - 3.6, y + 5)
            path.closeSubpath()
            if self.on:
                p.setBrush(col)
            p.drawPath(path)
        else:                                   # fold: down when folded, up when open
            d = 2.2 if self.on else -2.2
            p.drawLine(QPointF(x - 4, y - d), QPointF(x, y + d))
            p.drawLine(QPointF(x, y + d), QPointF(x + 4, y - d))
        p.end()


def age(ts: float, now: float | None = None) -> str:
    """How long ago, for a glance: "just now", "4 min ago", then the clock time."""
    secs = (now if now is not None else time.time()) - float(ts)
    if secs < 45:
        return "just now"
    if secs < 3600:
        return f"{max(1, round(secs / 60))} min ago"
    return time.strftime("%H:%M", time.localtime(ts))


def chip(kind: str) -> QLabel:
    label, colour = KINDS.get(kind, (kind.upper(), "#8fa3c4"))
    c = _plain(label, "chip", wrap=False)
    c.setStyleSheet(f"color: #0a0d13; background: {colour}; border-radius: 4px; "
                    "padding: 1px 7px; font-size: 7.5pt; font-weight: 800;")
    return c


class Card(QFrame):
    feedback = Signal(dict, str)        # the card's data, the button pressed
    implement = Signal(dict)
    undo = Signal(dict)
    show_me = Signal(dict)
    open_note = Signal(dict)
    remove = Signal(object)             # the card itself (not "close": QWidget has one)
    opened = Signal(object)             # unfolded by a click: the panel scrolls to it
    keep_changed = Signal(dict, bool)   # the keep bookmark: for the review's open loops

    def __init__(self, data: dict, *, can_point: bool = True, alpha: float = 0.7):
        super().__init__()
        self.data = data
        self.folded = False
        self.kept = False
        # Presenter mode: these parts (quotes from his notes, search passages, the
        # feedback words) hide while he presents; a private card shows only a title.
        self._private_parts: list[QWidget] = []
        self._veiled = False
        kind = data.get("kind", "note")
        colour = KINDS.get(kind, ("", "#8fa3c4"))[1]
        self.setObjectName("card")
        self.setStyleSheet(card_style(colour, alpha))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 8, 6, 10)
        outer.setSpacing(4)

        # The top line stays when the card is folded: kind, age, keep, fold, close.
        top = QHBoxLayout()
        top.setSpacing(6)
        top.addWidget(chip(kind))
        if data.get("priority") == "high":
            top.addWidget(_plain("IMPORTANT", "important", wrap=False))
        self.done = _plain("", "done", wrap=False)
        self.done.hide()
        top.addWidget(self.done)
        top.addStretch(1)
        self.when = _plain(age(data.get("ts", time.time())), "when", wrap=False)
        top.addWidget(self.when)
        icons = QHBoxLayout()
        icons.setSpacing(0)
        self.keep_btn = IconButton("keep", self.toggle_keep, colour=colour,
                                   tip="Keep: Clear won't remove it and it won't fold")
        self.fold_btn = IconButton("fold", lambda: self.set_folded(not self.folded, by_hand=True),
                                   tip="Fold or open")
        close_btn = IconButton("close", lambda: self.remove.emit(self), tip="Remove")
        for b in (self.keep_btn, self.fold_btn, close_btn):
            icons.addWidget(b)
        top.addLayout(icons)
        outer.addLayout(top)

        headline = data.get("headline") or data.get("text", "")
        # Folded, the card is one line: the headline (never cut off, it wraps).
        self.mini = _plain(headline, "mini")
        self.mini.setContentsMargins(0, 0, 6, 0)
        self.mini.hide()
        outer.addWidget(self.mini)

        self.body = QWidget()
        self.body.setCursor(Qt.CursorShape.ArrowCursor)
        box = QVBoxLayout(self.body)
        box.setContentsMargins(0, 0, 6, 0)
        box.setSpacing(6)
        outer.addWidget(self.body)

        if data.get("where"):
            box.addWidget(_plain(data["where"], "where"))
        points = data.get("points")
        if points is None:                  # an old-style card: one block of text
            box.addWidget(_plain(headline, "point"))
        else:
            box.addWidget(_plain(headline, "headline"))
            for p in points:
                # Only an answer's lines have kinds.
                style, mark, rest = (marks.line_kind(p) if kind == "answer"
                                     else ("point", "", p))
                if style == "head":
                    head = _rich(rest, "subhead", colour)
                    head.setStyleSheet(f"color: {colour}; margin-top: 3px;")
                    box.addWidget(head)
                    continue
                row = QHBoxLayout()
                row.setSpacing(8)
                if style == "point":
                    dot = QLabel()
                    dot.setFixedSize(6, 6)
                    dot.setStyleSheet(f"background: {colour}; border-radius: 3px;")
                    holder = QVBoxLayout()
                    holder.setContentsMargins(0, 7, 0, 0)
                    holder.addWidget(dot)
                    holder.addStretch(1)
                    row.addLayout(holder)
                else:
                    sign = _plain(mark + "." if style == "step" else mark,
                                  "stepmark" if style == "step" else "iconmark", wrap=False)
                    if style == "step":
                        sign.setStyleSheet(f"color: {colour};")
                    row.addWidget(sign, 0, Qt.AlignmentFlag.AlignTop)
                # What he said himself is never treated as marked-up text.
                row.addWidget(_plain(p, "point") if kind in ("heard", "noted")
                              else _rich(rest, "point", colour), 1)
                box.addLayout(row)
        for hit in data.get("hits") or []:
            self._private_parts.append(self._hit(hit, colour))
            box.addWidget(self._private_parts[-1])
        if data.get("why"):
            box.addWidget(_plain("Why: " + data["why"], "why"))

        if data.get("quote"):
            qb = QFrame()
            qb.setObjectName("quotebox")
            ql = QVBoxLayout(qb)
            ql.setContentsMargins(10, 6, 8, 6)
            ql.setSpacing(3)
            ql.addWidget(_plain('"' + data["quote"] + '"', "quote"))
            if data.get("source_title"):
                ql.addWidget(_plain("From: " + data["source_title"], "source"))
            box.addWidget(qb)
            self._private_parts.append(qb)
        elif data.get("source_title"):
            self._private_parts.append(_plain("From: " + data["source_title"], "source"))
            box.addWidget(self._private_parts[-1])

        self.result = _plain("", "result")
        self.result.hide()
        self.do_btn = self.undo_btn = None
        action = data.get("action")
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        if action:
            ab = QFrame()
            ab.setObjectName("actionbox")
            al = QVBoxLayout(ab)
            al.setContentsMargins(10, 8, 10, 8)
            al.setSpacing(6)
            al.addWidget(_plain(actions.describe(action), "change"))
            box.addWidget(ab)
            self.do_btn = _button("Implement" if action["kind"] == "excel_set" else "Copy",
                                  "primary", lambda: self._do())
            buttons.addWidget(self.do_btn)
            self.undo_btn = _button("Undo", "second", lambda: self.undo.emit(self.data))
            self.undo_btn.hide()
            buttons.addWidget(self.undo_btn)
        if data.get("target") and can_point:
            buttons.addWidget(_button("Show me", "second", lambda: self.show_me.emit(self.data)))
        if data.get("note_path"):
            buttons.addWidget(_button("Open note", "second",
                                      lambda: self.open_note.emit(self.data)))
        elif data.get("note_text"):         # the model check's full list (modelcheck.py)
            buttons.addWidget(_button(str(data.get("note_label") or "Show all"), "second",
                                      lambda: self.open_note.emit(self.data)))
        if buttons.count():
            buttons.addStretch(1)
            box.addLayout(buttons)
        box.addWidget(self.result)

        if data.get("feedback"):
            fb_box = QWidget()
            row = QHBoxLayout(fb_box)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(0)
            self._fb = []
            for verdict, label in FEEDBACK:
                b = _button(label, "fb", lambda v=verdict: self._pick(v))
                b.setProperty("verdict", verdict)
                row.addWidget(b)
                self._fb.append(b)
            row.addStretch(1)
            box.addWidget(fb_box)
            self._private_parts.append(fb_box)

    def set_presenting(self, on: bool, private: bool = False) -> None:
        """Presenter mode: hide the quote, the search passages and the feedback words;
        a private card (what he said, a search) shows only its top line and a title."""
        for w in self._private_parts:
            w.setVisible(not on)
        self._veiled = bool(on and private)
        kind = self.data.get("kind", "note")
        self.mini.setText(VEILS.get(kind, "Hidden while you present") if self._veiled
                          else (self.data.get("headline") or self.data.get("text", "")))
        self.body.setVisible(not self.folded and not self._veiled)
        self.mini.setVisible(self.folded or self._veiled)

    def _do(self) -> None:
        if self.do_btn is not None:
            self.do_btn.setEnabled(False)
        self.implement.emit(self.data)

    def _hit(self, hit: dict, colour: str) -> QFrame:
        """One match of a search: the article, its topic and date, the passage with his
        words in bold, and Open. The passage is escaped by marks.rich like any text."""
        f = QFrame()
        f.setObjectName("quotebox")
        f.setStyleSheet(f"#quotebox {{ border-left: 2px solid {colour}; }}")
        lay = QVBoxLayout(f)
        lay.setContentsMargins(10, 6, 8, 6)
        lay.setSpacing(3)
        top = QHBoxLayout()
        top.setSpacing(6)
        top.addWidget(_plain(hit.get("title", ""), "hittitle"), 1)
        path = hit.get("path", "")
        if path:
            top.addWidget(_button("Open", "openhit", lambda: self.open_note.emit(
                {"id": self.data.get("id", ""), "note_path": path})), 0,
                Qt.AlignmentFlag.AlignTop)
        lay.addLayout(top)
        meta = " · ".join(x for x in (hit.get("topic", ""), hit.get("date", "")) if x)
        if meta:
            lay.addWidget(_plain(meta, "source"))
        if hit.get("snippet"):
            lay.addWidget(_rich(hit["snippet"], "quote", colour))
        return f

    # --- folding and keeping ---

    def set_folded(self, folded: bool, *, by_hand: bool = False) -> None:
        if folded == self.folded:
            return
        self.folded = folded
        # A private card stays a title while he presents (presenter mode).
        self.body.setVisible(not folded and not self._veiled)
        self.mini.setVisible(folded or self._veiled)
        self.fold_btn.set_on(folded)
        if by_hand and not folded:
            self.opened.emit(self)

    def toggle_keep(self) -> None:
        self.kept = not self.kept
        self.keep_btn.set_on(self.kept)
        if self.kept:
            self.set_folded(False)
        self.keep_changed.emit(self.data, self.kept)

    def refresh_age(self, now: float | None = None) -> None:
        self.when.setText(age(self.data.get("ts", time.time()), now))

    def mousePressEvent(self, event) -> None:
        # A click on a folded card opens it; on an open card, a click on its top line
        # folds it. Buttons take their own clicks first.
        if event.button() == Qt.MouseButton.LeftButton and (
                self.folded or event.position().y() < self.body.geometry().top()):
            self.set_folded(not self.folded, by_hand=True)
            event.accept()
            return
        super().mousePressEvent(event)

    def set_result(self, ok: bool, message: str, can_undo: bool) -> None:
        kind = (self.data.get("action") or {}).get("kind")
        # A small badge on the top line, so a folded card still shows it was done.
        if kind == "copy":
            self.done.setText("COPIED")
            self.done.setVisible(ok)
        else:
            self.done.setText("DONE")
            self.done.setVisible(can_undo)
        self.result.setText(message)
        self.result.setProperty("bad", "false" if ok else "true")
        self.result.style().unpolish(self.result)
        self.result.style().polish(self.result)
        self.result.show()
        if self.do_btn is not None:
            # A failed try can be tried again; a done one can't be done twice.
            self.do_btn.setEnabled(not ok and not can_undo)
            if ok and self.data.get("action", {}).get("kind") == "copy":
                self.do_btn.setEnabled(True)
        if self.undo_btn is not None:
            self.undo_btn.setVisible(can_undo)

    def _pick(self, verdict: str) -> None:
        for b in self._fb:
            b.setEnabled(False)
            if b.property("verdict") != verdict:
                b.hide()
        self.feedback.emit(self.data, verdict)


class _HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, hotkey_id: int, callback):
        super().__init__()
        self.hotkey_id = hotkey_id
        self.callback = callback

    def nativeEventFilter(self, event_type, message):
        if event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            msg = wt.MSG.from_address(int(message))
            if msg.message == winapi.WM_HOTKEY and msg.wParam == self.hotkey_id:
                self.callback()
                return True, 0
        return False, 0


class Panel(QWidget):
    pause_toggled = Signal()
    quit_requested = Signal()
    feedback = Signal(dict, str)
    implement = Signal(dict)
    undo = Signal(dict)
    show_me = Signal(dict)
    open_note = Signal(dict)
    search_requested = Signal(str)      # what he typed in the search box (notes only)
    ask_requested = Signal(str)         # what he typed in the Ask box (Claude, Sonnet)
    removed = Signal(list, str)         # the cards' data, "removed" (X) or "cleared"
    restored = Signal(list)             # brought back with "Bring back"
    kept = Signal(dict, bool)           # a card's keep bookmark on or off
    review_requested = Signal(str)      # "day" or "week", from the tray menu
    moved_by_hand = Signal()            # he dragged it somewhere (maybe another screen)
    presenter_requested = Signal(bool)  # the tray menu's presenter mode switch

    MAX_CARDS = 60

    def __init__(self, cfg, bus: Bus):
        super().__init__()
        self.cfg = cfg
        self.bus = bus
        self.device = ""            # the screen it is on, e.g. \\.\DISPLAY2
        self.where = 0              # that screen's monitor handle
        self._hwnd = 0
        self._hotkeys: dict[int, _HotkeyFilter] = {}
        self._search_box = None
        # His own size, dragged at the edges ("give me the option
        # to change the dimensions ... I can resize it smaller or larger"). Saved to
        # size_file (set by the app; None in tests and demos) in 100%-scaling pixels.
        self.size_file = None
        self._own_size: tuple[int, int] | None = None
        self._resizing = False
        self._moving = False
        self._move_timer = QTimer(self)
        self._move_timer.setSingleShot(True)
        self._move_timer.timeout.connect(self._moved)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.timeout.connect(self._save_size)
        self._ask_box = None        # Design note: AI search, apart from notes search
        # Typed questions still waiting for a reply ("show loading").
        self._asks: list[str] = []
        self._ask_since = 0.0
        self._wait_ticks = 0
        self._waiting_timer = QTimer(self)
        self._waiting_timer.timeout.connect(self._tick_waiting)
        # Design note: "visible on a screen share ... in Google Meet or Zoom".
        self.in_shares = bool(cfg.panel.in_screen_shares)
        self._paused = False
        self._target = None         # where it should be, in real pixels
        self._logical = (0, 0, 0, 0)
        self._settle_tries = 0
        self._card_alpha = 0.7
        self._cards: dict[str, Card] = {}
        self._order: list[Card] = []        # oldest first, as they sit in the feed
        self._pending: list[Card] = []      # removed, but "Bring back" still can
        self.problems: list[str] = []
        self.presenter = False              # presenter mode (presenter.py)
        self.presenter_action = None        # its tray menu switch, set by tray_icon

        self.setObjectName("panel")
        self.setWindowTitle("Second Brain")
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        font = QFont("Segoe UI Variable Text")
        font.setPointSizeF(float(cfg.panel.font_pt))
        self.setFont(font)
        self._apply_look(glass=bool(cfg.panel.glass))
        self._build()

        bus.status.connect(self.set_status)
        bus.card.connect(self.add_card)
        bus.card_result.connect(self.set_card_result)
        bus.spend.connect(self.set_spend)
        bus.hint.connect(self.hint.setText)
        bus.today.connect(self.set_today)
        bus.ask_done.connect(self.ask_finished)

        self._top_timer = QTimer(self)
        self._top_timer.timeout.connect(self._stay_on_top)
        self._top_timer.start(5000)
        self._age_timer = QTimer(self)
        self._age_timer.timeout.connect(self._refresh_ages)
        self._age_timer.start(30000)
        self._forget_timer = QTimer(self)
        self._forget_timer.setSingleShot(True)
        self._forget_timer.timeout.connect(self._forget_removed)

    # --- the look ---

    def _apply_look(self, *, glass: bool) -> None:
        """Frosted glass: Windows blurs what is behind the panel, a dark tint and a fine
        grain go over it, and the cards sit on top, more solid, so headings and text stay
        easy to read. Without glass (an older Windows) the panel is nearly solid."""
        opacity = float(self.cfg.panel.opacity)
        panel = opacity if glass else max(opacity, 0.95)
        self._glass = glass
        self._card_alpha = min(1.0, panel + float(self.cfg.panel.card_extra))
        extra = ("\n" + presenter_style(float(self.cfg.presenter.scale))
                 if getattr(self, "presenter", False) else "")
        self.setStyleSheet(STYLE.replace("@PANEL@", see_through(GLASS_TINT, panel))
                           .replace("@CARD@", see_through((16, 22, 31), self._card_alpha))
                           + extra)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._glass:
            paint_grain(self)

    # --- layout ---

    def _build(self) -> None:
        self.setMouseTracking(True)         # the resize cursor at the edges
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 10, 10, 10)
        outer.setSpacing(8)

        self.header = QWidget()
        head = QVBoxLayout(self.header)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(4)
        row1 = QHBoxLayout()
        row1.addWidget(_plain("SECOND BRAIN", "title", wrap=False))
        row1.addStretch(1)
        # The spend line sits on the status row: the top row is full of buttons now and
        # must never push the panel wider than its set width.
        # It may wrap to two lines rather than widen the panel (2026-11-20: "Rs 187.45 of
        # Rs 200 today . 999 calls" had made the header wider than the set width).
        self.spend = _plain("", "spend", wrap=True)
        self.spend.setMinimumWidth(80)
        self.spend.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        # Search (his saved notes only, free). Asking Claude has its own bar below the
        # header, always in view.
        self.search_btn = _button("Search", "icon", self.open_search)
        self.search_btn.setToolTip("Search your saved notes only, on this PC "
                                   f"({self.cfg.hotkey.search})")
        row1.addWidget(self.search_btn)
        self.clear_btn = _button("Clear", "icon", self.clear_cards)
        self.clear_btn.setToolTip("Remove every card you haven't kept")
        row1.addWidget(self.clear_btn)
        self.pause_btn = _button("Pause", "icon", self.pause_toggled.emit)
        row1.addWidget(self.pause_btn)
        # "Quit", not "Close": next to the cards' X it must be clear this ends the app.
        row1.addWidget(_button("Quit", "icon", self.quit_requested.emit))
        head.addLayout(row1)
        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self.dot = QLabel()
        self.dot.setFixedSize(10, 10)
        row2.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignVCenter)
        self.status = _plain("Starting", "status")
        # It wraps, so it can be narrow: without this, Qt's guess for a wrapping label
        # plus the spend line made the panel 437 wide, over its set 430 (found 2026-11-20).
        self.status.setMinimumWidth(60)
        row2.addWidget(self.status, 1)
        row2.addWidget(self.spend, 0, Qt.AlignmentFlag.AlignTop)
        # Presenter mode: a small badge where the spend line was (the spend is hidden).
        self.badge = _plain("PRESENTING", "presenting", wrap=False)
        self.badge.hide()
        row2.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addLayout(row2)
        # "Today: 4 saved . 2 fixes . 3 ideas . 1 done", each count in its card's colour
        # (parked idea, built 2026-11-20). Its own line: the rows above have no room, and
        # it must never make the panel wider (Ignored width: it is cut, not grown).
        self.today = QLabel("")
        self.today.setObjectName("today")
        self.today.setTextFormat(Qt.TextFormat.RichText)
        self.today.setWordWrap(False)
        self.today.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        self.today.setMinimumWidth(1)           # its text width never counts
        self.today.hide()
        head.addWidget(self.today)
        outer.addWidget(self.header)

        # The Ask bar ("the ask button should be like continuous,
        # like a search box type thing, for which I can press some shortcut to quickly
        # type"). The panel never takes the keyboard, so this is a button drawn like a
        # text field: a click or the shortcut opens the real box exactly over it.
        hot = str(self.cfg.hotkey.ask).strip()
        self.ask_bar = _button("Ask Claude about your screen or reading"
                               + (f"   {hot.title()}" if hot else ""), "askbar", self.open_ask)
        self.ask_bar.setToolTip("Type a question for Claude (Sonnet). It sees your screen and "
                                "what you read lately. Stays open until you send; "
                                "Esc or X closes.")
        self.ask_bar.setMinimumWidth(1)
        self.ask_bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        outer.addWidget(self.ask_bar)

        # From Send until the reply: it was sent, and Claude is working on it.
        self.waiting = QFrame()
        self.waiting.setObjectName("waiting")
        wl = QVBoxLayout(self.waiting)
        wl.setContentsMargins(10, 6, 10, 7)
        wl.setSpacing(2)
        self.waiting_title = _plain("", "waittitle")
        self.waiting_text = _plain("", "waittext")
        for label in (self.waiting_title, self.waiting_text):
            label.setMinimumWidth(1)                    # it never widens the panel
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
            wl.addWidget(label)
        self.waiting.hide()
        outer.addWidget(self.waiting)

        rule = QFrame()
        rule.setObjectName("rule")
        outer.addWidget(rule)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        feed = QWidget()
        feed.setObjectName("feed")
        self.feed = QVBoxLayout(feed)
        self.feed.setContentsMargins(0, 0, 6, 0)
        self.feed.setSpacing(9)
        self.feed.addStretch(1)         # cards stack up from the bottom, newest last
        self.empty = _plain("Nothing new. Cards appear here as you work.", "empty")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.feed.addWidget(self.empty)
        self.feed.addStretch(1)         # cards go after this, so they sit at the bottom
        self.scroll.setWidget(feed)
        outer.addWidget(self.scroll, 1)
        # A saved note takes the cards' place until Back.
        from .noteview import NoteView
        self.note_view = NoteView(self.close_note)
        self.note_view.hide()
        self._new_behind_note = 0
        outer.addWidget(self.note_view, 1)

        # "Cleared 6 cards  [Bring back]" for a few seconds after a removal.
        self.undo_bar = QFrame()
        self.undo_bar.setObjectName("undobar")
        ub = QHBoxLayout(self.undo_bar)
        ub.setContentsMargins(10, 5, 6, 5)
        self.undo_text = _plain("", "undotext", wrap=False)
        ub.addWidget(self.undo_text, 1)
        ub.addWidget(_button("Bring back", "second", self.bring_back))
        self.undo_bar.hide()
        outer.addWidget(self.undo_bar)

        self.hint = _plain("", "hint")
        outer.addWidget(self.hint)
        self.set_status("idle", "Starting")

    # --- what the rest of the app calls (always on the Qt thread, via the Bus) ---

    def set_status(self, state: str, text: str) -> None:
        color = DOT.get(state, "#5d6a84")
        self.dot.setStyleSheet(f"background: {color}; border-radius: 5px;")
        self.status.setText(text)

    SPEND_MAX_MIN = 230     # the spend line keeps one line up to this width, then wraps

    def set_spend(self, text: str) -> None:
        """The spend line: kept on one line when it fits in SPEND_MAX_MIN pixels (most
        days, on a real screen), else it wraps; it never widens the panel."""
        self.spend.setText(text)
        need = self.spend.fontMetrics().horizontalAdvance(text) + 4
        self.spend.setMinimumWidth(max(80, min(need, self.SPEND_MAX_MIN)))

    def set_today(self, parts) -> None:
        """The header's today line from journal.TodayCounts.parts(). Only counts and
        fixed words: nothing a model wrote reaches this rich text."""
        bits = []
        for count, words, kind in parts or []:
            colour = KINDS.get(kind, ("", "#9fb0cc"))[1]
            bits.append(f'<span style="color:{colour}; font-weight:600">{int(count)}</span>'
                        f" {html.escape(str(words))}")
        sep = " " + chr(0xB7) + " "
        self.today.setText("Today: " + (sep.join(bits) if bits else "nothing yet"))
        self.today.setVisible(not getattr(self, "presenter", False))

    def set_paused(self, paused: bool) -> None:
        self._paused = paused
        self.pause_btn.setText("Resume" if paused else "Pause")
        if paused:
            self.set_status("paused", "Paused")

    def _is_private(self, data: dict) -> bool:
        # The model check's cards quote his model's labels and cells: a title only.
        # Better message / Better prompt / recall quote his drafts or his notes: hidden in
        # presenter mode and during a screen share whatever private_kinds says.
        return (data.get("kind") in (set(self.cfg.presenter.private_kinds) | ALWAYS_PRIVATE)
                or bool(data.get("model_check")))

    def set_presenter(self, on: bool) -> None:
        """Presenter mode (presenter.py): larger text, a PRESENTING badge in place of the
        spend line, no quotes or search passages, private cards shown as a title only."""
        on = bool(on)
        if on == self.presenter:
            return
        if on:
            self.close_note()                           # his notes aren't for the call
        self.presenter = on
        if on and self._ask_box is not None:
            self._ask_box.close_box(give_back=False)    # a half-typed question isn't either
        if self._asks:
            self._show_waiting()
        self._apply_look(glass=self._glass)
        self.badge.setVisible(on)
        self.spend.setVisible(not on)
        self.today.setVisible(not on and bool(self.today.text()))   # his day isn't for the call
        for c in self._order:
            c.set_presenting(on, self._is_private(c.data))
        if self.presenter_action is not None and self.presenter_action.isChecked() != on:
            self.presenter_action.blockSignals(True)
            self.presenter_action.setChecked(on)
            self.presenter_action.blockSignals(False)
        log.info("panel: presenter mode %s", "on" if on else "off")

    def add_card(self, data: dict) -> None:
        data.setdefault("ts", time.time())
        if data.get("kind") == "answer" and self._asks:
            self.close_note()                   # he is waiting for this: show it
        card = Card(data, can_point=str(self.cfg.spotlight.mode) != "off",
                    alpha=self._card_alpha)
        card.feedback.connect(self.feedback.emit)
        card.implement.connect(self.implement.emit)
        card.undo.connect(self.undo.emit)
        card.show_me.connect(self.show_me.emit)
        card.open_note.connect(self.open_note.emit)
        card.remove.connect(lambda c: self._remove([c], "removed"))
        card.opened.connect(lambda c: QTimer.singleShot(
            30, lambda: self.scroll.ensureWidgetVisible(c, 0, 0)))
        card.keep_changed.connect(self.kept.emit)
        if self.presenter:
            card.set_presenting(True, self._is_private(data))
        if data.get("folded"):
            card.set_folded(True)       # arrives quietly, one line (the last day's review)
        if data.get("id"):
            self._cards[data["id"]] = card
        # The newest card is open; the ones before it fold to their headline, so a
        # glance lands on what is new ("a second screen where I
        # don't have to read the whole thing"). Kept cards stay open.
        if bool(self.cfg.panel.fold_older):
            for old in self._order:
                if not old.kept:
                    old.set_folded(True)
        self._order.append(card)
        self.feed.addWidget(card)
        self._trim()
        self._update_empty()
        if not self.note_view.isHidden():
            self._new_behind_note += 1
            self.note_view.back.setText(f"Back to cards ({self._new_behind_note} new)")
        QTimer.singleShot(30, self._scroll_to_end)

    def show_note(self, path: str) -> tuple[bool, str]:
        """Show a saved note in place of the cards. Read-only: only a .md file is read."""
        if self.presenter:
            return False, "Notes stay closed while you present."
        note = Path(path or "")
        try:
            if note.suffix.lower() != ".md" or not note.is_file():
                return False, "That note isn't there any more."
            raw = note.read_text(encoding="utf-8", errors="replace")
        except OSError:
            log.exception("panel: couldn't read a note")
            return False, "I couldn't read that note."
        self._new_behind_note = 0
        self.note_view.load(raw)
        self.scroll.hide()
        self.note_view.show()
        return True, ""

    def show_note_text(self, raw: str) -> tuple[bool, str]:
        """Show text made in memory (the model check's full list) like a note. Escaped by
        the note view, as a saved note is."""
        if self.presenter:
            return False, "Notes stay closed while you present."
        if not raw:
            return False, "There is nothing to show."
        self._new_behind_note = 0
        self.note_view.load(str(raw))
        self.scroll.hide()
        self.note_view.show()
        return True, ""

    def close_note(self) -> None:
        if self.note_view.isHidden():
            return
        self.note_view.hide()
        self.scroll.show()
        QTimer.singleShot(30, self._scroll_to_end)

    def _trim(self) -> None:
        while len(self._order) > self.MAX_CARDS:
            old = next((c for c in self._order if not c.kept and c not in self._pending),
                       None)
            if old is None:
                return
            self._drop(old)

    def _drop(self, card: Card) -> None:
        """Gone for good: out of the feed and out of memory."""
        if card in self._order:
            self._order.remove(card)
        if card in self._pending:
            self._pending.remove(card)
        self._cards.pop(card.data.get("id", ""), None)
        self.feed.removeWidget(card)
        card.deleteLater()

    def live_cards(self) -> list[dict]:
        """The cards he can see (not removed), oldest first."""
        return [c.data for c in self._order if c not in self._pending]

    def has_card(self, card_id: str) -> bool:
        card = self._cards.get(card_id)
        return card is not None and card not in self._pending

    # --- removing: the X on a card, Clear, and Bring back ---

    def set_in_shares(self, visible: bool) -> None:
        """Show the panel (and its search box) in screen shares, or hide it, at once."""
        self.in_shares = bool(visible)
        if self._hwnd:
            winapi.in_screen_shares(self._hwnd, self.in_shares)
        for box in (self._search_box, self._ask_box):
            if box is not None:
                box.in_shares = self.in_shares
        log.info("panel: %s screen shares", "shown in" if self.in_shares else "hidden from")

    def own_rects(self) -> list[tuple[int, int, int, int]]:
        """Where our visible windows are, in real pixels, so a look never photographs
        them. Called from the watcher's thread: Windows calls only, no Qt."""
        out = []
        boxes = [b.hwnd for b in (self._search_box, self._ask_box) if b is not None]
        for hwnd in [self._hwnd] + boxes:
            if hwnd and winapi.user32.IsWindowVisible(hwnd):
                rect = winapi.window_rect(hwnd)
                if rect:
                    out.append(rect)
        return out

    def open_search(self) -> None:
        """The notes search box opens just under the header, as wide as the panel, and
        takes the keyboard until Enter or Esc."""
        if self._search_box is None:
            from .search import SearchBox
            self._search_box = SearchBox(self.font(), "search")
            self._search_box.search.connect(self.search_requested.emit)
        self._open_box(self._search_box, self._ask_box)

    def open_ask(self) -> None:
        """The Ask box: the same place and behaviour, but what he types goes to Claude."""
        if self._ask_box is None:
            from .search import SearchBox
            self._ask_box = SearchBox(self.font(), "ask")
            self._ask_box.search.connect(self._ask_sent)
        self._open_box(self._ask_box, self._search_box)

    # --- waiting for an answer ---

    def _ask_sent(self, question: str) -> None:
        self._asks.append(question)
        if len(self._asks) == 1:
            self._ask_since = time.monotonic()
            self._wait_ticks = 0
            self._waiting_timer.start(450)
        self._show_waiting()
        self.ask_requested.emit(question)

    def ask_finished(self) -> None:
        """The oldest waiting question got its reply (a card, whatever it says)."""
        if not self._asks:
            return
        self._asks.pop(0)
        if self._asks:
            self._ask_since = time.monotonic()
            self._show_waiting()
            return
        self._waiting_timer.stop()
        self.waiting.hide()

    def _tick_waiting(self) -> None:
        self._wait_ticks += 1
        self._show_waiting()

    def _show_waiting(self) -> None:
        secs = int(time.monotonic() - self._ask_since)
        self.waiting_title.setText("Sent. Claude is thinking" + "." * (self._wait_ticks % 3 + 1)
                                   + (f"  ({secs} s)" if secs else ""))
        if self.presenter:
            text = "Your question is hidden while you present"
        else:
            text = self._asks[0]
            text = text if len(text) <= 90 else text[:87].rstrip() + "..."
        more = len(self._asks) - 1
        self.waiting_text.setText(text + (f"  (+{more} more)" if more else ""))
        self.waiting.show()

    def _open_box(self, box, other) -> None:
        if other is not None:
            other.close_box(give_back=False)
        box.in_shares = self.in_shares
        handle = self.windowHandle()
        screen = handle.screen() if handle else None
        box.open_at(*self._box_spot(box), screen)

    def _box_spot(self, box) -> tuple[int, int, int]:
        """(x, y, width) for a box over the panel."""
        g = self.geometry()
        if box is self._ask_box and self.ask_bar.isVisible():
            # Exactly over the Ask bar, so it feels like typing into the bar itself.
            bar = self.ask_bar.geometry()
            return g.left() + bar.left(), g.top() + bar.top() - 2, bar.width()
        return g.left() + 10, g.top() + self.header.geometry().bottom() + 6, g.width() - 20

    def _follow_box(self) -> None:
        """The Ask box stays open now, so it moves and resizes with the panel."""
        box = self._ask_box
        if box is not None and box.isVisible():
            x, y, w = self._box_spot(box)
            box.setGeometry(x, y, w, box.height())

    def clear_cards(self) -> None:
        """Remove every card he hasn't kept."""
        self._remove([c for c in self._order if not c.kept and c not in self._pending],
                     "cleared")

    def _remove(self, cards: list[Card], how: str) -> None:
        cards = [c for c in cards if c not in self._pending]
        if not cards:
            return
        for c in cards:
            c.hide()
            self._pending.append(c)
        n = len(self._pending)
        word = "card" if n == 1 else "cards"
        self.undo_text.setText(f"Cleared {n} {word}" if how == "cleared"
                               else f"Removed {n} {word}")
        self.undo_bar.show()
        self._forget_timer.start(int(float(self.cfg.panel.undo_seconds) * 1000))
        self._update_empty()
        self.removed.emit([c.data for c in cards], how)

    def bring_back(self) -> None:
        cards, self._pending = self._pending, []
        self._forget_timer.stop()
        self.undo_bar.hide()
        for c in cards:
            c.show()
        self._update_empty()
        if cards:
            self.restored.emit([c.data for c in cards])

    def _forget_removed(self) -> None:
        for c in list(self._pending):
            self._drop(c)
        self.undo_bar.hide()

    def _update_empty(self) -> None:
        self.empty.setVisible(not any(c not in self._pending for c in self._order))

    def _refresh_ages(self) -> None:
        now = time.time()
        for c in self._order:
            c.refresh_age(now)

    def set_card_result(self, card_id: str, ok: bool, message: str, can_undo: bool) -> None:
        card = self._cards.get(card_id)
        if card is not None:
            card.set_result(ok, message, can_undo)
            card.set_folded(False)          # e.g. done by voice: show what happened

    def _scroll_to_end(self) -> None:
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    # --- where it sits ---

    def place(self, mon: dict) -> bool:
        """Put the panel in its corner of one screen (an entry from winapi.monitors).
        Sizes are given to Qt in that screen's own scaled units, so 125% and 100%
        screens both come out right. Returns False if Qt doesn't know that screen."""
        screen = qt_screen(mon)
        found = screen is not None
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        self.device = mon["device"] if found else ""
        self.where = int(mon["handle"]) if found else 0
        handle = self.windowHandle()
        if handle is not None:
            handle.setScreen(screen)
        else:
            self.setScreen(screen)
        area = screen.availableGeometry()
        m = int(self.cfg.panel.margin)
        want_w, want_h = self.panel_size()
        w = min(want_w, area.width() - 2 * m)
        h = min(want_h, area.height() - 2 * m)
        corner = str(self.cfg.panel.corner)
        x = area.left() + m if "left" in corner else area.right() - w - m + 1
        y = area.bottom() - h - m + 1 if "bottom" in corner else area.top() + m
        self._logical = (x, y, w, h)
        self.setGeometry(x, y, w, h)
        # Where that should be in real pixels. Qt can leave a window at its old size when
        # it is moved in code to a screen with different scaling, so the result is
        # measured a moment later and corrected (see _settle).
        s = float(screen.devicePixelRatio())
        work = mon["work"] if found else winapi.monitor_rect(self.monitor_handle() or 0)
        self._target = None
        if work:
            pm = round(m * s)
            pw = min(round(want_w * s), work[2] - work[0] - 2 * pm)
            ph = min(round(want_h * s), work[3] - work[1] - 2 * pm)
            px = work[0] + pm if "left" in corner else work[2] - pw - pm
            py = work[3] - ph - pm if "bottom" in corner else work[1] + pm
            self._target = (px, py, px + pw, py + ph)
        self._settle_tries = 0
        if self._hwnd:
            QTimer.singleShot(80, self._settle)
        log.info("panel: placed on %s at %d,%d size %dx%d (scale %.2f)",
                 self.device, x, y, w, h, s)
        return found

    # --- his own size ---

    EDGE = 8                    # how near an edge a press starts a resize, in pixels
    MIN_W, MIN_H = 300, 260
    MAX_W, MAX_H = 1400, 2000

    def panel_size(self) -> tuple[int, int]:
        """The size to place the panel at: his own once he has dragged it, else the
        settings' size. In 100%-scaling pixels."""
        if self._own_size:
            return self._own_size
        return int(self.cfg.panel.width), int(self.cfg.panel.height)

    def load_size(self, path) -> None:
        """Read the size he dragged it to last time (data/panel_size.json)."""
        import json
        self.size_file = Path(path) if path else None
        self._own_size = None
        if self.size_file is None:
            return
        try:
            data = json.loads(self.size_file.read_text(encoding="utf-8"))
            self._own_size = self._clamp(int(data["width"]), int(data["height"]))
        except (OSError, ValueError, KeyError, TypeError):
            self._own_size = None

    def _clamp(self, w: int, h: int) -> tuple[int, int]:
        return (max(self.MIN_W, min(self.MAX_W, int(w))),
                max(self.MIN_H, min(self.MAX_H, int(h))))

    def reset_size(self) -> None:
        """Back to the size in config.toml (tray menu)."""
        self._own_size = None
        if self.size_file is not None:
            try:
                self.size_file.unlink()
            except OSError:
                pass
        self.resize(int(self.cfg.panel.width), int(self.cfg.panel.height))
        log.info("panel: size reset to the settings' size")

    def edges_at(self, pos) -> Qt.Edge:
        """Which edges a point inside the panel is near (none in the middle)."""
        x, y = pos.x(), pos.y()
        e = Qt.Edge(0)
        if x <= self.EDGE:
            e |= Qt.Edge.LeftEdge
        elif x >= self.width() - self.EDGE:
            e |= Qt.Edge.RightEdge
        if y <= self.EDGE:
            e |= Qt.Edge.TopEdge
        elif y >= self.height() - self.EDGE:
            e |= Qt.Edge.BottomEdge
        return e

    _CURSORS = {
        (Qt.Edge.LeftEdge).value: Qt.CursorShape.SizeHorCursor,
        (Qt.Edge.RightEdge).value: Qt.CursorShape.SizeHorCursor,
        (Qt.Edge.TopEdge).value: Qt.CursorShape.SizeVerCursor,
        (Qt.Edge.BottomEdge).value: Qt.CursorShape.SizeVerCursor,
        (Qt.Edge.LeftEdge | Qt.Edge.TopEdge).value: Qt.CursorShape.SizeFDiagCursor,
        (Qt.Edge.RightEdge | Qt.Edge.BottomEdge).value: Qt.CursorShape.SizeFDiagCursor,
        (Qt.Edge.RightEdge | Qt.Edge.TopEdge).value: Qt.CursorShape.SizeBDiagCursor,
        (Qt.Edge.LeftEdge | Qt.Edge.BottomEdge).value: Qt.CursorShape.SizeBDiagCursor,
    }

    def mouseMoveEvent(self, event) -> None:
        if not event.buttons():
            shape = self._CURSORS.get(self.edges_at(event.position().toPoint()).value)
            if shape is None:
                self.unsetCursor()
            else:
                self.setCursor(shape)
        super().mouseMoveEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._follow_box()
        if self._resizing:
            self._save_timer.start(700)         # saved once he lets go

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        self._follow_box()
        if self._moving:
            self._move_timer.start(700)         # once he lets go

    def _moved(self) -> None:
        """He dragged the panel. Learn which screen it is on now, keep it where he put
        it, and tell the app (which remembers that screen as its home)."""
        self._moving = False
        handle = self.monitor_handle()
        if handle:
            self.where = handle
        self._logical = (self.x(), self.y(), self.width(), self.height())
        self._target = None
        log.info("panel: moved by hand")
        self.moved_by_hand.emit()

    def _save_size(self) -> None:
        import json
        self._resizing = False
        self._own_size = self._clamp(self.width(), self.height())
        self._logical = (self.x(), self.y()) + self._own_size
        self._target = None                     # he placed it; don't pull it back
        log.info("panel: resized by hand to %dx%d", *self._own_size)
        if self.size_file is None:
            return
        try:
            self.size_file.parent.mkdir(parents=True, exist_ok=True)
            self.size_file.write_text(json.dumps({"width": self._own_size[0],
                                                  "height": self._own_size[1]}),
                                      encoding="utf-8")
        except OSError:
            log.exception("panel: couldn't save its size")

    def _settle(self) -> None:
        if not self._hwnd or self._target is None:
            return
        rect = winapi.window_rect(self._hwnd)
        if rect and all(abs(a - b) <= 3 for a, b in zip(rect, self._target)):
            return
        self._settle_tries += 1
        if self._settle_tries == 1:
            self.setGeometry(*self._logical)        # asking again usually takes
        elif self._settle_tries <= 3:
            winapi.set_window_rect(self._hwnd, self._target)
        else:
            log.error("panel: wanted %s but the window is at %s", self._target, rect)
            return
        QTimer.singleShot(120, self._settle)

    def monitor_handle(self) -> int:
        return int(winapi.user32.MonitorFromWindow(self._hwnd, 2) or 0) if self._hwnd else 0

    # --- window plumbing ---

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._hwnd:
            return
        self._hwnd = int(self.winId())
        if sys.platform != "win32":
            # Off Windows only pictures are drawn (--shot): no window styles, glass or
            # hotkeys, which are Windows calls.
            if self._glass:
                self._apply_look(glass=False)
            return
        self.problems = winapi.make_companion(self._hwnd, in_shares=self.in_shares)
        if self._glass and not winapi.frosted_glass(self._hwnd, GLASS_TINT,
                                                    float(self.cfg.panel.blur_tint)):
            self._apply_look(glass=False)       # no blur on this Windows: go nearly solid
        self._register_hotkey()
        QTimer.singleShot(80, self._settle)

    def _register_hotkey(self) -> None:
        self._add_hotkey(1, "pause", str(self.cfg.hotkey.pause), self.pause_toggled.emit)
        # The search shortcut works from any window: the key press is what lets Windows
        # hand the keyboard to the search box.
        self._add_hotkey(2, "search", str(self.cfg.hotkey.search), self.open_search)
        self._add_hotkey(3, "ask", str(self.cfg.hotkey.ask), self.open_ask)

    def _add_hotkey(self, hid: int, what: str, text: str, callback) -> None:
        if not text.strip():
            return                                  # switched off in config.toml
        parsed = winapi.parse_hotkey(text)
        if parsed is None:
            self.problems.append(f"the {what} shortcut '{text}' in config.toml can't be read")
            return
        mods, vk = parsed
        if not winapi.user32.RegisterHotKey(self._hwnd, hid, mods, vk):
            err = ctypes.get_last_error()
            self.problems.append(f"the {what} shortcut {text} is taken by another program "
                                 f"(error {err}); change it in config.toml")
            log.error("panel: RegisterHotKey failed for %s (error %d)", text, err)
            return
        self._hotkeys[hid] = _HotkeyFilter(hid, callback)
        QApplication.instance().installNativeEventFilter(self._hotkeys[hid])
        log.info("panel: %s shortcut %s registered", what, text)

    def release(self) -> None:
        for hid, flt in list(self._hotkeys.items()):
            if self._hwnd:
                winapi.user32.UnregisterHotKey(self._hwnd, hid)
            QApplication.instance().removeNativeEventFilter(flt)
        self._hotkeys.clear()
        for box in (self._search_box, self._ask_box):
            if box is not None:
                box.close_box(give_back=False)

    def _stay_on_top(self) -> None:
        if self._hwnd and self.isVisible():
            winapi.keep_on_top(self._hwnd)
            box = self._ask_box
            if box is not None and box.isVisible() and box.hwnd:
                winapi.keep_on_top(box.hwnd)        # after the panel, so it stays above it

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        for box in (self._search_box, self._ask_box):
            if box is not None:
                box.close_box(give_back=False)

    def mousePressEvent(self, event) -> None:
        # Drag an edge or corner to resize; drag by the header to
        # move. The window still doesn't take the keyboard.
        if event.button() == Qt.MouseButton.LeftButton and self.windowHandle() is not None:
            edges = self.edges_at(event.position().toPoint())
            if edges != Qt.Edge(0):
                self._resizing = True
                self.windowHandle().startSystemResize(edges)
                event.accept()
                return
            if self.header.geometry().contains(event.position().toPoint()):
                self._moving = True
                self.windowHandle().startSystemMove()
        super().mousePressEvent(event)


def qt_screen(mon: dict):
    """Qt's screen object for one of winapi.monitors(). Qt names screens after the
    monitor model, not the Windows device, so they are matched by where they start:
    a Qt screen's top-left corner is the same point Windows reports."""
    left, top = mon["rect"][0], mon["rect"][1]
    for s in QGuiApplication.screens():
        g = s.geometry()
        if g.left() == left and g.top() == top:
            return s
    for s in QGuiApplication.screens():
        if s.name() == mon["device"]:
            return s
    log.error("panel: Qt has no screen starting at %d,%d (%s)", left, top,
              [(s.name(), s.geometry().left(), s.geometry().top())
               for s in QGuiApplication.screens()])
    return None


def tray_icon(parent, panel: Panel) -> QSystemTrayIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor("#0a0d13"))
    p.setPen(QColor("#4da2ff"))
    p.drawEllipse(4, 4, 56, 56)
    p.setBrush(QColor("#4da2ff"))
    p.drawEllipse(22, 22, 20, 20)
    p.end()
    tray = QSystemTrayIcon(QIcon(pix), parent)
    tray.setToolTip("Second Brain")
    menu = QMenu()
    menu.addAction("Pause or resume", panel.pause_toggled.emit)
    menu.addAction("Clear the panel", panel.clear_cards)
    menu.addAction("Reset the panel's size", panel.reset_size)
    menu.addAction("Review my day", lambda: panel.review_requested.emit("day"))
    menu.addAction("Review my week", lambda: panel.review_requested.emit("week"))
    shares = menu.addAction("Show in screen shares (Meet, Zoom)")
    shares.setCheckable(True)
    shares.setChecked(panel.in_shares)
    shares.toggled.connect(panel.set_in_shares)
    # Presenter mode: bigger text, his notes hidden (presenter.py). Also by voice, and
    # by itself while a share is found.
    present = menu.addAction("Presenter mode (bigger text, notes hidden)")
    present.setCheckable(True)
    present.setChecked(panel.presenter)
    present.toggled.connect(panel.presenter_requested.emit)
    panel.presenter_action = present
    menu.addAction("Close Second Brain", panel.quit_requested.emit)
    tray.setContextMenu(menu)
    tray._menu = menu           # keep it alive
    return tray


SAMPLE_CARDS = [
    {"id": "s1", "kind": "saved", "headline": "Why terminal growth decides most of a DCF",
     "points": ["Terminal value is **60 to 80%** of a typical DCF"],
     "where": "Valuation and corporate finance", "note_path": "x"},
    {"id": "s2", "kind": "fix", "priority": "high", "feedback": True, "app": "Excel",
     "where": "Screen 2 \u00b7 Excel \u00b7 DCF model v3.xlsx",
     "headline": "Terminal growth is above GDP growth",
     "points": ["__C4__ sets terminal growth at **6.5%**",
                "Long-run GDP growth in C5 is only **4.0%**",
                "**Lower** __C4__ to 4.0% or less"],
     "why": "A firm can't outgrow the economy for ever.",
     "quote": "The terminal growth rate should not exceed nominal GDP growth, and for a "
              "mature company it should usually sit below it.",
     "source_title": "Why terminal growth decides most of a DCF", "note_path": "x",
     "target": (0, 0, 10, 10),
     "action": {"kind": "excel_set", "label": "Set C4 to 4.0%", "workbook": "x",
                "sheet": "Valuation", "cell": "C4", "value": "4.0%"}},
    {"id": "s3", "kind": "improve", "feedback": True, "app": "Claude",
     "where": "Screen 2 \u00b7 Claude \u00b7 New chat",
     "headline": "Your prompt asks for three things at once",
     "points": ["**Split it**: research first, then the email"],
     "action": {"kind": "copy", "label": "Copy the first prompt",
                "text": "First, list the five facts about the company that matter most "
                        "for this email, with a source for each. Don't write the email yet."}},
    {"id": "s4", "kind": "heard", "headline": "What is wrong with this model?",
     "points": [], "where": "You asked"},
    {"id": "s5", "kind": "answer", "where": "Screen 2 \u00b7 Excel \u00b7 DCF model v3.xlsx",
     "headline": "Two assumptions don't hold together",
     "points": ["Terminal growth **6.5%** is above GDP growth **4.0%**",
                "**Fix** __C4__ first; the rest follows from it"]},
]
