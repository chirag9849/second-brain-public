"""The model check: a second pair of eyes on a financial model, free and on this PC.

It reads a workbook's formulas and values and looks for the mistakes that cost marks and
money in valuation, three-statement and buyout models: a number typed into a formula, the
one cell that breaks its row's pattern, a total that leaves out a row, a balance sheet that
does not balance, a growth rate typed as 8 instead of 8%, a discount factor that points
at the wrong year, a circle with no switch, and more (CHECKS below).

No model is called and nothing is sent anywhere: it costs nothing and runs in about a
second. It never changes a cell. Each finding says what is wrong, why it matters and the
fix, and points at the cell; the panel shows the top three as cards (`cards`), and the
whole list as a note (`note_text`).

Two ways in:
- `load_xlsx(path)`: a saved .xlsx / .xlsm (openpyxl, as reader.py uses). Works anywhere.
- `read_live(excel)`: the workbook open in Excel, through COM, every sheet in two reads per
  sheet. Windows only; tests pass a fake Excel.
Then `audit(book)` returns the findings, most important first.

Settings: `[model_check]` in config.toml, on by default; `enabled = false` turns it off.
"""
from __future__ import annotations

import hashlib
import logging
import math
import re
import statistics
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime

from . import modelcalc as mc
from .modelcalc import Ref, addr, col_letter, is_error

log = logging.getLogger("secondbrain.modelcheck")

SEVERITY = {"high": 3.0, "medium": 2.0, "low": 1.0}


class OutOfTime(Exception):
    """The run used up its time or memory allowance. It stops and shows nothing."""


class _Limit:
    """One run's hard allowance: wall time for the WHOLE run (model build included) and
    memory growth. `tick()` is called inside the long loops, every few hundred cells."""

    def __init__(self, budget_s: float, max_mb: float):
        self.t0 = time.perf_counter()
        self.deadline = self.t0 + float(budget_s)
        self.max_mb = float(max_mb)
        self.rss0 = _rss_mb()
        self.n = 0

    def tick(self) -> None:
        if time.perf_counter() > self.deadline:
            raise OutOfTime("time")
        self.n += 1
        if self.max_mb > 0 and self.n % 8 == 0 and _rss_mb() - self.rss0 > self.max_mb:
            raise OutOfTime("memory")


_LIMIT: _Limit | None = None        # set by audit() for its run (one run at a time)


def _tick() -> None:
    if _LIMIT is not None:
        _LIMIT.tick()


def _rss_mb() -> float:
    """This process's memory in MB (0.0 when it can't be read)."""
    try:
        with open("/proc/self/statm") as f:
            return int(f.read().split()[1]) * 4096 / 1048576
    except (OSError, ValueError, IndexError):
        pass
    try:
        import ctypes
        from ctypes import wintypes

        class _PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t)]
        k32 = ctypes.WinDLL("kernel32")
        psapi = ctypes.WinDLL("psapi")
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        pmc = _PMC()
        pmc.cb = ctypes.sizeof(pmc)
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC),
                                               wintypes.DWORD]
        if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
            return pmc.WorkingSetSize / 1048576
    except Exception:
        pass
    return 0.0

# check id -> (short name, what it catches)
CHECKS = {
    "typed_number": "A number typed inside a formula",
    "pattern_break": "A formula that breaks the pattern of its row or column",
    "sum_range": "A total that leaves out a row, counts one twice, or does not add up",
    "pasted_value": "A typed number in the middle of a formula block",
    "circular": "A circular reference without a switch",
    "balance": "Balance sheet, cash or retained earnings that do not tie",
    "sign_units": "Signs, percentages and units that look wrong",
    "bad_reference": "References to blanks, text, other files, hidden places or errors",
    "timing": "A rate from the wrong year, mixed mid-year timing, terminal growth too high",
    "inputs": "Inputs mixed into the calculations, or inputs never used",
}

# Typed numbers that are rarely an assumption: units, months, days, halves, percent.
SAFE_NUMBERS = {0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 10.0, 12.0, 0.5, 100.0, 1000.0,
                365.0, 360.0, 52.0, 24.0, 30.0, 1e5, 1e6, 1e7, 1e9, 0.01, 0.001, 1e-6}
# Arguments that hold counts, positions or digits, never a model's assumption.
_COUNT_ARGS = {"ROUND": {1}, "ROUNDUP": {1}, "ROUNDDOWN": {1}, "INDEX": {1, 2},
               "MATCH": {2}, "VLOOKUP": {2, 3}, "HLOOKUP": {2, 3}, "CHOOSE": {0},
               "OFFSET": {1, 2, 3, 4}, "DATE": {0, 1, 2}, "EOMONTH": {1}, "EDATE": {1},
               "YEARFRAC": {2}, "LEFT": {1}, "RIGHT": {1}, "MID": {1, 2}, "LARGE": {1},
               "SMALL": {1}, "PERCENTILE": {1}, "QUARTILE": {1}, "TEXT": {1},
               "MOD": {1}, "WORKDAY": {1}, "NETWORKDAYS": {2}}

_RATE = re.compile(r"growth|\brate\b|margin|%|percent|\bwacc\b|discount rate|yield|"
                   r"inflation|payout|cost of (debt|equity|capital)|\bcagr\b|\bke\b|\bkd\b|"
                   r"risk[- ]free|premium|\bg\b", re.I)
_NOT_RATE = re.compile(r"exchange|fx\b|days|multiple|\byears?\b|period|turns|times|\bx\b|"
                       r"price|beta|count|number|\bno\.|headcount|units|factor|amount|\bin\b.*\$",
                       re.I)
_MARGIN = re.compile(r"margin|% of (revenue|sales)|as a? ?% of|percent of", re.I)
_TOTAL = re.compile(r"^\s*(sub[- ]?)?total\b|\btotal\s*$", re.I)
_COST = re.compile(r"\bcogs\b|cost of (goods|sales|revenue)|sg&a|selling|general and admin|"
                   r"\badmin|operating expenses?|\bopex\b|r&d|research|expenses?\b|"
                   r"depreciation|amorti[sz]ation|\bd&a\b|interest expense|income tax|"
                   r"^\s*tax(es)?\b|\bcapex\b|capital expenditure", re.I)
_ADD_BACK = re.compile(r"depreciation|amorti[sz]ation|\bd&a\b|non[- ]cash", re.I)
_PROFIT = re.compile(r"profit|\bebit(da)?\b|income|earnings|\bpbt\b|\bpat\b|\bnopat\b|"
                     r"\bfcf\b|free cash|cash flow", re.I)
_CASHFLOW_ROW = re.compile(r"\bfcf\b|free cash|cash flow|\bcfo\b|\bufcf\b|\blfcf\b", re.I)
_NOT_PROFIT = re.compile(r"margin|%|growth|rate|per share|ratio|tax rate", re.I)
_TOTAL_ASSETS = re.compile(r"^\s*total\s+assets\b", re.I)
_CASH_BS = re.compile(r"^\s*cash(\s*(and|&)\s*(cash\s*)?equivalents)?\s*$", re.I)
_CASH_END = re.compile(r"(ending|closing)\s+cash|cash.*\b(end of|at end|closing|ending)\b|"
                       r"cash at (the )?end", re.I)
_RETAINED = re.compile(r"retained earnings|reserves and surplus|accumulated profit", re.I)
_NET_INCOME = re.compile(r"^\s*(net income|net profit|profit after tax|\bpat\b|net earnings)",
                         re.I)
_DIVIDEND = re.compile(r"dividend", re.I)
_CHECK = re.compile(r"\bcheck\b|\bdifference\b|\bdiff\b|out of balance", re.I)
_SWITCH = re.compile(r"circ|switch|toggle|iterat|breaker|on\s*/\s*off|1\s*=\s*on", re.I)
_LOOP_WORDS = re.compile(r"interest|revolver|debt|cash sweep|average|financ", re.I)
_PERIOD = re.compile(r"^\s*(discount )?period\b|year number|\bt\s*$|timing|year count|"
                     r"years from|stub", re.I)
_DISCOUNT = re.compile(r"discount factor|\bdf\b|pv factor|present value factor", re.I)
_TERM_G = re.compile(r"(terminal|perpetu\w*|long[- ]?term|stable)[\w\s()%/.-]*growth|"
                     r"growth[\w\s()%/.-]*(terminal|perpetu\w*)|\btgr\b", re.I)
_WACC = re.compile(r"\bwacc\b|discount rate|cost of capital", re.I)
_GRID = re.compile(r"sensitiv|\bvs\b|->|" + chr(0x2192), re.I)
_AXES = re.compile(r"\s*[/\\|]\s*")
_TV = re.compile(r"terminal value|\btv\b", re.I)
_INPUT_SHEET = re.compile(r"input|assumption|driver|scenario", re.I)
_INPUT_HEAD = re.compile(r"^\s*(key\s+)?(inputs?|assumptions?|drivers?)\b", re.I)
_YEARISH = re.compile(r"^(fy|cy)?\s*'?(19|20)?\d{2}\s*[aefpb]?$|^(fy|cy)\s*\d{2,4}", re.I)


