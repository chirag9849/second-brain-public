"""Excel formulas, read on this PC: tokens, a small parser, references and a calculator.

Used by the model check (modelcheck.py). Pure Python, no Excel needed, so it runs and is
tested on any machine. It covers what financial models use: cell and range references
(also on other sheets and in other workbooks), defined names, the operators, and the
common functions. A function it does not know gives "no value" (None); the checks then
stay quiet about that cell rather than guess.

Nothing here changes a workbook. The calculator is only needed for a file saved by a
program other than Excel (no saved results); Excel's own results are used when present.
"""
from __future__ import annotations

import math
import statistics
import re
from dataclasses import dataclass
from datetime import date, datetime

ERRORS = ("#REF!", "#DIV/0!", "#N/A", "#NAME?", "#NUM!", "#VALUE!", "#NULL!",
          "#SPILL!", "#CALC!", "#GETTING_DATA")
VOLATILE = frozenset({"OFFSET", "INDIRECT", "NOW", "TODAY", "RAND", "RANDBETWEEN",
                      "CELL", "INFO", "RANDARRAY"})
MAX_RANGE_CELLS = 200_000


class XLError(str):
    """An Excel error value such as #DIV/0!. A str, so it prints as Excel shows it."""


def is_error(v) -> bool:
    return isinstance(v, str) and v in ERRORS


def col_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


def col_letter(n: int) -> str:
    s = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        s = chr(65 + rem) + s
    return s


def addr(row: int, col: int) -> str:
    return f"{col_letter(col)}{row}"


# --- references --------------------------------------------------------------------------

@dataclass(frozen=True)
class Ref:
    """One reference in a formula: a cell (r1 == r2, c1 == c2) or a rectangle.
    sheet is None for the formula's own sheet; book is set for another workbook."""
    sheet: str | None
    r1: int
    c1: int
    r2: int
    c2: int
    ar1: bool = False       # $ before the row / column of each corner
    ac1: bool = False
    ar2: bool = False
    ac2: bool = False
    book: str | None = None
    whole: str = ""         # "col" for A:A, "row" for 3:3

    @property
    def is_cell(self) -> bool:
        return self.r1 == self.r2 and self.c1 == self.c2 and not self.whole

    @property
    def size(self) -> int:
        return (self.r2 - self.r1 + 1) * (self.c2 - self.c1 + 1)

    def r1c1(self, row: int, col: int, own_sheet: str = "") -> str:
        """The reference as R1C1 text relative to (row, col): the same in every cell
        that was filled from the same formula."""
        def part(r, c, ar, ac):
            rs = f"R{r}" if ar else f"R[{r - row}]"
            cs = f"C{c}" if ac else f"C[{c - col}]"
            return rs + cs
        sheet = ""
        if self.book:
            sheet = f"[{self.book.lower()}]"
        if self.sheet is not None and self.sheet.lower() != own_sheet.lower():
            sheet += self.sheet.lower() + "!"
        if self.is_cell:
            return sheet + part(self.r1, self.c1, self.ar1, self.ac1)
        return (sheet + part(self.r1, self.c1, self.ar1, self.ac1) + ":"
                + part(self.r2, self.c2, self.ar2, self.ac2))

    def cells(self):
        for r in range(self.r1, self.r2 + 1):
            for c in range(self.c1, self.c2 + 1):
                yield r, c


# --- tokens ------------------------------------------------------------------------------

_SHEET = r"(?:'(?:[^']|'')+'|[A-Za-z_À-￿][\w.À-￿]*|\[[^\]]+\][\w.]+)"
_CELL = r"\$?[A-Za-z]{1,3}\$?\d{1,7}"
_TOKEN = re.compile(
    r"""
    (?P<ws>\s+)
  | (?P<str>"(?:[^"]|"")*")
  | (?P<err>\#(?:REF!|DIV/0!|N/A|NAME\?|NUM!|VALUE!|NULL!|SPILL!|CALC!))
  | (?P<ref>(?:(?P<sheet>""" + _SHEET + r""")!)?
        (?:(?P<a>""" + _CELL + r""")(?::(?P<b>""" + _CELL + r"""))?
         |(?P<cc>\$?[A-Za-z]{1,3}:\$?[A-Za-z]{1,3})(?![\w(])
         |(?P<rr>\$?\d{1,7}:\$?\d{1,7})(?![\w(]))
        (?![\w(!.]))
  | (?P<num>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
  | (?P<fn>[A-Za-z_][\w.]*(?=\())
  | (?P<bool>(?:TRUE|FALSE)(?![\w(]))
  | (?P<name>[A-Za-z_\\][\w.]*)
  | (?P<op><=|>=|<>|[-+*/^&=<>%])
  | (?P<lp>\()
  | (?P<rp>\))
  | (?P<sep>[,;])
  | (?P<other>.)
    """, re.VERBOSE)

