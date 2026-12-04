"""The local Excel model check (modelcheck.py): the checks, the cards, the runner and the
wiring behind [model_check] enabled. No call to Claude, no real Excel, no real window:
workbooks are built in memory (or written to a temp folder), Excel is a fake object and
Qt runs offscreen. Nothing is written to vault\\ or data\\."""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

from secondbrain import config, modelcheck  # noqa: E402
from secondbrain.modelcalc import col_letter as L  # noqa: E402


def book_of(sheets: dict, path: str = "C:/path/to/test.xlsx") -> modelcheck.Book:
    b = modelcheck.Book(path)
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


def plan(revenue_row=None, cost_row=None, extra=()):
    """A small clean forecast: Inputs sheet plus a five-year plan."""
    yrs = ["Year", 2025, 2026, 2027, 2028, 2029]
    rev = revenue_row or (["Revenue", 100]
                          + [f"={L(c-1)}3*(1+Inputs!$B$2)" for c in range(3, 7)])
    cost = cost_row or (["Costs"] + [f"={L(c)}3*Inputs!$B$3" for c in range(2, 7)])
    rows = [["Plan"], yrs, rev, cost,
            ["Profit"] + [f"={L(c)}3-{L(c)}4" for c in range(2, 7)]] + list(extra)
    return book_of({"Inputs": [["Assumptions"], ["Revenue growth", 0.08],
                               ["Cost % of revenue", 0.6]],
                    "Plan": rows})


def found(book, floor="low"):
    lim = modelcheck.SEVERITY[floor]
    return [f for f in modelcheck.audit(book) if modelcheck.SEVERITY[f.severity] >= lim]


def kinds(book, floor="low"):
    return {(f.check, f.kind) for f in found(book, floor)}


class ChecksTest(unittest.TestCase):
    def test_clean_plan_has_no_cards(self):
        self.assertEqual(found(plan(), "medium"), [])

    def test_typed_number_in_formulas(self):
        rev = ["Revenue", 100] + [f"={L(c-1)}3*1.08" for c in range(3, 7)]
        f = found(plan(revenue_row=rev), "medium")
        self.assertIn("typed_number", {x.check for x in f})

    def test_pattern_break(self):
        rev = ["Revenue", 100] + [f"={L(c-1)}3*(1+Inputs!$B$2)" for c in range(3, 7)]
        rev[4] = "=C3*(1+Inputs!$B$3)"            # D3 uses the cost rate
        self.assertIn("pattern_break", {x.check for x in found(plan(revenue_row=rev),
                                                                  "medium")})

    def test_pasted_value_between_formulas(self):
        cost = ["Costs"] + [f"={L(c)}3*Inputs!$B$3" for c in range(2, 7)]
        cost[3] = 70.0
        self.assertIn(("pasted_value", "hardcode"), kinds(plan(cost_row=cost), "medium"))

    def test_sum_that_leaves_out_a_row(self):
        extra = [["Other income"] + [5] * 5,
                 ["Total income"] + [f"=SUM({L(c)}5:{L(c)}5)" for c in range(2, 7)]]
        # Total income should run over rows 5 and 6
        self.assertIn("sum_range", {x.check for x in found(plan(extra=extra))})

    def test_circle_without_a_switch(self):
        b = plan(extra=[["Interest", "=B8*0.1+B5*0.01", None, None, None, None],
                        ["Debt", "=B7+100"]])
        self.assertIn("circular", {x.check for x in found(b, "medium")})

    def test_bad_references(self):
        extra = [["Check"] + ["=B3/0"] + ["=#REF!+1"] * 4]
        self.assertIn("bad_reference", {x.check for x in found(plan(extra=extra))})

    def test_rate_typed_as_whole_number(self):
        b = book_of({"Inputs": [["Assumptions"], ["Revenue growth", 8],
                                ["Cost % of revenue", 0.6]],
                     "Plan": [
                         ["Plan"], ["Year", 2025, 2026, 2027, 2028, 2029],
                         ["Revenue", 100] + [f"={L(c-1)}3*(1+Inputs!$B$2)" for c in range(3, 7)]]})
        self.assertIn(("sign_units", "whole_pct"), kinds(b, "medium"))

    def test_whole_number_rate_divided_by_100_is_fine(self):
        b = book_of({"Inputs": [["Assumptions"], ["Revenue growth (%)", 8]],
                     "Plan": [["Plan"], ["Year", 2025, 2026, 2027],
                              ["Revenue", 100] + [f"={L(c-1)}3*(1+Inputs!$B$2/100)"
                                                  for c in range(3, 5)]]})
        self.assertNotIn(("sign_units", "whole_pct"), kinds(b))

    def test_the_book_is_never_changed(self):
        rev = ["Revenue", 100] + [f"={L(c-1)}3*1.08" for c in range(3, 7)]
        b = plan(revenue_row=rev)
        before = {(s, k): (c.formula, c.value) for s, sh in b.sheets.items()
                  for k, c in sh.cells.items()}
        modelcheck.audit(b)
        # The calculator may fill results the in-memory copy lacked; formulas and every
        # value that was there stay as they were (and Excel itself is only ever read).
        after = {(s, k): (c.formula, c.value if before[(s, k)][1] is not None else None)
                 for s, sh in b.sheets.items() for k, c in sh.cells.items()
                 if (s, k) in before}
        self.assertEqual(before, after)
        self.assertEqual(set(before), {(s, k) for s, sh in b.sheets.items()
                                       for k in sh.cells})

    def test_repeats_are_one_finding(self):
        rev = ["Revenue", 100] + [f"={L(c-1)}3*1.08" for c in range(3, 7)]
        typed = [f for f in found(plan(revenue_row=rev)) if f.check == "typed_number"]
        self.assertEqual(len(typed), 1)
        self.assertGreaterEqual(len(typed[0].cells), 4)


