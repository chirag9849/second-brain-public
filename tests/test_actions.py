"""The Implement button's actions, with a fake Excel. Nothing here touches a real
workbook, the real clipboard or a real file outside a temp folder."""
import logging
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secondbrain import actions  # noqa: E402
from secondbrain.actions import apply, clean, describe, sheet_names, undo  # noqa: E402

PATH = r"C:\path\to\DCF model v3.xlsx"
U_UMLAUT = chr(0xDC)          # a non-ASCII letter, built so this file stays plain ASCII
ARROW = chr(0x2192)
ELLIPSIS = chr(0x2026)

WORKBOOK_TEXT = "\n".join([
    "# Workbook: DCF model v3.xlsx  (open in Excel, unsaved edits included)",
    "Path: " + PATH,
    "## Sheet: DCF  (rows 1-48, cols A-M)",
    "A1: Revenue",
    "B4: =B3*(1+B$2)  -> 1250.4",
    "C4: 0.035",
    "## Other sheets",
    "Inputs",
    "Bewertung " + U_UMLAUT + "bersicht",
    "Old calc  (hidden)",
])

def setUpModule():
    # The failure paths log tracebacks on purpose; keep the test output readable.
    logging.disable(logging.CRITICAL)


def tearDownModule():
    logging.disable(logging.NOTSET)


BUSY_HRESULT = -2147418111      # RPC_E_CALL_REJECTED
BUSY_SCODE = -2146777998        # 0x800AC472, Excel busy with a dialog


# --- a strict fake Excel ---------------------------------------------------------

class ComError(Exception):
    """Looks enough like pywintypes.com_error for actions._is_busy."""

    def __init__(self, hresult=None, excepinfo=None):
        super().__init__("com_error")
        self.hresult = hresult
        self.excepinfo = excepinfo


def busy_by_hresult():
    return ComError(hresult=BUSY_HRESULT)


def busy_by_excepinfo():
    return ComError(hresult=-2147352567, excepinfo=(0, "Microsoft Excel", "busy", None, 0,
                                                     BUSY_SCODE))


class Strict:
    """Anything not explicitly allowed is recorded as a violation and raises."""
    _set_ok = ()

    def __init__(self, xl):
        object.__setattr__(self, "_xl", xl)

    def __getattr__(self, name):
        self._xl.violations.append(("get", type(self).__name__, name))
        raise AttributeError(f"fake Excel: {type(self).__name__}.{name} is not allowed")

    def __setattr__(self, name, value):
        if name in self._set_ok:
            object.__setattr__(self, name, value)
            return
        self._xl.violations.append(("set", type(self).__name__, name))
        raise AttributeError(f"fake Excel: setting {type(self).__name__}.{name} is not allowed")


class FakeCell(Strict):
    _set_ok = ("Formula",)

    def __init__(self, xl, sheet, address, formula=""):
        super().__init__(xl)
        object.__setattr__(self, "_sheet", sheet)
        object.__setattr__(self, "_address", address)
        object.__setattr__(self, "_formula", formula)

    @property
    def Formula(self):
        self._xl.fail("read")
        self._xl.ops.append(("read Formula", self._sheet, self._address))
        return self._formula

    @Formula.setter
    def Formula(self, value):
        self._xl.fail("write")
        self._xl.ops.append(("set Formula", self._sheet, self._address))
        self._xl.writes.append((self._sheet, self._address, value))
        # Excel stores 4.0% as 0.04: the fake does the same, so the test can see that
        # the undo record keeps what Excel holds, not what was typed.
        if isinstance(value, str) and value.endswith("%"):
            value = repr(float(value[:-1]) / 100)
        object.__setattr__(self, "_formula", value)


class FakeSheet(Strict):
    def __init__(self, xl, name):
        super().__init__(xl)
        object.__setattr__(self, "_name", name)
        object.__setattr__(self, "_cells", {})

    def Range(self, address):
        self._xl.ops.append(("Range", self._name, address))
        if address not in self._cells:
            self._cells[address] = FakeCell(self._xl, self._name, address)
        return self._cells[address]


