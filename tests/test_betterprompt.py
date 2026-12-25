"""Relay v4 part 3: the "Better prompt" card (secondbrain/betterprompt.py).

A fake Relay (a function, plus one real loopback server for the HTTP helper), a fake
Claude, a fake clock, a fake front window and a fake vault. No network beyond 127.0.0.1,
no paid call, no key, no real notes: everything lives in a temp folder."""
import http.server
import json
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import anthropic  # noqa: E402
import httpx2 as httpx  # noqa: E402  (what the anthropic package uses)

from secondbrain import advice, betterprompt, config  # noqa: E402
from secondbrain.betterprompt import BetterPrompt, claude_in_front, difference  # noqa: E402
from secondbrain.privacy import Privacy  # noqa: E402
from secondbrain.spend import Ledger  # noqa: E402

DRAFT = ("write an email to my professor asking for an extension on the valuation "
         "assignment because i was ill last week")
CLEAR = ("summarise the attached annual report in five bullet points for a board "
         "meeting tomorrow, focus on debt and cash flow")      # no gap by the free check
OTHER = ("can you help me with my resume for the consulting internship application "
         "next week thanks")
BETTER = ("Write a short, polite email to my professor asking for a one-week extension on "
          "the valuation assignment because I was ill last week.\nFormat: subject line and "
          "three short paragraphs.\nTone: respectful, no excuses.")
FIXES = ["Say how long and in what format you want it", "Add the new deadline you ask for"]
REPLY = "FIXES:\n" + "\n".join("- " + f for f in FIXES) + "\nBETTER:\n" + BETTER


def win(exe="claude.exe", title="Claude", minimized=False):
    return SimpleNamespace(exe=exe, title=title, minimized=minimized)


