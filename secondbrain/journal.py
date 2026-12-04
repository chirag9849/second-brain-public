"""A text-only activity journal: one JSON line per look and per thing the app did.

Design note: "Build ... also day and week in review ... (make sure they work
properly)". The day and week review (`review.py`) is counted from this file, and the
"Where was I" card (idea 2 in research/ideas.md) can read it later.

What a line holds, and what it never holds:
  look    time, screen number, app, activity, topic, the look's one-line "what", whether
          it was an article and the article's title, and the look's search keywords.
          Never screen text, never a window title, never a picture. A look that was
          blocked or marked sensitive never reaches this file (the brain drops it first,
          and `from_look` checks the words once more).
  card    a card was shown: its kind and headline (not for what he said, or a search).
  saved   an article was filed: title and topic.
  action  what he did with a card: useful, not now, implemented, copied, undone ...
  removed / restored / kept   the X or Clear, Bring back, the keep bookmark.
  app     start, stop, pause, resume.
  review / offer   a review was shown or offered, and for which day.

Lines older than `keep_days` (30) are dropped. Every method is safe to call from any
thread; one Journal object is shared per file (`for_dir`)."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime
from pathlib import Path

log = logging.getLogger("secondbrain.journal")

FILE_NAME = "journal.jsonl"
KEEP_DAYS = 30

_shared: dict[str, "Journal"] = {}
_shared_lock = threading.Lock()


def _clip(value, limit: int) -> str:
    """One line of at most `limit` characters (a stored field, not shown text)."""
    text = " ".join(str(value or "").split())
    return text[:limit]


def for_dir(data_dir, *, keep_days: float | None = None) -> "Journal":
    """The one Journal for `data_dir/journal.jsonl` in this process."""
    path = Path(data_dir) / FILE_NAME
    key = os.path.normcase(os.path.abspath(path))
    with _shared_lock:
        j = _shared.get(key)
        if j is None:
            j = _shared[key] = Journal(path)
    if keep_days is not None:
        j.keep_days = float(keep_days)
    return j


class Journal:
    def __init__(self, path, *, keep_days: float = KEEP_DAYS, clock=time.time):
        self.path = Path(path)
        self.keep_days = float(keep_days)
        self.clock = clock
        self._lock = threading.Lock()
        self._trimmed_on = ""           # the date the file was last trimmed

    # --- writing ---

    def add(self, kind: str, /, **fields) -> dict | None:
        """Append one line. Never raises: the journal must not take the app down.
        `kind` is positional only: a card line has a field named "kind" of its own."""
        ts = float(self.clock())
        line = dict(fields)
        line.update(t=datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"), ts=ts,
                    type=kind)
        try:
            text = json.dumps(line, ensure_ascii=False) + "\n"
        except (TypeError, ValueError):
            log.exception("journal: a %s line couldn't be written as JSON", kind)
            return None
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                today = line["t"][:10]
                if self._trimmed_on != today:
                    self._trim_locked()
                    self._trimmed_on = today
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(text)
            except OSError:
                log.exception("journal: couldn't write to %s", self.path)
                return None
        return line

    def trim(self) -> int:
        """Drop lines older than keep_days. Returns how many were dropped."""
        with self._lock:
            return self._trim_locked()

    def _trim_locked(self) -> int:
        if not self.path.exists():
            return 0
        cutoff = float(self.clock()) - self.keep_days * 86400
        try:
            with open(self.path, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except OSError:
            log.exception("journal: couldn't read %s to trim it", self.path)
            return 0
        keep = []
        for raw in lines:
            if not raw.strip():
                continue
            try:
                ts = float(json.loads(raw)["ts"])
            except (ValueError, KeyError, TypeError):
                continue                    # a broken line goes with the trim
            if ts >= cutoff:
                keep.append(raw if raw.endswith("\n") else raw + "\n")
        dropped = len([r for r in lines if r.strip()]) - len(keep)
        if dropped <= 0:
            return 0
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.writelines(keep)
            os.replace(tmp, self.path)
        except OSError:
            log.exception("journal: couldn't trim %s", self.path)
            return 0
        log.info("journal: dropped %d line(s) older than %g days", dropped, self.keep_days)
        return dropped

    # --- reading ---

    def read(self, start: float | None = None, end: float | None = None) -> list[dict]:
        """The lines with start <= ts < end, oldest first. Broken lines are skipped."""
        with self._lock:
            try:
                with open(self.path, "r", encoding="utf-8", errors="replace") as f:
                    lines = f.readlines()
            except FileNotFoundError:
                return []
            except OSError:
                log.exception("journal: couldn't read %s", self.path)
                return []
        out = []
        for raw in lines:
            try:
                item = json.loads(raw)
                ts = float(item["ts"])
            except (ValueError, KeyError, TypeError):
                continue
            if not isinstance(item, dict):
                continue
            if (start is None or ts >= start) and (end is None or ts < end):
                out.append(item)
        out.sort(key=lambda e: e["ts"])
        return out


# --- the hooks other modules call ---

def from_look(data_dir, obs, see: dict, *, screen: int = 0, privacy=None) -> None:
    """One line for a look that passed every check (called by the brain). Text only:
    the window title and the screen text are never stored. Never raises."""
    if data_dir is None or not see:
        return
    try:
        if see.get("sensitive"):
            return
        is_article = bool(see.get("is_article"))
        what = _clip(see.get("what"), 200)
        title = _clip(see.get("article_title"), 120) if is_article else ""
        keywords = [k for k in (_clip(k, 40) for k in (see.get("keywords") or [])[:8]) if k]
        if privacy is not None and not privacy.check_text(
                " | ".join([what, title] + keywords)).allowed:
            return                          # something private in the words: nothing kept
        for_dir(data_dir).add(
            "look", screen=int(screen or 0), app=_clip(getattr(obs, "app", ""), 60),
            activity=_clip(see.get("activity"), 20), topic=_clip(see.get("topic"), 60),
            what=what, article=is_article, title=title, keywords=keywords)
    except Exception:
        log.exception("journal: a look couldn't be written")


# Card kinds whose headline is kept. What he said ("heard"), a search (his words) and
# problems are logged by kind only.
HEADLINE_KINDS = {"fix", "check", "improve", "faster", "link", "learn", "answer", "saved"}


def card_line(card: dict) -> dict:
    """The fields kept for a card that was shown."""
    kind = str(card.get("kind") or "")
    out = {"id": str(card.get("id") or ""), "kind": kind,
           "app": _clip(card.get("app"), 60)}
    mc = card.get("model_check")
    if isinstance(mc, dict):
        # The model check's card: ids and numbers only. The headline names a label from
        # his model, so it is never kept.
        out["model_check"] = {k: _clip(mc.get(k), 24) for k in ("check", "severity", "key", "wb")}
        return out
    if kind in HEADLINE_KINDS:
        out["headline"] = _clip(card.get("headline") or card.get("text"), 160)
    return out


def saved_line(card: dict) -> dict | None:
    """For a SAVED card: the article's title and topic, and whether it was a re-read.
    The brain's "where" for a saved card is the topic, perhaps followed by
    " (read from your screen)" or ", first read 2026-11-19"."""
    if card.get("kind") != "saved":
        return None
    headline = str(card.get("headline") or "")
    reread = headline.startswith("You've read this before: ")
    title = headline[len("You've read this before: "):] if reread else headline
    topic = str(card.get("where") or "").split(" (")[0].split(", first read")[0]
    return {"id": str(card.get("id") or ""), "title": _clip(title, 160),
            "topic": _clip(topic, 60) or "Unsorted", "reread": reread}


# --- the "today" line in the panel's header (parked idea, built 2026-11-20 17:30) ---

IDEA_KINDS = {"check", "improve", "faster", "link", "learn"}


class TodayCounts:
    """Counts for "Today: 4 saved, 2 fixes, 3 ideas, 1 done", kept in memory: loaded once
    from the journal at start, then one line at a time as the app writes them (reading
    a month of journal on every card would stall the panel). The day starts at
    `starts_at` o'clock, like the review's. Counted:
      saved  articles filed today (a re-read of an old one is not counted)
      fixes  FIX cards shown
      ideas  CHECK, IMPROVE, FASTER WAY, FROM YOUR NOTES and LEARN cards shown
      done   Implement or Copy that worked, minus Undo"""

    def __init__(self, starts_at: int = 4, clock=time.time):
        self.starts_at = int(starts_at)
        self.clock = clock
        self.day = None
        self.saved = self.fixes = self.ideas = self.done = 0
        self._lock = threading.RLock()      # loaded on the boot thread, added to on Qt's

    def _day(self, ts: float):
        return datetime.fromtimestamp(float(ts) - self.starts_at * 3600).date()

    def _roll(self) -> bool:
        day = self._day(self.clock())
        if day != self.day:
            self.day = day
            self.saved = self.fixes = self.ideas = self.done = 0
            return True
        return False

    def load(self, lines) -> None:
        with self._lock:
            self.day = None
            self._roll()
            for line in lines or []:
                self.add(line)

    def add(self, line: dict) -> bool:
        """Count one journal line. True when the line (or a new day) changed the counts."""
        with self._lock:
            return self._add(line)

    def _add(self, line: dict) -> bool:
        changed = self._roll()
        try:
            if self._day(line.get("ts", self.clock())) != self.day:
                return changed
        except (TypeError, ValueError, OverflowError, OSError):
            return changed
        kind = line.get("type")
        if kind == "saved" and not line.get("reread"):
            self.saved += 1
        elif kind == "card" and line.get("kind") == "fix":
            self.fixes += 1
        elif kind == "card" and line.get("kind") in IDEA_KINDS:
            self.ideas += 1
        elif kind == "action" and line.get("verdict") in ("implemented", "copied"):
            self.done += 1
        elif kind == "action" and line.get("verdict") == "undone":
            self.done = max(0, self.done - 1)
        else:
            return changed
        return True

    def parts(self) -> list[tuple[int, str, str]]:
        """(count, words, card kind for the colour), zero counts left out."""
        with self._lock:
            self._roll()
            return self._parts()

    def _parts(self) -> list[tuple[int, str, str]]:
        def n(k, one, many):
            return one if k == 1 else many
        items = [(self.saved, "saved", "saved"),
                 (self.fixes, n(self.fixes, "fix", "fixes"), "fix"),
                 (self.ideas, n(self.ideas, "idea", "ideas"), "improve"),
                 (self.done, "done", "faster")]
        return [(k, w, c) for k, w, c in items if k > 0]

    def plain(self) -> str:
        parts = self.parts()
        if not parts:
            return "Today: nothing yet"
        return "Today: " + (" " + chr(0xB7) + " ").join(f"{k} {w}" for k, w, _ in parts)