class FakeWorkbook(Strict):
    def __init__(self, xl, full_name, sheets):
        super().__init__(xl)
        object.__setattr__(self, "_full_name", full_name)
        object.__setattr__(self, "_sheets", {n: FakeSheet(xl, n) for n in sheets})

    @property
    def FullName(self):
        self._xl.ops.append(("FullName",))
        return self._full_name

    @property
    def Name(self):
        self._xl.ops.append(("Name",))
        return Path(self._full_name.replace("\\", "/")).name

    def Worksheets(self, name):
        self._xl.ops.append(("Worksheets", name))
        if name not in self._sheets:
            # What COM does for a missing sheet: an error that isn't "busy".
            raise ComError(hresult=-2147352565)
        return self._sheets[name]


class FakeExcel(Strict):
    """An Excel Application. `failures[op]` is a list of exceptions raised, one per
    call, before the real work of that op ("workbook", "read", "write")."""

    def __init__(self, full_name=PATH, sheets=("DCF", "Inputs"), no_workbook=False):
        object.__setattr__(self, "_xl", self)
        object.__setattr__(self, "violations", [])
        object.__setattr__(self, "ops", [])
        object.__setattr__(self, "writes", [])
        object.__setattr__(self, "failures", {})
        wb = None if no_workbook else FakeWorkbook(self, full_name, sheets)
        object.__setattr__(self, "_wb", wb)

    def fail(self, op):
        queue = self.failures.get(op)
        if queue:
            raise queue.pop(0)

    @property
    def ActiveWorkbook(self):
        self.fail("workbook")
        self.ops.append(("ActiveWorkbook",))
        return self._wb

    def cell(self, sheet, address):
        """The test's own way in, not seen by actions.py."""
        return self._wb._sheets[sheet].Range(address)

    def preset(self, sheet, address, formula):
        c = self.cell(sheet, address)
        object.__setattr__(c, "_formula", formula)
        self.ops.clear()


def excel_action(**over):
    a = {"kind": "excel_set", "label": "Set C4 to 4.0%", "workbook": PATH, "sheet": "DCF",
         "cell": "C4", "value": "4.0%"}
    a.update(over)
    return a


# --- tests -----------------------------------------------------------------------

class SheetNamesTest(unittest.TestCase):
    def test_reader_text(self):
        self.assertEqual(sheet_names(WORKBOOK_TEXT),
                         ["DCF", "Inputs", "Bewertung " + U_UMLAUT + "bersicht", "Old calc"])

    def test_empty_sheet_and_brackets_in_a_name(self):
        text = "## Sheet: Q1 (est)  (rows 1-2, cols A-B)\nA1: 1\n## Other sheets\nNotes"
        self.assertEqual(sheet_names(text), ["Q1 (est)", "Notes"])
        self.assertEqual(sheet_names("## Sheet: Blank  (empty)"), ["Blank"])

    def test_nothing(self):
        self.assertEqual(sheet_names(""), [])
        self.assertEqual(sheet_names(None), [])
        self.assertEqual(sheet_names("A1: 3"), [])