def est_tokens(text) -> int:
    return max(1, len(str(text)) // 4)         # the usual rough count


class FakeMessages:
    def __init__(self, owner):
        self.owner = owner

    def create(self, **kw):
        o = self.owner
        o.calls.append(kw)
        if o.error is not None:
            raise o.error
        text = o.reply
        content = kw["messages"][0]["content"]
        usage = SimpleNamespace(
            input_tokens=est_tokens(kw["system"]) + est_tokens(content),
            output_tokens=est_tokens(text), cache_read_input_tokens=0,
            cache_creation_input_tokens=0)
        return SimpleNamespace(model=kw["model"], usage=usage, stop_reason=o.stop,
                               content=[SimpleNamespace(type="text", text=text)])


class FakeClaude:
    def __init__(self):
        self.calls, self.reply, self.error, self.stop = [], REPLY, None, "end_turn"
        self.messages = FakeMessages(self)


class FakeVault:
    def __init__(self, passages=()):
        self.passages, self.searches, self.fail = list(passages), [], False

    def search(self, query, *, limit=5, exclude_ids=()):
        self.searches.append((query, limit))
        if self.fail:
            raise RuntimeError("index is gone")
        return self.passages[:limit]


def passage(i=1, text="Professors answer short emails with a clear date and the reason."):
    return SimpleNamespace(title=f"Writing to faculty {i}", topic="Study", text=text,
                           note_id=f"n{i}", last_read="2026-11-20")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = config.load(self.root / f"none-{uuid.uuid4().hex}.toml")
        self.cfg["better_prompt"]["card_gap_s"] = 0.0     # the limits have their own tests
        self.ledger = Ledger(self.root / "spend.jsonl", daily_cap_inr=25)
        self.claude = FakeClaude()
        self.vault = FakeVault()
        self.cards, self.now = [], [1000.0]
        self.front = [win()]
        self.paused = [False]
        self.relay = {"text": DRAFT, "surface": "chat", "sensitive": False, "age_s": 3}
        self.fetches = 0
        self.bp = self.make()

    def make(self):
        def fetch():
            self.fetches += 1
            r = self.relay
            return None if r is None else dict(r)
        return BetterPrompt(self.cfg, client=self.claude, vault=self.vault,
                            ledger=self.ledger, privacy=Privacy(),
                            emit_card=self.cards.append, foreground=lambda: self.front[0],
                            fetch=fetch, paused=lambda: self.paused[0],
                            clock=lambda: self.now[0])

    def tearDown(self):
        self.tmp.cleanup()

    def setting(self, key, value):
        """Change a [better_prompt] setting. The feature reads a copy made when it was
        built, so it is built again."""
        self.cfg["better_prompt"][key] = value
        self.bp = self.make()

    def tick(self, advance=0.0):
        self.now[0] += advance
        return self.bp.tick(self.now[0])

    def poll(self):
        """One poll, two seconds after the last."""
        return self.tick(2.0)

    def make_card(self):
        """The first poll sees the draft, the next (2 s on) finds it held still."""
        self.assertEqual(self.tick(), "holding")
        self.assertEqual(self.poll(), "card")

    def rows(self):
        p = self.root / "spend.jsonl"
        if not p.exists():
            return []
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


class CardMadeTest(Base):
    def test_a_card_is_made_with_copy_and_cost(self):
        self.vault.passages = [passage(1), passage(2), passage(3), passage(4)]
        self.make_card()
        self.assertEqual(len(self.cards), 1)
        card = self.cards[0]
        self.assertEqual(card["headline"], "Better prompt")
        self.assertEqual(card["kind"], "better")
        self.assertEqual(card["action"], {"kind": "copy", "label": "Copy better prompt",
                                          "text": BETTER})
        self.assertIn("cost Rs ", card["where"])
        self.assertGreater(card["cost_inr"], 0)
        self.assertFalse(card["feedback"])
        self.assertEqual(card["points"], FIXES)
        self.assertTrue(card["id"])

    def test_the_call_uses_the_card_model_and_his_draft_and_up_to_three_notes(self):
        self.vault.passages = [passage(i) for i in range(1, 6)]
        self.make_card()
        call = self.claude.calls[0]
        self.assertEqual(call["model"], self.cfg.models.cards)
        sent = call["messages"][0]["content"]
        self.assertIn(DRAFT, sent)
        self.assertEqual(self.vault.searches[0][1], 3)
        self.assertIn("Writing to faculty 3", sent)
        self.assertNotIn("Writing to faculty 4", sent)
        for rule in ("never invent", "own words", "language", "goal", "format",
                     "constraints"):
            self.assertIn(rule, call["system"].lower())

    def test_no_notes_means_no_notes_block(self):
        self.make_card()
        self.assertNotIn("his notes", self.claude.calls[0]["messages"][0]["content"])

    def test_a_broken_notes_search_still_gives_a_card(self):
        self.vault.fail = True
        self.make_card()
        self.assertEqual(len(self.cards), 1)

    def test_spend_goes_in_the_ledger_like_other_calls(self):
        self.make_card()
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["purpose"], "better_prompt")
        self.assertEqual(rows[0]["model"], self.cfg.models.cards)
        self.assertGreater(rows[0]["usd"], 0)
        self.assertAlmostEqual(self.ledger.today_usd(), rows[0]["usd"])

    def test_cost_of_one_card_from_the_fake_token_counts(self):
        """Measured from the fake's token estimate (chars / 4): a typical card."""
        self.vault.passages = [passage(i, "x" * 480) for i in range(1, 4)]
        self.make_card()
        u = self.rows()[0]["units"]
        inr = self.rows()[0]["usd"] * self.ledger.usd_to_inr
        print(f"\n[cost estimate] in={u['in']} out={u['out']} tokens, Rs {inr:.4f} per card "
              f"with 3 notes (Haiku 5.5 prices)")
        self.assertLess(inr, 0.05)

    def test_the_model_saying_keep_makes_no_card_and_is_not_asked_again(self):
        self.claude.reply = "KEEP"
        self.assertEqual(self.tick(), "holding")
        self.assertEqual(self.poll(), "keep")
        self.assertEqual(self.cards, [])
        self.assertEqual(len(self.rows()), 1)               # it was paid for
        self.assertEqual(self.poll(), "tried")
        self.assertEqual(len(self.claude.calls), 1)

    def test_a_failed_call_is_quiet_and_not_repeated_for_the_same_draft(self):
        self.claude.error = ConnectionError("offline")
        self.assertEqual(self.tick(), "holding")
        self.assertEqual(self.poll(), "failed")
        self.assertEqual(self.poll(), "tried")
        self.assertEqual((self.cards, len(self.claude.calls)), ([], 1))

    def test_a_model_that_always_thinks_is_asked_again_with_room(self):
        calls, create = [], self.claude.messages.create
        req = httpx.Request("POST", "http://x")

        def refuses_once(**kw):
            calls.append(kw)
            if "thinking" in kw:
                raise anthropic.BadRequestError("thinking.type: disabled is not supported",
                                                response=httpx.Response(400, request=req),
                                                body=None)
            return create(**kw)

        self.claude.messages.create = refuses_once
        self.make_card()
        self.assertEqual(len(calls), 2)
        self.assertGreater(calls[1]["max_tokens"], calls[0]["max_tokens"])
        self.assertEqual(calls[1]["output_config"], {"effort": "low"})
        self.assertNotIn("output_config", calls[0])             # the Haiku call is unchanged

    def test_a_refused_key_stops_the_feature_for_the_run(self):
        req = httpx.Request("POST", "http://x")
        self.claude.error = anthropic.AuthenticationError(
            "no", response=httpx.Response(401, request=req), body=None)
        self.tick()
        self.assertEqual(self.poll(), "failed")
        self.assertEqual(self.poll(), "off")

    def test_an_answer_that_holds_a_secret_is_dropped(self):
        self.claude.reply = "Use card 4111 1111 1111 1111 to pay and then write the email."
        self.tick()
        self.assertEqual(self.poll(), "failed")
        self.assertEqual(self.cards, [])

    def test_a_cut_off_answer_is_dropped(self):
        self.claude.stop = "max_tokens"
        self.tick()
        self.assertEqual(self.poll(), "failed")
        self.assertEqual(self.cards, [])


