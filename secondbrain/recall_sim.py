"""A made-up 90-day reading history and a simple forgetting model, to measure recall.py.

Nothing here is his data. Every note, topic and name is invented from a seed.

The history. Second Brain runs on about 3 days in 4. On those days he saves about 3
notes. Each note has a hidden "interest" (0 to 1). What the vault can see follows it
loosely: more interesting notes are more often spoken notes, more often re-read the same
day, more often full articles with key points. A note is truly worth keeping when its
interest is 0.6 or more (about 40% of notes). Notes come in storylines: a few notes on
one topic share a made-up company name.

The forgetting model (a plain exponential curve, the usual first approximation):
  recall chance R = exp(-days since the last exposure / S), S = stability in days.
  First read: S = 1 + 2 x interest (1 to 3 days).
  Each later exposure (re-reading it himself, or opening a reminder) at recall chance R:
    R >= 0.3: S grows by 1 + 2.5 x (1 - R). A gap that let it fade a little gains most;
      an exposure the same day it was read gains almost nothing (the spacing effect).
    R < 0.3: it was mostly gone; re-reading is relearning, S = max(S, first S) x 1.3.
  "Remembered at day 90" = R >= 0.5 on day 90.

His behaviour.
  He re-reads a note on his own with a daily chance of 0.06 x interest x exp(-age / 7).
  A reminder he is shown is opened with chance 0.25 + 0.6 x interest. A note that only
  rides along in a group is opened with 0.6 of that.
"""
from __future__ import annotations

import math
import random
import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta

from . import recall

START = date(2026, 1, 1)
DAYS = 90
TOPICS = {
    "Valuation and corporate finance": ["discount", "terminal", "growth", "multiple", "cash", "margin"],
    "Markets and investing": ["yield", "bond", "rally", "index", "flows", "rates"],
    "AI and agents": ["agent", "model", "tool", "context", "benchmark", "inference"],
    "Companies and strategy": ["merger", "pricing", "capacity", "market", "share", "brand"],
    "Economy and policy": ["inflation", "deficit", "tariff", "budget", "repo", "currency"],
    "Startups and venture capital": ["round", "seed", "burn", "runway", "founder", "valuation"],
    "Consulting and case prep": ["framework", "sizing", "profit", "driver", "segment", "hypothesis"],
    "Technology and product": ["chip", "cloud", "launch", "users", "retention", "platform"],
}
GAIN = 2.5          # stability growth: 1 + GAIN x (1 - R)
RELEARN = 1.3       # mostly forgotten: S = max(S, first S) x RELEARN
NAMES = ["Arvex", "Belmora", "Corvant", "Delquist", "Eskara", "Fennow", "Galdera", "Hollin",
         "Istrova", "Jemwick", "Korrel", "Lumeta", "Marrowind", "Nexaro", "Ostrel", "Pellavi",
         "Quorra", "Restane", "Sulvani", "Tarrow", "Umbrin", "Velcor", "Wendal", "Xyra"]


@dataclass
class SimNote:
    item: recall.Item
    day: int
    interest: float
    s0: float
    stab: float
    last: int
    exposures: int = 0

    @property
    def worth_truth(self) -> bool:
        return self.interest >= 0.6

    def r(self, day: int) -> float:
        return math.exp(-(day - self.last) / self.stab)

    def expose(self, day: int) -> None:
        if day <= self.last:
            return
        rr = self.r(day)
        if rr >= 0.3:
            self.stab *= 1 + GAIN * (1 - rr)
        else:
            self.stab = max(self.stab, self.s0) * RELEARN
        self.last = day
        self.exposures += 1


@dataclass
class History:
    notes: list[SimNote]
    on_days: set[int]
    rereads: dict[int, list[int]] = field(default_factory=dict)   # day -> note indexes


def make_history(seed: int = 1) -> History:
    """90 days of made-up reading, with his own re-reads already drawn."""
    rng = random.Random(seed)
    on_days = {d for d in range(DAYS + 1) if rng.random() < 0.75}
    notes: list[SimNote] = []
    stories: list[tuple[str, str, int]] = []      # (topic, name, notes left)
    for d in range(DAYS):
        if d not in on_days:
            continue
        for _ in range(_poisson(rng, 3.0)):
            if stories and rng.random() < 0.45:
                k = rng.randrange(len(stories))
                topic, name, left = stories[k]
                stories[k] = (topic, name, left - 1)
                if left <= 1:
                    stories.pop(k)
            else:
                topic = rng.choice(list(TOPICS))
                name = rng.choice(NAMES) + " " + rng.choice(["Steel", "Labs", "Bank", "Foods", "Motors", "Health"])
                stories.append((topic, name, rng.randint(1, 4)))
            interest = rng.random()
            words = TOPICS[topic]
            fetched = rng.random() < 0.45 + 0.4 * interest
            kps = [f"{name} {rng.choice(words)} {rng.choice(words)} point {j}"
                   for j in range(rng.randint(2, 4))] if fetched else []
            noted = rng.random() < 0.03 + 0.15 * interest
            visits = 1 + sum(rng.random() < 0.35 * interest for _ in range(2))
            idx = len(notes)
            it = recall.Item(
                id=f"n{idx:04d}", title=f"{name}: {rng.choice(words)} and {rng.choice(words)}",
                kind="noted" if noted else "article", topic=topic, entities=[name],
                key_points=kps, summary="A summary." if fetched else "",
                words=rng.randint(600, 2500) if fetched else rng.randint(40, 400),
                visits=visits, source="fetched" if fetched else "screen",
                first_read=START + timedelta(days=d), last_read=START + timedelta(days=d),
                path=f"/vault/{idx}.md")
            s0 = 1.0 + 2.0 * interest
            notes.append(SimNote(item=it, day=d, interest=interest, s0=s0, stab=s0, last=d))
    rereads: dict[int, list[int]] = {}
    for i, n in enumerate(notes):
        for d in range(n.day + 1, DAYS + 1):
            age = d - n.day
            if rng.random() < 0.06 * n.interest * math.exp(-age / 7):
                rereads.setdefault(d, []).append(i)
    return History(notes=notes, on_days=on_days, rereads=rereads)


