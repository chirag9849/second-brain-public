"""The model check on the workbooks a finance student really builds (comps, WACC, DCF with a
sensitivity table, three statements, LBO, capital budgeting, bond, ratios). Every model in
`right_models` is right, so a "high" finding or a bogus total there is a false alarm (13 of
them showed 20 false cards before 2026-12-22). `ChecksStillWork` holds the mistakes next
door that must still be found. Workbooks are made up and built in memory."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secondbrain import modelcheck as M  # noqa: E402
from secondbrain.modelcalc import col_letter as L  # noqa: E402

Y = [2025, 2026, 2027, 2028, 2029]


def book(**sheets):
    """Rows of cells. ("=...", n) repeats a formula over n columns; {c} is this column,
    {p} the one before, {r} this row."""
    b = M.Book("made-up.xlsx")
    for name, rows in sheets.items():
        b.add_sheet(name)
        for r, row in enumerate(rows, 1):
            vals = []
            for v in row or []:
                vals += [v[0]] * v[1] if isinstance(v, tuple) else [v]
            for c, v in enumerate(vals, 1):
                if v is None:
                    continue
                if isinstance(v, str) and v.startswith("="):
                    f = v.replace("{c}", L(c)).replace("{p}", L(max(1, c - 1)))
                    b.set(name, r, c, f.replace("{r}", str(r)), None)
                else:
                    b.set(name, r, c, None, v)
    return b


def kinds(b):
    return {f"{f.check}/{f.kind}" for f in M.audit(b)}


def right_models():
    yield 'comps', book(Comps=[
        ['Company', 'EV', 'EBITDA', 'EV/EBITDA', 'P/E'],
        ['Alpha', 1200, 100, '=B2/C2', 22.0],
        ['Beta', 900, 80, '=B3/C3', 18.5],
        ['Gamma', 1500, 140, '=B4/C4', 25.1],
        ['Delta', 700, 75, '=B5/C5', 15.0],
        ['Epsilon', 1100, 95, '=B6/C6', 20.2],
        ['Mean', None, None, '=AVERAGE(D2:D6)', '=AVERAGE(E2:E6)'],
        ['Median', None, None, '=MEDIAN(D2:D6)', '=MEDIAN(E2:E6)'],
        ['High', None, None, '=MAX(D2:D6)', '=MAX(E2:E6)'],
        ['Low', None, None, '=MIN(D2:D6)', '=MIN(E2:E6)'],
        None,
        ['Target EBITDA', 120],
        ['Implied EV (median)', '=B12*D8'],])
    yield 'IS costs', book(PL=[
        ['Rs crore', 2025, 2026, 2027, 2028, 2029],
        ['Revenue', 1000, ('={p}2*(1+{c}12)', 4)],
        ['COGS', ('=-{c}2*60%', 5)],
        ['SG&A', ('=-{c}2*0.15', 5)],
        ['Total costs', ('=SUM({c}3:{c}4)', 5)],
        ['EBITDA', ('={c}2+{c}5', 5)],
        ['D&A', ('=-{c}2*$B$13', 5)],
        ['EBIT', ('={c}6+{c}7', 5)],
        ['Tax', ('=-{c}8*$B$14', 5)],
        ['Net income', ('={c}8+{c}9', 5)],
        None,
        ['Revenue growth', None, 0.1, 0.1, 0.09, 0.08],
        ['D&A % of sales', 0.05],
        ['Tax rate', 0.25],])
    yield 'dcf', book(DCF=[
        ['DCF of Alpha Ltd (Rs crore)'],
        None,
        ['Key assumptions'],
        ['Revenue growth', 0.12],
        ['EBITDA margin', 0.2],
        ['D&A % of revenue', 0.04],
        ['Capex % of revenue', 0.05],
        ['NWC % of revenue', 0.1],
        ['Tax rate', 0.25],
        ['WACC', 0.11],
        ['Terminal growth rate', 0.045],
        None,
        ['Year'] + Y,
        ['Revenue', 1000, ('={p}14*(1+$B$4)', 5)],
        ['EBITDA', ('={c}14*$B$5', 6)],
        ['D&A', ('={c}14*$B$6', 6)],
        ['EBIT', ('={c}15-{c}16', 6)],
        ['Less: taxes', ('={c}17*$B$9', 6)],
        ['NOPAT', ('={c}17-{c}18', 6)],
        ['Plus: D&A', ('={c}16', 6)],
        ['Less: capex', ('={c}14*$B$7', 6)],
        ['Net working capital', ('={c}14*$B$8', 6)],
        ['Less: change in NWC', None, ('={c}22-{p}22', 5)],
        ['Free cash flow', None, ('={c}19+{c}20-{c}21-{c}23', 5)],
        ['Period', None, 1, ('={p}25+1', 4)],
        ['Discount factor', None, ('=1/(1+$B$10)^{c}25', 5)],
        ['PV of FCF', None, ('={c}24*{c}26', 5)],
        ['Cumulative PV', None, ('=SUM($C27:{c}27)', 5)],
        None,
        ['Sum of PV', '=SUM(C27:G27)'],
        ['Terminal value', '=G24*(1+B11)/(B10-B11)'],
        ['PV of terminal value', '=B31*G26'],
        ['Enterprise value', '=B30+B32'],
        ['Less: net debt', 300],
        ['Equity value', '=B33-B34'],
        ['Shares outstanding (crore)', 10],
        ['Value per share', '=B35/B36'],
        ['Current price', 150],
        ['Upside', '=B37/B38-1'],
        None,
        ['Sensitivity: value per share'],
        ['WACC / g', 0.04, 0.045, 0.05],
        [0.1, ('=(SUM($C$24:$G$24)+$G$24*(1+{c}$42)/($A{r}-{c}$42)-$B$34)/$B$36', 3)],
        [0.11, ('=(SUM($C$24:$G$24)+$G$24*(1+{c}$42)/($A{r}-{c}$42)-$B$34)/$B$36', 3)],
        [0.12, ('=(SUM($C$24:$G$24)+$G$24*(1+{c}$42)/($A{r}-{c}$42)-$B$34)/$B$36', 3)],])
    yield 'three', book(Inputs=[
        ['Assumptions'],
        ['Revenue growth', 0.1],
        ['Gross margin', 0.4],
        ['SG&A % of sales', 0.18],
        ['Tax rate', 0.25],
        ['Interest rate', 0.08],
        ['DSO (days)', 45],
        ['DIO (days)', 60],
        ['DPO (days)', 40],
        ['Capex % of sales', 0.06],
        ['Depreciation % of opening PPE', 0.1],
        ['Dividend payout', 0.3],
        ['Debt repayment', 20],],
          Model=[
        ['Year'] + Y,
        ['Income statement'],
        ['Revenue', 1000, ('={p}3*(1+Inputs!$B$2)', 5)],
        ['COGS', 600, ('={c}3*(1-Inputs!$B$3)', 5)],
        ['Gross profit', ('={c}3-{c}4', 6)],
        ['SG&A', 180, ('={c}3*Inputs!$B$4', 5)],
        ['Depreciation', 40, ('={p}22*Inputs!$B$11', 5)],
        ['EBIT', ('={c}5-{c}6-{c}7', 6)],
        ['Interest expense', 24, ('={p}28*Inputs!$B$6', 5)],
        ['Profit before tax', ('={c}8-{c}9', 6)],
        ['Tax', ('={c}10*Inputs!$B$5', 6)],
        ['Net income', ('={c}10-{c}11', 6)],
        ['Dividends', ('={c}12*Inputs!$B$12', 6)],
        None,
        ['Balance sheet'],
        ['Cash', 100, ('={c}46', 5)],
        ['Receivables', 123, ('={c}3*Inputs!$B$7/365', 5)],
        ['Inventory', 99, ('={c}4*Inputs!$B$8/365', 5)],
        ['Total current assets', ('=SUM({c}16:{c}18)', 6)],
        None,
        ['Capex', 60, ('={c}3*Inputs!$B$10', 5)],
        ['Net PPE', 400, ('={p}22+{c}21-{c}7', 5)],
        ['Total assets', ('={c}19+{c}22', 6)],
        None,
        ['Payables', 66, ('={c}4*Inputs!$B$9/365', 5)],
        None,
        None,
        ['Long-term debt', 300, ('={p}28-Inputs!$B$13', 5)],
        ['Total liabilities', ('={c}25+{c}28', 6)],
        ['Share capital', 156, ('={p}30', 5)],
        ['Retained earnings', 200, ('={p}31+{c}12-{c}13', 5)],
        ['Total equity', ('={c}30+{c}31', 6)],
        ['Total liabilities and equity', ('={c}29+{c}32', 6)],
        ['Balance check', ('=ROUND({c}23-{c}33,2)', 6)],
        None,
        ['Cash flow statement'],
        ['Net income', None, ('={c}12', 5)],
        ['Add: depreciation', None, ('={c}7', 5)],
        ['Change in receivables', None, ('={p}17-{c}17', 5)],
        ['Change in inventory', None, ('={p}18-{c}18', 5)],
        ['Change in payables', None, ('={c}25-{p}25', 5)],
        ['Cash from operations', None, ('=SUM({c}37:{c}41)', 5)],
        ['Capex', None, ('=-{c}21', 5)],
        ['Debt repayment and dividends', None, ('={c}28-{p}28-{c}13', 5)],
        ['Opening cash', None, ('={p}16', 5)],
        ['Closing cash', None, ('={c}42+{c}43+{c}44+{c}45', 5)],])
    yield 'lbo', book(LBO=[
        ['Transaction assumptions'],
        ['LTM EBITDA', 200],
        ['Entry multiple (x)', 8],
        ['Purchase price', '=B2*B3'],
        ['Senior debt (x EBITDA)', 3.5],
        ['Mezzanine (x EBITDA)', 1.5],
        ['Transaction fees', 40],
        None,
        ['Sources', None, '% of total'],
        ['Senior debt', '=B2*B5', '=B10/$B$13'],
        ['Mezzanine', '=B2*B6', '=B11/$B$13'],
        ['Sponsor equity', '=B18-B10-B11', '=B12/$B$13'],
        ['Total sources', '=SUM(B10:B12)', '=SUM(C10:C12)'],
        None,
        ['Uses'],
        ['Purchase price', '=B4'],
        ['Fees', '=B7'],
        ['Total uses', '=B16+B17'],
        None,
        ['Interest rate - senior', 0.09],
        ['Interest rate - mezz', 0.13],
        ['Tax rate', 0.25],
        ['EBITDA growth', 0.08],
        ['Exit multiple (x)', 8],
        None,
        ['Year', 0, 1, 2, 3, 4, 5],
        ['EBITDA', '=B2', ('={p}27*(1+$B$23)', 5)],
        ['Senior opening', None, '=B10', ('={p}31', 4)],
        ['Interest', None, ('={c}28*$B$20+$B$11*$B$21', 5)],
        ['Cash available for debt repayment', None, ('=({c}27-{c}29)*(1-$B$22)', 5)],
        ['Senior closing', None, ('=MAX({c}28-{c}30,0)', 5)],
        None,
        ['Exit EV', '=G27*B24'],
        ['Less: net debt', '=G31+B11'],
        ['Exit equity', '=B33-B34'],
        ['MOIC', '=B35/B12'],
        ['IRR', '=B36^(1/5)-1'],])
    yield 'ratios', book(R=[
        ['Ratio analysis'] + Y,
        ['Revenue', 100, 110, 125, 140, 160, 180],
        ['EBITDA', 20, 23, 26, 30, 35, 40],
        ['Net income', 8, 9, 11, 13, 15, 18],
        ['Total debt', 50, 48, 45, 44, 40, 38],
        ['Total equity', 60, 66, 73, 82, 92, 104],
        ['EBITDA margin', ('={c}3/{c}2', 6)],
        ['Net margin', ('={c}4/{c}2', 6)],
        ['ROE', ('={c}4/{c}6', 6)],
        ['Debt / equity', ('={c}5/{c}6', 6)],
        ['Debt / EBITDA', ('={c}5/{c}3', 6)],
        ['Revenue growth', None, ('={c}2/{p}2-1', 5)],
        ['5-year CAGR', '=(G2/B2)^(1/5)-1'],
        ['5-year average ROE', '=AVERAGE(C9:G9)'],])
    yield 'npv formula cfs', book(N=[
        ['Year', 0, 1, 2, 3, 4, 5],
        ['Units', None, 100, ('={p}2*1.05', 4)],
        ['Price per unit', None, 50, ('={p}3', 4)],
        ['Revenue', None, ('={c}2*{c}3', 5)],
        ['Variable cost', None, ('={c}4*0.6', 5)],
        ['Net cash flow', -8000, ('={c}4-{c}5', 5)],
        ['Cumulative cash flow', ('=SUM($B6:{c}6)', 6)],
        ['NPV @ 10%', '=NPV(10%,C6:G6)+B6'],])
    yield 'cost block sumtop', book(PL=[
        ['Rs crore', 2025, 2026, 2027, 2028, 2029],
        ['Net sales', 1000, ('={p}2*(1+{c}12)', 4)],
        ['Raw material', 500, 540, 580, 620, 660],
        ['Employee cost', 100, 110, 120, 130, 140],
        ['Other expenses', 80, 85, 90, 95, 99],
        ['Total expenditure', ('=SUM({c}3:{c}5)', 5)],
        ['EBITDA', ('={c}2-{c}6', 5)],
        None,
        None,
        None,
        None,
        ['Sales growth', None, 0.1, 0.1, 0.09, 0.08],])
    yield 'bond', book(Bond=[
        ['Face value', 1000],
        ['Coupon rate', 0.08],
        ['Yield to maturity', 0.09],
        ['Maturity (years)', 5],
        None,
        ['Year', 'Cash flow', 'PV factor', 'PV', 'Weighted'],
        [1, '=$B$1*$B$2', '=1/(1+$B$3)^A7', '=B7*C7', '=A7*D7'],
        [2, '=$B$1*$B$2', '=1/(1+$B$3)^A8', '=B8*C8', '=A8*D8'],
        [3, '=$B$1*$B$2', '=1/(1+$B$3)^A9', '=B9*C9', '=A9*D9'],
        [4, '=$B$1*$B$2', '=1/(1+$B$3)^A10', '=B10*C10', '=A10*D10'],
        [5, '=$B$1*$B$2+$B$1', '=1/(1+$B$3)^A11', '=B11*C11', '=A11*D11'],
        ['Total', None, None, '=SUM(D7:D11)', '=SUM(E7:E11)'],
        ['Macaulay duration', '=E12/D12'],
        ['Modified duration', '=B13/(1+B3)'],])
    yield 'capbudget salvage', book(CB=[
        ['Assumptions'],
        ['Initial investment', 1000],
        ['Salvage value', 100],
        ['Tax rate', 0.3],
        ['Cost of capital', 0.1],
        ['Life (years)', 5],
        None,
        ['Year', 0, 1, 2, 3, 4, 5],
        ['Sales', None, 600, 650, 700, 720, 750],
        ['Operating costs', None, 300, 320, 340, 350, 360],
        ['Depreciation', None, ('=($B$2-$B$3)/$B$6', 5)],
        ['Profit before tax', None, ('={c}9-{c}10-{c}11', 5)],
        ['Tax', None, ('={c}12*$B$4', 5)],
        ['Profit after tax', None, ('={c}12-{c}13', 5)],
        ['Operating cash flow', None, ('={c}14+{c}11', 5)],
        ['Net cash flow', '=-B2', ('={c}15', 4), '=G15+B3'],
        ['NPV', '=NPV(B5,C16:G16)+B16'],
        ['IRR', '=IRR(B16:G16)'],
        ['Payback check', '=IF(B17>0,"Accept","Reject")'],])
    yield 'sotp', book(S=[
        ['Segment', 'EBITDA', 'Multiple', 'EV', '% of EV'],
        ['Telecom', 500, 8, '=B2*C2', '=D2/$D$6'],
        ['Retail', 300, 15, '=B3*C3', '=D3/$D$6'],
        ['Energy', 800, 5, '=B4*C4', '=D4/$D$6'],
        ['Digital', 100, 20, '=B5*C5', '=D5/$D$6'],
        ['Total', '=SUM(B2:B5)', '=D6/B6', '=SUM(D2:D5)', '=SUM(E2:E5)'],
        ['Less: net debt', None, None, 2500],
        ['Less: minority interest', None, None, 300],
        ['Equity value', None, None, '=D6-D7-D8'],
        ['Shares (crore)', None, None, 50],
        ['Value per share', None, None, '=D9/D10'],])
    yield 'capm reg', book(R=[
        ['Month', 'Stock', 'Index', 'Stock return', 'Index return'],
        [1, 100, 1000],
        [2, 104, 1020, '=B3/B2-1', '=C3/C2-1'],
        [3, 101, 1010, '=B4/B3-1', '=C4/C3-1'],
        [4, 108, 1045, '=B5/B4-1', '=C5/C4-1'],
        [5, 110, 1060, '=B6/B5-1', '=C6/C5-1'],
        [6, 107, 1040, '=B7/B6-1', '=C7/C6-1'],
        ['Beta', None, None, '=SLOPE(D3:D7,E3:E7)'],
        ['Average return', None, None, '=AVERAGE(D3:D7)', '=AVERAGE(E3:E7)'],
        ['Std dev', None, None, '=STDEV(D3:D7)', '=STDEV(E3:E7)'],
        ['Annualised', None, None, '=D10*SQRT(12)', '=E10*SQRT(12)'],])
    yield 'TV in last CF', book(D=[
        ['Year', 2025, 2026, 2027, 2028, 2029],
        ['FCF', 100, 110, 121, 133, 146],
        ['Terminal value', None, None, None, None, '=F2*1.04/(0.11-0.04)'],
        ['Total cash flow', ('={c}2', 4), '=F2+F3'],
        ['Discount factor', ('=1/(1.11)^({c}1-2024)', 5)],
        ['PV', ('={c}4*{c}5', 5)],
        ['EV', '=SUM(B6:F6)'],])


class RightModels(unittest.TestCase):
    def test_a_right_model_raises_no_alarm(self):
        for name, b in right_models():
            with self.subTest(name):
                bad = [(f.check, f.kind, f.sheet, f.cells[:3]) for f in M.audit(b)
                       if f.severity == "high"]
                self.assertEqual(bad, [])


class ChecksStillWork(unittest.TestCase):
    def test_a_total_that_misses_its_first_or_last_line(self):
        top = book(PL=[["Rs", *Y], ["COGS", 5, 6, 7, 8, 9], ["Rent", 1, 1, 1, 1, 1],
                       ["Admin", 2, 2, 2, 2, 2], ["Total costs", ("=SUM({c}3:{c}4)", 5)]])
        self.assertIn("sum_range/mismatch", kinds(top))
        under_sales = book(PL=[["Rs", *Y], ["Net sales", 50, 55, 60, 65, 70],
                               ["COGS", 5, 6, 7, 8, 9], ["Rent", 1, 1, 1, 1, 1],
                               ["Admin", 2, 2, 2, 2, 2],
                               ["Total costs", ("=SUM({c}4:{c}5)", 5)]])
        self.assertIn("sum_range/mismatch", kinds(under_sales))
        last = book(C=[["Item", "Rs"], ["A", 5], ["B", 6], ["C", 7], ["Total", "=SUM(B2:B3)"]])
        self.assertIn("sum_range/short", kinds(last))

    def test_a_subtotal_added_with_its_own_line(self):
        b = book(D=[["Year", *Y], ["Salaries", 5, 5, 5, 5, 5], ["Rent", 1, 1, 1, 1, 1],
                    ["Total opex", ("={c}2+{c}3", 5)], ["Tax", 2, 2, 2, 2, 2],
                    ["Total cost", ("={c}4+{c}3+{c}5", 5)]])
        self.assertIn("sum_range/double", kinds(b))

    def test_the_last_period_with_a_wrong_reference(self):
        b = book(D=[["Year", *Y], ["Rev", 100, 110, 120, 130, 140], ["Tax rate", .25],
                    ["Tax", ("={c}2*$B$3", 4), "=E2*$B$3"]])
        self.assertIn("pattern_break/offset", kinds(b))

    def test_growth_above_a_rate_with_two_names(self):
        b = book(D=[["Discount rate / WACC", .05], ["Terminal growth rate", .06],
                    ["Value", "=100/(B1-B2)"]])
        self.assertIn("timing/tv_growth", kinds(b))


class NpvYearZero(unittest.TestCase):
    ROWS = [["Year", 0, 1, 2, 3, 4], ["Discount rate", .1],
            ["Net cash flow", -500, 120, 150, 180, 200]]

    def test_npv_over_year_0_is_found(self):
        self.assertIn("timing/npv_year_0", kinds(book(N=self.ROWS + [["NPV", "=NPV(B2,B3:F3)"]])))
        column = [["Rate", .1], ["Year", "Cash flow"]] + [[i, v] for i, v in
                                                          enumerate([-500, 120, 150, 180])]
        self.assertIn("timing/npv_year_0",
                      kinds(book(N=column + [["NPV", "=NPV(B1,B3:B6)"]])))

    def test_the_two_right_ways_are_left_alone(self):
        for f in ("=NPV(B2,C3:F3)+B3", "=NPV(B2,B3:F3)*(1+B2)"):
            self.assertEqual(kinds(book(N=self.ROWS + [["NPV", f]])), set(), f)


if __name__ == "__main__":
    unittest.main()
