"""The model tour: "walk them through the model".

Design note: "Build ... presenter mode and model tour (make sure they work
properly)". While he shares his screen, the pointer's ring steps through the key cells
of the Excel sheet in front: the drivers first (revenue growth, margins, WACC, terminal
growth), then what they add up to (free cash flow, enterprise value, equity value, the
value per share). Each stop has one short line in the bubble, and Next and Stop. It
moves on by itself after `[tour] step_s`.

- The cells are picked here, on this PC, from the labels next to them and from whether
  they hold a typed number (an input) or a formula (a result).
- One Haiku call writes the lines (text only, no picture): about 600 tokens in and 250
  out, so about $0.0002 or Rs 0.02 a tour at $0.10 / $0.50 per million and Rs 88 to the
  dollar. Without a key, over the cap, with a blocked file, or if the call fails, local
  wording is used instead. A line from the model that has a number the cell doesn't show
  is replaced by the local wording.
- Where a cell is on the screen comes from Excel itself (each pane's
  PointsToScreenPixelsX/Y), checked against the size the cell should have at the
  sheet's zoom, and mapped to real pixels when Excel works in scaled-down units on a
  125% screen. A place outside Excel's window is never pointed at.
- It reads only. It never types into, saves or selects anything in the workbook. The
  one change it can make is scrolling Excel's view to a cell that is off the screen, and
  only when `[tour] scroll_to_cells` is on (off by default).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import logging
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, QTimer, Signal

from . import savings
from .reader import (_CALL_REJECTED, _col_letter, _excel_value, _grid, _hresult,
                     _parse_address, _retry)

log = logging.getLogger("secondbrain.tour")

MAX_ROWS = 300
MAX_COLS = 60
DASHES = chr(0x2013) + chr(0x2014) + chr(0x2012) + chr(0x2015)

# key, role, place in the tour, label pattern, local wording. Labels are matched in this
# order (so "terminal growth" is never taken for revenue growth, and "equity value per
# share" is a value per share); the tour runs in the "place" order.
CATEGORIES: list[tuple[str, str, int, str, str]] = [
    ("price", "output", 16,
     r"per share|share price|price per share|intrinsic value|target price|fair value",
     "Value per share comes out at **{v}**"),
    ("upside", "output", 17, r"\bupside\b|\bdownside\b",
     "That is **{v}** against today's price"),
    ("terminal_growth", "input", 8,
     r"(terminal|perpetu\w*|long[- ]?term|stable|steady)[\w\s()%/.-]*growth|"
     r"growth[\w\s()%/.-]*(terminal|perpetuity)|\bt\.?g\.?r\b",
     "After the forecast, cash flows grow **{v}** a year for ever"),
    ("exit_multiple", "input", 9,
     r"exit multiple|terminal multiple|\bev\s*/\s*ebitda|enterprise value\s*/\s*ebitda",
     "Terminal value uses an exit multiple of **{v}**"),
    ("terminal_value", "output", 11, r"terminal value|\btv\b",
     "Terminal value is **{v}**, often most of the total"),
    ("wacc", "input", 7, r"\bwacc\b|discount rate|weighted average cost",
     "Cash flows are discounted at **{v}** a year"),
    ("cost_of_equity", "input", 6, r"cost of equity|\bke\b",
     "Shareholders expect **{v}** a year"),
    ("revenue_growth", "input", 1,
     r"(revenue|sales|top[- ]?line|turnover)[\w\s()%/.-]*growth|"
     r"growth[\w\s()%/.-]*(revenue|sales)|^growth( rate)?\b",
     "Revenue grows **{v}** a year, the main driver of the forecast"),
    ("margin", "input", 2, r"\bmargins?\b",
     "{label} of **{v}** turns revenue into profit"),
    ("tax", "input", 3, r"tax rate|effective tax|\btax %",
     "Tax at **{v}** comes off operating profit"),
    ("capex", "input", 4, r"\bcapex\b|capital expenditure",
     "Capex of **{v}** pays for the growth"),
    ("nwc", "input", 5, r"working capital|\bnwc\b",
     "Working capital of **{v}** is tied up in the business"),
    ("fcf", "output", 10, r"free cash flow|\bu?fcff?\b",
     "Free cash flow is **{v}**{when}"),
    ("ev", "output", 12, r"enterprise value(?!\s*/)|\bev\b(?!\s*/)",
     "Enterprise value is **{v}**, the cash flows' worth today"),
    ("net_debt", "output", 13, r"net debt|net cash",
     "Net debt of **{v}** is taken off to reach equity"),
    ("equity_value", "output", 14, r"equity value|value of equity",
     "Equity value is **{v}** for the shareholders"),
]
_CAT_RE = [(k, role, place, re.compile(p, re.I), t) for k, role, place, p, t in CATEGORIES]
TEMPLATES = {k: t for k, _, _, _, t in CATEGORIES}
TEMPLATES["input"] = "{label} is **{v}**, a typed input many formulas use"
TEMPLATES["output"] = "{label} is **{v}**, worked out from the inputs"
PLACE = {k: place for k, _, place, _, _ in CATEGORIES}
PLACE["input"] = 5.5
PLACE["output"] = 15.5
# Kept first when there are more than max_stops.
KEEP_ORDER = ["wacc", "terminal_growth", "revenue_growth", "margin", "ev", "price",
              "equity_value", "fcf", "terminal_value", "exit_multiple", "tax", "capex",
              "net_debt", "nwc", "cost_of_equity", "upside", "input", "output"]

# Not after "$" or ":" either: "Inputs!$B$3" and "Inputs!B3:B5" are on another sheet, and
# without that their "B$3" and "B5" were read as cells of this one.
_REF = re.compile(r"(?<![A-Za-z0-9_.!'\"$:])\$?([A-Z]{1,3})\$?(\d{1,7})"
                  r"(?::\$?([A-Z]{1,3})\$?(\d{1,7}))?(?![A-Za-z0-9_(!])")
_NUM = re.compile(r"\d+(?:[.,]\d+)*")


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


@dataclass
class Stop:
    key: str            # a CATEGORIES key, or "input" / "output" for the plain picks
    row: int
    col: int
    label: str
    formula: str = ""
    value: object = None
    header: str = ""
    text: str = ""      # the value as Excel shows it ("9.5%", "1,234")
    line: str = ""

    @property
    def cell(self) -> str:
        return f"{_col_letter(self.col)}{self.row}"

    @property
    def role(self) -> str:
        return "result" if self.formula else "input"


@dataclass
class Plan:
    workbook: str               # file name
    path: str
    sheet: str
    hwnd: int = 0
    stops: list[Stop] = field(default_factory=list)
    skipped: list[Stop] = field(default_factory=list)       # off the screen
    how: str = ""                                           # "model" or "local" lines


# --- picking the key cells (pure) -------------------------------------------------------

def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v


def _is_label(v) -> bool:
    return isinstance(v, str) and 2 <= len(v.strip()) <= 60 and bool(re.search(r"[A-Za-z]", v))


def refs_in(formula: str) -> list[tuple[int, int]]:
    """Cells of the same sheet a formula reads (a range counts each of its cells, up to
    400). References to other sheets or files are left out."""
    out: list[tuple[int, int]] = []
    for m in _REF.finditer(formula or ""):
        c1, r1 = _col_index(m.group(1)), int(m.group(2))
        if m.group(3):
            c2, r2 = _col_index(m.group(3)), int(m.group(4))
            if (abs(r2 - r1) + 1) * (abs(c2 - c1) + 1) > 400:
                continue
            for r in range(min(r1, r2), max(r1, r2) + 1):
                for c in range(min(c1, c2), max(c1, c2) + 1):
                    out.append((r, c))
        else:
            out.append((r1, c1))
    return out


def _is_constant(formula) -> bool:
    """A typed number, or a formula with no cell in it (=0.095)."""
    return not formula or not refs_in(formula)


def label_for(cells: dict, r: int, c: int, reach: int = 10) -> str:
    """The text to the left of a cell in the same row: how a model names its numbers."""
    for cc in range(c - 1, max(0, c - reach - 1), -1):
        got = cells.get((r, cc))
        if got and _is_label(got[1]):
            return " ".join(str(got[1]).split())
    return ""


def header_for(cells: dict, r: int, c: int, reach: int = 40) -> str:
    """The column heading above a cell (a year, "FY26", "2027E"), for a row of years."""
    for rr in range(r - 1, max(0, r - reach - 1), -1):
        got = cells.get((rr, c))
        if not got:
            continue
        v = got[1]
        if isinstance(v, (int, float)) and not isinstance(v, bool) and float(v).is_integer() \
                and 1990 <= v <= 2100:
            return str(int(v))
        if isinstance(v, str) and 1 <= len(v.strip()) <= 14 and re.search(r"\d", v):
            return v.strip()
    return ""


def _value_cell(cells: dict, r: int, c: int, role: str):
    """The number a label names: the first one to its right. An input prefers a typed
    number (in a row of years the first forecast input), a result a formula."""
    found = []
    for cc in range(c + 1, c + 16):
        got = cells.get((r, cc))
        if not got:
            continue
        formula, value = got
        if _is_number(value):
            found.append((cc, formula, value))
        elif _is_label(value) and found:
            break                       # the next label: another table on the same row
    if not found:
        return None
    if role == "input":
        pick = next((f for f in found if _is_constant(f[1])), found[0])
    else:
        pick = next((f for f in found if not _is_constant(f[1])), found[0])
    return pick, len(found)


def pick_stops(cells: dict, max_stops: int = 8) -> list[Stop]:
    """The key cells of a sheet, in the order the tour visits them. `cells` maps
    (row, col) to (formula or None, value)."""
    chosen: dict[str, Stop] = {}
    for (r, c) in sorted(cells):
        formula, value = cells[(r, c)]
        if formula or not _is_label(value):
            continue
        text = " ".join(str(value).split())
        key = role = None
        for k, rl, _, rx, _ in _CAT_RE:
            if rx.search(text):
                key, role = k, rl
                break
        if key is None or key in chosen:
            continue
        got = _value_cell(cells, r, c, role)
        if got is None:
            continue
        (cc, f, v), n = got
        chosen[key] = Stop(key, r, cc, text, f or "", v,
                           header_for(cells, r, cc) if n >= 3 else "")

    if len(chosen) < 3:
        _add_plain_picks(cells, chosen, min(max_stops, 6))

    keep = sorted(chosen.values(), key=lambda s: KEEP_ORDER.index(s.key)
                  if s.key in KEEP_ORDER else 99)[:max_stops]
    return sorted(keep, key=lambda s: (PLACE.get(s.key, 50), s.row, s.col))


def _add_plain_picks(cells: dict, chosen: dict, want: int) -> None:
    """No labels the tour knows: the typed numbers most formulas read, and the formulas
    nothing else reads (where the sheet ends up)."""
    used = Counter()
    for (r, c), (formula, _) in cells.items():
        if formula:
            for ref in set(refs_in(formula)):
                used[ref] += 1
    taken = {(s.row, s.col) for s in chosen.values()}
    inputs = sorted(((n, rc) for rc, n in used.items()
                     if n >= 2 and rc in cells and not cells[rc][0]
                     and _is_number(cells[rc][1]) and rc not in taken), reverse=True)
    results = [rc for rc, (f, v) in sorted(cells.items())
               if f and _is_number(v) and used[rc] == 0 and len(set(refs_in(f))) >= 2
               and rc not in taken]
    picks: list[tuple[str, tuple[int, int]]] = []
    picks += [("input", rc) for _, rc in inputs[:3]]
    picks += [("output", rc) for rc in results[-2:]]
    for i, (role, (r, c)) in enumerate(picks):
        if len(chosen) >= want:
            break
        formula, value = cells[(r, c)]
        label = label_for(cells, r, c) or f"{_col_letter(c)}{r}"
        chosen[f"{role}{i}"] = Stop(role, r, c, label, formula or "", value)


# --- the lines ---------------------------------------------------------------------------

def _shown(stop: Stop) -> str:
    if stop.text:
        return stop.text
    v = stop.value
    if isinstance(v, float):
        return f"{v:,.4g}" if abs(v) < 1 else f"{v:,.0f}"
    return str(v)


def template_line(stop: Stop) -> str:
    t = TEMPLATES.get(stop.key, TEMPLATES["output" if stop.formula else "input"])
    return t.format(v=_shown(stop), label=stop.label,
                    when=f" in {stop.header}" if stop.header else "")


def clean_line(line: str, stop: Stop, limit: int = 140) -> str | None:
    """A model's line, made safe to show, or None to use the local wording: no dashes,
    one line, not too long, and no number the cell, its label or heading doesn't have."""
    if not isinstance(line, str):
        return None
    line = " ".join(line.split())
    line = re.sub(r"\s*[" + DASHES + r"]\s*", ", ", line).strip(" ,")
    if not line or len(line) > limit:
        return None
    allowed = (_shown(stop) + " " + stop.label + " " + stop.header + " " + stop.cell).replace(",", "")
    for n in _NUM.findall(line):
        if n.replace(",", "") not in allowed:
            return None
    return line


