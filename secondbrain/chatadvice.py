"""Advice on the message he is writing in WhatsApp (Brave or the app).

Design note: "It should rather recommend to me how to improve my prompt in Claude,
even on WhatsApp." Brave gives UI Automation no page content, so the draft cannot be read
the way Relay hands over a Claude draft. The only source the app already has is Windows'
OCR of the window, which the watcher reads before every look anyway (gate.py). This module
takes that text for free (no extra picture, no extra OCR) and, when it holds a draft of
`chat_min_words` or more, makes one text-only Haiku call (no picture) that returns the
same card as the Claude one: up to three short "what to improve" lines and a better
version of HIS draft under Copy. Nothing is typed or sent for him.

Safeguards, each tested:
  - `[better_prompt] whatsapp` is "off" by default. "check" only counts what the draft
    finder sees in the log (no paid call, no card). "on" makes cards ONLY when
    `whatsapp_verified = true` is also set (after the PC geometry check passed for the four
    cases in the report); without it "on" behaves exactly as "check"
  - the window must be WhatsApp (the address host web.whatsapp.com in a browser, or the
    WhatsApp app's own process), and the moment must be a settled screen (he stopped
    typing for `watch.settle_s`) or a newly shown window, and he must have used the
    keyboard or mouse within `chat_idle_s`
  - the OCR text already passed the secrets check in the watcher; the draft goes through
    `advice.draft_refusal` (keys, cards, one-time codes, passwords, PINs, Indian IDs) and the
    answer through the secrets check; the window passes the block list again, and a moment
    with no window is refused
  - only the lowest text of the chat pane (the message box) is used, never the chat above
    it; only that draft is sent, with no names or other messages
  - one card per draft (a draft stays the same draft while he types on, however OCR wobbles,
    until the box is seen empty or 15 minutes pass), `card_gap_s` and `max_per_hour`
    (advice.Limits, ONE object shared with the Claude path, counting paid calls), `chat_gap_s`
    between paid calls, none past the daily cap, none while paused
  - the log gets counts and reasons, never the draft

The draft finder (`advice.find_chat_draft`) is a guess from where lines sit; it can take
another person's last message for a draft when the box is empty and the chat is short. That
is why "on" waits for the PC check (`whatsapp_verified`). What is sent when it does call:
only the draft text, in one text-only request to Haiku. It cannot be guaranteed that the
text is only his draft: OCR can read other text as part of it."""
from __future__ import annotations

import logging
import threading
import time
from collections import Counter

from . import advice

log = logging.getLogger("secondbrain.chatadvice")

HEAD = "The user's unsent chat message:"


APP_EXES = ("whatsapp.exe", "whatsapp.root.exe")
WEB_HOST = "web.whatsapp.com"
ACTIVE_S = 900.0        # a draft stays "the same draft" this long without an empty box


def _host(url) -> str:
    try:
        from urllib.parse import urlsplit
        return (urlsplit(str(url or "")).hostname or "").lower()
    except ValueError:
        return ""


def is_whatsapp(moment) -> bool:
    """WhatsApp's own app (its process), or a browser tab whose ADDRESS is
    web.whatsapp.com. A title or an app name is not enough: an article, a search or a video
    about WhatsApp names it too."""
    if str(getattr(moment, "kind", "")) != "chat":
        return False
    win = getattr(moment, "window", None)
    exe = str(getattr(win, "exe", "") or "").lower()
    if exe in APP_EXES:
        return True
    from .context import BROWSERS
    return exe in BROWSERS and _host(getattr(moment, "url", None)) == WEB_HOST


