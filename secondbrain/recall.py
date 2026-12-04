"""Spaced recall: brings back a few saved notes at growing gaps, so he keeps what he read.

Idea 5 in research/ideas.md ("Quiz me") without the model: no questions are written and
no call is made. The notes themselves come back. On by default: one folded card a day
with up to three short reminders (each up to three related notes), offered at start and
again when a new day begins while the app runs; `[recall] enabled = false` turns it off. It respects pause (the card waits until he resumes), presenter mode (the card is a
private kind, veiled while he presents) and the block list (a note whose title, address or
text the block list refuses never comes back).

How it works, in order:
  1. Pick. Every article or spoken note gets a free "worth" score from what the vault
     already knows: he noted it by voice, he came back to it, it has key points, it is a
     full article and not a few screen lines. Notes at or over `min_score` enter the
     schedule, at most `new_per_day` a day (best first), only if read in the last
     `lookback_days`. One a day keeps the schedule's demand inside the daily cap: with
     two a day the backlog grew and the simulation remembered less (recall_sim.py).
  2. Space. Each note climbs a ladder of gaps (default 1, 3, 7, 16, 35 days). Opening it
     is a review: one step up. A note shown late and still opened jumps to the first step
     longer than the time it really waited. Past the last step it is done.
  3. Adjust. Shown and not opened by the next reminder day = skipped: one step down, so
     it comes back sooner (`skip_back` steps). `max_skips` skips in a row and it is dropped for good.
     Re-reading it on his own (the vault's last_read moves on) counts as a review.
  4. Cap and group. At most `per_day` reminders a day. Due notes that are about the same
     thing (same topic and a shared name or enough shared words, or two shared names)
     travel together as one reminder of up to `per_group` notes. A related note due in
     the next `pull_ahead_days` days may join early.

State: one JSON file (`data/recall.json`). Dates only, from the clock passed in (tests
use a fake one). Standard library only. Nothing here leaves the PC."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from .store import _STOP, _tokens

log = logging.getLogger("secondbrain.recall")

FILE_NAME = "recall.json"
VERSION = 1
KINDS = ("article", "noted")

DEFAULTS = {
    "enabled": True,
    "per_day": 3,
    "per_group": 3,
    "new_per_day": 1,
    "ladder_days": [1, 3, 7, 16, 35],
    "min_score": 2.0,
    "lookback_days": 30,
    "max_skips": 3,
    "skip_back": 1,
    "order": "late",
    "pull_ahead_days": 2,
    "group_overlap": 0.25,
    "dismiss_is_final": True,
}


def settings(cfg) -> dict:
    """The [recall] settings over the defaults; works with a plain dict or the app's cfg."""
    out = dict(DEFAULTS)
    try:
        sec = cfg["recall"] if cfg is not None else {}
    except (KeyError, TypeError):
        sec = {}
    for k, v in dict(sec or {}).items():
        if k in out:
            out[k] = v
    return out


# ---------------------------------------------------------------- what can come back

@dataclass
class Item:
    id: str
    title: str
    kind: str = "article"
    topic: str = ""
    entities: list[str] = field(default_factory=list)
    key_points: list[str] = field(default_factory=list)
    summary: str = ""
    words: int = 0
    visits: int = 1
    source: str = "fetched"
    first_read: date | None = None
    last_read: date | None = None
    path: str = ""
    url: str = ""