class WhenNoCardTest(Base):
    def assert_quiet(self, why, polls=3):
        got = {self.tick()} | {self.poll() for _ in range(polls)}
        self.assertEqual(got, {why})
        self.assertEqual((self.cards, self.claude.calls), ([], []))

    def test_sensitive_by_relay(self):
        self.relay["sensitive"] = True
        self.assert_quiet("sensitive")

    def test_sensitive_by_our_own_check(self):
        self.relay["text"] = "pay the invoice with card 4111 1111 1111 1111 and email the receipt"
        self.assert_quiet("sensitive")

    def test_too_short(self):
        self.relay["text"] = "write an email to my professor"
        self.assert_quiet("short")

    def test_forty_characters_is_enough(self):
        self.relay["text"] = "write a short note to my team about the plan"
        self.assertGreaterEqual(len(self.relay["text"]), 40)
        self.assertEqual(self.tick(), "holding")

    def test_stale_draft(self):
        self.relay["age_s"] = 20.5
        self.assert_quiet("stale")

    def test_no_draft(self):
        self.relay["text"] = None
        self.assert_quiet("no draft")

    def test_relay_down(self):
        self.relay = None
        self.assert_quiet("relay down")

    def test_paused(self):
        self.paused[0] = True
        self.assert_quiet("paused")
        self.assertEqual(self.fetches, 0)                   # not even asked

    def test_resuming_after_a_pause_works(self):
        self.paused[0] = True
        self.tick()
        self.paused[0] = False
        self.assertEqual(self.poll(), "holding")
        self.assertEqual(self.poll(), "card")

    def test_switched_off_in_the_settings(self):
        self.setting("enabled", False)
        self.assert_quiet("off")
        self.assertEqual(self.fetches, 0)

    def test_daily_cap_reached(self):
        self.ledger.daily_cap_inr = 0.001
        self.ledger.record({"input_tokens": 100000, "output_tokens": 10000},
                           "claude-haiku-5-5", "card")
        self.assertTrue(self.ledger.over_cap())
        self.tick()
        self.assertEqual(self.poll(), "cap")
        self.assertEqual((self.cards, self.claude.calls), ([], []))

    def test_unchanged_since_the_last_card(self):
        self.make_card()
        self.assertEqual(self.poll(), "unchanged")
        self.relay["text"] = DRAFT + " thanks"              # a few words: under 30%
        self.assertEqual(self.poll(), "unchanged")
        self.assertEqual(len(self.claude.calls), 1)

    def test_a_different_draft_gets_a_new_card(self):
        self.make_card()
        self.relay["text"] = OTHER
        self.now[0] += 20
        self.assertEqual(self.tick(), "holding")
        self.assertEqual(self.poll(), "card")
        self.assertEqual(len(self.cards), 2)

    def test_difference_is_a_fraction(self):
        self.assertEqual(difference(DRAFT, DRAFT), 0.0)
        self.assertLess(difference(DRAFT, DRAFT + " please"), 0.3)
        self.assertGreater(difference(DRAFT, OTHER), 0.3)


