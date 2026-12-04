"""Dismissed cards stay gone across restarts ("I told you after a
restart, the card I dismissed stays gone"). The store, the brain's card gate, the Excel
model check, the app's X / Clear / Bring back routing and the undo step. Fake Claude,
fake workbooks, temp folders only: nothing touches vault\\ or data\\."""
import json
import logging
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from secondbrain import config, dismissed, modelcheck, reader, recall  # noqa: E402
from secondbrain.brain import Brain  # noqa: E402
from secondbrain.privacy import Privacy  # noqa: E402
from secondbrain.spend import Ledger  # noqa: E402
from secondbrain.store import Vault  # noqa: E402

from test_brain import FakeClaude, card, obs, reply, see  # noqa: E402
from test_modelcheck import L, book_of  # noqa: E402


def setUpModule():
    logging.disable(logging.CRITICAL)


def tearDownModule():
    logging.disable(logging.NOTSET)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / dismissed.CARDS_FILE
        self.now = [1_000_000.0]

    def tearDown(self):
        self.tmp.cleanup()

    def store(self, **kw):
        return dismissed.Store(self.path, clock=lambda: self.now[0], **kw)

    def test_kept_across_a_restart_and_removed(self):
        s = self.store()
        s.add("B12 ignores the WACC tab")
        s.add("  ")                                  # nothing to keep
        self.assertEqual(len(s), 1)
        again = self.store()                         # a restart
        self.assertTrue(again.has("B12 ignores the WACC tab"))
        again.remove("B12 ignores the WACC tab")
        self.assertFalse(self.store().has("B12 ignores the WACC tab"))

    def test_bounded_by_count_and_age(self):
        s = self.store(max_items=3, max_days=10)
        for i in range(5):
            self.now[0] += 1
            s.add(f"card {i}")
        self.assertEqual(sorted(s.keys()), ["card 2", "card 3", "card 4"])
        self.now[0] += 11 * 86400
        self.assertEqual(len(self.store(max_items=3, max_days=10)), 0)

    def test_only_the_key_and_a_time_are_written(self):
        self.store().add("Year 5 growth breaks the fade")
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data, {"version": 1, "items": {"Year 5 growth breaks the fade": 1_000_000.0}})

    def test_a_broken_file_starts_empty(self):
        self.path.write_text("{not json", encoding="utf-8")
        s = self.store()
        self.assertEqual(len(s), 0)
        s.add("x")
        self.assertTrue(self.store().has("x"))

    def test_memory_only_writes_nothing(self):
        s = dismissed.Store(None)
        s.add("x")
        self.assertTrue(s.has("x"))
        self.assertFalse(self.path.exists())