class CardsTest(unittest.TestCase):
    def finding(self, label="<b>Revenue</b> **x** __y__"):
        return modelcheck.Finding("typed_number", "literal", "high", "Pl<an>", [(3, 3)],
                                  "A number is typed", f"{label} has 1.08",
                                  "why", "fix", group=("row", 3))

    def test_card_shape(self):
        c = modelcheck.card(self.finding(), workbook="m.xlsx", total=7, note="# x")
        self.assertEqual(c["kind"], "check")
        self.assertEqual(c["priority"], "high")
        self.assertEqual(c["note_label"], "Show all (7)")
        self.assertTrue(c["id"].startswith("mc-"))
        self.assertNotIn("action", c)            # it never offers to change a cell

    def test_card_text_is_escaped_in_the_panel(self):
        try:
            from PySide6.QtWidgets import QApplication, QLabel
        except ImportError as e:
            self.skipTest(f"Qt can't load here: {e}")
        from secondbrain.panel import Bus, Panel
        QApplication.instance() or QApplication([])
        panel = Panel(config.load(Path("does-not-exist.toml")), Bus())
        try:
            c = modelcheck.card(self.finding("<script>alert(1)</script>"), workbook="m.xlsx",
                                total=1, note="# list")
            panel.add_card(c)
            texts = " ".join(w.text() for w in panel.findChildren(QLabel))
            self.assertNotIn("<script>", texts)
            self.assertIn("&lt;script&gt;", texts)
        finally:
            panel.deleteLater()


class ShowAllTest(unittest.TestCase):
    def setUp(self):
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError as e:
            self.skipTest(f"Qt can't load here: {e}")
        from secondbrain.panel import Bus, Panel
        self.app = QApplication.instance() or QApplication([])
        self.panel = Panel(config.load(Path("does-not-exist.toml")), Bus())

    def tearDown(self):
        self.panel.deleteLater()

    def test_show_all_opens_the_list_in_the_panel(self):
        from PySide6.QtWidgets import QPushButton
        b = plan(revenue_row=["Revenue", 100] + [f"={L(c-1)}3*1.08" for c in range(3, 7)])
        fs = modelcheck.audit(b)
        c = modelcheck.card(fs[0], workbook="test.xlsx", total=len(fs),
                            note=modelcheck.note_text(fs, "<i>test</i>.xlsx"))
        opened = []
        self.panel.open_note.connect(opened.append)
        self.panel.add_card(c)
        btn = [x for x in self.panel.findChildren(QPushButton)
               if x.text().startswith("Show all")]
        self.assertEqual(len(btn), 1)
        btn[0].click()
        self.assertEqual(opened[0]["id"], c["id"])
        ok, _ = self.panel.show_note_text(opened[0]["note_text"])
        self.assertTrue(ok)
        self.assertFalse(self.panel.note_view.isHidden())
        html = self.panel.note_view.text.toHtml()
        self.assertNotIn("<i>test</i>", html)
        self.panel.close_note()
        self.assertTrue(self.panel.note_view.isHidden())

    def test_presenting_keeps_the_list_closed(self):
        self.panel.presenter = True
        ok, why = self.panel.show_note_text("# list")
        self.assertFalse(ok)
        self.assertIn("present", why)


class FakeRange:
    def __init__(self, address, formula, value, visible="$A$1:$C$3"):
        self.Address, self.Formula, self.Value = address, formula, value
        self._visible = visible

    def SpecialCells(self, kind):
        return FakeRange(self._visible, None, None)


class FakeSheet:
    def __init__(self, name, used):
        self.Name, self.UsedRange, self.Visible = name, used, -1


