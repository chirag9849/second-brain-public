"""Advice on a draft: the shared pieces (advice.py), the WhatsApp message card
(chatadvice.py) and the watcher's text hook. A fake Claude, a fake clock, made-up OCR lines
(no real window, no screen, no paid call, no files outside a temp folder)."""
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secondbrain import advice, chatadvice, config  # noqa: E402
from secondbrain.chatadvice import ChatAdvice  # noqa: E402
from secondbrain.ocr import OcrLine  # noqa: E402
from secondbrain.privacy import Privacy  # noqa: E402
from secondbrain.spend import Ledger  # noqa: E402
from tests.test_betterprompt import FakeClaude  # noqa: E402

W, H = 1280, 720
DRAFT = "can we move the meeting to thursday afternoon because the client is travelling on wednesday"
BETTER = "Can we move Thursday's meeting to the afternoon? The client travels on Wednesday."
REPLY = "FIXES:\n- Say what time on Thursday\n- Name the client\nBETTER:\n" + BETTER


def line(text, x, y, w=300, h=18):
    return OcrLine(text, (x, y, w, h))


def screen(draft_lines=(DRAFT,), other=True):
    """A made-up WhatsApp window: a chat list on the left, bubbles in the middle and the
    message box as the lowest text right of the list."""
    out = []
    if other:
        out += [line("Maya Rao", 60, 160), line("see you at the cafe tomorrow then", 60, 200),
                line("Is the report ready for the review on friday", 500, 560, 520),
                line("Yes, sending it tonight", 800, 600, 300)]
    y = 680
    for t in draft_lines:
        out.append(line(t, 420, y, 700))
        y += 22
    return out


WEB = "https://web.whatsapp.com/"
_UNSET = object()


def moment(lines=None, *, reason="settled", idle=3.0, app="WhatsApp", kind="chat",
           exe="brave.exe", title="WhatsApp - Brave", url=_UNSET, window=_UNSET):
    if url is _UNSET:
        url = WEB if exe == "brave.exe" else None
    if window is _UNSET:
        window = SimpleNamespace(exe=exe, title=title)
    return SimpleNamespace(window=window, app=app, kind=kind,
                           url=url, reason=reason, idle=idle, text="", size=(W, H),
                           lines=screen() if lines is None else lines)


