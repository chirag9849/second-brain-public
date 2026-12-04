"""The "Better prompt" card (Relay v4, part 3).

While Second Brain runs, Claude is the window in front (claude.exe, or a browser with
"Claude" in its title) and Relay holds the draft he is typing, Haiku writes a clearer
version of that draft and a card shows it with a Copy action. Nothing is ever typed into
Claude: the only action is the existing copy-to-clipboard one (actions.py).

The pieces, all swappable in tests: `fetch` (Relay's GET /draft), `foreground` (the window
in front), `client` (the Anthropic client), `clock`, `paused`. The draft is kept in
memory only and is never written to the log.

Rules of the feature, each one tested in tests/test_betterprompt.py:
  - Relay is asked every `poll_s` seconds, only while Claude is in front; down = silence
  - a draft must be fresh (< max_age_s), not flagged sensitive by Relay or by our own
    secrets check, at least `min_chars` long, and over `min_change` different from the
    last draft that got a card
  - it must hold still for `wait_s` (seen unchanged on a later poll) before any call
  - at most one call every `min_gap_s`, none past the daily cap, none while paused
  - up to `max_notes` of his notes go along as context only when they match (a local search); the card shows what the call cost
Advice ("it should rather recommend to me how to improve my prompt"):
  - the card says in at most three short lines WHAT to improve and offers the rewritten
    prompt under Copy (advice.py holds the prompt, the parser and the card)
  - a draft under `min_words` words is left alone; a draft the free local check finds clear
    (`local_check`) is never sent; one card per draft however far it is typed on; at most
    one card every `card_gap_s` and `max_per_hour` an hour
  - the window in front goes through the block list first (a private window is never read)
  - why it stayed silent is logged when it changes ("betterprompt: quiet, relay down"),
    counts and words only, never the draft"""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.request
from collections import Counter

from . import advice, winapi
from .advice import difference  # noqa: F401  (kept here: tests and callers import it from here)
from .context import BROWSERS

log = logging.getLogger("secondbrain.betterprompt")

PURPOSE = advice.PURPOSE_PROMPT
MAX_DRAFT = advice.MAX_DRAFT
MAX_NOTE = advice.MAX_NOTE

SYSTEM = advice.SYSTEM_PROMPT
KEEP = advice.KEEP


def fetch_draft(url: str, timeout: float) -> dict | None:
    """Relay's current draft, or None when Relay is down, slow or answers nonsense."""
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:   # 127.0.0.1 only
            data = json.loads(resp.read(200_000).decode("utf-8", "replace"))
        return data if isinstance(data, dict) else None
    except urllib.error.HTTPError as e:
        e.close()
        return None
    except Exception:
        return None


def claude_in_front(win) -> bool:
    """Is the window in front Claude: the desktop app, or a browser tab titled Claude?"""
    if win is None or win.minimized:
        return False
    if win.exe == "claude.exe":
        return True
    return win.exe in BROWSERS and "claude" in (win.title or "").lower()