_CELL_RE = re.compile(r"(\$?)([A-Za-z]{1,3})(\$?)(\d{1,7})")


def _sheet_name(raw: str | None) -> tuple[str | None, str | None]:
    """(book, sheet) from the part before '!'."""
    if raw is None:
        return None, None
    s = raw
    if s.startswith("'") and s.endswith("'"):
        s = s[1:-1].replace("''", "'")
    book = None
    m = re.match(r"^(.*)\[([^\]]+)\](.*)$", s)
    if m:
        book = (m.group(1) + m.group(2)).strip() or m.group(2)
        s = m.group(3)
    elif re.fullmatch(r"\d+", s):
        # [1]Sheet1 is how openpyxl keeps an external link: "1" is the link's number.
        pass
    return book, s


def _parse_ref(m: re.Match) -> Ref | None:
    book, sheet = _sheet_name(m.group("sheet"))
    a, b, cc, rr = m.group("a"), m.group("b"), m.group("cc"), m.group("rr")
    if a:
        m1 = _CELL_RE.fullmatch(a)
        m2 = _CELL_RE.fullmatch(b) if b else m1
        r1, c1 = int(m1.group(4)), col_index(m1.group(2))
        r2, c2 = int(m2.group(4)), col_index(m2.group(2))
        if c1 > 16384 or c2 > 16384:
            return None
        return Ref(sheet, min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2),
                   bool(m1.group(3)), bool(m1.group(1)), bool(m2.group(3)), bool(m2.group(1)),
                   book)
    if cc:
        x, y = cc.split(":")
        c1, c2 = col_index(x.lstrip("$")), col_index(y.lstrip("$"))
        return Ref(sheet, 1, min(c1, c2), 1_048_576, max(c1, c2), True, x.startswith("$"),
                   True, y.startswith("$"), book, "col")
    if rr:
        x, y = rr.split(":")
        r1, r2 = int(x.lstrip("$")), int(y.lstrip("$"))
        return Ref(sheet, min(r1, r2), 1, max(r1, r2), 16384, x.startswith("$"), True,
                   y.startswith("$"), True, book, "row")
    return None


def tokenize(formula: str) -> list[tuple[str, object]]:
    """[(kind, value)] for a formula (with or without the leading '=')."""
    text = formula[1:] if formula.startswith("=") else formula
    out: list[tuple[str, object]] = []
    pos = 0
    n = len(text)
    while pos < n:
        m = _TOKEN.match(text, pos)
        if m is None:           # can't happen: "other" matches any character
            break
        pos = m.end()
        kind = m.lastgroup
        if kind in ("ws",):
            continue
        if kind in ("sheet", "a", "b", "cc", "rr"):
            kind = "ref"
        if kind == "ref":
            ref = _parse_ref(m)
            out.append(("ref", ref) if ref is not None else ("name", m.group(0)))
        elif kind == "str":
            out.append(("str", m.group(0)[1:-1].replace('""', '"')))
        elif kind == "num":
            out.append(("num", float(m.group(0))))
        elif kind == "fn":
            name = m.group(0).upper()
            if name.startswith("_XLFN."):
                name = name[6:]
            if name.startswith("_XLWS."):
                name = name[6:]
            out.append(("fn", name))
        elif kind == "bool":
            out.append(("bool", m.group(0) == "TRUE"))
        elif kind == "err":
            out.append(("err", XLError(m.group(0))))
        elif kind == "name":
            out.append(("name", m.group(0)))
        else:
            out.append((kind, m.group(0)))
    return out


# --- parser ------------------------------------------------------------------------------
# AST nodes are tuples: ("num", v) ("str", s) ("bool", b) ("err", e) ("ref", Ref)
# ("name", n) ("neg", x) ("pos", x) ("pct", x) ("bin", op, a, b) ("fn", NAME, [args])