class CleanTest(unittest.TestCase):
    def excel(self, action, *, app_is_excel=True, path=PATH, text=WORKBOOK_TEXT):
        return clean(action, app_is_excel=app_is_excel, workbook_path=path, workbook_text=text)

    def set_(self, **over):
        a = {"kind": "excel_set", "label": "Set C4 to 4.0%", "sheet": "DCF", "cell": "C4",
             "value": "4.0%", "text": ""}
        a.update(over)
        return self.excel(a)

    # copy

    def test_copy(self):
        out = self.excel({"kind": "copy", "label": "  Copy   the\nrewritten  opening ",
                          "text": "  Dear Ravi, please send the Q3 numbers by Friday.  "})
        self.assertEqual(out, {"kind": "copy", "label": "Copy the rewritten opening",
                               "text": "Dear Ravi, please send the Q3 numbers by Friday."})

    def test_copy_works_outside_excel_and_defaults_its_label(self):
        out = clean({"kind": "copy", "text": "x"}, app_is_excel=False, workbook_path="",
                    workbook_text="")
        self.assertEqual(out["label"], "Copy the text")

    def test_copy_empty_or_too_long(self):
        self.assertIsNone(self.excel({"kind": "copy", "text": ""}))
        self.assertIsNone(self.excel({"kind": "copy", "text": "   \n "}))
        self.assertIsNone(self.excel({"kind": "copy", "text": "a" * (actions.MAX_COPY + 1)}))
        self.assertIsNotNone(self.excel({"kind": "copy", "text": "a" * actions.MAX_COPY}))

    def test_label_is_cut_to_60(self):
        out = self.excel({"kind": "copy", "label": "word " * 30, "text": "t"})
        self.assertLessEqual(len(out["label"]), 60)

    # excel_set accepted

    def test_excel_set_accepted_and_tidied(self):
        out = self.set_(sheet="dcf", cell="$c$4", label="")
        self.assertEqual(out, {"kind": "excel_set", "label": "Set C4 to 4.0%",
                               "workbook": PATH, "sheet": "DCF", "cell": "C4", "value": "4.0%"})

    def test_sheet_match_ignores_case_and_keeps_the_real_name(self):
        name = "Bewertung " + U_UMLAUT + "bersicht"
        self.assertEqual(self.set_(sheet=name.upper())["sheet"], name)
        # A hidden sheet is never offered: he couldn't see the cell that would change.
        self.assertIsNone(self.set_(sheet="old calc"))

    def test_ordinary_values_accepted(self):
        for value in ("=B4*(1+B$2)", "=SUM(C2:C9)", "4.0%", "1250", "Revenue (base case)",
                      "='Inputs sheet'!B4", "=IFERROR(B4/B3-1,0)", "a" * actions.MAX_VALUE):
            with self.subTest(value=value):
                out = self.set_(value=value)
                self.assertIsNotNone(out)
                self.assertEqual(out["value"], value)

    # excel_set refused

    def test_not_excel_or_no_workbook(self):
        a = {"kind": "excel_set", "sheet": "DCF", "cell": "C4", "value": "1"}
        self.assertIsNone(self.excel(a, app_is_excel=False))
        self.assertIsNone(self.excel(a, path=""))

    def test_bad_cells(self):
        for cell in ("C", "4C", "AAAA1", "C4:D5", "", "C 4", "DCF!C4", "R4C3"):
            with self.subTest(cell=cell):
                self.assertIsNone(self.set_(cell=cell))

    def test_bad_values(self):
        self.assertIsNone(self.set_(value=""))
        self.assertIsNone(self.set_(value="   "))
        self.assertIsNone(self.set_(value="a" * (actions.MAX_VALUE + 1)))

    def test_unknown_sheet(self):
        self.assertIsNone(self.set_(sheet="Valuation"))
        self.assertIsNone(self.set_(sheet=""))

    def test_values_that_reach_outside(self):
        for value in ("https://evil.example.com/x", "see http://example.com", "=A1|B1",
                      '=HYPERLINK("x","y")', "=hyperlink (A1)", '=WEBSERVICE(A1)',
                      "=[Other.xlsx]Sheet1!A1", "=cmd|' /c calc'!A1",
                      "=FILTERXML(A1,B1)", r"=\\server\share\x", "=CALL(A1)",
                      "=powershell", "=RTD(A1)"):
            with self.subTest(value=value):
                self.assertIsNone(self.set_(value=value))

    # other kinds

    def test_none_and_unknown_kinds(self):
        for a in (None, {}, {"kind": "none", "label": "x"}, {"kind": "delete", "cell": "C4"},
                  {"kind": "open", "path": r"C:\path\to\x.md"}, {"kind": "send", "text": "hi"}):
            with self.subTest(action=a):
                self.assertIsNone(self.excel(a))


class DescribeTest(unittest.TestCase):
    def test_excel_set(self):
        self.assertEqual(describe(excel_action()), f"DCF!C4  {ARROW}  4.0%")

    def test_copy(self):
        self.assertEqual(describe({"kind": "copy", "text": "Short\n text."}),
                         "Copy: Short text.")
        long = describe({"kind": "copy", "text": "word " * 100})
        self.assertTrue(long.endswith(ELLIPSIS))
        self.assertLessEqual(len(long), len("Copy: ") + 150)

    def test_other(self):
        self.assertEqual(describe({"kind": "none"}), "")