class ClaudeInFrontTest(Base):
    def test_the_desktop_app_counts(self):
        self.assertTrue(claude_in_front(win("claude.exe", "Claude")))

    def test_brave_with_claude_in_the_title_counts(self):
        self.assertTrue(claude_in_front(win("brave.exe", "New chat - Claude - Brave")))
        self.assertTrue(claude_in_front(win("brave.exe", "claude")))

    def test_other_windows_do_not(self):
        for w in (win("brave.exe", "Inbox - Gmail - Brave"), win("notepad.exe", "Claude notes"),
                  win("code.exe", "claude.md"), win("claude.exe", "Claude", minimized=True),
                  None):
            self.assertFalse(claude_in_front(w), w)

    def test_not_in_front_means_not_even_asking_relay(self):
        self.front[0] = win("brave.exe", "Inbox - Gmail - Brave")
        for _ in range(4):
            self.assertEqual(self.poll(), "not claude")
        self.assertEqual(self.fetches, 0)
        self.assertEqual((self.cards, self.claude.calls), ([], []))

    def test_no_window_at_all(self):
        self.front[0] = None
        self.assertEqual(self.tick(), "not claude")
        self.assertEqual(self.fetches, 0)

    def test_leaving_claude_forgets_the_waiting_draft(self):
        self.tick()                                         # draft seen, waiting
        self.front[0] = win("notepad.exe", "x")
        self.poll()
        self.front[0] = win()
        self.assertEqual(self.poll(), "holding")            # starts the wait again
        self.assertEqual(self.claude.calls, [])


