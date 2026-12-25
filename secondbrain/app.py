"""Putting the pieces together: the panel, the watcher, start and stop."""
from __future__ import annotations

import argparse
import json
import logging
import sys
import threading
import time

from . import config, winapi
from . import log as logsetup

log = logging.getLogger("secondbrain.app")
_VAULT_LOCK = threading.Lock()      # a search and a spoken note may both open the vault


def main(argv: list[str] | None = None) -> int:
    from . import __version__
    ap = argparse.ArgumentParser(prog="secondbrain", description="Second Brain")
    ap.add_argument("--version", action="version", version=f"Second Brain {__version__}")
    ap.add_argument("--stop", action="store_true", help="close the running Second Brain")
    ap.add_argument("--status", action="store_true", help="say whether it is running")
    ap.add_argument("--show-pointer", action="store_true",
                    help="have the running Second Brain show its on-screen pointer once, "
                         "with a made-up card")
    ap.add_argument("--demo", action="store_true",
                    help="show the panel with sample cards; no watching, nothing paid")
    ap.add_argument("--dry-run", action="store_true",
                    help="watch, but never send anything to Claude")
    ap.add_argument("--shot", metavar="PNG",
                    help="draw the panel with sample cards into a picture file and exit "
                         "(the screen is not captured)")
    ap.add_argument("--seconds", type=float, default=0,
                    help="close by itself after this many seconds (for tests)")
    ap.add_argument("--forget-dismissed", action="store_true",
                    help="forget every card he closed with X, so they may show again "
                         "(stop Second Brain first)")
    args = ap.parse_args(argv)

    if args.forget_dismissed:
        if sys.platform == "win32" and winapi.is_running():
            print("Stop Second Brain first: python -m secondbrain --stop")
            return 1
        from . import dismissed
        done = dismissed.forget_all(config.DATA)
        print("Forgot: " + ", ".join(done) if done else "Nothing was dismissed.")
        return 0

    if sys.platform != "win32" and not args.shot:
        print("Second Brain runs on Windows only. On this system you can run the tests, "
              "the MCP connector (python -m secondbrain.mcp_server) and --shot PNG.")
        return 2
    if args.show_pointer:
        if not winapi.is_running():
            print("Second Brain isn't running")
            return 1
        config.DATA.mkdir(parents=True, exist_ok=True)
        with open(config.DATA / "heard.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"),
                                "kind": "pointer_demo"}) + "\n")
        print("asked Second Brain to show its pointer")
        return 0
    if args.status:
        running = winapi.is_running()
        print("running" if running else "not running")
        return 0 if running else 1
    if args.stop:
        if winapi.request_stop():
            print("asked Second Brain to close")
            return 0
        print("Second Brain isn't running")
        return 1

    logsetup.setup(config.DATA, console=bool(args.shot or args.seconds))
    cfg = config.load()
    if args.shot:
        if sys.platform != "win32":
            import os
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        return _shot(cfg, args.shot)
    if not winapi.claim_single_instance():
        log.info("app: already running; this copy closes")
        return 0
    log.info("app: starting (demo=%s dry_run=%s)", args.demo, args.dry_run)
    try:
        return Controller(cfg, args).run()
    except Exception:
        log.exception("app: failed to start")
        return 2


def _shot(cfg, path: str) -> int:
    from pathlib import Path
    from PySide6.QtCore import Qt
    out = Path(path)
    if not out.suffix:
        out = out.with_suffix(".png")       # Qt picks the format from the file's ending
    if not out.parent.is_dir():
        print(f"--shot: the folder {out.parent} does not exist")
        return 2
    from PySide6.QtWidgets import QApplication
    from .panel import SAMPLE_CARDS, Bus, Panel
    app = QApplication.instance() or QApplication(sys.argv[:1])
    bus = Bus()
    panel = Panel(cfg, bus)
    panel.resize(int(cfg.panel.width), 1180)        # tall, so every sample card shows
    panel.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    panel.set_status("watching", "Watching Excel")
    panel.set_spend("Rs 3.40 of Rs 25 today")
    panel.hint.setText("Ctrl+Alt+B pauses")
    for card in SAMPLE_CARDS:
        panel.add_card(dict(card))
    panel.show()
    for _ in range(20):
        app.processEvents()
        time.sleep(0.02)
    ok = panel.grab().save(str(out))
    log.info("app: panel picture %s (%s)", out, "saved" if ok else "FAILED")
    if not ok:
        print(f"--shot: couldn't save {out} (use a .png file name)")
        return 2
    # The pointer's bubble, drawn the same way, next to the panel picture.
    from .spotlight import _Bubble
    bubble = _Bubble(panel.font())
    bubble.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    bubble.fill(SAMPLE_CARDS[1], lambda: None, lambda: None)
    bubble.show()
    for _ in range(10):
        app.processEvents()
        time.sleep(0.02)
    bubble.frame.grab().save(str(out.with_name(out.stem + "-pointer.png")))
    return 0


