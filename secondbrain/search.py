"""Searching his notes from the panel ("lets just do 1 for now").

The panel itself never takes the keyboard. Search opens a small box of its own over the
panel that does take it, only while he types: Enter searches and hands the keyboard back
to the window he came from, Esc closes it the same way. Search is local (the vault's
index), so it costs nothing and sends nothing anywhere.

The Ask box differs in one way (it "quickly goes away"): clicking
elsewhere leaves it open with what he has typed, until he sends it or closes it.

Results arrive as one SEARCH card: each match shows the article, its topic and date, a
short passage with his words in bold, and an Open button."""
from __future__ import annotations

import logging
import re
import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget)

from . import winapi

log = logging.getLogger("secondbrain.search")

MAX_QUERY = 120
_WORD = re.compile(r"[\w%.$-]+", re.UNICODE)
_STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "are", "what",
         "did", "i", "my", "about", "read", "with", "how", "why", "was", "it", "that", "this"}


def terms(query: str) -> list[str]:
    """The words worth looking for, lower case, in order, without repeats."""
    out: list[str] = []
    for w in _WORD.findall((query or "")[:MAX_QUERY].lower()):
        w = w.strip(".-")
        if len(w) >= 2 and w not in _STOP and w not in out:
            out.append(w)
    return out


