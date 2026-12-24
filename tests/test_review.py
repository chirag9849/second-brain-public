"""The activity journal and the day and week review. Temp folders only, a fake Claude, no
real screen, no network. Qt runs offscreen for the two panel checks."""
import json
import logging
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from secondbrain import config, journal, review  # noqa: E402
from secondbrain.privacy import Privacy  # noqa: E402
from secondbrain.spend import Ledger  # noqa: E402

import test_brain as tb  # noqa: E402  (its fake Claude and Brain set-up, not its tests)

CARD_NUMBER = "4111 1111 1111 1111"
DASHES = (chr(0x2014), chr(0x2013))
DAY = 86400


def setUpModule():
    logging.disable(logging.CRITICAL)


def tearDownModule():
    logging.disable(logging.NOTSET)


def write_lines(path: Path, lines: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for line in lines:
            f.write(json.dumps(line) + "\n")


def look(ts, app="Excel", activity="working", what="Building the revenue tab of a DCF",
         topic="Unsorted", article=False, title="", keywords=()):
    return {"ts": ts, "type": "look", "screen": 2, "app": app, "activity": activity,
            "topic": topic, "what": what, "article": article, "title": title,
            "keywords": list(keywords)}


def ev(ts, typ, **fields):
    return dict({"ts": ts, "type": typ}, **fields)


def t_text(ts):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


class FakeBus:
    def __init__(self):
        self.cards, self.statuses, self.spends = [], [], []
        self.card = SimpleNamespace(emit=self.cards.append)
        self.status = SimpleNamespace(emit=lambda s, t: self.statuses.append((s, t)))
        self.spend = SimpleNamespace(emit=self.spends.append)


class FakeClient:
    """Answers the review call. `answers` holds dicts (the JSON) or Exceptions."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls.append(kw)
        item = self.answers.pop(0)
        if isinstance(item, Exception):
            raise item
        return SimpleNamespace(
            usage={"input_tokens": 900, "output_tokens": 120}, stop_reason="end_turn",
            model=kw["model"],
            content=[SimpleNamespace(type="text", text=json.dumps(item))])


GOOD = {"lines": ["You pushed the **revenue tab** of the DCF forward",
                  "Read about **terminal growth** and saved it"],
        "question": "Will you cap terminal growth at GDP in C4?"}


# --- the journal ---

class JournalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_lines_round_trip_and_read_by_window(self):
        now = [1_800_000_000.0]
        j = journal.Journal(self.dir / "journal.jsonl", clock=lambda: now[0])
        j.add("app", event="start")
        now[0] += 100
        j.add("card", id="a", kind="fix", headline="X")
        got = j.read()
        self.assertEqual([e["type"] for e in got], ["app", "card"])
        self.assertEqual(got[0]["t"], t_text(1_800_000_000.0))
        self.assertEqual([e["type"] for e in j.read(start=1_800_000_050.0)], ["card"])
        self.assertEqual(j.read(end=1_800_000_050.0)[0]["event"], "start")

    def test_thirty_day_trim(self):
        now = [1_800_000_000.0]
        path = self.dir / "journal.jsonl"
        write_lines(path, [ev(now[0] - 40 * DAY, "app", event="old"),
                           ev(now[0] - 31 * DAY, "app", event="old"),
                           ev(now[0] - 29 * DAY, "app", event="kept")])
        with open(path, "a", encoding="utf-8") as f:
            f.write("not json\n")
        j = journal.Journal(path, clock=lambda: now[0])
        j.add("app", event="new")           # the first write of a day trims the file
        self.assertEqual([e["event"] for e in j.read()], ["kept", "new"])
        self.assertNotIn("not json", path.read_text(encoding="utf-8"))
        # Two days later the 29-day line is past 30 days and goes.
        now[0] += 2 * DAY
        self.assertEqual(j.trim(), 1)
        self.assertEqual([e["event"] for e in j.read()], ["new"])
        self.assertEqual(j.trim(), 0)

    def test_keep_days_is_a_setting(self):
        now = [1_800_000_000.0]
        path = self.dir / "journal.jsonl"
        write_lines(path, [ev(now[0] - 10 * DAY, "app", event="ten days")])
        j = journal.Journal(path, keep_days=7, clock=lambda: now[0])
        self.assertEqual(j.trim(), 1)
        self.assertEqual(config.DEFAULTS["review"]["keep_days"], 30)

    def test_many_threads_write_whole_lines(self):
        j = journal.Journal(self.dir / "journal.jsonl")

        def work(n):
            for i in range(150):
                j.add("look", app=f"App {n}", what="x" * 150, i=i)

        threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        raw = (self.dir / "journal.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(raw), 1200)
        for line in raw:
            json.loads(line)                # every line whole

    def test_for_dir_shares_one_journal_per_file(self):
        a = journal.for_dir(self.dir, keep_days=12)
        b = journal.for_dir(self.dir)
        self.assertIs(a, b)
        self.assertEqual(b.keep_days, 12)

    def test_a_look_line_is_text_only(self):
        ob = tb.obs(title="Secret plan.xlsx - Excel")
        journal.from_look(self.dir, ob, tb.see(visible_text="SCREEN WORDS here",
                                                 keywords=["WACC", "beta"]), screen=2,
                          privacy=Privacy())
        line = journal.for_dir(self.dir).read()[0]
        raw = json.dumps(line)
        self.assertNotIn("Secret plan", raw)            # no window title
        self.assertNotIn("SCREEN WORDS", raw)           # no screen text
        self.assertEqual((line["type"], line["screen"], line["app"], line["activity"]),
                         ("look", 2, "Excel", "working"))
        self.assertEqual(line["what"], "Building a DCF in Excel")
        self.assertEqual(line["keywords"], ["WACC", "beta"])
        self.assertEqual(line["title"], "")              # not an article

    def test_article_title_only_for_articles(self):
        journal.from_look(self.dir, tb.page(), tb.see(activity="reading", is_article=True,
                                                      article_title="Why growth matters"))
        line = journal.for_dir(self.dir).read()[0]
        self.assertTrue(line["article"])
        self.assertEqual(line["title"], "Why growth matters")

    def test_sensitive_or_private_looks_write_nothing(self):
        journal.from_look(self.dir, tb.obs(), tb.see(sensitive=True))
        journal.from_look(self.dir, tb.obs(), tb.see(what="Typing card " + CARD_NUMBER),
                          privacy=Privacy())
        journal.from_look(None, tb.obs(), tb.see())
        self.assertFalse((self.dir / "journal.jsonl").exists())

    def test_card_and_saved_lines(self):
        self.assertNotIn("headline", journal.card_line(
            {"id": "h", "kind": "heard", "headline": "what he said"}))
        self.assertNotIn("headline", journal.card_line(
            {"id": "s", "kind": "search", "headline": "2 matches for his words"}))
        self.assertEqual(journal.card_line({"id": "f", "kind": "fix", "headline": "H"})
                         ["headline"], "H")
        s = journal.saved_line({"id": "1", "kind": "saved", "headline": "Title A",
                                "where": "Markets and investing (read from your screen)"})
        self.assertEqual((s["title"], s["topic"], s["reread"]),
                         ("Title A", "Markets and investing", False))
        s = journal.saved_line({"id": "2", "kind": "saved",
                                "headline": "You've read this before: Title B",
                                "where": "AI and agents, first read 2026-11-01"})
        self.assertEqual((s["title"], s["topic"], s["reread"]), ("Title B", "AI and agents", True))
        self.assertIsNone(journal.saved_line({"kind": "fix"}))


class BrainJournalTest(unittest.TestCase):
    """The one hook in brain.py: a look reaches the journal only after every check."""
    setUp = tb.BrainTest.setUp
    tearDown = tb.BrainTest.tearDown
    make_brain = tb.BrainTest.make_brain

    def lines(self):
        return journal.for_dir(self.root / "data").read()

    def test_an_accepted_look_writes_one_line(self):
        self.screen[0] = 2
        self.claude.queues["look"].append(tb.reply(tb.see(keywords=["WACC"])))
        self.brain.process(tb.obs())
        got = [e for e in self.lines() if e["type"] == "look"]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["app"], "Excel")

    def test_a_look_line_carries_the_screen_number(self):
        # Brain._screen_of (2026-11-20): the journal line says which screen the look
        # was on, and Windows is asked once per look even when a card also needs it.
        self.screen[0] = 2
        self.claude.queues["look"].append(tb.reply(tb.see(keywords=["WACC"])))
        self.brain.process(tb.obs(monitor=7))
        self.screen[0] = 3
        self.claude.queues["look"].append(tb.reply(tb.see(keywords=["beta"])))
        self.brain.process(tb.obs(monitor=9))
        got = [e for e in self.lines() if e["type"] == "look"]
        self.assertEqual([e["screen"] for e in got], [2, 3])
        self.assertEqual(self.monitors.count(7), 1)
        self.assertEqual(self.monitors.count(9), 1)

    def test_blocked_looks_never_reach_the_journal(self):
        self.claude.queues["look"].append(tb.reply(tb.see(sensitive=True)))
        self.brain.process(tb.obs())
        self.claude.queues["look"].append(tb.reply(tb.see(
            visible_text="Card " + CARD_NUMBER)))
        self.brain.process(tb.obs())
        self.assertEqual(self.lines(), [])


# --- counting ---

class ComputeTest(unittest.TestCase):
    def setUp(self):
        self.cfg = config.load(Path("does-not-exist.toml"))
        self.t0 = 1_800_000_000.0

    def test_a_look_counts_until_the_next_a_pause_or_the_cap(self):
        t = self.t0
        entries = [look(t), look(t + 60), ev(t + 90, "app", event="pause"), look(t + 4000)]
        segs = review.segments(entries, end=t + 10_000, cap_s=300)
        self.assertEqual([round(d) for _, d, _ in segs], [60, 30, 300])

    def test_focus_block_survives_a_short_detour_not_a_long_one(self):
        t = self.t0
        entries = [look(t + i * 60) for i in range(20)]
        entries.append(look(t + 20 * 60, app="WhatsApp", activity="chatting"))
        entries += [look(t + (21 + i) * 60) for i in range(15)]
        entries += [look(t + (36 + i) * 60, app="Brave", activity="browsing")
                    for i in range(5)]
        entries += [look(t + (41 + i) * 60) for i in range(30)]
        segs = review.segments(entries, end=t + 71 * 60, cap_s=300)
        blocks = review.focus_blocks(segs, grace_s=120, min_s=25 * 60)
        self.assertEqual([round(b.secs / 60) for b in blocks], [35, 30])
        self.assertEqual(blocks[0].app, "Excel")

    def test_an_absence_ends_a_block(self):
        t = self.t0
        entries = [look(t + i * 60) for i in range(20)] + \
                  [look(t + 3600 + i * 60) for i in range(20)]
        segs = review.segments(entries, end=t + 7200, cap_s=300)
        blocks = review.focus_blocks(segs, grace_s=120, min_s=10 * 60)
        self.assertEqual(len(blocks), 2)

    def test_open_loops(self):
        t = self.t0
        entries = [ev(t, "card", id="a", kind="fix", headline="Kept and open"),
                   ev(t, "card", id="b", kind="check", headline="Kept then done"),
                   ev(t, "card", id="c", kind="check", headline="Kept then removed"),
                   ev(t, "card", id="d", kind="check", headline="Kept then un-kept"),
                   ev(t, "card", id="e", kind="check", headline="Never kept"),
                   ev(t + 1, "kept", id="a", on=True), ev(t + 1, "kept", id="b", on=True),
                   ev(t + 1, "kept", id="c", on=True), ev(t + 1, "kept", id="d", on=True),
                   ev(t + 2, "action", id="b", verdict="implemented"),
                   ev(t + 2, "removed", ids=["c"], how="removed"),
                   ev(t + 2, "kept", id="d", on=False)]
        self.assertEqual(review.open_loops(entries), ["Kept and open"])
        entries.append(ev(t + 3, "action", id="b", verdict="undone"))
        self.assertEqual(sorted(review.open_loops(entries)), ["Kept and open", "Kept then done"])

    def test_fmt_dur(self):
        self.assertEqual(review.fmt_dur(20), "under 1 min")
        self.assertEqual(review.fmt_dur(47 * 60), "47 min")
        self.assertEqual(review.fmt_dur(125 * 60), "2 h 05 min")
        self.assertEqual(review.fmt_dur(120 * 60), "2 h")

    def test_day_starts_at_four(self):
        start = review.day_start(self.t0, 4)
        self.assertEqual((start.hour, start.minute), (4, 0))
        late = start + timedelta(hours=22)          # 2 am the next morning: still this day
        self.assertEqual(review.day_start(late.timestamp(), 4), start)


# --- the review, end to end with a fake app ---

class ReviewBase(unittest.TestCase):
    """A fake app in a temp folder, and a day of journal lines to review."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cfg = config.load(Path("does-not-exist.toml"))
        self.today = review.day_start(time.time(), 4)
        self.T = self.today.timestamp()
        self.now = self.T + 14 * 3600                    # 6 pm on the review day
        self.bus = FakeBus()
        self.client = FakeClient(GOOD)
        self.ledger = Ledger(self.dir / "spend.jsonl", daily_cap_inr=200)
        self.app = SimpleNamespace(
            cfg=self.cfg, bus=self.bus, paused=False, ledger=self.ledger,
            brain=SimpleNamespace(client=self.client, _off=False), privacy=Privacy(),
            data_dir=self.dir, _restore_status=lambda: None)

    def tearDown(self):
        self.tmp.cleanup()

    def jpath(self):
        return self.dir / journal.FILE_NAME

    def a_day(self, T):
        """09:00 to 09:50 in Excel with a one-minute WhatsApp detour; 10:00 reading in
        Brave, then a pause; cards, a keep, a save, a re-read."""
        h9 = T + 5 * 3600
        lines = []
        for i in range(50):
            if i == 20:
                lines.append(look(h9 + i * 60, app="WhatsApp", activity="chatting",
                                  what="Chatting with a friend"))
            else:
                lines.append(look(h9 + i * 60, keywords=["WACC", "revenue"]))
        h10 = T + 6 * 3600
        for i in range(3):
            lines.append(look(h10 + i * 120, app="Brave", activity="reading",
                              what="Reading about terminal growth in a DCF",
                              topic="Valuation and corporate finance", article=True,
                              title="Why terminal growth matters",
                              keywords=["terminal growth", "WACC"]))
        lines.append(ev(h10 + 400, "app", event="pause"))
        lines += [ev(h9 + 100, "card", id="c1", kind="fix", app="Excel",
                     headline="Terminal growth is above GDP growth"),
                  ev(h9 + 200, "kept", id="c1", on=True),
                  ev(h9 + 300, "card", id="c2", kind="check", app="Excel", headline="Check C9"),
                  ev(h9 + 400, "action", id="c2", kind="check", verdict="implemented"),
                  ev(h9 + 450, "card", id="h1", kind="heard"),
                  ev(h10, "card", id="s1", kind="saved", headline="Why terminal growth matters"),
                  ev(h10, "saved", id="s1", title="Why terminal growth matters",
                     topic="Valuation and corporate finance", reread=False),
                  ev(h10 + 10, "saved", id="s2", title="Why terminal growth matters",
                     topic="Valuation and corporate finance", reread=False),
                  ev(h10 + 20, "saved", id="s3", title="Old piece on margins",
                     topic="Companies and strategy", reread=True)]
        write_lines(self.jpath(), lines)
        write_lines(self.dir / "feedback.jsonl", [
            {"t": t_text(h9 + 400), "verdict": "implemented", "kind": "check"},
            {"t": t_text(h9 + 500), "verdict": "useful", "kind": "fix"},
            {"t": t_text(h9 + 600), "verdict": "removed", "kind": "check"},
            {"t": t_text(T - 3 * 3600), "verdict": "useful", "kind": "fix"}])   # the day before
        write_lines(self.dir / "spend.jsonl", [
            {"t": t_text(h9), "ts": h9, "usd": 0.05, "purpose": "look"},
            {"t": t_text(T - 3 * 3600), "ts": T - 3 * 3600, "usd": 1.0, "purpose": "look"}])

    def all_text(self, cards):
        return json.dumps(cards, ensure_ascii=False)


class ReviewRunTest(ReviewBase):
    def test_day_numbers(self):
        self.a_day(self.T)
        st = review.gather(self.app, "day", self.now)
        apps = dict(st.by_app)
        # The last Excel look before an 11-minute gap counts the 5-minute cap: 48 + 5.
        self.assertEqual(apps["Excel"], 53 * 60)
        self.assertEqual(apps["WhatsApp"], 60)
        self.assertEqual(apps["Brave"], 400)            # 2 min + 2 min + 2:40 to the pause
        self.assertEqual(round(st.active_s), 3640)
        self.assertEqual(len(st.blocks), 1)
        self.assertEqual((st.blocks[0].app, st.blocks[0].secs), ("Excel", 53 * 60))
        self.assertEqual(st.saved, [("Why terminal growth matters",
                                     "Valuation and corporate finance")])
        self.assertEqual(st.reread, ["Old piece on margins"])
        self.assertEqual(st.cards, 2)                        # suggestions only
        self.assertEqual(st.verdicts["implemented"], 1)
        self.assertEqual(st.verdicts["useful"], 1)           # not the day before's
        self.assertAlmostEqual(st.spend_inr, 0.05 * 88)
        self.assertEqual(st.loops, ["Terminal growth is above GDP growth"])

    def test_day_review_two_cards_and_one_cheap_text_call(self):
        self.a_day(self.T)
        cards = review.run(self.app, "day", now=self.now)
        self.assertEqual(len(cards), 2)
        self.assertEqual([c["kind"] for c in self.bus.cards], ["review", "review"])
        nums, summ = cards
        self.assertTrue(nums["headline"].startswith("Your day: 1 h 01 min active"))
        self.assertIn("1 focus block", nums["headline"])
        text = "\n".join(nums["points"])
        self.assertIn("Most time: **Excel** 53 min", text)
        self.assertIn("**1 focus block**, longest **53 min** in Excel", text)
        self.assertIn("Saved **1 article**: Valuation and corporate finance 1; 1 read again",
                      text)
        self.assertIn("**2 suggestions**: 1 done, 1 useful, 1 removed", text)
        self.assertIn("**1 kept card** not acted on yet", text)
        self.assertIn("Spent **Rs 4.40** on Claude", text)
        self.assertEqual(summ["headline"], "What today added up to")
        self.assertEqual(summ["points"][:2], GOOD["lines"])
        self.assertEqual(summ["points"][-1],
                         "**For tomorrow:** Will you cap terminal growth at GDP in C4?")
        # One call: text only, the writing model, no thinking, recorded in the ledger.
        self.assertEqual(len(self.client.calls), 1)
        kw = self.client.calls[0]
        self.assertEqual(kw["model"], self.cfg.models.write)
        self.assertEqual(kw["thinking"], {"type": "disabled"})
        content = kw["messages"][0]["content"]
        self.assertEqual([b["type"] for b in content], ["text"])
        self.assertIn("Building the revenue tab of a DCF", content[0]["text"])
        self.assertIn("Terminal growth is above GDP growth", content[0]["text"])
        self.assertEqual(self.ledger.by_purpose_today().keys(), {"review"})
        # Recorded, so the start-of-day offer won't repeat it.
        done = [e for e in journal.for_dir(self.dir).read() if e["type"] == "review"]
        self.assertEqual(done[-1]["day"], self.today.strftime("%Y-%m-%d"))
        for d in DASHES:
            self.assertNotIn(d, self.all_text(cards))

    def test_no_paid_call_when_capped(self):
        self.a_day(self.T)
        self.ledger.daily_cap_inr = 0.001
        self.ledger.record({"input_tokens": 100000, "output_tokens": 0},
                           "claude-haiku-5-5", "look")
        cards = review.run(self.app, "day", now=self.now)
        self.assertEqual(self.client.calls, [])
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["points"][-1],
                         "No written summary: today's spending cap is reached.")

    def test_no_paid_call_when_paused_or_brain_off(self):
        self.a_day(self.T)
        self.app.paused = True
        cards = review.run(self.app, "day", now=self.now)
        self.assertIn("paused", cards[0]["points"][-1])
        self.app.paused = False
        self.app.brain = None
        cards = review.run(self.app, "day", now=self.now)
        self.assertIn("isn't talking to Claude", cards[0]["points"][-1])
        self.app.brain = SimpleNamespace(client=self.client, _off=True)
        review.run(self.app, "day", now=self.now)
        self.assertEqual(self.client.calls, [])

    def test_summary_can_be_switched_off(self):
        self.a_day(self.T)
        self.cfg["review"]["write_summary"] = False
        cards = review.run(self.app, "day", now=self.now)
        self.assertEqual((len(cards), self.client.calls), (1, []))
        self.assertTrue(cards[0]["points"][-1].startswith("Spent"))   # no reason line

    def test_an_empty_day_costs_nothing(self):
        cards = review.run(self.app, "day", now=self.now)
        self.assertEqual(self.client.calls, [])
        self.assertEqual(cards[0]["headline"], "Your day so far")
        self.assertIn("Nothing was recorded", cards[0]["points"][0])

    def test_too_little_for_a_call(self):
        write_lines(self.jpath(), [look(self.T + 3600), look(self.T + 3660)])
        cards = review.run(self.app, "day", now=self.now)
        self.assertEqual(self.client.calls, [])
        self.assertEqual(cards[0]["points"][-1], "Too little was recorded for a written summary.")

    def test_a_failed_call_still_shows_the_numbers(self):
        self.a_day(self.T)
        self.client.answers = [RuntimeError("connection reset")]
        cards = review.run(self.app, "day", now=self.now)
        self.assertEqual(len(cards), 1)
        self.assertIn("the numbers stand", cards[0]["points"][-1])

    def test_a_model_that_refuses_thinking_off_is_asked_again(self):
        self.a_day(self.T)
        self.client.answers = [RuntimeError("thinking: disabled is not supported"), GOOD]
        cards = review.run(self.app, "day", now=self.now)
        self.assertEqual(len(cards), 2)
        self.assertNotIn("thinking", self.client.calls[1])
        self.assertGreater(self.client.calls[1]["max_tokens"], self.client.calls[0]["max_tokens"])

    def test_model_dashes_and_extra_lines_are_cleaned(self):
        self.a_day(self.T)
        self.client.answers = [{"lines": ["A " + DASHES[0] + " b", "c " + DASHES[1] + " d",
                                          "three", "four"], "question": "Why?"}]
        cards = review.run(self.app, "day", now=self.now)
        self.assertEqual(cards[1]["points"][:3], ["A , b", "c - d", "three"])
        for d in DASHES:
            self.assertNotIn(d, self.all_text(cards))

    def test_week_review(self):
        self.a_day(self.T)
        self.a_day(self.T - 2 * DAY)        # two days ago too
        write_lines(self.jpath(), [ev(self.T - 9 * DAY, "card", id="old", kind="fix",
                                      headline="Too old for this week"),
                                   look(self.T - 9 * DAY)])
        cards = review.run(self.app, "week", now=self.now)
        nums, summ = cards
        self.assertTrue(nums["headline"].startswith("Your week: 2 h 01 min active over 2 days"))
        self.assertTrue(nums["where"].startswith("Week in review"))
        text = "\n".join(nums["points"])
        self.assertIn("Active on **2 of 7 days**", text)
        self.assertIn("Read most about **Valuation and corporate finance**", text)
        self.assertIn("Came up again and again: **WACC**", text)
        self.assertIn("Still open: Terminal growth is above GDP growth", text)
        self.assertNotIn("Too old", text)
        self.assertEqual(summ["headline"], "What the week added up to")
        self.assertTrue(summ["points"][-1].startswith("**For next week:**"))
        sent = self.client.calls[0]["messages"][0]["content"][0]["text"]
        self.assertIn("Review of the week", sent)
        self.assertIn("By day:", sent)

    def test_start_runs_on_its_own_thread(self):
        self.a_day(self.T)
        review.start(self.app, "week please")
        for _ in range(100):
            if review._busy.acquire(blocking=False):
                review._busy.release()
                if self.bus.cards:
                    break
            time.sleep(0.02)
        self.assertTrue(self.bus.cards)
        self.assertTrue(self.bus.cards[0]["where"].startswith("Week in review"))