TOUR_SYSTEM = (
    "You narrate a financial model to people watching a screen share. For each stop you "
    "get the cell, its label, its column heading, the value as Excel shows it, its "
    "formula, and whether it is a typed input or a result. Write one line per stop, at "
    "most 14 words, in plain English: what the number is and why it matters to the "
    "valuation. Put the value in **double asterisks** exactly as shown. Use no other "
    "number. No dashes, no advice, no opinion on whether the number is right. Return the "
    "cell address with each line, in the order given.")

TOUR_SCHEMA = {
    "type": "object",
    "properties": {"lines": {"type": "array", "items": {
        "type": "object",
        "properties": {"cell": {"type": "string"}, "line": {"type": "string"}},
        "required": ["cell", "line"], "additionalProperties": False}}},
    "required": ["lines"], "additionalProperties": False}


def write_lines(plan: Plan, *, client=None, ledger=None, model: str = "claude-haiku-5-5",
                privacy=None, use_model: bool = True) -> str:
    """Fill each stop's line. Returns "model" or why the local wording was used."""
    for s in plan.stops:
        s.line = template_line(s)
    if not plan.stops:
        return "no stops"
    why = ("switched off" if not use_model else "no key" if client is None or ledger is None
           else "over the cap" if ledger.over_cap() else "")
    stops = [{"cell": s.cell, "label": s.label, "heading": s.header, "value": _shown(s),
              "formula": (s.formula or "")[:160], "kind": s.role} for s in plan.stops]
    content = (f"Workbook: {plan.workbook}, sheet {plan.sheet}\n"
               + json.dumps(stops, ensure_ascii=False))
    if not why and privacy is not None:
        if not privacy.check_path(plan.path).allowed or not privacy.check_text(content).allowed:
            why = "blocked file"
    if why:
        log.info("tour: local wording (%s)", why)
        return why
    kwargs = dict(model=model, max_tokens=700,
                  system=[{"type": "text", "text": TOUR_SYSTEM}],
                  messages=[{"role": "user", "content": [{"type": "text", "text": content}]}],
                  output_config={"effort": "low",
                                 "format": {"type": "json_schema", "schema": TOUR_SCHEMA}},
                  thinking={"type": "disabled"})
    try:
        try:
            resp = client.messages.create(**kwargs)
        except Exception as e:
            if "thinking" not in str(getattr(e, "message", e)).lower():
                raise
            del kwargs["thinking"]
            resp = client.messages.create(**savings.with_thinking(kwargs))
        ledger.record(resp.usage, getattr(resp, "model", None) or model, "tour")
        if resp.stop_reason != "end_turn":      # refused, cut off, or the form wasn't kept
            log.warning("tour: the lines call ended with %s; local wording", resp.stop_reason)
            return "call failed"
        text = next((b.text for b in resp.content if getattr(b, "type", "") == "text"), "")
        got = {str(x.get("cell", "")).replace("$", "").upper(): x.get("line")
               for x in json.loads(text).get("lines", []) if isinstance(x, dict)}
    except Exception as e:
        log.warning("tour: the lines call failed (%s); local wording", type(e).__name__)
        return "call failed"
    kept = 0
    for s in plan.stops:
        line = clean_line(got.get(s.cell), s)
        if line:
            s.line, kept = line, kept + 1
    log.info("tour: %d of %d lines from the model", kept, len(plan.stops))
    return "model"


