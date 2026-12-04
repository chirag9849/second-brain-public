"""Score the model check (secondbrain/modelcheck.py) on the made-up test workbooks.

    python scripts/eval_modelcheck.py --dir <folder>      (makes the workbooks if missing)

Reports:
- recall: a planted mistake counts as found when a finding points at one of its cells;
  overall, per check, and for the findings that can become cards (min severity medium);
- false cards: findings on the clean workbooks (every one is false by construction);
- speed: one audit of a workbook with 50,000 formula cells (load + check);
- cost: what the same review would cost as a paid look, from spend.py's prices.

Free: no model is called and nothing is sent. Writes only into --dir.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from secondbrain import modelcheck, spend  # noqa: E402
from secondbrain.modelcalc import addr  # noqa: E402

RUPEES_PER_USD = 88.0


def covered(findings, min_sev=0.0):
    out = set()
    for f in findings:
        if modelcheck.SEVERITY[f.severity] < min_sev:
            continue
        for r, c in f.cells:
            out.add(f"{f.sheet}!{addr(r, c)}")
        for s, r, c in f.extra:
            out.add(f"{s}!{addr(r, c)}")
    return out


def score(folder: Path, *, min_sev=2.0, verbose=False):
    truth = json.loads((folder / "truth.json").read_text())
    per_check = defaultdict(lambda: [0, 0, 0])      # found any, found as card, total
    clean_all, clean_cards, times = [], [], []
    misses, noise = [], []
    same_check = 0
    total = 0
    for name, info in truth["books"].items():
        t0 = time.perf_counter()
        book = modelcheck.load_xlsx(folder / name)
        found = modelcheck.audit(book)
        times.append((time.perf_counter() - t0) * 1000)
        if info["clean"]:
            clean_all.append(len(found))
            cards = [f for f in found if modelcheck.SEVERITY[f.severity] >= min_sev]
            clean_cards.append(len(cards))
            for f in found:
                noise.append((name, f.check, f.kind, f.place, f.severity))
            continue
        cov_all, cov_card = covered(found), covered(found, min_sev)
        for m in info["mistakes"]:
            total += 1
            cells = set(m["cells"])
            hit = bool(cells & cov_all)
            card = bool(cells & cov_card)
            pc = per_check[m["check"]]
            pc[0] += hit
            pc[1] += card
            pc[2] += 1
            if hit and any(f.check == m["check"] and cells & covered([f]) for f in found):
                same_check += 1
            if not hit:
                misses.append((name, m["op"], m["cells"][:3], m["what"]))
    found_any = sum(v[0] for v in per_check.values())
    found_card = sum(v[1] for v in per_check.values())
    return {
        "books": len(truth["books"]),
        "clean_books": len(clean_all),
        "mistakes": total,
        "recall_any": found_any / total if total else 0.0,
        "recall_cards": found_card / total if total else 0.0,
        "same_check": same_check / total if total else 0.0,
        "per_check": {k: {"found": v[0], "as_card": v[1], "total": v[2]}
                      for k, v in sorted(per_check.items())},
        "false_findings_per_clean": statistics.mean(clean_all) if clean_all else 0.0,
        "false_cards_per_clean": statistics.mean(clean_cards) if clean_cards else 0.0,
        "false_cards_max": max(clean_cards) if clean_cards else 0,
        "ms_median": statistics.median(times),
        "ms_max": max(times),
        "misses": misses,
        "noise": noise,
    }


def tradeoff(folder: Path):
    """Recall and false cards at each severity floor."""
    rows = []
    for name, sev in (("low", 1.0), ("medium", 2.0), ("high", 3.0)):
        r = score(folder, min_sev=sev)
        rows.append((name, r["recall_cards"], r["false_cards_per_clean"], r["false_cards_max"]))
    return rows


def big_book(path: Path, n_formulas=50_000):
    """A plain forecast sheet with n_formulas formula cells: 100 lines x 500 periods, plus
    an inputs sheet. Written with openpyxl (so Excel's saved results are absent and the
    calculator fills them in, the slow case)."""
    import openpyxl
    wb = openpyxl.Workbook()
    inp = wb.active
    inp.title = "Inputs"
    inp["A1"] = "Assumptions"
    lines = 100
    periods = n_formulas // lines
    for i in range(lines):
        inp.cell(row=i + 2, column=1, value=f"Driver {i + 1} growth")
        inp.cell(row=i + 2, column=2, value=0.01 + (i % 7) / 100)
    ws = wb.create_sheet("Forecast")
    ws.cell(row=1, column=1, value="Line")
    for p in range(periods + 1):
        ws.cell(row=1, column=p + 2, value=2000 + p if p < 100 else f"P{p}")
    for i in range(lines):
        r = i + 2
        ws.cell(row=r, column=1, value=f"Line {i + 1}")
        ws.cell(row=r, column=2, value=100 + i)
        for p in range(1, periods + 1):
            c = p + 2
            prev = openpyxl.utils.get_column_letter(c - 1)
            ws.cell(row=r, column=c, value=f"={prev}{r}*(1+Inputs!$B${r})")
    wb.save(path)
    return lines * periods


def speed(folder: Path):
    path = folder / "big_50k.xlsx"
    if not path.exists():
        big_book(path)
    t0 = time.perf_counter()
    book = modelcheck.load_xlsx(path)
    t1 = time.perf_counter()
    model_t = time.perf_counter()
    found = modelcheck.audit(book)
    t2 = time.perf_counter()
    # the same workbook with Excel's results present (the live case: Excel gives values)
    for sh in book.sheets.values():
        for cell in sh.cells.values():
            if cell.is_formula and cell.value is None:
                cell.value = 1.0
    t3 = time.perf_counter()
    modelcheck.audit(book)
    t4 = time.perf_counter()
    return {"formulas": book.formula_count(), "load_s": t1 - t0, "audit_s": t2 - model_t,
            "audit_with_values_s": t4 - t3, "findings": len(found)}


def paid_cost(folder: Path):
    """What one paid look would cost to review the same workbook: every formula and value
    as text (about 12 tokens a cell with its address), the review prompt (1,500 tokens)
    and an answer of 1,500 tokens."""
    truth = json.loads((folder / "truth.json").read_text())
    cells = []
    for name in truth["books"]:
        book = modelcheck.load_xlsx(folder / name)
        cells.append(sum(len(sh.cells) for sh in book.sheets.values()))
    typical = statistics.median(cells)
    out = {}
    for label, n in (("typical test model", typical), ("50,000-formula model", 52_000)):
        u = {"in": int(n * 12 + 1500), "out": 1500}
        out[label] = {m: spend.cost_usd(u, m) for m in
                      ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5")}
        out[label]["tokens_in"] = u["in"]
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dir", required=True)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--no-speed", action="store_true")
    ap.add_argument("--show", action="store_true", help="list misses and clean findings")
    args = ap.parse_args()
    folder = Path(args.dir)
    if not (folder / "truth.json").exists():
        import make_model_tests
        make_model_tests.make(folder, args.seed)
    r = score(folder)
    print(f"{r['books']} workbooks ({r['clean_books']} clean), {r['mistakes']} planted mistakes")
    print(f"recall, any finding:           {r['recall_any']:.1%}")
    print(f"recall, card-level findings:   {r['recall_cards']:.1%}  (severity medium or high)")
    print(f"found under the right check:   {r['same_check']:.1%}")
    print(f"false findings per clean book: {r['false_findings_per_clean']:.2f}")
    print(f"false cards per clean book:    {r['false_cards_per_clean']:.2f} "
          f"(worst book {r['false_cards_max']})")
    print(f"time per test workbook:        median {r['ms_median']:.0f} ms, max {r['ms_max']:.0f} ms")
    print("per check (found / as card / planted):")
    for k, v in r["per_check"].items():
        print(f"  {k:15s} {v['found']:3d} / {v['as_card']:3d} / {v['total']:3d}")
    print("trade-off (card floor: recall, false cards per clean book, worst clean book):")
    for name, rec, fc, mx in tradeoff(folder):
        print(f"  {name:7s} {rec:.1%}  {fc:.2f}  {mx}")
    if args.show:
        print("misses:")
        for m in r["misses"]:
            print("  ", m)
        print("findings on clean books:")
        for n in r["noise"]:
            print("  ", n)
    if not args.no_speed:
        sp = speed(folder)
        print(f"50,000-formula workbook: {sp['formulas']:,} formulas, load {sp['load_s']:.1f} s, "
              f"audit {sp['audit_s']:.1f} s with the calculator, "
              f"{sp['audit_with_values_s']:.1f} s with Excel's values")
    for label, c in paid_cost(folder).items():
        print(f"paid look, {label} (~{c['tokens_in']:,} tokens in): " + ", ".join(
            f"{m.split('-')[1]} ${v:.4f} (Rs {v * RUPEES_PER_USD:.2f})"
            for m, v in c.items() if m.startswith("claude")))


if __name__ == "__main__":
    main()