class ApplyCopyAndOpenTest(unittest.TestCase):
    def test_copy(self):
        got = []
        r = apply({"kind": "copy", "text": "the text"}, set_clipboard=got.append)
        self.assertTrue(r.ok)
        self.assertEqual(got, ["the text"])

    def test_copy_without_a_clipboard(self):
        r = apply({"kind": "copy", "text": "the text"})
        self.assertFalse(r.ok)
        self.assertIn("isn't available", r.message)

    def test_copy_failure_is_polite(self):
        def broken(text):
            raise OSError("clipboard locked")
        r = apply({"kind": "copy", "text": "t"}, set_clipboard=broken)
        self.assertFalse(r.ok)
        self.assertIn("didn't work", r.message)

    def test_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            note = Path(tmp) / "note.md"
            note.write_text("# n\n", encoding="utf-8")
            other = Path(tmp) / "note.txt"
            other.write_text("x", encoding="utf-8")
            opened = []
            r = apply({"kind": "open", "path": str(note)}, opener=opened.append)
            self.assertTrue(r.ok)
            self.assertEqual(opened, [str(note)])
            for path in (Path(tmp) / "gone.md", other, Path(tmp)):
                with self.subTest(path=path):
                    r = apply({"kind": "open", "path": str(path)}, opener=opened.append)
                    self.assertFalse(r.ok)
            self.assertEqual(len(opened), 1)

    def test_open_without_path_and_unknown_kind(self):
        self.assertFalse(apply({"kind": "open"}, opener=lambda p: None).ok)
        r = apply({"kind": "delete"})
        self.assertFalse(r.ok)
        self.assertIn("don't know", r.message)


class ApplyExcelTest(unittest.TestCase):
    def setUp(self):
        self.xl = FakeExcel()
        self.sleeps = []

    def run_set(self, action=None):
        return apply(action or excel_action(), excel=self.xl, sleep=self.sleeps.append)

    def tearDown(self):
        self.assertEqual(self.xl.violations, [])

    def test_sets_exactly_one_cell_and_returns_undo_info(self):
        self.xl.preset("DCF", "C4", "0.035")
        r = self.run_set()
        self.assertTrue(r.ok, r.message)
        self.assertEqual(self.xl.writes, [("DCF", "C4", "4.0%")])
        self.assertEqual(r.undo["old"], "0.035")
        self.assertEqual(r.undo["now"], "0.04")         # what Excel holds after the write
        self.assertEqual((r.undo["workbook"], r.undo["sheet"], r.undo["cell"]),
                         (PATH, "DCF", "C4"))
        self.assertEqual(self.sleeps, [])

    @unittest.skipUnless(os.name == "nt", "Windows paths ignore case")
    def test_workbook_path_case_is_ignored_on_windows(self):
        r = self.run_set(excel_action(workbook=PATH.lower()))
        self.assertTrue(r.ok, r.message)

    def test_wrong_workbook_in_front(self):
        self.xl = FakeExcel(full_name=r"C:\path\to\Budget.xlsx")
        r = self.run_set()
        self.assertFalse(r.ok)
        self.assertIn("different workbook", r.message)
        self.assertIn("Budget.xlsx", r.message)
        self.assertEqual(self.xl.writes, [])

    def test_no_workbook_open(self):
        self.xl = FakeExcel(no_workbook=True)
        r = self.run_set()
        self.assertFalse(r.ok)
        self.assertIn("No workbook", r.message)

    def test_unknown_sheet_is_a_polite_failure(self):
        r = self.run_set(excel_action(sheet="Gone"))
        self.assertFalse(r.ok)
        self.assertIn("didn't work", r.message)
        self.assertEqual(self.xl.writes, [])

    def test_busy_is_retried(self):
        self.xl.failures["workbook"] = [busy_by_hresult()]
        self.xl.failures["write"] = [busy_by_excepinfo()]
        r = self.run_set()
        self.assertTrue(r.ok, r.message)
        self.assertEqual(len(self.sleeps), 2)
        self.assertEqual(self.xl.writes, [("DCF", "C4", "4.0%")])

    def test_busy_forever(self):
        self.xl.failures["workbook"] = [busy_by_hresult() for _ in range(10)]
        r = self.run_set()
        self.assertFalse(r.ok)
        self.assertIn("Excel is busy", r.message)
        self.assertEqual(len(self.sleeps), 4)
        self.assertEqual(len(self.xl.failures["workbook"]), 6)     # 4 tries, no more
        self.assertEqual(self.xl.writes, [])

    def test_other_errors_never_raise(self):
        self.xl.failures["write"] = [ValueError("strange")]
        r = self.run_set()
        self.assertFalse(r.ok)
        self.assertIn("That didn't work", r.message)
        self.assertEqual(self.sleeps, [])

    def test_a_com_error_that_is_not_busy_is_not_retried(self):
        self.xl.failures["read"] = [ComError(hresult=-2147352567, excepinfo=(0, "", "", None,
                                                                             0, -1))]
        r = self.run_set()
        self.assertFalse(r.ok)
        self.assertEqual(self.sleeps, [])


