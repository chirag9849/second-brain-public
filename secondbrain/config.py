"""Settings. Anything in config.toml replaces the default below."""
from __future__ import annotations

import copy
import math
import logging
import os
import tomllib
from datetime import date
from pathlib import Path

log = logging.getLogger("secondbrain.config")

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
VAULT = ROOT / "vault"
CONFIG_FILE = ROOT / "config.toml"

DEFAULTS: dict = {
    "panel": {
        "screen": 1,            # the panel's home screen (numbers: see [screens])
        "away_screen": 2,       # where it goes while you work on its home screen
        "width": 430,           # in 100%-scaling pixels
        "height": 680,
        "corner": "top-right",  # top-right | top-left | bottom-right | bottom-left
        "margin": 24,
        "font_pt": 10.5,
        # glass = Windows blurs what is behind the panel. opacity = how solid the dark
        # tint over that blur is (1 = solid). Cards sit on top and are more solid still.
        # blur_tint = how dark Windows makes the blur itself, opacity = the tint the
        # panel lays over it, card_extra = how much more solid a card is than the panel.
        "glass": True,
        "blur_tint": 0.22,
        "opacity": 0.34,
        "card_extra": 0.18,
        # A removed card (X or Clear) can be brought back for this long. fold_older: when
        # a new card arrives the older ones fold to one line.
        "undo_seconds": 12,
        "fold_older": True,
        # Show the panel when you share your screen (Meet, Zoom). Its own looks never
        # include it (watcher.own_rects).
        "in_screen_shares": True,
    },
    "screens": {
        # Screen numbers used by "screen" and "away_screen" above. Each number in this
        # list is a refresh rate in Hz: the first screen found with that rate gets that
        # place (first number = screen 1, and so on). Screens not matched follow, left to
        # right. An empty list means plain left-to-right order.
        "by_refresh": [],
    },
    "watch": {
        # A look needs a key press or mouse move AND a visible change; these set how big
        # and how settled.
        "tick_s": 0.6,              # how often the window in front is checked
        "settle_s": 3.0,            # the screen must be still this long before a look
        "min_gap_s": 15.0,          # least time between two looks
        "busy_every_s": 60.0,       # while you keep typing or scrolling, look this often anyway
        "idle_pause_s": 180,        # no keys or mouse for this long: stop looking
        "changed_fraction": 0.04,   # share of the picture that must change to count
        "max_looks_per_minute": 4,
        "long_edge": 1280,          # pictures are shrunk to this before they are sent
        "skip_apps": ["vlc.exe", "spotify.exe"],
        "skip_titles": ["Netflix"],
    },
    "gate": {
        # The free check before every paid look (secondbrain/gate.py). Windows' own OCR
        # reads the window (on this PC, in memory); a look is paid for only when the words really changed.
        "on": True,                 # false: every look the pixel check asks for is paid
        "ocr": True,                # false: no OCR at all (no text check, no secrets check)
        "min_new_words": 12,        # words on new lines that always earn a look
        "min_new_share": 0.3,       # or this share of the window's words, if at least
        "min_share_words": 4,       # this many (short windows: a dialog, a chat reply)
        "min_words": 6,             # fewer words than this: too little text, pixels decide
        "line_seen": 0.6,           # a line is old if this share of its word pairs was seen
        "big_change": 0.30,         # same words but this much of the picture changed: look
        "excel_cells": True,        # Excel: fingerprint the cells in view instead of OCR
        # "Busy" looks (while the screen keeps changing) only if you used the keyboard or
        # mouse this recently. A reply streaming by itself waits until it settles.
        "busy_input_s": 10.0,
        "secrets_check": True,      # the OCR text is checked for keys and card numbers
                                    # before any picture is sent (privacy.check_text)
        "ocr_timeout_s": 3.0,
        "log_every": 50,            # a summary of the gate's counts every this many checks
    },
    "games": {
        # Watching stops while a game is running (secondbrain/games.py). Uses no
        # graphics card.
        "check": True,
        "extra": [],                # more game .exe names
        "never": [],                # .exe names that are never a game
        "interval_s": 2.0,          # how often the process list is read
        "hold_s": 10.0,             # a game still counts this long after it is gone
    },
    "privacy": {
        # The built-in list (banking, password managers, private windows, sign-in pages)
        # is in secondbrain/privacy.py. These add to it or take from it.
        "extra_apps": [],
        "extra_sites": [],
        "extra_titles": [],
        "allow_apps": [],
        "allow_sites": [],
    },
    "models": {
        # watch: reads the screen. cards: writes the cards. write: summaries of saved
        # articles. ask: the Ask box and spoken questions.
        "watch": "claude-haiku-5-5",
        "cards": "claude-haiku-5-5",
        "write": "claude-haiku-5-5",
        "ask": "claude-sonnet-5-5",
    },
    "spotlight": {
        # The small pointer (ring, arrow, bubble) on the screen you are working on.
        # mode: "important" = by itself only for a high-priority fix; "click" = only when
        # you press "Show me" on a card; "off" = never.
        "mode": "important",
        "seconds": 14,              # how long it stays if you do nothing
        "min_gap_s": 120,           # least time between two that appear by themselves
        "in_screen_shares": True,   # visible when you share your screen
        "opacity": 0.55,            # how solid the tint over the bubble's frosted glass is
    },
    "better_prompt": {
        # While Claude is in front and Relay (a separate local tool, optional) holds the
        # draft you are typing, a "Better prompt" card with a Copy action. It never types
        # into Claude. Off while Second Brain is paused. Counts against the
        # daily spend cap and is written to the ledger as "better_prompt".
        "enabled": True,
        "url": "http://127.0.0.1:8765/draft",   # Relay's server; only this PC
        "poll_s": 2.0,              # how often Relay is asked, only while Claude is in front
        "timeout_s": 1.0,           # Relay down or slow: do nothing, quietly
        "max_age_s": 20,            # a draft older than this is not what you are typing now
        "min_chars": 40,
        "min_change": 0.30,         # a new card needs a draft this different from the last
        "wait_s": 1.5,              # the draft must hold still this long (you may be typing)
        "min_gap_s": 10.0,          # never more than one model call in this time
        "max_notes": 3,             # your notes offered as context, at most
        # Advice (2026-12-04): the card names up to 3 things to improve and offers the
        # better prompt under Copy.
        "min_words": 8,             # a shorter draft is left alone
        "local_check": True,        # a draft the free local check finds clear is never sent
        "card_gap_s": 90.0,         # least time between two cards (Claude or WhatsApp)
        "max_per_hour": 6,          # most cards an hour
        # The same help for the message you write in WhatsApp (Brave or the app). The draft
        # is read from the screen by Windows' OCR, which cannot always tell it from the
        # chat's other text, so it is OFF until the PC check says it is reliable.
        # "off" = nothing; "check" = only counts in the log, no paid call, no card;
        # "on" = a card for a draft of chat_min_words or more, but ONLY with
        # whatsapp_verified = true; "on" alone behaves exactly as "check" (counts only).
        "whatsapp": "off",
        # Set true only after the PC geometry check passed for all four cases (info panel,
        # reply quote, empty box, read-only group notice): see the report.
        "whatsapp_verified": False,
        "chat_min_words": 10,       # a shorter message is left alone
        "chat_max_words": 150,      # a longer one is probably not only your draft
        "chat_idle_s": 20.0,        # you must have typed or clicked this recently
        "chat_gap_s": 120.0,        # least time between two paid calls for chats
        "chat_band": 0.08,          # the message box is the lowest this share of the window
        "chat_left": 0.30,          # and starts right of this share of its width
    },
    "lab": {
        # Two free ideas run in SHADOW (2026-12-04): they log what they would have shown
        # (counts and note ids only, in data/lab_shadow.jsonl), show nothing and cost
        # nothing. They stop by themselves `days` days after the first run.
        # scripts/lab_report.py reads the log. Needs the local meaning search.
        "shadow": True,
        "days": 7,
        "chat_floor": 0.62,         # idea 1: a note this close to a chat is "your notes on this"
        "chat_notes": 3,            # at most this many notes in one
        "link_floor": 0.70,         # idea 2: a key point this close to the page you read
        "min_age_h": 6.0,           # idea 2: the note was first read at least this long ago
        "need_overlap": 2,          # idea 2: shared words or names the link must have
        "min_words": 80,            # idea 2: the page must have this many words on screen
        "repeat_s": 600.0,          # the same window and notes are logged once in this time
        "opened_hours": 24.0,       # "opened later" counts within this many hours
    },
    "owner": {
        # One or two lines about you and your work, sent with each look so the
        # suggestions fit you. Empty by default.
        "about": "",
    },
    "suggest": {
        "min_gap_s": 40,                 # least time between two cards 
        "quiet_after_not_now_min": 10,   # "Not now" silences that app for this long
        "similar": 0.6,                  # how alike two suggestions must be to count as a repeat
        # While you read, the look names one thing worth adding and a LEARN card is
        # written.
        "learn": True,
        "learn_gap_s": 120,              # least time between two LEARN cards
    },
    "reading": {
        "min_words_to_summarise": 150,   # a page read from the screen gets a summary after this
        "max_chars_to_summarise": 60000,
    },
    "files": {"max_chars": 12000},       # how much of an open workbook is sent with a look
    "cost": {
        # Cost levers; the number in brackets names the lever in the project's cost
        # notes.
        "offered_forget_min": 30,   # (3) a passage offered for a window isn't offered again for this long
        "min_keyword_hits": 2,      # (3) a keyword passage needs this many of the look's keywords,
                                    #     or one keyword of two or more words as a phrase
        "min_bm25": 0.0,            # (3) and at least this keyword score (0 = off; tune on a bigger vault)
        "cards_from_journal": False,  # (3) day-journal lines are not offered to automatic cards
        "min_idea_strength": 4,     # (6) an idea alone pays for a card call only at this strength (1 to 5)
        "shown_headlines": 5,       # (5) recent card headlines sent with each call (was 12 with points)
        "excel_view_only": True,    # (4) a look gets the cells in view, or one line if nothing changed
        "excel_margin_rows": 3,     # (4) rows around the view and the selection also sent
        "skip_copy_when_saved": True,  # (2) no copied text for a page already saved from its address
        "use_screen_ocr": True,     # (2) text the PC read on screen replaces the model's copy
        "min_ocr_words": 40,        # (2) an article screenful from OCR needs this many words, else the model copies
        "crop_browser_bars_px": 76,  # (13) tab strip and address bar cut from browser pictures,
                                     #      at 100% scaling (0 = off)
        # (2) No paid look while you scroll a page already saved in full from its address,
        # until the address or tab changes or this many seconds pass since the last look.
        "skip_scroll_on_saved": True,
        "saved_scroll_hold_s": 120,
        # (8) An automatic card about text is written from the text the PC read, without
        # the picture; the arrow is placed from the OCR lines or Excel's own cell position.
        # Charts, slides and other visual work keep the picture, and so do your questions.
        "card_text_only": True,
        "card_text_kinds": ["email", "ai chat", "document", "code", "notes", "text", "chat",
                            "terminal", "browser", "reading", "social"],
        "card_text_excel": True,     # Excel too, when its formulas were read
        "card_text_min_words": 30,   # OCR words needed to go without the picture
        "card_text_chars": 3000,     # screen text sent in place of the picture
    },
    "meaning": {
        # Local meaning search. Runs on the processor; the model (about
        # 67 MB) is downloaded once into the project's models folder.
        "enabled": True,
        "model": "BAAI/bge-small-en-v1.5",
        "threads": 2,
        "floor": 0.70,              # a passage found by meaning alone must be this close (0 to 1)
        "floor_with_keywords": 0.60,  # a keyword passage must be at least this close in meaning
    },
    "spend": {
        "daily_cap_inr": 25,
        "usd_to_inr": 88,
        # Amounts are in Indian rupees (INR). usd_to_inr converts the dollar prices of
        # the Claude models. A higher cap for a while: boost_cap_inr applies through
        # boost_until (a date like "2026-12-31"), then daily_cap_inr again. 0 = off.
        "boost_cap_inr": 0,
        "boost_until": "",
    },
    "api": {"key_env": "SECOND_BRAIN_API_KEY"},   # not "keys": that name belongs to dict
    # search: opens the box for searching your notes from any window ("" = no shortcut).
    "hotkey": {"pause": "ctrl+alt+b", "search": "ctrl+alt+f", "ask": "ctrl+alt+a"},
    # Presenter mode: while you share your screen the panel is readable from far away
    # and your private notes stay private. Switched by voice, the tray menu, or found by
    # itself from the sharing bars of Zoom, Teams and the browser (Meet).
    "presenter": {
        "auto_detect": True,        # turn on by itself while a share is found
        "poll_s": 2.0,              # how often the open windows are checked for a share
        "end_after_s": 6.0,         # the share must be gone this long before it turns off
        "scale": 1.3,               # how much larger the cards' text is while presenting
        # Cards shown only as a title while presenting: what you said to a voice
        # assistant, search passages from your notes, your spoken notes ("noted") and your
        # day and week reviews. Quotes are hidden on every card.
        "private_kinds": ["heard", "search", "jot", "noted", "review", "journal", "better",
                          "better_msg", "recall"],
        # Window titles (regular expressions) that mean "a share is on", for an app the
        # built-in list misses. Any app.
        "extra_share_titles": [],
    },
    # The model tour: "walk them through the model" steps the pointer's ring through the
    # key cells of the sheet in front, one short line at each.
    "tour": {
        "step_s": 8.0,              # moves on by itself after this long
        "max_stops": 8,
        # Cells off the screen: scroll Excel to them only if you allow it (off: they are
        # skipped and the panel says which).
        "scroll_to_cells": False,
        # One Haiku call writes the lines (about Rs 0.02 a tour); False = local wording.
        "use_model": True,
    },
    # Day and week in review. Counted for free from data\journal.jsonl (text only: one
    # line per look, never screen text, a window title or a picture, nothing from a
    # blocked look), the button log and the spend ledger; then one cheap Haiku line, which
    # can be switched off.
    "review": {
        "keep_days": 30,            # journal lines older than this are dropped
        "day_starts_at": 4,         # a day runs 4 am to 4 am: past midnight is still tonight
        "gap_cap_min": 5.0,         # a look counts for at most this long when the next is late
        "focus_min": 25.0,          # a focus block: at least this long on one app and activity
        "focus_grace_min": 2.0,     # a detour shorter than this doesn't end a focus block
        "write_summary": True,      # one Haiku call (about Rs 0.02) for "what it added up to"
        "min_active_min": 10.0,     # less recorded than this: numbers only, no call
        "offer_last_day": True,     # first start of a new day: the last day's numbers, folded
    },
    # Spoken notes ("note this", sent by a voice assistant): saves your words exactly,
    # apart from anything the model wrote, with what was in front of you at that moment.
    # Free: no call to Claude.
    "note": {
        "look_max_age_s": 600,      # the last look's words are attached only if this recent
                                    # and of the same window (same title)
        "excerpt_chars": 700,       # how much of the screen text a note keeps
        "excel_cell": True,         # in Excel: workbook, sheet and selected cell (read only)
    },
    # The local Excel model check (modelcheck.py): free, no call to Claude, never changes
    # a cell. When Excel is in front and its cells change, a worker thread reads the
    # workbook and shows the most important findings as CHECK cards.
    "model_check": {
        "enabled": True,            # on by default; false turns it off
        "max_cards": 3,             # new findings shown per run; "Show all" lists the rest
        "min_severity": "medium",   # low | medium | high: the least a card needs
        "min_gap_s": 20.0,          # a workbook is checked at most this often
        "budget_s": 6.0,            # hard limit for a whole run (model build included)
        "max_mb": 150.0,            # a run may grow the app by at most this much memory
        "max_area": 30000,          # used-range cells in all sheets; above it nothing is read
        "max_cells": 15000,         # typed cells; above it the workbook is skipped
    },
    # Spaced recall (recall.py): a few saved notes come back at growing gaps: one folded
    # card a day with at most per_day reminder lines, related notes together. Free: no call. On by default
    # (yes to "up to three short reminders a day"); false turns it off.
    "recall": {
        "enabled": True,            # on by default; false turns it off
        "per_day": 3,               # reminders a day at most (a reminder = related notes)
        "per_group": 3,             # notes in one reminder at most
        "new_per_day": 1,           # notes that join the schedule a day at most
        "ladder_days": [1, 3, 7, 16, 35],   # the gaps; opened = next gap, skipped = back one
        "min_score": 2.0,           # the free "worth keeping" score a note needs
        "lookback_days": 30,        # only notes read this recently join
        "max_skips": 3,             # skipped this many times in a row: dropped
        "skip_back": 1,             # steps down the ladder after a skip
        "order": "late",            # due notes first: late (most overdue) | fresh | worth
        "pull_ahead_days": 2,       # a related note due this soon may join a reminder
        "group_overlap": 0.25,      # shared-word share that makes two notes "related"
        "dismiss_is_final": True,   # true ("the card I dismissed stays
                                    # gone"): a REMEMBER card's X drops its notes for good;
                                    # false: an X'd card is a skip, back in a day or more
    },
    "vault": {
        "topics": [
            "AI and agents",
            "Valuation and corporate finance",
            "Markets and investing",
            "Economy and policy",
            "Companies and strategy",
            "Startups and venture capital",
            "Consulting and case prep",
            "Marketing and consumer",
            "Technology and product",
            "Careers and recruiting",
            "Productivity and writing",
            "Science and health",
            "Politics and world",
            "Culture and other",
        ],
    },
}