def _poisson(rng: random.Random, lam: float) -> int:
    l, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= l:
            return k
        k += 1


def _fresh(h: History) -> list[SimNote]:
    out = []
    for n in h.notes:
        it = recall.Item(**{**n.item.__dict__, "entities": list(n.item.entities),
                            "key_points": list(n.item.key_points)})
        out.append(SimNote(item=it, day=n.day, interest=n.interest, s0=n.s0, stab=n.s0,
                           last=n.day))
    return out


def run(h: History, arm: str = "scheduler", cfg: dict | None = None, seed: int = 7,
        budget: dict[int, int] | None = None) -> dict:
    """One 90-day run. arm: "none" (his own re-reads only), "scheduler" (recall.py with
    `cfg`), or "random" (the same number of notes a day as `budget`, picked at random
    from the notes the scheduler would accept: same exposure, no spacing)."""
    notes = _fresh(h)
    rng = random.Random(seed)       # his choices on reminders: the same stream per arm
    sched = recall.Recall(None, {"recall": {**(cfg or {}), "enabled": True}})
    s = sched.s
    per_day_groups: list[int] = []
    per_day_items: dict[int, int] = {}
    for d in range(DAYS + 1):
        today = START + timedelta(days=d)
        for i in h.rereads.get(d, []):
            n = notes[i]
            n.expose(d)
            if d in h.on_days:
                n.item.last_read = today
                n.item.visits += 1
        if d not in h.on_days or arm == "none":
            continue
        seen = [n.item for n in notes if n.day < d]
        if arm == "scheduler":
            groups = sched.todays(seen, today)
            per_day_groups.append(len(groups))
            per_day_items[d] = sum(len(g.items) for g in groups)
            by_id = {n.item.id: n for n in notes}
            for g in groups:
                for k, it in enumerate(g.items):
                    n = by_id[it.id]
                    p = 0.25 + 0.6 * n.interest
                    if k > 0:
                        p *= 0.6
                    if rng.random() < p:
                        n.expose(d)
                        sched.opened(it.id, today)
        elif arm == "random":
            k = (budget or {}).get(d, 0)
            pool = [n for n in notes if n.day < d
                    and recall.worth(n.item) >= float(s["min_score"])]
            picks = rng.sample(pool, min(k, len(pool)))
            per_day_groups.append(len(picks))
            per_day_items[d] = len(picks)
            for n in picks:
                if rng.random() < 0.25 + 0.6 * n.interest:
                    n.expose(d)
    worth = [n for n in notes if n.worth_truth]
    enrolled = set(sched.state["items"]) if arm == "scheduler" else set()
    out = {
        "notes": len(notes),
        "worth_notes": len(worth),
        "remembered_worth": sum(n.r(DAYS) >= 0.5 for n in worth),
        "remembered_all": sum(n.r(DAYS) >= 0.5 for n in notes),
        "expected_worth": sum(n.r(DAYS) for n in worth),
        "on_days": len(h.on_days),
        "reminders_per_on_day": statistics.mean(per_day_groups) if per_day_groups else 0.0,
        "notes_per_on_day": statistics.mean(per_day_items.values()) if per_day_items else 0.0,
        "max_reminders_day": max(per_day_groups) if per_day_groups else 0,
        "days_with_none": sum(1 for g in per_day_groups if g == 0),
        "budget": per_day_items,
    }
    if arm == "scheduler":
        truth = {n.item.id for n in worth}
        out["enrolled"] = len(enrolled)
        out["enrolled_worth"] = len(enrolled & truth)
        states = [r["state"] for r in sched.state["items"].values()]
        out["done"] = states.count("done")
        out["dropped"] = states.count("dropped")
        out["active"] = states.count("active")
        out["free_reviews"] = sum(r.get("free", 0) for r in sched.state["items"].values())
    return out


ARMS = {
    "scheduler": {},
    "two_new_a_day": {"new_per_day": 2},
    "no_groups": {"per_group": 1, "pull_ahead_days": 0},
    "no_cap": {"per_day": 99, "new_per_day": 99},
    "no_adjust": {"max_skips": 999, "skip_back": 0},
}


def compare(seeds=range(1, 21)) -> dict:
    """Every arm on each seed's history; returns per-arm lists of results."""
    res: dict[str, list[dict]] = {k: [] for k in ["none", *ARMS, "random_same_budget"]}
    for seed in seeds:
        h = make_history(seed)
        res["none"].append(run(h, "none", seed=seed))
        for name, cfg in ARMS.items():
            res[name].append(run(h, "scheduler", cfg, seed=seed))
        res["random_same_budget"].append(
            run(h, "random", {}, seed=seed, budget=res["scheduler"][-1]["budget"]))
    return res


def paired(res: dict, a: str, b: str, key: str = "remembered_worth") -> tuple[float, int, int]:
    """Mean of a - b over the same histories, and on how many histories a won / lost."""
    diffs = [x[key] - y[key] for x, y in zip(res[a], res[b])]
    return (statistics.mean(diffs), sum(d > 0 for d in diffs), sum(d < 0 for d in diffs))
