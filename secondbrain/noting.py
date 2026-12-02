"""'Hey Jarvis, note this' ("Build the hey jarvis note this thing").

His words are saved exactly, apart from anything the model wrote, with what was in front
of him at that moment, taken from what the app already knows (the window in front, the
watcher's page address, the brain's last look of that same window) and, in Excel, the
workbook, sheet and selected cell (read only). No call to Claude. The block list and the
secrets check run on everything saved."""
from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass

from . import context

log = logging.getLogger("secondbrain.noting")


@dataclass
class Moment:
    """What was in front of him when he said it."""
    when: str
    exe: str = ""
    app: str = ""
    window: str = ""
    address: str = ""
    article: str = ""
    seen: str = ""          # Second Brain's own one-line words about the screen
    excerpt: str = ""       # screen text from the last look of this window
    excel: dict | None = None


def gather(win, *, watcher=None, brain=None, own_pid: int = 0, max_age_s: float = 600,
           now: float | None = None) -> Moment:
    """Cheap, on the Qt thread: no Windows call beyond what the caller passed in."""
    now = time.time() if now is None else now
    m = Moment(when=time.strftime("%Y-%m-%d %H:%M:%S"))
    obs = getattr(brain, "_last_obs", None) if brain is not None else None
    see = (getattr(brain, "_last_see", None) or {}) if brain is not None else {}
    fresh = obs is not None and now - float(getattr(obs, "ts", 0)) <= max_age_s
    if win is None or getattr(win, "is_shell", False) or win.pid == own_pid or win.minimized:
        if not fresh:
            return m
        win = obs.window                # the desktop or our own box: the last look's window
    m.exe, m.window = win.exe, win.title
    m.app = context.app_kind(win.exe, win.title)[1]
    if watcher is not None and getattr(watcher, "_ctx_key", None) == (win.hwnd, win.title):
        m.address = getattr(watcher, "_url", None) or ""
    same = fresh and obs.window.hwnd == win.hwnd and obs.window.title == win.title
    if same and obs.url and m.address and obs.url != m.address:
        same = False                    # another page in the same tab
    if same:
        m.address = m.address or (obs.url or "")
        m.seen = str(see.get("what") or "")
        m.article = str(see.get("article_title") or "") if see.get("is_article") else ""
        m.excerpt = str(see.get("visible_text") or "")
    return m


def excel_selection(*, excel=None) -> dict | None:
    """Workbook, path, sheet and the selected cell of the running Excel. Read only: a few
    property reads, never starts Excel. `excel` is a fake Application for tests."""
    from . import reader
    com = None
    try:
        if excel is None:
            import pythoncom
            import win32com.client
            com = pythoncom
            try:
                pythoncom.CoInitialize()
            except Exception:
                com = None
            excel = win32com.client.GetActiveObject("Excel.Application")

        def read():
            wb = excel.ActiveWorkbook
            if wb is None:
                return None
            cell = excel.ActiveCell
            formula = str(cell.Formula or "")
            return {"workbook": str(wb.Name), "path": str(wb.FullName),
                    "sheet": str(excel.ActiveSheet.Name),
                    "cell": str(cell.Address).replace("$", ""),
                    "value": reader._fmt_value(reader._excel_value(cell.Value)),
                    "formula": formula if formula.startswith("=") else ""}
        return reader._retry(read, time.sleep, "selected cell")
    except Exception as exc:
        log.info("noting: Excel's selection not read (%s)", type(exc).__name__)
        return None
    finally:
        excel = None
        if com is not None:
            try:
                com.CoUninitialize()
            except Exception:
                pass


def screen_lines(m: Moment, excerpt_chars: int = 700) -> list[str]:
    lines = [f"- When: {m.when}"]
    if m.app:
        lines.append(f"- App: {m.app}")
    if m.window:
        lines.append(f"- Window: {m.window}")
    if m.address:
        lines.append(f"- Address: {m.address}")
    if m.article:
        lines.append(f"- Article: {m.article}")
    if m.excel:
        x = m.excel
        cell = f"{x['cell']} = {x['value']}" + (f" ({x['formula']})" if x.get("formula") else "")
        lines.append(f"- Excel: {x['workbook']}, sheet {x['sheet']}, cell {cell}")
    if m.seen:
        lines.append(f"- Second Brain saw (its words, not yours): {m.seen}")
    text = " ".join(m.excerpt.split())
    if text:
        if len(text) > excerpt_chars:
            text = text[:excerpt_chars].rstrip() + " ..."
        lines += ["", "> " + text]
    return lines


def clean(m: Moment, privacy) -> str:
    """Drop whatever the block list or the secrets check refuses. Returns a short reason
    when the screen was dropped (the words are checked by the caller)."""
    v = privacy.check(m.exe, m.window, m.address or None)
    if not v.allowed:
        keep = Moment(when=m.when)
        m.__dict__.update(keep.__dict__)
        return v.reason
    if m.excel and not privacy.check_path(m.excel.get("path", "")).allowed:
        m.excel = None
    if not privacy.check_text(m.excerpt).allowed:
        m.excerpt = ""
    rest = " ".join([m.window, m.address, m.article, m.seen]
                    + ([m.excel.get("value", ""), m.excel.get("formula", "")] if m.excel else []))
    if not privacy.check_text(rest).allowed:
        m.window = m.address = m.article = m.seen = ""
        m.excel = None
        return "something private on screen"
    return ""


def note(words: str, m: Moment, *, vault, privacy, excerpt_chars: int = 700) -> dict:
    """Save the note and return the NOTED card. Never raises for a refusal."""
    words = (words or "").strip()
    card = {"id": uuid.uuid4().hex[:10], "kind": "noted", "ts": time.time(), "points": []}
    v = privacy.check_text(words)
    if not v.allowed:
        return dict(card, kind="error", headline="Not noted",
                    text="Not noted", points=[f"What you said looks like a {v.reason}, so "
                                              "nothing was saved."])
    blocked = clean(m, privacy)
    lines = screen_lines(m, excerpt_chars)
    if blocked:
        lines.append(f"- Nothing from the screen was kept: {blocked}.")
    if not words and blocked:
        return dict(card, kind="note", headline="Nothing noted",
                    text="Nothing noted",
                    points=[f"The window in front is on the block list ({blocked})."])
    saved = vault.save_noted(words, "\n".join(lines))
    where = " · ".join(x for x in ("Noted", m.app, context.page_title(m.window)[:60]) if x)
    points = []
    if m.article:
        points.append("From: " + m.article)
    if m.excel:
        points.append(f"{m.excel['workbook']} · {m.excel['sheet']}!{m.excel['cell']}")
    if m.address and not m.article:
        points.append(m.address)
    if blocked:
        points.append("Nothing from the screen was kept: " + blocked)
    headline = words or "Noted what was on your screen"
    return dict(card, headline=headline, text=headline, where=where, points=points,
                note_path=str(saved.path), note_id=saved.id)