# --- where a cell is on the screen (the maths is pure, Excel is passed in) --------------

def points_to_px(points: float, zoom: float, dpi: float) -> float:
    """Excel measures in points (1/72 inch); the screen in pixels at `dpi` (96 at 100%,
    120 at 125%), times the sheet's zoom."""
    return float(points) * float(zoom) / 100.0 * float(dpi) / 72.0


def fix_rect(edges, *, origin, size_pts, zoom: float, dpi: float,
             logical_win=None, physical_win=None):
    """Excel's own screen numbers for a cell's edges, made into real pixels.

    1. Zoom: each edge should be `size * zoom * dpi / 72` apart. If they are only
       `size * dpi / 72` apart, Excel left the zoom out, and the offsets from the grid's
       origin (where point 0 lands) are scaled by it.
    2. Scaling: when Excel runs in scaled-down units on a 125% screen, its window has a
       smaller rectangle in those units than in real pixels; its numbers are mapped from
       the one to the other.
    Returns (left, top, right, bottom) in real pixels, unrounded."""
    l, t, r, b = (float(x) for x in edges)
    x0, y0 = (float(x) for x in origin)
    w_pts, h_pts = size_pts
    want = points_to_px(w_pts, zoom, dpi)
    plain = points_to_px(w_pts, 100, dpi)
    got = r - l
    if abs(float(zoom) - 100) > 0.5 and want > 4 and abs(got - want) > max(2.0, 0.12 * want) \
            and abs(got - plain) <= max(2.0, 0.12 * plain):
        f = float(zoom) / 100.0
        l, r = x0 + (l - x0) * f, x0 + (r - x0) * f
        t, b = y0 + (t - y0) * f, y0 + (b - y0) * f
    if logical_win and physical_win:
        lw, lh = logical_win[2] - logical_win[0], logical_win[3] - logical_win[1]
        pw, ph = physical_win[2] - physical_win[0], physical_win[3] - physical_win[1]
        if lw > 0 and lh > 0 and (abs(lw - pw) > 2 or abs(lh - ph) > 2):
            sx, sy = pw / lw, ph / lh
            l = physical_win[0] + (l - logical_win[0]) * sx
            r = physical_win[0] + (r - logical_win[0]) * sx
            t = physical_win[1] + (t - logical_win[1]) * sy
            b = physical_win[1] + (b - logical_win[1]) * sy
    return (l, t, r, b)