class FindDraft(unittest.TestCase):
    def test_the_box_text_is_the_draft_and_the_chat_above_is_not(self):
        f = advice.find_chat_draft(screen(), (W, H))
        self.assertEqual(f.text, DRAFT)
        self.assertEqual((f.lines, f.words, f.why), (1, len(DRAFT.split()), "draft"))
        self.assertNotIn("report", f.text)

    def test_a_wrapped_draft_joins_its_lines(self):
        f = advice.find_chat_draft(screen(("can we move the meeting to thursday", "afternoon please")),
                                   (W, H))
        self.assertEqual(f.lines, 2)
        self.assertEqual(f.text, "can we move the meeting to thursday afternoon please")

    def test_the_chat_list_is_left_out(self):
        lines = [line("someone in the list", 40, 690)]
        self.assertEqual(advice.find_chat_draft(lines, (W, H)).text, "")

    def test_the_placeholder_and_times_are_not_a_draft(self):
        lines = [line("Type a message", 420, 690), line("10:42", 1200, 690)]
        self.assertEqual(advice.find_chat_draft(lines, (W, H)).text, "")

    def test_a_bubble_a_gap_above_the_box_is_not_taken(self):
        lines = screen(("short draft here",))
        lines.append(line("their last message sits above the box", 420, 620, 500))
        f = advice.find_chat_draft(lines, (W, H))
        self.assertEqual(f.text, "short draft here")

    # The four cases of the check (M4). Each is a guess from where lines sit; the PC check
    # (report) decides whether the real window matches these made-up ones.
    def test_info_panel_open_is_not_a_draft(self):
        lines = screen(("can we move the meeting to thursday afternoon because of travel",))
        lines += [line("Contact info", 1000, 100, 150), line("Media, links and docs", 1000, 400, 200),
                  line("Block Maya", 1000, 690, 150)]
        f = advice.find_chat_draft(lines, (W, H))
        self.assertEqual((f.text, f.why), ("", "info panel open"))
        # An info panel without its title still leaves lines at several left edges.
        lines = screen(("can we move the meeting to thursday afternoon because of travel",))
        lines.append(line("Add to favourites", 1010, 690, 150))
        self.assertEqual(advice.find_chat_draft(lines, (W, H)).text, "")

    def test_reply_quote_above_the_box_is_not_a_draft(self):
        lines = screen(("sure, thursday afternoon works for me and the client too",))
        lines.append(line("Maya Rao: Is the report ready", 436, 650, 400, 15))  # the quote: indented, smaller
        f = advice.find_chat_draft(lines, (W, H))
        self.assertEqual((f.text, f.why), ("", "text just above the box"))
        lines[-1] = line("Maya Rao: Is the report ready", 436, 664, 400, 15)    # inside the box band
        f = advice.find_chat_draft(lines, (W, H))
        self.assertEqual((f.text, f.why), ("", "mixed lines in the box area"))

    def test_empty_box_with_the_placeholder_is_not_a_draft(self):
        lines = screen(("Type a message",))
        f = advice.find_chat_draft(lines, (W, H))
        self.assertEqual((f.text, f.why), ("", "empty box"))
        lines = screen(("Type a message or hold the mic",))
        self.assertEqual(advice.find_chat_draft(lines, (W, H)).why, "empty box")
        # An empty box under a long last bubble must not make the bubble the draft.
        lines = [line("Is the report ready for the review on friday afternoon then", 500, 650, 520),
                 line("Type a message", 420, 690)]
        self.assertEqual(advice.find_chat_draft(lines, (W, H)).text, "")

    def test_read_only_group_notice_is_not_a_draft(self):
        lines = screen(("Only admins can send messages to this group",))
        f = advice.find_chat_draft(lines, (W, H))
        self.assertEqual((f.text, f.why), ("", "notice instead of a box"))
        lines = screen(("You can't send messages to this group because you're no longer a member",))
        self.assertEqual(advice.find_chat_draft(lines, (W, H)).text, "")

    def test_nothing_on_screen(self):
        self.assertEqual(advice.find_chat_draft([], (W, H)).why, "no text")
        self.assertEqual(advice.find_chat_draft(screen(()), (W, H)).text, "")


