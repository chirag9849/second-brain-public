"""The model tour (tour.py): picking the key cells, the lines, where a cell is on the
screen, and the runner's steps. Everything is fake: a made-up workbook, made-up Excel
panes and window sizes, a fake Claude. No Excel is opened, no picture is taken, no call
is made. Qt runs offscreen."""
import json
import logging
import os
import sys
import unittest
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import PySide6.QtWidgets  # noqa: F401
except ImportError as _qt_err:      # e.g. a missing system library (libEGL) on Linux
    raise unittest.SkipTest(f"Qt widgets can't be loaded here: {_qt_err}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication  # noqa: E402

from secondbrain import config, tour  # noqa: E402
from secondbrain.reader import _col_letter  # noqa: E402
from secondbrain.tour import (Plan, Stop, TourRunner, clean_line, fix_rect, inside,  # noqa: E402
                              locate, pick_stops, read_plan, refs_in, write_lines)

app = QApplication.instance() or QApplication([])

COL_W = 48.0        # points, Excel's default column
ROW_H = 15.0        # points, Excel's default row
WIN = (100, 50, 1700, 950)      # Excel's window in real pixels
GRID = (140, 200)               # where the grid's first visible cell starts on the screen


def setUpModule():
    logging.disable(logging.CRITICAL)


def tearDownModule():
    logging.disable(logging.NOTSET)


# --- a made-up DCF sheet ------------------------------------------------------------------

def dcf_cells():
    """(row, col) -> (formula or None, value), like read_plan builds from Excel."""
    c = {}

    def put(addr, value, formula=None):
        col = ord(addr[0]) - 64
        c[(int(addr[1:]), col)] = (formula, value)

    put("A1", "DCF model")
    put("A3", "Revenue growth"), put("B3", 0.08)
    put("A4", "EBITDA margin"), put("B4", 0.22)
    put("A5", "Tax rate"), put("B5", 0.25)
    put("A6", "WACC"), put("B6", 0.095)
    put("A7", "Terminal growth"), put("B7", 0.03)
    put("A9", "Year"), put("C9", 2025), put("D9", 2026), put("E9", 2027)
    put("A10", "Revenue"), put("C10", 100), put("D10", 108.0, "=C10*(1+$B$3)")
    put("E10", 116.64, "=D10*(1+$B$3)")
    put("A11", "Free cash flow"), put("C11", 16.5, "=C10*$B$4*(1-$B$5)")
    put("D11", 17.82, "=D10*$B$4*(1-$B$5)"), put("E11", 19.25, "=E10*$B$4*(1-$B$5)")
    put("A13", "Terminal value"), put("B13", 304.6, "=E11*(1+B7)/(B6-B7)")
    put("A14", "Enterprise value"), put("B14", 275.3, "=NPV(B6,C11:E11)+B13/(1+B6)^3")
    put("A15", "Net debt"), put("B15", 50)
    put("A16", "Equity value"), put("B16", 225.3, "=B14-B15")
    put("A17", "Shares outstanding"), put("B17", 10)
    put("A18", "Value per share"), put("B18", 22.53, "=B16/B17")
    put("A19", "Upside"), put("B19", -0.437, "=B18/40-1")
    return c


TEXT = {"B3": "8.0%", "B4": "22.0%", "B5": "25.0%", "B6": "9.5%", "B7": "3.0%",
        "C11": "16.5", "B13": "304.6", "B14": "275.3", "B15": "50", "B16": "225.3",
        "B18": "22.53", "B19": "-43.7%"}


# --- a fake Excel ---------------------------------------------------------------------------

class ComBusy(Exception):
    """What pywin32 raises while a cell is being edited (RPC_E_CALL_REJECTED)."""
    hresult = 0x80010001 - (1 << 32)


class Cell:
    def __init__(self, row, col, text):
        self.Left = (col - 1) * COL_W
        self.Top = (row - 1) * ROW_H
        self.Width = COL_W
        self.Height = ROW_H
        self.Text = text


class Used:
    def __init__(self, cells):
        rows = max(r for r, _ in cells)
        cols = max(c for _, c in cells)
        self.Address = f"$A$1:${_col_letter(cols)}${rows}"
        self.Formula = tuple(tuple((cells.get((r, c), (None, None))[0]
                                    or ("" if cells.get((r, c), (None, None))[1] is None
                                        else cells[(r, c)][1]))
                                   for c in range(1, cols + 1)) for r in range(1, rows + 1))
        self.Value = tuple(tuple(cells.get((r, c), (None, None))[1]
                                 for c in range(1, cols + 1)) for r in range(1, rows + 1))


class Sheet:
    def __init__(self, name, cells, text):
        self.Name = name
        self.cells = cells
        self.text = text
        self.UsedRange = Used(cells)

    def Range(self, addr):
        addr = addr.replace("$", "")
        col = ord(addr[0]) - 64
        row = int(addr[1:])
        return Cell(row, col, self.text.get(addr, ""))


class Box:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class Pane:
    """One pane of Excel's window. It shows rows and columns from its first ones (or from
    the window's scroll position) and turns points into screen pixels from its own
    place on the screen, the way Excel's PointsToScreenPixelsX/Y do."""

    def __init__(self, xl, *, rows=30, cols=12, row0=None, col0=None, at=GRID):
        self.xl, self.rows, self.cols, self.row0, self.col0, self.at = xl, rows, cols, row0, col0, at

    def first(self):
        win = self.xl.ActiveWindow
        return (self.row0 or win.ScrollRow, self.col0 or win.ScrollColumn)

    @property
    def VisibleRange(self):
        r0, c0 = self.first()
        return Box(Row=r0, Column=c0, Rows=Box(Count=self.rows), Columns=Box(Count=self.cols))

    def PointsToScreenPixelsX(self, pts):
        return self.at[0] + (pts - (self.first()[1] - 1) * COL_W) * self.xl.k()

    def PointsToScreenPixelsY(self, pts):
        return self.at[1] + (pts - (self.first()[0] - 1) * ROW_H) * self.xl.k()


class Panes:
    def __init__(self, panes):
        self.items = panes
        self.Count = len(panes)

    def __call__(self, i):
        return self.items[i - 1]


class Window:
    def __init__(self, zoom=100):
        self.Zoom = zoom
        self.ScrollRow = 1
        self.ScrollColumn = 1
        self.Panes = Panes([])


class Excel:
    """The parts of Excel.Application the tour reads. `dpi` is the scale Excel draws at
    (its own units), `honours_zoom` False is an Excel that leaves the zoom out of
    PointsToScreenPixels. `busy` raises "call rejected" that many times first."""

    def __init__(self, cells=None, text=None, *, zoom=100, dpi=96, honours_zoom=True,
                 path=r"C:\path\to\DCF.xlsx", sheet="DCF"):
        self.dpi, self.honours_zoom = dpi, honours_zoom
        self._wb = Box(FullName=path, Name=PureWindowsPath(path).name)
        self.ActiveSheet = Sheet(sheet, cells if cells is not None else dcf_cells(),
                                 text if text is not None else TEXT)
        self.ActiveWindow = Window(zoom)
        self.ActiveWindow.Panes = Panes([Pane(self)])
        self.Hwnd = 4242
        self.busy = 0
        self.no_workbook = False

    @property
    def ActiveWorkbook(self):
        if self.busy > 0:
            self.busy -= 1
            raise ComBusy("Call was rejected by callee.")
        return None if self.no_workbook else self._wb

    def k(self):
        zoom = self.ActiveWindow.Zoom if self.honours_zoom else 100
        return zoom / 100.0 * self.dpi / 72.0


def rects_for(logical=WIN, physical=WIN, dpi=96):
    return lambda hwnd: (logical, physical, dpi)


def plan_for(xl, stop=None):
    return Plan(workbook="DCF.xlsx", path=r"C:\path\to\DCF.xlsx", sheet="DCF",
                stops=[stop] if stop else [])


def stop_at(addr):
    col = ord(addr[0]) - 64
    return Stop("wacc", int(addr[1:]), col, "WACC")


# --- picking ---------------------------------------------------------------------------------

class PickTest(unittest.TestCase):
    def test_a_dcf_keeps_eight_in_tour_order(self):
        stops = pick_stops(dcf_cells(), 8)
        self.assertEqual([s.key for s in stops],
                         ["revenue_growth", "margin", "wacc", "terminal_growth", "fcf", "ev",
                          "equity_value", "price"])
        self.assertEqual([s.cell for s in stops],
                         ["B3", "B4", "B6", "B7", "C11", "B14", "B16", "B18"])

    def test_fewer_stops_keep_the_drivers(self):
        stops = pick_stops(dcf_cells(), 4)
        self.assertEqual([s.key for s in stops],
                         ["revenue_growth", "margin", "wacc", "terminal_growth"])

    def test_inputs_and_results_and_the_year_heading(self):
        by = {s.key: s for s in pick_stops(dcf_cells(), 8)}
        self.assertEqual(by["wacc"].role, "input")
        self.assertEqual(by["ev"].role, "result")
        self.assertEqual(by["fcf"].header, "2025")      # a row of years: the first one
        self.assertEqual(by["wacc"].header, "")

    def test_labels_that_look_alike(self):
        cells = {(1, 1): (None, "Terminal growth rate"), (1, 2): (None, 0.03),
                 (2, 1): (None, "Equity value per share"), (2, 2): ("=B9/B10", 21.0),
                 (3, 1): (None, "EV / EBITDA exit multiple"), (3, 2): (None, 9.0),
                 (4, 1): (None, "Sales growth %"), (4, 2): (None, 0.1)}
        keys = {s.cell: s.key for s in pick_stops(cells, 8)}
        self.assertEqual(keys, {"B1": "terminal_growth", "B2": "price",
                                "B3": "exit_multiple", "B4": "revenue_growth"})

    def test_an_input_prefers_the_typed_number_in_a_row(self):
        cells = {(1, 1): (None, "Revenue growth"), (1, 2): ("=C1", 0.1), (1, 3): (None, 0.1),
                 (1, 4): (None, 0.09)}
        self.assertEqual(pick_stops(cells, 8)[0].cell, "C1")

    def test_no_known_labels_falls_back_to_how_cells_are_used(self):
        cells = {(1, 1): (None, "Alpha"), (1, 2): (None, 5),
                 (2, 1): (None, "Beta"), (2, 2): (None, 7),
                 (3, 2): ("=B1*B2", 35), (4, 2): ("=B1+B2+B3", 47)}
        stops = pick_stops(cells, 8)
        self.assertEqual([(s.key, s.cell, s.label) for s in stops],
                         [("input", "B1", "Alpha"), ("input", "B2", "Beta"),
                          ("output", "B4", "B4")])

    def test_refs_in_leaves_out_other_sheets(self):
        got = refs_in("=SUM(B1:B3)*$C$4+Other!D5+'My sheet'!E6+LOG10(F7)")
        self.assertEqual(got, [(1, 2), (2, 2), (3, 2), (4, 3), (7, 6)])

    def test_refs_in_leaves_out_another_sheets_range_and_fixed_cells(self):
        # Found by this test: the end of another sheet's range, and a $-fixed cell on
        # another sheet, were counted as cells of this sheet.
        self.assertEqual(refs_in("=SUM(Inputs!B3:B5)"), [])
        self.assertEqual(refs_in("=Inputs!$B$3*2"), [])
        self.assertEqual(refs_in("='Inputs'!$B$3:$B$5"), [])
        self.assertEqual(refs_in("=$B$3:$B$4"), [(3, 2), (4, 2)])

    def test_a_link_to_another_sheet_is_a_typed_input(self):
        self.assertTrue(tour._is_constant("=Inputs!$B$3"))
        self.assertTrue(tour._is_constant("=0.095"))
        self.assertFalse(tour._is_constant("=B3*2"))


# --- the lines ---------------------------------------------------------------------------------

class FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kw):
        self.calls.append(kw)
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def lines_reply(lines, stop="end_turn"):
    return SimpleNamespace(usage={"input_tokens": 600, "output_tokens": 250},
                           model="claude-haiku-5-5", stop_reason=stop,
                           content=[SimpleNamespace(type="text",
                                                    text=json.dumps({"lines": lines}))])


