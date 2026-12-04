"""Read the lab's shadow log after the week and print numbers only (no notes, no text).

    python scripts/lab_report.py [--data data] [--vault vault]

Reads data/lab_shadow.jsonl and, read-only, the vault's notes (their visit counts and
last-read dates). Prints how many times each idea would have shown something, how often
the matched note was opened later, and a verdict line for each. Second Brain may be
running or stopped."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secondbrain import config, labreport  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(config.DATA))
    ap.add_argument("--vault", default=str(config.VAULT))
    a = ap.parse_args()
    rows = labreport.read_rows(labreport.default_log(a.data))
    if not rows:
        print("No shadow log yet (data/lab_shadow.jsonl). Second Brain must run for a while "
              "with [lab] shadow = true.")
        return 0
    vault = labreport.ReadOnlyNotes(a.vault)    # plain files, read only: no index opened
    times = [float(r["t"]) for r in rows if "t" in r]
    base = labreport.baseline_share(vault.recent(), min(times), max(times))
    summary = labreport.summarize(rows, vault.get, base, float(config.load().lab.opened_hours))
    print("\n".join(labreport.lines(summary)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