_BIN = {"=": 1, "<>": 1, "<": 1, ">": 1, "<=": 1, ">=": 1, "&": 2, "+": 3, "-": 3,
        "*": 4, "/": 4, "^": 5}


class ParseError(ValueError):
    pass


class _Parser:
    def __init__(self, toks):
        self.t = toks
        self.i = 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else ("end", None)

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def expr(self, min_prec: int = 0):
        left = self.unary()
        while True:
            kind, val = self.peek()
            if kind != "op" or val not in _BIN:
                break
            prec = _BIN[val]
            if prec < min_prec:
                break
            self.take()
            # ^ is left-associative in Excel too
            right = self.expr(prec + 1)
            left = ("bin", val, left, right)
        return left

    def unary(self):
        kind, val = self.peek()
        if kind == "op" and val in ("-", "+"):
            self.take()
            inner = self.unary()
            return ("neg", inner) if val == "-" else ("pos", inner)
        node = self.primary()
        while self.peek() == ("op", "%"):
            self.take()
            node = ("pct", node)
        return node

    def primary(self):
        kind, val = self.take()
        if kind in ("num", "str", "bool", "err", "ref", "name"):
            return (kind, val)
        if kind == "lp":
            node = self.expr()
            if self.take()[0] != "rp":
                raise ParseError("missing )")
            return node
        if kind == "fn":
            if self.take()[0] != "lp":
                raise ParseError("function without (")
            args = []
            if self.peek()[0] == "rp":
                self.take()
                return ("fn", val, args)
            while True:
                if self.peek()[0] in ("sep", "rp"):
                    args.append(("missing",))
                else:
                    args.append(self.expr())
                k = self.take()[0]
                if k == "rp":
                    break
                if k != "sep":
                    raise ParseError("bad argument list")
            return ("fn", val, args)
        raise ParseError(f"unexpected {kind}")


def parse(formula: str):
    """The formula's AST, or raises ParseError."""
    toks = tokenize(formula)
    if any(k == "other" for k, _ in toks):
        raise ParseError("unknown character")
    if any(k == "lp" for k, _ in toks) and False:
        pass
    p = _Parser(toks)
    node = p.expr()
    if p.i != len(toks):
        raise ParseError("trailing tokens")
    return node


def walk(node):
    """Every node of an AST, depth first."""
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        k = n[0]
        if k in ("neg", "pos", "pct"):
            stack.append(n[1])
        elif k == "bin":
            stack.append(n[3])
            stack.append(n[2])
        elif k == "fn":
            stack.extend(reversed(n[2]))


def signed_terms(node, sign: int = 1, out=None):
    """The terms of a sum at the top of a formula, with their sign: "=A1-B1+C1" gives
    [(+1, A1), (-1, B1), (+1, C1)]. Inside SUM(...) every term is +1. Stops at anything
    that is not + or - (a product is one term)."""
    if out is None:
        out = []
    k = node[0]
    if k == "bin" and node[1] in ("+", "-"):
        signed_terms(node[2], sign, out)
        signed_terms(node[3], sign if node[1] == "+" else -sign, out)
    elif k == "neg":
        signed_terms(node[1], -sign, out)
    elif k == "pos":
        signed_terms(node[1], sign, out)
    elif k == "fn" and node[1] == "SUM":
        for a in node[2]:
            signed_terms(a, sign, out)
    else:
        out.append((sign, node))
    return out


def if_depth(node) -> int:
    """How deeply IF functions are nested inside each other."""
    best = 0
    stack = [(node, 0)]
    while stack:
        n, d = stack.pop()
        k = n[0]
        if k == "fn":
            nd = d + 1 if n[1] in ("IF", "IFS") else d
            best = max(best, nd)
            for a in n[2]:
                stack.append((a, nd))
        elif k == "bin":
            stack.append((n[2], d))
            stack.append((n[3], d))
        elif k in ("neg", "pos", "pct"):
            stack.append((n[1], d))
    return best


def pattern(tokens, row: int, col: int, own_sheet: str, *, numbers: bool = True) -> str:
    """The formula in R1C1 form: cells filled from one formula give the same text.
    numbers=False writes every typed number as N (the shape of the formula)."""
    parts = []
    for kind, val in tokens:
        if kind == "ref":
            parts.append(val.r1c1(row, col, own_sheet))
        elif kind == "num":
            parts.append(repr(val) if numbers else "N")
        elif kind == "str":
            parts.append('"' + val + '"')
        elif kind == "name":
            parts.append(val.lower())
        else:
            parts.append(str(val))
    return " ".join(parts)


