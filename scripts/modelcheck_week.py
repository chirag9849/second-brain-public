"""What happened to the model check's cards this week, per workbook (free, reads the journal).

    python scripts/modelcheck_week.py [--days 7] [--journal data/journal.jsonl] [--find DIR]

The journal keeps numbers only for these cards: which check, how severe, a short code for
the workbook (a fingerprint of its file name), and what he did. This prints, for each
workbook: cards shown, how many he marked Useful, looked at (Show me, Show all, kept),
and how many he dismissed (Not now, Never for this app, or the X / Clear) without ever
marking them Useful. "Dismissed" is the false-card count to judge: the aim is about one
or fewer per workbook. `--find DIR` looks for .xlsx / .xlsm / .xls files under DIR and prints
their names next to the codes (only on this screen, never saved)."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

USEFUL = {"useful"}
LOOKED = {"show me", "list opened"}
DISMISS = {"not now", "never here", "removed", "cleared"}


def wb_code(name: str) -> str:
    """Same fingerprint as modelcheck.workbook_id, repeated so this script needs no Qt."""
    import re
    base = re.split(r"[\\/]", str(name or ""))[-1].strip().lower()
    return hashlib.blake2b(base.encode("utf-8", "replace"), digest_size=4).hexdigest()


def read_lines(path: Path, since: float) -> list[dict]:
    out = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                try:
                    e = json.loads(raw)
                    if isinstance(e, dict) and float(e["ts"]) >= since:
                        out.append(e)
                except (ValueError, KeyError, TypeError):
                    continue
    except OSError:
        return []
    return out


def summarize(lines: list[dict]) -> dict:
    """{workbook code: Counter} plus {"checks": {code: Counter}} from journal lines."""
    cards = {}                              # card id -> (wb, check)
    for e in lines:
        mc = e.get("model_check")
        if e.get("type") == "card" and isinstance(mc, dict) and e.get("id"):
            cards[e["id"]] = (str(mc.get("wb") or "?"), str(mc.get("check") or "?"))
    react = defaultdict(set)                # card id -> set of reactions
    for e in lines:
        t = e.get("type")
        if t == "action" and e.get("id") in cards:
            react[e["id"]].add(str(e.get("verdict")))
        elif t == "removed":
            for cid in e.get("ids") or []:
                if cid in cards:
                    react[cid].add(str(e.get("how") or "removed"))
        elif t == "kept" and e.get("on") and e.get("id") in cards:
            react[e["id"]].add("kept")
    per = defaultdict(Counter)
    by_check = defaultdict(Counter)
    for cid, (wb, check) in cards.items():
        r = react.get(cid, set())
        per[wb]["shown"] += 1
        by_check[check]["shown"] += 1
        if r & USEFUL:
            per[wb]["useful"] += 1
            by_check[check]["useful"] += 1
        elif r & DISMISS:
            per[wb]["dismissed"] += 1
            by_check[check]["dismissed"] += 1
        if (r & LOOKED) or "kept" in r:
            per[wb]["looked"] += 1
        if not r:
            per[wb]["no reaction"] += 1
    return {"workbooks": dict(per), "checks": dict(by_check)}


def names_under(folder: Path) -> dict:
    found = {}
    for p in folder.rglob("*"):
        if p.suffix.lower() in (".xlsx", ".xlsm", ".xls"):
            found.setdefault(wb_code(p.name), p.name)
    return found


def render(result: dict, names: dict | None = None, days: int = 7) -> str:
    wbs = result["workbooks"]
    if not wbs:
        return f"No model check cards in the last {days} days."
    cols = ("shown", "useful", "looked", "dismissed", "no reaction")
    lines = [f"Model check, last {days} days: one row per workbook",
             "dismissed = Not now, Never for this app, X or Clear, and never marked Useful",
             "", f"{'workbook':<28}" + "".join(f"{c:>13}" for c in cols)]
    tot = Counter()
    for code, c in sorted(wbs.items(), key=lambda kv: -kv[1]["shown"]):
        label = (names or {}).get(code, code)
        lines.append(f"{label[:27]:<28}" + "".join(f"{c[k]:>13}" for k in cols))
        tot.update(c)
    lines.append(f"{'all':<28}" + "".join(f"{tot[k]:>13}" for k in cols))
    n = len(wbs)
    lines += ["", f"False cards (dismissed) per workbook: {tot['dismissed'] / n:.2f} "
                  f"over {n} workbook(s); the aim is about 1 or fewer."]
    lines += ["", "By check: " + ", ".join(
        f"{k} {v['shown']} shown / {v['dismissed']} dismissed"
        for k, v in sorted(result["checks"].items()))]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--journal", default=str(ROOT / "data" / "journal.jsonl"))
    ap.add_argument("--find", default="", help="a folder to look in for the workbooks' names")
    a = ap.parse_args(argv)
    lines = read_lines(Path(a.journal), time.time() - a.days * 86400)
    names = names_under(Path(a.find)) if a.find else None
    print(render(summarize(lines), names, a.days))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