class FakeLedger:
    def __init__(self, over=False):
        self.over = over
        self.records = []

    def over_cap(self):
        return self.over

    def record(self, usage, model, purpose, detail=None):
        self.records.append((model, purpose))
        return 0.0


class FakePrivacy:
    def __init__(self, path_ok=True, text_ok=True):
        self.path_ok, self.text_ok = path_ok, text_ok

    def check_path(self, path):
        return SimpleNamespace(allowed=self.path_ok, reason="blocked")

    def check_text(self, text):
        return SimpleNamespace(allowed=self.text_ok, reason="secret")


def a_plan():
    p = Plan(workbook="DCF.xlsx", path=r"C:\path\to\DCF.xlsx", sheet="DCF")
    p.stops = [Stop("wacc", 6, 2, "WACC", "", 0.095, "", "9.5%"),
               Stop("fcf", 11, 3, "Free cash flow", "=C10*$B$4", 16.5, "2025", "16.5")]
    return p


class LinesTest(unittest.TestCase):
    def test_local_wording_without_a_key(self):
        p = a_plan()
        self.assertEqual(write_lines(p), "no key")
        self.assertEqual(p.stops[0].line, "Cash flows are discounted at **9.5%** a year")
        self.assertEqual(p.stops[1].line, "Free cash flow is **16.5** in 2025")

    def test_switched_off_over_the_cap_and_a_blocked_file_make_no_call(self):
        client = FakeClient([])
        self.assertEqual(write_lines(a_plan(), client=client, ledger=FakeLedger(),
                                     use_model=False), "switched off")
        self.assertEqual(write_lines(a_plan(), client=client, ledger=FakeLedger(over=True)),
                         "over the cap")
        self.assertEqual(write_lines(a_plan(), client=client, ledger=FakeLedger(),
                                     privacy=FakePrivacy(path_ok=False)), "blocked file")
        self.assertEqual(write_lines(a_plan(), client=client, ledger=FakeLedger(),
                                     privacy=FakePrivacy(text_ok=False)), "blocked file")
        self.assertEqual(client.calls, [])

    def test_model_lines_are_checked(self):
        client = FakeClient([lines_reply([
            {"cell": "$B$6", "line": "Every future rupee is discounted at **9.5%** a year"},
            {"cell": "C11", "line": "Free cash flow of **16.5** in 2025, up 40% on last year"},
        ])])
        ledger = FakeLedger()
        p = a_plan()
        self.assertEqual(write_lines(p, client=client, ledger=ledger, privacy=FakePrivacy()),
                         "model")
        self.assertEqual(p.stops[0].line, "Every future rupee is discounted at **9.5%** a year")
        # "40%" is not on the screen: the local wording is kept.
        self.assertEqual(p.stops[1].line, "Free cash flow is **16.5** in 2025")
        self.assertEqual(ledger.records, [("claude-haiku-5-5", "tour")])
        kw = client.calls[0]
        self.assertEqual(kw["thinking"], {"type": "disabled"})
        self.assertEqual(kw["output_config"]["format"]["type"], "json_schema")
        self.assertNotIn("image", json.dumps(kw["messages"]))

    def test_a_model_that_refuses_thinking_off_is_asked_again(self):
        client = FakeClient([Exception("thinking: unknown field"),
                             lines_reply([{"cell": "B6", "line": "Discounted at **9.5%**"}])])
        p = a_plan()
        self.assertEqual(write_lines(p, client=client, ledger=FakeLedger()), "model")
        self.assertNotIn("thinking", client.calls[1])
        self.assertGreater(client.calls[1]["max_tokens"], client.calls[0]["max_tokens"])
        self.assertEqual(p.stops[0].line, "Discounted at **9.5%**")

    def test_a_reply_that_did_not_end_normally_is_not_read(self):
        for stop in ("schema_enforcement_failed", "max_tokens", "refusal"):
            with self.subTest(stop=stop):
                p, ledger = a_plan(), FakeLedger()
                client = FakeClient([lines_reply([{"cell": "B6", "line": "At **9.5%**"}], stop)])
                self.assertEqual(write_lines(p, client=client, ledger=ledger), "call failed")
                self.assertEqual(p.stops[0].line,
                                 "Cash flows are discounted at **9.5%** a year")
                self.assertEqual(len(ledger.records), 1)        # paid for, so recorded

    def test_a_failed_call_keeps_the_local_wording(self):
        p = a_plan()
        how = write_lines(p, client=FakeClient([Exception("overloaded")]), ledger=FakeLedger())
        self.assertEqual(how, "call failed")
        self.assertEqual(p.stops[0].line, "Cash flows are discounted at **9.5%** a year")

    def test_clean_line(self):
        s = Stop("wacc", 6, 2, "WACC", "", 0.095, "", "9.5%")
        dash = chr(0x2014)
        self.assertEqual(clean_line(f"WACC {dash} the hurdle {dash} is **9.5%**", s),
                         "WACC, the hurdle, is **9.5%**")
        self.assertIsNone(clean_line("WACC is **10%**", s))
        self.assertIsNone(clean_line("x" * 200, s))
        self.assertIsNone(clean_line(None, s))
        self.assertIsNone(clean_line("   ", s))


