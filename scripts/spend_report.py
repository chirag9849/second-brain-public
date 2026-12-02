"""What today's Claude calls cost, by kind of call. Reads data/spend.jsonl only.

Run:  .venv\\Scripts\\python.exe scripts\\spend_report.py
"""
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secondbrain import config  # noqa: E402


def main() -> int:
    cfg = config.load()
    rate = float(cfg.spend.usd_to_inr)
    today = time.strftime("%Y-%m-%d")
    rows = defaultdict(list)
    path = config.DATA / "spend.jsonl"
    if not path.exists():
        print("No calls recorded yet.")
        return 0
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if str(r.get("t", "")).startswith(today):
                rows[r.get("purpose", "?")].append(r)
    total = 0.0
    print(f"{'kind':8} {'calls':>5} {'in':>6} {'out':>5} {'cached':>6} {'Rs each':>8} {'Rs total':>9}")
    for purpose, items in sorted(rows.items()):
        n = len(items)
        u = [i["units"] for i in items]
        usd = sum(i["usd"] for i in items)
        total += usd
        print(f"{purpose:8} {n:5d} {sum(x['in'] for x in u) // n:6d} "
              f"{sum(x['out'] for x in u) // n:5d} {sum(x['cache_read'] for x in u) // n:6d} "
              f"{usd * rate / n:8.3f} {usd * rate:9.2f}")
    looks = rows.get("look", [])
    if len(looks) >= 2:
        span = (looks[-1]["ts"] - looks[0]["ts"]) / 60
        if span > 0.5:
            per_min = (len(looks) - 1) / span
            each = sum(i["usd"] for i in looks) * rate / len(looks)
            print(f"\nLooks: {per_min:.1f} a minute over {span:.0f} minutes, Rs {each:.3f} each. "
                  f"At that pace looking costs about Rs {per_min * each * 60:.1f} an hour "
                  "(summaries and pointers come on top).")
    print(f"Today so far: Rs {total * rate:.2f} of Rs {config.daily_cap(cfg):g}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