class OfferTest(ReviewBase):
    """The last day's numbers, once, folded, at the first start of a new day. Free."""

    def test_offered_once_folded_and_free(self):
        self.a_day(self.T - DAY)
        card = review.offer_last_day(self.app, now=self.now)
        self.assertIsNotNone(card)
        self.assertTrue(card["folded"])
        self.assertTrue(card["headline"].startswith("Your last day, "))
        self.assertEqual(self.client.calls, [])
        self.assertIsNone(review.offer_last_day(self.app, now=self.now + 60))
        self.assertEqual(len(self.bus.cards), 1)

    def test_not_offered_when_already_reviewed_or_switched_off(self):
        self.a_day(self.T - DAY)
        review.run(self.app, "day", now=self.T - DAY + 14 * 3600)
        self.bus.cards.clear()
        self.assertIsNone(review.offer_last_day(self.app, now=self.now))
        self.cfg["review"]["offer_last_day"] = False
        self.assertIsNone(review.offer_last_day(self.app, now=self.now + 2 * DAY))

    def test_nothing_to_offer(self):
        self.assertIsNone(review.offer_last_day(self.app, now=self.now))
        self.a_day(self.T)                  # only today
        self.assertIsNone(review.offer_last_day(self.app, now=self.now))


class ControllerHooksTest(unittest.TestCase):
    """The journal calls in app.py, run as the Controller's own methods on a stand-in
    (no window, no Windows calls, nothing in the real data folder)."""

    def setUp(self):
        from secondbrain.app import Controller
        self.C = Controller
        self.tmp = tempfile.TemporaryDirectory()
        self.j = journal.Journal(Path(self.tmp.name) / "journal.jsonl")
        self.fake = SimpleNamespace(journal=self.j, cards=[], paused=False,
                                    _point_at=lambda card, by_hand: None,
                                    spotlight=SimpleNamespace(card=None))
        self.fake._jot = lambda t, **f: Controller._jot(self.fake, t, **f)
        self.fake._dismiss = lambda card, on: Controller._dismiss(self.fake, card, on)
        self.fake.brain = self.fake.model_check = None    # dismissals: tests/test_dismissed.py

    def tearDown(self):
        self.tmp.cleanup()

    def test_cards_saves_and_removals_are_journalled(self):
        self.C._on_card(self.fake, {"id": "c1", "kind": "fix", "headline": "H", "app": "Excel"})
        self.C._on_card(self.fake, {"id": "s1", "kind": "saved", "headline": "T",
                                    "where": "AI and agents"})
        self.C._on_card(self.fake, {"kind": "note", "headline": "no id, not kept"})
        self.C.on_removed(self.fake, [{"id": "s1", "kind": "saved"}], "removed")
        got = [(e["type"], e.get("kind"), e.get("id") or e.get("ids")) for e in self.j.read()]
        self.assertEqual(got, [("card", "fix", "c1"), ("card", "saved", "s1"),
                               ("saved", None, "s1"), ("removed", None, ["s1"])])

    def test_no_journal_in_demo(self):
        self.fake.journal = None
        self.C._on_card(self.fake, {"id": "c1", "kind": "fix", "headline": "H"})
        self.assertFalse(Path(self.j.path).exists())