# --- calculator --------------------------------------------------------------------------

class _Cycle(Exception):
    pass


def _num(v):
    """A value as a number for arithmetic, or an error / None."""
    if v is None:
        return 0.0
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, datetime):
        return (v - datetime(1899, 12, 30)).total_seconds() / 86400.0
    if isinstance(v, date):
        return float((v - date(1899, 12, 30)).days)
    if is_error(v):
        return XLError(v)
    if isinstance(v, str):
        try:
            return float(v.replace(",", ""))
        except ValueError:
            return XLError("#VALUE!")
    return None


def _flat(args):
    for a in args:
        if isinstance(a, list):
            for row in a:
                if isinstance(row, list):
                    yield from row
                else:
                    yield row
        else:
            yield a


def _nums(args, *, strict_scalars=True):
    """Numbers in the arguments the way SUM sees them: in ranges only real numbers."""
    out = []
    for a in args:
        if isinstance(a, list):
            for v in _flat([a]):
                if is_error(v):
                    return XLError(v)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    out.append(float(v))
        else:
            x = _num(a)
            if isinstance(x, XLError):
                return x
            if x is not None:
                out.append(x)
    return out


def _irr(values, guess=0.1):
    vals = [v for v in values if isinstance(v, (int, float))]
    if len(vals) < 2:
        return XLError("#NUM!")

    def npv(r):
        return sum(v / (1 + r) ** i for i, v in enumerate(vals))
    lo, hi = -0.99, 10.0
    flo, fhi = npv(lo), npv(hi)
    if flo * fhi > 0:
        return XLError("#NUM!")
    for _ in range(200):
        mid = (lo + hi) / 2
        fm = npv(mid)
        if abs(fm) < 1e-9:
            return mid
        if flo * fm < 0:
            hi, fhi = mid, fm
        else:
            lo, flo = mid, fm
    return (lo + hi) / 2