# --- where a cell is on the screen -----------------------------------------------------------

class PlaceTest(unittest.TestCase):
    def place(self, xl, addr, *, rects=None, scroll=False, sleep=None):
        return locate(xl, plan_for(xl), stop_at(addr), scroll=scroll,
                      rects=rects or rects_for(dpi=xl.dpi), sleep=sleep or (lambda s: None))

    def test_100_percent(self):
        self.assertEqual(self.place(Excel(), "C5"), ((268, 280, 332, 300), ""))

    def test_125_percent(self):
        xl = Excel(dpi=120)
        self.assertEqual(self.place(xl, "C5"), ((300, 300, 380, 325), ""))

    def test_zoom_85(self):
        self.assertEqual(self.place(Excel(zoom=85), "C5"), ((249, 268, 303, 285), ""))

    def test_an_excel_that_leaves_out_the_zoom(self):
        xl = Excel(zoom=85, honours_zoom=False)
        self.assertEqual(self.place(xl, "C5"), ((249, 268, 303, 285), ""))

    def test_a_scaled_down_excel_on_a_125_percent_screen(self):
        # Excel works in 96-DPI units that Windows stretches: its window is smaller in
        # its own units than in real pixels, and so are its numbers.
        xl = Excel(dpi=96)
        xl.ActiveWindow.Panes = Panes([Pane(xl, at=(112, 160))])
        rects = rects_for(logical=(80, 40, 1360, 760), physical=WIN, dpi=96)
        self.assertEqual(self.place(xl, "C5", rects=rects), ((300, 300, 380, 325), ""))

    def test_off_the_screen_is_not_scrolled_to_unless_allowed(self):
        xl = Excel()
        self.assertEqual(self.place(xl, "B60"), (None, "off screen"))
        self.assertEqual((xl.ActiveWindow.ScrollRow, xl.ActiveWindow.ScrollColumn), (1, 1))
        rect, why = self.place(xl, "B60", scroll=True)
        self.assertEqual((xl.ActiveWindow.ScrollRow, xl.ActiveWindow.ScrollColumn), (56, 1))
        self.assertEqual((rect, why), ((204, 280, 268, 300), ""))

    def test_frozen_panes(self):
        xl = Excel()
        xl.ActiveWindow.ScrollRow = 20
        xl.ActiveWindow.Panes = Panes([Pane(xl, rows=4, row0=1, at=GRID),
                                       Pane(xl, rows=26, at=(GRID[0], GRID[1] + 80))])
        self.assertEqual(self.place(xl, "B2"), ((204, 220, 268, 240), ""))
        self.assertEqual(self.place(xl, "B22"), ((204, 320, 268, 340), ""))
        self.assertEqual(self.place(xl, "B10"), (None, "off screen"))   # under the freeze

    def test_another_sheet_or_workbook_in_front(self):
        xl = Excel()
        xl.ActiveSheet.Name = "Inputs"
        self.assertEqual(self.place(xl, "C5"), (None, "moved"))
        xl = Excel(path=r"C:\path\to\Other.xlsx")
        self.assertEqual(self.place(xl, "C5"), (None, "moved"))
        xl = Excel()
        xl.no_workbook = True
        self.assertEqual(self.place(xl, "C5"), (None, "moved"))

    def test_outside_excels_window_is_never_pointed_at(self):
        xl = Excel()
        xl.ActiveWindow.Panes = Panes([Pane(xl, cols=40)])
        self.assertEqual(self.place(xl, "Z5"), (None, "outside"))
        # A minimised Excel sits far off every screen.
        far = (-32000, -32000, -31840, -31972)
        minimised = rects_for(logical=far, physical=far)
        self.assertEqual(self.place(Excel(), "C5", rects=minimised), (None, "outside"))
        self.assertEqual(self.place(Excel(), "C5", rects=lambda h: (None, None, 96)),
                         (None, "outside"))

    def test_busy_excel_is_tried_again(self):
        xl = Excel()
        xl.busy = 2
        waits = []
        self.assertEqual(self.place(xl, "C5", sleep=waits.append),
                         ((268, 280, 332, 300), ""))
        self.assertEqual(len(waits), 2)
        xl.busy = 10
        with self.assertRaises(ComBusy):
            self.place(xl, "C5")

    def test_inside(self):
        self.assertEqual(inside((10, 10, 50, 30), (0, 0, 100, 100)), (10, 10, 50, 30))
        self.assertEqual(inside((90, 10, 106, 30), (0, 0, 100, 100)), (90, 10, 100, 30))
        self.assertIsNone(inside((95, 10, 140, 30), (0, 0, 100, 100)))   # mostly outside
        self.assertIsNone(inside((200, 10, 240, 30), (0, 0, 100, 100)))
        self.assertIsNone(inside((10, 10, 11, 30), (0, 0, 100, 100)))    # too thin

    def test_fix_rect_leaves_a_right_answer_alone(self):
        got = fix_rect((268, 280, 332, 300), origin=(140, 200), size_pts=(48, 15), zoom=100,
                       dpi=96, logical_win=WIN, physical_win=WIN)
        self.assertEqual(got, (268.0, 280.0, 332.0, 300.0))