class TimingTest(Base):
    def test_relay_is_asked_every_two_seconds_not_oftener(self):
        for _ in range(8):
            self.tick(0.5)                                  # four seconds in half-seconds
        self.assertEqual(self.fetches, 2)                   # at t=0 and t=2

    def test_waits_for_the_draft_to_hold_still(self):
        """He is still typing: the text changes on every poll, so no call is made."""
        for i in range(6):
            self.relay["text"] = DRAFT + " more words" * (i + 1) * 3
            self.tick(2.0)
        self.assertEqual(self.claude.calls, [])

    def test_no_call_before_one_and_a_half_seconds(self):
        self.setting("poll_s", 0.5)
        self.assertEqual(self.tick(), "holding")
        self.assertEqual(self.tick(0.5), "holding")
        self.assertEqual(self.tick(0.5), "holding")         # 1.0 s
        self.assertEqual(self.claude.calls, [])
        self.assertEqual(self.tick(0.5), "card")            # 1.5 s

    def test_rate_limit_one_call_per_ten_seconds(self):
        self.make_card()
        self.relay["text"] = OTHER
        self.assertEqual(self.poll(), "holding")
        self.assertEqual(self.poll(), "rate")               # 4 s after the call
        self.assertEqual(self.poll(), "rate")               # 6 s
        self.assertEqual(self.poll(), "rate")               # 8 s
        self.assertEqual(len(self.claude.calls), 1)
        self.assertEqual(self.poll(), "card")               # 10 s
        self.assertEqual(len(self.claude.calls), 2)

    def test_a_failed_call_also_uses_up_the_ten_seconds(self):
        self.claude.error = ConnectionError("offline")
        self.tick()
        self.assertEqual(self.poll(), "failed")
        self.claude.error = None
        self.relay["text"] = OTHER
        self.assertEqual(self.poll(), "holding")
        self.assertEqual(self.poll(), "rate")
        self.assertEqual(len(self.claude.calls), 1)


