"""What the Implement button may do. Design note: "exact actions with undo".

Three actions exist and nothing else can be added by a model:
  excel_set  put one value or formula into one cell of the workbook the card was written
             for, remembering what was there so it can be put back
  copy       put text on the clipboard
  open       open the note a card cites (a Markdown file in the vault)

`clean` checks what a model proposed before it is ever shown. `apply` runs only when the
owner clicks Implement or tells Jarvis to. Nothing here sends, deletes, pays or types
into another program's fields."""
from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("secondbrain.actions")

CELL = re.compile(r"^[A-Za-z]{1,3}[0-9]{1,7}$")
# Formula pieces that reach outside the workbook or run something. A cell is for numbers,
# text and ordinary formulas.
OUTSIDE = re.compile(
    r"(?i)\b(call|register|register\.id|exec|rtd|webservice|filterxml|hyperlink|dde|"
    r"dderequest|image|importdata|sql\.request|cube[a-z]*|stockhistory)\s*\(|\||"
    r"https?://|\bfile:/|\\\\|\[[^\]]*\.[a-z]{2,5}\]|!'|\.xl[a-z]{1,3}\b|"
    r"cmd\b|powershell")
# Only checked in a formula (a value that starts with = + - @), so plain text is offered
# as before: PY, COPILOT, TRANSLATE and DETECTLANGUAGE send the cell data to an outside
# service, "_xll." calls add-in code, and a line break could hide a second part of the
# formula behind the card's one line.
OUTSIDE_FORMULA = re.compile(
    r"(?i)\b(py|copilot|translate|detectlanguage)\s*\(|\b_xll\.|[\r\n\x0b\x0c]")
# A bracket holding a file name ("[Other.xlsx]Sheet1!A1") is a link to another workbook
# and is refused. Table references ("Table1[Sales]", "[@Revenue]") have no dot and pass.
# Call rejected, retry later, and "Excel is in edit mode or showing a dialog".
BUSY = (-2147418111, -2147417846, -2146777998)
MAX_VALUE = 400
MAX_COPY = 6000


@dataclass
class Result:
    ok: bool
    message: str                # plain words for the card
    undo: dict | None = None


def sheet_names(workbook_text: str, *, hidden: bool = True) -> list[str]:
    """Sheet names as reader.read_open_workbook lists them ('## Sheet: Name  (rows ...)')
    and under '## Other sheets'. With hidden=False, sheets marked "(hidden)" are left out."""
    names = []
    for m in re.finditer(r"(?m)^## Sheet: (.+?)(?:\s{2,}\(.*\))?\s*$", workbook_text or ""):
        names.append(m.group(1).strip())
    other = re.search(r"(?ms)^## Other sheets\s*\n(.*?)(?:\n## |\Z)", workbook_text or "")
    if other:
        for line in other.group(1).splitlines():
            line = line.strip()
            is_hidden = bool(re.search(r"\s*\(hidden\)\s*$", line))
            name = re.sub(r"\s*\(hidden\)\s*$", "", line).strip()
            if name and (hidden or not is_hidden):
                names.append(name)
    return names


def clean(action: dict | None, *, app_is_excel: bool, workbook_path: str,
          workbook_text: str) -> dict | None:
    """The action a model proposed, checked and trimmed, or None if it must not be
    offered. The result is exactly what the card shows and what a click will do."""
    if not action:
        return None
    kind = action.get("kind", "none")
    label = " ".join(str(action.get("label", "")).split())[:60]
    if kind == "copy":
        text = str(action.get("text", "")).strip()
        if not text or len(text) > MAX_COPY:
            return None
        return {"kind": "copy", "label": label or "Copy the text", "text": text}
    if kind == "excel_set":
        if not app_is_excel or not workbook_path:
            return None
        cell = str(action.get("cell", "")).replace("$", "").strip().upper()
        sheet = str(action.get("sheet", "")).strip()
        value = str(action.get("value", "")).strip()
        if not CELL.match(cell) or not value or len(value) > MAX_VALUE:
            return None
        if OUTSIDE.search(value) or (value.startswith(("=", "+", "-", "@"))
                                     and OUTSIDE_FORMULA.search(value)):
            log.warning("actions: a proposed cell value reaches outside the workbook; dropped")
            return None
        # Never a hidden sheet: he couldn't see the cell that would change.
        known = sheet_names(workbook_text, hidden=False)
        match = next((s for s in known if s.lower() == sheet.lower()), None)
        if match is None:
            return None
        return {"kind": "excel_set", "label": label or f"Set {cell} to {value}"[:60],
                "workbook": workbook_path, "sheet": match, "cell": cell, "value": value}
    return None


