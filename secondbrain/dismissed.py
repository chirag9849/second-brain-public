"""What he dismissed with a card's X, kept across restarts ("I told
you after a restart, the card I dismissed stays gone").

One small JSON file per kind in `data/`:
  - `dismissed_cards.json`: the headline of each ordinary card he closed with X (the same
    headline feedback.jsonl already keeps; no other screen text). The brain's card gate
    drops a new card or idea that reads like one of them.
  - `dismissed_findings.json`: Excel model check findings, as fingerprints only (the
    workbook's full path hashed, the finding's key, its description hashed). No file
    name, cell text or value is stored.

Bounded: at most `MAX_ITEMS` entries and `MAX_DAYS` days each; the oldest go first.
Clear is never a dismissal; Bring back right after an X takes it back.
To forget every dismissal: stop Second Brain and run `python -m secondbrain
--forget-dismissed` (it also brings back REMEMBER notes he closed with X).
Standard library only. A broken file is logged and treated as empty."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path

log = logging.getLogger("secondbrain.dismissed")

CARDS_FILE = "dismissed_cards.json"
FINDINGS_FILE = "dismissed_findings.json"
MAX_ITEMS = 500
MAX_DAYS = 365
VERSION = 1
WHY_NOT = "idea dismissed before"       # the brain's gate reason, kept here (see brain.py)
GATE_DROP = ("", WHY_NOT)              # (idea, why_not) when the gate drops an idea


class Store:
    """A bounded set of keys with the time each was added. Thread-safe. `path=None` keeps
    it in memory only (tests, demo runs)."""

    def __init__(self, path=None, *, max_items: int = MAX_ITEMS, max_days: float = MAX_DAYS,
                 clock=time.time):
        self.path = Path(path) if path else None
        self.max_items = int(max_items)
        self.max_days = float(max_days)
        self.clock = clock
        self._lock = threading.Lock()
        self._items: dict[str, float] = {}
        self._load()

    def _load(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            items = data.get("items") if isinstance(data, dict) else None
            if not isinstance(items, dict):
                raise ValueError("no items")
            for k, t in items.items():
                if isinstance(k, str) and k and isinstance(t, (int, float)) \
                        and not isinstance(t, bool):
                    self._items[k] = float(t)
        except (OSError, ValueError, AttributeError) as exc:
            log.error("dismissed: %s is unreadable (%s); starting empty", self.path, exc)
            self._items = {}
        self._trim()

    def _trim(self) -> None:
        oldest = self.clock() - self.max_days * 86400
        keep = sorted(((t, k) for k, t in self._items.items() if t >= oldest), reverse=True)
        self._items = {k: t for t, k in keep[:max(0, self.max_items)]}

    def _save(self) -> None:
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"version": VERSION, "items": self._items},
                                      ensure_ascii=False, indent=0), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            log.exception("dismissed: couldn't save %s", self.path)

    def add(self, key: str) -> None:
        key = str(key or "").strip()
        if not key:
            return
        with self._lock:
            self._items[key] = self.clock()
            self._trim()
            self._save()

    def remove(self, key: str) -> None:
        with self._lock:
            if self._items.pop(str(key or "").strip(), None) is not None:
                self._save()

    def has(self, key: str) -> bool:
        with self._lock:
            return str(key or "").strip() in self._items

    def keys(self) -> list[str]:
        with self._lock:
            return list(self._items)

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


def cards_store(data_dir) -> Store:
    """The brain's store of dismissed card headlines (memory only without a data folder)."""
    return Store(Path(data_dir) / CARDS_FILE if data_dir else None)


def card_key(card: dict) -> str:
    """What is kept for an ordinary card: its headline as plain text, the same text
    feedback.jsonl already keeps. Nothing else from the screen."""
    from . import marks
    return marks.plain(str((card or {}).get("headline") or "")).strip()


def forget_all(data_dir) -> list[str]:
    """Forget every dismissal: the two files go, and REMEMBER notes he closed with X come
    back into the schedule. Run while Second Brain is stopped. Returns what changed."""
    done = []
    data_dir = Path(data_dir)
    for name in (CARDS_FILE, FINDINGS_FILE):
        f = data_dir / name
        if f.exists():
            try:
                f.unlink()
                done.append(name)
            except OSError:
                log.exception("dismissed: couldn't delete %s", f)
    try:
        from . import recall
        n = recall.forget_dismissed(data_dir / recall.FILE_NAME)
        if n:
            done.append(f"{n} REMEMBER note(s)")
    except Exception:
        log.exception("dismissed: couldn't bring back REMEMBER notes")
    return done