class AdviceTest(Base):
    """The advice rules of 2026-12-04: what to improve, a free clear check, one card per
    draft, limits, the block list on the window, silence reasons in the log."""

    def test_card_has_at_most_three_short_fix_lines_and_copy_text(self):
        self.claude.reply = ("FIXES:\n- one\n- two\n- three\n- four\n- " + "word " * 40 +
                             "\nBETTER:\n" + BETTER)
        self.make_card()
        card = self.cards[0]
        self.assertEqual(len(card["points"]), 3)
        self.assertTrue(all(len(p) <= 90 for p in card["points"]))
        self.assertEqual(card["action"]["text"], BETTER)
        self.assertEqual(card["action"]["kind"], "copy")

    def test_a_reply_without_the_form_makes_no_card(self):
        self.claude.reply = BETTER                    # the old plain form
        self.tick()
        self.assertEqual(self.poll(), "failed")
        self.assertEqual(self.cards, [])
        self.assertEqual(len(self.rows()), 1)         # still paid, so it is in the ledger

    def test_a_clear_draft_is_never_sent(self):
        self.relay["text"] = CLEAR
        self.tick()
        self.assertEqual(self.poll(), "clear")
        self.assertEqual((self.cards, self.claude.calls, self.rows()), ([], [], []))
        self.assertEqual(self.poll(), "tried")

    def test_with_the_local_check_off_a_clear_draft_goes_to_the_model(self):
        self.setting("local_check", False)
        self.relay["text"] = CLEAR
        self.claude.reply = "KEEP"
        self.tick()
        self.assertEqual(self.poll(), "keep")
        self.assertEqual(len(self.claude.calls), 1)

    def test_the_gaps_found_go_to_the_model_as_a_hint(self):
        self.make_card()
        sent = self.claude.calls[0]["messages"][0]["content"]
        self.assertIn("possible gaps", sent)
        self.assertIn("format", sent)

    def test_a_hindi_draft_is_left_to_the_model(self):
        self.relay["text"] = ("mujhe apne professor ko ek email likhna hai jisme main extension "
                              "maangu valuation assignment ke liye")
        self.tick()
        self.assertEqual(self.poll(), "card")

    def test_under_eight_words_is_left_alone(self):
        self.relay["text"] = "compose a comprehensive email regarding extensions urgently"
        self.assertGreaterEqual(len(self.relay["text"]), 40)
        self.assertEqual(self.tick(), "short")
        self.assertEqual(self.claude.calls, [])

    def test_once_per_draft_even_when_typing_on(self):
        self.make_card()
        self.relay["text"] = DRAFT + " and make it sound polite but firm, with a clear date"
        self.assertEqual(self.poll(), "unchanged")
        self.relay["text"] = DRAFT + " " + "and more words " * 12
        self.assertEqual(self.poll(), "unchanged")
        self.assertEqual(len(self.claude.calls), 1)

    def test_a_keep_covers_the_draft_as_it_grows(self):
        self.claude.reply = "KEEP"
        self.tick()
        self.assertEqual(self.poll(), "keep")
        self.relay["text"] = DRAFT + " and add a thank you line at the end of the email"
        self.assertEqual(self.poll(), "tried")
        self.assertEqual(len(self.claude.calls), 1)

    def test_a_second_card_waits_for_the_card_gap(self):
        self.cfg["better_prompt"]["card_gap_s"] = 90.0
        self.bp = self.make()
        self.make_card()
        self.relay["text"] = OTHER
        self.now[0] += 20
        self.assertEqual(self.tick(), "holding")
        self.assertEqual(self.poll(), "gap")
        self.assertEqual(len(self.claude.calls), 1)
        self.now[0] += 90
        self.assertEqual(self.tick(), "card")          # the draft kept holding still

    def test_at_most_n_cards_an_hour(self):
        self.cfg["better_prompt"]["max_per_hour"] = 2
        self.bp = self.make()
        drafts = [DRAFT, OTHER, "help me with my cover letter for the bank job"]
        got = []
        for d in drafts:
            self.relay["text"] = d
            self.now[0] += 20
            self.tick()
            got.append(self.poll())
        self.assertEqual(got, ["card", "card", "hourly"])
        self.now[0] += 3600
        self.relay["text"] = "give me a plan to study corporate finance for eight weeks while working"
        self.tick()
        self.assertEqual(self.poll(), "card")

    def test_a_paid_call_counts_for_the_limits_even_when_it_makes_no_card(self):
        self.cfg["better_prompt"]["max_per_hour"] = 1
        self.claude.reply = "KEEP"
        self.bp = self.make()
        self.tick()
        self.assertEqual(self.poll(), "keep")              # a call, no card
        self.relay["text"] = OTHER
        self.now[0] += 20
        self.tick()
        self.assertEqual(self.poll(), "hourly")
        self.assertEqual(len(self.claude.calls), 1)

    def test_zero_per_hour_means_no_calls(self):
        self.cfg["better_prompt"]["max_per_hour"] = 0
        self.bp = self.make()
        self.tick()
        self.assertEqual(self.poll(), "hourly")
        self.assertEqual(self.claude.calls, [])

    def test_a_shared_limit_is_used_when_given(self):
        shared = advice.Limits(card_gap_s=0, per_hour=1)
        shared.record(self.now[0] - 5)                     # the WhatsApp path just called
        self.bp = BetterPrompt(self.cfg, client=self.claude, vault=self.vault,
                               ledger=self.ledger, privacy=Privacy(),
                               emit_card=self.cards.append, foreground=lambda: self.front[0],
                               fetch=lambda: dict(self.relay), clock=lambda: self.now[0],
                               limits=shared)
        self.tick()
        self.assertEqual(self.poll(), "hourly")
        self.assertEqual(self.claude.calls, [])

    def test_codes_passwords_pins_and_indian_ids_in_a_draft_are_refused(self):
        for text in ("my otp is 482913 please reply to the bank person with it right away",
                     "login with my netbanking password hunter2 and check the balance please",
                     "the upi pin for this account is 4821 so you can approve the payment",
                     "my aadhaar is 1234 5678 9012 so fill the kyc form for me completely",
                     "my pan ABCDE1234F and passport K1234567 are needed on the form today"):
            self.relay["text"] = text
            self.bp = self.make()
            self.assertEqual(self.tick(), "sensitive", text)
        self.assertEqual((self.claude.calls, self.rows()), ([], []))

    def test_a_private_window_is_not_read(self):
        self.front[0] = win("brave.exe", "Claude - Brave (Private)")
        self.assertEqual(self.tick(), "blocked")
        self.assertEqual(self.fetches, 0)

    def test_silence_reasons_are_logged_by_change_without_the_draft(self):
        self.relay = None
        with self.assertLogs("secondbrain.betterprompt", level="INFO") as lg:
            self.tick()
            self.poll()
            self.relay = {"text": DRAFT, "sensitive": True, "age_s": 1}
            self.poll()
        text = "\n".join(lg.output)
        self.assertEqual(text.count("quiet, relay down"), 1)
        self.assertIn("quiet, sensitive", text)
        self.assertNotIn("professor", text)
        self.assertEqual(self.bp.reasons["relay down"], 2)


