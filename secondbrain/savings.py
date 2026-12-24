"""Small pure helpers for the cost cuts in the paid calls (research/cost.md).

Design note: "You can do the ones that you do to cut the cost further, which is
research one." The brain uses these; each says which lever of the cost plan it serves.
No Windows calls here except `screen_info`, which only reads a window's scaling and its
screen's size."""
from __future__ import annotations

import hashlib
import re
from dataclasses import replace, is_dataclass
from types import SimpleNamespace

# --- a model that always thinks ---

THINK_ROOM = 2000       # output tokens added for thinking, which counts toward max_tokens


def with_thinking(kwargs: dict) -> dict:
    """A request made for Haiku with thinking off, for a model that can't turn it off (Opus
    and Sonnet 5.6 answer "disabled" with a 400): no thinking field, room for the thinking,
    and low effort when the call named none, so the short answer isn't cut off."""
    out = {k: v for k, v in kwargs.items() if k != "thinking"}
    out["max_tokens"] = kwargs["max_tokens"] + THINK_ROOM
    out["output_config"] = {"effort": "low", **kwargs.get("output_config", {})}
    return out


# --- calls that take long, or can't be made ---

LONG_WAIT_S = 120.0     # an answer or a summary: a few thousand tokens, thinking first
HEARD_FOR_S = 30 * 60   # what was said to the voice assistant is "recent" this long
MAX_ADDRESS = 300


def same_title(known: dict, window: str, title: str) -> str:
    """The title a document already has in this session when `title` only words it another
    way ("Cost of Capital", "Lecture 4: Cost of Capital"), else `title` itself, kept for the
    next look. Other numbers ("Chapter 1", "Chapter 2") are another document."""
    def words(t):
        found = set(re.findall(r"\w+", t.casefold()))
        return {w for w in found if len(w) > 3}, {w for w in found if w.isdigit()}
    said = known.setdefault(window, [])
    long, nums = words(title)
    for old in said:
        old_long, old_nums = words(old)
        few = min(len(long), len(old_long))
        if old == title or (few >= 2 and len(long & old_long) == few
                            and (nums == old_nums or not nums or not old_nums)):
            return old
    said.append(title)
    del said[:-20]
    while len(known) > 200:
        known.pop(next(iter(known)))
    return title


def page_address(url) -> str:
    """A page's address as a call may see it: no sign-in or share secret, no tracking tail,
    no fragment, and short (a search or map page can carry a thousand characters)."""
    from .store import canonical_url
    return (canonical_url(url) or "")[:MAX_ADDRESS]


def no_such_model(model: str) -> str:
    return (f"Claude has no model called {model} for this key, so I've stopped looking. "
            "Check the names under [models] in config.toml, then start me again.")


def why_no_answer(cause) -> str:
    """One plain line for a question that got no answer, from the error behind it."""
    import anthropic
    if isinstance(cause, anthropic.RateLimitError):
        return "Claude is getting too many requests right now. Ask again in a minute."
    if isinstance(cause, anthropic.APITimeoutError):
        return "Claude took too long to answer. Ask again in a minute."
    if isinstance(cause, anthropic.APIConnectionError):
        return "I couldn't reach Claude. Check the internet, then ask again."
    return "Claude is having trouble right now. Ask again in a minute."


# --- lever 4: Excel, only what changed and what is in view ---

_COORD = re.compile(r"^([A-Z]{1,3})(\d+):\s")
_RUN = re.compile(r"^\s+\.\.\. same pattern across ([A-Z]{1,3})(\d+):([A-Z]{1,3})(\d+)")
_CELL = re.compile(r"^\$?([A-Za-z]{1,3})\$?(\d+)$")
_MAX_CHANGED = 40           # changed cells outside the view sent with a look, at most


def col_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


def parse_range(address: str):
    """(first row, first col, last row, last col) of an Excel address like "$A$1:$T$40"
    (the first area only), or None when it isn't one."""
    first = (address or "").split(",")[0].strip()
    if "!" in first:
        first = first.rsplit("!", 1)[1]
    parts = first.split(":")
    if not 1 <= len(parts) <= 2:
        return None
    m1, m2 = _CELL.match(parts[0].strip()), _CELL.match(parts[-1].strip())
    if not m1 or not m2:
        return None
    r1, c1 = int(m1.group(2)), col_index(m1.group(1))
    r2, c2 = int(m2.group(2)), col_index(m2.group(1))
    return min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2)


