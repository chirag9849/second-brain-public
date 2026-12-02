"""A saved note, shown inside the panel ("Why does the open note thing
in the Second Brain not open right there? Instead, it asks me to open somewhere else").

It was handed to Windows, which had no app for .md files and asked him to pick one. Now
the note takes the cards' place until he presses Back. Being part of the panel, it follows
the panel's screen share setting and is painted out of Second Brain's own looks.

A note holds text from web pages and from the model, so all of it is escaped (marks.rich):
nothing in a note can become a tag, a link or a picture."""
from __future__ import annotations

import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QPushButton, QTextBrowser, QVBoxLayout

from . import marks
from .store import _split_front_matter

HEAD_COLOUR = "#4da2ff"
BOLD_COLOUR = "#ffffff"


def render(raw: str) -> str:
    """The note's Markdown as safe HTML. Only what the vault writes is formatted:
    headings, bullet lines, **bold** and paragraphs. The front matter is left out."""
    parts = _split_front_matter(raw)
    body = parts[1] if parts else raw
    out: list[str] = []
    para: list[str] = []

    def flush() -> None:
        if para:
            out.append("<p>" + marks.rich(" ".join(para), BOLD_COLOUR) + "</p>")
            para.clear()

    for line in body.replace("\r\n", "\n").split("\n"):
        s = line.strip()
        head = re.match(r"^(#{1,6})\s+(.*)$", s)
        if not s:
            flush()
        elif head:
            flush()
            size = "13pt" if len(head.group(1)) == 1 else "10.5pt"
            colour = BOLD_COLOUR if len(head.group(1)) == 1 else HEAD_COLOUR
            out.append(f'<p style="font-size:{size}; font-weight:700; color:{colour};">'
                       f"{marks.rich(head.group(2), colour)}</p>")
        elif s.startswith("- "):
            flush()
            out.append(f"<p>{chr(0x2022)} {marks.rich(s[2:], BOLD_COLOUR)}</p>")
        else:
            para.append(s)
    flush()
    return "".join(out)


class NoteView(QFrame):
    """A Back button over the note's text. It never takes the keyboard, like the panel."""

    def __init__(self, on_back):
        super().__init__()
        self.setObjectName("noteview")
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
        self.back = QPushButton("Back to cards")
        self.back.setObjectName("second")
        self.back.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.back.clicked.connect(lambda _=False: on_back())
        box.addWidget(self.back, 0, Qt.AlignmentFlag.AlignLeft)
        self.text = QTextBrowser()
        self.text.setObjectName("notetext")
        self.text.setOpenLinks(False)
        self.text.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.text.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.text.setMinimumWidth(1)        # a long word never widens the panel
        box.addWidget(self.text, 1)

    def load(self, raw: str) -> None:
        self.back.setText("Back to cards")
        self.text.setHtml(render(raw))