def _isnum(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v


def _clean_text(s, limit: int = 60) -> str:
    """Workbook text for a card: no mark-up of our own (** and __), one line, short."""
    s = re.sub(r"[*_]{2,}", " ", str(s or "")).replace("\n", " ").strip()
    s = re.sub(r"\s+", " ", s)
    return s if len(s) <= limit else s[:limit - 3].rstrip() + "..."


# --- the workbook --------------------------------------------------------------------------

class Cell:
    __slots__ = ("sheet", "row", "col", "formula", "value", "ast", "tokens", "refs",
                 "pat", "shape", "bad")

    def __init__(self, sheet, row, col, formula, value):
        self.sheet, self.row, self.col = sheet, row, col
        self.formula = formula
        self.value = value
        self.ast = None
        self.tokens = None
        self.refs: list = []
        self.pat = None
        self.shape = None
        self.bad = False

    @property
    def key(self):
        return (self.sheet, self.row, self.col)

    @property
    def is_formula(self) -> bool:
        return self.formula is not None

    @property
    def is_const_num(self) -> bool:
        return self.formula is None and _isnum(self.value)

    @property
    def is_text(self) -> bool:
        return (self.formula is None and isinstance(self.value, str)
                and not is_error(self.value) and self.value.strip() != "")


@dataclass
class Sheet:
    name: str
    cells: dict = field(default_factory=dict)       # (row, col) -> Cell
    hidden: bool = False
    hidden_rows: set = field(default_factory=set)
    hidden_cols: set = field(default_factory=set)


class Book:
    """A workbook as the checks see it: cells with formulas and values per sheet."""

    def __init__(self, path: str = ""):
        self.path = path
        self.sheets: dict[str, Sheet] = {}
        self.names: dict[str, object] = {}         # lower name -> Ref or value
        self._lc: dict[str, str] = {}
        self.truncated = False

    def add_sheet(self, name: str, *, hidden: bool = False) -> Sheet:
        sh = Sheet(name, hidden=hidden)
        self.sheets[name] = sh
        self._lc[name.lower()] = name
        return sh

    def set(self, sheet: str, row: int, col: int, formula=None, value=None) -> None:
        sh = self.sheets.get(sheet) or self.add_sheet(sheet)
        if isinstance(formula, str) and not formula.startswith("="):
            formula = None
        sh.cells[(row, col)] = Cell(sheet, row, col, formula, value)

    def sheet_key(self, name):
        if name is None:
            return None
        return self._lc.get(str(name).lower())

    def cell(self, sheet, row, col):
        sh = self.sheets.get(sheet)
        return sh.cells.get((row, col)) if sh else None

    def name_ref(self, name, sheet=None):
        return self.names.get(str(name).lower())

    def max_row(self, sheet) -> int:
        sh = self.sheets.get(sheet)
        return max((r for r, _ in sh.cells), default=0) if sh else 0

    def max_col(self, sheet) -> int:
        sh = self.sheets.get(sheet)
        return max((c for _, c in sh.cells), default=0) if sh else 0

    def formula_count(self) -> int:
        return sum(1 for sh in self.sheets.values() for c in sh.cells.values() if c.is_formula)


def from_grid(cells: dict, *, sheet: str = "Sheet1", path: str = "") -> Book:
    """A one-sheet Book from {"B5": "=B4*2" or 12, ...} (tests and quick use)."""
    book = Book(path)
    book.add_sheet(sheet)
    for a, v in cells.items():
        m = re.fullmatch(r"([A-Z]{1,3})(\d+)", a)
        r, c = int(m.group(2)), mc.col_index(m.group(1))
        if isinstance(v, str) and v.startswith("="):
            book.set(sheet, r, c, v, None)
        else:
            book.set(sheet, r, c, None, v)
    return book


def load_xlsx(path, *, max_cells: int = 1_500_000) -> Book:
    """Formulas, Excel's last saved results, hidden sheets / rows / columns and defined
    names of a saved workbook. Read only."""
    import warnings

    import openpyxl
    book = Book(str(path))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wb_f = openpyxl.load_workbook(path, read_only=False, data_only=False, keep_links=True)
        wb_v = openpyxl.load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        count = 0
        for ws in wb_f.worksheets:
            sh = book.add_sheet(ws.title, hidden=(ws.sheet_state or "visible") != "visible")
            for r, dim in ws.row_dimensions.items():
                if dim.hidden:
                    sh.hidden_rows.add(r)
            for letters, dim in ws.column_dimensions.items():
                if dim.hidden:
                    lo = dim.min or mc.col_index(letters)
                    hi = dim.max or lo
                    sh.hidden_cols.update(range(lo, hi + 1))
            for row in ws.iter_rows():
                for cell in row:
                    v = cell.value
                    if v is None or v == "":
                        continue
                    count += 1
                    if count > max_cells:
                        book.truncated = True
                        break
                    if cell.data_type == "f" or (isinstance(v, str) and v.startswith("=")):
                        f = v if isinstance(v, str) else getattr(v, "text", None) or str(v)
                        if not f.startswith("="):
                            f = "=" + f
                        sh.cells[(cell.row, cell.column)] = Cell(ws.title, cell.row,
                                                                 cell.column, f, None)
                    else:
                        if cell.data_type == "e":
                            v = mc.XLError(str(v))
                        sh.cells[(cell.row, cell.column)] = Cell(ws.title, cell.row,
                                                                 cell.column, None, v)
                if book.truncated:
                    break
            # Excel's own results for the formulas (None if never saved by Excel)
            wsv = wb_v[ws.title]
            for row in wsv.iter_rows():
                for cell in row:
                    if cell.value is None:
                        continue
                    c = sh.cells.get((cell.row, cell.column))
                    if c is not None and c.is_formula:
                        c.value = cell.value
        _names_from_openpyxl(wb_f, book)
    finally:
        try:
            wb_v.close()
        except Exception:
            pass
    return book


def _names_from_openpyxl(wb, book: Book) -> None:
    try:
        dn = wb.defined_names
        items = list(dn.items()) if hasattr(dn, "items") else []
        for ws in wb.worksheets:
            local = getattr(ws, "defined_names", None)
            if local and hasattr(local, "items"):
                items.extend(local.items())
        for name, d in items:
            if name.startswith("_xlnm."):
                continue
            _add_name(book, name, getattr(d, "attr_text", "") or "")
    except Exception as exc:
        log.info("model check: names not read (%s)", type(exc).__name__)


def _add_name(book: Book, name: str, refers_to: str) -> None:
    text = refers_to[1:] if refers_to.startswith("=") else refers_to
    toks = mc.tokenize(text)
    if len(toks) == 1 and toks[0][0] == "ref":
        book.names[name.lower()] = toks[0][1]
    elif len(toks) == 1 and toks[0][0] == "num":
        book.names[name.lower()] = toks[0][1]


# --- the live workbook (Excel through COM) ------------------------------------------------

def _visible_rows(address: str) -> set[int]:
    rows: set[int] = set()
    for area in str(address or "").split(","):
        parts = area.replace("$", "").split(":")
        m1 = re.match(r"([A-Z]+)?(\d+)", parts[0])
        m2 = re.match(r"([A-Z]+)?(\d+)", parts[-1])
        if m1 and m2:
            rows.update(range(int(m1.group(2)), int(m2.group(2)) + 1))
    return rows


MAX_AREA = 30_000       # cells in all sheets' used ranges: above it nothing is read
MAX_CELLS = 15_000      # typed cells (formulas and values): above it the book is skipped


def _excel_ready(excel) -> bool:
    """False while Excel is in a cell edit or a dialog (its Ready flag), so the read never
    waits on it. A fake without the flag counts as ready."""
    try:
        return bool(getattr(excel, "Ready", True))
    except Exception:
        return False


def peek_live(excel) -> tuple[str, int] | None:
    """(the active workbook's full name, the area of all its used ranges) with no cell
    read: the block list and the size cap decide on this before anything is read. None
    when no workbook is open or Excel is busy."""
    from .reader import _parse_address
    if not _excel_ready(excel):
        return None
    wb = excel.ActiveWorkbook
    if wb is None:
        return None
    area = 0
    for ws in wb.Worksheets:
        r1, c1, r2, c2 = _parse_address(str(ws.UsedRange.Address))
        area += (r2 - r1 + 1) * (c2 - c1 + 1)
    return str(wb.FullName), area


def read_live(excel, *, max_cells: int = MAX_AREA) -> Book | None:
    """Every worksheet of the workbook active in the running Excel: its formulas and
    values in two bulk reads per sheet (unsaved edits included), which sheets and rows are
    hidden, and the defined names. Only reads. None if no workbook is open, Excel is busy
    (a cell edit, a dialog), or its used ranges cover more than `max_cells` cells."""
    from .reader import _excel_value, _grid, _parse_address
    if not _excel_ready(excel):
        return None
    wb = excel.ActiveWorkbook
    if wb is None:
        return None
    book = Book(str(wb.FullName))
    total = 0
    for ws in wb.Worksheets:
        name = str(ws.Name)
        sh = book.add_sheet(name, hidden=ws.Visible in (0, 2, False))
        used = ws.UsedRange
        address = str(used.Address)
        r1, c1, r2, c2 = _parse_address(address)
        size = (r2 - r1 + 1) * (c2 - c1 + 1)
        total += size
        if total > max_cells:           # never a part of a book: it would give false cards
            log.info("model check: too large (%d cells in the used ranges)", total)
            return None
        if size == 1:
            fgrid, vgrid = [[used.Formula]], [[used.Value]]
        else:
            fgrid, vgrid = _grid(used.Formula), _grid(used.Value)
        for i, frow in enumerate(fgrid):
            vrow = vgrid[i] if i < len(vgrid) else []
            for j, f in enumerate(frow):
                v = _excel_value(vrow[j] if j < len(vrow) else None)
                if isinstance(v, str) and v in mc.ERRORS:
                    v = mc.XLError(v)
                if isinstance(f, str) and f.startswith("="):
                    sh.cells[(r1 + i, c1 + j)] = Cell(name, r1 + i, c1 + j, f, v)
                elif v is not None and v != "":
                    sh.cells[(r1 + i, c1 + j)] = Cell(name, r1 + i, c1 + j, None, v)
        if not sh.hidden:
            try:
                seen = _visible_rows(str(used.SpecialCells(12).Address))   # visible cells
                sh.hidden_rows = {r for r in range(r1, r2 + 1) if r not in seen}
            except Exception:
                pass            # no visible cells, or Excel refused: no hidden rows known
    if sum(len(sh.cells) for sh in book.sheets.values()) > MAX_CELLS:
        log.info("model check: too large (%d typed cells)",
                 sum(len(sh.cells) for sh in book.sheets.values()))
        return None
    try:
        for i, n in enumerate(wb.Names):
            if i >= 200:                # three COM calls a name: never thousands
                break
            if not getattr(n, "Visible", True):
                continue
            _add_name(book, str(n.Name).split("!")[-1], str(n.RefersTo))
    except Exception as exc:
        log.info("model check: names not read (%s)", type(exc).__name__)
    return book


# --- preparing: parse, link, calculate ----------------------------------------------------

class Model:
    """A Book with every formula parsed, the links between cells, labels and periods."""

    def __init__(self, book: Book):
        self.book = book
        self.prec: dict = {}            # key -> list of precedent keys (existing cells)
        self.dep: dict = defaultdict(list)
        self.row_label: dict = {}       # (sheet, row) -> text
        self.col_label: dict = {}       # (sheet, col) -> text
        self.header_row: dict = {}      # sheet -> row of period headers
        self.cycles: list[list] = []
        self.calculated = False
        self._parse()
        self._link()
        self._labels()
        self._calculate()

    # parse every formula once
    def _parse(self) -> None:
        cache: dict = {}
        for sh in self.book.sheets.values():
            for i, cell in enumerate(sh.cells.values()):
                if not i & 255:
                    _tick()
                if not cell.is_formula:
                    continue
                f = cell.formula
                try:
                    toks = mc.tokenize(f)
                    cell.tokens = toks
                    cell.ast = cache.get(f)
                    if cell.ast is None:
                        cell.ast = mc.parse(f)
                        if len(cache) < 200_000:
                            cache[f] = cell.ast
                except (mc.ParseError, RecursionError, IndexError):
                    cell.bad = True
                    cell.tokens = cell.tokens or []
                    continue
                refs = []
                for kind, val in toks:
                    if kind == "ref":
                        refs.append(val)
                    elif kind == "name":
                        target = self.book.name_ref(val)
                        if isinstance(target, Ref):
                            refs.append(target)
                cell.refs = refs
                cell.pat = mc.pattern(toks, cell.row, cell.col, cell.sheet)
                cell.shape = mc.pattern(toks, cell.row, cell.col, cell.sheet, numbers=False)

    def target_sheet(self, ref: Ref, own: str):
        if ref.book:
            return None
        if ref.sheet is None:
            return own
        return self.book.sheet_key(ref.sheet)

    def _link(self) -> None:
        book = self.book
        for sh in book.sheets.values():
            for i, cell in enumerate(sh.cells.values()):
                if not i & 255:
                    _tick()
                if not cell.refs:
                    continue
                out = []
                for ref in cell.refs:
                    ts = self.target_sheet(ref, cell.sheet)
                    if ts is None:
                        continue
                    tcells = book.sheets[ts].cells
                    if ref.is_cell:
                        if (ref.r1, ref.c1) in tcells:
                            out.append((ts, ref.r1, ref.c1))
                        continue
                    r2 = min(ref.r2, book.max_row(ts)) if ref.whole else ref.r2
                    c2 = min(ref.c2, book.max_col(ts)) if ref.whole else ref.c2
                    area = (r2 - ref.r1 + 1) * (c2 - ref.c1 + 1)
                    if area <= 4 * len(tcells) and area < 400_000:
                        for r in range(ref.r1, r2 + 1):
                            for c in range(ref.c1, c2 + 1):
                                if (r, c) in tcells:
                                    out.append((ts, r, c))
                    else:
                        for (r, c) in tcells:
                            if ref.r1 <= r <= r2 and ref.c1 <= c <= c2:
                                out.append((ts, r, c))
                self.prec[cell.key] = out
                for p in out:
                    self.dep[p].append(cell.key)

    def _labels(self) -> None:
        for name, sh in self.book.sheets.items():
            rows = defaultdict(list)
            for (r, c), cell in sh.cells.items():
                rows[r].append((c, cell))
            years = {}
            for r, items in rows.items():
                _tick()
                items.sort(key=lambda t: t[0])
                texts = []
                for c, cell in items:
                    if cell.is_text:
                        texts.append(cell.value.strip())
                    elif cell.is_formula or _isnum(cell.value):
                        break
                if texts:
                    self.row_label[(name, r)] = " ".join(texts)[:120]
                n = sum(1 for c, cell in items if _yearish(cell.value))
                if n >= 3:
                    years[r] = n
            if years:
                self.header_row[name] = min(years)
            cols = defaultdict(list)
            for (r, c), cell in sh.cells.items():
                cols[c].append((r, cell))
            for c, items in cols.items():
                items.sort(key=lambda t: t[0])
                for r, cell in items:
                    if cell.is_text:
                        self.col_label[(name, c)] = cell.value.strip()[:120]
                    elif cell.is_formula or _isnum(cell.value):
                        break

    def label(self, sheet, row) -> str:
        return self.row_label.get((sheet, row), "")

    def period(self, sheet, col) -> str:
        hr = self.header_row.get(sheet)
        if hr is None:
            return ""
        cell = self.book.cell(sheet, hr, col)
        if cell is None or cell.value is None:
            return ""
        v = cell.value
        if isinstance(v, float) and v.is_integer():
            v = int(v)
        if isinstance(v, datetime):
            return str(v.year)
        return _clean_text(v, 16)

    def _calculate(self) -> None:
        """Tarjan's strongly connected parts: the circles, and an order to calculate in.
        Excel's saved results are used; the calculator fills them only when a file has
        none (saved by another program)."""
        _tick()
        order, comps = _tarjan(self.prec)
        _tick()
        for comp in comps:
            if len(comp) > 1 or comp[0] in self.prec.get(comp[0], ()):
                self.cycles.append(comp)
        formulas = [c for sh in self.book.sheets.values() for c in sh.cells.values()
                    if c.is_formula]
        missing = sum(1 for c in formulas if c.value is None)
        if formulas and missing > 0.5 * len(formulas):
            in_cycle = {k for comp in self.cycles for k in comp}
            calc = mc.Calculator(self.book)
            all_formulas = [c.key for c in formulas]
            seen = set(order)
            order = order + [k for k in all_formulas if k not in seen]
            values = calc.evaluate_all([k for k in order if self.book.cell(*k).is_formula],
                                       in_cycle)
            for c in formulas:
                if c.value is None:
                    c.value = values.get(c.key)
            self.calculated = True

    def dependents_count(self, keys, cap: int = 5000) -> int:
        seen = set(keys)
        stack = list(keys)
        n = 0
        while stack and n < cap:
            k = stack.pop()
            for d in self.dep.get(k, ()):
                if d not in seen:
                    seen.add(d)
                    stack.append(d)
                    n += 1
        return n


def _yearish(v) -> bool:
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return float(v).is_integer() and 1990 <= v <= 2100
    if isinstance(v, datetime):
        return True
    if isinstance(v, str):
        return bool(_YEARISH.match(v.strip()))
    return False


def _tarjan(graph: dict):
    """(order precedents first, strongly connected components), without recursion."""
    index: dict = {}
    low: dict = {}
    on: set = set()
    stack: list = []
    order: list = []
    comps: list = []
    counter = 0
    for start in graph:
        if start in index:
            continue
        work = [(start, 0)]
        while work:
            node, i = work[-1]
            if i == 0:
                index[node] = low[node] = counter
                counter += 1
                stack.append(node)
                on.add(node)
            succ = graph.get(node, ())
            pushed = False
            while i < len(succ):
                w = succ[i]
                i += 1
                if w not in index:
                    work[-1] = (node, i)
                    work.append((w, 0))
                    pushed = True
                    break
                if w in on:
                    low[node] = min(low[node], index[w])
            if pushed:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == node:
                        break
                comps.append(comp)
                order.extend(comp)
    return order, comps


# --- findings ------------------------------------------------------------------------------

@dataclass
class Finding:
    check: str
    kind: str                       # a sub-kind inside the check, for grouping
    severity: str
    sheet: str
    cells: list                     # [(row, col)]
    title: str                      # at most about nine words
    what: str                       # what is wrong, plain
    why: str                        # why it matters
    fix: str                        # what to do
    group: tuple = ()               # ("row", r) / ("col", c) / ()
    magnitude: float = 0.0
    score: float = 0.0
    dependents: int = 0
    extra: list = field(default_factory=list)   # more cells that prove it (other sheet)

    @property
    def first(self) -> str:
        r, c = self.cells[0]
        return addr(r, c)

    @property
    def place(self) -> str:
        cells = sorted(self.cells)
        if len(cells) == 1:
            return f"{self.sheet}!{addr(*cells[0])}"
        rows = {r for r, _ in cells}
        cols = {c for _, c in cells}
        if len(rows) == 1 or len(cols) == 1:
            return f"{self.sheet}!{addr(*cells[0])}:{addr(*cells[-1])}"
        return f"{self.sheet}!{addr(*cells[0])} and {len(cells) - 1} more"

    @property
    def key(self) -> str:
        raw = f"{self.check}|{self.kind}|{self.sheet}|{sorted(self.cells)}"
        return hashlib.blake2b(raw.encode(), digest_size=8).hexdigest()


class _Ctx:
    def __init__(self, model: Model):
        self.m = model
        self.book = model.book
        self.out: list[Finding] = []
        nums = [abs(float(c.value)) for sh in self.book.sheets.values()
                for c in sh.cells.values() if _isnum(c.value) and c.value]
        self.scale = statistics.median(nums) if nums else 1.0

    def add(self, check, kind, severity, sheet, cells, title, what, why, fix, *,
            group=(), magnitude=0.0, extra=()):
        self.out.append(Finding(check, kind, severity, sheet, list(cells), title, what, why,
                                fix, group, float(magnitude or 0.0), extra=list(extra)))

    def lab(self, sheet, row) -> str:
        return self.m.label(sheet, row)

    def where(self, sheet, r, c) -> str:
        lab = _clean_text(self.lab(sheet, r), 40)
        per = self.m.period(sheet, c)
        bits = [b for b in (lab, per) if b]
        return f"__{addr(r, c)}__" + (f" ({', '.join(bits)})" if bits else "")


def _runs(sheet: Sheet, axis: str):
    """Lines of neighbouring number or formula cells: along rows (axis "row") or down
    columns ("col"). Each run: [(row, col, Cell)] in order."""
    lines = defaultdict(list)
    for (r, c), cell in sheet.cells.items():
        if cell.is_formula or _isnum(cell.value):
            lines[r if axis == "row" else c].append((r, c, cell))
    for _, items in lines.items():
        items.sort(key=lambda t: t[1] if axis == "row" else t[0])
        run = [items[0]]
        for it in items[1:]:
            prev = run[-1]
            step = (it[1] - prev[1]) if axis == "row" else (it[0] - prev[0])
            if step == 1:
                run.append(it)
            else:
                yield run
                run = [it]
        yield run


def _majority(run):
    pats = [x[2].pat for x in run if x[2].is_formula and x[2].pat is not None]
    if not pats:
        return None, 0
    counts = defaultdict(int)
    for p in pats:
        counts[p] += 1
    best = max(counts.items(), key=lambda kv: kv[1])
    return best[0], best[1]


# 1 and 2 and 4: typed numbers, pattern breaks, pasted values --------------------------------

def _literals(ast):
    """Typed numbers in a formula that look like assumptions (not counts or digits)."""
    out = []
    stack = [(ast, False)]
    while stack:
        n, skip = stack.pop()
        k = n[0]
        if k == "num":
            if not skip:
                out.append(n[1])
        elif k == "fn":
            idxs = _COUNT_ARGS.get(n[1], set())
            for i, a in enumerate(n[2]):
                stack.append((a, skip or i in idxs))
        elif k == "bin":
            stack.append((n[2], skip))
            stack.append((n[3], skip))
        elif k in ("neg", "pos"):
            stack.append((n[1], skip))
        elif k == "pct":
            if n[1][0] == "num" and not skip:
                out.append(n[1][1] / 100.0)
            else:
                stack.append((n[1], skip))
    return [x for x in out if x not in SAFE_NUMBERS]


def check_patterns(ctx: _Ctx) -> None:
    m = ctx.m
    flagged_typed = set()
    # a typed number inside a formula
    for sh in ctx.book.sheets.values():
        for cell in sh.cells.values():
            if not cell.is_formula or cell.bad or cell.ast is None:
                continue
            lits = _literals(cell.ast)
            if not lits:
                continue
            flagged_typed.add(cell.key)
            n = _fmt(lits[0])
            ctx.add("typed_number", "literal", "medium", sh.name, [(cell.row, cell.col)],
                    "A number is typed into a formula",
                    f"{ctx.where(sh.name, cell.row, cell.col)} has **{n}** typed into its formula",
                    "A typed number hides an assumption: change the input and this cell "
                    "will not follow, and nobody checking the model can see it.",
                    f"Put **{n}** in a labelled input cell and point the formula at it.",
                    group=("row", cell.row), magnitude=abs(cell.value)
                    if _isnum(cell.value) else 0.0)

    for sh in ctx.book.sheets.values():
        # time runs across a sheet with a period header, so its columns are different
        # line items: only its rows have a pattern
        axes = ("row",) if sh.name in m.header_row else ("row", "col")
        for axis in axes:
            for run in _runs(sh, axis):
                if axis == "col":
                    # What stands under a table's total (net debt, value per share) is a
                    # list of its own, not more rows of the table.
                    last = max((i for i, x in enumerate(run) if _line_total(x[2], axis)),
                               default=len(run))
                    run = run[:last]
                run = [x for x in run if not _line_total(x[2], axis)]
                if len(run) < 4:
                    continue
                pat, count = _majority(run)
                nform = sum(1 for x in run if x[2].is_formula)
                if pat is None or count < 3 or count < 0.6 * nform:
                    continue
                first_formula = next(i for i, x in enumerate(run) if x[2].is_formula)
                for i, (r, c, cell) in enumerate(run):
                    if cell.is_formula:
                        if cell.pat == pat or cell.bad:
                            continue
                        if i == first_formula and _diff(cell, next(
                                x[2] for x in run if x[2].pat == pat))[0] not in (
                                "absolute", "range"):
                            continue        # the first period often starts differently
                        if cell.key in flagged_typed and _shape_with_ref(cell, run, pat):
                            continue
                        if i == len(run) - 1 and cell.pat.startswith(pat + " + "):
                            continue        # the last period adds one line to the same
                                            # formula: terminal value, salvage, face value
                        if len(axes) == 2 and axis == "row" and _line_total(next(
                                x[2] for x in run if x[2].pat == pat), "col") \
                                and not any(not ref.is_cell for ref in cell.refs):
                            continue        # a ratio in a table's row of column totals
                        _pattern_finding(ctx, sh, axis, run, i, pat)
                    elif _isnum(cell.value):
                        left = [x for x in run[:i] if x[2].is_formula]
                        right = [x for x in run[i + 1:] if x[2].is_formula]
                        inside = (any(x[2].pat == pat for x in left)
                                  and any(x[2].pat == pat for x in right))
                        at_end = (not right and len(left) >= 3
                                  and all(x[2].pat == pat for x in left[-3:])
                                  and i == len(run) - 1
                                  and i > 0 and run[i - 1][2].is_formula)
                        if inside or at_end:
                            what = f"{ctx.where(sh.name, r, c)} is a typed number "
                            what += (f"(**{_fmt(cell.value)}**) between formulas"
                                     if inside else f"(**{_fmt(cell.value)}**) after a row "
                                     "of formulas")
                            ctx.add("pasted_value", "hardcode", "high", sh.name, [(r, c)],
                                    "A typed number sits in a formula block",
                                    what,
                                    "It will not move when the inputs change, so this "
                                    "period silently disagrees with the rest.",
                                    f"Copy the formula from {addr(*((left or right)[-1][:2]))}"
                                    " back into this cell.",
                                    group=(axis, r if axis == "row" else c),
                                    magnitude=abs(cell.value))


def _line_total(cell, axis) -> bool:
    """A total of its own line (a full-year column, a total row): SUM(B5:M5) in N5."""
    if not cell.is_formula:
        return False
    for ref in cell.refs:
        if ref.is_cell or ref.book:
            continue
        if axis == "row" and ref.r1 == ref.r2 == cell.row and ref.c2 - ref.c1 >= 2:
            return True
        if axis == "col" and ref.c1 == ref.c2 == cell.col and ref.r2 - ref.r1 >= 2:
            return True
    return False


def _shape_with_ref(cell, run, pat) -> bool:
    """True when the typed-number finding already covers this break."""
    return True


def _pattern_finding(ctx, sh, axis, run, i, pat) -> None:
    r, c, cell = run[i]
    sib = next((x[2] for x in (run[i - 1:i] + run[i + 1:i + 2]) if x[2].pat == pat),
               next(x[2] for x in run if x[2].pat == pat))
    kind, detail = _diff(cell, sib)
    timing = False
    if kind == "offset" and detail:
        lab = ctx.lab(detail[0], detail[1]) if detail[0] else ""
        if _RATE.search(lab) or _DISCOUNT.search(lab) or _PERIOD.search(lab):
            timing = True
    if kind == "number":
        a, b = detail
        if {abs(a - b)} & {0.5} or 0.5 in (a, b):
            timing = True
    where = ctx.where(sh.name, r, c)
    other = addr(sib.row, sib.col)
    texts = {
        "range": ("A total sums a different range",
                  f"{where} sums a different range from {other} next to it",
                  "One period adds up a shorter or longer list, so its total is off."),
        "absolute": ("A $ sign differs from its neighbours",
                     f"{where} fixes a reference with $ where {other} does not (or the "
                     "other way round)",
                     "Copied across, it keeps pointing at one cell instead of its own period."),
        "offset": ("A formula points one cell off",
                   f"{where} points at a different cell from the pattern of {other}",
                   "It reads another period's or another line's number."),
        "number": ("A formula uses a different typed number",
                   f"{where} uses a different number from {other}",
                   "One period is calculated differently from the others."),
        "other": ("A formula breaks its row's pattern" if axis == "row"
                  else "A formula breaks its column's pattern",
                  f"{where} is built differently from {other} and the rest of the "
                  f"{'row' if axis == 'row' else 'column'}",
                  "The odd one out is usually a copy-paste slip or an override."),
    }
    title, what, why = texts.get(kind, texts["other"])
    check = "pattern_break"
    if timing:
        check = "timing"
        if kind == "number":
            title = "Mid-year timing is mixed across periods"
            why = "Some periods discount at mid-year and some at year end, so values jump."
        else:
            title = "A rate or period comes from the wrong year"
            why = "The cell uses another period's rate or timing, so this year is off."
    ctx.add(check, kind, "high", sh.name, [(r, c)], title, what, why,
            f"Copy the formula from {other} into {addr(r, c)} (check first that the "
            "difference is not on purpose).",
            group=(axis, r if axis == "row" else c),
            magnitude=abs(cell.value) if _isnum(cell.value) else 0.0)


def _diff(cell, sib):
    """How a formula differs from its neighbour: range / absolute / offset / number / other."""
    if cell.shape == sib.shape:
        a = [v for k, v in cell.tokens if k == "num"]
        b = [v for k, v in sib.tokens if k == "num"]
        for x, y in zip(a, b):
            if x != y:
                return "number", (x, y)
        return "other", None
    ra = [v for k, v in cell.tokens if k == "ref"]
    rb = [v for k, v in sib.tokens if k == "ref"]
    if len(ra) == len(rb):
        for x, y in zip(ra, rb):
            px, py = x.r1c1(cell.row, cell.col, cell.sheet), y.r1c1(sib.row, sib.col, sib.sheet)
            if px == py:
                continue
            if x.size != y.size and not x.is_cell:
                return "range", None
            if (x.ar1, x.ac1, x.ar2, x.ac2) != (y.ar1, y.ac1, y.ar2, y.ac2):
                return "absolute", None
            sheet = x.sheet if x.sheet is not None else cell.sheet
            return "offset", (sheet, x.r1)
    return "other", None


def _fmt(v) -> str:
    if isinstance(v, bool) or v is None:
        return str(v)
    if isinstance(v, (int, float)):
        if abs(v) >= 1000:
            return f"{v:,.0f}"
        if float(v).is_integer():
            return str(int(v))
        return f"{v:.4g}"
    return _clean_text(v, 30)


# 3: sums and subtotals ----------------------------------------------------------------------

_RANGE_FNS = {"SUM", "AVERAGE", "MEDIAN", "MIN", "MAX", "NPV", "SUMPRODUCT", "COUNT"}

def check_sums(ctx: _Ctx) -> None:
    m = ctx.m
    book = ctx.book
    for sh in book.sheets.values():
        hr = m.header_row.get(sh.name)
        for cell in sh.cells.values():
            if not cell.is_formula or cell.ast is None:
                continue
            # (a) a SUM whose range stops one short of the block right above / left of it
            for node in mc.walk(cell.ast):
                if node[0] != "fn" or node[1] not in _RANGE_FNS:
                    continue
                for a in node[2]:
                    if a[0] != "ref" or a[1].is_cell or a[1].book or a[1].whole:
                        continue
                    ref = a[1]
                    ts = m.target_sheet(ref, sh.name)
                    if ts != sh.name:
                        continue
                    left_out = None
                    if ref.c1 == ref.c2 and ref.c1 == cell.col and ref.r2 < cell.row - 1:
                        nxt = sh.cells.get((ref.r2 + 1, ref.c1))
                        between = [sh.cells.get((r, ref.c1)) for r in range(ref.r2 + 1, cell.row)]
                        last = sh.cells.get((ref.r2, ref.c1))
                        filled = all(b is not None and (b.is_formula or _isnum(b.value))
                                     for b in between)
                        if (nxt is not None and (_isnum(nxt.value) or nxt.is_formula)
                                and (filled or _alike(last, nxt))
                                and not _TOTAL.search(ctx.lab(sh.name, ref.r2 + 1))):
                            left_out = (ref.r2 + 1, ref.c1)
                    elif ref.r1 == ref.r2 and ref.r1 == cell.row and ref.c2 < cell.col - 1:
                        nxt = sh.cells.get((ref.r1, ref.c2 + 1))
                        between = [sh.cells.get((ref.r1, c)) for c in range(ref.c2 + 1, cell.col)]
                        if (nxt is not None and (_isnum(nxt.value) or nxt.is_formula)
                                and all(b is not None and (b.is_formula or _isnum(b.value))
                                        for b in between)):
                            left_out = (ref.r1, ref.c2 + 1)
                    elif ref.r1 == ref.r2 and ref.r1 != cell.row and not ref.ac2 \
                            and not (ref.ac1 and ref.c2 == cell.col):   # not a running total
                        last = sh.cells.get((ref.r1, ref.c2))
                        nxt = sh.cells.get((ref.r1, ref.c2 + 1))
                        if (last is not None and nxt is not None and last.is_formula
                                and nxt.is_formula and nxt.pat == last.pat
                                and not (ref.r1 == cell.row)):
                            left_out = (ref.r1, ref.c2 + 1)
                    if left_out and _summary_of(sh.cells.get(left_out), ref):
                        left_out = None     # Mean, Median, High, Low under one block
                    if left_out and hr != left_out[0]:
                        ctx.add("sum_range", "short", "high", sh.name, [(cell.row, cell.col)],
                                "A total leaves out a line",
                                f"{ctx.where(sh.name, cell.row, cell.col)} adds "
                                f"{addr(ref.r1, ref.c1)}:{addr(ref.r2, ref.c2)} but not "
                                f"__{addr(*left_out)}__ right after it",
                                "The total misses that line, and every figure built on it "
                                "is off by that amount.",
                                f"Extend the range to include {addr(*left_out)}.",
                                group=("row", cell.row), magnitude=_absval(sh.cells.get(left_out)))
            # (b) a subtotal counted twice
            terms = mc.signed_terms(cell.ast)
            if not terms or not all(t[1][0] in ("ref", "name") for t in terms):
                continue
            direct = []
            for sign, node in terms:
                ref = node[1] if node[0] == "ref" else book.name_ref(node[1])
                if not isinstance(ref, Ref):
                    continue
                ts = m.target_sheet(ref, sh.name)
                if ts is None:
                    continue
                for (r, c) in ref.cells() if ref.size <= 5000 else ():
                    if (r, c) in book.sheets[ts].cells:
                        direct.append((ts, r, c))
            if len(direct) < 2:
                continue
            seen = set()
            twice = None
            for k in direct:
                if k in seen:
                    twice = (k, k)
                    break
                seen.add(k)
            if twice is None:
                for k in direct:
                    sub = book.cell(*k)
                    if sub is None or not sub.is_formula or sub.ast is None:
                        continue
                    inner = set(m.prec.get(k, ()))
                    sub_terms = mc.signed_terms(sub.ast)
                    if not all(t[1][0] in ("ref", "name") for t in sub_terms):
                        continue
                    common = inner & (seen - {k})
                    common = {p for p in common
                              if _counts_twice(cell, k, sub, p, terms, sub_terms, m)}
                    if len(common) >= 1 and len(inner) >= 2:
                        twice = (k, next(iter(common)))
                        break
            if twice:
                k, part = twice
                ctx.add("sum_range", "double", "high", sh.name, [(cell.row, cell.col)],
                        "A total counts some lines twice",
                        f"{ctx.where(sh.name, cell.row, cell.col)} adds "
                        f"__{_ref_name(k, sh.name)}__, which already includes "
                        f"{_ref_name(part, sh.name)}" if k != part else
                        f"{ctx.where(sh.name, cell.row, cell.col)} adds "
                        f"__{_ref_name(k, sh.name)}__ twice",
                        "Double counting inflates the total and everything after it.",
                        "Add either the subtotal or its parts, not both.",
                        group=("row", cell.row), magnitude=_absval(cell))
        # (c) a total line that does not equal the lines above it
        for (r, c), cell in sh.cells.items():
            lab = ctx.lab(sh.name, r)
            if not _TOTAL.search(lab) or not _isnum(cell.value):
                continue
            if cell.is_formula and any(_TOTAL.search(ctx.lab(p[0], p[1]))
                                       for p in m.prec.get(cell.key, ())):
                continue            # a total of totals
            parts = []
            rr = r - 1
            while rr >= 1:
                p = sh.cells.get((rr, c))
                if p is None or not _isnum(p.value) or _TOTAL.search(ctx.lab(sh.name, rr)) \
                        or rr == hr:
                    break
                parts.append(p)
                rr -= 1
            if len(parts) < 2:
                continue
            total = sum(float(p.value) for p in parts)
            if cell.is_formula and set(m.prec.get(cell.key, ())) >= {p.key for p in parts}:
                continue            # it adds all the parts (maybe more): (b) covers extras
            if _close(total, float(cell.value)):
                continue
            # "Revenue, COGS, SG&A, Total costs": the lines of a cost, debt or asset total
            # stop where an income line stands above them.
            if not _INCOME_LINE.search(lab):
                own = []
                for p in parts:
                    if _INCOME_LINE.search(ctx.lab(sh.name, p.row)):
                        break
                    own.append(p)
                if len(own) < len(parts):
                    if len(own) < 2 or _close(sum(float(p.value) for p in own),
                                              float(cell.value)) or (
                            cell.is_formula and set(m.prec.get(cell.key, ()))
                            >= {p.key for p in own}):
                        continue
            ctx.add("sum_range", "mismatch", "high", sh.name, [(r, c)],
                    "A subtotal does not equal its lines",
                    f"{ctx.where(sh.name, r, c)} shows **{_fmt(cell.value)}** but the "
                    f"{len(parts)} lines above add to **{_fmt(total)}**",
                    "A subtotal that is not the sum of its parts carries a wrong number "
                    "into everything below it.",
                    f"Make {addr(r, c)} a SUM of the lines above it.",
                    group=("row", r), magnitude=abs(total - float(cell.value)))


_INCOME_LINE = re.compile(r"\b(revenues?|sales|turnover|profit|income|ebit(da)?|pbt|pat|"
                          r"earnings|margin)\b", re.I)


def _summary_of(nxt, ref) -> bool:
    """Is the cell after a range itself worked out from that range (a mean or a median
    under the block), and so not a line the range forgot?"""
    if nxt is None or not nxt.is_formula:
        return False
    return any(not r.is_cell and not r.book and r.r1 <= ref.r2 <= r.r2
               and r.c1 <= ref.c2 <= r.c2 and (r.r1, r.c1) == (ref.r1, ref.c1)
               for r in nxt.refs)


def _counts_twice(cell, k, sub, part, terms, sub_terms, m) -> bool:
    """`cell` adds k and part, and k itself holds part. Really counted twice? Not when the
    signs cancel (a plug: sponsor equity = uses - debt, then debt + equity), and not in a
    roll-forward, where last period's balance took the same fixed step (debt = last
    year's debt - $repayment)."""
    if sub.sheet == cell.sheet and sub.pat is not None and sub.pat == cell.pat:
        return False

    def sign(ts, own, key):
        for sg, node in ts:
            ref = node[1] if node[0] == "ref" else m.book.name_ref(node[1])
            if isinstance(ref, Ref) and m.target_sheet(ref, own) == key[0] \
                    and ref.r1 <= key[1] <= ref.r2 and ref.c1 <= key[2] <= ref.c2:
                return sg
        return 0
    return sign(terms, cell.sheet, k) * sign(sub_terms, sub.sheet, part) \
        == sign(terms, cell.sheet, part)


def _alike(a, b) -> bool:
    """Two cells of one table: the same formula pattern, or both typed numbers."""
    if a is None or b is None:
        return False
    if a.is_formula and b.is_formula:
        return a.pat is not None and a.pat == b.pat
    return a.is_const_num and b.is_const_num


def _ref_name(k, own) -> str:
    s, r, c = k
    return addr(r, c) if s == own else f"{s}!{addr(r, c)}"


def _absval(cell) -> float:
    return abs(float(cell.value)) if cell is not None and _isnum(cell.value) else 0.0


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(0.005, 1e-7 * max(abs(a), abs(b)))


# 5: circles ---------------------------------------------------------------------------------

def check_circles(ctx: _Ctx) -> None:
    m = ctx.m
    for comp in m.cycles:
        comp_set = set(comp)
        switched = False
        for k in comp:
            cell = m.book.cell(*k)
            if cell is None or cell.ast is None:
                continue
            for node in mc.walk(cell.ast):
                if node[0] == "fn" and node[1] in ("IF", "IFERROR") and node[2]:
                    for sub in mc.walk(node[2][0]):
                        if sub[0] in ("ref", "name"):
                            ref = sub[1] if sub[0] == "ref" else m.book.name_ref(sub[1])
                            if isinstance(ref, Ref) and ref.is_cell:
                                ts = m.target_sheet(ref, k[0])
                                if ts and (ts, ref.r1, ref.c1) not in comp_set:
                                    lab = ctx.lab(ts, ref.r1) + " " + \
                                        m.col_label.get((ts, ref.c1), "")
                                    if _SWITCH.search(lab) or (isinstance(sub[1], str)
                                                               and _SWITCH.search(sub[1])):
                                        switched = True
                            elif sub[0] == "name" and _SWITCH.search(sub[1]):
                                switched = True
        if switched:
            continue
        labels = " ".join(ctx.lab(k[0], k[1]) for k in comp)
        deliberate = bool(_LOOP_WORDS.search(labels))
        sheets = defaultdict(list)
        for k in comp:
            sheets[k[0]].append((k[1], k[2]))
        sheet = max(sheets, key=lambda s: len(sheets[s]))
        names = ", ".join(_ref_name(k, sheet) for k in sorted(comp)[:6])
        more = f" and {len(comp) - 6} more" if len(comp) > 6 else ""
        if deliberate:
            ctx.add("circular", "no_switch", "medium", sheet, sorted(sheets[sheet]),
                    "A circular reference has no switch",
                    f"These cells feed each other: __{names}__{more} (interest or debt "
                    "on an average balance)",
                    "Without a switch, one #REF! or #DIV/0! in the circle spreads through "
                    "the model and cannot be cleared; Excel also hides real circles behind "
                    "it.",
                    "Add a 1/0 circularity switch and wrap the interest line in "
                    "IF(switch=1, ..., 0).", group=("cycle", min(comp)))
        else:
            ctx.add("circular", "accidental", "high", sheet, sorted(sheets[sheet]),
                    "Cells refer to themselves in a circle",
                    f"These cells feed each other: __{names}__{more}",
                    "An accidental circle gives numbers that depend on Excel's iteration "
                    "setting, or no numbers at all.",
                    "Follow the circle and break the link that should point elsewhere.",
                    group=("cycle", min(comp)))


# 6: balance checks --------------------------------------------------------------------------

def _rows_matching(ctx, rx, *, sheets=None, exclude=None):
    out = []
    for (s, r), lab in ctx.m.row_label.items():
        if sheets is not None and s not in sheets:
            continue
        if rx.search(lab) and not (exclude and exclude.search(lab)):
            out.append((s, r))
    return sorted(out, key=lambda t: (list(ctx.book.sheets).index(t[0]), t[1]))


def _series(ctx, s, r) -> dict:
    """col -> value for the numbers in a row."""
    sh = ctx.book.sheets[s]
    return {c: float(cell.value) for (rr, c), cell in sh.cells.items()
            if rr == r and _isnum(cell.value)}


def _period_map(ctx, s1, s2) -> dict:
    """col in s1 -> col in s2 for the same period (by the header text, else same col)."""
    h1, h2 = ctx.m.header_row.get(s1), ctx.m.header_row.get(s2)
    if s1 == s2 or h1 is None or h2 is None:
        return {}
    by_text = {}
    for (r, c), cell in ctx.book.sheets[s2].cells.items():
        if r == h2 and cell.value is not None:
            by_text[str(cell.value).strip().lower()] = c
    out = {}
    for (r, c), cell in ctx.book.sheets[s1].cells.items():
        if r == h1 and cell.value is not None:
            t = str(cell.value).strip().lower()
            if t in by_text:
                out[c] = by_text[t]
    return out


def _liab_equity(lab: str) -> bool:
    low = lab.lower()
    return ("liabilit" in low and "equit" in low and "ratio" not in low
            and " to " not in low and "/" not in low)


def check_balance(ctx: _Ctx) -> None:
    m = ctx.m
    # total assets against total liabilities and equity, in each period
    assets = _rows_matching(ctx, _TOTAL_ASSETS)
    le = [(s, r) for (s, r), lab in m.row_label.items() if _liab_equity(lab)
          and re.search(r"total|\+|&|and", lab, re.I)]
    for (s, ra) in assets:
        cand = [x for x in le if x[0] == s] or le
        if not cand:
            continue
        s2, rl = cand[0]
        a = _series(ctx, s, ra)
        b = _series(ctx, s2, rl)
        pm = _period_map(ctx, s, s2)
        bad = []
        for c, va in a.items():
            cb = pm.get(c, c)
            if cb in b and not _close(va, b[cb]):
                bad.append((c, va - b[cb]))
        if bad:
            cells = [(ra, c) for c, _ in bad]
            pers = ", ".join(m.period(s, c) or col_letter(c) for c, _ in bad[:4])
            worst = max(bad, key=lambda t: abs(t[1]))
            ctx.add("balance", "bs", "high", s, cells,
                    "The balance sheet does not balance",
                    f"Total assets {addr(ra, bad[0][0])} differ from liabilities and "
                    f"equity in **{len(bad)} period(s)** ({pers}); the gap is up to "
                    f"**{_fmt(abs(worst[1]))}**",
                    "An unbalanced sheet means a flow is missing or counted twice; every "
                    "later year inherits the gap.",
                    "Find the first period that breaks and trace the line that changed "
                    "there (often cash, retained earnings or debt).",
                    group=("bs", s), magnitude=abs(worst[1]),
                    extra=[(s2, rl, cb) for cb in (pm.get(c, c) for c, _ in bad)])
    # cash at the end of the cash flow statement against cash on the balance sheet
    ends = _rows_matching(ctx, _CASH_END)
    cash_bs = _rows_matching(ctx, _CASH_BS)
    for (s, re_) in ends:
        target = next(((s2, r2) for s2, r2 in cash_bs if (s2, r2) != (s, re_)), None)
        if target is None:
            continue
        s2, r2 = target
        a, b = _series(ctx, s, re_), _series(ctx, s2, r2)
        pm = _period_map(ctx, s, s2)
        bad = [(c, va - b[pm.get(c, c)]) for c, va in a.items()
               if pm.get(c, c) in b and not _close(va, b[pm.get(c, c)])]
        if bad and len(bad) < len(a) or (bad and len(a) >= 1 and _ties_elsewhere(a, b, pm)):
            worst = max(bad, key=lambda t: abs(t[1]))
            ctx.add("balance", "cash", "high", s, [(re_, c) for c, _ in bad],
                    "Ending cash does not match the balance sheet",
                    f"Cash at the end {ctx.where(s, re_, bad[0][0])} differs from balance "
                    f"sheet cash by up to **{_fmt(abs(worst[1]))}**",
                    "The cash flow statement and the balance sheet must tell the same "
                    "story; a gap means a flow is missing.",
                    "Link balance sheet cash to the cash flow's ending cash and find the "
                    "missing flow.", group=("cash", s), magnitude=abs(worst[1]))
        elif bad and len(bad) == len(a) and len(a) >= 2:
            worst = max(bad, key=lambda t: abs(t[1]))
            ctx.add("balance", "cash", "high", s, [(re_, c) for c, _ in bad],
                    "Ending cash does not match the balance sheet",
                    f"Cash at the end differs from balance sheet cash in every period "
                    f"(up to **{_fmt(abs(worst[1]))}**)",
                    "The cash flow statement and the balance sheet must tell the same "
                    "story.", "Link balance sheet cash to the cash flow's ending cash.",
                    group=("cash", s), magnitude=abs(worst[1]))
    # retained earnings roll forward
    for (s, rr) in _rows_matching(ctx, _RETAINED):
        ni = _rows_matching(ctx, _NET_INCOME)
        if not ni:
            continue
        sn, rn = ni[0]
        divs = [x for x in _rows_matching(ctx, _DIVIDEND)
                if not _RATE.search(m.label(*x)) and not _NOT_RATE.search(m.label(*x))]
        re_s = _series(ctx, s, rr)
        ni_s = _series(ctx, sn, rn)
        pm = _period_map(ctx, s, sn)
        dv_s, pmd = {}, {}
        if divs:
            sd, rd = divs[0]
            dv_s = _series(ctx, sd, rd)
            pmd = _period_map(ctx, s, sd)
        cols = sorted(re_s)
        ok, bad = 0, []
        for prev, cur in zip(cols, cols[1:]):
            if cur - prev != 1:
                continue
            n = ni_s.get(pm.get(cur, cur))
            if n is None:
                continue
            d = abs(dv_s.get(pmd.get(cur, cur), 0.0))
            want = re_s[prev] + n - d
            if _close(want, re_s[cur]):
                ok += 1
            else:
                bad.append((cur, re_s[cur] - want))
        if bad and ok >= 1:
            worst = max(bad, key=lambda t: abs(t[1]))
            ctx.add("balance", "re", "high", s, [(rr, c) for c, _ in bad],
                    "Retained earnings do not roll forward",
                    f"{ctx.where(s, rr, bad[0][0])} is not last year's retained earnings "
                    f"plus net income less dividends (off by **{_fmt(abs(worst[1]))}**)",
                    "Profit that does not reach equity breaks the balance sheet link "
                    "between the statements.",
                    "Use: last year's retained earnings + net income - dividends.",
                    group=("re", s), magnitude=abs(worst[1]))
    # check cells that are not zero
    for (s, r), lab in m.row_label.items():
        if not _CHECK.search(lab):
            continue
        sh = ctx.book.sheets[s]
        bad = [(c, cell.value) for (rr, c), cell in sh.cells.items() if rr == r and (
            (_isnum(cell.value) and abs(cell.value) > 0.005) or cell.value is False)]
        if bad:
            ctx.add("balance", "check", "high", s, [(r, c) for c, _ in bad],
                    "A check cell is not zero",
                    f"The check in row {r} ({_clean_text(lab, 40)}) shows "
                    f"**{_fmt(bad[0][1])}** in {len(bad)} period(s)",
                    "A check that is not zero means the model does not tie somewhere.",
                    "Fix what the check compares until it reads zero everywhere.",
                    group=("row", r), magnitude=max(abs(v) if _isnum(v) else 1.0
                                                    for _, v in bad))


def _ties_elsewhere(a, b, pm) -> bool:
    return any(pm.get(c, c) in b and _close(va, b[pm.get(c, c)]) for c, va in a.items())


# 7: signs and units -------------------------------------------------------------------------

def _over_100(book: "Book", sheet: str, r: int, c: int) -> bool:
    """True when some formula divides this cell by 100 (a rate kept as a whole number)."""
    a = addr(r, c)
    plain = re.compile(r"(?<![A-Z$])\$?" + re.escape(re.sub(r"\d", "", a)) + r"\$?"
                       + re.escape(re.sub(r"[A-Z]", "", a)) + r"\s*/\s*100(?![0-9.])",
                       re.I)
    for sh in book.sheets.values():
        for cell in sh.cells.values():
            f = cell.formula
            if not f or "100" not in f:
                continue
            if sh.name != sheet and sheet.lower() not in f.lower():
                continue
            if plain.search(f.replace("'", "")):
                return True
    return False


def check_signs_units(ctx: _Ctx) -> None:
    m = ctx.m
    book = ctx.book
    # (a) a cost added where its block subtracts costs
    uses = []          # (cell key, ref key, product of term sign and value sign)
    for sh in book.sheets.values():
        for cell in sh.cells.values():
            if not cell.is_formula or cell.ast is None:
                continue
            lab = ctx.lab(sh.name, cell.row)
            if not _PROFIT.search(lab) or _NOT_PROFIT.search(lab):
                continue
            cash_row = bool(_CASHFLOW_ROW.search(lab))
            for sign, node in mc.signed_terms(cell.ast):
                if node[0] != "ref" or not node[1].is_cell:
                    continue
                ts = m.target_sheet(node[1], sh.name)
                if ts is None:
                    continue
                tl = ctx.lab(ts, node[1].r1)
                if not _COST.search(tl) or _NOT_PROFIT.search(tl):
                    continue
                if cash_row and _ADD_BACK.search(tl):
                    continue
                t = book.cell(ts, node[1].r1, node[1].c1)
                if t is None or not _isnum(t.value) or t.value == 0:
                    continue
                uses.append((cell, (ts, node[1].r1, node[1].c1), sign * (1 if t.value > 0 else -1)))
    if len(uses) >= 4:
        neg = sum(1 for u in uses if u[2] < 0)
        convention = -1 if neg >= 0.75 * len(uses) else (1 if neg <= 0.25 * len(uses) else 0)
        if convention:
            for cell, tk, prod in uses:
                if prod == convention:
                    continue
                verb = "adds" if convention < 0 else "subtracts"
                ctx.add("sign_units", "cost_sign", "high", cell.sheet, [(cell.row, cell.col)],
                        "A cost has the wrong sign",
                        f"{ctx.where(cell.sheet, cell.row, cell.col)} {verb} "
                        f"__{_ref_name(tk, cell.sheet)}__ "
                        f"({_clean_text(ctx.lab(tk[0], tk[1]), 30)})",
                        "Elsewhere in the model costs are taken off; here one is the other "
                        "way, so profit is overstated by twice that cost.",
                        "Flip the sign of that term.", group=("row", cell.row),
                        magnitude=abs(cell.value) if _isnum(cell.value) else 0.0)
    for sh in book.sheets.values():
        hr = m.header_row.get(sh.name)
        # (b) rates typed as whole numbers, margins over 100%
        rows = defaultdict(list)
        for (r, c), cell in sh.cells.items():
            if _isnum(cell.value) and r != hr:
                rows[r].append((c, cell))
        for r, items in rows.items():
            lab = ctx.lab(sh.name, r)
            if not lab:
                continue
            if _RATE.search(lab) and not _NOT_RATE.search(lab) and not _MARGIN.search(lab) \
                    or (_MARGIN.search(lab) and not _NOT_RATE.search(lab)):
                consts = [(c, cell) for c, cell in items if cell.is_const_num]
                small = [x for x in consts if abs(x[1].value) <= 1]
                for c, cell in consts:
                    v = abs(float(cell.value))
                    if 1 < v <= 100 and (len(small) >= 1 or len(consts) == 1) \
                            and not _over_100(book, sh.name, r, c):
                        ctx.add("sign_units", "whole_pct", "high", sh.name, [(r, c)],
                                "A rate looks typed as a whole number",
                                f"{ctx.where(sh.name, r, c)} is **{_fmt(cell.value)}**; "
                                f"as a rate that is {_fmt(cell.value * 100)}%",
                                "Excel reads 8 as 800%, not 8%; every figure that uses it "
                                "is wildly off.",
                                f"Type **{_fmt(cell.value)}%** (or {_fmt(cell.value / 100)}).",
                                group=("row", r), magnitude=v)
            if _MARGIN.search(lab) and not _NOT_RATE.search(lab):
                for c, cell in items:
                    if cell.is_formula and abs(float(cell.value)) > 1.0001:
                        ctx.add("sign_units", "over_100", "medium", sh.name, [(r, c)],
                                "A margin is over 100%",
                                f"{ctx.where(sh.name, r, c)} works out to "
                                f"**{_fmt(cell.value * 100)}%**",
                                "A margin above 100% usually means a wrong divisor or units.",
                                "Check what the formula divides by.", group=("row", r),
                                magnitude=abs(cell.value))
        # (c) one value a thousand or a lakh times its neighbours
        for axis in ("row", "col"):
            lines = defaultdict(list)
            for (r, c), cell in sh.cells.items():
                if cell.is_const_num and cell.value and r != hr:
                    lines[r if axis == "row" else c].append((r, c, cell))
            for key, items in lines.items():
                if len(items) < 4:
                    continue
                # a line of like numbers: a row through the periods, or a titled column
                if axis == "row" and hr is None:
                    continue
                if axis == "col" and (hr is not None or not m.col_label.get((sh.name, key))):
                    continue
                for i, (r, c, cell) in enumerate(items):
                    others = [abs(float(x[2].value)) for j, x in enumerate(items) if j != i]
                    med = statistics.median(others)
                    if med <= 0:
                        continue
                    top = abs(float(cell.value)) / med
                    if not (math.isfinite(top) and top > 0):
                        continue        # zero, infinite or underflowed: no ratio to judge
                    ratio = math.log10(top)
                    spread = max(abs(math.log10(o / med)) for o in others
                                 if o > 0 and math.isfinite(o / med) and o / med > 0)
                    hit = None
                    if abs(ratio) >= 2.4:
                        hit = min((3.0, 5.0, 6.0), key=lambda f: abs(abs(ratio) - f))
                        hit = hit if ratio > 0 else -hit
                        others_max = max(others)
                        others_min = min(o for o in others if o > 0)
                        v = abs(float(cell.value))
                        if not (v > 100 * others_max or v * 100 < others_min):
                            hit = None
                    if hit is not None and spread < 1.0:
                        unit = {3: "thousand", 5: "lakh", 6: "million"}[int(abs(hit))]
                        ctx.add("sign_units", "units", "high", sh.name, [(r, c)],
                                "One number is in different units",
                                f"{ctx.where(sh.name, r, c)} is about **a {unit} times** "
                                f"{'its neighbours' if hit > 0 else 'smaller than its neighbours'}"
                                f" (**{_fmt(cell.value)}**)",
                                "Mixing units (thousands with units, or lakh) blows up "
                                "totals and growth rates.",
                                "Type it in the same units as the rest of the "
                                f"{'row' if axis == 'row' else 'column'}.",
                                group=(axis, r if axis == "row" else c),
                                magnitude=abs(cell.value))
    # (d) dates used as numbers
    for sh in book.sheets.values():
        hr = m.header_row.get(sh.name)
        for cell in sh.cells.values():
            if not cell.is_formula or cell.ast is None:
                continue
            for node in mc.walk(cell.ast):
                if node[0] != "bin" or node[1] not in ("*", "/", "^"):
                    continue
                for side in (node[2], node[3]):
                    if side[0] != "ref" or not side[1].is_cell:
                        continue
                    ts = m.target_sheet(side[1], sh.name)
                    t = ctx.book.cell(ts, side[1].r1, side[1].c1) if ts else None
                    if t is None:
                        continue
                    is_date = isinstance(t.value, (datetime, date))
                    is_year = (ts == sh.name and side[1].r1 == hr and _isnum(t.value)
                               and 1990 <= t.value <= 2100)
                    if is_date or is_year:
                        ctx.add("sign_units", "date_number", "high", sh.name,
                                [(cell.row, cell.col)],
                                "A date or year is used as a number",
                                f"{ctx.where(sh.name, cell.row, cell.col)} multiplies or "
                                f"divides by __{_ref_name((ts, side[1].r1, side[1].c1), sh.name)}__,"
                                f" which is a {'date' if is_date else 'year'}",
                                "A date is a day count (about 46,000) and a year is about "
                                "2,000; using it as an amount or a period gives nonsense.",
                                "Point at the period number (1, 2, 3...) or the amount "
                                "instead.", group=("row", cell.row))
                        break


# 8: references ------------------------------------------------------------------------------

_BLANK_OK = {"SUM", "COUNT", "COUNTA", "COUNTBLANK", "ISBLANK", "IFERROR", "AVERAGE",
             "MIN", "MAX", "SUMPRODUCT", "NPV", "IRR", "XNPV", "XIRR", "INDEX", "MATCH",
             "VLOOKUP", "HLOOKUP", "XLOOKUP", "SUMIF", "SUMIFS", "COUNTIF", "COUNTIFS",
             "IF", "CHOOSE", "OFFSET", "ROWS", "COLUMNS", "AND", "OR", "N"}


def _arith_refs(ast):
    """Single-cell references used directly in arithmetic (+ - * / ^, a sign, a %),
    not inside a function that copes with blanks or text."""
    out = []
    stack = [(ast, False)]
    while stack:
        n, shielded = stack.pop()
        k = n[0]
        if k == "ref":
            if not shielded:
                out.append(n[1])
        elif k == "bin":
            sh = shielded or n[1] in ("&", "=", "<>", "<", ">", "<=", ">=")
            stack.append((n[2], sh))
            stack.append((n[3], sh))
        elif k in ("neg", "pos", "pct"):
            stack.append((n[1], shielded))
        elif k == "fn":
            for a in n[2]:
                stack.append((a, shielded or n[1] in _BLANK_OK or n[1] not in
                              ("ABS", "ROUND", "ROUNDUP", "ROUNDDOWN", "POWER", "EXP",
                               "LN", "SQRT")))
    return [r for r in out if r.is_cell]


def check_references(ctx: _Ctx) -> None:
    m = ctx.m
    book = ctx.book
    err_cells = []
    for sh in book.sheets.values():
        for cell in sh.cells.values():
            if is_error(cell.value) or (cell.is_formula and "#REF!" in cell.formula):
                err_cells.append(cell)
            if not cell.is_formula:
                continue
            if cell.bad:
                continue
            # another workbook
            if any(r.book for r in cell.refs) or re.search(r"\[\d+\]", cell.formula):
                ctx.add("bad_reference", "external", "medium", sh.name, [(cell.row, cell.col)],
                        "A formula links to another file",
                        f"{ctx.where(sh.name, cell.row, cell.col)} reads a cell in another "
                        "workbook",
                        "Links break when the file moves or is emailed, and the number "
                        "silently goes stale.",
                        "Copy the value in as a labelled input, or bring the sheet in.",
                        group=("sheet", sh.name))
                continue
            for ref in cell.refs:
                ts = m.target_sheet(ref, sh.name)
                if ts is None:
                    continue
                tsh = book.sheets[ts]
                if ts != sh.name and tsh.hidden:
                    ctx.add("bad_reference", "hidden_sheet", "low", sh.name,
                            [(cell.row, cell.col)], "A formula reads a hidden sheet",
                            f"{ctx.where(sh.name, cell.row, cell.col)} reads the hidden "
                            f"sheet __{_clean_text(ts, 30)}__",
                            "Numbers that come from a hidden sheet are easy to miss when "
                            "checking.", "Unhide the sheet or move the input where it shows.",
                            group=("sheet", sh.name))
                    break
                if ref.is_cell and (ref.r1 in tsh.hidden_rows or ref.c1 in tsh.hidden_cols):
                    ctx.add("bad_reference", "hidden_row", "medium", sh.name,
                            [(cell.row, cell.col)], "A formula reads a hidden row",
                            f"{ctx.where(sh.name, cell.row, cell.col)} reads "
                            f"__{_ref_name((ts, ref.r1, ref.c1), sh.name)}__, which is hidden",
                            "A hidden number drives a visible result; reviewers will not "
                            "see it.", "Unhide the row or move the number into view.",
                            group=("row", cell.row))
                    break
            for ref in _arith_refs(cell.ast):
                ts = m.target_sheet(ref, sh.name)
                if ts is None:
                    continue
                t = book.cell(ts, ref.r1, ref.c1)
                if t is None:
                    ctx.add("bad_reference", "blank", "medium", sh.name,
                            [(cell.row, cell.col)], "A formula reads an empty cell",
                            f"{ctx.where(sh.name, cell.row, cell.col)} uses "
                            f"__{_ref_name((ts, ref.r1, ref.c1), sh.name)}__, which is empty",
                            "An empty cell counts as zero; usually the reference has "
                            "slipped by a row or column.",
                            "Point it at the cell that holds the number.",
                            group=("row", cell.row))
                    break
                if t.is_text:
                    ctx.add("bad_reference", "text", "high", sh.name,
                            [(cell.row, cell.col)], "A formula does arithmetic on text",
                            f"{ctx.where(sh.name, cell.row, cell.col)} uses "
                            f"__{_ref_name((ts, ref.r1, ref.c1), sh.name)}__, which holds text",
                            "Text in a sum gives #VALUE! or is skipped, so the number is "
                            "wrong or missing.", "Point it at the number, not its label.",
                            group=("row", cell.row))
                    break
            names = {n[1] for n in mc.walk(cell.ast) if n[0] == "fn"}
            vol = names & mc.VOLATILE
            if vol:
                ctx.add("bad_reference", "volatile", "low", sh.name, [(cell.row, cell.col)],
                        "A formula uses a volatile function",
                        f"{ctx.where(sh.name, cell.row, cell.col)} uses "
                        f"**{', '.join(sorted(vol))}**",
                        "Volatile functions recalculate on every change, slow big models "
                        "and (OFFSET, INDIRECT) hide where numbers come from.",
                        "Use INDEX or a direct reference instead.",
                        group=("sheet", sh.name))
            depth = mc.if_depth(cell.ast)
            if depth >= 4:
                ctx.add("bad_reference", "nested_if", "low", sh.name, [(cell.row, cell.col)],
                        "A formula nests many IFs",
                        f"{ctx.where(sh.name, cell.row, cell.col)} has **{depth}** IFs "
                        "inside each other",
                        "Deep IFs are hard to check and easy to get wrong in one branch.",
                        "Use a lookup table with INDEX/MATCH or IFS.",
                        group=("sheet", sh.name))
    # errors: report the cells where they start, with how many cells they spread to
    errs = {c.key for c in err_cells}
    for cell in err_cells:
        if any(p in errs for p in m.prec.get(cell.key, ())):
            continue        # it only passes on an error from elsewhere
        n = m.dependents_count([cell.key])
        e = cell.value if is_error(cell.value) else "#REF!"
        ctx.add("bad_reference", "error", "high", cell.sheet, [(cell.row, cell.col)],
                f"A {e} error starts here",
                f"{ctx.where(cell.sheet, cell.row, cell.col)} shows **{e}**"
                + (f"; **{n}** cells depend on it" if n else ""),
                "An error spreads to everything that uses the cell, up to the valuation.",
                "Fix the cause here; the cells after it will clear.",
                group=("row", cell.row))


# 9: timing ----------------------------------------------------------------------------------

def _starts_at_year_0(sh, ref) -> bool:
    """Do the periods beside a range of cash flows (above a row, left of a column) read
    0, 1, 2 from its first cell on?"""
    if ref.is_cell or ref.whole or ref.book:
        return False
    if ref.r1 == ref.r2 and ref.c2 - ref.c1 >= 2:
        lines = [[(r, ref.c1 + i) for i in range(3)] for r in range(1, ref.r1)]
    elif ref.c1 == ref.c2 and ref.r2 - ref.r1 >= 2:
        lines = [[(ref.r1 + i, c) for i in range(3)] for c in range(1, ref.c1)]
    else:
        return False
    for line in lines:
        got = [sh.cells.get(k) for k in line]
        if all(x is not None and _isnum(x.value) for x in got) \
                and [x.value for x in got] == [0, 1, 2]:
            return True
    return False


def _grid_corner(lab: str) -> bool:
    """The corner label of a sensitivity table: "WACC / g", "WACC vs growth", but not
    "Discount rate / WACC", which names one number twice."""
    if _GRID.search(lab):
        return True
    parts = _AXES.split(lab)
    return len(parts) > 1 and any(_WACC.search(p) for p in parts) \
        and any(not _WACC.search(p) for p in parts)


def check_timing(ctx: _Ctx) -> None:
    m = ctx.m
    book = ctx.book
    # (a) a rate taken from another period's column
    for sh in book.sheets.values():
        hr = m.header_row.get(sh.name)
        if hr is None:
            continue
        for cell in sh.cells.values():
            if not cell.is_formula or cell.ast is None:
                continue
            if m.period(sh.name, cell.col) == "":
                continue
            for ref in cell.refs:
                if not ref.is_cell or ref.ac1 or ref.book:
                    continue
                ts = m.target_sheet(ref, sh.name)
                if ts != sh.name or ref.c1 == cell.col:
                    continue
                lab = ctx.lab(ts, ref.r1)
                rate = (_RATE.search(lab) and not _NOT_RATE.search(lab)) or \
                    _DISCOUNT.search(lab) or _PERIOD.search(lab)
                if not rate:
                    continue
                if ref.r1 == cell.row:
                    continue        # its own row (a growth chain)
                own = book.cell(ts, ref.r1, cell.col)
                if own is None or not _isnum(own.value):
                    continue
                row_vals = sum(1 for (r, c), x in book.sheets[ts].cells.items()
                               if r == ref.r1 and _isnum(x.value))
                if row_vals < 3:
                    continue
                own_row = sum(1 for (r, c), x in sh.cells.items()
                              if r == cell.row and x.is_formula and m.period(sh.name, c))
                if own_row < 3:
                    continue        # a one-off summary cell, not a row of periods
                d = ref.c1 - cell.col
                ctx.add("timing", "off_period", "high", sh.name, [(cell.row, cell.col)],
                        "A rate comes from the wrong year",
                        f"{ctx.where(sh.name, cell.row, cell.col)} uses "
                        f"__{addr(ref.r1, ref.c1)}__ ({_clean_text(lab, 30)}, "
                        f"{abs(d)} column{'s' if abs(d) > 1 else ''} "
                        f"{'earlier' if d < 0 else 'later'}) although this year's "
                        f"{addr(ref.r1, cell.col)} exists",
                        "Each year should use its own rate or period; an offset shifts "
                        "the whole forecast or the discounting.",
                        f"Point it at {addr(ref.r1, cell.col)}.", group=("row", cell.row))
                break
        # (b) typed periods mixing mid-year (x.5) and year-end (whole) timing
        rows = defaultdict(list)
        for (r, c), cell in sh.cells.items():
            if cell.is_const_num and r != hr:
                rows[r].append((c, cell))
        for r, items in rows.items():
            if len(items) < 3 or not _PERIOD.search(ctx.lab(sh.name, r)):
                continue
            half = [x for x in items if abs(float(x[1].value) % 1 - 0.5) < 1e-9]
            whole = [x for x in items if float(x[1].value).is_integer()]
            if half and whole:
                odd = half if len(half) < len(whole) else whole
                ctx.add("timing", "mid_year", "high", sh.name, [(r, c) for c, _ in odd],
                        "Mid-year timing is mixed across periods",
                        f"The periods in row {r} mix half years and whole years "
                        f"(__{addr(r, odd[0][0])}__ is **{_fmt(odd[0][1].value)}**)",
                        "Some years are discounted at mid-year and some at year end, so the "
                        "present values jump.",
                        "Use one convention in every column.", group=("row", r))
    # (c) terminal growth at or above the discount rate
    # "WACC / g" and the like head a sensitivity table: the numbers beside it are its axis.
    gs = [(s, r) for (s, r), lab in m.row_label.items()
          if _TERM_G.search(lab) and not _grid_corner(lab)]
    ws = [(s, r) for (s, r), lab in m.row_label.items()
          if _WACC.search(lab) and not _DISCOUNT.search(lab) and not _grid_corner(lab)]
    for (sg, rg) in gs:
        g = _series(ctx, sg, rg)
        if not g:
            continue
        for (sw, rw) in ws:
            w = _series(ctx, sw, rw)
            if not w:
                continue
            gv = next(iter(g.values()))
            wv = next(iter(w.values()))
            gc = next(iter(g))
            if gv >= wv - 1e-12 and wv < 1.0 and gv < 1.0:
                ctx.add("timing", "tv_growth", "high", sg, [(rg, gc)],
                        "Terminal growth is at or above the discount rate",
                        f"Terminal growth {ctx.where(sg, rg, gc)} is **{_fmt(gv * 100)}%** "
                        f"against a discount rate of **{_fmt(wv * 100)}%**",
                        "The Gordon formula needs growth below the discount rate; at or "
                        "above it the terminal value is infinite or negative.",
                        "Lower terminal growth (usually to long-run inflation or GDP "
                        "growth) or check the discount rate.", group=("tv", sg),
                        magnitude=1e9)
                break
    # NPV() over a range that starts at year 0: Excel discounts its first cell by a year
    for sh in book.sheets.values():
        for cell in sh.cells.values():
            if not cell.is_formula or cell.ast is None or "NPV" not in cell.formula.upper():
                continue
            if any(n[0] == "bin" and n[1] in ("*", "/") and any(
                    x[0] == "fn" and x[1] == "NPV" for x in n[2:4]) for n in mc.walk(cell.ast)):
                continue            # =NPV(r, all years)*(1+r) puts it right
            for node in mc.walk(cell.ast):
                if node[0] != "fn" or node[1] != "NPV" or len(node[2]) != 2 \
                        or node[2][1][0] != "ref":
                    continue
                ref = node[2][1][1]
                if m.target_sheet(ref, sh.name) != sh.name or not _starts_at_year_0(sh, ref):
                    continue
                first = addr(ref.r1, ref.c1)
                ctx.add("timing", "npv_year_0", "high", sh.name, [(cell.row, cell.col)],
                        "NPV discounts the year-0 cash flow",
                        f"{ctx.where(sh.name, cell.row, cell.col)} starts its NPV range at "
                        f"__{first}__, which is year 0",
                        "Excel's NPV treats the first cell as one year away, so every cash "
                        "flow is discounted a year too much.",
                        f"Start the range one period later and add {first} on its own.",
                        group=("row", cell.row), magnitude=_absval(cell))
    # a Gordon-style division by (rate - growth) that is zero or negative
    for sh in book.sheets.values():
        for cell in sh.cells.values():
            if not cell.is_formula or cell.ast is None:
                continue
            for node in mc.walk(cell.ast):
                if node[0] == "bin" and node[1] == "/" and node[3][0] == "bin" \
                        and node[3][1] == "-":
                    a, b = node[3][2], node[3][3]
                    va, vb = _ref_value(ctx, a, sh.name), _ref_value(ctx, b, sh.name)
                    if va is None or vb is None or not (0 < abs(va) < 1 and 0 <= abs(vb) < 1):
                        continue
                    la = ctx.lab(sh.name, cell.row)
                    if va - vb <= 0 and _TV.search(la):
                        ctx.add("timing", "tv_growth", "high", sh.name, [(cell.row, cell.col)],
                                "Terminal value divides by zero or less",
                                f"{ctx.where(sh.name, cell.row, cell.col)} divides by "
                                f"(discount rate - growth) = **{_fmt(va - vb)}**",
                                "Growth at or above the discount rate makes the terminal "
                                "value meaningless.",
                                "Keep terminal growth below the discount rate.",
                                group=("tv", sh.name), magnitude=1e9)


def _ref_value(ctx, node, own):
    if node[0] == "ref" and node[1].is_cell:
        ts = ctx.m.target_sheet(node[1], own)
        c = ctx.book.cell(ts, node[1].r1, node[1].c1) if ts else None
        return float(c.value) if c is not None and _isnum(c.value) else None
    if node[0] == "name":
        t = ctx.book.name_ref(node[1])
        if isinstance(t, Ref):
            return _ref_value(ctx, ("ref", t), own)
    return None


# 10: inputs ---------------------------------------------------------------------------------

def _input_area(ctx) -> set:
    """Cells that are in an inputs area: an inputs sheet, or the rows under an
    "Assumptions" / "Inputs" heading until two empty rows or the next heading."""
    area = set()
    for name, sh in ctx.book.sheets.items():
        if _INPUT_SHEET.search(name):
            area.update((name, r, c) for (r, c) in sh.cells)
            continue
        rows = sorted({r for r, _ in sh.cells})
        heads = [r for r in rows if _INPUT_HEAD.search(ctx.lab(name, r) or "")
                 and not any(cell.is_formula or _isnum(cell.value)
                             for (rr, c), cell in sh.cells.items() if rr == r)]
        for h in heads:
            r = h + 1
            gap = 0
            while r <= (rows[-1] if rows else 0) and gap < 2:
                in_row = [(rr, c) for (rr, c) in sh.cells if rr == r]
                if not in_row:
                    gap += 1
                else:
                    gap = 0
                    lab = ctx.lab(name, r)
                    only_text = all(sh.cells[k].is_text for k in in_row)
                    if only_text and r != h + 1 and not _INPUT_HEAD.search(lab):
                        break
                    area.update((name, rr, c) for (rr, c) in in_row)
                r += 1
    return area


def check_inputs(ctx: _Ctx) -> None:
    m = ctx.m
    book = ctx.book
    area = _input_area(ctx)
    has_area = bool(area)
    unused = defaultdict(list)
    for sh in book.sheets.values():
        hr = m.header_row.get(sh.name)
        rows = defaultdict(list)
        for (r, c), cell in sh.cells.items():
            rows[r].append(cell)
        for cell in sh.cells.values():
            if not cell.is_const_num or cell.row == hr:
                continue
            key = cell.key
            used = bool(m.dep.get(key))
            lab = ctx.lab(sh.name, cell.row)
            if key in area:
                if not used and lab and not re.search(r"note|source|memo|year|date", lab, re.I):
                    unused[sh.name].append(cell)
                continue
            if not has_area or not used:
                continue
            row = rows[cell.row]
            if any(x.is_formula for x in row) or sum(1 for x in row if x.is_const_num) > 1:
                continue            # history next to a forecast, or a data row
            if not (lab and (_RATE.search(lab) or len(m.dep.get(key, ())) >= 2)):
                continue
            ctx.add("inputs", "in_calc", "low", sh.name, [(cell.row, cell.col)],
                    "An input sits among the calculations",
                    f"{ctx.where(sh.name, cell.row, cell.col)} is a typed assumption "
                    f"(**{_fmt(cell.value)}**) outside the inputs area",
                    "Inputs scattered in the calculations get missed when the case "
                    "changes, and look like formulas to a reviewer.",
                    "Move it to the inputs area and link to it.", group=("sheet", sh.name))
    for s, cells in unused.items():
        for cell in cells:
            ctx.add("inputs", "unused", "medium", s, [(cell.row, cell.col)],
                    "An input is never used",
                    f"{ctx.where(s, cell.row, cell.col)} (**{_fmt(cell.value)}**) is not "
                    "used by any formula",
                    "Changing it does nothing; often a link was lost and a typed number "
                    "took its place elsewhere.",
                    "Link it to the formula that should use it, or delete it.",
                    group=("unused", s))


ALL = (check_patterns, check_sums, check_circles, check_balance, check_signs_units,
       check_references, check_timing, check_inputs)


# --- ranking and grouping --------------------------------------------------------------------

def _rank(ctx: _Ctx, findings: list[Finding]) -> list[Finding]:
    m = ctx.m
    scale = max(ctx.scale, 1e-9)
    for f in findings:
        keys = [(f.sheet, r, c) for r, c in f.cells]
        f.dependents = m.dependents_count(keys, cap=5000)
        mag = 1.0 + min(1.0, math.log10(1.0 + f.magnitude / scale) / 3.0) if f.magnitude else 1.0
        f.score = SEVERITY[f.severity] * (1.0 + math.log10(1.0 + f.dependents)) * mag \
            * (1.0 + 0.15 * math.log2(len(f.cells)))
    findings.sort(key=lambda f: (-f.score, f.sheet, f.cells[0]))
    return findings


def _group(findings: list[Finding]) -> list[Finding]:
    """Repeats of one issue in one row (or column, or sheet) become one finding."""
    buckets: dict = {}
    order = []
    for f in findings:
        if not f.group:
            order.append(f)
            continue
        k = (f.check, f.kind, f.sheet, f.group)
        if k in buckets:
            g = buckets[k]
            for c in f.cells:
                if c not in g.cells:
                    g.cells.append(c)
            g.magnitude = max(g.magnitude, f.magnitude)
        else:
            buckets[k] = f
            order.append(f)
    for f in order:
        f.cells.sort()
        n = len(f.cells)
        if n > 1 and f.check not in ("circular", "balance") and f.kind not in ("mid_year",):
            where = {"row": "this row", "col": "this column"}.get(f.group[0] if f.group else "",
                                                                    "this sheet")
            f.what += f". The same issue is in **{n} cells** of {where}"
    return order


def _dedupe(findings: list[Finding]) -> list[Finding]:
    """A cell already explained by a stronger finding is not explained again."""
    claimed = set()
    out = []
    for f in findings:
        cells = {(f.sheet, r, c) for r, c in f.cells}
        if cells and cells <= claimed:
            continue
        claimed |= cells
        out.append(f)
    return out


def audit(book: Book, *, budget_s: float = 6.0, max_mb: float = 150.0,
          raise_out: bool = False) -> list[Finding]:
    """Every finding, most important first. Never raises for a check that fails: that
    check is skipped and logged (names only). `budget_s` is a hard allowance for the whole
    run (model build included) and `max_mb` for its memory growth: past either the run
    stops and returns nothing (or raises `OutOfTime` with `raise_out`)."""
    global _LIMIT
    t0 = time.perf_counter()
    _LIMIT = _Limit(budget_s, max_mb)
    try:
        model = Model(book)
        ctx = _Ctx(model)
        for check in ALL:
            _tick()
            try:
                check(ctx)
            except OutOfTime:
                raise
            except Exception:
                log.exception("model check: %s failed", check.__name__)
        _tick()
        findings = _group(ctx.out)
        findings = _rank(ctx, findings)
        findings = _dedupe(findings)
        _tick()
    except OutOfTime as why:
        log.info("model check: stopped, out of %s after %.0f ms (%d formulas); nothing shown",
                 why, (time.perf_counter() - t0) * 1000, book.formula_count())
        if raise_out:
            raise
        return []
    finally:
        _LIMIT = None
    log.info("model check: %d findings in %.0f ms (%d formulas)", len(findings),
             (time.perf_counter() - t0) * 1000, book.formula_count())
    return findings


# --- for the panel ---------------------------------------------------------------------------

def card(f: Finding, *, workbook: str = "", total: int = 0, note: str = "") -> dict:
    """One finding as a panel card (text only; marks.rich escapes it)."""
    points = [f.what, f.why, "**Fix**: " + f.fix]
    c = {"id": f"mc-{f.key}-{int(time.time() * 1000) % 100000}", "kind": "check",
         "ts": time.time(),
         "headline": f.title, "points": points, "app": "Excel", "feedback": True,
         "where": " · ".join(x for x in ("Model check", _clean_text(workbook, 40),
                                               f.place) if x),
         "model_check": {"sheet": f.sheet, "cell": f.first, "check": f.check,
                         "severity": f.severity, "key": f.key,
                         "wb": workbook_id(workbook)}}
    if f.severity == "high":
        c["priority"] = "high"
    if note:
        c["note_text"] = note
        c["note_label"] = f"Show all ({total})" if total else "Show all"
    return c


def workbook_id(name: str) -> str:
    """A short fingerprint of a workbook's file name, for the journal (never the name)."""
    base = re.split(r"[\\/]", str(name or ""))[-1].strip().lower()
    return hashlib.blake2b(base.encode("utf-8", "replace"), digest_size=4).hexdigest()


def note_text(findings: list[Finding], workbook: str = "") -> str:
    """The full list for the panel's note view (Markdown it renders, escaped there)."""
    lines = [f"# Model check: {_clean_text(workbook, 60) or 'workbook'}", "",
             f"{len(findings)} finding(s), most important first. Nothing was changed "
             "in the workbook.", ""]
    for sev in ("high", "medium", "low"):
        group = [f for f in findings if f.severity == sev]
        if not group:
            continue
        lines += [f"## {sev.capitalize()} ({len(group)})", ""]
        for f in group:
            lines.append(f"- **{f.title}** at {f.place}: {f.what}. Fix: {f.fix}")
        lines.append("")
    return "\n".join(lines)


def summary(findings: list[Finding]) -> dict:
    """Counts only, for the log."""
    out = defaultdict(int)
    for f in findings:
        out[f.check] += 1
    return dict(out)


# --- running beside the panel ----------------------------------------------------------------

class Runner:
    """Runs the check when the workbook in front changes.

    `changed(hwnd)` is called by the watcher, on its own thread, when Excel's fingerprint
    changes. Steps there, all cheap: peek at the workbook's name and size (nothing read),
    the block list, the size caps, the cool-down, then one bulk read per sheet (skipped
    while Excel is busy). Only the check itself runs on a worker thread, under a hard time
    and memory allowance for the whole run. At most one run at a time; an edit during a
    run, or inside the cool-down, is not dropped: one trailing recheck runs when the
    cool-down ends (`due()`, called by the watcher's tick), so the newest edit wins and a
    workbook is never checked more often than every `min_gap_s`. A run that went out of
    time makes that workbook's cool-down three times longer. Only findings not shown
    before for that workbook become cards, at most `max_cards` per run."""

    SLOW_FACTOR = 3.0

    def __init__(self, cfg_section, *, emit, read=None, locate=None, clock=time.monotonic,
                 privacy=None, peek=None, ready=None, dismissed=None):
        self.cfg = cfg_section
        # Findings he closed with X, as fingerprints, kept across restarts when the app
        # gives a store in data/ ("the card I dismissed stays gone").
        if dismissed is None:
            from .dismissed import Store
            dismissed = Store(None)
        self.dismissed = dismissed
        self.emit = emit
        self.read = read or _read_live_default
        # Without a peek (tests that give only a read) the block list runs after the read.
        self.peek = peek if peek is not None else (_peek_live_default if read is None else None)
        self.locate = locate or _locate_default
        # "Is Excel free?" for the arrow placement, asked on the watcher's thread only.
        self.ready = ready or (_ready_default if read is None else (lambda: True))
        self._outbox: list = []         # cards the worker finished, placed on the watcher thread
        self.clock = clock
        self.privacy = privacy          # the block list: a blocked workbook is never read
        self._lock = threading.Lock()
        self._busy = False
        self._again = None              # an edit that came during a run: (hwnd,)
        self._last_run: dict = {}
        self._trail: dict = {}          # path or None -> (hwnd, due time)
        self._slow: set = set()
        self._shown: dict = defaultdict(set)
        self._told: set = set()         # "too large" said once per workbook
        self.muted = False              # "Never for this app" on a check card, until restart
        self.runs = 0
        self.last_ms = 0.0
        self.last_findings: list[Finding] = []

    # --- called on the watcher's thread ---

    def dismiss(self, card: dict) -> None:
        """He closed a finding's card with X: never show it again for that workbook,
        also after a restart (until the finding's description changes)."""
        fp = (card.get("model_check") or {}).get("fp")
        if fp:
            self.dismissed.add(fp)

    def undismiss(self, card: dict) -> None:
        """Bring back right after the X takes the dismissal back."""
        fp = (card.get("model_check") or {}).get("fp")
        if fp:
            self.dismissed.remove(fp)

    def changed(self, hwnd=None) -> None:
        if self.muted:
            return
        self._flush(hwnd)
        with self._lock:
            if self._busy:
                self._again = (hwnd,)       # newest wins; nothing is read now
                return
        book = self._intake(hwnd)
        if book is not None:
            self._start(book, hwnd)

    def due(self, hwnd=None) -> None:
        """The watcher's tick: run the trailing recheck once its cool-down is over."""
        if self.muted:
            return
        self._flush(hwnd)
        if not self._trail:
            return
        with self._lock:
            if self._busy:
                return
            now = self.clock()
            ready = [k for k, (_, at) in self._trail.items() if now >= at]
            if not ready:
                return
            for k in ready:
                self._trail.pop(k, None)
        self.changed(hwnd)

    PLACE_S = 1.5       # most of a tick spent placing arrows; later cards get none

    def _flush(self, hwnd=None) -> None:
        """Show the cards the worker finished. The arrows are placed HERE, on the watcher's
        thread (the worker never touches Excel), only while Excel is free and for a short
        time; a busy Excel or a failed placement shows the card without its arrow."""
        with self._lock:
            cards, self._outbox = self._outbox, []
        if not cards:
            return
        t0 = time.perf_counter()
        try:
            free = bool(self.ready())
        except Exception:
            free = False
        for c in cards:
            if free and time.perf_counter() - t0 < self.PLACE_S:
                mc = c.get("model_check") or {}
                try:
                    rect = self.locate(c.pop("_path", ""), mc.get("cell"), mc.get("sheet"))
                except Exception:
                    rect = None
                if rect is not None:
                    c["target"] = tuple(rect)
            c.pop("_path", None)
            self.emit(c)

    def _intake(self, hwnd):
        """Peek, block list, caps, cool-down, then the read. A Book, or None."""
        path = None
        if self.peek is not None:
            try:
                info = self.peek()
            except Exception:
                log.warning("model check: Excel did not answer", exc_info=True)
                return None
            if info is None:
                return None
            path, area = info
            if not self._allowed(path):
                return None
            if area > int(self.cfg.get("max_area", MAX_AREA)):
                self._too_large(path, area)
                return None
            if self._cooling(path, hwnd):
                return None
        try:
            book = self.read()
        except Exception:
            log.exception("model check: reading the workbook failed")
            return None
        if book is None:
            return None
        if self.peek is None:
            if not self._allowed(book.path) or self._cooling(book.path, hwnd):
                return None
        if sum(len(sh.cells) for sh in book.sheets.values()) > int(
                self.cfg.get("max_cells", MAX_CELLS)):
            self._too_large(book.path, -1)
            return None
        return book

    def _too_large(self, path, area) -> None:
        if path not in self._told:
            self._told.add(path)
            log.info("model check: workbook too large to check here (%s cells); skipped",
                     area if area >= 0 else "many")

    def _gap(self, path) -> float:
        gap = float(self.cfg.get("min_gap_s", 20.0))
        return gap * (self.SLOW_FACTOR if path in self._slow else 1.0)

    def _cooling(self, path, hwnd) -> bool:
        """True inside the cool-down; then one recheck is booked for when it ends."""
        last = self._last_run.get(path)
        if last is None:
            return False
        due = last + self._gap(path)
        if self.clock() >= due:
            return False
        self._trail[path] = (hwnd, due)
        return True

    def _start(self, book, hwnd) -> None:
        with self._lock:
            if self._busy:
                self._again = (hwnd,)
                return
            self._busy = True
        threading.Thread(target=self._work, args=(book, hwnd), name="modelcheck",
                         daemon=True).start()

    def run_now(self, hwnd=None) -> list[dict]:
        """One run on this thread (tests and the measurement script)."""
        book = self._intake(hwnd)
        if book is None:
            return []
        cards = self._audit_book(book, hwnd)
        self._flush(hwnd)
        return cards

    # --- the worker thread ---

    def _work(self, book, hwnd) -> None:
        path = book.path
        try:
            self._audit_book(book, hwnd)
        except Exception:
            log.exception("model check: a run failed")
        finally:
            with self._lock:
                self._busy = False
                again, self._again = self._again, None
            if again is not None:           # an edit came during the run: recheck later
                self._trail[path] = (again[0], self._last_run.get(path, self.clock())
                                     + self._gap(path))

    def _allowed(self, path: str) -> bool:
        """The block list, on the workbook's path and name only, before anything of it is
        read. A failure of the check means nothing is read."""
        if self.privacy is None:
            return True
        try:
            name = re.split(r"[\\/]", path)[-1]
            verdict = self.privacy.check_path(path)
            if verdict.allowed:
                verdict = self.privacy.check("excel.exe", name)
        except Exception:
            log.warning("model check: the block list failed; nothing read", exc_info=True)
            return False
        if not verdict.allowed:
            log.info("model check: not checking a workbook (%s)", verdict.reason)
        return bool(verdict.allowed)

    def _audit_book(self, book, hwnd) -> list[dict]:
        path = book.path
        self._last_run[path] = self.clock()
        t0 = time.perf_counter()
        try:
            findings = audit(book, budget_s=float(self.cfg.get("budget_s", 6.0)),
                             max_mb=float(self.cfg.get("max_mb", 150.0)), raise_out=True)
        except OutOfTime:
            self._slow.add(path)
            self.last_ms = (time.perf_counter() - t0) * 1000
            return []
        self._slow.discard(path)
        self.last_ms = (time.perf_counter() - t0) * 1000
        self.runs += 1
        self.last_findings = findings
        min_sev = SEVERITY.get(str(self.cfg.get("min_severity", "medium")), 2.0)
        shown = self._shown[path]
        fresh = [f for f in findings if SEVERITY[f.severity] >= min_sev
                 and f.key not in shown
                 and not self.dismissed.has(finding_fp(path, f))]
        log.info("model check: %s; %d new", summary(findings) or "nothing found", len(fresh))
        if not fresh:
            return []
        name = re.split(r"[\\/]", path)[-1]
        note = note_text(findings, name)
        cards = []
        for f in fresh[:int(self.cfg.get("max_cards", 3))]:
            shown.add(f.key)
            c = card(f, workbook=name, total=len(findings), note=note)
            if hwnd is not None:
                c["hwnd"] = hwnd
            c["_path"] = path
            c["model_check"]["fp"] = finding_fp(path, f)
            cards.append(c)
        with self._lock:
            self._outbox.extend(cards)
        return cards


def _com(fn):
    """Run `fn(excel)` against the running Excel on this thread (COM set up and released)."""
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        return None
    ready = False
    try:
        pythoncom.CoInitialize()
        ready = True
    except Exception:
        pass                            # already set up on this thread in another mode
    try:
        try:
            app = win32com.client.GetActiveObject("Excel.Application")
        except Exception:
            return None
        try:
            return fn(app)
        finally:
            app = None
    finally:
        if ready:
            try:
                pythoncom.CoUninitialize()
            except Exception:
                pass


def _ready_default():
    return bool(_com(_excel_ready))


def _read_live_default():
    return _com(read_live)


def _peek_live_default():
    return _com(peek_live)


def finding_fp(path: str, f: Finding) -> str:
    """What makes two findings "the same" for a dismissal: the same workbook (its full
    path, lower case), the same finding key (check, kind, sheet, cells) and the same
    description (`what`, which names what the cells hold). A finding whose cells changed
    so that its description changed is new and may show again. Only this hash is kept."""
    raw = "|".join((str(path or "").strip().lower(), str(f.key), str(f.what)))
    return hashlib.blake2b(raw.encode("utf-8", "replace"), digest_size=12).hexdigest()


def _locate_default(path, cell, sheet):
    from .tour import cell_on_screen
    return cell_on_screen(path, cell, sheet)


def attach(cfg, watcher, emit):
    """Wire the check to the watcher when `[model_check] enabled` is on. Returns the
    Runner, or None (and changes nothing) when it is off."""
    sec = _section(cfg)
    if not bool(sec.get("enabled", False)):
        return None
    from . import config, dismissed
    runner = Runner(sec, emit=emit, privacy=getattr(watcher, "privacy", None),
                    dismissed=dismissed.Store(config.DATA / dismissed.FINDINGS_FILE))
    if watcher is not None:
        watcher.on_excel = runner.changed
        watcher.on_excel_due = runner.due
    log.info("model check: on")
    return runner


def _section(cfg) -> dict:
    from . import config
    merged = dict(config.DEFAULTS.get("model_check", {}))
    try:
        merged.update(dict(cfg.get("model_check") or {}))
    except AttributeError:
        pass
    return merged