def inside(rect, win, slack: int = 4):
    """The rectangle cut to Excel's window, or None if it isn't in it."""
    l, t, r, b = rect
    if r - l < 3 or b - t < 3:
        return None
    if l < win[0] - slack or t < win[1] - slack or r > win[2] + slack or b > win[3] + slack:
        # Partly outside (a cell at the edge of the grid) is cut; fully outside is refused.
        if r <= win[0] or l >= win[2] or b <= win[1] or t >= win[3]:
            return None
        if (min(r, win[2]) - max(l, win[0])) < 0.5 * (r - l) or \
                (min(b, win[3]) - max(t, win[1])) < 0.5 * (b - t):
            return None
    return (round(max(l, win[0])), round(max(t, win[1])),
            round(min(r, win[2])), round(min(b, win[3])))


# Windows calls for the scaling check. Run on a worker thread only.
from .winapi import load_dll as _load_dll
_user32 = _load_dll("user32")
for _name, _res, _args in (
        ("GetWindowRect", wt.BOOL, [wt.HWND, ctypes.c_void_p]),
        ("GetDpiForWindow", wt.UINT, [wt.HWND]),
        ("GetWindowDpiAwarenessContext", ctypes.c_void_p, [wt.HWND]),
        ("SetThreadDpiAwarenessContext", ctypes.c_void_p, [ctypes.c_void_p])):
    _fn = getattr(_user32, _name)
    _fn.restype, _fn.argtypes = _res, _args


