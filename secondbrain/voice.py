"""The panel's buttons by voice ("Build voice commands").

Jarvis's `second_brain_control` tool writes one line to data/heard.jsonl whose "kind" is
the button: pause, resume, search, clear, bring_back, show_me, open_note. `handle` does
what the button would do. Everything here is reversible or read-only, which is why
Jarvis doesn't ask "allowed, allowed" for it."""
from __future__ import annotations

import logging
import re
import time

log = logging.getLogger("secondbrain.voice")

KINDS = ("pause", "resume", "search", "clear", "bring_back", "show_me", "open_note",
         # Added 2026-11-20 ("Build the hey jarvis note this thing ... day and week
         # in review, and presenter mode and model tour"). Each calls a Controller method;
         # until that method exists the panel says it isn't ready.
         "note", "review", "tour", "presenter")

# kind -> the Controller method that does it, and what the panel says if it is missing.
LATER_KINDS = {"note": "on_note", "review": "on_review", "tour": "on_tour",
               "presenter": "on_presenter"}


def _say(app, headline: str) -> None:
    """A short note in the panel when a spoken command can't be done as asked."""
    app.bus.card.emit({"kind": "note", "ts": time.time(), "headline": headline,
                       "text": headline, "points": []})


def newest(cards: list[dict], want) -> dict | None:
    """The newest card (cards are oldest first) that passes `want`."""
    return next((c for c in reversed(cards) if want(c)), None)


def note_path(card: dict) -> str:
    """The note a card rests on, or the first match of a SEARCH card."""
    if card.get("note_path"):
        return str(card["note_path"])
    hits = card.get("hits") or []
    return str(hits[0].get("path", "")) if hits else ""


_NUMBERS = {"first": 1, "one": 1, "1": 1, "second": 2, "two": 2, "2": 2,
            "third": 3, "three": 3, "3": 3}
_SCREEN_ASK = re.compile(
    r"\b(?:move|shift|put|send|take)\b.*\bsecond\s*brain\b.*?\b(?:to|on|onto|over to)\s+"
    r"(?:my\s+|the\s+)?(?:(first|second|third|one|two|three|1|2|3)(?:st|nd|rd)?\s+"
    r"(?:monitor|screen|display)|(?:monitor|screen|display)\s+(one|two|three|1|2|3))\b",
    re.I)


def screen_request(text: str) -> int:
    """The screen number in "move my second brain to my third monitor" (Jarvis's
    numbering: 1 = 144 Hz, 2 = 240 Hz, 3 = projector), or 0 when it isn't such a request."""
    m = _SCREEN_ASK.search(text or "")
    if not m:
        if re.search(r"\b(?:move|shift|put|send|take)\b.*\bsecond\s*brain\b.*\bprojector\b",
                     text or "", re.I):
            return 3                        # Jarvis's screen 3 is the projector
        return 0
    return _NUMBERS.get((m.group(1) or m.group(2) or "").lower(), 0)


def handle(app, kind: str, text: str) -> bool:
    """Carry out one spoken command. Returns False if `kind` isn't one of these, so the
    caller can treat the line as something else. `app` is the Controller."""
    if kind not in KINDS:
        return False
    log.info("voice: %s", kind)                    # never the search words
    if kind in LATER_KINDS:
        # note: text = his words. review: text = "day" or "week". tour: text unused.
        # presenter: text = "on", "off" or "" (switch).
        method = getattr(app, LATER_KINDS[kind], None)
        if method is None:
            _say(app, f"'{kind}' isn't built into Second Brain yet.")
        else:
            method(text.strip())
        return True
    if kind == "pause":
        if not app.paused:
            app.toggle_pause()
    elif kind == "resume":
        if app.paused:
            app.toggle_pause()
    elif kind == "search":
        if text.strip():
            app.on_search(text.strip())
        else:
            _say(app, "I didn't catch what to search for. Try: search my notes for ...")
    elif kind == "clear":
        app.panel.clear_cards()
    elif kind == "bring_back":
        if app.panel.undo_bar.isHidden():
            _say(app, "There is nothing to bring back. Cards can be brought back for "
                      f"{int(float(app.cfg.panel.undo_seconds))} seconds after they go.")
        else:
            app.panel.bring_back()
    elif kind == "show_me":
        card = newest(app.panel.live_cards(), lambda c: bool(c.get("target")))
        if card is None or str(app.cfg.spotlight.mode) == "off":
            _say(app, "No card here points at a place on your screen.")
        else:
            app._point_at(card, by_hand=True)
    elif kind == "open_note":
        card = newest(app.panel.live_cards(), lambda c: bool(note_path(c)))
        if card is None:
            _say(app, "No card here has a note to open.")
        else:
            app.on_open_note({"id": card.get("id", ""), "note_path": note_path(card)})
    return True
