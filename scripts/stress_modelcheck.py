"""Clean workbooks in layouts the generator does not make: the false-card test.

Each book is correct by design but built the way real models often are: costs typed as
negatives, quarters with full-year columns between them, rates typed as whole numbers and
divided by 100, mid-year discounting in every column, a first forecast year that starts
from history, a revolver circle behind a switch, and labels with mark-up characters.

    python scripts/stress_modelcheck.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from secondbrain import modelcheck  # noqa: E402
from secondbrain.modelcalc import col_letter as L  # noqa: E402


def _book(sheets):
    b = modelcheck.Book("stress")
    for name, rows in sheets.items():
        b.add_sheet(name)
        for r, row in enumerate(rows, start=1):
            for c, v in enumerate(row, start=1):
                if v is None or v == "":
                    continue
                if isinstance(v, str) and v.startswith("="):
                    b.set(name, r, c, v, None)
                else:
                    b.set(name, r, c, None, v)
    return b


def negative_costs():
    yrs = ["Year", 2024, 2025, 2026, 2027, 2028]
    rows = [["Income statement"], yrs,
            ["Revenue", 1000] + [f"={L(c-1)}3*1.0+{L(c-1)}3*Inputs!$B$2" for c in range(3, 7)],
            ["Cost of sales", -600] + [f"=-{L(c)}3*Inputs!$B$3" for c in range(3, 7)],
            ["Gross profit"] + [f"=SUM({L(c)}3:{L(c)}4)" for c in range(2, 7)],
            ["Operating expenses", -150] + [f"=-{L(c)}3*Inputs!$B$4" for c in range(3, 7)],
            ["Operating profit"] + [f"={L(c)}5+{L(c)}6" for c in range(2, 7)]]
    inputs = [["Assumptions"], ["Revenue growth", 0.07], ["Cost of sales % of revenue", 0.6],
              ["Opex % of revenue", 0.15]]
    return {"Inputs": inputs, "IS": rows}


def quarters_with_fy():
    head = ["Period"]
    for y in (2026, 2027):
        head += [f"Q1 {y}", f"Q2 {y}", f"Q3 {y}", f"Q4 {y}", f"FY {y}"]
    rows = [["Quarterly plan"], head]
    def line(label, quarter):
        row = [label]
        c = 2
        for _ in range(2):
            start = c
            for _q in range(4):
                row.append(quarter(c))
                c += 1
            row.append(f"=SUM({L(start)}{{r}}:{L(c-1)}{{r}})")
            c += 1
        return row
    rows.append(line("Units", lambda c: 1000 + 10 * c))
    rows.append(line("Revenue", lambda c: f"={L(c)}3*Inputs!$B$2"))
    rows.append(line("Costs", lambda c: f"={L(c)}4*Inputs!$B$3"))
    rows.append(line("Profit", lambda c: f"={L(c)}4-{L(c)}5"))
    for r, row in enumerate(rows, start=1):
        rows[r - 1] = [v.replace("{r}", str(r)) if isinstance(v, str) else v for v in row]
    return {"Inputs": [["Assumptions"], ["Price per unit", 40], ["Cost % of revenue", 0.55]],
            "Plan": rows}


def whole_number_rates():
    yrs = ["Year", 2025, 2026, 2027, 2028]
    rows = [["Forecast"], yrs,
            ["Revenue", 500] + [f"={L(c-1)}3*(1+Inputs!$B$2/100)" for c in range(3, 6)],
            ["Tax"] + [f"={L(c)}3*Inputs!$B$3/100" for c in range(2, 6)],
            ["Net income"] + [f"={L(c)}3-{L(c)}4" for c in range(2, 6)]]
    return {"Inputs": [["Assumptions"], ["Revenue growth (%)", 8], ["Tax rate (%)", 25]],
            "Model": rows}


def mid_year_dcf():
    yrs = ["Year", 2026, 2027, 2028, 2029, 2030]
    rows = [["DCF"], yrs,
            ["Discount period", 0.5, 1.5, 2.5, 3.5, 4.5],
            ["Free cash flow", 100, 110, 120, 130, 140],
            ["Discount factor"] + [f"=1/(1+Inputs!$B$2)^{L(c)}3" for c in range(2, 7)],
            ["PV of free cash flow"] + [f"={L(c)}4*{L(c)}5" for c in range(2, 7)],
            [],
            ["Sum of PV", "=SUM(B6:F6)"],
            ["Terminal value", "=F4*(1+Inputs!$B$3)/(Inputs!$B$2-Inputs!$B$3)"],
            ["PV of terminal value", "=B9*F5"],
            ["Enterprise value", "=B8+B10"]]
    return {"Inputs": [["Assumptions"], ["WACC", 0.1], ["Terminal growth rate", 0.025]],
            "DCF": rows}


def history_then_forecast():
    yrs = ["Year", 2022, 2023, 2024, 2025, 2026, 2027, 2028]
    rows = [["Model"], yrs,
            ["Revenue", 800, 860, 930] + [f"={L(c-1)}3*(1+{L(c)}4)" for c in range(5, 9)],
            ["Revenue growth", None, "=C3/B3-1", "=D3/C3-1", 0.07, 0.065, 0.06, 0.055],
            ["EBITDA", 160, 175, 190] + [f"={L(c)}3*{L(c)}6" for c in range(5, 9)],
            ["EBITDA margin", "=B5/B3", "=C5/C3", "=D5/D3", 0.2, 0.2, 0.21, 0.21],
            ["Capex", 40, 42, 45] + [f"={L(c)}3*0.05" for c in range(5, 9)]]
    return {"Model": rows}


def revolver_with_switch():
    yrs = ["Year", 2025, 2026, 2027, 2028]
    rows = [["Debt"], yrs,
            ["Cash flow before revolver", None, 20, -15, 30],
            ["Revolver opening", None, "=B6", "=C6", "=D6"],
            ["Revolver draw (repayment)", None] + [f"=MAX(-{L(c)}4,-{L(c)}3+{L(c)}7)" for c in range(3, 6)],
            ["Revolver closing", 50] + [f"={L(c)}4+{L(c)}5" for c in range(3, 6)],
            ["Revolver interest", None] + [f"=IF(Inputs!$B$3=1,AVERAGE({L(c)}4,{L(c)}6),{L(c)}4)*Inputs!$B$2" for c in range(3, 6)]]
    return {"Inputs": [["Assumptions"], ["Revolver rate", 0.06], ["Circularity switch", 1]],
            "Debt": rows}


def markup_labels():
    yrs = ["Year", 2025, 2026, 2027, 2028]
    rows = [["<b>Plan</b> **bold** __under__"], yrs,
            ["<script>x</script> Revenue", 100] + [f"={L(c-1)}3*(1+Inputs!$B$2)" for c in range(3, 6)],
            ["Costs **net**", 60] + [f"={L(c)}3*0.6" for c in range(3, 6)]]
    return {"Inputs": [["Assumptions"], ["Growth", 0.05]], "Plan": rows}


BOOKS = {"negative costs": negative_costs, "quarters with FY columns": quarters_with_fy,
         "rates typed as whole numbers, divided by 100": whole_number_rates,
         "mid-year discounting in every column": mid_year_dcf,
         "history then forecast on one sheet": history_then_forecast,
         "revolver circle behind a switch": revolver_with_switch,
         "labels with mark-up": markup_labels}


def run():
    out = {}
    for name, build in BOOKS.items():
        found = modelcheck.audit(_book(build()))
        out[name] = [(f.severity, f.check, f.kind, f.place, f.title) for f in found]
    return out


def main():
    total_cards = 0
    for name, found in run().items():
        cards = [f for f in found if f[0] in ("high", "medium")]
        total_cards += len(cards)
        print(f"{name}: {len(cards)} card-level, {len(found) - len(cards)} low")
        for f in found:
            print("   ", f)
    print(f"false cards per stress book: {total_cards / len(BOOKS):.2f}")


if __name__ == "__main__":
    main()