def _grow(area, rows: int, cols: int):
    if area is None:
        return None
    r1, c1, r2, c2 = area
    return max(1, r1 - rows), max(1, c1 - cols), r2 + rows, c2 + cols


def _inside(area, r: int, c: int) -> bool:
    return area is not None and area[0] <= r <= area[2] and area[1] <= c <= area[3]


def cell_lines(text: str) -> dict[str, str]:
    """Each filled cell's line in a workbook text from reader.read_open_workbook."""
    out = {}
    for line in (text or "").splitlines():
        m = _COORD.match(line)
        if m:
            out[m.group(1) + m.group(2)] = line
    return out


def workbook_for_look(wb, last: dict | None, *, margin_rows: int = 3):
    """What of the open workbook a look gets, and the state to keep for the next look.

    Returns (text, mode, state). mode is "unchanged" (one line: same workbook, same
    cells, same view as the last look), "view" (the cells in view and near the selection,
    plus cells that changed since the last look) or "full" (no view known: everything,
    as before 2026-11-20). The card call always gets the whole workbook."""
    text = wb.text or ""
    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()
    view = str(getattr(wb, "view", "") or "")
    state = {"path": wb.path, "hash": digest, "view": view, "cells": cell_lines(text)}
    same_book = bool(last) and last.get("path") == wb.path
    name = (wb.path or "").replace("/", "\\").rsplit("\\", 1)[-1] or "the workbook"
    if same_book and last.get("hash") == digest and last.get("view") == view:
        return (f"The open workbook ({name}) is unchanged since the last look, and so is the "
                "part in view.", "unchanged", state)
    area = parse_range(view)
    if area is None:
        return text, "full", state
    near = _grow(area, margin_rows, 1)
    sel = _grow(parse_range(str(getattr(wb, "selection", "") or "")), margin_rows, 2)
    kept, left_out, row_in = [], 0, None
    kept_cells = set()
    for line in text.splitlines():
        m = _COORD.match(line)
        if m:
            r, c = int(m.group(2)), col_index(m.group(1))
            row_in = r if (near[0] <= r <= near[2]) else None
            if _inside(near, r, c) or _inside(sel, r, c):
                kept.append(line)
                kept_cells.add(m.group(1) + m.group(2))
            else:
                left_out += 1
            continue
        run = _RUN.match(line)
        if run:
            if row_in is not None and row_in == int(run.group(2)):
                kept.append(line)
            continue
        kept.append(line)                       # titles, sheet names, the path
    if same_book:
        before = last.get("cells") or {}
        changed = [line for key, line in state["cells"].items()
                   if key not in kept_cells and before.get(key) != line]
        gone = [key for key in before if key not in state["cells"]]
        if changed or gone:
            kept.append("## Changed since the last look, outside the view")
            kept.extend(changed[:_MAX_CHANGED])
            if gone:
                kept.append("Emptied: " + ", ".join(gone[:_MAX_CHANGED]))
            left_out -= min(len(changed), _MAX_CHANGED)
    if left_out > 0:
        kept.append(f"({left_out} other filled cells are out of view and not listed here.)")
    kept.insert(0, f"In view: {view}" + (f"; selected: {wb.selection}"
                                         if getattr(wb, "selection", "") else ""))
    return "\n".join(kept), "view", state


# --- lever 2: text the PC already read from the screen ---

def _line_parts(item):
    """(text, top y or None) of one OCR line, whatever shape the watcher gives it."""
    text, box = None, None
    if isinstance(item, str):
        return item, None
    if isinstance(item, dict):
        text = item.get("text")
        box = item.get("box") or item.get("rect") or item.get("bbox")
        if box is None and "y" in item:
            box = (item.get("x", 0), item["y"])
    elif isinstance(item, (tuple, list)) and item:
        text = item[0]
        box = item[1] if len(item) > 1 else None
        if len(item) >= 5 and not isinstance(box, (tuple, list, dict)):
            box = tuple(item[1:5])
    else:
        text = getattr(item, "text", None)
        box = getattr(item, "box", None) or getattr(item, "rect", None)
    top = None
    if isinstance(box, dict):
        top = box.get("y", box.get("top"))
    elif isinstance(box, (tuple, list)) and len(box) >= 2:
        top = box[1]
    elif box is not None:
        top = getattr(box, "y", getattr(box, "top", None))
    try:
        top = float(top) if top is not None else None
    except (TypeError, ValueError):
        top = None
    return (str(text) if text is not None else ""), top