class FakeExcel:
    def __init__(self, sheets, names=()):
        wb = type("WB", (), {})()
        wb.FullName = "C:\\path\\to\\live.xlsx"
        wb.Worksheets = sheets
        wb.Names = list(names)
        self.ActiveWorkbook = wb


class ReadLiveTest(unittest.TestCase):
    def test_reads_formulas_and_values_from_a_fake_excel(self):
        formulas = (("Year", 2025.0, 2026.0), ("Revenue", 100.0, "=B2*1.1"),
                    ("Cost", "=B2*0.6", "=C2*0.6"))
        values = (("Year", 2025.0, 2026.0), ("Revenue", 100.0, 110.0),
                  ("Cost", 60.0, 66.0))
        xl = FakeExcel([FakeSheet("Plan", FakeRange("$A$1:$C$3", formulas, values))])
        b = modelcheck.read_live(xl)
        self.assertEqual(b.path, "C:\\path\\to\\live.xlsx")
        cell = b.cell("Plan", 2, 3)
        self.assertEqual(cell.formula, "=B2*1.1")
        self.assertEqual(cell.value, 110.0)
        self.assertIsNone(b.cell("Plan", 2, 2).formula)

    def test_no_workbook_open(self):
        xl = type("X", (), {"ActiveWorkbook": None})()
        self.assertIsNone(modelcheck.read_live(xl))


class RunnerTest(unittest.TestCase):
    def runner(self, read, **cfg):
        sec = dict(config.DEFAULTS["model_check"], enabled=True)
        sec.update(cfg)
        self.cards = []
        self.t = 0.0
        return modelcheck.Runner(sec, emit=self.cards.append, read=read,
                                 locate=lambda path, cell, sheet: (10, 20, 30, 40),
                                 clock=lambda: self.t)

    def noisy(self):
        rows = [["Plan"], ["Year", 2025, 2026, 2027, 2028, 2029]]
        for i in range(6):       # six lines, each with a typed number: six findings
            rows.append([f"Line {i}", 100] + [f"={L(c-1)}{3+i}*1.0{i+1}" for c in range(3, 7)])
        return book_of({"Plan": rows})

    def test_at_most_three_new_cards_and_no_repeats(self):
        r = self.runner(self.noisy)
        first = r.run_now(5)
        self.assertEqual(len(first), 3)
        self.assertEqual(first[0]["target"], (10, 20, 30, 40))
        self.assertEqual(first[0]["hwnd"], 5)
        self.t += 100
        second = r.run_now(5)
        self.assertEqual(len(second), 3)
        self.assertFalse({c["model_check"]["key"] for c in first}
                         & {c["model_check"]["key"] for c in second})
        self.t += 100
        self.assertEqual(len(r.run_now(5)), 0)

    def test_min_gap(self):
        r = self.runner(self.noisy)
        r.run_now()
        self.t += 5
        self.assertEqual(r.run_now(), [])
        self.assertEqual(r.runs, 1)

    def test_changed_never_blocks_on_the_check_and_one_run_at_a_time(self):
        gate = threading.Event()
        r = self.runner(self.noisy)
        real = r._audit_book

        def slow(book, hwnd):
            gate.wait(5)
            return real(book, hwnd)
        r._audit_book = slow
        t0 = time.perf_counter()
        r.changed(1)
        r.changed(1)                 # during a run: noted, nothing read, no second thread
        self.assertLess(time.perf_counter() - t0, 0.5)
        gate.set()
        for _ in range(200):
            if not r._busy:
                break
            time.sleep(0.02)
        self.assertFalse(r._busy)
        r.due(1)                                 # the watcher's tick shows the finished cards
        self.assertEqual(len(self.cards), 3)
        self.assertEqual(r.runs, 1)
        self.assertEqual(len(r._trail), 1)       # the second edit waits for the cool-down

    def test_an_edit_inside_the_cool_down_gets_one_trailing_recheck(self):
        r = self.runner(self.noisy, min_gap_s=20.0)
        r.run_now(1)
        self.t += 5
        self.assertEqual(r.run_now(1), [])       # inside the gap: booked, not dropped
        self.assertEqual(len(r._trail), 1)
        r.due(1)                                 # too early
        time.sleep(0.05)
        self.assertEqual(r.runs, 1)
        self.t += 30
        r.due(1)
        for _ in range(200):
            if r.runs == 2 and not r._busy:
                break
            time.sleep(0.02)
        self.assertEqual(r.runs, 2)
        self.assertEqual(r._trail, {})
        r.due(1)
        self.assertEqual(len(self.cards), 6)     # three more new findings

    def test_a_run_that_runs_out_of_time_shows_nothing_and_backs_off(self):
        r = self.runner(self.noisy, budget_s=0.0)
        self.assertEqual(r.run_now(1), [])
        self.assertEqual((r.runs, self.cards), (0, []))
        self.assertIn("C:/path/to/test.xlsx", r._slow)
        self.assertEqual(r._gap("C:/path/to/test.xlsx"), 60.0)