class Controller:
    def __init__(self, cfg, args):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        from .panel import Bus, Panel, tray_icon
        self.cfg = cfg
        self.args = args
        self.qt = QApplication.instance() or QApplication(sys.argv[:1])
        self.qt.setQuitOnLastWindowClosed(False)
        self.bus = Bus()
        self.panel = Panel(cfg, self.bus)
        # The size he dragged it to. Not for demos and pictures.
        if not (args.demo or args.shot):
            self.panel.load_size(config.DATA / "panel_size.json")
        self.panel.pause_toggled.connect(self.toggle_pause)
        self.panel.moved_by_hand.connect(self.on_moved_by_hand)
        self.panel.quit_requested.connect(self.quit)
        self.panel.feedback.connect(self.on_feedback)
        self.panel.implement.connect(self.on_implement)
        self.panel.undo.connect(self.on_undo)
        self.panel.show_me.connect(lambda card: self._show_me(card))
        self.panel.open_note.connect(self.on_open_note)
        self.panel.removed.connect(self.on_removed)
        self.panel.search_requested.connect(self.on_search)
        self.panel.ask_requested.connect(self.on_ask)
        # Day and week in review (review.py): the text-only journal it counts from. Demo
        # and picture runs write nothing (their sample cards aren't his day).
        from . import journal
        self.journal = None if (args.demo or args.shot) else journal.for_dir(
            config.DATA, keep_days=float(cfg.review.keep_days))
        self.panel.review_requested.connect(self.on_review)
        # The header's "Today: 4 saved . 2 fixes . 3 ideas . 1 done" (built 2026-11-20):
        # loaded from the journal on the boot thread, then counted as lines are written.
        from . import review
        self.today = journal.TodayCounts(int(review.setting(cfg, "day_starts_at")))
        self._today_timer = QTimer()
        self._today_timer.timeout.connect(self._emit_today)    # a new day starts at zero
        self._today_timer.start(5 * 60 * 1000)
        self.panel.kept.connect(lambda c, on: self._jot("kept", id=c.get("id", ""), on=on))
        self.panel.restored.connect(self.on_restored)
        self.bus.card.connect(self._on_card)
        from .spotlight import Spotlight
        self.spotlight = Spotlight(cfg, self.panel.font())
        self.spotlight.implement.connect(self.on_implement)
        self.spotlight.closed.connect(self._on_spotlight_closed)
        self._setup_presenter_and_tour()
        self.cards: list[dict] = []         # recent cards, newest last
        self._undo: dict[str, dict] = {}    # card id -> how to put a cell back
        self._done: set[str] = set()
        self._last_spot = float("-inf")
        self.tray = tray_icon(self.qt, self.panel)
        self.paused = False
        self.watcher = None
        self.model_check = None
        self.ledger = None
        self.privacy = None
        self.brain = None
        self.better = None
        self.chat_advice = None
        self.lab = None
        self.vault = None
        self.dry = True
        self.dry_looks = 0
        self._stop_event = winapi.create_stop_event()
        self._hop_votes = 0
        self._screens: list[dict] = []

        self._stop_timer = QTimer()
        self._stop_timer.timeout.connect(self._check_stop)
        self._stop_timer.start(300)
        self._hop_timer = QTimer()
        self._hop_timer.timeout.connect(self._check_screen)
        self._hop_timer.start(1500)
        # Presenter mode by itself while a share is found (presenter.py). Not in a demo.
        self._share_timer = QTimer()
        self._share_timer.timeout.connect(self.presenter.poll)
        if bool(cfg.presenter.auto_detect) and not args.shot:
            self._share_timer.start(int(float(cfg.presenter.poll_s) * 1000))
        if args.seconds:
            QTimer.singleShot(int(args.seconds * 1000), self.quit)

    # --- start ---

    def run(self) -> int:
        self._screens = winapi.monitors(self.cfg.screens.by_refresh)
        log.info("app: screens %s", [(m["number"], m["device"], m["hz"], m["rect"])
                                     for m in self._screens])
        home = self._screen(self._home_number())
        if home is None:
            home = self._screens[0]
            self._problem(f"Screen {self._home_number()} isn't connected, so the panel "
                          f"is on screen {home['number']}.")
        if not self.panel.place(home):
            self._problem(f"I couldn't find screen {home['number']} to put the panel on, "
                          "so it is on the main screen.")
        self.panel.show()
        self.tray.show()
        for p in self.panel.problems:
            self._problem(p[0].upper() + p[1:] + ".")
        if self.cfg.get("_error"):
            self._problem(str(self.cfg["_error"]) + " Running on the built-in settings.")
        for warning in self.cfg.get("_warnings") or []:
            self._problem(f"config.toml: {warning}.")

        if self.args.demo:
            from .panel import SAMPLE_CARDS
            self.bus.status.emit("watching", "Demo: nothing is being watched")
            self.bus.spend.emit("Rs 0.00 of Rs %g today" % config.daily_cap(self.cfg))
            for card in SAMPLE_CARDS:
                self.bus.card.emit(dict(card, ts=time.time()))
        else:
            # Loading the Claude library and opening the vault takes several seconds on
            # this drive (15 s on the first live start, with the panel frozen). It runs
            # on its own thread so the panel is drawn and usable at once.
            import threading
            self.bus.status.emit("idle", "Starting up")
            self._start_listening()
            self._boot = threading.Thread(target=self._start_watching, name="boot", daemon=True)
            self._boot.start()
            self._jot("app", event="start")
            # The first start of a new day: the last day's numbers, once, folded.
            from . import review
            threading.Thread(target=review.offer_last_day, args=(self,), name="review",
                             daemon=True).start()
            # Spaced recall (recall.py): today's few notes worth a second look, at start
            # and again when a new day begins while it runs. On by default (
            # 2026-12-03); [recall] enabled = false turns it off, and then nothing runs.
            # It waits while paused or presenting and uses the block list.
            if (self.cfg.get("recall") or {}).get("enabled"):
                from . import recall
                self._recall_stop = threading.Event()
                threading.Thread(target=recall.run, args=(self,),
                                 kwargs={"stop": self._recall_stop}, name="recall",
                                 daemon=True).start()
        self.bus.hint.emit(self._hint())
        code = self.qt.exec()
        self._shutdown()
        return code

    def _start_watching(self) -> None:
        """Runs on the boot thread: only signals may touch the panel from here."""
        self._load_today()
        try:
            self._load_and_watch()
        except Exception:
            log.exception("app: starting the watcher failed")
            self.bus.status.emit("error", "Not watching: starting up failed")
            self._problem("Starting up failed, so I am not watching anything. "
                          "Details are in data\\secondbrain.log.")

    def _load_and_watch(self) -> None:
        try:
            from .privacy import Privacy
            p = self.cfg.privacy
            self.privacy = Privacy(extra_apps=p.extra_apps, extra_sites=p.extra_sites,
                                   extra_titles=p.extra_titles, allow_apps=p.allow_apps,
                                   allow_sites=p.allow_sites)
        except Exception:
            # No block list, no watching: a safety layer is never skipped.
            log.exception("app: the block list didn't load")
            self.bus.status.emit("error", "Not watching: the block list didn't load")
            self._problem("The block list (banking, password managers, private windows, "
                          "sign-in pages) didn't load, so I am not watching anything. "
                          "Details are in data\\secondbrain.log.")
            return
        try:
            from .spend import Ledger
            self.ledger = Ledger(config.DATA / "spend.jsonl",
                                 usd_to_inr=float(self.cfg.spend.usd_to_inr),
                                 daily_cap_inr=config.daily_cap(self.cfg),
                                 cap_for_day=lambda day: config.daily_cap(self.cfg, day))
            self.bus.spend.emit(self.ledger.summary())
        except Exception:
            log.exception("app: the spend ledger didn't load")
            self._problem("The spend ledger didn't load, so nothing paid will run.")

        has_key = bool(config.api_key(self.cfg.api.key_env))
        self.dry = bool(self.args.dry_run or not has_key or self.ledger is None)
        text = ("Second Brain is on. I look at the window in front on your other screens "
                f"and put what I notice here. {self.cfg.hotkey.pause.title()} pauses me.")
        if self.dry:
            why = ("this is a dry run" if self.args.dry_run else
                   f"no API key is saved yet under {self.cfg.api.key_env}" if not has_key
                   else "the spend ledger didn't load")
            text += (f" Right now {why}, so I only count the moments I would look. "
                     "Nothing leaves this PC.")
        self.bus.card.emit({"kind": "note", "headline": "Second Brain is on", "points": [text],
                            "text": text, "ts": time.time()})

        if not self.dry:
            self.dry = not self._start_brain()

        from .watcher import Watcher
        self.watcher = Watcher(self.cfg, privacy=self.privacy, on_look=self.on_look,
                               on_status=self.bus.status.emit,
                               over_cap=(self.ledger.over_cap if self.ledger else lambda: False))
        self.watcher.own_rects = self.panel.own_rects     # never photograph our own panel
        # The local Excel model check: free, read-only, on unless [model_check] enabled =
        # false. Its cards use the watcher's block list and wait while Second Brain is paused.
        from . import modelcheck
        self.model_check = modelcheck.attach(self.cfg, self.watcher, self._check_card)
        if self.brain is not None:                        # no paid look scrolling a saved page
            self.watcher.page_saved = self.brain.is_saved_page
        self._start_text_helpers()
        self.watcher.start()
        self._start_better_prompt()

    def _start_better_prompt(self) -> None:
        """Relay v4 part 3: the "Better prompt" card for the draft he types in Claude.
        Needs the brain (its client, vault and ledger); off with `better_prompt.enabled`,
        and quiet while Second Brain is paused."""
        if self.brain is None or not bool(self.cfg.better_prompt.enabled):
            return
        try:
            from .betterprompt import BetterPrompt
            self.better = BetterPrompt(
                self.cfg, client=self.brain.client, vault=self.vault, ledger=self.ledger,
                privacy=self.privacy, emit_card=self._emit_better,
                paused=lambda: self.paused, limits=self._advice_limits())
            self.better.start()
        except Exception:
            log.exception("app: the better-prompt card didn't start")

    def _advice_limits(self):
        """One limit for the Claude and the WhatsApp advice: paid calls, not cards."""
        if getattr(self, "_limits", None) is None:
            from .advice import Limits
            s = self.cfg.better_prompt
            self._limits = Limits(card_gap_s=float(s.card_gap_s), per_hour=int(s.max_per_hour))
        return self._limits

    def _start_text_helpers(self) -> None:
        """Helpers that read the text the watcher's OCR already made (no picture, no
        second OCR): WhatsApp message advice (`[better_prompt] whatsapp`, off by default)
        and the two shadow ideas (`[lab] shadow`, a week, nothing shown). Each is optional
        and a failure to start never stops watching."""
        if self.brain is None or self.watcher is None:
            return
        helpers = []
        try:
            from .chatadvice import ChatAdvice
            ca = ChatAdvice(self.cfg, client=self.brain.client, ledger=self.ledger,
                            privacy=self.privacy, emit_card=self._emit_better,
                            paused=lambda: self.paused, limits=self._advice_limits())
            if ca.mode != "off" and bool(self.cfg.better_prompt.enabled):
                ca.start()
                self.chat_advice = ca
                helpers.append(ca)
        except Exception:
            log.exception("app: the WhatsApp message advice didn't start")
        try:
            if bool(self.cfg.lab.shadow):
                from .lab import Lab
                lab = Lab(self.cfg, meaning=self.brain.meaning, vault=self.vault,
                          privacy=self.privacy, data_dir=config.DATA,
                          paused=lambda: self.paused)
                if lab.active():
                    lab.start()
                    self.lab = lab
                    helpers.append(lab)
        except Exception:
            log.exception("app: the shadow lab didn't start")
        if helpers:
            def fan_out(moment, helpers=tuple(helpers)):
                for h in helpers:
                    h.offer(moment)
            self.watcher.on_text = fan_out

    def _emit_better(self, card: dict) -> None:
        self.bus.card.emit(card)
        self.bus.spend.emit(self.ledger.summary())

    def _start_brain(self) -> bool:
        try:
            import anthropic
            from . import reader, refused
            from .brain import Brain
            refused.install("Second Brain")     # a ping with the reason when Claude refuses a call
            self._ensure_vault()            # a search may have opened it already
            client = anthropic.Anthropic(api_key=config.api_key(self.cfg.api.key_env),
                                         timeout=40.0, max_retries=1)
            # Cost plan lever 7: the local meaning search. Its model loads on a thread of
            # its own; until then (or if it fails) cards use the keyword search alone.
            meaning = None
            if self.cfg.meaning.enabled:
                try:
                    from .meaning import Meaning
                    meaning = Meaning(self.vault, models_dir=config.ROOT / "models",
                                      model_name=str(self.cfg.meaning.model),
                                      threads=int(self.cfg.meaning.threads))
                    meaning.start()
                except Exception:
                    log.exception("app: the meaning search didn't start; keyword search only")
                    meaning = None
            self.brain = Brain(
                self.cfg, client=client, vault=self.vault, ledger=self.ledger,
                privacy=self.privacy, reader=reader, emit_card=self.bus.card.emit,
                emit_status=self.bus.status.emit, emit_spend=self.bus.spend.emit,
                restore_status=self._restore_status, ask_done=self.bus.ask_done.emit,
                front_hwnd=self._front_hwnd,
                screen_number=self._screen_number, data_dir=config.DATA, meaning=meaning)
            self.brain.start()
            return True
        except Exception:
            log.exception("app: the brain didn't start")
            self._problem("The part that talks to Claude didn't start, so I only count "
                          "the moments I would look. Details are in data\\secondbrain.log.")
            return False

    def _restore_status(self) -> None:
        if self.watcher is not None and self.watcher._status[0]:
            self.bus.status.emit(*self.watcher._status)

    @staticmethod
    def _front_hwnd() -> int:
        """The window in front, or 0 when there is none or it is one of ours: opening the
        Ask box over a model is not leaving it, so a card about it still shows."""
        win = winapi.foreground()
        return win.hwnd if win and win.pid != winapi.own_pid() else 0

    # --- what he says to Jarvis ---

    def _start_listening(self) -> None:
        """Jarvis appends one JSON line per thing it heard to data/heard.jsonl. Lines
        written before this start are not replayed."""
        from PySide6.QtCore import QTimer
        self._heard_file = config.DATA / "heard.jsonl"
        try:
            self._heard_pos = self._heard_file.stat().st_size
        except OSError:
            self._heard_pos = 0
        self._heard_timer = QTimer()
        self._heard_timer.timeout.connect(self._check_heard)
        self._heard_timer.start(1000)

    def _check_heard(self) -> None:
        try:
            size = self._heard_file.stat().st_size
        except OSError:
            return
        if size < self._heard_pos:          # the file was replaced
            self._heard_pos = 0
        if size == self._heard_pos:
            return
        try:
            with open(self._heard_file, "rb") as f:
                f.seek(self._heard_pos)
                chunk = f.read()
        except OSError:
            log.exception("app: couldn't read %s", self._heard_file)
            return
        # Only whole lines: a line still being written is read on the next tick.
        end = chunk.rfind(b"\n")
        if end < 0:
            return
        self._heard_pos += end + 1
        for raw in chunk[:end].split(b"\n"):
            line = raw.decode("utf-8", errors="replace").lstrip("\ufeff").strip()
            if not line:
                continue
            try:
                item = json.loads(line)
                kind = str(item.get("kind", "heard"))
                text = str(item.get("text", "")).strip()
                which = int(item.get("which", 0) or 0)
            except (ValueError, AttributeError, TypeError, OverflowError):
                log.warning("app: a line in heard.jsonl couldn't be read; skipped")
                continue
            log.info("app: from Jarvis: %s", kind)
            from . import voice
            if kind == "do":                # "implement that": his spoken go-ahead
                self._do_by_voice(which)
            elif voice.handle(self, kind, text):
                pass                        # a panel button by voice (works while paused)
            elif kind == "heard" and voice.screen_request(text):
                # "Move my second brain to my third monitor".
                self.set_home_screen(voice.screen_request(text))
            elif kind == "pointer_demo":    # `python -m secondbrain --show-pointer`
                self._demo_pointer()
            elif not text or self.paused:
                continue
            elif self.brain is None:
                continue                    # never shown
            elif kind == "ask":
                self.brain.ask(text)
            else:
                self.brain.heard(text)

    # --- cards, the pointer on his screen, and Implement ---

    def _screen_number(self, monitor: int) -> int:
        return next((m["number"] for m in self._screens if m["handle"] == monitor), 0)

    def _check_card(self, card: dict) -> None:
        """A model check card, from its worker thread. Nothing while paused."""
        if not self.paused:
            self.bus.card.emit(card)

    def _on_card(self, card: dict) -> None:
        if not card.get("id"):
            return
        self.cards.append(card)
        del self.cards[:-40]
        if self.journal is not None:
            from . import journal
            self._jot("card", **journal.card_line(card))
            saved = journal.saved_line(card)
            if saved:
                self._jot("saved", **saved)
        self._point_at(card, by_hand=False)

    def _show_me(self, card: dict) -> None:
        self._jot_check(card, "show me")
        self._point_at(card, by_hand=True)

    def _jot_check(self, card: dict, verdict: str) -> None:
        """What he did with a model check card (ids only; the card line has the numbers)."""
        if card.get("model_check"):
            self._jot("action", id=card.get("id", ""), kind=card.get("kind"), verdict=verdict)

    def _point_at(self, card: dict, *, by_hand: bool) -> None:
        """Show the ring, arrow and bubble on the screen he is working on. By itself only
        for an important fix, and not often ("not very irritating, continuously
        appearing"); always when he presses "Show me"."""
        mode = str(self.cfg.spotlight.mode)
        target = card.get("target")
        if mode == "off" or not target or self.args.shot:
            return
        if self.tour.running:
            # The model tour holds the pointer: nothing comes up by itself over it, and
            # his own "Show me" ends the tour first.
            if not by_hand:
                return
            self.tour.stop()
        if not by_hand:
            if mode != "important" or card.get("priority") != "high":
                return
            if time.monotonic() - self._last_spot < float(self.cfg.spotlight.min_gap_s):
                return
            if self._front_hwnd() != card.get("hwnd"):
                return
        cx, cy = (target[0] + target[2]) // 2, (target[1] + target[3]) // 2
        mon = next((m for m in self._screens
                    if m["rect"][0] <= cx < m["rect"][2] and m["rect"][1] <= cy < m["rect"][3]),
                   None)
        if mon is None or not self.spotlight.show_for(card, mon):
            return
        if not by_hand:
            self._last_spot = time.monotonic()
        if self.watcher is not None and bool(self.cfg.spotlight.in_screen_shares):
            # It is visible to screenshots, so don't look while it is up.
            self.watcher.hold_until = time.monotonic() + float(self.cfg.spotlight.seconds) + 1.0

    def _demo_pointer(self) -> None:
        """Show the pointer on the screen he is working on, with a made-up card, so he
        can see what it looks like. Its button only copies a test line."""
        win = winapi.foreground()
        self._screens = winapi.monitors(self.cfg.screens.by_refresh)
        mon = next((m for m in self._screens if win and m["handle"] == win.monitor), None)
        if mon is None or mon["handle"] == self.panel.where:
            mon = next((m for m in self._screens if m["handle"] != self.panel.where),
                       self._screens[0])
        l, t, r, b = mon["work"]
        cx, cy = l + (r - l) * 2 // 5, t + (b - t) // 2
        card = {"id": "demo-%d" % int(time.time()), "kind": "fix", "type": "fix",
                "priority": "high", "ts": time.time(), "app": "", "hwnd": 0,
                "where": f"Screen {mon['number']} · a demonstration",
                "headline": "This is the pointer",
                "text": "This is the pointer",
                "points": ["The ring marks the **exact spot** a card is about",
                           "__Implement__ makes the change shown in the bubble",
                           "It fades by itself after **%d seconds**"
                           % int(self.cfg.spotlight.seconds)],
                "target": (cx - 130, cy - 20, cx + 130, cy + 20),
                "action": {"kind": "copy", "label": "Copy a test line",
                           "text": "Second Brain pointer test"}}
        self.bus.card.emit(card)
        self._point_at(card, by_hand=True)

    def _on_spotlight_closed(self) -> None:
        if self.watcher is not None:
            self.watcher.hold_until = time.monotonic() + 0.6     # let it leave the screen

    # --- presenter mode and the model tour ---

    def _setup_presenter_and_tour(self) -> None:
        from .presenter import Presenter
        from .tour import TourRunner
        self.presenter = Presenter(self.cfg, self._set_presenter)
        self.panel.presenter_requested.connect(
            lambda on: self.presenter.set("on" if on else "off"))
        self.tour = TourRunner(self.cfg, show=self._tour_show, hide=self._tour_hide,
                               note=self._tour_note, hold=self._hold_looks,
                               foreground=winapi.foreground, writer=self._tour_lines)
        self.spotlight.tour_next.connect(self.tour.next)
        self.spotlight.tour_stop.connect(self.tour.stop)

    def on_presenter(self, text: str = "") -> None:
        """'Hey Jarvis, presenter mode [on|off]' (voice.py). "" switches it."""
        self.presenter.set(text)

    def on_tour(self, text: str = "") -> None:
        """'Hey Jarvis, walk them through the model' (voice.py)."""
        self.tour.request(text)

    def _set_presenter(self, on: bool, why: str) -> None:
        """Runs on the Qt thread (voice, the tray, or the share check's timer)."""
        self.panel.set_presenter(on)
        self.spotlight.presenter = on
        log.info("app: presenter mode %s (%s)", "on" if on else "off", why)

    def _hold_looks(self, seconds: float) -> None:
        if self.watcher is not None and bool(self.cfg.spotlight.in_screen_shares):
            self.watcher.hold_until = time.monotonic() + float(seconds)

    def _tour_show(self, card: dict) -> bool:
        t = card["target"]
        cx, cy = (t[0] + t[2]) // 2, (t[1] + t[3]) // 2
        mon = next((m for m in self._screens
                    if m["rect"][0] <= cx < m["rect"][2] and m["rect"][1] <= cy < m["rect"][3]),
                   None)
        return mon is not None and self.spotlight.show_for(
            card, mon, seconds=float(self.cfg.tour.step_s) + 6.0)

    def _tour_hide(self) -> None:
        if self.spotlight.card is not None and self.spotlight.card.get("tour"):
            self.spotlight.hide()

    def _tour_note(self, headline: str, points: list, where: str = "") -> None:
        self.bus.card.emit({"id": "tour-%d" % int(time.time() * 1000), "kind": "tour",
                            "ts": time.time(), "headline": headline, "text": headline,
                            "points": list(points or []), "where": where or "Model tour"})

    def _tour_lines(self, plan) -> str:
        """On the tour's worker thread: one Haiku call for the lines, or local wording."""
        from .tour import write_lines
        brain = self.brain
        how = write_lines(plan, client=getattr(brain, "client", None) if not self.dry else None,
                          ledger=self.ledger, model=str(self.cfg.models.write),
                          privacy=self.privacy, use_model=bool(self.cfg.tour.use_model))
        if how == "model" and self.ledger is not None:
            self.bus.spend.emit(self.ledger.summary())
        return how

    def on_implement(self, card: dict) -> None:
        """He clicked Implement (or said so). The one place where Second Brain changes
        something outside its own window, and only what the card showed."""
        from . import actions
        action, cid = card.get("action"), card.get("id", "")
        if not action:
            return
        log.info("app: implement %s for a %s card", action["kind"], card.get("kind"))
        if action["kind"] == "copy":
            res = actions.apply(action, set_clipboard=self.qt.clipboard().setText)
            self.bus.card_result.emit(cid, res.ok, res.message, False)
            self._note_action(card, "copied", res.ok)
            return

        def work():
            res = actions.apply(action)
            if res.ok and res.undo:
                self._undo[cid] = res.undo
                self._done.add(cid)
            self.bus.card_result.emit(cid, res.ok, res.message, bool(res.ok and res.undo))
            self._note_action(card, "implemented", res.ok)

        import threading
        threading.Thread(target=work, name="action", daemon=True).start()

    def on_undo(self, card: dict) -> None:
        from . import actions
        cid = card.get("id", "")
        info = self._undo.get(cid)
        if not info:
            return

        def work():
            res = actions.undo(info)
            if res.ok:
                self._undo.pop(cid, None)
                self._done.discard(cid)
            self.bus.card_result.emit(cid, res.ok, res.message, not res.ok)
            self._note_action(card, "undone", res.ok)

        import threading
        threading.Thread(target=work, name="action", daemon=True).start()

    def on_open_note(self, card: dict) -> None:
        self._jot_check(card, "list opened")
        if self.lab is not None and card.get("note_path"):
            self.lab.note_opened(card["note_path"])
        if not card.get("note_path") and card.get("note_text"):
            ok, message = self.panel.show_note_text(card["note_text"])
        else:
            ok, message = self.panel.show_note(card.get("note_path", ""))
        if not ok:
            self.bus.card_result.emit(card.get("id", ""), False, message, False)
        elif (self.cfg.get("recall") or {}).get("enabled"):
            # Opening a note is a review for spaced recall (on by default). It reads
            # the vault, so it runs off the Qt thread.
            from . import recall
            import threading

            def count(path=card.get("note_path", "")):
                try:
                    recall.note_opened(self, path)
                except Exception:
                    log.exception("recall: couldn't count an opened note")
            threading.Thread(target=count, name="recall-open", daemon=True).start()

    def _do_by_voice(self, which: int) -> None:
        # Cards he removed with the X or Clear are not carried out by voice.
        ready = [c for c in reversed(self.cards)
                 if c.get("action") and c.get("id") not in self._done
                 and self.panel.has_card(c.get("id", ""))]
        index = max(which, 1) - 1
        if index >= len(ready):
            self.bus.card.emit({"kind": "note", "ts": time.time(), "points": [],
                                "headline": "There is no suggestion with an Implement "
                                            "button to carry out right now."})
            return
        self.on_implement(ready[index])

    def _note_action(self, card: dict, what: str, ok: bool) -> None:
        self.on_feedback(card, f"{what}{'' if ok else ' (failed)'}", tell_brain=False)

    # --- events ---

    def on_look(self, obs) -> None:
        """Called on the watcher thread. Only signals may touch the panel from here."""
        if self.dry:
            self.dry_looks += 1
            self.bus.hint.emit(f"Dry run: would have looked {self.dry_looks} times. "
                               f"Last: {obs.app}, {obs.reason}, about {obs.tokens:,} tokens. "
                               + self._hint())
            log.info("look (dry): %s %s %dx%d %d tokens url=%s", obs.app, obs.reason,
                     obs.image.size[0], obs.image.size[1], obs.tokens,
                     "yes" if obs.url else "no")
            return
        log.info("look: %s %s %d tokens, address %s", obs.app, obs.reason, obs.tokens,
                 "read" if obs.url else "none")
        if self.lab is not None:
            self.lab.looked(obs)
        self.brain.submit(obs)

    def toggle_pause(self) -> None:
        self.paused = not self.paused
        self.panel.set_paused(self.paused)
        if self.brain is not None:
            self.brain.hold(self.paused)
        if self.watcher is not None:
            self.watcher.set_paused(self.paused)
        elif not self.paused:
            self.bus.status.emit("idle", "Demo: nothing is being watched")
        log.info("app: %s", "paused" if self.paused else "resumed")
        self._jot("app", event="pause" if self.paused else "resume")

    def on_feedback(self, card: dict, verdict: str, tell_brain: bool = True) -> None:
        """One line per button he pressed: the record the tuning is done from."""
        line = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "verdict": verdict,
                "kind": card.get("kind"), "app": card.get("app"), "text": card.get("text"),
                "priority": card.get("priority"), "had_arrow": bool(card.get("target")),
                "action": (card.get("action") or {}).get("kind"),
                "source": card.get("source_title")}
        try:
            config.DATA.mkdir(parents=True, exist_ok=True)
            with open(config.DATA / "feedback.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
        except OSError:
            log.exception("app: couldn't save the feedback")
        if verdict not in ("removed", "cleared"):       # those are journalled by on_removed
            self._jot("action", id=card.get("id", ""), kind=card.get("kind"), verdict=verdict)
        if card.get("model_check"):
            # A free card: its buttons never quiet the paid looks. "Never for this app"
            # switches the check off until Second Brain restarts (config.toml keeps it).
            if verdict == "never here" and self.model_check is not None:
                self.model_check.muted = True
                log.info("app: model check muted until restart (user's choice)")
        elif tell_brain and self.brain is not None:
            self.brain.feedback(card, verdict)

    def on_search(self, query: str) -> None:
        """He typed a search. Local only: the vault's index, no paid call, nothing sent.
        Runs off the Qt thread (the vault may be busy filing an article)."""
        from .search import hits_card

        def work():
            try:
                if self.vault is None:
                    # The vault is opened with the brain, which never starts in a dry run,
                    # a demo or without an API key. Search is free and local, so it opens
                    # the vault itself (after the boot thread, like a spoken note).
                    boot = getattr(self, "_boot", None)
                    if boot is not None and boot.is_alive():
                        boot.join(timeout=20.0)
                    self._ensure_vault()
                found = self.vault.search(query, limit=5)
            except Exception:                       # never let a search take the app down
                log.exception("app: search failed")
                found = []
            self.bus.card.emit(hits_card(query, found))
            log.info("app: searched the notes, %d match(es)", len(found))   # never the words

        import threading
        threading.Thread(target=work, name="search", daemon=True).start()

    def _ensure_vault(self) -> None:
        """Open the vault if nothing has yet (worker threads only: it reads every note)."""
        with _VAULT_LOCK:
            if self.vault is None:
                from .store import Vault
                self.vault = Vault(config.VAULT, list(self.cfg.vault.topics))

    def on_ask(self, question: str) -> None:
        """He typed in the Ask box ("AI search ... runs on at least
        Sonnet model"). Answered by the brain's thread with the screen, what he read lately
        and his notes. The question's words are never logged."""
        question = (question or "").strip()
        if not question:
            return
        if self.brain is None:
            self.bus.card.emit({"kind": "note", "ts": time.time(), "points": [],
                                "headline": "Asking needs the part that talks to Claude, "
                                            "and it isn't running (demo or dry run)."})
            self.bus.ask_done.emit()
            return
        log.info("app: a typed question for Claude (%d characters)", len(question))
        self.brain.ask(question, typed=True)

    def on_note(self, text: str = "") -> None:
        """'Hey Jarvis, note this'. What was in front of him is taken
        now, on the Qt thread (cheap); Excel's cell, the checks and the save run on a
        worker thread, which reaches the panel only through Bus signals. No paid call."""
        from . import noting
        try:
            moment = noting.gather(winapi.foreground(), watcher=self.watcher, brain=self.brain,
                                   own_pid=winapi.own_pid(),
                                   max_age_s=float(self.cfg.note.look_max_age_s))
        except Exception:
            log.exception("app: reading the moment for a note failed")
            moment = noting.Moment(when=time.strftime("%Y-%m-%d %H:%M:%S"))

        def work():
            try:
                boot = getattr(self, "_boot", None)
                if boot is not None and boot.is_alive():
                    boot.join(timeout=20.0)
                if self.privacy is None:
                    self._problem("Your note wasn't saved: the block list isn't loaded.")
                    return
                self._ensure_vault()
                if moment.exe == "excel.exe" and bool(self.cfg.note.excel_cell):
                    moment.excel = noting.excel_selection()
                card = noting.note(text, moment, vault=self.vault, privacy=self.privacy,
                                   excerpt_chars=int(self.cfg.note.excerpt_chars))
                if card.get("note_id") and self.brain is not None:
                    # Don't offer the note straight back as "from your notes" this session.
                    from .store import _note_chunks
                    note = self.vault.get(card["note_id"])
                    shown = getattr(self.brain, "_shown_passages", None)
                    if note is not None and isinstance(shown, set):
                        import hashlib
                        for body in _note_chunks(note):
                            shown.add(note.id + ":" + hashlib.sha1(
                                body.encode("utf-8")).hexdigest()[:10])
                self.bus.card.emit(card)
                log.info("app: note %s (words=%s, app=%s, address=%s)", card.get("kind"),
                         "yes" if text.strip() else "no", moment.app or "none",
                         "yes" if moment.address else "no")      # never the words
            except Exception:
                log.exception("app: saving a note failed")
                self._problem("Your note wasn't saved. Details are in data\\secondbrain.log.")

        import threading
        threading.Thread(target=work, name="note", daemon=True).start()

    def on_removed(self, cards: list, how: str) -> None:
        """He pressed a card's X ("removed") or Clear ("cleared"). Logged for tuning, as a
        weaker signal than "Not now": it doesn't quiet the app. A pointer on screen for
        one of those cards goes too."""
        ids = {c.get("id") for c in cards}
        if self.spotlight.card is not None and self.spotlight.card.get("id") in ids:
            self.spotlight.hide()
        for card in cards:
            if card.get("feedback"):        # only the suggestions; not saved or said
                self.on_feedback(card, how, tell_brain=False)
        self._jot("removed", ids=[c.get("id", "") for c in cards], how=how)
        log.info("app: %d card(s) %s", len(cards), how)
        if how == "removed":
            # Design note: "I told you after a restart, the card I dismissed stays
            # gone." Only the X counts; Clear is not a dismissal (dismissed.py).
            for card in cards:
                self._dismiss(card, True)
        recalls = [c for c in cards if c.get("kind") == "recall"]
        if recalls and (self.cfg.get("recall") or {}).get("enabled"):
            # [recall] dismiss_is_final (default true): the X drops the notes for good.
            from . import recall
            import threading
            threading.Thread(target=lambda: [recall.card_removed(self, c, how) for c in recalls],
                             name="recall-x", daemon=True).start()

    def on_restored(self, cards: list) -> None:
        """Bring back: the cards come back, and an X just taken back is not a dismissal."""
        self._jot("restored", ids=[c.get("id", "") for c in cards])
        for card in cards:
            self._dismiss(card, False)
        recalls = [c for c in cards if c.get("kind") == "recall"]
        if recalls and (self.cfg.get("recall") or {}).get("enabled"):
            from . import recall
            import threading
            threading.Thread(target=lambda: [recall.card_restored(self, c) for c in recalls],
                             name="recall-back", daemon=True).start()

    def _dismiss(self, card: dict, on: bool) -> None:
        """Remember (or, after Bring back, forget) one dismissed card. Never raises."""
        try:
            if card.get("model_check"):
                if self.model_check is not None:
                    (self.model_check.dismiss if on else self.model_check.undismiss)(card)
            elif card.get("feedback") and self.brain is not None:
                (self.brain.dismissed if on else self.brain.undismissed)(card)
        except Exception:
            log.exception("app: couldn't record a dismissed card")

    # --- day and week in review ("also day and week in review") ---

    def on_review(self, which: str = "day") -> None:
        """"Second brain, review my day" (or week), or the tray menu. The numbers are
        free; one cheap text call adds a few lines. Works while paused (numbers only)."""
        from . import review
        review.start(self, which)

    def _jot(self, line_type: str, /, **fields) -> None:
        """One line in the activity journal (journal.py). Text only; never raises.
        Positional only: card lines carry a "kind" field of their own."""
        if getattr(self, "journal", None) is not None:
            line = self.journal.add(line_type, **fields)
            today = getattr(self, "today", None)
            if line and today is not None and today.add(line):
                self.bus.today.emit(today.parts())

    def _emit_today(self) -> None:
        if getattr(self, "journal", None) is not None and getattr(self, "today", None):
            self.bus.today.emit(self.today.parts())

    def _load_today(self) -> None:
        """Boot thread: today's lines so far, for the header. Never raises."""
        if getattr(self, "journal", None) is None:
            return
        try:
            from . import review
            start = review.day_start(time.time(), self.today.starts_at).timestamp()
            self.today.load(self.journal.read(start))
            self.bus.today.emit(self.today.parts())
        except Exception:
            log.exception("app: the today line couldn't be counted")

    def quit(self) -> None:
        log.info("app: closing")
        self.qt.quit()

    # --- helpers ---

    def _hint(self) -> str:
        text = f"{str(self.cfg.hotkey.pause).title()} pauses"
        if str(self.cfg.hotkey.ask).strip():
            text += f" · {str(self.cfg.hotkey.ask).title()} asks Claude"
        if str(self.cfg.hotkey.search).strip():
            text += f" · {str(self.cfg.hotkey.search).title()} searches your notes"
        return text

    def _problem(self, text: str) -> None:
        self.bus.card.emit({"kind": "error", "headline": "Something needs your attention",
                            "points": [text], "text": text, "ts": time.time()})

    def _screen(self, number: int) -> dict | None:
        return next((m for m in self._screens if m["number"] == number), None)

    # --- which screen the panel lives on ("Move my second brain
    # screen to my third monitor"; he also dragged it there by hand) ---

    SCREEN_FILE = "panel_screen.json"

    def _home_number(self) -> int:
        """His chosen screen (by voice or by dragging the panel), else config.toml's."""
        chosen = getattr(self, "_chosen_screen", None)
        if chosen is None:
            chosen = self._chosen_screen = self._read_chosen_screen()
        return chosen or int(self.cfg.panel.screen)

    def _read_chosen_screen(self) -> int:
        if getattr(self.args, "demo", False) or getattr(self.args, "shot", None):
            return 0
        try:
            data = json.loads((config.DATA / self.SCREEN_FILE).read_text(encoding="utf-8"))
            return int(data.get("screen", 0))
        except (OSError, ValueError, TypeError, AttributeError):
            return 0

    def set_home_screen(self, number: int, *, move: bool = True) -> bool:
        """Make screen `number` the panel's home: saved, and the panel goes there now."""
        self._screens = winapi.monitors(self.cfg.screens.by_refresh)
        mon = self._screen(int(number))
        if mon is None:
            self.bus.card.emit({"kind": "note", "ts": time.time(), "points": [],
                                "headline": f"There is no screen {number} connected."})
            return False
        self._chosen_screen = int(number)
        self._hop_votes = 0
        if not (getattr(self.args, "demo", False) or getattr(self.args, "shot", None)):
            try:
                config.DATA.mkdir(parents=True, exist_ok=True)
                (config.DATA / self.SCREEN_FILE).write_text(
                    json.dumps({"screen": int(number)}), encoding="utf-8")
            except OSError:
                log.exception("app: couldn't save the panel's screen")
        log.info("app: the panel's home is screen %d now", number)
        if move and self.panel.where != mon["handle"]:
            self.panel.place(mon)
        return True

    def on_moved_by_hand(self) -> None:
        """He dragged the panel: the screen it landed on becomes its home, so it isn't
        pulled back, and it still moves aside when he works on that screen."""
        self._screens = winapi.monitors(self.cfg.screens.by_refresh)
        mon = next((m for m in self._screens if m["handle"] == self.panel.where), None)
        if mon is not None and mon["number"] != self._home_number():
            self.set_home_screen(mon["number"], move=False)

    def _check_stop(self) -> None:
        if winapi.stop_requested(self._stop_event):
            log.info("app: asked to close")
            self.quit()

    def _check_screen(self) -> None:
        """Keep the panel off the screen he is working on: home screen normally, the away
        screen while the window in front is on the home screen. A move needs two checks
        in a row (3 seconds) so it doesn't jump when he only glances across."""
        # Read the screens again each time: which screen is "main", and where each one
        # sits, changed between two reads on 2026-11-19 while this was being built.
        self._screens = winapi.monitors(self.cfg.screens.by_refresh)
        if len(self._screens) < 2:
            return
        win = winapi.foreground()
        if win is None or win.pid == winapi.own_pid() or win.is_shell:
            self._hop_votes = 0
            return
        home = self._screen(self._home_number()) or self._screens[0]
        away = self._screen(int(self.cfg.panel.away_screen))
        if away is None or away["handle"] == home["handle"]:
            away = next(m for m in self._screens if m["handle"] != home["handle"])
        want = away if win.monitor == home["handle"] else home
        if self.panel.where == want["handle"]:
            self._hop_votes = 0
            return
        self._hop_votes += 1
        # Leaving the screen he just started working on is quick (3 s). Going back home
        # waits longer (9 s): on the first live run it hopped twice in ten seconds.
        if self._hop_votes >= (2 if want is away else 6):
            self._hop_votes = 0
            log.info("app: moving the panel to screen %d", want["number"])
            self.panel.place(want)

    def _shutdown(self) -> None:
        self._stop_timer.stop()
        self._hop_timer.stop()
        self._share_timer.stop()
        self.tour.stop()
        if getattr(self, "_recall_stop", None) is not None:
            self._recall_stop.set()
        boot = getattr(self, "_boot", None)
        if boot is not None:
            boot.join(timeout=20.0)     # closed while still starting: let it finish first
        if self.watcher is not None:
            self.watcher.stop()
            self.watcher.join(timeout=3.0)
            if self.watcher.is_alive():
                log.error("app: the watcher didn't stop in 3 seconds")
        for helper in (self.better, self.chat_advice, self.lab):
            if helper is not None:
                helper.stop()
                helper.join(timeout=3.0)
        if self.brain is not None:
            self.brain.stop()
            self.brain.join(timeout=5.0)
            if self.brain.is_alive():
                log.error("app: the brain was still in a call after 5 seconds")
        if self.vault is not None:
            try:
                self.vault.close()
            except Exception:
                log.exception("app: closing the vault failed")
        self.panel.release()
        self.tray.hide()
        if not self.args.demo:
            self._jot("app", event="stop")
        log.info("app: closed")