class Calculator:
    """Works out formula results for a workbook whose file has none saved.

    `get(sheet, r, c)` returns a cell's (formula AST or None, typed value). Circular
    references are calculated like Excel's iterative calculation (100 rounds), so a model
    with a deliberate circle (interest on average debt) still gets numbers."""

    def __init__(self, book):
        self.book = book
        self.values: dict = {}

    def evaluate_all(self, order, cycles) -> dict:
        """order: (sheet, r, c) keys in calculation order (precedents first). cycles: a
        set of keys that are part of a circle; those get extra rounds."""
        for key in order:
            self.values[key] = self._cell(key)
        if cycles:
            ring = [k for k in order if k in cycles]
            for _ in range(100):
                delta = 0.0
                for key in ring:
                    old = self.values.get(key)
                    new = self._cell(key)
                    self.values[key] = new
                    if isinstance(old, float) and isinstance(new, float):
                        delta = max(delta, abs(old - new))
                    elif old != new:
                        delta = 1.0
                # the cells that read the circle follow it
                for key in order:
                    if key not in cycles:
                        self.values[key] = self._cell(key)
                if delta < 1e-7:
                    break
        return self.values

    def _cell(self, key):
        cell = self.book.cell(*key)
        if cell is None:
            return None
        if cell.ast is None:
            if cell.formula is not None:
                return None             # a formula we could not read
            return cell.value
        try:
            v = self._ev(cell.ast, key[0])
        except (RecursionError, ParseError):
            return None
        if isinstance(v, list):
            v = v[0][0] if v and v[0] else None
        if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
            return XLError("#NUM!")
        return v

    def value(self, sheet, r, c):
        key = (sheet, r, c)
        if key in self.values:
            return self.values[key]
        cell = self.book.cell(sheet, r, c)
        if cell is None:
            return None
        if cell.formula is None:
            return cell.value
        return None

    def _range(self, ref: Ref, sheet: str):
        if ref.book:
            return None
        sh = ref.sheet if ref.sheet is not None else sheet
        sh = self.book.sheet_key(sh)
        if sh is None:
            return XLError("#REF!")
        if ref.is_cell:
            return self.value(sh, ref.r1, ref.c1)
        r2, c2 = ref.r2, ref.c2
        if ref.whole:
            r2 = min(r2, self.book.max_row(sh))
            c2 = min(c2, self.book.max_col(sh))
        if (r2 - ref.r1 + 1) * (c2 - ref.c1 + 1) > MAX_RANGE_CELLS:
            return None
        return [[self.value(sh, r, c) for c in range(ref.c1, c2 + 1)]
                for r in range(ref.r1, r2 + 1)]

    def _ev(self, n, sheet):
        k = n[0]
        if k == "num":
            return n[1]
        if k in ("str", "bool"):
            return n[1]
        if k == "err":
            return n[1]
        if k == "ref":
            return self._range(n[1], sheet)
        if k == "name":
            target = self.book.name_ref(n[1], sheet)
            if target is None:
                return XLError("#NAME?")
            if isinstance(target, Ref):
                return self._range(target, sheet)
            return target
        if k == "missing":
            return None
        if k == "neg":
            x = self._scalar(self._ev(n[1], sheet))
            return x if not isinstance(x, (float, int)) else -x
        if k == "pos":
            return self._ev(n[1], sheet)
        if k == "pct":
            x = self._scalar(self._ev(n[1], sheet))
            return x if not isinstance(x, (float, int)) else x / 100.0
        if k == "bin":
            return self._bin(n[1], self._ev(n[2], sheet), self._ev(n[3], sheet))
        if k == "fn":
            return self._fn(n[1], n[2], sheet)
        return None

    @staticmethod
    def _first(v):
        if isinstance(v, list):
            return v[0][0] if v and v[0] else None
        return v

    def _scalar(self, v):
        v = self._first(v)
        if v is None:
            return 0.0
        x = _num(v)
        return x

    def _bin(self, op, a, b):
        a, b = self._first(a), self._first(b)
        if op == "&":
            if is_error(a):
                return a
            if is_error(b):
                return b
            return _text(a) + _text(b)
        if op in ("=", "<>", "<", ">", "<=", ">="):
            if is_error(a):
                return a
            if is_error(b):
                return b
            x, y = (a if a is not None else 0.0), (b if b is not None else 0.0)
            if isinstance(x, str) or isinstance(y, str):
                x, y = str(x).lower(), str(y).lower()
            else:
                x, y = _num(x), _num(y)
            try:
                return {"=": x == y, "<>": x != y, "<": x < y, ">": x > y,
                        "<=": x <= y, ">=": x >= y}[op]
            except TypeError:
                return XLError("#VALUE!")
        x, y = _num(a), _num(b)
        if x is None or y is None:
            return None
        if isinstance(x, XLError):
            return x
        if isinstance(y, XLError):
            return y
        if op == "+":
            return x + y
        if op == "-":
            return x - y
        if op == "*":
            return x * y
        if op == "/":
            return XLError("#DIV/0!") if y == 0 else x / y
        if op == "^":
            try:
                r = x ** y
            except (OverflowError, ZeroDivisionError):
                return XLError("#NUM!")
            return XLError("#NUM!") if isinstance(r, complex) else r
        return None

    def _fn(self, name, args, sheet):
        if name == "IF":
            cond = self._first(self._ev(args[0], sheet)) if args else None
            if is_error(cond):
                return cond
            c = _num(cond) if not isinstance(cond, str) else bool(cond)
            truthy = bool(c) and not isinstance(c, XLError)
            if truthy:
                return self._ev(args[1], sheet) if len(args) > 1 else True
            return self._ev(args[2], sheet) if len(args) > 2 else False
        if name == "IFERROR":
            v = self._first(self._ev(args[0], sheet))
            if is_error(v):
                return self._ev(args[1], sheet) if len(args) > 1 else None
            return v
        vals = [self._ev(a, sheet) for a in args]
        if any(v is None and a[0] == "ref" and not a[1].is_cell for v, a in zip(vals, args)):
            return None
        if name in ("SUM", "AVERAGE", "MIN", "MAX", "COUNT", "PRODUCT", "MEDIAN"):
            nums = _nums(vals)
            if isinstance(nums, XLError):
                return nums
            if name == "SUM":
                return float(sum(nums))
            if name == "COUNT":
                return float(len(nums))
            if name == "PRODUCT":
                return float(math.prod(nums)) if nums else 0.0
            if not nums:
                return XLError("#DIV/0!") if name == "AVERAGE" else 0.0
            if name == "MEDIAN":
                return float(statistics.median(nums))
            return {"AVERAGE": sum(nums) / len(nums), "MIN": min(nums), "MAX": max(nums)}[name]
        if name == "COUNTA":
            return float(sum(1 for v in _flat(vals) if v is not None and v != ""))
        if name == "SUMPRODUCT":
            arrays = [list(_flat([v])) for v in vals]
            if not arrays or len({len(a) for a in arrays}) != 1:
                return XLError("#VALUE!")
            total = 0.0
            for items in zip(*arrays):
                p = 1.0
                for x in items:
                    p *= x if isinstance(x, (int, float)) and not isinstance(x, bool) else 0.0
                total += p
            return total
        scal = [self._first(v) for v in vals]
        for v in scal:
            if is_error(v) and name not in ("ISERROR", "ISNUMBER", "ISBLANK"):
                return v
        if name in ("ABS", "ROUND", "ROUNDUP", "ROUNDDOWN", "INT", "SQRT", "LN", "EXP",
                    "POWER", "MOD", "SIGN", "LOG", "LOG10"):
            xs = [_num(v) for v in scal]
            if any(x is None for x in xs):
                return None
            for x in xs:
                if isinstance(x, XLError):
                    return x
            try:
                if name == "ABS":
                    return abs(xs[0])
                if name in ("ROUND", "ROUNDUP", "ROUNDDOWN"):
                    d = int(xs[1]) if len(xs) > 1 else 0
                    f = 10.0 ** d
                    if name == "ROUND":
                        return math.floor(abs(xs[0]) * f + 0.5) / f * (1 if xs[0] >= 0 else -1)
                    if name == "ROUNDUP":
                        return math.ceil(abs(xs[0]) * f) / f * (1 if xs[0] >= 0 else -1)
                    return math.floor(abs(xs[0]) * f) / f * (1 if xs[0] >= 0 else -1)
                if name == "INT":
                    return float(math.floor(xs[0]))
                if name == "SQRT":
                    return math.sqrt(xs[0]) if xs[0] >= 0 else XLError("#NUM!")
                if name == "LN":
                    return math.log(xs[0]) if xs[0] > 0 else XLError("#NUM!")
                if name in ("LOG", "LOG10"):
                    base = xs[1] if len(xs) > 1 and name == "LOG" else 10.0
                    return math.log(xs[0], base) if xs[0] > 0 else XLError("#NUM!")
                if name == "EXP":
                    return math.exp(xs[0])
                if name == "POWER":
                    return xs[0] ** xs[1]
                if name == "MOD":
                    return XLError("#DIV/0!") if xs[1] == 0 else xs[0] % xs[1]
                if name == "SIGN":
                    return float((xs[0] > 0) - (xs[0] < 0))
            except (OverflowError, ValueError, IndexError):
                return XLError("#NUM!")
        if name in ("AND", "OR"):
            bs = [bool(_num(v)) for v in _flat(vals) if v is not None]
            return all(bs) if name == "AND" else any(bs)
        if name == "NOT":
            return not bool(_num(scal[0]))
        if name == "NPV":
            r = _num(scal[0])
            flows = _nums(vals[1:])
            if isinstance(flows, XLError):
                return flows
            return sum(v / (1 + r) ** (i + 1) for i, v in enumerate(flows))
        if name == "IRR":
            return _irr(list(_flat([vals[0]])))
        if name == "INDEX":
            arr = vals[0]
            if not isinstance(arr, list):
                return arr
            r = int(_num(scal[1])) if len(scal) > 1 and scal[1] is not None else 1
            c = int(_num(scal[2])) if len(scal) > 2 and scal[2] is not None else 1
            if len(arr) == 1 and len(scal) == 2:
                r, c = 1, r
            try:
                return arr[r - 1][c - 1]
            except IndexError:
                return XLError("#REF!")
        if name in ("ISERROR", "ISNUMBER", "ISBLANK"):
            v = scal[0]
            if name == "ISERROR":
                return is_error(v)
            if name == "ISNUMBER":
                return isinstance(v, (int, float)) and not isinstance(v, bool)
            return v is None
        if name in ("TODAY", "NOW"):
            return 46000.0
        if name == "YEAR":
            x = _num(scal[0])
            if isinstance(x, float):
                return float((datetime(1899, 12, 30) + _days(x)).year)
            return None
        return None     # a function this calculator does not know: no value


def _days(x):
    from datetime import timedelta
    return timedelta(days=x)


def _text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)