def screen_lines(obs, skip_top: float = 0.0) -> list[tuple[str, float | None]]:
    """The OCR lines of a look (from the watcher), minus any above skip_top (the
    browser's own bars). [] when OCR didn't run."""
    lines = getattr(obs, "ocr_lines", None) or []
    out = []
    for item in lines:
        text, top = _line_parts(item)
        text = " ".join(text.split())
        if not text:
            continue
        if skip_top and top is not None and top < skip_top:
            continue
        out.append((text, top))
    if not out and not lines:
        raw = getattr(obs, "ocr_text", None) or ""
        out = [(" ".join(t.split()), None) for t in raw.splitlines() if t.strip()]
    return out


def screen_text(obs, skip_top: float = 0.0) -> str:
    """All the words the PC read on screen, one line each."""
    return "\n".join(t for t, _ in screen_lines(obs, skip_top))


# --- lever 8: placing a card without the picture ---

_QMAP = str.maketrans({chr(0x2018): "'", chr(0x2019): "'", chr(0x201C): '"',
                       chr(0x201D): '"', chr(0x2013): "-", chr(0x2014): "-", chr(0x00A0): " "})


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").translate(_QMAP)).strip().lower()


def _line_box(item):
    """(text, (x, y, w, h)) of one OCR line, or None without a full box."""
    if isinstance(item, (tuple, list)) and len(item) >= 2:
        text, box = item[0], item[1]
    else:
        text, box = getattr(item, "text", None), getattr(item, "box", None)
    if text is None or not isinstance(box, (tuple, list)) or len(box) < 4:
        return None
    try:
        return str(text), tuple(float(v) for v in box[:4])
    except (TypeError, ValueError):
        return None


def text_box(target: str, lines, *, crop: int = 0, min_side: int = 10):
    """Where the words `target` sit in the picture that was sent, as (x, y, w, h), from
    Windows' OCR lines. The OCR boxes are in the picture before the browser bars were cut
    (`crop` rows), so they move up by that much. None unless the place is certain: the
    words must be in exactly one line (or run over neighbouring lines, each wholly in the
    words), and be long enough not to match by chance."""
    want = _plain(target).strip(" .,;:\"'")
    if len(want) < 6 or (len(want.split()) < 2 and len(want) < 8):
        return None
    rows = [r for r in (_line_box(i) for i in lines or []) if r is not None]
    rows = [(_plain(t), (x, y - crop, w, h)) for t, (x, y, w, h) in rows if y - crop >= 0]
    found = [(t, b) for t, b in rows if want in t]
    if len(found) == 1:
        t, (x, y, w, h) = found[0]
        start = t.index(want)
        x0 = x + w * start / max(1, len(t))
        x1 = x + w * (start + len(want)) / max(1, len(t))
        box = (x0, y, x1 - x0, h)
    elif found:
        return None                 # the same words in two places: which one?
    else:
        idx = [i for i, (t, _) in enumerate(rows) if len(t) >= 12 and t in want]
        if not idx or idx != list(range(idx[0], idx[0] + len(idx))):
            return None
        if sum(len(rows[i][0]) for i in idx) < 0.6 * len(want):
            return None             # most of the words aren't on the screen
        bs = [rows[i][1] for i in idx]
        x0, y0 = min(b[0] for b in bs), min(b[1] for b in bs)
        x1, y1 = max(b[0] + b[2] for b in bs), max(b[1] + b[3] for b in bs)
        box = (x0, y0, x1 - x0, y1 - y0)
    x, y, w, h = box
    if w < min_side:                # small text: grow the box around its middle
        x, w = x - (min_side - w) / 2, min_side
    if h < min_side:
        y, h = y - (min_side - h) / 2, min_side
    return (max(0, round(x)), max(0, round(y)), round(w), round(h))


_ONE_CELL = re.compile(r"(?:'?([^'!]+?)'?!)?\$?([A-Za-z]{1,3})\$?(\d{1,7})")


def cell_ref(text: str) -> tuple[str, str]:
    """("C4", "Sheet") from "C4", "$C$4" or "DCF!C4"; ("", "") when it isn't one cell."""
    m = _ONE_CELL.fullmatch((text or "").strip())
    if not m:
        return "", ""
    return f"{m.group(2).upper()}{m.group(3)}", (m.group(1) or "").strip()