class RealUseFailuresTest(unittest.TestCase):
    """The three failures most likely on his PC."""

    def test_excel_busy_or_gone_does_not_break_anything(self):
        # 1. Excel is in a cell edit, closing, or COM refuses: the read fails.
        def refuses():
            raise OSError("Call was rejected by callee")
        sec = dict(config.DEFAULTS["model_check"], enabled=True)
        cards = []
        r = modelcheck.Runner(sec, emit=cards.append, read=refuses, locate=lambda *a: None)
        with self.assertLogs("secondbrain", "ERROR"):
            r.changed(1)
            for _ in range(200):
                if not r._busy:
                    break
                time.sleep(0.01)
        self.assertEqual(cards, [])
        r.read = lambda: None                   # no workbook open
        self.assertEqual(r.run_now(), [])

    def test_a_huge_model_stops_at_the_time_budget(self):
        # 2. A very large live model: a zero budget still returns, quickly, without error.
        rows = [["Plan"], ["Year"] + list(range(2000, 2200))]
        for i in range(60):
            rows.append([f"Line {i}", 1] + [f"={L(c-1)}{3+i}*(1+Inputs!$B$2)"
                                             for c in range(3, 202)])
        b = book_of({"Inputs": [["x"], ["Growth", 0.05]], "Plan": rows})
        t0 = time.perf_counter()
        out = modelcheck.audit(b, budget_s=0.0)
        self.assertLess(time.perf_counter() - t0, 5)
        self.assertEqual(out, [])

    def test_common_real_styles_are_not_flagged(self):
        # 3. Models built differently from the test set: costs typed negative, quarters with
        # full-year columns, whole-number rates divided by 100, mid-year discounting, a
        # revolver circle behind a switch. None of them may give a card.
        import stress_modelcheck as st
        for name in ("negative costs", "quarters with FY columns",
                     "rates typed as whole numbers, divided by 100",
                     "mid-year discounting in every column", "revolver circle behind a switch"):
            b = st._book(st.BOOKS[name]())
            cards = [f for f in modelcheck.audit(b) if f.severity in ("high", "medium")]
            self.assertEqual(cards, [], name)


class GeneratedSetTest(unittest.TestCase):
    def test_recall_and_false_cards_on_a_small_generated_set(self):
        try:
            import openpyxl  # noqa: F401
        except ImportError:
            self.skipTest("openpyxl is not installed")
        import eval_modelcheck as ev
        import make_model_tests as mk
        with tempfile.TemporaryDirectory() as tmp:
            mk.make(Path(tmp), seed=3, per_book=6, injected=1, clean=1)
            res = ev.score(Path(tmp))
        self.assertGreaterEqual(res["recall_cards"], 0.8)
        self.assertLessEqual(res["false_cards_per_clean"], 3)


class WiringOffTest(unittest.TestCase):
    """[model_check] is on by default; enabled = false leaves everything as it was."""

    def test_default_is_on(self):
        cfg = config.load(Path("does-not-exist.toml"))
        self.assertTrue(cfg["model_check"]["enabled"])
        self.assertEqual(cfg["model_check"]["max_cards"], 3)

    def test_off_attaches_nothing(self):
        cfg = config.load(Path("does-not-exist.toml"))
        cfg["model_check"]["enabled"] = False
        w = type("W", (), {"on_excel": None})()
        self.assertIsNone(modelcheck.attach(cfg, w, lambda c: None))
        self.assertIsNone(w.on_excel)

    def test_on_attaches_the_runner(self):
        cfg = config.load(Path("does-not-exist.toml"))
        w = type("W", (), {"on_excel": None, "privacy": "P"})()
        r = modelcheck.attach(cfg, w, lambda c: None)
        self.assertIsNotNone(r)
        self.assertEqual(w.on_excel, r.changed)
        self.assertEqual(r.privacy, "P")


class FreeAndReadOnlyTest(unittest.TestCase):
    """From the code: no path to a paid call, no write to Excel."""

    def source(self, name):
        return (ROOT / "secondbrain" / name).read_text(encoding="utf-8")

    def test_no_paid_or_network_modules_are_imported(self):
        import re
        for name in ("modelcheck.py", "modelcalc.py"):
            imports = " ".join(re.findall(r"^\s*(?:import|from)\s+([\w.]+)",
                                          self.source(name), re.M))
            for banned in ("anthropic", "brain", "spend", "requests", "urllib", "http",
                           "socket", "subprocess", "actions", "claude"):
                self.assertNotIn(banned, imports.split(), (name, banned))

    def test_excel_is_only_read(self):
        import re
        src = self.source("modelcheck.py")
        self.assertFalse(re.search(r"\.(Formula|Value|Value2)\s*=[^=]", src))
        for word in (".Save(", ".SaveAs", ".Run(", ".Close(", ".Calculate", "Application.Quit"):
            self.assertNotIn(word, src)