class Section(dict):
    """A dict you can read with dots: cfg.watch.tick_s."""

    def __getattr__(self, name):
        try:
            value = self[name]
        except KeyError as e:
            raise AttributeError(name) from e
        return Section(value) if isinstance(value, dict) else value


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _fit(default, value, name: str, problems: list[str]):
    """The value from config.toml if it has the default's type, else the default.
    A plain string where a list belongs becomes a one-item list: `extra_sites =
    "bank.example"` would otherwise be read letter by letter, and block nothing."""
    if isinstance(default, list):
        if isinstance(value, list):
            return value
        if isinstance(value, str):
            log.warning("config: %s should be a list; read as [%r]", name, value)
            return [value] if value.strip() else []
    elif isinstance(default, bool):
        if isinstance(value, bool):
            return value
    elif _is_number(default):
        if _is_number(value):
            return value
    elif isinstance(default, str):
        if isinstance(value, str):
            return value
        if hasattr(value, "isoformat"):         # an unquoted TOML date: 2026-12-31
            return value.isoformat()
    else:
        return value
    log.warning("config: %s has the wrong type (ignored)", name)
    want = ("a list in [ ]" if isinstance(default, list) else "true or false"
            if isinstance(default, bool) else "a number" if _is_number(default)
            else "text in quotes")
    problems.append(f"{name} should be {want}, so the default ({default!r}) is used")
    return default


