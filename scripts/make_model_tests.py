"""Make the test workbooks for the model check (secondbrain/modelcheck.py).

Five kinds of model, all with made-up names and numbers: a three-statement model, a DCF,
an LBO with a revolver (and a circularity switch), comparable companies, and a monthly
budget. Each kind is written twice clean (two different sets of numbers) and three times
with mistakes put in on purpose (about nine each). Where each mistake sits is written to
truth.json, so scripts/eval_modelcheck.py can score the check.

    python scripts/make_model_tests.py --out <folder> [--seed 7]

Writes only into --out (never data/ or vault/). The same seed gives the same files.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from secondbrain import modelcalc as mc  # noqa: E402
from secondbrain import modelcheck  # noqa: E402

L = mc.col_letter


class Grid:
    """A workbook being built: sheet -> {(row, col): value or "=formula"}."""

    def __init__(self, kind):
        self.kind = kind
        self.sheets: dict[str, dict] = {}
        self.rows: dict = {}
        self.nxt: dict = {}
        self.hidden_sheets: set = set()
        self.hidden_rows: dict = defaultdict(set)
        self.ts: dict = {}           # sheet -> (first forecast col, last col)
        self.inputs: dict = {}       # label -> (sheet, row, col) of a single input

    def sheet(self, name):
        self.sheets.setdefault(name, {})
        self.nxt.setdefault(name, 1)

    def line(self, s, label, cells=None, *, gap=0):
        self.nxt[s] += gap
        r = self.nxt[s]
        self.sheets[s][(r, 1)] = label
        for c, v in (cells or {}).items():
            self.sheets[s][(r, c)] = v
        self.rows[(s, label)] = r
        self.nxt[s] = r + 1
        return r

    def r(self, s, label):
        return self.rows[(s, label)]

    def get(self, s, r, c):
        return self.sheets[s].get((r, c))

    def put(self, s, r, c, v):
        self.sheets[s][(r, c)] = v

    def book(self):
        b = modelcheck.Book("grid")
        for s, cells in self.sheets.items():
            sh = b.add_sheet(s, hidden=s in self.hidden_sheets)
            sh.hidden_rows = set(self.hidden_rows.get(s, ()))
            for (r, c), v in cells.items():
                if isinstance(v, str) and v.startswith("="):
                    b.set(s, r, c, v, None)
                else:
                    b.set(s, r, c, None, v)
        return b

    def values(self):
        b = self.book()
        modelcheck.Model(b)
        return {(s, r, c): cell.value for s, sh in b.sheets.items()
                for (r, c), cell in sh.cells.items()}

    def save(self, path):
        import openpyxl
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        for s, cells in self.sheets.items():
            ws = wb.create_sheet(s)
            for (r, c), v in sorted(cells.items()):
                ws.cell(row=r, column=c, value=v)
            if s in self.hidden_sheets:
                ws.sheet_state = "hidden"
            for r in self.hidden_rows.get(s, ()):
                ws.row_dimensions[r].hidden = True
        wb.save(path)


def years(first_col, first_year, n):
    return {first_col + i: first_year + i for i in range(n)}


# --- the five models ------------------------------------------------------------------------

def three_statement(rng):
    g = Grid("three_statement")
    for s in ("Inputs", "IS", "BS", "CF"):
        g.sheet(s)
    B, C, G = 2, 3, 7
    fc = range(C, G + 1)
    g.line("Inputs", "Assumptions")
    g.line("Inputs", "Year", years(C, 2025, 5))
    def per_year(label, base, step=0.0, nd=3):
        return g.line("Inputs", label, {c: round(base + step * i + rng.uniform(-0.004, 0.004), nd)
                                        for i, c in enumerate(fc)})
    gr = per_year("Revenue growth", rng.uniform(0.06, 0.1), -0.006)
    gm = per_year("Gross margin", rng.uniform(0.36, 0.44), 0.003)
    sga = per_year("SG&A % of revenue", rng.uniform(0.12, 0.16))
    da = per_year("D&A % of revenue", rng.uniform(0.03, 0.05))
    cx = per_year("Capex % of revenue", rng.uniform(0.04, 0.06))
    rec = per_year("Receivables % of revenue", rng.uniform(0.08, 0.12))
    tax = per_year("Tax rate", 0.25)
    pay = per_year("Dividend payout", rng.uniform(0.2, 0.4))
    ir = per_year("Interest rate on debt", rng.uniform(0.06, 0.08))
    for (s, lab), r in list(g.rows.items()):
        if s == "Inputs" and lab not in ("Assumptions", "Year"):
            g.inputs[lab] = ("Inputs", r, None)
    rev0 = round(rng.uniform(800, 1500))
    cogs0 = round(rev0 * 0.6)
    sga0 = round(rev0 * 0.15)
    dep0 = round(rev0 * 0.04)
    debt0 = round(rng.uniform(250, 400))
    int0 = round(debt0 * 0.07, 2)
    pbt0 = rev0 - cogs0 - sga0 - dep0 - int0
    tax0 = round(pbt0 * 0.25, 2)
    # income statement
    s = "IS"
    g.line(s, "Income statement")
    g.line(s, "Year", years(B, 2024, 6))
    r_rev = g.line(s, "Revenue", {B: rev0, **{c: f"={L(c-1)}{{r}}*(1+Inputs!{L(c)}{gr})" for c in fc}})
    for c in fc:
        g.put(s, r_rev, c, g.get(s, r_rev, c).replace("{r}", str(r_rev)))
    r_cogs = g.line(s, "Cost of goods sold", {B: cogs0, **{c: f"={L(c)}{r_rev}*(1-Inputs!{L(c)}{gm})" for c in fc}})
    r_gp = g.line(s, "Gross profit", {c: f"={L(c)}{r_rev}-{L(c)}{r_cogs}" for c in range(B, G + 1)})
    g.line(s, "Gross margin %", {c: f"={L(c)}{r_gp}/{L(c)}{r_rev}" for c in range(B, G + 1)})
    r_sga = g.line(s, "SG&A", {B: sga0, **{c: f"={L(c)}{r_rev}*Inputs!{L(c)}{sga}" for c in fc}})
    r_ebitda = g.line(s, "EBITDA", {c: f"={L(c)}{r_gp}-{L(c)}{r_sga}" for c in range(B, G + 1)})
    r_dep = g.line(s, "Depreciation", {B: dep0, **{c: f"={L(c)}{r_rev}*Inputs!{L(c)}{da}" for c in fc}})
    r_ebit = g.line(s, "EBIT", {c: f"={L(c)}{r_ebitda}-{L(c)}{r_dep}" for c in range(B, G + 1)})
    r_int = g.line(s, "Interest expense", {B: int0})
    r_pbt = g.line(s, "Profit before tax", {c: f"={L(c)}{r_ebit}-{L(c)}{r_int}" for c in range(B, G + 1)})
    r_tax = g.line(s, "Income tax", {B: tax0, **{c: f"={L(c)}{r_pbt}*Inputs!{L(c)}{tax}" for c in fc}})
    r_ni = g.line(s, "Net income", {c: f"={L(c)}{r_pbt}-{L(c)}{r_tax}" for c in range(B, G + 1)})
    # balance sheet
    s = "BS"
    g.line(s, "Balance sheet")
    g.line(s, "Year", years(B, 2024, 6))
    r_cash = g.line(s, "Cash", {B: 100})
    r_rec = g.line(s, "Receivables", {B: round(rev0 * 0.1), **{c: f"=IS!{L(c)}{r_rev}*Inputs!{L(c)}{rec}" for c in fc}})
    r_ppe = g.line(s, "PP&E", {B: 500})
    r_ta = g.line(s, "Total assets", {c: f"=SUM({L(c)}{r_cash}:{L(c)}{r_ppe})" for c in range(B, G + 1)})
    r_debt = g.line(s, "Debt", {B: debt0, **{c: f"={L(c-1)}{{r}}" for c in fc}}, gap=1)
    for c in fc:
        g.put(s, r_debt, c, f"={L(c-1)}{r_debt}")
    r_sc = g.line(s, "Share capital", {B: 200, **{c: "" for c in fc}})
    for c in fc:
        g.put(s, r_sc, c, f"={L(c-1)}{r_sc}")
    re0 = 100 + round(rev0 * 0.1) + 500 - debt0 - 200
    r_re = g.line(s, "Retained earnings", {B: re0})
    r_tle = g.line(s, "Total liabilities and equity", {c: f"=SUM({L(c)}{r_debt}:{L(c)}{r_re})" for c in range(B, G + 1)})
    g.line(s, "Balance check", {c: f"={L(c)}{r_ta}-{L(c)}{r_tle}" for c in range(B, G + 1)}, gap=1)
    for c in fc:
        g.put("IS", r_int, c, f"=BS!{L(c-1)}{r_debt}*Inputs!{L(c)}{ir}")
    # cash flow
    s = "CF"
    g.line(s, "Cash flow statement")
    g.line(s, "Year", years(C, 2025, 5))
    f_ni = g.line(s, "Net income", {c: f"=IS!{L(c)}{r_ni}" for c in fc})
    g.line(s, "Depreciation", {c: f"=IS!{L(c)}{r_dep}" for c in fc})
    f_chg = g.line(s, "Change in receivables", {c: f"=BS!{L(c-1)}{r_rec}-BS!{L(c)}{r_rec}" for c in fc})
    f_cfo = g.line(s, "Cash flow from operations", {c: f"=SUM({L(c)}{f_ni}:{L(c)}{f_chg})" for c in fc})
    f_cx = g.line(s, "Capital expenditure", {c: f"=-IS!{L(c)}{r_rev}*Inputs!{L(c)}{cx}" for c in fc})
    f_div = g.line(s, "Dividends paid", {c: f"=-IS!{L(c)}{r_ni}*Inputs!{L(c)}{pay}" for c in fc})
    f_net = g.line(s, "Net change in cash", {c: f"={L(c)}{f_cfo}+{L(c)}{f_cx}+{L(c)}{f_div}" for c in fc})
    f_beg = g.line(s, "Beginning cash", {c: f"=BS!{L(c-1)}{r_cash}" for c in fc})
    f_end = g.line(s, "Ending cash", {c: f"={L(c)}{f_beg}+{L(c)}{f_net}" for c in fc})
    for c in fc:
        g.put("BS", r_cash, c, f"=CF!{L(c)}{f_end}")
        g.put("BS", r_ppe, c, f"={L(c-1)}{r_ppe}-CF!{L(c)}{f_cx}-IS!{L(c)}{r_dep}")
        g.put("BS", r_re, c, f"={L(c-1)}{r_re}+IS!{L(c)}{r_ni}+CF!{L(c)}{f_div}")
    g.ts = {"IS": (C, G), "BS": (C, G), "CF": (C, G)}
    return g


def dcf(rng):
    g = Grid("dcf")
    g.sheet("Inputs")
    g.sheet("DCF")
    C, G = 3, 7
    fc = range(C, G + 1)
    g.line("Inputs", "Assumptions")
    def one(label, v):
        r = g.line("Inputs", label, {2: v})
        g.inputs[label] = ("Inputs", r, 2)
        return r
    wacc = one("WACC", round(rng.uniform(0.085, 0.11), 3))
    tg = one("Terminal growth rate", round(rng.uniform(0.02, 0.03), 3))
    tax = one("Tax rate", 0.25)
    mar = one("EBITDA margin", round(rng.uniform(0.18, 0.26), 3))
    da = one("D&A % of revenue", round(rng.uniform(0.025, 0.04), 3))
    cx = one("Capex % of revenue", round(rng.uniform(0.035, 0.05), 3))
    nwc = one("NWC % of revenue", round(rng.uniform(0.08, 0.12), 3))
    base = one("Base revenue", round(rng.uniform(1500, 4000)))
    nd = one("Net debt", round(rng.uniform(300, 900)))
    sho = one("Shares outstanding", round(rng.uniform(80, 200)))
    g.line("Inputs", "Year", years(C, 2026, 5), gap=1)
    gr = g.line("Inputs", "Revenue growth", {c: round(rng.uniform(0.05, 0.09) - 0.005 * i, 3)
                                             for i, c in enumerate(fc)})
    g.inputs["Revenue growth"] = ("Inputs", gr, None)
    s = "DCF"
    g.line(s, "Discounted cash flow")
    g.line(s, "Year", {2: 2025, **years(C, 2026, 5)})
    p = g.line(s, "Discount period", {c: i + 1 for i, c in enumerate(fc)})
    rv = g.line(s, "Revenue", {2: f"=Inputs!$B${base}"})
    for c in fc:
        g.put(s, rv, c, f"={L(c-1)}{rv}*(1+Inputs!{L(c)}{gr})")
    e = g.line(s, "EBITDA", {c: f"={L(c)}{rv}*Inputs!$B${mar}" for c in fc})
    g.line(s, "EBITDA margin", {c: f"={L(c)}{e}/{L(c)}{rv}" for c in fc})
    d = g.line(s, "D&A", {c: f"={L(c)}{rv}*Inputs!$B${da}" for c in fc})
    eb = g.line(s, "EBIT", {c: f"={L(c)}{e}-{L(c)}{d}" for c in fc})
    t = g.line(s, "Taxes", {c: f"={L(c)}{eb}*Inputs!$B${tax}" for c in fc})
    n = g.line(s, "NOPAT", {c: f"={L(c)}{eb}-{L(c)}{t}" for c in fc})
    k = g.line(s, "Capex", {c: f"={L(c)}{rv}*Inputs!$B${cx}" for c in fc})
    w = g.line(s, "Change in NWC", {c: f"=({L(c)}{rv}-{L(c-1)}{rv})*Inputs!$B${nwc}" for c in fc})
    f = g.line(s, "Free cash flow", {c: f"={L(c)}{n}+{L(c)}{d}-{L(c)}{k}-{L(c)}{w}" for c in fc})
    df = g.line(s, "Discount factor", {c: f"=1/(1+Inputs!$B${wacc})^{L(c)}{p}" for c in fc})
    pv = g.line(s, "PV of free cash flow", {c: f"={L(c)}{f}*{L(c)}{df}" for c in fc})
    sp = g.line(s, "Sum of PV of free cash flow", {2: f"=SUM(C{pv}:G{pv})"}, gap=1)
    tv = g.line(s, "Terminal value", {2: f"=G{f}*(1+Inputs!$B${tg})/(Inputs!$B${wacc}-Inputs!$B${tg})"})
    ptv = g.line(s, "PV of terminal value", {2: f"=B{tv}*G{df}"})
    ev = g.line(s, "Enterprise value", {2: f"=B{sp}+B{ptv}"})
    eq = g.line(s, "Equity value", {2: f"=B{ev}-Inputs!$B${nd}"})
    g.line(s, "Value per share", {2: f"=B{eq}/Inputs!$B${sho}"})
    g.ts = {"DCF": (C, G)}
    return g


def lbo(rng):
    g = Grid("lbo")
    g.sheet("Inputs")
    g.sheet("LBO")
    C, G = 3, 7
    fc = range(C, G + 1)
    g.line("Inputs", "Assumptions")
    def one(label, v):
        r = g.line("Inputs", label, {2: v})
        g.inputs[label] = ("Inputs", r, 2)
        return r
    e0 = one("Entry EBITDA", round(rng.uniform(80, 160)))
    em = one("Entry multiple", round(rng.uniform(7, 9.5), 1))
    xm = one("Exit multiple", round(rng.uniform(7, 9.5), 1))
    eg = one("EBITDA growth", round(rng.uniform(0.04, 0.08), 3))
    cxp = one("Capex % of EBITDA", round(rng.uniform(0.15, 0.25), 3))
    tax = one("Tax rate", 0.25)
    tl0 = one("Term loan", None)
    g.put("Inputs", tl0, 2, f"=ROUND(B{e0}*4,0)")
    tlr = one("Term loan rate", round(rng.uniform(0.065, 0.085), 3))
    am = one("Term loan amortisation", round(rng.uniform(25, 45)))
    rv0 = one("Revolver opening balance", round(rng.uniform(30, 70)))
    rvr = one("Revolver rate", round(rng.uniform(0.05, 0.07), 3))
    cash0 = one("Opening cash", round(rng.uniform(10, 30)))
    circ = one("Circularity switch (1 = on)", 1)
    del g.inputs["Term loan"]
    s = "LBO"
    g.line(s, "Leveraged buyout")
    g.line(s, "Year", years(2, 2025, 6))
    eb = g.line(s, "EBITDA", {2: f"=Inputs!$B${e0}"})
    for c in fc:
        g.put(s, eb, c, f"={L(c-1)}{eb}*(1+Inputs!$B${eg})")
    cx = g.line(s, "Capex", {c: f"={L(c)}{eb}*Inputs!$B${cxp}" for c in fc})
    r = {}
    r["tli"] = g.line(s, "Term loan interest")
    r["rvi"] = g.line(s, "Revolver interest")
    r["pti"] = g.line(s, "Pre-tax income")
    r["tax"] = g.line(s, "Taxes")
    r["cf"] = g.line(s, "Cash flow available for debt repayment")
    r["rep"] = g.line(s, "Term loan repayment")
    r["rvd"] = g.line(s, "Revolver draw (repayment)")
    r["tl"] = g.line(s, "Term loan balance", {2: f"=Inputs!$B${tl0}"}, gap=1)
    r["rv"] = g.line(s, "Revolver balance", {2: f"=Inputs!$B${rv0}"})
    r["cash"] = g.line(s, "Cash", {2: f"=Inputs!$B${cash0}"})
    r["nd"] = g.line(s, "Net debt", {})
    r["lev"] = g.line(s, "Leverage (x)", {})
    for c in fc:
        x, p = L(c), L(c - 1)
        g.put(s, r["tli"], c, f"={p}{r['tl']}*Inputs!$B${tlr}")
        g.put(s, r["rvi"], c, f"=IF(Inputs!$B${circ}=1,AVERAGE({p}{r['rv']},{x}{r['rv']})*Inputs!$B${rvr},{p}{r['rv']}*Inputs!$B${rvr})")
        g.put(s, r["pti"], c, f"={x}{eb}-{x}{r['tli']}-{x}{r['rvi']}")
        g.put(s, r["tax"], c, f"=MAX(0,{x}{r['pti']}*Inputs!$B${tax})")
        g.put(s, r["cf"], c, f"={x}{eb}-{x}{cx}-{x}{r['tli']}-{x}{r['rvi']}-{x}{r['tax']}")
        g.put(s, r["rep"], c, f"=MIN({p}{r['tl']},Inputs!$B${am})")
        g.put(s, r["rvd"], c, f"=MAX(-{p}{r['rv']},{x}{r['rep']}-{x}{r['cf']})")
        g.put(s, r["tl"], c, f"={p}{r['tl']}-{x}{r['rep']}")
        g.put(s, r["rv"], c, f"={p}{r['rv']}+{x}{r['rvd']}")
        g.put(s, r["cash"], c, f"={p}{r['cash']}+{x}{r['cf']}-{x}{r['rep']}+{x}{r['rvd']}")
    for c in range(2, G + 1):
        x = L(c)
        g.put(s, r["nd"], c, f"={x}{r['tl']}+{x}{r['rv']}-{x}{r['cash']}")
        g.put(s, r["lev"], c, f"={x}{r['nd']}/{x}{eb}")
    xe = g.line(s, "Exit enterprise value", {2: f"=G{eb}*Inputs!$B${xm}"}, gap=1)
    xq = g.line(s, "Equity value at exit", {2: f"=B{xe}-G{r['nd']}"})
    sp = g.line(s, "Sponsor equity at entry", {2: f"=Inputs!$B${e0}*Inputs!$B${em}-Inputs!$B${tl0}-Inputs!$B${rv0}+Inputs!$B${cash0}"})
    mo = g.line(s, "MOIC", {2: f"=B{xq}/B{sp}"})
    g.line(s, "IRR", {2: f"=B{mo}^(1/5)-1"})
    g.ts = {"LBO": (C, G)}
    return g


NAMES = ["Arden", "Belmont", "Corvel", "Dunmore", "Elstree", "Fairholt", "Granby", "Halden",
         "Ivelle", "Jasper", "Kestrel", "Lomond"]


def comps(rng):
    g = Grid("comps")
    g.sheet("Inputs")
    g.sheet("Comps")
    g.line("Inputs", "Assumptions")
    def one(label, v):
        r = g.line("Inputs", label, {2: v})
        g.inputs[label] = ("Inputs", r, 2)
        return r
    te = one("Target EBITDA", round(rng.uniform(150, 400)))
    tn = one("Target net debt", round(rng.uniform(200, 600)))
    ts = one("Target shares outstanding", round(rng.uniform(80, 200)))
    s = "Comps"
    g.line(s, "Comparable companies")
    heads = ["Company", "Share price", "Shares outstanding", "Market cap", "Net debt",
             "Enterprise value", "Revenue", "EBITDA", "EV / Revenue", "EV / EBITDA"]
    g.line(s, "Company", {i + 2: h for i, h in enumerate(heads[1:])})
    names = rng.sample(NAMES, 8)
    first = g.nxt[s]
    for nm in names:
        rev = round(rng.uniform(900, 3000))
        r = g.line(s, f"{nm} Holdings", {2: round(rng.uniform(30, 120), 2),
                                          3: round(rng.uniform(100, 400), 1),
                                          5: round(rng.uniform(100, 900)),
                                          7: rev, 8: round(rev * rng.uniform(0.15, 0.3))})
        g.put(s, r, 4, f"=B{r}*C{r}")
        g.put(s, r, 6, f"=D{r}+E{r}")
        g.put(s, r, 9, f"=F{r}/G{r}")
        g.put(s, r, 10, f"=F{r}/H{r}")
    last = g.nxt[s] - 1
    for lab, fn in (("Mean", "AVERAGE"), ("Median", "MEDIAN"), ("High", "MAX"), ("Low", "MIN")):
        gap = 1 if lab == "Mean" else 0
        g.line(s, lab, {9: f"={fn}(I{first}:I{last})", 10: f"={fn}(J{first}:J{last})"}, gap=gap)
    med = g.r(s, "Median")
    iev = g.line(s, "Implied enterprise value", {2: f"=J{med}*Inputs!$B${te}"}, gap=1)
    ieq = g.line(s, "Implied equity value", {2: f"=B{iev}-Inputs!$B${tn}"})
    g.line(s, "Implied share price", {2: f"=B{ieq}/Inputs!$B${ts}"})
    g.ts = {}
    g.comps_rows = (first, last)
    return g


def budget(rng):
    g = Grid("budget")
    g.sheet("Inputs")
    g.sheet("Budget")
    g.line("Inputs", "Assumptions")
    def one(label, v):
        r = g.line("Inputs", label, {2: v})
        g.inputs[label] = ("Inputs", r, 2)
        return r
    pr = one("Price per unit", round(rng.uniform(20, 60), 2))
    mk = one("Marketing % of revenue", round(rng.uniform(0.05, 0.1), 3))
    s = "Budget"
    B, M, N = 2, 13, 14
    months = range(B, M + 1)
    g.line(s, "Monthly budget")
    g.line(s, "Month", {**{c: datetime(2026, c - 1, 1) for c in months}, N: "FY 2026"})
    u0 = rng.uniform(800, 2000)
    un = g.line(s, "Units sold", {c: round(u0 * (1 + 0.02 * i) * rng.uniform(0.97, 1.03))
                                  for i, c in enumerate(months)})
    rv = g.line(s, "Revenue", {c: f"={L(c)}{un}*Inputs!$B${pr}" for c in months})
    g.line(s, "Operating expenses", gap=1)
    sal0 = round(rng.uniform(20000, 40000), -2)
    sa = g.line(s, "Salaries", {c: sal0 if c < 8 else round(sal0 * 1.05, -1) for c in months})
    re_ = g.line(s, "Rent", {c: round(rng.uniform(6000, 9000), -2) for c in [B]})
    for c in months:
        g.put(s, re_, c, g.get(s, re_, B))
    mkt = g.line(s, "Marketing", {c: f"={L(c)}{rv}*Inputs!$B${mk}" for c in months})
    sw0 = round(rng.uniform(1000, 2500), -1)
    sw = g.line(s, "Software", {c: sw0 for c in months})
    te = g.line(s, "Total expenses", {c: f"=SUM({L(c)}{sa}:{L(c)}{sw})" for c in months})
    op = g.line(s, "Operating profit", {c: f"={L(c)}{rv}-{L(c)}{te}" for c in months}, gap=1)
    g.line(s, "Operating margin", {c: f"={L(c)}{op}/{L(c)}{rv}" for c in months})
    cu = g.line(s, "Cumulative profit", {B: f"=B{op}"})
    for c in range(B + 1, M + 1):
        g.put(s, cu, c, f"={L(c-1)}{cu}+{L(c)}{op}")
    for r in (un, rv, sa, re_, mkt, sw, te, op):
        g.put(s, r, N, f"=SUM(B{r}:M{r})")
    g.ts = {"Budget": (B, M)}
    return g


MODELS = {"three_statement": three_statement, "dcf": dcf, "lbo": lbo, "comps": comps,
          "budget": budget}


# --- mistakes ------------------------------------------------------------------------------

REF = re.compile(r"(?P<sheet>(?:'[^']+'|[A-Za-z_][\w.]*)!)?(?P<ac>\$?)(?P<col>[A-Z]{1,3})"
                 r"(?P<ar>\$?)(?P<row>\d+)(?![\w(])")


def refs(formula):
    """[(match, is part of a range)] for the cell references in a formula."""
    out = []
    for m in REF.finditer(formula):
        if m.start() > 0 and formula[m.start() - 1] in "\"'":
            continue
        rng_part = (m.end() < len(formula) and formula[m.end()] == ":") or \
            (m.start() > 0 and formula[m.start() - 1] == ":")
        out.append((m, rng_part))
    return out


def sub(formula, m, new):
    return formula[:m.start()] + new + formula[m.end():]


def a(s, r, c):
    return f"{s}!{L(c)}{r}"


class Injector:
    def __init__(self, g: Grid, rng):
        self.g = g
        self.rng = rng
        self.vals = g.values()
        self.touched: set = set()       # (sheet, row)
        self.mistakes = []

    # helpers
    def formula_cells(self, sheet=None, *, forecast=True):
        out = []
        for s, cells in self.g.sheets.items():
            if sheet and s != sheet:
                continue
            span = self.g.ts.get(s)
            for (r, c), v in cells.items():
                if not (isinstance(v, str) and v.startswith("=")):
                    continue
                if forecast and span and not (span[0] <= c <= span[1]):
                    continue
                if (s, r) in self.touched:
                    continue
                out.append((s, r, c))
        out.sort()
        return out

    def note(self, check, cells, what, rows=None):
        for s, r, c in cells:
            self.touched.add((s, r))
        for s, r in rows or ():
            self.touched.add((s, r))
        self.mistakes.append({"check": check, "cells": [a(*x) for x in cells], "what": what})
        return True

    def pick(self, items):
        return self.rng.choice(items) if items else None

    def label(self, s, r):
        v = self.g.get(s, r, 1)
        return v if isinstance(v, str) else ""

    # 1 typed number: an input reference replaced by its value
    def typed_number(self):
        cands = []
        for s, r, c in self.formula_cells():
            f = self.g.get(s, r, c)
            for m, part in refs(f):
                if part or not m.group("sheet") or "Inputs" not in m.group("sheet"):
                    continue
                key = ("Inputs", int(m.group("row")), mc.col_index(m.group("col")))
                v = self.g.sheets["Inputs"].get(key[1:])
                if isinstance(v, (int, float)) and v not in modelcheck.SAFE_NUMBERS:
                    cands.append((s, r, c, m, v))
        x = self.pick(cands)
        if not x:
            return False
        s, r, c, m, v = x
        self.g.put(s, r, c, sub(self.g.get(s, r, c), m, repr(v)))
        return self.note("typed_number", [(s, r, c)], "input reference replaced by its value")

    # 2 pattern breaks
    def _relative_ref_cells(self, same_sheet=True):
        cands = []
        for s, r, c in self.formula_cells():
            f = self.g.get(s, r, c)
            for m, part in refs(f):
                if part or m.group("ac") or (same_sheet and m.group("sheet")):
                    continue
                cands.append((s, r, c, m))
        return cands

    def offset(self):
        x = self.pick(self._relative_ref_cells(same_sheet=False))
        if not x:
            return False
        s, r, c, m = x
        col = mc.col_index(m.group("col"))
        if col <= 2:
            return False
        new = (m.group("sheet") or "") + L(col - 1) + m.group("ar") + m.group("row")
        self.g.put(s, r, c, sub(self.g.get(s, r, c), m, new))
        return self.note("pattern_break", [(s, r, c)], "a reference moved one column left")

    def absolute(self):
        x = self.pick(self._relative_ref_cells(same_sheet=False))
        if not x:
            return False
        s, r, c, m = x
        new = (m.group("sheet") or "") + "$" + m.group("col") + m.group("ar") + m.group("row")
        self.g.put(s, r, c, sub(self.g.get(s, r, c), m, new))
        return self.note("pattern_break", [(s, r, c)], "a $ added to one reference")

    # 4 pasted value
    def pasted(self):
        cands = [x for x in self.formula_cells() if isinstance(self.vals.get(x), float)
                 and self.g.ts.get(x[0]) and x[2] > self.g.ts[x[0]][0]
                 and self.vals.get(x) and abs(self.vals[x]) > 1]
        if self.g.kind == "comps":
            cands = [x for x in self.formula_cells(forecast=False)
                     if x[0] == "Comps" and x[2] in (4, 6, 9, 10)
                     and self.g.comps_rows[0] < x[1] <= self.g.comps_rows[1]]
        x = self.pick(cands)
        if not x:
            return False
        v = self.vals[x]
        self.g.put(*x, round(v, 0) if abs(v) > 50 else round(v, 2))
        return self.note("pasted_value", [x], "a formula pasted over with its value")

    # 3 sums
    def _sum_cells(self):
        out = []
        for s, cells in self.g.sheets.items():
            for (r, c), f in cells.items():
                if isinstance(f, str) and re.match(r"=(SUM|AVERAGE|MEDIAN|MAX|MIN)\(", f) \
                        and (s, r) not in self.touched:
                    m = re.match(r"=(\w+)\((\$?[A-Z]+)(\$?\d+):(\$?[A-Z]+)(\$?\d+)\)$", f)
                    if m:
                        out.append((s, r, c, m))
        return sorted(out, key=lambda t: t[:3])

    def short_sum(self):
        x = self.pick([t for t in self._sum_cells()
                       if t[3].group(2) == t[3].group(4) and int(t[3].group(5)) - int(t[3].group(3)) >= 2])
        if not x:
            return False
        s, r, c, m = x
        self.g.put(s, r, c, f"={m.group(1)}({m.group(2)}{m.group(3)}:{m.group(4)}{int(m.group(5)) - 1})")
        return self.note("sum_range", [(s, r, c)], "a total stops one line short")

    def double(self):
        x = self.pick([t for t in self._sum_cells() if t[3].group(1) == "SUM"
                       and t[3].group(2) == t[3].group(4)])
        if not x:
            return False
        s, r, c, m = x
        rr = self.rng.randint(int(m.group(3)), int(m.group(5)))
        self.g.put(s, r, c, self.g.get(s, r, c) + f"+{m.group(2)}{rr}")
        return self.note("sum_range", [(s, r, c)], "a line added twice into a total")

    def total_typed(self):
        x = self.pick([t for t in self._sum_cells() if t[3].group(1) == "SUM"
                       and t[3].group(2) == t[3].group(4)
                       and isinstance(self.vals.get(t[:3]), float)])
        if not x:
            return False
        s, r, c, _ = x
        self.g.put(s, r, c, round(self.vals[(s, r, c)] * self.rng.choice([1.04, 0.95, 1.1])))
        return self.note("sum_range", [(s, r, c)], "a total typed over, not adding up")

    # 5 circles
    def circle(self):
        """A cell made to read a cell that already depends on it (tax on net income)."""
        cands = []
        for s, r, c in self.formula_cells():
            f = self.g.get(s, r, c)
            me = f"{L(c)}{r}"
            for (r2, c2), f2 in self.g.sheets[s].items():
                if c2 != c or r2 <= r or (s, r2) in self.touched:
                    continue
                if isinstance(f2, str) and f2.startswith("=") and re.search(rf"(?<![A-Z$]){me}(?!\d)", f2):
                    for m, part in refs(f):
                        if not part and not m.group("sheet") and m.group("col") == L(c) \
                                and int(m.group("row")) < r:
                            cands.append((s, r, c, r2, m))
        x = self.pick(cands)
        if not x:
            return False
        s, r, c, r2, m = x
        self.g.put(s, r, c, sub(self.g.get(s, r, c), m, f"{L(c)}{r2}"))
        return self.note("circular", [(s, r, c), (s, r2, c)], "a circular reference",
                         rows=[(s, r2)])

    def no_switch(self):
        s = "LBO"
        if s not in self.g.sheets:
            return False
        r = self.g.r(s, "Revolver interest")
        cells = []
        for (rr, c), f in list(self.g.sheets[s].items()):
            if rr == r and c > 1 and isinstance(f, str):
                m = re.match(r"=IF\([^,]+,([^,]+,[^,]+\)\*[^,]+),", f)
                self.g.put(s, r, c, "=" + m.group(1))
                cells.append((s, r, c))
        return self.note("circular", cells, "revolver interest on the average balance, no switch")

    # 6 balance
    def re_no_div(self):
        if "BS" not in self.g.sheets:
            return False
        r = self.g.r("BS", "Retained earnings")
        c = self.rng.randint(3, 7)
        f = self.g.get("BS", r, c)
        self.g.put("BS", r, c, re.sub(r"\+CF!\w+$", "", f))
        cells = [("BS", r, c), ("BS", self.g.r("BS", "Total assets"), c),
                 ("BS", self.g.r("BS", "Balance check"), c)]
        return self.note("balance", cells, "retained earnings leave out dividends in one year",
                         rows=[("BS", self.g.r("BS", "Balance check")),
                               ("BS", self.g.r("BS", "Total assets"))])

    def cash_link(self):
        if "BS" not in self.g.sheets:
            return False
        r = self.g.r("BS", "Cash")
        c = self.rng.randint(4, 7)
        beg = self.g.r("CF", "Beginning cash")
        self.g.put("BS", r, c, f"=CF!{L(c)}{beg}")
        return self.note("balance", [("BS", r, c), ("CF", self.g.r("CF", "Ending cash"), c)],
                         "balance sheet cash linked to beginning cash")

    def plug(self):
        if "BS" not in self.g.sheets:
            return False
        r = self.g.r("BS", "PP&E")
        c = self.rng.randint(4, 7)
        f = self.g.get("BS", r, c)
        self.g.put("BS", r, c, f + "+25")
        return self.note("balance", [("BS", r, c), ("BS", self.g.r("BS", "Balance check"), c),
                                     ("BS", self.g.r("BS", "Total assets"), c)],
                         "a plug of 25 added to PP&E",
                         rows=[("BS", self.g.r("BS", "Balance check"))])

    # 7 signs and units
    def cost_sign(self):
        rows = {"three_statement": [("IS", "EBIT"), ("IS", "EBITDA"), ("IS", "Net income")],
                "dcf": [("DCF", "NOPAT"), ("DCF", "EBIT")],
                "lbo": [("LBO", "Cash flow available for debt repayment")],
                "budget": [("Budget", "Operating profit")]}.get(self.g.kind, [])
        rows = [x for x in rows if (x[0], self.g.r(*x)) not in self.touched]
        x = self.pick(rows)
        if not x:
            return False
        s, lab = x
        r = self.g.r(s, lab)
        span = self.g.ts[s]
        whole = self.g.kind in ("three_statement", "dcf") and self.rng.random() < 0.5
        cols = list(range(span[0], span[1] + 1)) if whole else [self.rng.randint(*span)]
        cells = []
        for c in cols:
            f = self.g.get(s, r, c)
            i = f.rfind("-")
            if i <= 1:
                continue
            self.g.put(s, r, c, f[:i] + "+" + f[i + 1:])
            cells.append((s, r, c))
        return self.note("sign_units", cells, "a cost added instead of taken off")

    def whole_pct(self):
        cands = []
        for lab, (s, r, c) in self.g.inputs.items():
            if (s, r) in self.touched or not re.search(r"growth|rate|margin|%|WACC", lab):
                continue
            cols = [c] if c else [cc for (rr, cc) in self.g.sheets[s] if rr == r and cc > 1]
            for cc in cols:
                v = self.g.get(s, r, cc)
                if isinstance(v, float) and 0 < v < 0.5:
                    cands.append((s, r, cc, v))
        x = self.pick(cands)
        if not x:
            return False
        s, r, c, v = x
        self.g.put(s, r, c, round(v * 100, 1))
        return self.note("sign_units", [(s, r, c)], "a rate typed as a whole number")

    def margin_flip(self):
        cands = [(s, r, c) for s, r, c in self.formula_cells()
                 if re.search(r"margin", self.label(s, r), re.I)]
        x = self.pick(cands)
        if not x:
            return False
        f = self.g.get(*x)
        m = re.match(r"=(\w+)/(\w+)$", f)
        if not m:
            return False
        self.g.put(*x, f"={m.group(2)}/{m.group(1)}")
        return self.note("sign_units", [x], "a margin divided the wrong way")

    def units(self):
        cands = []
        if self.g.kind == "budget":
            s = "Budget"
            for lab in ("Units sold", "Salaries", "Software", "Rent"):
                r = self.g.r(s, lab)
                if (s, r) not in self.touched:
                    cands += [(s, r, c) for c in range(2, 14)]
        if self.g.kind == "comps":
            f, l = self.g.comps_rows
            cands += [("Comps", r, c) for r in range(f, l + 1) for c in (3, 7, 8)
                      if ("Comps", r) not in self.touched]
        x = self.pick(cands)
        if not x:
            return False
        k = self.rng.choice([1000, 100000, 0.001])
        v = self.g.get(*x)
        self.g.put(*x, round(v * k, 3))
        return self.note("sign_units", [x], f"a number in other units (x{k})")

    def date_number(self):
        if self.g.kind != "dcf":
            return False
        s = "DCF"
        r = self.g.r(s, "Discount factor")
        if (s, r) in self.touched:
            return False
        c = self.rng.randint(3, 7)
        f = self.g.get(s, r, c)
        self.g.put(s, r, c, re.sub(r"\^\w+$", f"^{L(c)}$2", f))
        return self.note("sign_units", [(s, r, c)], "the year used as the discount period")

    # 8 references
    def blank_ref(self):
        x = self.pick(self._relative_ref_cells(same_sheet=True))
        if not x:
            return False
        s, r, c, m = x
        col = mc.col_index(m.group("col"))
        empty = [rr for rr in range(3, max(rr for rr, _ in self.g.sheets[s]) + 1)
                 if (rr, col) not in self.g.sheets[s] and (rr, 1) not in self.g.sheets[s]]
        if not empty:
            empty = [max(rr for rr, _ in self.g.sheets[s]) + 3]
        rr = self.rng.choice(empty)
        self.g.put(s, r, c, sub(self.g.get(s, r, c), m, f"{m.group('col')}{rr}"))
        return self.note("bad_reference", [(s, r, c)], "a reference to an empty cell")

    def text_ref(self):
        x = self.pick(self._relative_ref_cells(same_sheet=True))
        if not x:
            return False
        s, r, c, m = x
        f = self.g.get(s, r, c)
        if not re.search(r"[*/]", f):
            return False
        self.g.put(s, r, c, sub(f, m, f"A{m.group('row')}"))
        return self.note("bad_reference", [(s, r, c)], "arithmetic on a label")

    def external(self):
        cands = []
        for s, r, c in self.formula_cells(forecast=False):
            for m, part in refs(self.g.get(s, r, c)):
                if not part and m.group("sheet") and "Inputs" in m.group("sheet"):
                    cands.append((s, r, c, m))
        x = self.pick(cands)
        if not x:
            return False
        s, r, c, m = x
        new = "'[Assumptions_v2.xlsx]Inputs'!" + m.group(0).split("!")[1]
        self.g.put(s, r, c, sub(self.g.get(s, r, c), m, new))
        return self.note("bad_reference", [(s, r, c)], "a link to another workbook")

    def hidden_sheet(self):
        cands = [(lab, v) for lab, v in self.g.inputs.items() if v[2] and v[1] not in
                 {r for (s, r) in self.touched if s == "Inputs"}]
        x = self.pick(cands)
        if not x:
            return False
        lab, (s, r, c) = x
        users = [(s2, r2, c2) for s2, cells in self.g.sheets.items() for (r2, c2), f in cells.items()
                 if isinstance(f, str) and re.search(rf"Inputs!\$?B\$?{r}(?!\d)", f)]
        if not users:
            return False
        self.g.sheet("Old_calc")
        self.g.hidden_sheets.add("Old_calc")
        self.g.put("Old_calc", 2, 1, lab)
        self.g.put("Old_calc", 2, 2, self.g.get(s, r, c))
        u = self.rng.choice(users)
        self.g.put(*u, re.sub(rf"Inputs!\$?B\$?{r}(?!\d)", "Old_calc!$B$2", self.g.get(*u)))
        return self.note("bad_reference", [u], "an input read from a hidden sheet")

    def hidden_row(self):
        cands = [(lab, v) for lab, v in self.g.inputs.items()
                 if ("Inputs", v[1]) not in self.touched]
        x = self.pick(cands)
        if not x:
            return False
        lab, (s, r, c) = x
        users = sorted((s2, r2, c2) for s2, cells in self.g.sheets.items()
                       for (r2, c2), f in cells.items()
                       if isinstance(f, str) and re.search(rf"Inputs!\$?[A-Z]+\$?{r}(?!\d)", f))
        if not users:
            return False
        self.g.hidden_rows["Inputs"].add(r)
        self.touched.add(("Inputs", r))
        return self.note("bad_reference", users, f"the input row '{lab}' is hidden")

    def error(self):
        x = self.pick(self._relative_ref_cells(same_sheet=False))
        if not x:
            return False
        s, r, c, m = x
        self.g.put(s, r, c, sub(self.g.get(s, r, c), m, "#REF!"))
        return self.note("bad_reference", [(s, r, c)], "a #REF! left by a deleted row")

    def div0(self):
        cands = [(s, r, c) for s, r, c in self.formula_cells() if "/" not in self.g.get(s, r, c)]
        x = self.pick(cands)
        if not x:
            return False
        self.g.put(*x, self.g.get(*x) + "/0")
        return self.note("bad_reference", [x], "a division by zero")

    def volatile(self):
        x = self.pick(self._relative_ref_cells(same_sheet=False))
        if not x:
            return False
        s, r, c, m = x
        self.g.put(s, r, c, sub(self.g.get(s, r, c), m, f"OFFSET({m.group(0)},0,0)"))
        return self.note("bad_reference", [(s, r, c)], "OFFSET used for a direct reference")

    def nested_if(self):
        x = self.pick([t for t in self.formula_cells() if len(self.g.get(*t)) < 60])
        if not x:
            return False
        s, r, c = x
        body = self.g.get(s, r, c)[1:]
        self.g.put(s, r, c, f"=IF({body}<0,0,IF({body}<100,{body},IF({body}<1000,{body}*1,"
                            f"IF({body}<10000,{body},{body}))))")
        return self.note("bad_reference", [(s, r, c)], "IFs nested five deep")

    # 9 timing
    def off_period(self):
        cands = []
        for s, r, c in self.formula_cells():
            if c <= (self.g.ts.get(s, (3,))[0]):
                continue
            for m, part in refs(self.g.get(s, r, c)):
                if part or m.group("ac"):
                    continue
                lab = ""
                tr = int(m.group("row"))
                ts = (m.group("sheet") or s + "!").strip("'!").strip("'")
                lab = self.label(ts, tr) if ts in self.g.sheets else ""
                if re.search(r"growth|rate|margin|%|period|payout", lab, re.I) \
                        and mc.col_index(m.group("col")) == c:
                    cands.append((s, r, c, m))
        x = self.pick(cands)
        if not x:
            return False
        s, r, c, m = x
        new = (m.group("sheet") or "") + L(c - 1) + m.group("ar") + m.group("row")
        self.g.put(s, r, c, sub(self.g.get(s, r, c), m, new))
        return self.note("timing", [(s, r, c)], "a rate taken from the year before")

    def mid_year(self):
        if self.g.kind != "dcf":
            return False
        r = self.g.r("DCF", "Discount period")
        if self.rng.random() < 0.5:
            c = self.rng.randint(3, 7)
            self.g.put("DCF", r, c, self.g.get("DCF", r, c) - 0.5)
            cells = [("DCF", r, c)]
        else:
            cells = []
            for c in range(3, 6):
                self.g.put("DCF", r, c, self.g.get("DCF", r, c) - 0.5)
                cells.append(("DCF", r, c))
            cells = [("DCF", r, c) for c in range(3, 8)]
        return self.note("timing", cells, "mid-year periods in some columns only")

    def tv_growth(self):
        if self.g.kind != "dcf":
            return False
        s, r, c = self.g.inputs["Terminal growth rate"]
        if (s, r) in self.touched:
            return False
        w = self.g.get(*self.g.inputs["WACC"])
        self.g.put(s, r, c, round(w + self.rng.choice([0.0, 0.01]), 3))
        tv = self.g.r("DCF", "Terminal value")
        return self.note("timing", [(s, r, c), ("DCF", tv, 2)], "terminal growth at or above WACC")

    # 10 inputs
    def input_in_calc(self):
        cands = [(lab, v) for lab, v in self.g.inputs.items() if v[2]
                 and ("Inputs", v[1]) not in self.touched]
        x = self.pick(cands)
        if not x:
            return False
        lab, (s, r, c) = x
        users = [(s2, r2, c2) for s2, cells in self.g.sheets.items() if s2 != "Inputs"
                 for (r2, c2), f in cells.items()
                 if isinstance(f, str) and re.search(rf"Inputs!\$?B\$?{r}(?!\d)", f)]
        if not users:
            return False
        calc = users[0][0]
        nr = max(rr for rr, _ in self.g.sheets[calc]) + 2
        self.g.put(calc, nr, 1, lab)
        self.g.put(calc, nr, 2, self.g.get(s, r, c))
        for u in users:
            if u[0] == calc:
                self.g.put(*u, re.sub(rf"Inputs!\$?B\$?{r}(?!\d)", f"$B${nr}", self.g.get(*u)))
        self.touched.add(("Inputs", r))
        return self.note("inputs", [(calc, nr, 2), (s, r, c)], "an input typed in the calculations")

    def unused(self):
        s = "Inputs"
        lab = self.rng.choice(["Inflation rate", "Working capital days", "Minimum cash",
                               "FX rate assumption"])
        last = max(r for r, c in self.g.sheets[s] if c == 1 or c == 2)
        if any(self.g.get(s, rr, 1) == lab for rr in range(1, last + 1)):
            return False
        r = last + 1
        self.g.put(s, r, 1, lab)
        self.g.put(s, r, 2, round(self.rng.uniform(0.02, 0.05), 3) if "rate" in lab
                   else round(self.rng.uniform(20, 60)))
        return self.note("inputs", [(s, r, 2)], "an input never used")


OPS = {
    "three_statement": ["typed_number", "offset", "absolute", "pasted", "short_sum", "double",
                        "total_typed", "circle", "re_no_div", "cash_link", "plug", "cost_sign",
                        "whole_pct", "margin_flip", "blank_ref", "text_ref", "external",
                        "hidden_row", "error", "div0", "volatile", "nested_if", "off_period",
                        "unused"],
    "dcf": ["typed_number", "offset", "absolute", "pasted", "short_sum", "circle", "cost_sign",
            "whole_pct", "margin_flip", "date_number", "blank_ref", "text_ref", "external",
            "hidden_sheet", "hidden_row", "error", "div0", "volatile", "nested_if",
            "off_period", "mid_year", "tv_growth", "input_in_calc", "unused"],
    "lbo": ["typed_number", "offset", "absolute", "pasted", "circle", "no_switch", "cost_sign",
            "whole_pct", "blank_ref", "text_ref", "external", "hidden_sheet", "hidden_row",
            "error", "div0", "volatile", "nested_if", "input_in_calc", "unused"],
    "comps": ["pasted", "short_sum", "units", "units", "blank_ref", "text_ref", "external",
              "hidden_sheet", "error", "div0", "volatile", "nested_if", "input_in_calc",
              "unused", "offset", "absolute", "typed_number"],
    "budget": ["typed_number", "offset", "absolute", "pasted", "short_sum", "double",
               "total_typed", "circle", "cost_sign", "whole_pct", "margin_flip", "units",
               "units", "blank_ref", "text_ref", "external", "hidden_sheet", "hidden_row",
               "error", "div0", "volatile", "nested_if", "input_in_calc", "unused"],
}


CHECK_OF = {
    "typed_number": "typed_number", "offset": "pattern_break", "absolute": "pattern_break",
    "pasted": "pasted_value", "short_sum": "sum_range", "double": "sum_range",
    "total_typed": "sum_range", "circle": "circular", "no_switch": "circular",
    "re_no_div": "balance", "cash_link": "balance", "plug": "balance",
    "cost_sign": "sign_units", "whole_pct": "sign_units", "margin_flip": "sign_units",
    "units": "sign_units", "date_number": "sign_units", "blank_ref": "bad_reference",
    "text_ref": "bad_reference", "external": "bad_reference", "hidden_sheet": "bad_reference",
    "hidden_row": "bad_reference", "error": "bad_reference", "div0": "bad_reference",
    "volatile": "bad_reference", "nested_if": "bad_reference", "off_period": "timing",
    "mid_year": "timing", "tv_growth": "timing", "input_in_calc": "inputs", "unused": "inputs",
}


def plan_for(kind, i, rng, used):
    """The mistakes for book i of a kind: one kind of check at a time, in turn, so every
    check appears; within a check the mistake type used least so far for this kind."""
    by = defaultdict(list)
    for op in OPS[kind]:
        if op not in by[CHECK_OF[op]]:
            by[CHECK_OF[op]].append(op)
    cats = sorted(by)
    rng.shuffle(cats)
    plan = []
    for _ in range(4):
        for cat in cats:
            ops = sorted(by[cat], key=lambda o: (used[(kind, o)], rng.random()))
            plan.extend(ops)
    return plan


def make(out: Path, seed: int = 7, *, per_book: int = 9, injected: int = 4, clean: int = 2):
    out.mkdir(parents=True, exist_ok=True)
    truth = {"seed": seed, "books": {}}
    used = defaultdict(int)
    for kind, build in MODELS.items():
        for i in range(clean):
            rng = random.Random(f"{seed}-{kind}-clean-{i}")
            g = build(rng)
            name = f"{kind}_clean_{i + 1}.xlsx"
            g.save(out / name)
            truth["books"][name] = {"kind": kind, "clean": True, "mistakes": []}
        for i in range(injected):
            rng = random.Random(f"{seed}-{kind}-bad-{i}")
            g = build(rng)
            mistakes = inject_plan(g, rng, per_book, plan_for(kind, i, rng, used))
            for m in mistakes:
                used[(kind, m["op"])] += 1
            name = f"{kind}_mistakes_{i + 1}.xlsx"
            g.save(out / name)
            truth["books"][name] = {"kind": kind, "clean": False, "mistakes": mistakes}
    (out / "truth.json").write_text(json.dumps(truth, indent=1))
    return truth


def inject_plan(g, rng, n, plan):
    inj = Injector(g, rng)
    done = 0
    tried: set = set()
    cats_done: dict = defaultdict(int)
    for op in plan:
        if done >= n:
            break
        cat = CHECK_OF[op]
        if op in tried or cats_done[cat] > done // len(set(CHECK_OF[o] for o in plan)):
            continue
        tried.add(op)
        try:
            ok = getattr(inj, op)()
        except (KeyError, ValueError, AttributeError, IndexError, TypeError):
            ok = False
        if ok:
            inj.mistakes[-1]["op"] = op
            done += 1
            cats_done[cat] += 1
    return inj.mistakes


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--per-book", type=int, default=9)
    args = ap.parse_args()
    truth = make(Path(args.out), args.seed, per_book=args.per_book)
    n = sum(len(b["mistakes"]) for b in truth["books"].values())
    print(f"{len(truth['books'])} workbooks, {n} mistakes -> {args.out}")


if __name__ == "__main__":
    main()