# --- reading the sheet -----------------------------------------------------------------------

class ReadPlanTest(unittest.TestCase):
    def setUp(self):
        self.cfg = config.load(Path("does-not-exist.toml"))

    def read(self, xl):
        return read_plan(xl, self.cfg, sleep=lambda s: None, rects=rects_for(dpi=xl.dpi))

    def test_the_whole_sheet_on_the_screen(self):
        plan = self.read(Excel())
        self.assertIsInstance(plan, Plan)
        self.assertEqual((plan.workbook, plan.sheet, plan.hwnd), ("DCF.xlsx", "DCF", 4242))
        self.assertEqual(len(plan.stops), 8)
        self.assertEqual(plan.skipped, [])
        self.assertEqual(plan.stops[2].text, "9.5%")           # as Excel shows it

    def test_cells_off_the_screen_are_skipped_and_named(self):
        xl = Excel()
        xl.ActiveWindow.Panes = Panes([Pane(xl, rows=12)])
        plan = self.read(xl)
        self.assertEqual([s.cell for s in plan.stops], ["B3", "B4", "B6", "B7", "C11"])
        self.assertEqual([s.cell for s in plan.skipped], ["B14", "B16", "B18"])
        self.assertEqual((xl.ActiveWindow.ScrollRow, xl.ActiveWindow.ScrollColumn), (1, 1))

    def test_with_scrolling_allowed_nothing_is_skipped_and_nothing_scrolls_yet(self):
        self.cfg["tour"]["scroll_to_cells"] = True
        xl = Excel()
        xl.ActiveWindow.Panes = Panes([Pane(xl, rows=12)])
        plan = self.read(xl)
        self.assertEqual(len(plan.stops), 8)
        self.assertEqual(xl.ActiveWindow.ScrollRow, 1)

    def test_a_narrow_column_shows_the_value_instead(self):
        text = dict(TEXT, B6="####")
        plan = self.read(Excel(text=text))
        self.assertEqual(plan.stops[2].text, "0.095")

    def test_nothing_to_tour(self):
        xl = Excel()
        xl.no_workbook = True
        self.assertIn("No workbook", self.read(xl))
        xl = Excel(cells={(1, 1): (None, "Shopping"), (1, 2): (None, 3)}, text={})
        self.assertIn("couldn't find the key cells", self.read(xl))
        xl = Excel()
        xl.ActiveWindow.ScrollRow = 100
        msg = self.read(xl)
        self.assertIn("off the screen", msg)
        self.assertIn("scroll_to_cells", msg)