def window_rects(hwnd: int):
    """Excel's window in its own units and in real pixels, and its DPI. Excel on a 125%
    screen may work in 96-DPI units that Windows stretches (its "compatibility" mode)."""
    from .winapi import RECT
    phys, logi = RECT(), RECT()
    if not _user32.GetWindowRect(hwnd, ctypes.byref(phys)):
        return None, None, 96
    ctx = _user32.GetWindowDpiAwarenessContext(hwnd)
    old = _user32.SetThreadDpiAwarenessContext(ctx) if ctx else None
    try:
        ok = _user32.GetWindowRect(hwnd, ctypes.byref(logi))
    finally:
        if old:
            _user32.SetThreadDpiAwarenessContext(old)
    dpi = int(_user32.GetDpiForWindow(hwnd) or 96)
    return (logi.tuple() if ok else None), phys.tuple(), dpi


def _pane_for(win, row: int, col: int):
    """The pane (frozen panes split the window into up to four) showing the cell."""
    panes = win.Panes
    for i in range(1, int(panes.Count) + 1):
        pane = panes(i)
        vis = pane.VisibleRange
        r0, c0 = int(vis.Row), int(vis.Column)
        r1, c1 = r0 + int(vis.Rows.Count) - 1, c0 + int(vis.Columns.Count) - 1
        if r0 <= row <= r1 and c0 <= col <= c1:
            return pane
    return None


