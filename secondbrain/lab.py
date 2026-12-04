"""Two free ideas, run in SHADOW for a week ("Sure, you can try it").

Prototype: branch fable/create-sb-lab (`secondbrain/recall.py` there; renamed here because
`recall.py` on main is the spaced-recall module). Ported and rewired to run on what the
watcher already reads, with no paid call and no card:

  Idea 1, "your notes in chats": on a chat window (Claude, WhatsApp, Slack, Teams...) the
    local meaning search finds his own notes close to what the screen says. Shadow: it
    logs whether it WOULD have offered "Your notes on this" (with Copy) instead of a paid
    look at that chat. Paid looks go on exactly as before; nothing is skipped.
  Idea 2, "a link from an older note, no paid call": while he reads, the closest key point
    of a note first read at least `min_age_h` earlier, only if it shares `need_overlap`
    words or names with the page. Shadow: it logs whether it WOULD have shown a
    FROM YOUR NOTES card quoting that key point.

What it writes, `data/lab_shadow.jsonl`: one line per case with the time, the idea, the app
name, whether it would have shown, the note ids, each note's visit count and last-read
date at that moment, and the best score. NEVER screen text, never a title. Lines for the
same window and notes are written once per `repeat_s`. `note_opened` adds a line when he
opens a note in the panel.

It stops by itself `days` days (7) after its first run: the first run is written to
`data/lab_state.json`, and when the week is over it logs one line, writes the end to that
file and does nothing more (not even loading anything). It shows nothing and costs Rs 0:
the meaning search runs on the processor. It only sees windows that already passed the
block list and the secrets check (`watcher.TextMoment`). `scripts/lab_report.py` reads the
log and prints numbers only."""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from .store import _STOP, _tokens

log = logging.getLogger("secondbrain.lab")

LOG_NAME = "lab_shadow.jsonl"
STATE_NAME = "lab_state.json"
CHAT_KINDS = frozenset({"ai chat", "chat"})
READ_KINDS = frozenset({"browser", "pdf", "document", "reading"})
NOT_NOTES = ("journal",)
# A moment is only considered when the screen has settled or a window is new: not while
# he types.
MOMENTS = ("settled", "new window")


def _parse(stamp) -> datetime | None:
    text = str(stamp or "").strip().replace("T", " ")[:19]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:len(fmt) + 2], fmt)
        except ValueError:
            continue
    return None


def is_older(first_read, now: datetime, min_age_h: float) -> bool:
    """First read at least `min_age_h` before `now`. An unknown date is never older."""
    first = _parse(first_read)
    return first is not None and now - first >= timedelta(hours=float(min_age_h))


def points_of(note) -> list[str]:
    """The note's own sentences a card may quote: key points, then the summary's first."""
    out = [" ".join(str(p).split()) for p in (getattr(note, "key_points", None) or [])]
    summary = " ".join(str(getattr(note, "summary", "") or "").split())
    if summary:
        out.append(summary.split(". ")[0])
    return [p for p in out if len(p.split()) >= 4]


def _informative(text: str) -> set[str]:
    return {t for t in _tokens(text) if len(t) >= 4 and t not in _STOP and not t.isdigit()}


def overlap(page_text: str, note, point: str) -> int:
    """Words the key point shares with the page, plus the note's named entities found on
    the page."""
    page = _informative(page_text)
    shared = len(page & _informative(point))
    low = " ".join(page_text.lower().split())
    ents = sum(1 for e in (getattr(note, "entities", None) or [])
               if len(str(e)) >= 3 and str(e).lower() in low)
    return shared + ents


def body_text(lines, limit: int = 1500) -> str:
    """The screen's paragraph-like lines (five words or more), joined, capped."""
    out, size = [], 0
    for ln in lines or []:
        t = " ".join(str(getattr(ln, "text", ln)).split())
        if len(t.split()) >= 5:
            out.append(t)
            size += len(t) + 1
            if size >= limit:
                break
    return " ".join(out)[:limit]