def noisy_book(path):
    rows = [["Plan"], ["Year", 2025, 2026, 2027, 2028, 2029]]
    for i in range(6):
        rows.append([f"Line {i}", 100] + [f"={L(c-1)}{3+i}*1.0{i+1}" for c in range(3, 7)])
    return book_of({"Plan": rows}, path)


class BlockListTest(unittest.TestCase):
    def runner(self, privacy, name="C:/path/to/test.xlsx"):
        sec = dict(config.DEFAULTS["model_check"], enabled=True)
        cards = []
        r = modelcheck.Runner(sec, emit=cards.append, privacy=privacy,
                              read=lambda: noisy_book(name),
                              locate=lambda *a: None, clock=lambda: 0.0)
        return r, cards

    def test_a_blocked_path_is_never_checked(self):
        from secondbrain.privacy import Privacy
        r, cards = self.runner(Privacy(), "C:/Users/x/bank statement 2026.xlsx")
        self.assertEqual(r.run_now(1), [])
        self.assertEqual(r.runs, 0)

    def test_a_blocked_title_word_is_never_checked(self):
        from secondbrain.privacy import Privacy
        r, cards = self.runner(Privacy(extra_titles=["secretdeal"]), "C:/m/SecretDeal.xlsx")
        self.assertEqual(r.run_now(1), [])

    def test_an_allowed_workbook_is_checked(self):
        from secondbrain.privacy import Privacy
        r, cards = self.runner(Privacy())
        self.assertEqual(len(r.run_now(1)), 3)

    def test_a_failing_block_list_means_no_check(self):
        class Bad:
            def check_path(self, p):
                raise RuntimeError("x")
        r, cards = self.runner(Bad())
        with self.assertLogs("secondbrain", "WARNING"):
            self.assertEqual(r.run_now(1), [])

    def test_muted_runner_ignores_changes(self):
        r, cards = self.runner(None)
        r.muted = True
        r.changed(1)
        time.sleep(0.05)
        self.assertEqual((r.runs, cards), (0, []))


def grid_book(rows, cols, path="C:/x/big.xlsx"):
    b = modelcheck.Book(path)
    b.add_sheet("S")
    b.set("S", 1, 1, None, "Label")
    for c in range(2, cols + 1):
        b.set("S", 1, c, None, 2000 + c)
    for r in range(2, rows + 1):
        b.set("S", r, 1, None, f"Revenue line {r}")
        b.set("S", r, 2, None, 100.0 + r)
        for c in range(3, cols + 1):
            b.set("S", r, c, f"={L(c-1)}{r}*1.05+{L(c-1)}{max(r-1, 2)}*0.01", None)
    return b