# --- the runner (Qt thread, workers run at once) ---------------------------------------------

class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.cfg = config.load(Path("does-not-exist.toml"))
        self.xl = Excel()
        self.front = SimpleNamespace(exe="excel.exe")
        self.shown, self.notes, self.holds = [], [], []
        self.hides = 0
        self.show_ok = True
        self.deferred = None

        def run_async(fn):
            if self.deferred is not None:
                self.deferred.append(fn)
            else:
                fn()

        def hide():
            self.hides += 1

        self.runner = TourRunner(
            self.cfg, show=lambda card: (self.shown.append(card), self.show_ok)[1],
            hide=hide, note=lambda h, p, where="": self.notes.append((h, p, where)),
            hold=self.holds.append, foreground=lambda: self.front,
            writer=lambda plan: write_lines(plan), excel=self.xl, run_async=run_async,
            rects=rects_for(), sleep=lambda s: None)

    def tearDown(self):
        self.runner.stop()
        self.runner.deleteLater()
        app.processEvents()

    def test_not_excel_in_front(self):
        self.front = SimpleNamespace(exe="chrome.exe")
        self.runner.start()
        self.assertEqual(self.notes[0][0], "Open your model in Excel first")
        self.assertFalse(self.runner.running)
        self.front = None
        self.runner.start()
        self.assertEqual(len(self.notes), 2)
        self.assertEqual(self.shown, [])

    def test_steps_next_and_end(self):
        self.runner.request("")
        head, points, where = self.notes[0]
        self.assertEqual(head, "Model tour: 8 stops")
        self.assertTrue(points[0].startswith("__B3__ Revenue grows **8.0%**"))
        self.assertEqual(where, "DCF.xlsx " + chr(0xB7) + " DCF")
        first = self.shown[0]
        self.assertEqual((first["kind"], first["tour"], first["step"], first["cell"]),
                         ("tour", True, "1 of 8", "DCF!B3"))
        self.assertEqual(first["target"], (204, 240, 268, 260))
        self.assertEqual(self.holds, [float(self.cfg.tour.step_s) + 2.0])
        self.assertTrue(self.runner._timer.isActive())
        for _ in range(7):
            self.runner.request("next")
        self.assertEqual([c["step"] for c in self.shown], [f"{i} of 8" for i in range(1, 9)])
        self.assertEqual(self.hides, 0)
        self.runner.next()                  # past the last stop: the tour ends
        self.assertFalse(self.runner.running)
        self.assertEqual(self.hides, 1)
        self.assertFalse(self.runner._timer.isActive())
        self.runner.request("next")         # nothing running: nothing happens
        self.assertEqual(len(self.shown), 8)

    def test_stop(self):
        self.runner.start()
        self.runner.request("stop")
        self.assertFalse(self.runner.running)
        self.assertEqual(self.hides, 1)
        self.assertFalse(self.runner._timer.isActive())
        self.runner.request("stop")         # twice: hidden once
        self.assertEqual(self.hides, 1)

    def test_a_late_answer_after_stop_is_dropped(self):
        self.deferred = []
        self.runner.start()
        self.assertTrue(self.runner.running)            # reading
        self.runner.stop()
        for fn in self.deferred:
            fn()
        self.assertEqual(self.notes, [])
        self.assertEqual(self.shown, [])
        self.assertFalse(self.runner.running)

    def test_a_stop_that_cant_be_shown_is_skipped(self):
        self.show_ok = False
        self.runner.start()
        self.assertEqual(len(self.shown), 8)            # each tried once
        self.assertFalse(self.runner.running)           # and the tour ended

    def test_skipped_cells_are_listed_in_the_panel(self):
        self.xl.ActiveWindow.Panes = Panes([Pane(self.xl, rows=12)])
        self.runner.start()
        head, points, _ = self.notes[0]
        self.assertEqual(head, "Model tour: 5 stops")
        self.assertIn("Skipped, off the screen: B14 Enterprise value", points[-1])

    def test_another_sheet_in_front_stops_the_tour(self):
        self.runner.start()
        self.xl.ActiveSheet.Name = "Inputs"
        self.runner.next()
        self.assertFalse(self.runner.running)
        self.assertEqual(self.notes[-1][0], "The model tour stopped")
        self.assertIn("**DCF**", self.notes[-1][1][0])
        self.assertEqual(self.hides, 1)

    def test_starting_again_ends_the_first_tour(self):
        self.runner.start()
        self.runner.next()
        self.runner.start()
        self.assertEqual(self.hides, 1)
        self.assertEqual(self.shown[-1]["step"], "1 of 8")

    def test_a_busy_excel_says_so(self):
        self.xl.busy = 50
        self.runner.start()
        head, points, _ = self.notes[0]
        self.assertEqual(head, "The model tour can't start")
        self.assertIn("Excel didn't answer", points[0])
        self.assertFalse(self.runner.running)

    def test_scrolling_allowed_brings_an_off_screen_cell_into_view(self):
        self.cfg["tour"]["scroll_to_cells"] = True
        self.xl.ActiveWindow.Panes = Panes([Pane(self.xl, rows=12)])
        self.runner.start()
        for _ in range(5):
            self.runner.next()
        self.assertEqual(self.shown[-1]["cell"], "DCF!B14")
        self.assertEqual(self.xl.ActiveWindow.ScrollRow, 10)


if __name__ == "__main__":
    unittest.main()