class Pieces(unittest.TestCase):
    def test_parse_forms(self):
        self.assertEqual(advice.parse("KEEP"), "KEEP")
        self.assertEqual(advice.parse("keep."), "KEEP")
        got = advice.parse(REPLY)
        self.assertEqual(got.better, BETTER)
        self.assertEqual(len(got.fixes), 2)
        self.assertIsNone(advice.parse("just text"))
        self.assertIsNone(advice.parse("BETTER:\nx\nFIXES:\n- y"))
        self.assertIsNone(advice.parse("FIXES:\nBETTER:\nsomething"))

    def test_parse_markdown_and_headers(self):
        got = advice.parse("**FIXES:**\n1. Say when\n2) Name him\n**BETTER:**\n" + BETTER)
        self.assertEqual(got.fixes, ["Say when", "Name him"])
        self.assertEqual(got.better, BETTER)
        got = advice.parse("## FIXES\n- one\n## BETTER\n" + BETTER)
        self.assertEqual((got.fixes, got.better), (["one"], BETTER))
        got = advice.parse("**Fixes**\n- x\n**Better**\n" + BETTER)
        self.assertEqual(got.better, BETTER)
        self.assertIsNone(advice.parse("FIXES\n- x\nno better part"))

    def test_draft_refusal_words(self):
        for text in ("my otp is 123456 for the transfer", "one-time password 8431 sent to me",
                     "my password is abc and pin is 1234", "net banking user and login details",
                     "upi pin 4321", "aadhaar 1234 5678 9012", "PAN ABCDE1234F",
                     "passport K1234567", "card 4111 1111 1111 1111"):
            self.assertEqual(advice.draft_refusal(text, Privacy()), "sensitive", text)
        for text in ("can we move the meeting to thursday afternoon please",
                     "the pinned message from last week is about the board meeting"):
            self.assertIsNone(advice.draft_refusal(text, Privacy()), text)
        self.assertEqual(Privacy().check_text("my otp is 123456").allowed, True)   # privacy.py is untouched

    def test_local_gaps(self):
        g = advice.local_gaps("write an email to my professor asking for an extension on "
                              "the valuation assignment because i was ill last week")
        self.assertEqual(g, [advice.GAP_FORMAT])
        self.assertEqual(advice.local_gaps(
            "summarise the attached annual report in five bullet points for a board meeting "
            "tomorrow, focus on debt and cash flow"), [])
        self.assertIn(advice.GAP_VAGUE, advice.local_gaps("can you do something with this for me"))
        self.assertIn(advice.GAP_MANY, advice.local_gaps(
            "write a plan? write a summary? compare the two? explain the risks? and list the steps "
            "in a table with short words"))
        self.assertIsNone(advice.local_gaps("mujhe kal subah ek email likhna hai professor ko"))
        self.assertIsNone(advice.local_gaps(""))

    def test_same_draft(self):
        a = "write an email to my professor asking for an extension on the assignment"
        self.assertTrue(advice.same_draft(a, a + " and keep it short, please", 0.3))
        self.assertFalse(advice.same_draft(a, "plan a trip to goa with five friends in march", 0.3))

    def test_limits(self):
        lim = advice.Limits(card_gap_s=60, per_hour=2)
        self.assertIsNone(lim.blocked(0))
        lim.record(0)
        self.assertEqual(lim.blocked(30), "gap")
        lim.record(100)
        self.assertEqual(lim.blocked(200), "hourly")
        self.assertIsNone(lim.blocked(3700))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = config.load(self.root / f"none-{uuid.uuid4().hex}.toml")
        self.cfg["better_prompt"]["whatsapp"] = "on"
        self.cfg["better_prompt"]["whatsapp_verified"] = True
        self.claude, self.cards, self.now = FakeClaude(), [], [1000.0]
        self.claude.reply = REPLY
        self.ledger = Ledger(self.root / "spend.jsonl", daily_cap_inr=25)
        self.paused = [False]
        self.ca = self.make()

    def make(self):
        return ChatAdvice(self.cfg, client=self.claude, ledger=self.ledger, privacy=Privacy(),
                          emit_card=self.cards.append, paused=lambda: self.paused[0],
                          clock=lambda: self.now[0])

    def tearDown(self):
        self.tmp.cleanup()

    def go(self, m=None):
        r = self.ca.offer(moment() if m is None else m)
        return r if r != "queued" else self.ca.step()

    def rows(self):
        p = self.root / "spend.jsonl"
        import json
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