class ForgetTest(unittest.TestCase):
    def test_forget_all_removes_both_files_and_brings_back_x_notes(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            self.assertEqual(dismissed.forget_all(d), [])
            dismissed.Store(d / dismissed.CARDS_FILE).add("a")
            dismissed.Store(d / dismissed.FINDINGS_FILE).add("b")
            from test_recall import day, item
            cfg = {"recall": {"enabled": True, "dismiss_is_final": True}}
            with mock.patch.object(config, "DATA", d):
                r = recall.Recall(d / recall.FILE_NAME, cfg)
                c = recall.card(r.todays([item(1)], day(1)), day(1))
                r.save()
                app = mock.Mock(cfg=cfg, paused=False)
                self.assertEqual(recall.card_removed(app, c, "removed"), ["i1"])
            done = dismissed.forget_all(d)
            self.assertIn(dismissed.CARDS_FILE, done)
            self.assertIn(dismissed.FINDINGS_FILE, done)
            self.assertIn("1 REMEMBER note(s)", done)
            self.assertFalse((d / dismissed.CARDS_FILE).exists())
            items = json.loads((d / recall.FILE_NAME).read_text(encoding="utf-8"))["items"]
            self.assertEqual(items["i1"]["state"], "active")


class BrainGateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = config.load(self.root / "none.toml")
        self.cfg["models"]["write"] = "claude-sonnet-5-5"   # as test_brain: kinds by model
        self.vault = Vault(self.root / "vault", list(self.cfg.vault.topics))
        self.now = [1000.0]
        self.brain = self.make_brain()

    def tearDown(self):
        self.vault.close()
        self.tmp.cleanup()

    def make_brain(self):
        self.cards = []
        self.claude = FakeClaude(self.cfg.models.write)
        rd = SimpleNamespace(
            looks_fetchable=reader.looks_fetchable, normalise_url=reader.normalise_url,
            fetch_article=lambda url, **kw: reader.Article(ok=False, why="x", url=url),
            read_open_workbook=lambda **kw: SimpleNamespace(
                ok=False, why="error: Excel not running", path="", text="",
                kind="workbook", truncated=False))
        b = Brain(self.cfg, client=self.claude, vault=self.vault,
                  ledger=Ledger(self.root / "spend.jsonl", daily_cap_inr=25),
                  privacy=Privacy(), reader=rd, emit_card=self.cards.append,
                  front_hwnd=lambda: 0, screen_number=lambda m: 0,
                  data_dir=self.root / "data", clock=lambda: self.now[0])
        b.cell_box = lambda path, cell, sheet="": None
        return b

    def one_card(self, idea, **over):
        self.brain._shown.clear()
        self.now[0] += 60
        before = len(self.cards)
        self.claude.queues["look"].append(reply(see(idea=idea)))
        self.claude.queues["card"].append(reply(card(**over)))
        self.brain.process(obs())
        return self.cards[-1] if len(self.cards) > before else None

    def test_a_dismissed_card_never_comes_back_after_a_restart(self):
        head = "B12 ignores the WACC tab"
        shown = self.one_card("Something worth a look in C4.", headline=head,
                              points=["B12 is typed in as 10.5%.", "Link it to WACC!C20."])
        self.assertIsNotNone(shown)
        self.brain.dismissed(shown)
        saved = json.loads((self.root / "data" / dismissed.CARDS_FILE).read_text("utf-8"))
        self.assertEqual(list(saved["items"]), [head])               # the headline only
        self.brain = self.make_brain()                                # a restart
        # The same idea: dropped before any card call.
        self.now[0] += 60
        self.claude.queues["look"].append(reply(see(idea=head)))
        self.brain.process(obs())
        self.assertEqual(self.claude.kinds(), ["look"])
        # Another idea that comes back written as the same card: dropped.
        again = self.one_card("Something else in C4.", headline="B12 ignores the WACC tab!",
                              points=["B12 is 10.5% typed in.", "Link it."])
        self.assertIsNone(again)
        # A different card still shows.
        other = self.one_card("Year 5 growth jumps.", headline="Year 5 growth breaks the fade",
                              points=["F7 grows 14% after E7 grew 11%.", "Fade it."])
        self.assertIsNotNone(other)

    def test_bring_back_takes_the_dismissal_back(self):
        c = {"headline": "B12 ignores the WACC tab", "feedback": True}
        self.brain.dismissed(c)
        self.brain.undismissed(c)
        self.assertEqual(len(self.make_brain()._dismissed), 0)


def plan_book(value, path="C:/path/to/Plan.xlsx"):
    rows = [["Plan"], ["Year", 2025, 2026, 2027, 2028, 2029],
            ["Line 0", 100] + [f"={L(c-1)}3*1.01" for c in range(3, 7)]]
    rows[2][4] = value                   # E3: a typed number between formulas
    return book_of({"Plan": rows}, path=path)


class ModelCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / dismissed.FINDINGS_FILE
        self.value = 500
        self.path = "C:/path/to/Plan.xlsx"
        self.t = 0.0

    def tearDown(self):
        self.tmp.cleanup()

    def runner(self):
        sec = dict(config.DEFAULTS["model_check"], enabled=True, min_severity="low")
        return modelcheck.Runner(sec, emit=lambda c: None,
                                 read=lambda *a: plan_book(self.value, self.path),
                                 locate=lambda *a: None, clock=lambda: self.t,
                                 dismissed=dismissed.Store(self.file))

    def heads(self, cards):
        return sorted(c["model_check"]["key"] for c in cards)

    def test_a_dismissed_finding_stays_gone_after_a_restart_until_it_changes(self):
        first = self.runner().run_now()
        self.assertEqual(len(first), 2)
        typed = next(c for c in first if c["model_check"]["severity"] == "high")
        r = self.runner()
        r.dismiss(typed)
        saved = self.file.read_text("utf-8")
        self.assertNotIn("Plan", saved)                     # no workbook name, no cell text
        self.assertNotIn("500", saved.replace("1", ""))
        again = self.runner().run_now()                     # a restart
        self.assertEqual(self.heads(again), self.heads([c for c in first if c is not typed]))
        self.path = "C:/path/to/Other.xlsx"                   # another workbook: shows
        self.assertIn(typed["model_check"]["key"], self.heads(self.runner().run_now()))
        self.path = "C:/path/to/Plan.xlsx"
        self.value = 900                                     # the cell changed: a new finding
        self.assertIn(typed["model_check"]["key"], self.heads(self.runner().run_now()))

    def test_bring_back_takes_it_back(self):
        typed = self.runner().run_now()[0]
        r = self.runner()
        r.dismiss(typed)
        r.undismiss(typed)
        self.assertEqual(len(self.runner().run_now()), 2)

    def test_attach_keeps_findings_in_data(self):
        with mock.patch.object(config, "DATA", Path(self.tmp.name)):
            r = modelcheck.attach({"model_check": {"enabled": True}}, None, lambda c: None)
        self.assertEqual(r.dismissed.path, self.file)


class AppRoutingTest(unittest.TestCase):
    """X counts, Clear doesn't, Bring back takes an X back (app.on_removed / on_restored)."""

    def app(self):
        from secondbrain.app import Controller as App
        a = SimpleNamespace(cfg={}, spotlight=SimpleNamespace(card=None, hide=lambda: None),
                            brain=mock.Mock(), model_check=mock.Mock(),
                            on_feedback=mock.Mock(), _jot=mock.Mock())
        for name in ("on_removed", "on_restored", "_dismiss"):
            setattr(a, name, getattr(App, name).__get__(a))
        return a

    def test_x_clear_and_bring_back(self):
        a = self.app()
        idea = {"id": "1", "headline": "h", "feedback": True}
        check = {"id": "2", "headline": "c", "feedback": True, "model_check": {"fp": "f"}}
        saved = {"id": "3", "headline": "Saved", "kind": "saved"}
        a.on_removed([idea, check, saved], "cleared")
        a.brain.dismissed.assert_not_called()
        a.model_check.dismiss.assert_not_called()
        a.on_removed([idea, check, saved], "removed")
        a.brain.dismissed.assert_called_once_with(idea)
        a.model_check.dismiss.assert_called_once_with(check)
        a.on_restored([idea, check])
        a.brain.undismissed.assert_called_once_with(idea)
        a.model_check.undismiss.assert_called_once_with(check)

    def test_a_failure_never_raises(self):
        a = self.app()
        a.brain.dismissed.side_effect = OSError("disk")
        a.on_removed([{"id": "1", "headline": "h", "feedback": True}], "removed")


if __name__ == "__main__":
    unittest.main()