def locate(excel, plan: Plan, stop: Stop, *, scroll: bool = False, rects=window_rects,
           sleep=time.sleep):
    """Where `stop` is on the screen in real pixels, or (None, why). why is "off screen",
    "moved" (another workbook or sheet is in front now) or "outside"."""
    def read():
        wb = excel.ActiveWorkbook
        if wb is None or str(wb.FullName) != plan.path or str(excel.ActiveSheet.Name) != plan.sheet:
            return "moved"
        win = excel.ActiveWindow
        pane = _pane_for(win, stop.row, stop.col)
        if pane is None and scroll:
            # Only when he allowed it: bring the cell into view, a little in from the edge.
            win.ScrollRow = max(1, stop.row - 4)
            win.ScrollColumn = max(1, stop.col - 2)
            pane = _pane_for(win, stop.row, stop.col)
        if pane is None:
            return "off screen"
        rng = excel.ActiveSheet.Range(stop.cell)
        left, top = float(rng.Left), float(rng.Top)
        width, height = float(rng.Width), float(rng.Height)
        edges = (pane.PointsToScreenPixelsX(left), pane.PointsToScreenPixelsY(top),
                 pane.PointsToScreenPixelsX(left + width),
                 pane.PointsToScreenPixelsY(top + height))
        origin = (pane.PointsToScreenPixelsX(0), pane.PointsToScreenPixelsY(0))
        return edges, origin, (width, height), float(win.Zoom), int(excel.Hwnd)

    got = _retry(read, sleep, "cell position")
    if isinstance(got, str):
        return None, got
    edges, origin, size, zoom, hwnd = got
    logical, physical, dpi = rects(hwnd)
    if physical is None:
        return None, "outside"
    # A minimised Excel sits far off every screen, so `inside` refuses it.
    rect = fix_rect(edges, origin=origin, size_pts=size, zoom=zoom, dpi=dpi,
                    logical_win=logical, physical_win=physical)
    placed = inside(rect, physical)
    return (placed, "") if placed else (None, "outside")


def cell_on_screen(path: str, cell: str, sheet: str = "", *, excel=None, rects=window_rects):
    """One cell's place on the screen in real pixels, for a card's arrow (cost plan lever
    8), or None. Only when that workbook and sheet are in front and the cell is showing:
    it never scrolls, selects or changes anything."""
    m = re.fullmatch(r"\$?([A-Za-z]{1,3})\$?(\d{1,7})", (cell or "").strip())
    if not m or not path:
        return None
    try:
        with _Excel(excel) as xl:
            name = sheet or str(xl.ActiveSheet.Name)
            plan = Plan(workbook="", path=path, sheet=name)
            stop = Stop(key="input", row=int(m.group(2)), col=_col_index(m.group(1)), label="")
            rect, why = locate(xl, plan, stop, scroll=False, rects=rects,
                               sleep=lambda s: None)
    except Exception:
        log.info("tour: a card's cell couldn't be placed", exc_info=True)
        return None
    if rect is None:
        log.info("tour: a card's cell isn't placed (%s)", why)
    return rect


# --- reading the sheet in front -----------------------------------------------------------

