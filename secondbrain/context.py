"""What kind of window is in front, and for a browser, which page it shows."""
from __future__ import annotations

import logging
import re
import time

log = logging.getLogger("secondbrain.context")

BROWSERS = {"brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "vivaldi.exe"}

# exe -> (kind, name shown in the panel)
APPS = {
    "brave.exe": ("browser", "Brave"), "chrome.exe": ("browser", "Chrome"),
    "msedge.exe": ("browser", "Edge"), "firefox.exe": ("browser", "Firefox"),
    "excel.exe": ("spreadsheet", "Excel"), "winword.exe": ("document", "Word"),
    "powerpnt.exe": ("slides", "PowerPoint"), "outlook.exe": ("email", "Outlook"),
    "olk.exe": ("email", "Outlook"), "claude.exe": ("ai chat", "Claude"),
    "chatgpt.exe": ("ai chat", "ChatGPT"), "code.exe": ("code", "VS Code"),
    "cursor.exe": ("code", "Cursor"), "windowsterminal.exe": ("terminal", "Terminal"),
    "acrobat.exe": ("pdf", "Acrobat"), "acrord32.exe": ("pdf", "Acrobat Reader"),
    "sumatrapdf.exe": ("pdf", "Sumatra PDF"), "notepad.exe": ("text", "Notepad"),
    "obsidian.exe": ("notes", "Obsidian"), "notion.exe": ("notes", "Notion"),
    "explorer.exe": ("files", "File Explorer"), "whatsapp.exe": ("chat", "WhatsApp"),
    "whatsapp.root.exe": ("chat", "WhatsApp"), "slack.exe": ("chat", "Slack"),
    "teams.exe": ("chat", "Teams"), "ms-teams.exe": ("chat", "Teams"),
    "zoom.exe": ("call", "Zoom"),
}

# Web apps, told apart by the tab's title (the browser's name is cut off first).
_WEB = [
    (r"\bgmail\b|\boutlook\b.*\bmail\b", "email", "Gmail"),
    (r"\bclaude\b", "ai chat", "Claude"),
    (r"\bchatgpt\b", "ai chat", "ChatGPT"),
    (r"\bgemini\b", "ai chat", "Gemini"),
    (r"google sheets", "spreadsheet", "Google Sheets"),
    (r"google docs", "document", "Google Docs"),
    (r"google slides", "slides", "Google Slides"),
    (r"\bwhatsapp\b", "chat", "WhatsApp"),
    (r"\blinkedin\b", "social", "LinkedIn"),
    (r"\byoutube\b", "video", "YouTube"),
    (r"\.pdf\b", "pdf", "PDF"),
]
# A hyphen or one of the two long dashes, built from code points so this file holds none.
_DASHES = "-" + chr(0x2014) + chr(0x2013)
_BROWSER_SUFFIX = re.compile(r"\s[" + _DASHES + r"]\s(Brave|Google Chrome|Microsoft.? Edge|"
                             r"Mozilla Firefox|Opera|Vivaldi)\s*$", re.I)


def page_title(title: str) -> str:
    """A browser window's title without ' - Brave' on the end."""
    return _BROWSER_SUFFIX.sub("", title).strip()


def app_kind(exe: str, title: str) -> tuple[str, str]:
    """(kind, name for the panel). kind is one of: browser, reading, spreadsheet, document,
    slides, email, ai chat, code, terminal, pdf, notes, chat, files, video, social, call,
    text, other."""
    exe = (exe or "").lower()
    kind, name = APPS.get(exe, ("other", exe.removesuffix(".exe").title() or "App"))
    if exe == "applicationframehost.exe":        # Store apps hide behind this host
        kind, name = "other", (title.split(" - ")[-1].strip() or "App")
        if "whatsapp" in title.lower():
            kind, name = "chat", "WhatsApp"
    if kind == "browser":
        t = page_title(title).lower()
        for pattern, web_kind, web_name in _WEB:
            if re.search(pattern, t):
                return web_kind, f"{web_name} ({name})"
    return kind, name


# --- the page address ------------------------------------------------------------------

_ADDRESS_NAME = re.compile(r"address|search bar|url|location", re.I)
_bars: dict[int, object] = {}       # window -> its address bar control, once found


def browser_url(hwnd: int, *, budget_s: float = 0.6) -> str | None:
    """The text in a Chromium browser's address bar, or None. The bar hides 'https://'
    and holds half-typed text while he types, so the caller treats this as a hint.

    Must run on a thread that set up UI Automation (uiautomation's
    UIAutomationInitializerInThread); the watcher thread does."""
    try:
        import uiautomation as auto
    except ImportError:
        log.warning("context: uiautomation isn't installed; no page addresses")
        return None
    try:
        bar = _bars.get(hwnd)
        if bar is not None:
            try:
                return _value(bar)
            except Exception:
                _bars.pop(hwnd, None)       # the control went stale: look again
        root = auto.ControlFromHandle(hwnd)
        if root is None:
            return None
        bar = _find_bar(auto, root, time.monotonic() + budget_s)
        if bar is None:
            return None
        if len(_bars) > 50:
            _bars.clear()
        _bars[hwnd] = bar
        return _value(bar)
    except Exception:
        log.info("context: couldn't read the address bar", exc_info=True)
        return None


def _value(bar) -> str | None:
    text = (bar.GetValuePattern().Value or "").strip()
    return text or None


def _find_bar(auto, root, deadline: float):
    """Breadth-first, toolbar first. Web content (Document controls) is never entered:
    a page can hold thousands of controls, and the bar is never inside one."""
    queue = [(root, 0)]
    seen = 0
    while queue and time.monotonic() < deadline and seen < 600:
        ctl, depth = queue.pop(0)
        seen += 1
        try:
            kind = ctl.ControlType
            if kind == auto.ControlType.EditControl and _ADDRESS_NAME.search(ctl.Name or ""):
                return ctl
            if kind == auto.ControlType.DocumentControl or depth >= 9:
                continue
            queue.extend((c, depth + 1) for c in ctl.GetChildren())
        except Exception:
            continue        # a control that vanished mid-walk
    return None