def _day(stamp) -> date | None:
    if isinstance(stamp, datetime):
        return stamp.date()
    if isinstance(stamp, date):
        return stamp
    try:
        return datetime.strptime(str(stamp)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def from_note(note) -> Item | None:
    """An Item from a store.Note; None for kinds that never come back (journal days)."""
    if getattr(note, "kind", "") not in KINDS:
        return None
    text = getattr(note, "text", "") or ""
    return Item(id=note.id, title=note.title, kind=note.kind, topic=note.topic,
                entities=list(note.entities or []), key_points=list(note.key_points or []),
                summary=note.summary or "", words=len(text.split()),
                visits=int(note.visits or 1), source=note.source or "",
                first_read=_day(note.first_read), last_read=_day(note.last_read),
                path=str(note.path or ""), url=str(getattr(note, "url", "") or ""))


def worth(item: Item) -> float:
    """A free score: how likely this note is worth keeping in his head.
    Spoken notes are his own choice, so they count most; coming back to an article
    counts next. Short screen captures with nothing filed about them count least."""
    s = 0.0
    if item.kind == "noted":
        s += 3.0
    s += min(max(item.visits - 1, 0), 3) * 1.0
    if len(item.key_points) >= 2:
        s += 1.0
    if item.summary.strip():
        s += 0.5
    if item.source == "fetched":
        s += 0.5
    if item.kind == "article" and item.words < 150:
        s -= 1.0
    return s


def _terms(item: Item) -> set[str]:
    words = _tokens(" ".join([item.title, *item.key_points]))
    return {w for w in words if w not in _STOP and len(w) > 2}


def related(a: Item, b: Item, overlap: float = DEFAULTS["group_overlap"]) -> bool:
    """Same thing: same topic with a shared name or enough shared words, or two shared
    names in any topic."""
    ea = {e.casefold() for e in a.entities}
    eb = {e.casefold() for e in b.entities}
    shared = len(ea & eb)
    if shared >= 2:
        return True
    if not a.topic or a.topic.casefold() != b.topic.casefold():
        return False
    if shared >= 1:
        return True
    ta, tb = _terms(a), _terms(b)
    if not ta or not tb:
        return False
    return len(ta & tb) / len(ta | tb) >= overlap


# ---------------------------------------------------------------- the schedule

@dataclass
class Group:
    lead: Item
    more: list[Item] = field(default_factory=list)

    @property
    def items(self) -> list[Item]:
        return [self.lead, *self.more]


class Recall:
    """The schedule. Every method takes `today` (a date); nothing reads the real clock."""

    def __init__(self, path=None, cfg=None):
        self.path = Path(path) if path else None
        self.s = settings(cfg)
        self._lock = threading.RLock()
        self.state = {"version": VERSION, "items": {}, "shown": {}, "days": {}}
        self._load()

    # --- file ---

    def _load(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            log.error("recall: %s is unreadable (%s); starting empty", self.path, exc)
            return
        if isinstance(data, dict) and data.get("version") == VERSION:
            for key in ("items", "shown", "days"):
                if isinstance(data.get(key), dict):
                    self.state[key] = data[key]
        self._clean()

    def _clean(self) -> None:
        """Drop records a hand edit or a half-written file left in a shape the code can't
        use (not a dict, no state or step, a step past the ladder, a bad date). One bad
        record must never stop the reminders."""
        top = len(self.ladder) - 1
        items, bad = {}, 0
        for iid, rec in self.state["items"].items():
            ok = (isinstance(rec, dict) and rec.get("state") in ("active", "done", "dropped")
                  and isinstance(rec.get("step"), int) and not isinstance(rec.get("step"), bool)
                  and 0 <= rec["step"] <= top)
            if ok and rec["state"] == "active" and _day(rec.get("due")) is None:
                ok = False
            if ok:
                items[str(iid)] = rec
            else:
                bad += 1
        shown = {}
        for iid, info in self.state["shown"].items():
            if isinstance(info, dict) and _day(info.get("on")) is not None:
                shown[str(iid)] = info
            else:
                bad += 1
        days = {}
        for k, v in self.state["days"].items():
            if isinstance(v, dict) and _day(k) is not None and all(
                    isinstance(v.get(n, 0), int) and not isinstance(v.get(n, 0), bool)
                    for n in ("enrolled", "shown", "groups")):
                days[k] = v
            else:
                bad += 1
        if bad:
            log.warning("recall: %d bad record(s) in %s left out", bad, self.path)
        self.state.update(items=items, shown=shown, days=days)

    def save(self) -> None:
        if not self.path:
            return
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)

    # --- helpers ---

    @property
    def ladder(self) -> list[int]:
        return [max(1, int(x)) for x in self.s["ladder_days"]] or [1]

    def _set_due(self, rec: dict, today: date) -> None:
        rec["due"] = (today + timedelta(days=self.ladder[rec["step"]])).isoformat()

    def _review(self, rec: dict, today: date) -> None:
        """A review: one step up; a long real wait jumps to the first longer step."""
        last = _day(rec.get("last")) or today
        waited = (today - last).days
        step = rec["step"] + 1
        while step < len(self.ladder) and self.ladder[step] <= waited:
            step += 1
        rec["reviews"] = rec.get("reviews", 0) + 1
        rec["skips"] = 0
        rec["last"] = today.isoformat()
        if step >= len(self.ladder):
            rec["state"] = "done"
            rec.pop("due", None)
            return
        rec["step"] = step
        self._set_due(rec, today)

    # --- inputs ---

    def sync(self, items: list[Item], today: date) -> None:
        """Settle yesterday's reminders, count his own re-reads, enrol new notes."""
        with self._lock:
            self._settle(today)
            recs = self.state["items"]
            for it in items:
                rec = recs.get(it.id)
                if rec and rec["state"] == "active" and it.last_read:
                    last = _day(rec.get("last"))
                    if last and it.last_read > last and it.last_read <= today:
                        self._review(rec, it.last_read)
                        rec["free"] = rec.get("free", 0) + 1
            added = self.state["days"].setdefault(today.isoformat(), {}).get("enrolled", 0)
            room = max(0, int(self.s["new_per_day"]) - added)
            if room:
                oldest = today - timedelta(days=int(self.s["lookback_days"]))
                fresh = [it for it in items
                         if it.id not in recs and it.first_read and oldest <= it.first_read < today
                         and worth(it) >= float(self.s["min_score"])]
                fresh.sort(key=lambda it: (-worth(it), -(it.first_read.toordinal())))
                for it in fresh[:room]:
                    rec = {"state": "active", "step": 0, "skips": 0, "reviews": 0,
                           "last": it.first_read.isoformat(), "since": today.isoformat()}
                    rec["due"] = (it.first_read + timedelta(days=self.ladder[0])).isoformat()
                    recs[it.id] = rec
                self.state["days"][today.isoformat()]["enrolled"] = added + len(fresh[:room])

    def opened(self, item_id: str, today: date) -> bool:
        """He opened the note (from a reminder or anywhere else): a review."""
        with self._lock:
            rec = self.state["items"].get(item_id)
            if not rec or rec["state"] != "active":
                return False
            shown = self.state["shown"].get(item_id)
            if shown is not None:
                shown["opened"] = True
            if rec.get("last") == today.isoformat():
                return True         # one review a day at most
            self._review(rec, today)
            return True

    def dismissed(self, item_id: str) -> None:
        """He said it isn't worth keeping: never again."""
        with self._lock:
            rec = self.state["items"].get(item_id)
            if rec:
                rec["state"] = "dropped"
                rec["x"] = True             # by his X: `--forget-dismissed` can bring it back
                rec.pop("due", None)
            self.state["shown"].pop(item_id, None)

    def _settle(self, today: date) -> None:
        """Reminders from an earlier day that were not opened are skips. A note that came
        with a sibling he opened is only "seen": same step again, not a skip."""
        shown = self.state["shown"]
        old = {iid: info for iid, info in shown.items() if _day(info.get("on")) != today}
        opened_groups = {info.get("group") for info in old.values() if info.get("opened")}
        for iid, info in old.items():
            shown.pop(iid)
            rec = self.state["items"].get(iid)
            if not rec or rec["state"] != "active" or info.get("opened"):
                continue
            if info.get("group") in opened_groups:
                self._set_due(rec, today)
                continue
            rec["skips"] = rec.get("skips", 0) + 1
            if rec["skips"] >= int(self.s["max_skips"]):
                rec["state"] = "dropped"
                rec.pop("due", None)
                continue
            rec["step"] = max(0, rec["step"] - int(self.s["skip_back"]))
            self._set_due(rec, today)

    # --- output ---

    def todays(self, items: list[Item], today: date) -> list[Group]:
        """Today's reminders (at most `per_day`), each a group of related notes. Marks them
        shown. A second call on the same day returns nothing new."""
        with self._lock:
            self.sync(items, today)
            key = today.isoformat()
            day = self.state["days"].setdefault(key, {})
            if day.get("shown"):
                return []
            by_id = {it.id: it for it in items}
            recs = self.state["items"]
            due, soon = [], []
            ahead = today + timedelta(days=int(self.s["pull_ahead_days"]))
            for iid, rec in recs.items():
                if rec["state"] != "active" or iid not in by_id or iid in self.state["shown"]:
                    continue
                d = _day(rec.get("due"))
                if d is None:
                    continue
                if d <= today:
                    due.append(iid)
                elif d <= ahead:
                    soon.append(iid)

            # "late": the most overdue (for its gap) first. "fresh" and "worth" were
            # tried in the simulation; neither was clearly better.
            def urgency(iid: str) -> tuple:
                rec = recs[iid]
                gap = self.ladder[rec["step"]]
                late = (today - _day(rec["due"])).days
                if self.s["order"] == "fresh":
                    return (late / gap, -worth(by_id[iid]), iid)
                if self.s["order"] == "worth":
                    return (-worth(by_id[iid]), late / gap, iid)
                return (-(late / gap), -worth(by_id[iid]), iid)

            due.sort(key=urgency)
            used: set[str] = set()
            groups: list[Group] = []
            per_group = max(1, int(self.s["per_group"]))
            overlap = float(self.s["group_overlap"])
            for iid in due:
                if len(groups) >= max(0, int(self.s["per_day"])):
                    break
                if iid in used:
                    continue
                lead = by_id[iid]
                used.add(iid)
                g = Group(lead)
                for other in [*due, *sorted(soon, key=lambda x: recs[x]["due"])]:
                    if len(g.items) >= per_group:
                        break
                    if other in used:
                        continue
                    if related(lead, by_id[other], overlap):
                        g.more.append(by_id[other])
                        used.add(other)
                groups.append(g)
            for n, g in enumerate(groups):
                gid = f"{key}#{n}"
                for it in g.items:
                    self.state["shown"][it.id] = {"on": key, "group": gid, "opened": False}
            day["shown"] = sum(len(g.items) for g in groups)
            day["groups"] = len(groups)
            return groups


# ---------------------------------------------------------------- the panel card

def _ago(d: date | None, today: date) -> str:
    if not d:
        return ""
    n = (today - d).days
    return "read today" if n <= 0 else ("read yesterday" if n == 1 else f"read {n} days ago")


def card(groups: list[Group], today: date) -> dict | None:
    """One folded card: "Worth a second look", one line per reminder, Open on each note."""
    if not groups:
        return None
    points, hits = [], []
    for g in groups:
        lead = g.lead
        line = f"**{lead.title}**"
        if g.more:
            line += f" (with {len(g.more)} related)"
        points.append(line)
        for it in g.items:
            snippet = it.key_points[0] if it.key_points else (it.summary.split("\n")[0][:220])
            hits.append({"title": it.title, "path": it.path, "topic": it.topic,
                         "date": _ago(it.first_read, today), "snippet": snippet,
                         "recall_id": it.id})
    n = len(groups)
    head = "Worth a second look today" if n > 1 else "Worth a second look"
    return {"id": uuid.uuid4().hex[:10], "kind": "recall", "ts": time.time(),
            "headline": head, "text": head, "points": points, "hits": hits,
            "folded": True}


# ---------------------------------------------------------------- app wiring

_file_lock = threading.Lock()       # one load-change-save of data/recall.json at a time


def blocked(item: Item, priv) -> bool:
    """True when the block list refuses this note now: its address or title (sites, banking,
    sign-in pages and so on, also rules he added after it was saved), or a secret in what
    the card would show. Such a note never comes back."""
    try:
        if not priv.check("", item.title, item.url or None).allowed:
            return True
        shown = "\n".join([item.title, *item.key_points[:1], item.summary.split("\n")[0]])
        return not priv.check_text(shown).allowed
    except Exception:
        log.exception("recall: block list check failed; the note is left out")
        return True


def _privacy(app):
    """The app's block list; the built-in one when the app has none loaded yet."""
    from .privacy import Privacy
    priv = getattr(app, "privacy", None)
    return priv if isinstance(priv, Privacy) else Privacy()


def _vault_items(vault, priv=None, since: date | None = None, ids=()) -> list[Item]:
    """The notes recall needs: read on or after `since` (new ones can join) plus those it
    already follows (`ids`). Looked up in the vault's index, not the whole vault."""
    if since is not None and hasattr(vault, "read_since"):
        notes = vault.read_since(since.isoformat(), ids=ids, kinds=KINDS)
    else:
        notes = vault.recent(limit=100000)
    out = []
    for note in notes:
        it = from_note(note)
        if it is None:
            continue
        if priv is not None and blocked(it, priv):
            continue
        out.append(it)
    return out


def _paused(app) -> bool:
    return getattr(app, "paused", False) is True


def _presenting(app) -> bool:
    """Presenter mode, on by hand or by itself during a screen share."""
    return getattr(getattr(app, "presenter", None), "on", False) is True


def _held(app) -> bool:
    return _paused(app) or _presenting(app)


def offer_today(app, today: date | None = None, wait_s: float = 120.0,
                pause_poll_s: float = 1.0, clock=None) -> dict | None:
    """Today's reminders once, as one folded card (at most `per_day` reminder lines, each
    with up to `per_group` related notes). Only when switched on. While Second Brain is
    paused or presenting nothing is shown: the card waits. Never raises: a problem is
    logged and there is no card."""
    try:
        s = settings(app.cfg)
        if not s["enabled"]:
            return None
        waited = 0.0
        while getattr(app, "vault", None) is None and waited < wait_s:
            time.sleep(0.5)             # the vault opens on the boot thread
            waited += 0.5
        if getattr(app, "vault", None) is None:
            log.warning("recall: no vault after %.0f s; no reminders today", waited)
            return None
        while _held(app):
            time.sleep(pause_poll_s)    # paused or presenting: nothing new appears
        today = today or (clock or date.today)()
        from . import config
        path = Path(config.DATA) / FILE_NAME
        with _file_lock:
            r = Recall(path, app.cfg)
            follow = [iid for iid, rec in r.state["items"].items() if rec.get("state") == "active"]
        since = today - timedelta(days=int(s["lookback_days"]) + 1)
        items = _vault_items(app.vault, _privacy(app), since=since, ids=follow)
        with _file_lock:
            r = Recall(path, app.cfg)
            groups = r.todays(items, today)
            r.save()
        c = card(groups, today)
        if c is not None:
            app.bus.card.emit(c)
            log.info("recall: %d reminder(s), %d note(s)", len(groups),
                     sum(len(g.items) for g in groups))
        return c
    except Exception:
        log.exception("recall: today's reminders failed; no card")
        return None


def run(app, clock=None, sleep=None, check_s: float = 60.0, stop=None) -> None:
    """The recall thread: today's card at start, then once more each new PC-clock day while
    the app keeps running (checked every `check_s` seconds; the day's cap still holds).
    Never while paused or presenting: the new day's card waits. `stop` (a threading.Event)
    ends it."""
    clock = clock or date.today
    sleep = sleep or (stop.wait if stop is not None else time.sleep)
    last = clock()
    offer_today(app, clock=clock)
    while not (stop is not None and stop.is_set()):
        sleep(check_s)
        try:
            d = clock()
            if d == last or _held(app):
                continue
            last = d
        except Exception:
            log.exception("recall: the day check failed")
            continue
        offer_today(app, d, wait_s=0, clock=clock)


def note_opened(app, note_path: str, today: date | None = None) -> bool:
    """Called when he opens a note in the panel. Only when switched on. Finds the note by
    its path in the vault's index (one note read, not the whole vault)."""
    if not settings(app.cfg)["enabled"] or not note_path or getattr(app, "vault", None) is None:
        return False
    today = today or date.today()
    from . import config
    vault = app.vault
    if hasattr(vault, "find_by_path"):
        note = vault.find_by_path(note_path)
        found = [from_note(note)] if note is not None else []
    else:
        target = os.path.normcase(os.path.abspath(str(note_path)))
        found = [it for it in _vault_items(vault)
                 if it.path and os.path.normcase(os.path.abspath(it.path)) == target]
    for it in found:
        if it is None:
            continue
        with _file_lock:
            r = Recall(Path(config.DATA) / FILE_NAME, app.cfg)
            ok = r.opened(it.id, today)
            r.save()
        return ok
    return False


def card_removed(app, card: dict, how: str) -> list[str]:
    """He closed a REMEMBER card. With `[recall] dismiss_is_final = true` (the default since
    2026-12-04, Design note: "the card I dismissed stays gone") its X ("removed") drops its
    notes for good; with false nothing happens here and a closed, unopened card counts
    as a skip next day, like one he ignored. Clear never drops.
    Returns the dropped note ids."""
    try:
        s = settings(app.cfg)
        if not s["enabled"] or not s["dismiss_is_final"] or how != "removed" \
                or (card or {}).get("kind") != "recall":
            return []
        ids = [h.get("recall_id") for h in card.get("hits") or [] if h.get("recall_id")]
        if not ids:
            return []
        from . import config
        with _file_lock:
            r = Recall(Path(config.DATA) / FILE_NAME, app.cfg)
            for iid in ids:
                r.dismissed(iid)
            r.save()
        log.info("recall: %d note(s) dropped by his X", len(ids))
        return ids
    except Exception:
        log.exception("recall: couldn't drop a closed card's notes")
        return []


def card_restored(app, card: dict) -> list[str]:
    """Bring back right after an X: the notes it dropped go back into the schedule."""
    try:
        if (card or {}).get("kind") != "recall":
            return []
        ids = [h.get("recall_id") for h in card.get("hits") or [] if h.get("recall_id")]
        from . import config
        with _file_lock:
            r = Recall(Path(config.DATA) / FILE_NAME, app.cfg)
            back = _bring_back(r, ids)
            if back:
                r.save()
        return back
    except Exception:
        log.exception("recall: couldn't bring back a closed card's notes")
        return []


def _bring_back(r: "Recall", ids) -> list[str]:
    back = []
    today = date.today()
    for iid in ids:
        rec = r.state["items"].get(iid)
        if rec and rec.get("state") == "dropped" and rec.pop("x", False):
            rec["state"], rec["skips"] = "active", 0
            r._set_due(rec, today)
            back.append(iid)
    return back


def forget_dismissed(path) -> int:
    """Every REMEMBER note he closed with X comes back into the schedule (not the ones
    dropped after three skips). For `python -m secondbrain --forget-dismissed`."""
    path = Path(path)
    if not path.exists():
        return 0
    with _file_lock:
        r = Recall(path)
        back = _bring_back(r, [i for i, rec in r.state["items"].items() if rec.get("x")])
        if back:
            r.save()
    return len(back)