class RelayHttpTest(unittest.TestCase):
    """The real helper against a fake Relay on a loopback port."""

    def serve(self, handler_body):
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                handler_body(self)

            def log_message(self, *a):
                pass
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_address[1]}/draft"

    def test_reads_a_draft(self):
        def body(h):
            data = json.dumps({"text": "hi there", "age_s": 2}).encode()
            h.send_response(200)
            h.send_header("Content-Length", str(len(data)))
            h.end_headers()
            h.wfile.write(data)
        got = betterprompt.fetch_draft(self.serve(body), 1.0)
        self.assertEqual(got["text"], "hi there")

    def test_nothing_listening_is_none(self):
        s = __import__("socket").socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        self.assertIsNone(betterprompt.fetch_draft(f"http://127.0.0.1:{port}/draft", 1.0))

    def test_slow_relay_is_none_after_the_timeout(self):
        def body(h):
            time.sleep(1.5)
        t0 = time.monotonic()
        self.assertIsNone(betterprompt.fetch_draft(self.serve(body), 0.3))
        self.assertLess(time.monotonic() - t0, 1.2)

    def test_garbage_and_errors_are_none(self):
        def bad(h):
            h.send_response(500)
            h.end_headers()
        self.assertIsNone(betterprompt.fetch_draft(self.serve(bad), 1.0))

        def junk(h):
            data = b"not json"
            h.send_response(200)
            h.send_header("Content-Length", str(len(data)))
            h.end_headers()
            h.wfile.write(data)
        self.assertIsNone(betterprompt.fetch_draft(self.serve(junk), 1.0))


def _qt_widgets_missing():
    try:
        import PySide6.QtWidgets  # noqa: F401
    except ImportError as exc:      # e.g. a missing system library (libEGL) on Linux
        return f"Qt widgets can't be loaded here: {exc}"
    return ""


@unittest.skipIf(_qt_widgets_missing(), _qt_widgets_missing())
class PanelTest(Base):
    def test_the_panel_draws_the_card_with_its_copy_button(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication, QPushButton
        from secondbrain.panel import KINDS, Card
        app = QApplication.instance() or QApplication([])
        self.assertEqual(KINDS["better"][0], "BETTER PROMPT")
        self.make_card()
        card = Card(dict(self.cards[0]))
        labels = [b.text() for b in card.findChildren(QPushButton)]
        self.assertIn("Copy", labels)
        del app


class ThreadTest(Base):
    def test_the_thread_starts_and_stops_cleanly_and_makes_a_card(self):
        self.cfg["better_prompt"]["poll_s"] = 0.05
        self.cfg["better_prompt"]["wait_s"] = 0.05
        bp = BetterPrompt(self.cfg, client=self.claude, vault=self.vault, ledger=self.ledger,
                          privacy=Privacy(), emit_card=self.cards.append,
                          foreground=lambda: win(), fetch=lambda: dict(self.relay),
                          paused=lambda: False)
        bp.start()
        for _ in range(60):
            if self.cards:
                break
            time.sleep(0.05)
        bp.stop()
        bp.join(timeout=3)
        self.assertFalse(bp.is_alive())
        self.assertEqual(len(self.cards), 1)


if __name__ == "__main__":
    unittest.main()
