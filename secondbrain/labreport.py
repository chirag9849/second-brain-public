"""Reads the shadow log of the lab (lab.py) and says what the week showed. Numbers only.

`summarize(rows, get_note, baseline, ...)` is pure: the rows come from data/lab_shadow.jsonl,
`get_note(id)` is the vault's `get` (a fake in tests). "Opened later" for a case that would
have shown notes means, within `opened_hours` after it, either he opened one of them in the
panel (an "opened" row) or the note was read again (its visit count went up and its
last-read date is after the case). `baseline` is the share of ALL notes that were read in
the same week, so a matched note only counts as a good match when it was opened clearly
more often than a note picked at random."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

LOOK_RS = 0.037         # measured cost of one paid look (research, create-sb-lab report)
MIN_CASES = 10          # fewer would-show cases than this: too little to judge
GO_RATE, GO_LIFT = 0.25, 2.0
MAYBE_RATE = 0.10


def read_rows(path) -> list[dict]:
    rows = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and "idea" in r:
                    rows.append(r)
    except OSError:
        pass
    return rows


def _day(stamp) -> datetime | None:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(stamp or "").strip().replace("T", " ")[:19], fmt)
        except ValueError:
            continue
    return None


def _opened(case: dict, opens: list, get_note, hours: float) -> bool:
    t0, t1 = float(case["t"]), float(case["t"]) + hours * 3600.0
    ids = list(case.get("notes") or [])
    if any(o["note"] in ids and t0 <= float(o["t"]) <= t1 for o in opens):
        return True
    for nid, was in zip(ids, case.get("visits") or []):
        note = get_note(nid)
        if note is None:
            continue
        read = _day(getattr(note, "last_read", ""))
        if (int(getattr(note, "visits", 0) or 0) > int(was or 0) and read is not None
                and t0 <= read.timestamp() <= t1):
            return True
    return False


def verdict(would: int, opened: int, baseline: float) -> str:
    if would < MIN_CASES:
        return (f"Not enough to judge: it would have shown {would} times "
                f"(at least {MIN_CASES} needed). Run another week or drop it.")
    rate = opened / would
    pct = round(rate * 100)
    if rate >= GO_RATE and rate >= GO_LIFT * baseline:
        return f"Worth showing: the matched note was opened later in {pct}% of cases."
    if rate >= MAYBE_RATE:
        return (f"Maybe: the matched note was opened later in {pct}% of cases, "
                "not clearly above chance.")
    return f"Not worth showing: the matched note was opened later in only {pct}% of cases."


def summarize(rows: list[dict], get_note, baseline: float = 0.0,
              opened_hours: float = 24.0) -> dict:
    opens = [r for r in rows if r.get("idea") == "opened" and "note" in r]
    looks = sum(1 for r in rows if r.get("idea") == "look")
    out = {"cases": len(rows), "chat_looks": looks,
           "saved_rs": round(looks * LOOK_RS, 2), "baseline": round(baseline, 3)}
    times = [float(r["t"]) for r in rows if "t" in r]
    out["first"] = datetime.fromtimestamp(min(times)).strftime("%Y-%m-%d %H:%M") if times else ""
    out["last"] = datetime.fromtimestamp(max(times)).strftime("%Y-%m-%d %H:%M") if times else ""
    for idea in (1, 2):
        cases = [r for r in rows if r.get("idea") == idea]
        would = [r for r in cases if r.get("would")]
        opened = sum(1 for r in would if _opened(r, opens, get_note, opened_hours))
        out[f"idea{idea}"] = {"cases": len(cases), "would_show": len(would),
                              "opened_later": opened,
                              "verdict": verdict(len(would), opened, baseline)}
    return out


def lines(summary: dict) -> list[str]:
    one, two = summary["idea1"], summary["idea2"]
    return [
        f"Shadow log: {summary['cases']} lines, {summary['first']} to {summary['last']}.",
        f"Idea 1, your notes in chats: {one['cases']} chat moments, would have shown "
        f"{one['would_show']}, matched note opened later {one['opened_later']}.",
        f"  Paid looks at chat windows in the week: {summary['chat_looks']} "
        f"(about Rs {summary['saved_rs']} if none were paid).",
        f"  Verdict: {one['verdict']}",
        f"Idea 2, links from older notes: {two['cases']} reading moments, would have shown "
        f"{two['would_show']}, matched note opened later {two['opened_later']}.",
        f"  Verdict: {two['verdict']}",
        f"Chance level (share of all notes read again in the same week): "
        f"{round(summary['baseline'] * 100)}%.",
    ]


def baseline_share(notes, first_t: float, last_t: float) -> float:
    """The share of notes whose last-read date falls inside the shadow week."""
    notes = list(notes)
    if not notes or not first_t:
        return 0.0
    hit = 0
    for n in notes:
        d = _day(getattr(n, "last_read", ""))
        if d is not None and first_t - 86400 <= d.timestamp() <= last_t + 86400:
            hit += 1
    return hit / len(notes)


class ReadOnlyNotes:
    """The vault's notes read as plain files, never through `store.Vault`: Vault opens (and
    may rebuild) `.index.db` and can touch files, a report must not. Only the front matter
    keys id, visits and last_read are read, from `vault/**/*.md`. Notes the file reader
    cannot parse are skipped."""

    def __init__(self, root):
        self.notes: dict = {}
        from types import SimpleNamespace
        from . import store
        for path in sorted(Path(root).rglob("*.md")):
            if any(part.startswith(".") for part in path.relative_to(root).parts):
                continue
            try:
                raw = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            split = store._split_front_matter(raw)
            if split is None:
                continue
            fm = {}
            for line in split[0]:
                m = store._KEY_RE.match(line)
                if m and m.group(1) in ("id", "visits", "last_read"):
                    fm[m.group(1)] = store._decode_scalar(m.group(2).strip())
            nid = str(fm.get("id") or "").strip().lower()
            if not nid:
                continue
            try:
                visits = max(1, int(str(fm.get("visits") or 1)))
            except ValueError:
                visits = 1
            self.notes[nid] = SimpleNamespace(id=nid, visits=visits,
                                              last_read=str(fm.get("last_read") or ""))

    def get(self, nid):
        return self.notes.get(str(nid).lower())

    def recent(self, _n=0):
        return list(self.notes.values())


def default_log(data_dir) -> Path:
    return Path(data_dir) / "lab_shadow.jsonl"
