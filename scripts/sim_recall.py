"""Measure spaced recall on made-up 90-day histories (secondbrain/recall_sim.py).

    python scripts/sim_recall.py [--seeds 20]

Prints, per arm, the mean over the seeds (and the spread) of: notes truly worth keeping
still remembered at day 90, all notes remembered, reminders and notes shown per day the
app runs, the busiest day, and how many notes the free picker let in. No network, no
files written."""
from __future__ import annotations

import argparse
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secondbrain import recall_sim  # noqa: E402


def _m(rows, key):
    vals = [r[key] for r in rows if key in r]
    if not vals:
        return ""
    sd = statistics.pstdev(vals) if len(vals) > 1 else 0.0
    return f"{statistics.mean(vals):.1f} ({sd:.1f})"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=20)
    a = ap.parse_args()
    res = recall_sim.compare(range(1, a.seeds + 1))
    base = res["none"]
    print(f"{a.seeds} made-up histories. Notes: {_m(base, 'notes')}, truly worth keeping: "
          f"{_m(base, 'worth_notes')}, app-on days: {_m(base, 'on_days')}")
    cols = ["remembered_worth", "remembered_all", "expected_worth", "reminders_per_on_day",
            "notes_per_on_day", "max_reminders_day", "enrolled", "enrolled_worth",
            "done", "dropped", "free_reviews"]
    print("arm".ljust(20) + "".join(c[:16].rjust(18) for c in cols))
    for arm, rows in res.items():
        print(arm.ljust(20) + "".join(_m(rows, c).rjust(18) for c in cols))
    print()
    print("Paired, same histories (notes worth keeping remembered at day 90):")
    for a, b in [("scheduler", "none"), ("scheduler", "random_same_budget"),
                 ("scheduler", "no_groups"), ("scheduler", "no_adjust"),
                 ("scheduler", "two_new_a_day"), ("no_cap", "scheduler")]:
        mean, won, lost = recall_sim.paired(res, a, b)
        print(f"  {a} minus {b}: {mean:+.1f} notes (higher on {won}, lower on {lost} of "
              f"{len(res[a])})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