class WhatsAppCard(Base):
    def test_a_card_with_fixes_and_copy_and_only_his_draft_is_sent(self):
        self.assertEqual(self.go(), "card")
        card = self.cards[0]
        self.assertEqual(card["kind"], "better_msg")
        self.assertEqual(card["headline"], "Better message")
        self.assertEqual(card["points"], ["Say what time on Thursday", "Name the client"])
        self.assertEqual(card["action"], {"kind": "copy", "label": "Copy better message",
                                          "text": BETTER})
        call = self.claude.calls[0]
        sent = call["messages"][0]["content"]
        self.assertIn(DRAFT, sent)
        for other in ("report", "Maya", "tonight", "cafe"):
            self.assertNotIn(other, sent)           # nothing of the chat or the list
        self.assertEqual(call["model"], self.cfg.models.cards)
        self.assertNotIn("image", str(call["messages"][0]))   # text only, no picture

    def test_cost_is_in_the_ledger_and_on_the_card(self):
        self.go()
        rows = self.rows()
        self.assertEqual([r["purpose"] for r in rows], ["chat_advice"])
        self.assertIn("cost Rs", self.cards[0]["where"])
        self.assertGreater(self.cards[0]["cost_inr"], 0)

    def test_off_by_default_and_check_mode_costs_nothing(self):
        self.cfg["better_prompt"]["whatsapp"] = "off"
        self.ca = self.make()
        self.assertEqual(self.go(), "off")
        self.cfg["better_prompt"]["whatsapp"] = "check"
        self.ca = self.make()
        with self.assertLogs("secondbrain.chatadvice", level="INFO") as lg:
            self.assertEqual(self.go(), "check")
        text = "\n".join(lg.output)
        self.assertIn("1 lines, %d words" % len(DRAFT.split()), text)
        self.assertNotIn("thursday", text)          # counts only, never the draft
        self.assertEqual((self.claude.calls, self.cards, self.rows()), ([], [], []))
        self.assertEqual(config.DEFAULTS["better_prompt"]["whatsapp"], "off")

    def test_other_windows_do_nothing(self):
        self.assertEqual(self.go(moment(app="Claude", kind="ai chat")), "not whatsapp")
        self.assertEqual(self.go(moment(app="Slack", kind="chat", exe="slack.exe", url=None)),
                         "not whatsapp")
        self.assertEqual(self.claude.calls, [])

    def test_whatsapp_needs_the_address_or_the_app_process(self):
        # M3: a title or an app name with "WhatsApp" in it is not enough.
        article = moment(app="WhatsApp", kind="chat", exe="brave.exe",
                         title="WhatsApp adds channels - The Verge - Brave",
                         url="https://www.theverge.com/2026/whatsapp-adds-channels")
        search = moment(app="WhatsApp", kind="chat", exe="brave.exe",
                        title="whatsapp web login - Google Search - Brave",
                        url="https://www.google.com/search?q=web.whatsapp.com")
        video = moment(app="WhatsApp", kind="chat", exe="brave.exe",
                       title="WhatsApp tips - YouTube - Brave",
                       url="https://www.youtube.com/watch?v=abc#web.whatsapp.com")
        lookalike = moment(app="WhatsApp", exe="brave.exe", url="https://web.whatsapp.com.evil.example/")
        for m in (article, search, video, lookalike):
            self.assertFalse(chatadvice.is_whatsapp(m))
            self.assertEqual(self.go(m), "not whatsapp")
        self.assertEqual(self.claude.calls, [])
        self.assertTrue(chatadvice.is_whatsapp(moment()))
        self.assertTrue(chatadvice.is_whatsapp(moment(exe="whatsapp.exe", title="WhatsApp")))
        self.assertTrue(chatadvice.is_whatsapp(moment(exe="whatsapp.root.exe", title="WhatsApp")))
        self.assertFalse(chatadvice.is_whatsapp(moment(url=None)))   # a browser with no address

    def test_a_moment_with_no_window_is_refused(self):
        self.assertEqual(self.go(moment(exe="whatsapp.exe", window=None)), "not whatsapp")
        m = moment()
        m.window = None
        self.assertEqual(self.ca._offer(m), "not whatsapp")
        # The window check itself: whatever is_whatsapp says, no window never passes.
        self.assertNotIn(self.ca._offer(m), ("queued", "check", "card"))

    def test_on_without_verified_behaves_as_check(self):
        # M4: "on" alone counts only: no paid call, no card, whatever the screen holds.
        self.cfg["better_prompt"]["whatsapp_verified"] = False
        self.ca = self.make()
        self.assertEqual(self.ca.mode, "on")
        self.assertFalse(self.ca.acting)
        with self.assertLogs("secondbrain.chatadvice", level="INFO") as lg:
            self.assertEqual(self.go(), "check")
        self.assertNotIn("thursday", "\n".join(lg.output))
        self.assertEqual((self.claude.calls, self.cards, self.rows()), ([], [], []))
        self.assertIs(config.DEFAULTS["better_prompt"]["whatsapp_verified"], False)
        self.cfg["better_prompt"]["whatsapp_verified"] = True
        self.ca = self.make()
        self.assertEqual(self.go(), "card")

    def test_one_card_per_draft_through_ocr_wobble_and_many_lines(self):
        words = DRAFT.split()
        rows = [" ".join(words[i:i + 2]) for i in range(0, len(words), 2)]
        self.assertGreater(len(rows), 6)
        self.assertEqual(self.go(moment(screen(tuple(rows)))), "card")
        # The same draft read again with a misread letter and one more word typed.
        wobbly = list(rows)
        wobbly[0] = wobbly[0].replace("can", "cen")
        wobbly[-1] += " ok"
        self.now[0] += 500
        self.assertEqual(self.go(moment(screen(tuple(wobbly)))), "unchanged")
        self.assertEqual(len(self.claude.calls), 1)
        # The box is seen empty (sent): the next draft is new.
        self.assertEqual(self.ca.offer(moment(screen(("Type a message",)))), "no draft")
        self.now[0] += 1000
        nxt = moment(screen(("please send me the final slides for the pitch before the call "
                             "starts tonight",)))
        self.assertEqual(self.go(nxt), "card")

    def test_a_secret_like_draft_is_refused_with_a_reason_word_only(self):
        for text in ("my otp is 482913 please forward it to the bank person right now",
                     "my aadhaar is 1234 5678 9012 and please update the address on it",
                     "my net banking password is hunter2 please log in and check the balance",
                     "the upi pin for the account is 4821 so you can approve the payment",
                     "my pan is ABCDE1234F and the passport number is K1234567 for the form"):
            self.assertEqual(self.go(moment(screen((text,)))), "sensitive", text)
        self.assertEqual((self.claude.calls, self.rows()), ([], []))

    def test_the_desktop_app_counts(self):
        self.assertEqual(self.go(moment(app="WhatsApp", exe="whatsapp.root.exe",
                                        title="WhatsApp")), "card")

    def test_only_a_settled_screen_while_he_is_typing_recently(self):
        self.assertEqual(self.go(moment(reason="busy")), "still typing")
        self.assertEqual(self.go(moment(idle=60.0)), "not typing")
        self.assertEqual(self.go(moment(idle=None)), "not typing")
        self.assertEqual(self.go(moment(reason="new window")), "card")

    def test_short_long_and_no_draft(self):
        self.assertEqual(self.go(moment(screen(("ok see you at five",)))), "short")
        self.assertEqual(self.go(moment(screen(()))), "no draft")
        self.cfg["better_prompt"]["chat_max_words"] = 12
        self.ca = self.make()
        self.assertEqual(self.go(), "long")
        self.assertEqual(self.claude.calls, [])

    def test_a_secret_in_the_draft_is_never_sent(self):
        m = moment(screen(("my card number is 4111 1111 1111 1111 please pay the bill today",)))
        self.assertEqual(self.go(m), "sensitive")
        self.assertEqual(self.claude.calls, [])

    def test_the_block_list_runs_on_the_window(self):
        m = moment(title="Incognito - WhatsApp - Brave")
        self.assertEqual(self.go(m), "blocked")

    def test_never_twice_for_one_draft_even_as_it_grows(self):
        self.assertEqual(self.go(), "card")
        self.now[0] += 500
        self.assertEqual(self.go(), "unchanged")
        longer = DRAFT + " and please confirm by tonight"
        self.assertEqual(self.go(moment(screen((longer,)))), "unchanged")
        self.assertEqual(len(self.claude.calls), 1)

    def test_keep_and_failure_are_not_asked_again_for_the_same_draft(self):
        self.claude.reply = "KEEP"
        self.assertEqual(self.go(), "keep")
        self.now[0] += 500
        self.assertEqual(self.go(), "unchanged")
        self.assertEqual((self.cards, len(self.claude.calls), len(self.rows())), ([], 1, 1))

    def test_an_answer_with_a_secret_is_dropped(self):
        self.claude.reply = ("FIXES:\n- x\nBETTER:\nPay with card 4111 1111 1111 1111 today ok")
        self.assertEqual(self.go(), "failed")
        self.assertEqual(self.cards, [])

    def test_limits_gap_hour_rate_cap_pause(self):
        self.assertEqual(self.go(), "card")
        other = moment(screen(("please send me the final slides for the pitch before the call "
                               "starts tonight",)))
        self.now[0] += 30
        self.assertEqual(self.go(other), "gap")             # under card_gap_s (90)
        self.now[0] += 70
        self.assertEqual(self.go(other), "rate")            # under chat_gap_s (120)
        self.now[0] += 30
        self.assertEqual(self.go(other), "card")
        self.paused[0] = True
        self.assertEqual(self.go(), "paused")
        self.paused[0] = False
        self.ledger.daily_cap_inr = 0.0001
        self.ledger.record({"input_tokens": 100000, "output_tokens": 10000},
                           "claude-haiku-5-5", "card")
        self.now[0] += 1000
        third = moment(screen(("could you check the numbers in the third tab of the model "
                               "and tell me if the margins look right",)))
        self.assertEqual(self.go(third), "cap")

    def test_hourly_limit(self):
        self.cfg["better_prompt"]["max_per_hour"] = 1
        self.cfg["better_prompt"]["chat_gap_s"] = 0.0
        self.ca = self.make()
        self.assertEqual(self.go(), "card")
        self.now[0] += 200
        other = moment(screen(("please send me the final slides for the pitch before the call "
                               "starts tonight",)))
        self.assertEqual(self.go(other), "hourly")

    def test_keep_counts_as_a_paid_call_for_the_limits(self):
        self.claude.reply = "KEEP"
        self.cfg["better_prompt"]["max_per_hour"] = 1
        self.cfg["better_prompt"]["chat_gap_s"] = 0.0
        self.ca = self.make()
        self.assertEqual(self.go(), "keep")                 # no card, but a paid call
        self.now[0] += 200
        other = moment(screen(("please send me the final slides for the pitch before the call "
                               "starts tonight",)))
        self.assertEqual(self.go(other), "hourly")
        self.assertEqual(len(self.claude.calls), 1)

    def test_zero_per_hour_means_none(self):
        self.cfg["better_prompt"]["max_per_hour"] = 0
        self.ca = self.make()
        self.assertEqual(self.go(), "hourly")
        self.assertEqual(self.claude.calls, [])
        lim = advice.Limits(card_gap_s=0, per_hour=0)
        self.assertEqual(lim.blocked(0), "hourly")

    def test_claude_and_whatsapp_share_one_hourly_limit(self):
        shared = advice.Limits(card_gap_s=0, per_hour=1)
        self.cfg["better_prompt"]["chat_gap_s"] = 0.0
        self.ca = ChatAdvice(self.cfg, client=self.claude, ledger=self.ledger, privacy=Privacy(),
                             emit_card=self.cards.append, clock=lambda: self.now[0],
                             limits=shared)
        shared.record(self.now[0] - 10)             # the Claude path just made a paid call
        self.assertEqual(self.go(), "hourly")
        self.assertEqual(self.claude.calls, [])

    def test_a_refused_key_stops_it(self):
        import anthropic
        import httpx2 as httpx
        req = httpx.Request("POST", "http://x")
        self.claude.error = anthropic.AuthenticationError(
            "no", response=httpx.Response(401, request=req), body=None)
        self.assertEqual(self.go(), "failed")
        self.assertEqual(self.go(), "off")

    def test_the_thread_makes_a_card(self):
        import time
        self.ca.start()
        self.ca.offer(moment())
        for _ in range(60):
            if self.cards:
                break
            time.sleep(0.05)
        self.ca.stop()
        self.ca.join(timeout=3)
        self.assertEqual(len(self.cards), 1)


class WatcherHook(unittest.TestCase):
    def test_the_hook_gets_the_moment_only_after_the_secrets_check(self):
        from tests.test_watcher_gate import ARTICLE, Harness, result
        h = Harness()
        try:
            got = []
            h.w.on_text = got.append
            h.tick()
            self.assertEqual(len(got), 1)
            self.assertEqual(got[0].reason, "new window")
            self.assertEqual(len(got[0].lines), 12)
            self.assertEqual(got[0].size, (1280, 720))
            self.assertAlmostEqual(got[0].idle, 0.2)
            h.screen = __import__("tests.test_watcher_gate", fromlist=["drawn"]).drawn(2)
            h.text = result(ARTICLE + ["Card 4111 1111 1111 1111 exp 09/29"])
            h.tick(3)
            self.assertEqual(len(got), 1)              # a secret on screen: nothing handed on
        finally:
            h.close()

    def test_a_failing_helper_never_stops_the_look(self):
        from tests.test_watcher_gate import Harness
        h = Harness()
        try:
            def boom(m):
                raise RuntimeError("x")
            h.w.on_text = boom
            h.tick()
            self.assertEqual(len(h.looks), 1)
        finally:
            h.close()


if __name__ == "__main__":
    unittest.main()
