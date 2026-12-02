"""Emphasis inside a card's lines, so the eye lands on what matters.

Design note: "the points that you write should have things like bolds and
underlines so that I can only focus on the main things ... I can quickly take a glance".

A model may mark words in two ways and no others:
    **like this**    the words that matter most (shown bold, in the card's colour)
    __like this__    the exact thing to change (shown underlined, white)

`rich` turns one line into the small piece of HTML the panel shows. Everything the model
wrote is escaped first, so it can never add a tag, a link or a picture of its own: the
only tags in the result are the two this module writes.

An answer to his question may also start a line in a few set ways (
"different types of texts or text styles or emojis ... without overdoing it"): `line_kind`
reads the start; the rest of the line still goes through `rich`."""
from __future__ import annotations

import html
import re

_BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
_UNDER = re.compile(r"__(?=\S)(.+?)(?<=\S)__")
_COLOUR = re.compile(r"^#[0-9a-fA-F]{6}$")
_HEAD = re.compile(r"^##\s+(\S.*)$", re.DOTALL)
_STEP = re.compile(r"^(\d{1,2})[.)]\s+(\S.*)$", re.DOTALL)
# The only emoji that become a line's marker: tip, warning, do this, don't, bottom line,
# numbers, look here.
ICONS = tuple(chr(c) for c in (0x1F4A1, 0x26A0, 0x2705, 0x274C, 0x1F4CC, 0x1F4CA, 0x1F449))
_ICON = re.compile("^((?:" + "|".join(ICONS) + ")" + chr(0xFE0F) + "?)" + r"\s*(\S.*)$",
                   re.DOTALL)


def line_kind(text: str) -> tuple[str, str, str]:
    """(kind, marker, the rest) for one line of an answer. kind is "head" (a small
    sub-heading), "step" (marker is its number), "icon" (marker is the emoji) or "point"."""
    text = text or ""
    m = _HEAD.match(text)
    if m:
        return "head", "", m.group(1)
    for kind, pattern in (("step", _STEP), ("icon", _ICON)):
        m = pattern.match(text)
        if m:
            return kind, m.group(1), m.group(2)
    return "point", "", text


def first_line(points: list) -> str:
    """The first line worth showing on its own: not a sub-heading, unless that is all."""
    for p in points:
        kind, _, rest = line_kind(p)
        if kind != "head":
            return rest if kind == "step" else p        # a step number alone means nothing
    return line_kind(points[0])[2] if points else ""


def plain(text: str) -> str:
    """The line without its marks, for comparing, logging and the clipboard."""
    return _UNDER.sub(r"\1", _BOLD.sub(r"\1", text or ""))


def rich(text: str, colour: str = "#ffffff") -> str:
    """One line as safe HTML. `colour` is the card's own colour, '#rrggbb'."""
    if not _COLOUR.match(colour or ""):
        colour = "#ffffff"
    out = html.escape(text or "", quote=True)
    out = _BOLD.sub(lambda m: f'<span style="font-weight:700; color:{colour};">'
                              f'{m.group(1)}</span>', out)
    out = _UNDER.sub(lambda m: '<span style="text-decoration:underline; font-weight:700; '
                               f'color:#ffffff;">{m.group(1)}</span>', out)
    return out.replace("\n", "<br>")