class BigBookTest(unittest.TestCase):
    """The hard allowance for a whole run, the caps, the block list before any read."""

    def test_150k_cells_stop_within_the_budget_with_bounded_memory(self):
        b = grid_book(1500, 100)                 # 150,000 cells
        before = modelcheck._rss_mb()
        t0 = time.perf_counter()
        out = modelcheck.audit(b, budget_s=2.0, max_mb=150.0)
        took = time.perf_counter() - t0
        grown = modelcheck._rss_mb() - before
        self.assertEqual(out, [])
        self.assertLess(took, 2.0 + 1.5)         # the budget plus one slice between ticks
        self.assertLess(grown, 250)

    def test_memory_ceiling_stops_a_run(self):
        b = grid_book(300, 60)
        with self.assertRaises(modelcheck.OutOfTime):
            modelcheck.audit(b, budget_s=60, max_mb=0.0001, raise_out=True)

    def test_garbage_collection_is_never_switched_off(self):
        import gc
        seen = []
        orig = modelcheck.Model.__init__

        def spy(self, book):
            seen.append(gc.isenabled())
            orig(self, book)
        modelcheck.Model.__init__ = spy
        try:
            modelcheck.audit(grid_book(20, 10))
        finally:
            modelcheck.Model.__init__ = orig
        self.assertEqual(seen, [True])
        self.assertTrue(gc.isenabled())

    def runner(self, peek, read, privacy=None):
        sec = dict(config.DEFAULTS["model_check"], enabled=True)
        return modelcheck.Runner(sec, emit=lambda c: None, read=read, peek=peek,
                                 privacy=privacy, locate=lambda *a: None, clock=lambda: 0.0)

    def test_a_big_book_is_skipped_before_any_read(self):
        reads = []
        for area in (150_000, 600_000):
            r = self.runner(lambda a=area: ("C:/m/big.xlsx", a),
                            lambda: reads.append(1))
            t0 = time.perf_counter()
            with self.assertLogs("secondbrain.modelcheck", "INFO") as lg:
                self.assertEqual(r.run_now(1), [])
            self.assertLess(time.perf_counter() - t0, 0.5)
            self.assertEqual(sum("too large" in m for m in lg.output), 1)
            r.run_now(1)                          # said once only
        self.assertEqual(reads, [])

    def test_a_blocked_workbook_causes_zero_reads(self):
        from secondbrain.privacy import Privacy
        reads, peeks = [], []
        r = self.runner(lambda: (peeks.append(1), ("C:/Users/x/salary slips.xlsx", 100))[1],
                        lambda: reads.append(1), Privacy())
        r.changed(1)
        self.assertEqual((reads, len(peeks)), ([], 1))

    def test_an_unreadable_name_or_failing_block_list_means_no_read(self):
        class Bad:
            def check_path(self, p):
                raise RuntimeError("x")
        reads = []
        r = self.runner(lambda: ("C:/m/a.xlsx", 10), lambda: reads.append(1), Bad())
        with self.assertLogs("secondbrain", "WARNING"):
            r.changed(1)
        r2 = self.runner(lambda: None, lambda: reads.append(1))   # no name: nothing read
        r2.changed(1)
        self.assertEqual(reads, [])

    def test_a_busy_excel_is_never_read(self):
        xl = FakeExcel([FakeSheet("P", FakeRange("$A$1:$B$2", (("a", 1), ("b", 2)),
                                                 (("a", 1), ("b", 2))))])
        xl.Ready = False
        self.assertIsNone(modelcheck.read_live(xl))
        self.assertIsNone(modelcheck.peek_live(xl))
        xl.Ready = True
        self.assertEqual(modelcheck.peek_live(xl), ("C:\\path\\to\\live.xlsx", 4))

    def test_live_read_refuses_a_big_used_range_without_reading_it(self):
        class Boom:
            Address = "$A$1:$ZZ$5000"

            def __getattr__(self, name):
                raise AssertionError("read " + name)
        big = Boom()
        xl = FakeExcel([FakeSheet("P", big)])
        self.assertIsNone(modelcheck.read_live(xl))

    def test_zero_negative_and_extreme_values_do_not_break_the_units_check(self):
        rows = [["Plan"], ["Year", 2025, 2026, 2027, 2028, 2029],
                ["Revenue", 1e-300, 100, 120, 130, 140],
                ["Costs", 0, 0, 0, 1e300, -5],
                ["Margin", 1e-320, 0.0, 5, 6, 7]]
        b = book_of({"Plan": rows})
        with self.assertNoLogs("secondbrain.modelcheck", "ERROR"):
            modelcheck.audit(b)


class WorkerNeverTouchesExcelTest(unittest.TestCase):
    """The worker thread runs the check only; every call that can reach Excel (peek, read,
    locate, ready) runs on the watcher's thread, and a busy Excel gives a card with no arrow."""

    def make(self, ready=True):
        self.calls = []
        main = threading.current_thread()

        def rec(name, value):
            def f(*a):
                self.calls.append((name, threading.current_thread() is main))
                return value
            return f
        sec = dict(config.DEFAULTS["model_check"], enabled=True, min_gap_s=0)
        self.cards = []
        return modelcheck.Runner(
            sec, emit=self.cards.append, privacy=None,
            peek=rec("peek", ("C:/m/a.xlsx", 100)),
            read=lambda: (self.calls.append(("read", threading.current_thread() is main)),
                          noisy_book("C:/m/a.xlsx"))[1],
            locate=rec("locate", (1, 2, 3, 4)), ready=rec("ready", ready))

    def go(self, r):
        r.changed(1)
        for _ in range(300):
            if not r._busy:
                break
            time.sleep(0.02)
        r.due(1)

    def test_every_excel_call_is_on_the_watcher_thread(self):
        r = self.make()
        self.go(r)
        names = {n for n, _ in self.calls}
        self.assertTrue({"peek", "read", "ready", "locate"} <= names)
        self.assertTrue(all(on_main for _, on_main in self.calls), self.calls)
        self.assertEqual(len(self.cards), 3)
        self.assertTrue(all(c.get("target") == (1, 2, 3, 4) for c in self.cards))
        self.assertFalse(any("_path" in c for c in self.cards))

    def test_a_busy_excel_gives_cards_without_arrows_and_no_locate(self):
        r = self.make(ready=False)
        self.go(r)
        self.assertEqual(len(self.cards), 3)
        self.assertFalse(any("target" in c for c in self.cards))
        self.assertNotIn("locate", {n for n, _ in self.calls})

    def test_the_worker_path_imports_no_excel_reaching_module(self):
        import inspect
        src = inspect.getsource(modelcheck.Runner._work) + inspect.getsource(
            modelcheck.Runner._audit_book) + inspect.getsource(modelcheck.audit)
        for word in ("locate", "cell_on_screen", "read_live", "peek_live", "_com(",
                     "win32com", "tour", "reader"):
            self.assertNotIn(word, src)