def read_plan(excel, cfg, *, sleep=time.sleep, rects=window_rects) -> Plan | str:
    """Read the sheet in front, pick its key cells, and check which are on the screen.
    Returns a Plan, or a short sentence for the panel when there is nothing to tour."""
    def meta():
        wb = excel.ActiveWorkbook
        if wb is None:
            return None
        ws = excel.ActiveSheet
        used = ws.UsedRange
        return wb, str(wb.FullName), str(wb.Name), ws, str(ws.Name), str(used.Address), used

    got = _retry(meta, sleep, "workbook info")
    if got is None:
        return "No workbook is open in Excel, so there is no model to walk through."
    wb, path, name, ws, sheet, address, used = got
    r1, c1, r2, c2 = _parse_address(address)
    rng = used
    if r2 - r1 + 1 > MAX_ROWS or c2 - c1 + 1 > MAX_COLS:
        r2, c2 = min(r2, r1 + MAX_ROWS - 1), min(c2, c1 + MAX_COLS - 1)
        sub = f"{_col_letter(c1)}{r1}:{_col_letter(c2)}{r2}"
        rng = _retry(lambda: ws.Range(sub), sleep, "range")
    formulas, values = _retry(lambda: (rng.Formula, rng.Value), sleep, "cell read")
    fgrid, vgrid = _grid(formulas), _grid(values)
    cells: dict = {}
    for i, frow in enumerate(fgrid):
        vrow = vgrid[i] if i < len(vgrid) else []
        for j, f in enumerate(frow):
            v = _excel_value(vrow[j] if j < len(vrow) else None)
            f = f if isinstance(f, str) and f.startswith("=") else None
            if f is not None or (v is not None and v != ""):
                cells[(r1 + i, c1 + j)] = (f, v)
    stops = pick_stops(cells, int(cfg.tour.max_stops))
    plan = Plan(workbook=name, path=path, sheet=sheet)
    if not stops:
        return (f"I couldn't find the key cells on the sheet in front ({sheet}): no "
                "growth, margin, WACC or value labels next to numbers. The tour works on "
                "the sheet that is showing.")
    for s in stops:
        try:
            s.text = str(_retry(lambda s=s: ws.Range(s.cell).Text, sleep, "cell text")).strip()
        except Exception:
            s.text = ""
        if not s.text or s.text.startswith("#"):         # "####": the column is too narrow
            s.text = ""
            s.text = _shown(s)
    plan.hwnd = int(_retry(lambda: excel.Hwnd, sleep, "window"))
    for s in stops:
        rect, why = locate(excel, plan, s, scroll=False, rects=rects, sleep=sleep)
        if rect is None and why == "off screen" and not bool(cfg.tour.scroll_to_cells):
            plan.skipped.append(s)
        else:
            plan.stops.append(s)
    if not plan.stops:
        names = ", ".join(f"{s.cell} {s.label}" for s in plan.skipped[:4])
        return (f"The key cells on {sheet} are off the screen ({names}). Scroll to them, "
                "or allow scrolling in config.toml ([tour] scroll_to_cells = true).")
    return plan


class _Excel:
    """COM for one worker thread, attached to the Excel that is already open (never a
    new one). A fake Excel for tests is passed straight through."""

    def __init__(self, fake=None):
        self.fake = fake
        self.app = None

    def __enter__(self):
        if self.fake is not None:
            return self.fake
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        self.app = win32com.client.GetActiveObject("Excel.Application")
        return self.app

    def __exit__(self, *exc):
        if self.fake is None:
            import pythoncom
            self.app = None
            pythoncom.CoUninitialize()
        return False


# --- stepping through it (Qt thread) -----------------------------------------------------