def article_text(obs, skip_top: float = 0.0, *, min_para_words: int = 12) -> str:
    """The body text of a page read by OCR, in paragraphs, without menus and buttons:
    lines are joined into paragraphs at a gap bigger than the usual line spacing, and
    paragraphs shorter than min_para_words are dropped (menus, buttons, captions)."""
    lines = screen_lines(obs, skip_top)
    if not lines:
        return ""
    tops = [t for _, t in lines if t is not None]
    gaps = sorted(b - a for a, b in zip(tops, tops[1:]) if b > a)
    usual = gaps[len(gaps) // 2] if gaps else None
    paras, cur, prev = [], [], None
    for text, top in lines:
        new_para = False
        if top is not None and prev is not None and usual:
            new_para = top < prev or top - prev > 1.6 * usual
        if new_para and cur:
            paras.append(" ".join(cur))
            cur = []
        cur.append(text)
        prev = top if top is not None else prev
    if cur:
        paras.append(" ".join(cur))
    if not tops:                    # no boxes: one block, keep only lines of real text
        body = " ".join(t for t, _ in lines if len(t.split()) >= 4)
        return body if len(body.split()) >= min_para_words else ""
    return "\n\n".join(p for p in paras if len(p.split()) >= min_para_words)


# --- lever 3: how strongly a keyword passage matches ---

_WORD = re.compile(r"[^\W_]+", re.U)


def _stem(t: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if len(t) > len(suffix) + 3 and t.endswith(suffix):
            return t[:-len(suffix)]
    return t


def _stems(text: str) -> list[str]:
    return [_stem(t) for t in _WORD.findall((text or "").casefold())]


def keyword_hits(keywords, text: str) -> tuple[int, bool]:
    """How many of the look's keywords the passage holds, and whether a keyword of two
    or more words is in it as a phrase."""
    body = _stems(text)
    words = set(body)
    joined = " " + " ".join(body) + " "
    hits, phrase = 0, False
    for kw in keywords or []:
        toks = _stems(str(kw))      # every token: "M&A" is "m a", "Porter's" is "porter s"
        if not toks or (len(toks) == 1 and len(toks[0]) < 2 and not toks[0].isdigit()):
            continue
        if len(toks) >= 2:
            if " " + " ".join(toks) + " " in joined:
                hits += 1
                phrase = True
        elif toks[0] in words:
            hits += 1
    return hits, phrase


# --- lever 13: the browser's own bars ---

def screen_info(window):
    """(dots per inch of the window, its screen's rectangle or None). Read-only Windows
    calls; 96 and None when Windows doesn't say."""
    dpi, bounds = 96, None
    try:
        import ctypes
        got = int(ctypes.windll.user32.GetDpiForWindow(int(window.hwnd)))
        if got > 0:
            dpi = got
    except Exception:
        pass
    try:
        from . import winapi
        bounds = winapi.monitor_rect(window.monitor)
    except Exception:
        bounds = None
    return dpi, bounds


def bars_crop(obs, px_at_100: int, info=screen_info) -> int:
    """How many picture rows at the top of a browser look are its tabs and address bar
    (the address is sent as text). 0 for other apps, full screen, or no rectangle."""
    if px_at_100 <= 0 or obs.window.exe not in _browsers() or not obs.rect:
        return 0
    dpi, bounds = info(obs.window)
    rect = obs.rect
    if bounds and rect[1] <= bounds[1] and rect[3] >= bounds[3]:
        return 0                    # full screen (F11 or a video): no bars to crop
    real = px_at_100 * dpi / 96.0
    rect_h = rect[3] - rect[1]
    img_h = obs.image.size[1]
    if rect_h <= 0 or real * 3 > rect_h:
        return 0
    return int(real * img_h / rect_h)


def crop_top(obs, rows: int):
    """The same look with the top `rows` picture rows cut off. The rectangle moves down
    with it, so a card's arrow still lands where the model points."""
    if rows <= 0:
        return obs
    img = obs.image
    w, h = img.size
    rect = obs.rect
    cut_real = round(rows * (rect[3] - rect[1]) / h)
    new = dict(image=img.crop((0, rows, w, h)), rect=(rect[0], rect[1] + cut_real, rect[2], rect[3]))
    try:
        from . import capture
        new["tokens"] = capture.image_tokens(new["image"].size)
    except Exception:
        pass
    if is_dataclass(obs):
        return replace(obs, **{k: v for k, v in new.items() if hasattr(obs, k)})
    out = SimpleNamespace(**vars(obs))
    for k, v in new.items():
        setattr(out, k, v)
    return out


def _browsers():
    from . import context
    return context.BROWSERS