class Lab(threading.Thread):
    def __init__(self, cfg, *, meaning, vault, privacy, data_dir, paused=lambda: False,
                 clock=time.time):
        super().__init__(name="lab", daemon=True)
        self.s = cfg.lab
        self.meaning, self.vault, self.privacy = meaning, vault, privacy
        self.dir = Path(data_dir)
        self.paused = paused
        self.clock = clock
        self._halt = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._job = None
        self._seen: dict = {}
        self._first = 0.0
        self._ended = False
        self.rows = 0
        self.chat_looks = 0
        self.last = ""
        self._load_state()

    # --- the week ---

    def _state_path(self) -> Path:
        return self.dir / STATE_NAME

    def _load_state(self) -> None:
        try:
            st = json.loads(self._state_path().read_text(encoding="utf-8"))
            self._first = float(st.get("first_run") or 0.0)
            self._ended = bool(st.get("ended"))
        except (OSError, ValueError, TypeError):
            self._first, self._ended = 0.0, False

    def _save_state(self) -> None:
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            self._state_path().write_text(json.dumps(
                {"first_run": self._first, "ended": self._ended}), encoding="utf-8")
        except OSError:
            log.warning("lab: couldn't save its state", exc_info=True)

    def active(self, now: float | None = None) -> bool:
        """Is the shadow week still running? The first call starts it."""
        if not bool(self.s.shadow) or self._ended:
            return False
        now = self.clock() if now is None else now
        if not self._first:
            self._first = now
            self._save_state()
            log.info("lab: shadow week started (%d days, no cards, no cost)", int(self.s.days))
        if now >= self._first + float(self.s.days) * 86400.0:
            self._ended = True
            self._save_state()
            log.info("lab: shadow week over; stopped (%d lines, read them with "
                     "scripts/lab_report.py)", self.rows)
            return False
        return True

    # --- from other threads: cheap ---

    def stop(self) -> None:
        self._halt.set()
        self._wake.set()

    def run(self) -> None:
        while not self._halt.is_set():
            self._wake.wait(0.5)
            self._wake.clear()
            try:
                self.step()
            except Exception:
                log.exception("lab: a case failed")

    def offer(self, moment) -> str:
        """One moment from the watcher. Returns why nothing, or "queued"."""
        try:
            self.last = self._offer(moment)
        except Exception:
            log.exception("lab: a moment failed")
            self.last = "error"
        return self.last

    def _offer(self, moment) -> str:
        if not self.active():
            return "off"
        if self.paused():
            return "paused"
        if getattr(moment, "reason", "") not in MOMENTS:
            return "typing"
        kind = str(getattr(moment, "kind", ""))
        if kind in CHAT_KINDS:
            idea = 1
        elif kind in READ_KINDS:
            idea = 2
        else:
            return "other window"
        with self._lock:
            self._job = (idea, moment)
        self._wake.set()
        return "queued"

    def looked(self, obs) -> None:
        """A paid look happened (brain.submit). Counted for the chat windows only, so the
        report can say what idea 1 would have saved."""
        if str(getattr(obs, "kind", "")) in CHAT_KINDS and self.active():
            self.chat_looks += 1
            self._write({"idea": "look", "app": str(getattr(obs, "app", "")), "kind": "chat"})

    def note_opened(self, path) -> None:
        """He opened a note in the panel (any card). The report counts it if the note was
        one the lab matched."""
        if not self.active():
            return
        try:
            note = self.vault.find_by_path(path)
        except Exception:
            note = None
        if note is not None:
            self._write({"idea": "opened", "note": note.id})

    # --- on this thread ---

    def step(self) -> str:
        with self._lock:
            job, self._job = self._job, None
        if job is None:
            return "idle"
        idea, moment = job
        if not self.active():
            return "off"
        if self.meaning is None or not getattr(self.meaning, "ready", False):
            return self._row(idea, moment, [], 0.0, "no meaning search yet")
        t0 = time.perf_counter()
        if idea == 1:
            ids, best, why = self._chat(moment)
        else:
            ids, best, why = self._link(moment)
        return self._row(idea, moment, ids, best, why, ms=(time.perf_counter() - t0) * 1000)

    def _vector(self, text: str):
        return self.meaning.query_vector(text)

    def _chat(self, moment):
        """Notes close to what the chat window says: (ids, best score, why)."""
        text = body_text(getattr(moment, "lines", []), 1500) or getattr(moment, "text", "")[:1500]
        qvec = self._vector(text)
        if qvec is None:
            return [], 0.0, "no query"
        found = self.meaning.search(qvec, limit=8, floor=float(self.s.chat_floor),
                                    skip_kinds=NOT_NOTES)
        ids, best = [], 0.0
        for p in found:
            if p.note_id in ids or not self.privacy.check_text(p.text).allowed:
                continue
            ids.append(p.note_id)
            best = max(best, float(p.score))
            if len(ids) >= int(self.s.chat_notes):
                break
        return ids, best, "" if ids else "no close note"

    def _link(self, moment):
        """One older note's key point close to the page being read: ([id], score, why)."""
        words = len(str(getattr(moment, "text", "")).split())
        if words < int(self.s.min_words):
            return [], 0.0, "too little text"
        page = body_text(getattr(moment, "lines", []), 1500)
        qvec = self._vector(page) if page else None
        if qvec is None:
            return [], 0.0, "no query"
        reading = ""
        url = getattr(moment, "url", None)
        if url:
            try:
                n = self.vault.find_by_url(url)
                reading = n.id if n is not None else ""
            except Exception:
                reading = ""
        near = self.meaning.search(qvec, limit=10, floor=float(self.s.link_floor) - 0.1,
                                   exclude_ids=(reading,) if reading else (),
                                   skip_kinds=NOT_NOTES)
        now = datetime.fromtimestamp(self.clock())
        best_id, best_score = "", 0.0
        seen = set()
        for p in near:
            if p.note_id in seen:
                continue
            seen.add(p.note_id)
            note = self.vault.get(p.note_id)
            if note is None or getattr(note, "kind", "article") in ("journal", "noted"):
                continue
            if not is_older(note.first_read, now, float(self.s.min_age_h)):
                continue
            for point in points_of(note):
                score = self.meaning.similarity(qvec, point)
                if score is None or score < float(self.s.link_floor):
                    continue
                if not self.privacy.check_text(point).allowed:
                    continue
                if overlap(page, note, point) < int(self.s.need_overlap):
                    continue
                if score > best_score:
                    best_id, best_score = note.id, float(score)
        return ([best_id] if best_id else []), best_score, "" if best_id else "no older close note"

    # --- the log ---

    def _row(self, idea, moment, ids, best, why, ms: float = 0.0) -> str:
        app = str(getattr(moment, "app", ""))
        key = (idea, app, tuple(ids))
        now = self.clock()
        if now - self._seen.get(key, float("-inf")) < float(self.s.repeat_s):
            return "repeat"
        self._seen[key] = now
        if len(self._seen) > 200:
            self._seen.pop(next(iter(self._seen)))
        visits, reads = [], []
        for nid in ids:
            try:
                n = self.vault.get(nid)
            except Exception:
                n = None
            visits.append(int(getattr(n, "visits", 0) or 0))
            reads.append(str(getattr(n, "last_read", "") or ""))
        self._write({"idea": idea, "app": app, "would": bool(ids), "notes": list(ids),
                     "visits": visits, "last_read": reads, "best": round(float(best), 3),
                     "why": why, "ms": int(ms)})
        return "would show" if ids else "nothing"

    def _write(self, row: dict) -> None:
        row = {"t": round(self.clock(), 1), **row}
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            with open(self.dir / LOG_NAME, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            self.rows += 1
        except OSError:
            log.warning("lab: couldn't write its log", exc_info=True)