def _qt_widgets_missing():
    try:
        import PySide6.QtWidgets  # noqa: F401
    except ImportError as exc:      # e.g. a missing system library (libEGL) on Linux
        return f"Qt widgets can't be loaded here: {exc}"
    return ""


@unittest.skipIf(_qt_widgets_missing(), _qt_widgets_missing())
class PanelBitsTest(unittest.TestCase):
    """The REVIEW colour, a card that arrives folded, and the keep signal."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt = QApplication.instance() or QApplication([])

    def test_review_kind_folded_card_and_keep_signal(self):
        from secondbrain.panel import KINDS, Bus, Panel
        self.assertEqual(KINDS["review"][0], "REVIEW")
        self.assertEqual(len({c for _, c in KINDS.values()}), len(KINDS))  # its own colour
        panel = Panel(config.load(Path("does-not-exist.toml")), Bus())
        kept = []
        panel.kept.connect(lambda c, on: kept.append((c["id"], on)))
        panel.add_card({"id": "r1", "kind": "review", "headline": "Your last day",
                        "points": ["**1 h** active"], "folded": True})
        card = panel._order[-1]
        self.assertTrue(card.folded)
        card.toggle_keep()
        card.toggle_keep()
        self.assertEqual(kept, [("r1", True), ("r1", False)])
        self.assertLess(panel.minimumSizeHint().width(), int(panel.cfg.panel.width))
        panel.deleteLater()
        self.qt.processEvents()


if __name__ == "__main__":
    unittest.main()