def describe(action: dict) -> str:
    """One line saying exactly what a click will do."""
    if action["kind"] == "excel_set":
        return f"{action['sheet']}!{action['cell']}  →  {action['value']}"
    if action["kind"] == "copy":
        text = " ".join(action["text"].split())
        return "Copy: " + (text if len(text) <= 150 else text[:149].rstrip() + "…")
    return ""


def _excel(excel=None):
    if excel is not None:
        return excel
    import win32com.client
    # GetActiveObject attaches to the Excel that is already open. Never Dispatch: that
    # would start a new Excel.
    return win32com.client.GetActiveObject("Excel.Application")


class _Com:
    """COM for this thread, for as long as one action takes. Not needed with a fake."""

    def __init__(self, excel):
        self.real = excel is None

    def __enter__(self):
        if self.real:
            import pythoncom
            pythoncom.CoInitialize()
        return self

    def __exit__(self, *exc):
        if self.real:
            import pythoncom
            pythoncom.CoUninitialize()
        return False


def _is_busy(e: Exception) -> bool:
    code = getattr(e, "hresult", None)
    info = getattr(e, "excepinfo", None)
    args = getattr(e, "args", ())           # pywin32 puts the code first in args
    return (code in BUSY or bool(info and len(info) > 5 and info[5] in BUSY)
            or bool(args and args[0] in BUSY))


def _cell(app, action: dict):
    wb = app.ActiveWorkbook
    if wb is None:
        raise LookupError("No workbook is open in Excel.")
    if os.path.normcase(str(wb.FullName)) != os.path.normcase(action["workbook"]):
        raise LookupError(f"A different workbook is in front now ({wb.Name}). This card "
                          f"was written for {Path(action['workbook']).name}.")
    return wb.Worksheets(action["sheet"]).Range(action["cell"])


def apply(action: dict, *, excel=None, set_clipboard=None, opener=None,
          sleep=time.sleep) -> Result:
    """Carry out one checked action. Never raises: a failure is a Result with ok False."""
    kind = action.get("kind")
    if opener is None:
        opener = getattr(os, "startfile", None)    # Windows only, so looked up here
    try:
        if kind == "copy":
            if set_clipboard is None:
                return Result(False, "Copying isn't available here.")
            set_clipboard(action["text"])
            return Result(True, "Copied. Paste it where you want it.")
        if kind == "open":
            path = Path(action["path"])
            if path.suffix.lower() != ".md" or not path.is_file():
                return Result(False, "That note isn't there any more.")
            opener(str(path))
            return Result(True, "Opened the note.")
        if kind == "excel_set":
            with _Com(excel):
                return _excel_set(action, excel, sleep)
        return Result(False, "I don't know how to do that.")
    except Exception as e:
        log.exception("actions: %s failed", kind)
        return Result(False, f"That didn't work ({type(e).__name__}). Nothing was changed.")


def _excel_set(action: dict, excel, sleep) -> Result:
    last: Exception | None = None
    for attempt in range(4):
        try:
            app = _excel(excel)
            rng = _cell(app, action)
            old = rng.Formula
            rng.Formula = action["value"]
            now = rng.Formula
            log.info("actions: set %s!%s", action["sheet"], action["cell"])
            return Result(True, f"Done: {action['sheet']}!{action['cell']} is now "
                                f"{action['value']}. Excel's own Ctrl+Z can't undo this; "
                                "use Undo here.",
                          undo=dict(action, old=old, now=now))
        except LookupError as e:
            return Result(False, str(e))
        except Exception as e:
            if not _is_busy(e):
                raise
            last = e
            sleep(0.3)
    log.info("actions: Excel stayed busy (%s)", type(last).__name__)
    return Result(False, "Excel is busy. Finish editing the cell (press Enter or Esc), "
                         "then click Implement again.")


def undo(info: dict, *, excel=None, sleep=time.sleep) -> Result:
    """Put back what was in the cell, unless it has been changed since."""
    try:
        with _Com(excel):
            return _undo(info, excel, sleep)
    except Exception as e:
        log.exception("actions: undo failed")
        return Result(False, f"Undo didn't work ({type(e).__name__}).")


def _undo(info: dict, excel, sleep) -> Result:
    for _ in range(4):
        try:
            app = _excel(excel)
            rng = _cell(app, info)
            if rng.Formula != info["now"]:
                return Result(False, f"{info['sheet']}!{info['cell']} has changed since, "
                                     "so I left it alone.")
            rng.Formula = info["old"]
            log.info("actions: undid %s!%s", info["sheet"], info["cell"])
            return Result(True, f"Undone: {info['sheet']}!{info['cell']} is back to "
                                "what it was.")
        except LookupError as e:
            return Result(False, str(e))
        except Exception as e:
            if not _is_busy(e):
                raise
            sleep(0.3)
    return Result(False, "Excel is busy. Finish editing the cell, then click Undo again.")