class ChatAdvice(threading.Thread):
    def __init__(self, cfg, *, client, ledger, privacy, emit_card, paused=lambda: False,
                 clock=time.monotonic, limits=None):
        super().__init__(name="chatadvice", daemon=True)
        self.cfg = cfg
        self.s = cfg.better_prompt
        self.client = client
        self.ledger = ledger
        self.privacy = privacy
        self.emit_card = emit_card
        self.paused = paused
        self.clock = clock
        # One object for the Claude and the WhatsApp path (app.py passes it to both).
        self.limits = limits or advice.Limits(card_gap_s=float(self.s.card_gap_s),
                                              per_hour=int(self.s.max_per_hour))
        self._halt = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._job: str | None = None        # the newest draft waiting for its call
        self._dead = False
        self._last_call = float("-inf")
        self._active = ""                   # the draft that was sent (card, KEEP or failure)
        self._active_at = float("-inf")
        self.cards = 0
        self.reasons: Counter = Counter()
        self.last = ""
        self._logged = ""

    @property
    def mode(self) -> str:
        m = str(self.s.whatsapp).strip().lower()
        return m if m in ("check", "on") else "off"

    @property
    def verified(self) -> bool:
        v = self.s.whatsapp_verified
        return v is True or str(v).strip().lower() in ("true", "yes", "on", "1")

    @property
    def acting(self) -> bool:
        """Paid calls and cards happen only in "on" with `whatsapp_verified`. "on" alone is
        the same as "check"."""
        return self.mode == "on" and self.verified

    def stop(self) -> None:
        self._halt.set()
        self._wake.set()

    def run(self) -> None:
        log.info("chatadvice: started (%s%s)", self.mode,
                 ", not verified: counting only" if self.mode == "on" and not self.verified else "")
        while not self._halt.is_set():
            self._wake.wait(0.5)
            self._wake.clear()
            try:
                self.step()
            except Exception:
                log.exception("chatadvice: a call failed")
        log.info("chatadvice: stopped after %d cards", self.cards)

    # --- from the watcher's thread: cheap, no network ---

    def offer(self, moment) -> str:
        """One moment the watcher already read (its OCR is in `moment`). Returns why
        nothing, or "queued". Never raises, never waits."""
        try:
            self.last = self._offer(moment)
        except Exception:
            log.exception("chatadvice: a moment failed")
            self.last = "error"
        self._note(self.last)
        return self.last

    def _note(self, why: str) -> None:
        self.reasons[why] += 1
        if why != self._logged and why not in ("off", "not whatsapp"):
            self._logged = why
            log.info("chatadvice: %s", why)

    def _offer(self, moment) -> str:
        if self.mode == "off" or self._dead:
            return "off"
        if not is_whatsapp(moment):
            return "not whatsapp"
        if self.paused():
            return "paused"
        win = getattr(moment, "window", None)
        if win is None:
            return "blocked"            # nothing to run the block list on: refuse
        if not self.privacy.check(
                getattr(win, "exe", ""), getattr(win, "title", ""), getattr(moment, "url", None)
        ).allowed:
            return "blocked"
        if getattr(moment, "reason", "") not in ("settled", "new window"):
            return "still typing"
        idle = getattr(moment, "idle", None)
        if idle is None or float(idle) > float(self.s.chat_idle_s):
            return "not typing"
        found = advice.find_chat_draft(
            getattr(moment, "lines", []), getattr(moment, "size", (0, 0)),
            band=float(self.s.chat_band), left=float(self.s.chat_left))
        if found.why in ("empty box", "nothing in the message box"):
            self._active = ""           # he sent it or cleared it: the next draft is new
        if not self.acting:
            # Counts only. This line is the PC check: compare it with what was typed.
            log.info("chatadvice: check: %d lines, %d words in the message box (%s)",
                     found.lines, found.words, found.why)
            return "check"
        if not found.text:
            return "no draft"
        if found.words < int(self.s.chat_min_words):
            return "short"
        if found.words > int(self.s.chat_max_words):
            return "long"
        if advice.draft_refusal(found.text, self.privacy):
            return "sensitive"          # the reason word only; never the text
        now = self.clock()
        if (self._active and now - self._active_at < ACTIVE_S
                and advice.same_draft(found.text, self._active, float(self.s.min_change),
                                      fuzzy_start=True)):
            return "unchanged"
        if self.ledger.over_cap():
            return "cap"
        late = self.limits.blocked(now)
        if late:
            return late
        if now - self._last_call < float(self.s.chat_gap_s):
            return "rate"
        with self._lock:
            self._job = found.text
        self._active, self._active_at = found.text, now
        self._wake.set()
        return "queued"

    # --- on this thread: the paid call ---

    def step(self) -> str:
        with self._lock:
            text, self._job = self._job, None
        if text is None:
            return "idle"
        if self.ledger.over_cap() or self.paused():
            return "cap"
        self._last_call = self.clock()
        self.limits.record(self._last_call)     # a paid call counts, card or not
        r = advice.ask(self.client, self.ledger, self.privacy, model=self.cfg.models.cards,
                       system=advice.SYSTEM_MESSAGE,
                       content=f"{HEAD}\n<draft>\n{text[:advice.MAX_DRAFT]}\n</draft>",
                       purpose=advice.PURPOSE_CHAT)
        if r.state == "dead":
            self._dead = True
            self._note("key refused")
            return "failed"
        if r.state != "advice":
            out = "keep" if r.state == "keep" else "failed"
            self._note(out)
            return out
        inr = r.usd * float(self.ledger.usd_to_inr)
        self.cards += 1
        self.emit_card(advice.card(r.advice, inr, kind="better_msg",
                                   headline="Better message", app="WhatsApp",
                                   label="Copy better message"))
        log.info("chatadvice: showed a card (%d fixes, Rs %.3f)", len(r.advice.fixes), inr)
        self._note("card")
        return "card"