class JournalTest(unittest.TestCase):
    """Each check card and what he did with it reach the journal as numbers only."""

    def finding(self):
        return modelcheck.Finding("typed_number", "literal", "high", "Plan", [(3, 3)],
                                  "Label SECRETWORD typed", "SECRETWORD has 1.08",
                                  "why", "fix", group=("row", 3))

    def test_card_line_keeps_no_text(self):
        from secondbrain import journal
        c = modelcheck.card(self.finding(), workbook="Deal SECRETWORD.xlsx", total=1,
                            note="# SECRETWORD")
        line = journal.card_line(c)
        text = repr(line)
        self.assertNotIn("SECRETWORD", text)
        self.assertNotIn("headline", line)
        self.assertEqual(line["model_check"]["check"], "typed_number")
        self.assertEqual(line["model_check"]["wb"], modelcheck.workbook_id("Deal SECRETWORD.xlsx"))
        self.assertNotIn("SECRETWORD", line["model_check"]["wb"])

    def test_other_cards_unchanged(self):
        from secondbrain import journal
        line = journal.card_line({"id": "a", "kind": "check", "app": "Excel",
                                  "headline": "Plain headline"})
        self.assertEqual(line["headline"], "Plain headline")

    def test_week_script_counts_per_workbook(self):
        import modelcheck_week as w
        now = time.time()
        wb = modelcheck.workbook_id("a.xlsx")

        def card(i, check="typed_number"):
            return {"type": "card", "ts": now, "id": i, "kind": "check",
                    "model_check": {"check": check, "severity": "high", "key": i, "wb": wb}}
        lines = [card("1"), card("2"), card("3"), card("4", "balance"),
                 {"type": "action", "ts": now, "id": "1", "verdict": "useful"},
                 {"type": "action", "ts": now, "id": "2", "verdict": "not now"},
                 {"type": "removed", "ts": now, "ids": ["3"], "how": "removed"},
                 {"type": "action", "ts": now, "id": "4", "verdict": "show me"}]
        res = w.summarize(lines)["workbooks"][wb]
        self.assertEqual((res["shown"], res["useful"], res["dismissed"], res["looked"],
                          res["no reaction"]), (4, 1, 2, 1, 0))
        out = w.render(w.summarize(lines), {wb: "a.xlsx"})
        self.assertIn("a.xlsx", out)
        self.assertIn("2.00", out)
        self.assertEqual(w.wb_code("C:/x/A.xlsx"), modelcheck.workbook_id("a.xlsx"))
        self.assertIn("No model check cards", w.render(w.summarize([])))


class AppWiringTest(unittest.TestCase):
    """Controller's small pieces for the check, on a bare object (no Qt window)."""

    def bare(self):
        try:
            from secondbrain.app import Controller
        except ImportError as e:
            self.skipTest(f"Qt can't load here: {e}")
        c = Controller.__new__(Controller)
        c.paused = False
        c.emitted, c.jotted = [], []
        c.bus = type("B", (), {"card": type("S", (), {"emit": lambda _s, x: c.emitted.append(x)})()})()
        c._jot = lambda t, /, **f: c.jotted.append((t, f))
        c.brain = type("Br", (), {"feedback": lambda _s, *a: c.jotted.append(("brain", a))})()
        c.model_check = type("R", (), {"muted": False})()
        return c

    def test_no_card_while_paused(self):
        c = self.bare()
        c._check_card({"id": "1"})
        c.paused = True
        c._check_card({"id": "2"})
        self.assertEqual([x["id"] for x in c.emitted], ["1"])

    def test_buttons_are_journalled_and_never_reach_the_paid_brain(self):
        c = self.bare()
        card = {"id": "9", "kind": "check", "app": "Excel", "model_check": {"check": "x"}}
        c._jot_check(card, "show me")
        self.assertEqual(c.jotted[-1][1]["verdict"], "show me")
        c.jotted.clear()
        with tempfile.TemporaryDirectory() as d:
            config.DATA, old = Path(d), config.DATA
            try:
                c.on_feedback(card, "not now")
                c.on_feedback(card, "never here")
            finally:
                config.DATA = old
        self.assertFalse([j for j in c.jotted if j[0] == "brain"])
        self.assertEqual([j[1]["verdict"] for j in c.jotted if j[0] == "action"],
                         ["not now", "never here"])
        self.assertTrue(c.model_check.muted)