def snippet(text: str, words: list[str], width: int = 170) -> str:
    """About `width` characters of `text` around the first word found, with every found
    word wrapped in **...** for marks.rich. The note's own text can't add marks: any
    ** or __ already in it is flattened first."""
    flat = re.sub(r"\s+", " ", (text or "")).strip()
    flat = flat.replace("**", "*").replace("__", "_")
    if not flat:
        return ""
    low = flat.lower()
    hits = [low.find(w) for w in words if low.find(w) >= 0]
    first = min(hits) if hits else 0
    start = max(0, first - width // 3)
    if start:
        space = flat.find(" ", start)
        start = space + 1 if 0 <= space < first else start
    end = min(len(flat), start + width)
    if end < len(flat):
        space = flat.rfind(" ", start, end)
        end = space if space > start + width // 2 else end
    piece = flat[start:end].strip()
    if words:
        pattern = re.compile("(" + "|".join(re.escape(w) for w in
                                            sorted(words, key=len, reverse=True)) + ")",
                             re.IGNORECASE)
        piece = pattern.sub(lambda m: "**" + m.group(1) + "**", piece)
        piece = piece.replace("****", "")          # two marks touching: one run
    ellipsis = chr(0x2026)
    return (ellipsis if start else "") + piece + (ellipsis if end < len(flat) else "")


def hits_card(query: str, passages: list, *, now: float | None = None) -> dict:
    """The SEARCH card for a query and the vault's passages (store.Passage)."""
    words = terms(query)
    shown = query.strip()[:MAX_QUERY]
    hits = []
    for p in passages:
        hits.append({"title": p.title or "Untitled", "topic": p.topic or "",
                     "date": (p.last_read or "")[:10], "path": str(p.path),
                     "snippet": snippet(p.text, words)})
    card = {"id": "search-%d" % int((now or time.time()) * 1000), "kind": "search",
            "ts": now or time.time(), "headline": shown, "text": shown, "hits": hits,
            "where": ("%d match%s in your notes" % (len(hits), "" if len(hits) == 1 else "es"))
            if hits else "Your notes", "points": []}
    if not hits:
        card["points"] = ["Nothing you've read matches **%s**" % shown.replace("*", "")
                          if words else "Type a word or two to search for"]
    return card


ASK_MAX = 400       # an Ask question may be longer than a notes search


class SearchBox(QWidget):
    """A one-line box over the panel that takes the keyboard while it is open.

    Two of them exist ("The AI search should be different from the
    notes search"): "search" looks in his saved notes only, on the PC, for free; "ask"
    sends his question, with the screen and what he read lately, to Claude (Sonnet)."""
    search = Signal(str)

    LOOKS = {
        "search": ("Second Brain search", "Search what you've read (your notes only)",
                   "Enter to search your notes  " + chr(0xB7) + "  Esc to close",
                   "#4da2ff", MAX_QUERY),
        "ask": ("Second Brain ask", "Ask Claude about your screen or what you read",
                "Stays open until you send  " + chr(0xB7) + "  Esc or X closes",
                "#5ad1e6", ASK_MAX),
    }

    def __init__(self, font, kind: str = "search"):
        super().__init__()
        self.kind = kind if kind in self.LOOKS else "search"
        title, placeholder, hint, colour, limit = self.LOOKS[self.kind]
        self.setWindowTitle(title)
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFont(font)
        self._prev = 0              # the window he was in, to hand the keyboard back to
        self.in_shares = False      # set by the panel
        self.hwnd = 0               # read by the watcher's thread (an int, never Qt)
        frame = QFrame(self)
        frame.setObjectName("searchframe")
        frame.setStyleSheet(
            "#searchframe { background: #0e1420; border: 1px solid " + colour + ";"
            " border-radius: 10px; }"
            "QLineEdit { background: transparent; border: none; color: #ffffff;"
            " font-size: 11pt; selection-background-color: #2f7de1; }"
            "QLabel { color: #8390a8; font-size: 8pt; background: transparent; }"
            "QPushButton#send { background: #2f7de1; color: #ffffff; border: none;"
            " border-radius: 7px; padding: 4px 14px; font-size: 9.5pt; font-weight: 700; }"
            "QPushButton#send:hover { background: #4da2ff; }"
            "QPushButton#send:disabled { background: #1a2740; color: #6f7c96; }")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        box = QVBoxLayout(frame)
        box.setContentsMargins(12, 8, 12, 6)
        box.setSpacing(2)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(placeholder)
        self.edit.setMaxLength(limit)
        self.edit.returnPressed.connect(self._go)
        self.send_btn = self.close_btn = None
        top = QHBoxLayout()
        top.addWidget(self.edit, 1)
        box.addLayout(top)
        row = QHBoxLayout()
        tip = QLabel(hint)
        tip.setMinimumWidth(1)          # the box is as wide as the panel, never wider
        tip.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        if self.kind == "ask":
            # It no longer closes by itself, so it needs an X; and a button that says
            # plainly how to send.
            from .panel import IconButton
            self.close_btn = IconButton("close", lambda: self.close_box(give_back=True),
                                        tip="Close (what you typed is kept)")
            top.addWidget(self.close_btn)
            row.addWidget(tip, 1)
            self.send_btn = QPushButton("Send  " + chr(0x21B5))
            self.send_btn.setObjectName("send")
            self.send_btn.setToolTip("Send to Claude (same as the Enter key)")
            self.send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.send_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.send_btn.setEnabled(False)
            self.send_btn.clicked.connect(lambda _=False: self._go())
            self.edit.textChanged.connect(
                lambda text: self.send_btn.setEnabled(bool(text.strip())))
            row.addWidget(self.send_btn)
        else:
            row.addWidget(tip)
            row.addStretch(1)
        box.addLayout(row)

    def open_at(self, x: int, y: int, w: int, screen=None) -> None:
        """Open over the panel and take the keyboard. The click on the panel's Search
        button, or the shortcut, is what lets Windows hand the keyboard to us."""
        if not self.isVisible():
            self._prev = 0
        self._remember_front()
        if screen is not None:
            handle = self.windowHandle()
            (handle.setScreen if handle is not None else self.setScreen)(screen)
        self.setGeometry(x, y, w, self.sizeHint().height())
        if self.kind == "search":
            self.edit.clear()               # an unsent question is kept; a search isn't
        self.show()
        hwnd = self.hwnd = int(self.winId())
        # Shown in screen shares only when the panel is; Second Brain's
        # own looks skip any picture it sits in (watcher.own_rects).
        winapi.in_screen_shares(hwnd, self.in_shares)
        self.raise_()
        self.activateWindow()
        winapi.user32.SetForegroundWindow(hwnd)
        self.edit.setFocus(Qt.FocusReason.OtherFocusReason)

    def _remember_front(self) -> None:
        """The window to hand the keyboard back to: the last one in front that isn't ours."""
        win = winapi.foreground()
        if win is not None and win.pid != winapi.own_pid():
            self._prev = win.hwnd

    def _go(self) -> None:
        query = self.edit.text().strip()
        if self.kind == "ask":
            if not query:
                return                      # nothing typed yet: stay
            self.edit.clear()
        self.close_box(give_back=True)
        if query:
            self.search.emit(query)

    def close_box(self, *, give_back: bool) -> None:
        if not self.isVisible():
            return
        prev = self._prev                   # first: hiding can report a focus change
        self.hide()
        self._prev = 0
        if give_back and prev and winapi.user32.IsWindow(prev):
            winapi.user32.SetForegroundWindow(prev)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close_box(give_back=True)
            return
        super().keyPressEvent(event)

    def changeEvent(self, event) -> None:
        # He clicked somewhere else. The notes search just goes (he already chose where
        # the keyboard goes). The Ask box stays, and remembers that window.
        super().changeEvent(event)
        if event.type() == event.Type.ActivationChange and not self.isActiveWindow():
            if self.kind == "ask":
                self._remember_front()
            else:
                self.close_box(give_back=False)