def _merge(base: dict, over: dict, where: str = "",
           problems: list[str] | None = None) -> dict:
    problems = [] if problems is None else problems
    for key, value in over.items():
        if key not in base:
            log.warning("config: unknown setting %s%s (ignored)", where, key)
            continue
        if isinstance(base[key], dict) and isinstance(value, dict):
            _merge(base[key], value, f"{where}{key}.", problems)
        elif isinstance(base[key], dict) != isinstance(value, dict):
            log.warning("config: %s%s has the wrong shape (ignored)", where, key)
            problems.append(f"{where}{key} has the wrong shape, so it is ignored")
        else:
            base[key] = _fit(base[key], value, f"{where}{key}", problems)
    return base


def _text(raw: bytes) -> str:
    """config.toml as text. Notepad and Windows PowerShell may save it with a byte order
    mark, or as UTF-16; both are read rather than refused."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig")


def load(path: Path | None = None) -> Section:
    cfg = copy.deepcopy(DEFAULTS)
    path = path or CONFIG_FILE
    if path.exists():
        problems: list[str] = []
        try:
            _merge(cfg, tomllib.loads(_text(path.read_bytes())), problems=problems)
        except UnicodeDecodeError as e:
            log.error("config: %s isn't UTF-8 text (%s); using the defaults", path, e)
            cfg = copy.deepcopy(DEFAULTS)
            cfg["_error"] = "config.toml isn't saved as UTF-8 text. Save it as UTF-8."
        except (tomllib.TOMLDecodeError, OSError) as e:
            # A typo in config.toml must not stop the app: run on defaults and say so.
            log.error("config: couldn't read %s (%s); using the defaults", path, e)
            cfg = copy.deepcopy(DEFAULTS)
            cfg["_error"] = f"config.toml has a mistake: {e}"
        if "_error" not in cfg:
            for key in ("daily_cap_inr", "boost_cap_inr"):
                # nan, inf or a negative number would switch the cap off without a word.
                value = cfg["spend"][key]
                if not (_is_number(value) and math.isfinite(value) and value >= 0):
                    default = DEFAULTS["spend"][key]
                    log.warning("config: spend.%s = %r is not a usable cap; using %r",
                                key, value, default)
                    problems.append(f"spend.{key} should be 0 or more (0 = no cap), "
                                    f"so the default ({default!r}) is used")
                    cfg["spend"][key] = default
            until = str(cfg["spend"]["boost_until"]).strip()
            if until and boost_last_day(until) is None:
                problems.append(f'spend.boost_until should be a date like "2026-12-31", '
                                f'not "{until}", so the boost cap is not used')
            _lab_shadow(cfg, path, problems)
            if problems:
                cfg["_warnings"] = problems
    return Section(cfg)


_OFF_WORDS = ("false", "off", "no", "0", "none", "")
_ON_WORDS = ("true", "on", "yes", "1")


def _lab_shadow(cfg: dict, path, problems: list) -> None:
    """`[lab] shadow = "false"` (a string) must read as off, not as a non-empty string that
    is true. Reads the raw value again so the merge's type fallback cannot hide it. A value
    that is neither a bool nor one of the known words is unreadable: the lab is switched
    OFF (no showing and no shadow logging) and a warning says so."""
    try:
        raw = tomllib.loads(_text(path.read_bytes())).get("lab", {}).get("shadow", None)
    except Exception:
        return
    if raw is None or isinstance(raw, bool):
        return
    word = str(raw).strip().lower()
    if word in _OFF_WORDS:
        cfg["lab"]["shadow"] = False
    elif word in _ON_WORDS:
        cfg["lab"]["shadow"] = True
    else:
        cfg["lab"]["shadow"] = False
        problems.append(f'lab.shadow = {raw!r} is not true or false, so the lab is off')


def boost_last_day(value) -> date | None:
    """The last day of the boost cap, or None when boost_until is empty or isn't a date
    written as YYYY-MM-DD. "31-12-2026" compared as text with today's "2026-12-02" was
    always later, so the boost never ended."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def daily_cap(cfg, today: str | None = None) -> float:
    """Today's spend cap in rupees: the boost cap through its last day, else the normal one."""
    import time
    today = today or time.strftime("%Y-%m-%d")
    until = boost_last_day(cfg.spend.boost_until)
    boost = float(cfg.spend.boost_cap_inr)
    if boost > 0 and until is not None and date.fromisoformat(today) <= until:
        return boost
    return float(cfg.spend.daily_cap_inr)


def api_key(env_name: str) -> str | None:
    """The key from this process's environment, else from the user's Windows settings.
    A program started before the key was saved doesn't see it in its environment, so the
    registry is read too. The value is never logged."""
    key = os.environ.get(env_name, "").strip()
    if key:
        return key
    try:
        import winreg
    except ImportError:          # not Windows: only the environment counts
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            value, _ = winreg.QueryValueEx(k, env_name)
            return str(value).strip() or None
    except FileNotFoundError:
        return None
    except OSError:
        log.exception("config: couldn't read %s from the Windows settings", env_name)
        return None