class TourRunner(QObject):
    """Runs one tour at a time. Reading Excel happens on worker threads; their results
    come back through signals, so only the Qt thread touches the pointer and the panel.

    show(card) -> bool    shows the ring and the bubble for one stop
    hide()                takes them away
    note(headline, points, where)   a card in the panel
    hold(seconds)         keeps the watcher from looking while the ring is up
    foreground()          the window in front (winapi.Window or None)
    writer(plan) -> str   fills the lines (one Haiku call, or local wording)"""

    _ready = Signal(int, object)
    _placed = Signal(int, int, object, str)

    def __init__(self, cfg, *, show, hide, note, hold, foreground, writer, excel=None,
                 run_async=None, rects=window_rects, sleep=time.sleep):
        super().__init__()
        self.cfg = cfg
        self.show, self.hide, self.note, self.hold = show, hide, note, hold
        self.foreground, self.writer = foreground, writer
        self.excel = excel
        self.rects = rects
        self.sleep = sleep
        self.run_async = run_async or self._thread
        self.plan: Plan | None = None
        self.index = -1
        self.shown = 0
        self.busy = False           # reading the workbook
        self._token = 0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.next)
        self._ready.connect(self._on_ready)
        self._placed.connect(self._on_placed)

    @property
    def running(self) -> bool:
        return self.plan is not None or self.busy

    @staticmethod
    def _thread(fn) -> None:
        threading.Thread(target=fn, name="tour", daemon=True).start()

    def request(self, text: str = "") -> None:
        """What Jarvis heard: "" (or "start") starts, "next" moves on, "stop" ends."""
        word = (text or "").strip().lower()
        if word in ("stop", "off", "end", "cancel"):
            self.stop()
        elif word in ("next", "skip"):
            self.next()                 # nothing when no tour is running
        else:
            self.start()

    def start(self) -> None:
        if self.running:
            self.stop()
        win = self.foreground()
        if win is None or win.exe != "excel.exe":
            self.note("Open your model in Excel first",
                      ["The tour walks through the sheet in Excel. Click into Excel so it "
                       "is in front, then ask again."])
            return
        self._token += 1
        token = self._token
        self.busy = True
        log.info("tour: reading the workbook")
        self.run_async(lambda: self._read(token))

    def _read(self, token: int) -> None:
        """Worker thread."""
        try:
            with _Excel(self.excel) as excel:
                plan = read_plan(excel, self.cfg, sleep=self.sleep, rects=self.rects)
            if isinstance(plan, Plan):
                plan.how = self.writer(plan)
        except Exception as e:
            log.exception("tour: reading the workbook failed")
            # Excel's "busy" is a COM code ("Call was rejected by callee"), not a word in
            # the message, so the code is checked.
            busy = _hresult(e) in _CALL_REJECTED or "busy" in str(e).lower()
            plan = ("Excel didn't answer, so the tour can't start. If a cell is being "
                    "edited, press Enter or Esc and ask again." if busy
                    else f"The tour couldn't read the workbook ({type(e).__name__}).")
        self._ready.emit(token, plan)

    def _on_ready(self, token: int, plan) -> None:
        if token != self._token:
            return
        self.busy = False
        if isinstance(plan, str):
            self.note("The model tour can't start", [plan])
            return
        self.plan = plan
        self.index = -1
        self.shown = 0
        points = [f"__{s.cell}__ {s.line}" for s in plan.stops]
        if plan.skipped:
            names = ", ".join(f"{s.cell} {s.label}" for s in plan.skipped[:5])
            points.append(f"Skipped, off the screen: {names}. Scroll to them, or allow "
                          "scrolling ([tour] scroll_to_cells in config.toml).")
        self.note(f"Model tour: {len(plan.stops)} stops", points,
                  f"{plan.workbook} {chr(0xB7)} {plan.sheet}")
        log.info("tour: %d stops, %d skipped, lines: %s", len(plan.stops), len(plan.skipped),
                 plan.how)
        self.next()

    def next(self) -> None:
        if self.plan is None:
            return
        self._timer.stop()
        self.index += 1
        if self.index >= len(self.plan.stops):
            log.info("tour: done, %d stops shown", self.shown)
            self.stop()
            return
        token, index, plan = self._token, self.index, self.plan
        stop = plan.stops[index]
        scroll = bool(self.cfg.tour.scroll_to_cells)

        def work():
            try:
                with _Excel(self.excel) as excel:
                    rect, why = locate(excel, plan, stop, scroll=scroll, rects=self.rects,
                                       sleep=self.sleep)
            except Exception as e:
                log.warning("tour: placing %s failed (%s)", stop.cell, type(e).__name__)
                rect, why = None, "error"
            self._placed.emit(token, index, rect, why)

        self.run_async(work)

    def _on_placed(self, token: int, index: int, rect, why: str) -> None:
        if token != self._token or self.plan is None or index != self.index:
            return
        plan = self.plan
        if rect is None:
            if why == "moved":
                self.stop()
                self.note("The model tour stopped",
                          [f"Another sheet or workbook is in front now. Go back to "
                           f"**{plan.sheet}** and ask again to restart it."])
                return
            log.info("tour: %s skipped (%s)", plan.stops[index].cell, why)
            self.next()
            return
        stop = plan.stops[index]
        card = {"id": f"tour-{token}-{index}", "kind": "tour", "tour": True,
                "ts": time.time(), "headline": stop.label, "points": [stop.line],
                "cell": f"{plan.sheet}!{stop.cell}",
                "step": f"{index + 1} of {len(plan.stops)}", "target": tuple(rect)}
        if not self.show(card):
            self.next()
            return
        self.shown += 1
        step = float(self.cfg.tour.step_s)
        self.hold(step + 2.0)
        self._timer.start(int(step * 1000))

    def stop(self) -> None:
        was = self.running
        self._token += 1
        self._timer.stop()
        self.plan = None
        self.busy = False
        self.index = -1
        if was:
            self.hide()
            log.info("tour: stopped")