class BetterPrompt(threading.Thread):
    def __init__(self, cfg, *, client, vault, ledger, privacy, emit_card,
                 foreground=winapi.foreground, fetch=None, paused=lambda: False,
                 clock=time.monotonic, limits=None):
        super().__init__(name="betterprompt", daemon=True)
        self.cfg = cfg
        self.s = cfg.better_prompt
        self.client = client
        self.vault = vault
        self.ledger = ledger
        self.privacy = privacy
        self.emit_card = emit_card
        self.foreground = foreground
        self.fetch = fetch or (lambda: fetch_draft(str(self.s.url), float(self.s.timeout_s)))
        self.paused = paused
        self.clock = clock
        self._halt = threading.Event()
        self._dead = False                  # the key was refused: stop for this run
        self._last_poll = float("-inf")
        self._last_call = float("-inf")
        self._pending: str | None = None    # the draft waiting to hold still
        self._pending_since = 0.0
        self._last_carded = ""              # the last draft that got a card
        self._tried = ""                    # a draft whose call failed or said KEEP
        self.cards = 0
        self.last = ""                      # why the last tick did what it did (tests, log)
        # Shared with the WhatsApp path when app.py passes one; counts paid calls.
        self.limits = limits or advice.Limits(card_gap_s=float(self.s.card_gap_s),
                                              per_hour=int(self.s.max_per_hour))
        self.reasons: Counter = Counter()   # how often each reason came up (counts only)
        self._gaps = None                   # what the free check found, for the model
        self._logged = ""                   # the last silence reason written to the log

    def stop(self) -> None:
        self._halt.set()

    def run(self) -> None:
        log.info("betterprompt: started")
        while not self._halt.wait(0.5):
            try:
                self.tick(self.clock())
            except Exception:
                log.exception("betterprompt: a check failed")
        log.info("betterprompt: stopped after %d cards", self.cards)

    # --- one moment ---

    def tick(self, now: float) -> str:
        """Do whatever is due at `now`. Returns a short word for why nothing (or what)
        happened: off, paused, not claude, wait, relay down, no draft, stale, sensitive,
        short, unchanged, tried, holding, cap, rate, keep, failed, card."""
        self.last = self._tick(now)
        if self.last not in ("wait", "holding"):
            self.reasons[self.last] += 1
            if self.last != self._logged:
                self._logged = self.last
                log.info("betterprompt: %s", "card shown" if self.last == "card"
                         else f"quiet, {self.last}")
        return self.last

    def _tick(self, now: float) -> str:
        if not bool(self.s.enabled) or self._dead:
            return "off"
        if self.paused():
            self._forget()
            return "paused"
        front = self.foreground()
        if not claude_in_front(front):
            self._forget()
            return "not claude"
        if not self._window_ok(front):
            self._forget()
            return "blocked"
        if now - self._last_poll < float(self.s.poll_s):
            return "wait"
        self._last_poll = now
        text, why = self._candidate(self.fetch())
        if text is None:
            self._pending = None
            return why
        if text != self._pending:
            self._pending, self._pending_since = text, now
            return "holding"
        if now - self._pending_since < float(self.s.wait_s):
            return "holding"
        # The draft has held still. Now the free rules, then the costly ones.
        gaps = None
        if bool(self.s.local_check):
            gaps = advice.local_gaps(text)
            if gaps is not None and not gaps:
                self._tried = text          # clear by the free check: no paid call
                return "clear"
        if self.ledger.over_cap():
            return "cap"
        late = self.limits.blocked(now)
        if late:
            return "gap" if late == "gap" else "hourly"
        if now - self._last_call < float(self.s.min_gap_s):
            return "rate"
        self._gaps = gaps
        self._last_call = now
        self.limits.record(now)             # a paid call counts, card or not
        return self._make(text)

    def _forget(self) -> None:
        self._pending = None

    def _window_ok(self, win) -> bool:
        """The block list on the window in front (a private window, a sign-in page...)
        before Relay is asked for anything."""
        try:
            return bool(self.privacy.check(win.exe, win.title, None).allowed)
        except Exception:
            log.exception("betterprompt: the block list check failed; not reading")
            return False

    def _candidate(self, d) -> tuple[str | None, str]:
        """The draft worth a card, or (None, why not)."""
        if d is None:
            return None, "relay down"
        text = d.get("text")
        if not isinstance(text, str) or not text.strip():
            return None, "no draft"
        try:
            fresh = float(d.get("age_s", 1e9)) < float(self.s.max_age_s)
        except (TypeError, ValueError):
            fresh = False
        if not fresh:
            return None, "stale"
        if d.get("sensitive") or advice.draft_refusal(text, self.privacy):
            return None, "sensitive"
        text = text.strip()
        if len(text) < int(self.s.min_chars) or len(text.split()) < int(self.s.min_words):
            return None, "short"
        change = float(self.s.min_change)
        if self._last_carded and advice.same_draft(text, self._last_carded, change):
            return None, "unchanged"           # one card per draft
        if self._tried and advice.same_draft(text, self._tried, change):
            return None, "tried"
        return text, ""

    # --- the model call ---

    def _notes(self, text: str) -> list:
        n = int(self.s.max_notes)
        if self.vault is None or n <= 0:
            return []
        try:
            found = self.vault.search(text[:400], limit=n)
        except Exception:
            log.exception("betterprompt: the notes search failed; going without notes")
            return []
        return [p for p in found[:n] if self.privacy.check_text(p.text).allowed]

    def _make(self, text: str) -> str:
        notes = self._notes(text)
        lines = ["The user's draft prompt:", "<draft>", text[:MAX_DRAFT], "</draft>"]
        hint = advice.hint_line(getattr(self, "_gaps", None))
        if hint:
            lines += ["", hint]
        if notes:
            lines += ["", "Some of the user's notes (use one only if it clearly helps):"]
            for i, p in enumerate(notes, 1):
                lines.append(f"[{i}] \"{p.title}\": {p.text[:MAX_NOTE]}")
        r = advice.ask(self.client, self.ledger, self.privacy, model=self.cfg.models.cards,
                       system=SYSTEM, content="\n".join(lines), purpose=PURPOSE)
        if r.state == "dead":
            self._dead = True
            return "failed"
        if r.state != "advice":
            self._tried = text              # not paid for again until he changes it
            return "keep" if r.state == "keep" else "failed"
        inr = r.usd * float(self.ledger.usd_to_inr)
        self._last_carded = text
        self._pending = None
        self.cards += 1
        self.emit_card(self._card(r.advice, inr))
        log.info("betterprompt: showed a card (%d notes offered, %d fixes, Rs %.3f)",
                 len(notes), len(r.advice.fixes), inr)
        return "card"

    @staticmethod
    def _card(got, inr: float) -> dict:
        return advice.card(got, inr, kind="better", headline="Better prompt", app="Claude",
                           label="Copy better prompt")