class PresenterTest(unittest.TestCase):
    def test_check_cards_are_private_while_presenting(self):
        try:
            from PySide6.QtWidgets import QApplication, QLabel
        except ImportError as e:
            self.skipTest(f"Qt can't load here: {e}")
        from secondbrain.panel import Bus, Panel
        QApplication.instance() or QApplication([])
        panel = Panel(config.load(Path("does-not-exist.toml")), Bus())
        try:
            f = modelcheck.Finding("typed_number", "literal", "high", "Plan", [(3, 3)],
                                   "Title SECRETWORD", "what SECRETWORD", "why", "fix")
            c = modelcheck.card(f, workbook="m.xlsx", total=2, note="# list")
            panel.add_card(c)
            panel.set_presenter(True)
            self.assertTrue(panel._is_private(c))
            shown = [w for w in panel.findChildren(QLabel) if w.isVisibleTo(panel)
                     and "SECRETWORD" in w.text()]
            self.assertEqual(shown, [])
            self.assertEqual(panel.show_note_text("# x")[0], False)
        finally:
            panel.deleteLater()

    def test_bubble_hides_the_text_while_presenting(self):
        try:
            from PySide6.QtWidgets import QApplication, QLabel
        except ImportError as e:
            self.skipTest(f"Qt can't load here: {e}")
        from secondbrain import spotlight
        app = QApplication.instance() or QApplication([])
        sp = spotlight.Spotlight(config.load(Path("does-not-exist.toml")), app.font())
        card = {"id": "a", "kind": "check", "headline": "Title SECRETWORD",
                "points": ["what SECRETWORD"], "model_check": {"check": "x"}}
        sp.bubble.fill(card, lambda: None, lambda: None, presenter=True)
        texts = " ".join(w.text() for w in sp.bubble.findChildren(QLabel))
        self.assertNotIn("SECRETWORD", texts)


class WatcherWiringTest(unittest.TestCase):
    """The watcher's Excel hook, with the watcher harness of test_watcher_gate."""

    def harness(self, **gate):
        try:
            from test_watcher_gate import Harness
        except unittest.SkipTest as e:
            self.skipTest(str(e))
        h = Harness(**gate)
        self.addCleanup(h.close)
        from secondbrain import winapi
        h.win = winapi.Window(hwnd=222, title="model.xlsx - Excel", exe="excel.exe", pid=99,
                              cls="XLMAIN", rect=(0, 0, 1600, 900), monitor=1,
                              minimized=False)
        calls = []
        h.w.excel_print = lambda hwnd: (calls.append(hwnd), h.excel)[1]
        return h, calls

    def run_excel(self, h):
        from test_watcher_gate import drawn, result, NEW_PAGE
        h.excel = "fp1"
        h.tick()
        h.screen, h.text = drawn(2), result(NEW_PAGE)
        h.tick(3)
        h.screen, h.excel = drawn(3), "fp2"
        h.tick(3)
        return len(h.looks)

    def test_off_same_looks_and_same_fingerprint_reads(self):
        h1, calls1 = self.harness()
        looks1 = self.run_excel(h1)
        self.assertIsNone(h1.w.on_excel)
        h1.close()
        # the same run again, still off: identical
        h2, calls2 = self.harness()
        self.assertEqual(self.run_excel(h2), looks1)
        self.assertEqual(len(calls2), len(calls1))

    def test_off_with_gate_off_reads_no_fingerprint(self):
        h, calls = self.harness(on=False)
        self.run_excel(h)
        self.assertEqual(calls, [])

    def test_on_calls_the_check_once_per_change_and_looks_stay_the_same(self):
        h0, _ = self.harness()
        looks_off = self.run_excel(h0)
        h0.close()
        h, calls = self.harness()
        seen = []
        h.w.on_excel = seen.append
        self.assertEqual(self.run_excel(h), looks_off)
        self.assertEqual(seen, [222, 222])        # fp1, then fp2; not the text-only change

    def test_a_failing_check_never_stops_the_look(self):
        h0, _ = self.harness()
        looks_off = self.run_excel(h0)
        h0.close()
        h, _ = self.harness()

        def boom(hwnd):
            raise RuntimeError("x")
        h.w.on_excel = boom
        with self.assertLogs("secondbrain", "WARNING"):
            self.assertEqual(self.run_excel(h), looks_off)


if __name__ == "__main__":
    unittest.main()