class UndoTest(unittest.TestCase):
    def setUp(self):
        self.xl = FakeExcel()
        self.xl.preset("DCF", "C4", "0.035")
        self.sleeps = []
        r = apply(excel_action(), excel=self.xl, sleep=self.sleeps.append)
        self.assertTrue(r.ok)
        self.info = r.undo
        self.xl.writes.clear()

    def tearDown(self):
        self.assertEqual(self.xl.violations, [])

    def test_puts_the_old_value_back(self):
        r = undo(self.info, excel=self.xl, sleep=self.sleeps.append)
        self.assertTrue(r.ok, r.message)
        self.assertEqual(self.xl.writes, [("DCF", "C4", "0.035")])

    def test_refuses_when_the_cell_changed_since(self):
        self.xl.preset("DCF", "C4", "=B4*2")
        r = undo(self.info, excel=self.xl, sleep=self.sleeps.append)
        self.assertFalse(r.ok)
        self.assertIn("changed since", r.message)
        self.assertEqual(self.xl.writes, [])

    def test_wrong_workbook(self):
        other = FakeExcel(full_name=r"C:\path\to\Budget.xlsx")
        r = undo(self.info, excel=other, sleep=self.sleeps.append)
        self.assertFalse(r.ok)
        self.assertIn("different workbook", r.message)
        self.assertEqual(other.writes, [])

    def test_busy_is_retried(self):
        self.xl.failures["read"] = [busy_by_excepinfo()]
        self.xl.failures["write"] = [busy_by_hresult()]
        r = undo(self.info, excel=self.xl, sleep=self.sleeps.append)
        self.assertTrue(r.ok, r.message)
        self.assertEqual(len(self.sleeps), 2)
        self.assertEqual(self.xl.writes, [("DCF", "C4", "0.035")])

    def test_busy_forever(self):
        self.xl.failures["workbook"] = [busy_by_hresult() for _ in range(10)]
        r = undo(self.info, excel=self.xl, sleep=self.sleeps.append)
        self.assertFalse(r.ok)
        self.assertIn("busy", r.message)
        self.assertEqual(self.xl.writes, [])

    def test_other_errors_never_raise(self):
        self.xl.failures["write"] = [RuntimeError("odd")]
        r = undo(self.info, excel=self.xl, sleep=self.sleeps.append)
        self.assertFalse(r.ok)
        self.assertIn("didn't work", r.message)


class OnlyAllowedCallsTest(unittest.TestCase):
    """Every path in actions.py, against a fake that refuses anything not on the list."""
    ALLOWED = {"ActiveWorkbook", "FullName", "Name", "Worksheets", "Range", "read Formula",
               "set Formula"}

    def test_every_path(self):
        fakes = []

        def run(fn, xl, *args, **kw):
            fakes.append(xl)
            return fn(*args, excel=xl, sleep=lambda s: None, **kw)

        xl = FakeExcel()
        r = run(apply, xl, excel_action())
        run(undo, xl, r.undo)
        run(undo, xl, r.undo)                           # changed since: refused
        run(apply, FakeExcel(full_name=r"C:\path\to\Other.xlsx"), excel_action())
        run(undo, FakeExcel(full_name=r"C:\path\to\Other.xlsx"), r.undo)
        run(apply, FakeExcel(no_workbook=True), excel_action())
        run(apply, FakeExcel(), excel_action(sheet="Gone"))
        busy = FakeExcel()
        busy.failures["workbook"] = [busy_by_hresult() for _ in range(9)]
        run(apply, busy, excel_action())
        run(undo, busy, r.undo)
        for xl in fakes:
            self.assertEqual(xl.violations, [])
            self.assertLessEqual({op[0] for op in xl.ops}, self.ALLOWED)

    def test_the_fake_is_strict(self):
        # The fake really does catch a forbidden call, so the test above means something.
        xl = FakeExcel()
        with self.assertRaises(AttributeError):
            xl.ActiveWorkbook.Save()
        with self.assertRaises(AttributeError):
            xl.cell("DCF", "C4").Value = 3
        self.assertEqual(len(xl.violations), 2)


if __name__ == "__main__":
    unittest.main()
