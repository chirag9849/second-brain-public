"""Spaced recall (secondbrain/recall.py). Fake dates only; temp folders only; no Qt."""
from __future__ import annotations

import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from secondbrain import config, recall, recall_sim
from secondbrain.recall import Item, Recall

D0 = date(2026, 3, 1)


def day(n: int) -> date:
    return D0 + timedelta(days=n)


def item(i: int, *, topic: str = "T", entities=(), kps=("a b", "c d"), kind="article",
         visits=2, read=0, title=None, words=900, source="fetched") -> Item:
    return Item(id=f"i{i}", title=title or f"Note {i} unique{i}", kind=kind, topic=topic,
                entities=list(entities), key_points=list(kps), summary="s", words=words,
                visits=visits, source=source, first_read=day(read), last_read=day(read),
                path=f"/v/{i}.md")


def sched(**over) -> Recall:
    return Recall(None, {"recall": {"enabled": True, **over}})


class WorthTest(unittest.TestCase):
    def test_spoken_and_reread_notes_score_higher(self):
        spoken = item(1, kind="noted", visits=1, kps=(), source="voice")
        reread = item(2, visits=3)
        glance = item(3, visits=1, kps=(), words=60, source="screen")
        glance.summary = ""
        self.assertGreater(recall.worth(spoken), recall.worth(glance))
        self.assertGreater(recall.worth(reread), recall.worth(glance))
        self.assertLess(recall.worth(glance), DEFAULT_MIN)

    def test_journal_never_comes_back(self):
        note = mock.Mock(kind="journal")
        self.assertIsNone(recall.from_note(note))


DEFAULT_MIN = recall.DEFAULTS["min_score"]


class RelatedTest(unittest.TestCase):
    def test_shared_name_same_topic(self):
        self.assertTrue(recall.related(item(1, entities=["Arvex Steel"]),
                                       item(2, entities=["arvex steel"])))

    def test_one_shared_name_other_topic_is_not_enough(self):
        self.assertFalse(recall.related(item(1, topic="A", entities=["X"]),
                                        item(2, topic="B", entities=["X"])))

    def test_two_shared_names_any_topic(self):
        self.assertTrue(recall.related(item(1, topic="A", entities=["X", "Y"]),
                                       item(2, topic="B", entities=["Y", "X"])))

    def test_shared_words_same_topic(self):
        a = item(1, title="terminal growth rate assumptions", kps=("terminal growth risk",))
        b = item(2, title="terminal growth rate in models", kps=("growth rate check",))
        self.assertTrue(recall.related(a, b))
        self.assertFalse(recall.related(a, item(3, kps=("ships", "ports"))))


class LadderTest(unittest.TestCase):
    def test_opened_climbs_the_ladder_then_done(self):
        r, it = sched(), item(1)
        self.assertEqual(r.todays([it], day(0)), [])          # read today: not yet
        due_days = []
        d = 1
        while True:
            groups = r.todays([it], day(d))
            if groups:
                due_days.append(d)
                self.assertTrue(r.opened(it.id, day(d)))
            if r.state["items"][it.id]["state"] == "done" or d > 200:
                break
            d += 1
        self.assertEqual(due_days, [1, 4, 11, 27, 62])
        self.assertEqual(r.state["items"][it.id]["state"], "done")

    def test_late_open_jumps_steps(self):
        r, it = sched(), item(1)
        r.todays([it], day(1))
        r.opened(it.id, day(1))                                  # step 1, due day 4
        r.todays([it], day(12))                                   # shown 8 days late
        r.opened(it.id, day(12))                                  # waited 11 > 3 and > 7
        rec = r.state["items"][it.id]
        self.assertEqual(rec["step"], 3)
        self.assertEqual(rec["due"], day(12 + 16).isoformat())

    def test_skip_steps_back_and_three_skips_drop(self):
        r, it = sched(), item(1)
        r.todays([it], day(1)); r.opened(it.id, day(1))
        r.todays([it], day(4)); r.opened(it.id, day(4))          # step 2 (7 days)
        self.assertEqual(len(r.todays([it], day(11))), 1)        # shown, not opened
        r.todays([it], day(12))                                   # settles: skip
        rec = r.state["items"][it.id]
        self.assertEqual((rec["step"], rec["skips"]), (1, 1))
        self.assertEqual(rec["due"], day(15).isoformat())
        r.todays([it], day(15)); r.todays([it], day(16))         # skip 2: step 0
        self.assertEqual(rec["step"], 0)
        r.todays([it], day(17)); r.todays([it], day(18))         # skip 3: dropped
        self.assertEqual(rec["state"], "dropped")
        self.assertEqual(r.todays([it], day(40)), [])

    def test_his_own_reread_counts_as_a_review(self):
        r, it = sched(), item(1)
        r.todays([it], day(1))
        it.last_read = day(1)
        r.opened(it.id, day(1))
        it.last_read = day(3)                                     # he read it again himself
        r.todays([it], day(3))
        rec = r.state["items"][it.id]
        self.assertEqual(rec["free"], 1)
        self.assertEqual(rec["step"], 2)

    def test_dismissed_never_again(self):
        r, it = sched(), item(1)
        r.todays([it], day(1))
        r.dismissed(it.id)
        self.assertEqual(r.todays([it], day(30)), [])


class CapAndGroupsTest(unittest.TestCase):
    def test_daily_cap_and_one_offer_a_day(self):
        r = sched(new_per_day=10)
        items = [item(i, topic=f"T{i}") for i in range(8)]
        groups = r.todays(items, day(1))
        self.assertEqual(len(groups), 3)
        self.assertEqual(r.todays(items, day(1)), [])            # second call same day
        self.assertEqual(sum(len(g.items) for g in groups), 3)

    def test_new_per_day_and_min_score(self):
        r = sched()                                               # one new note a day
        weak = item(9, visits=1, kps=(), words=50, source="screen")
        weak.summary = ""
        items = [item(1), item(2), weak]
        r.todays(items, day(1))
        self.assertEqual(len(r.state["items"]), 1)
        r.todays(items, day(2))
        self.assertEqual(len(r.state["items"]), 2)
        r.todays(items, day(3))
        self.assertNotIn("i9", r.state["items"])

    def test_old_reading_does_not_join(self):
        r = sched()
        self.assertEqual(r.todays([item(1, read=0)], day(45)), [])
        self.assertEqual(r.state["items"], {})

    def test_related_notes_travel_together(self):
        r = sched(new_per_day=10)
        items = [item(1, entities=["Arvex Steel"]), item(2, entities=["Arvex Steel"]),
                 item(3, entities=["Arvex Steel"]), item(4, entities=["Arvex Steel"]),
                 item(5, topic="Other")]
        groups = r.todays(items, day(1))
        self.assertEqual([len(g.items) for g in groups], [3, 1, 1])   # per_group 3
        self.assertEqual(len(groups), 3)

    def test_a_related_note_due_soon_joins_early(self):
        for ahead, expect in ((2, ["i2", "i1"]), (0, ["i2"])):
            r = sched(new_per_day=10, pull_ahead_days=ahead)
            a, b = item(1, entities=["X"], read=0), item(2, entities=["X"], read=1)
            r.todays([a, b], day(1))                              # a shown; b read today
            r.opened(a.id, day(1))                                # a now due day 4
            groups = r.todays([a, b], day(2))                     # b due day 2
            self.assertEqual([it.id for it in groups[0].items], expect)

    def test_sibling_opened_is_seen_not_skipped(self):
        r = sched(new_per_day=10)
        a, b = item(1, entities=["X"]), item(2, entities=["X"])
        groups = r.todays([a, b], day(1))
        self.assertEqual(len(groups), 1)
        r.opened(a.id, day(1))
        r.todays([a, b], day(2))
        rec_b = r.state["items"]["i2"]
        self.assertEqual((rec_b["skips"], rec_b["step"]), (0, 0))


class FileAndCardTest(unittest.TestCase):
    def test_state_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "recall.json"
            r = Recall(p, {"recall": {"enabled": True}})
            it = item(1)
            r.todays([it], day(1)); r.opened(it.id, day(1)); r.save()
            r2 = Recall(p, {"recall": {"enabled": True}})
            self.assertEqual(r2.state["items"]["i1"]["step"], 1)
            self.assertEqual(r2.todays([it], day(1)), [])

    def test_broken_file_starts_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "recall.json"
            p.write_text("{not json", encoding="utf-8")
            self.assertEqual(Recall(p).state["items"], {})

    def test_card_shape(self):
        r = sched(new_per_day=10)
        items = [item(1, entities=["X"]), item(2, entities=["X"]), item(3, topic="B")]
        c = recall.card(r.todays(items, day(1)), day(1))
        self.assertEqual(c["kind"], "recall")
        self.assertTrue(c["folded"])
        self.assertEqual(len(c["points"]), 2)
        self.assertIn("with 1 related", c["points"][0])
        self.assertEqual([h["path"] for h in c["hits"]], ["/v/1.md", "/v/2.md", "/v/3.md"])
        self.assertIsNone(recall.card([], day(1)))


class _Bus:
    def __init__(self):
        self.cards = []
        self.card = mock.Mock(emit=self.cards.append)


class AppWiringTest(unittest.TestCase):
    def test_on_by_default_and_the_setting_turns_it_off(self):
        # On by default; [recall] enabled = false turns it off.
        cfg = config.load(Path("/nonexistent/config.toml"))
        self.assertTrue(cfg.recall.enabled)
        self.assertTrue(recall.DEFAULTS["enabled"])
        self.assertEqual(cfg.recall.per_day, 3)
        cfg["recall"]["enabled"] = False
        app = mock.Mock(cfg=cfg, bus=_Bus())
        self.assertIsNone(recall.offer_today(app, day(1), wait_s=0))
        self.assertFalse(recall.note_opened(app, "/v/1.md", day(1)))
        self.assertEqual(app.bus.cards, [])

    def _vault_app(self, tmp, **save):
        from secondbrain.store import Vault
        clock = mock.Mock(return_value=__import__("datetime").datetime(2026, 3, 1, 10, 0))
        vault = Vault(Path(tmp) / "vault", ["Markets and investing"], clock=clock)
        args = dict(title="Bond yields and the rally", text="word " * 400,
                    url="https://example.com/a", summary="A summary.",
                    key_points=["Yields fell", "Flows rose"],
                    topic="Markets and investing", entities=["Arvex Bank"])
        args.update(save)
        n = vault.save_article(**args)
        vault.save_article(title=args["title"], text="more " * 50, url=args["url"])
        cfg = config.load(Path("/nonexistent/config.toml"))
        app = mock.Mock(cfg=cfg, bus=_Bus(), vault=vault, paused=False, privacy=None)
        return app, vault, n

    def test_waits_while_paused(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, vault, n = self._vault_app(tmp)
            app.paused = True
            polls = []

            def sleep(s):
                polls.append(s)
                if len(polls) >= 3:
                    app.paused = False      # he resumes after three polls
            with mock.patch.object(config, "DATA", Path(tmp) / "data"), \
                    mock.patch.object(recall.time, "sleep", side_effect=sleep):
                c = recall.offer_today(app, date(2026, 3, 2), wait_s=0)
            self.assertEqual(len(polls), 3)     # nothing was shown while paused
            self.assertIsNotNone(c)
            self.assertEqual(len(app.bus.cards), 1)
            vault.close()

    def test_block_list_keeps_a_note_out(self):
        from secondbrain.privacy import Privacy
        with tempfile.TemporaryDirectory() as tmp:
            app, vault, n = self._vault_app(tmp, url="https://blocked.example.org/a")
            app.privacy = Privacy(extra_sites=["blocked.example.org"])
            with mock.patch.object(config, "DATA", Path(tmp) / "data"):
                self.assertIsNone(recall.offer_today(app, date(2026, 3, 2), wait_s=0))
            self.assertEqual(app.bus.cards, [])
            vault.close()

    def test_a_secret_in_the_note_keeps_it_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, vault, n = self._vault_app(
                tmp, key_points=["key " + "sk-" + "ant-api03-" + "A" * 40, "Flows rose"])
            with mock.patch.object(config, "DATA", Path(tmp) / "data"):
                self.assertIsNone(recall.offer_today(app, date(2026, 3, 2), wait_s=0))
            self.assertEqual(app.bus.cards, [])
            vault.close()

    def test_presenter_mode_hides_the_card(self):
        cfg = config.load(Path("/nonexistent/config.toml"))
        self.assertIn("recall", list(cfg.presenter.private_kinds))
        from secondbrain import panel
        self.assertIn("recall", panel.VEILS)

    def test_offer_and_open_with_a_real_vault(self):
        from secondbrain.store import Vault
        with tempfile.TemporaryDirectory() as tmp:
            clock = mock.Mock(return_value=__import__("datetime").datetime(2026, 3, 1, 10, 0))
            vault = Vault(Path(tmp) / "vault", ["Markets and investing"], clock=clock)
            n = vault.save_article(title="Bond yields and the rally", text="word " * 400,
                                   url="https://example.com/a", summary="A summary.",
                                   key_points=["Yields fell", "Flows rose"],
                                   topic="Markets and investing", entities=["Arvex Bank"])
            vault.save_article(title="Bond yields and the rally", text="more " * 50,
                               url="https://example.com/a")           # a second visit
            cfg = config.load(Path("/nonexistent/config.toml"))
            cfg["recall"]["enabled"] = True
            app = mock.Mock(cfg=cfg, bus=_Bus(), vault=vault, paused=False, privacy=None)
            with mock.patch.object(config, "DATA", Path(tmp) / "data"):
                c = recall.offer_today(app, date(2026, 3, 2), wait_s=0)
                self.assertIsNotNone(c)
                self.assertEqual(app.bus.cards[0]["hits"][0]["title"], n.title)
                self.assertTrue(recall.note_opened(app, str(n.path), date(2026, 3, 2)))
                self.assertIsNone(recall.offer_today(app, date(2026, 3, 2), wait_s=0))
                saved = Recall(Path(tmp) / "data" / recall.FILE_NAME)
                self.assertEqual(saved.state["items"][n.id]["step"], 1)
            vault.close()


class BadFileTest(unittest.TestCase):
    """A hand-edited or half-written data/recall.json: bad records are left out, the rest
    keeps working, and nothing raises."""

    def _with(self, tmp, data):
        import json
        p = Path(tmp) / "recall.json"
        p.write_text(json.dumps({"version": 1, **data}), encoding="utf-8")
        return Recall(p, {"recall": {"enabled": True}})

    GOOD = {"state": "active", "step": 0, "skips": 0, "reviews": 0,
            "last": "2026-03-01", "due": "2026-03-02"}

    def test_each_bad_shape_is_dropped_and_today_still_works(self):
        bad_items = [{}, "str", 5, None, {"state": "active"}, {"step": 0},
                     {"state": "active", "step": 99, "due": "2026-03-02"},
                     {"state": "active", "step": -1, "due": "2026-03-02"},
                     {"state": "active", "step": "0", "due": "2026-03-02"},
                     {"state": "active", "step": True, "due": "2026-03-02"},
                     {"state": "weird", "step": 0},
                     {"state": "active", "step": 0, "due": "not a date"},
                     {"state": "active", "step": 0}]
        with tempfile.TemporaryDirectory() as tmp:
            for bad in bad_items:
                with self.subTest(bad=bad):
                    r = self._with(tmp, {"items": {"x": bad, "i1": dict(self.GOOD)}})
                    self.assertEqual(list(r.state["items"]), ["i1"])
                    r.todays([item(1), item(2)], day(2))       # no exception

    def test_bad_shown_and_days_entries_are_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            for shown, days in [({"a": "str"}, {}), ({"a": {}}, {}), ({"a": 3}, {}),
                                ({}, {"2026-03-02": 5}), ({}, {"nope": {}}),
                                ({}, {"2026-03-02": {"shown": "x"}}),
                                ({}, {"2026-03-02": {"enrolled": None}})]:
                with self.subTest(shown=shown, days=days):
                    r = self._with(tmp, {"items": {"i1": dict(self.GOOD)}, "shown": shown,
                                         "days": days})
                    self.assertEqual(r.state["shown"], {})
                    self.assertEqual(r.state["days"], {})
                    self.assertTrue(r.todays([item(1)], day(2)))

    def test_offer_today_never_raises_and_logs(self):
        app = mock.Mock(cfg={"recall": {"enabled": True}}, bus=_Bus(), paused=False)
        app.vault.read_since.side_effect = RuntimeError("boom")
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(config, "DATA", Path(tmp)), \
                self.assertLogs("secondbrain.recall", "ERROR") as logs:
            self.assertIsNone(recall.offer_today(app, day(1), wait_s=0))
        self.assertIn("failed", logs.output[0])
        self.assertEqual(app.bus.cards, [])


class NewDayTest(unittest.TestCase):
    """While the app runs for days, a new card comes once per PC-clock day, never while
    paused or presenting, and the day's cap holds."""

    def _app(self):
        app = mock.Mock(cfg={"recall": {"enabled": True}}, bus=_Bus(), paused=False)
        app.presenter.on = False
        return app

    def test_one_offer_per_day_across_midnight(self):
        app = self._app()
        days = iter([day(1)] * 4 + [day(2)] * 5 + [day(3)] * 2)
        now = {"d": day(1)}
        offers = []

        def clock():
            return now["d"]

        def sleep(_s):
            try:
                now["d"] = next(days)
            except StopIteration:
                raise KeyboardInterrupt
        with mock.patch.object(recall, "offer_today",
                               side_effect=lambda a, today=None, **k: offers.append(today or clock())):
            with self.assertRaises(KeyboardInterrupt):
                recall.run(app, clock=clock, sleep=sleep)
        self.assertEqual(offers, [day(1), day(2), day(3)])

    def test_waits_while_paused_or_presenting_then_offers(self):
        app = self._app()
        steps = [("p", day(2)), ("s", day(2)), ("", day(2)), ("", day(2))]
        now = {"d": day(1)}
        offers = []

        def sleep(_s):
            if not steps:
                raise KeyboardInterrupt
            held, d = steps.pop(0)
            app.paused = held == "p"
            app.presenter.on = held == "s"
            now["d"] = d
        with mock.patch.object(recall, "offer_today",
                               side_effect=lambda a, today=None, **k: offers.append(
                                   (today or now["d"], app.paused, app.presenter.on))):
            with self.assertRaises(KeyboardInterrupt):
                recall.run(app, clock=lambda: now["d"], sleep=sleep)
        self.assertEqual(offers, [(day(1), False, False), (day(2), False, False)])

    def test_cap_holds_with_a_real_schedule(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = self._app()
            items = [item(i, topic=f"T{i}", read=0) for i in range(1, 8)]
            app.vault.read_since.return_value = []
            with mock.patch.object(config, "DATA", Path(tmp)), \
                    mock.patch.object(recall, "_vault_items", return_value=items):
                cfg = {"recall": {"enabled": True, "new_per_day": 7}}
                app.cfg = cfg
                for d in (day(1), day(2), day(2), day(3)):
                    recall.offer_today(app, d, wait_s=0)
            for c in app.bus.cards:
                self.assertLessEqual(len(c["points"]), 3)
            shown_days = Recall(Path(tmp) / recall.FILE_NAME, cfg).state["days"]
            self.assertEqual(shown_days[day(2).isoformat()].get("groups", 0) <= 3, True)
            self.assertLessEqual(len(app.bus.cards), 3)     # never two cards on one day


class DismissTest(unittest.TestCase):
    def _setup(self, tmp, final):
        cfg = {"recall": {"enabled": True, "dismiss_is_final": final}}
        app = mock.Mock(cfg=cfg, bus=_Bus(), paused=False)
        r = Recall(Path(tmp) / recall.FILE_NAME, cfg)
        c = recall.card(r.todays([item(1)], day(1)), day(1))
        r.save()
        return app, cfg, c

    def test_default_is_final_and_false_gives_the_old_skip(self):
        # Design note: "the card I dismissed stays gone". false = the old behaviour.
        self.assertTrue(recall.DEFAULTS["dismiss_is_final"])
        self.assertTrue(config.load(Path("/nonexistent/config.toml")).recall.dismiss_is_final)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(config, "DATA", Path(tmp)):
            app, cfg, c = self._setup(tmp, False)
            self.assertEqual(recall.card_removed(app, c, "removed"), [])
            r = Recall(Path(tmp) / recall.FILE_NAME, cfg)
            self.assertEqual(r.state["items"]["i1"]["state"], "active")
            self.assertEqual(r.todays([item(1)], day(2)), [])   # day 2: counted as a skip
            self.assertTrue(r.todays([item(1)], day(3)))        # back one day later

    def test_final_x_drops_the_notes_for_good(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(config, "DATA", Path(tmp)):
            app, cfg, c = self._setup(tmp, True)
            self.assertEqual(recall.card_removed(app, c, "cleared"), [])   # Clear never drops
            self.assertEqual(recall.card_removed(app, {"kind": "idea"}, "removed"), [])
            self.assertEqual(recall.card_removed(app, c, "removed"), ["i1"])
            r = Recall(Path(tmp) / recall.FILE_NAME, cfg)
            self.assertEqual(r.state["items"]["i1"]["state"], "dropped")
            for n in range(2, 40):
                self.assertEqual(r.todays([item(1)], day(n)), [])

    def test_bring_back_and_forget_put_the_note_back(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(config, "DATA", Path(tmp)):
            app, cfg, c = self._setup(tmp, True)
            self.assertEqual(recall.card_removed(app, c, "removed"), ["i1"])
            self.assertEqual(recall.card_restored(app, c), ["i1"])
            r = Recall(Path(tmp) / recall.FILE_NAME, cfg)
            self.assertEqual(r.state["items"]["i1"]["state"], "active")
            self.assertEqual(recall.card_removed(app, c, "removed"), ["i1"])
            self.assertEqual(recall.forget_dismissed(Path(tmp) / recall.FILE_NAME), 1)
            r = Recall(Path(tmp) / recall.FILE_NAME, cfg)
            self.assertEqual(r.state["items"]["i1"]["state"], "active")
            self.assertEqual(recall.forget_dismissed(Path(tmp) / recall.FILE_NAME), 0)


class LookupTest(unittest.TestCase):
    def test_open_finds_the_note_by_path_without_reading_the_vault(self):
        from secondbrain.store import Vault
        with tempfile.TemporaryDirectory() as tmp:
            clock = mock.Mock(return_value=__import__("datetime").datetime(2026, 3, 1, 10, 0))
            vault = Vault(Path(tmp) / "vault", ["Markets and investing"], clock=clock)
            n = vault.save_article(title="Bond yields", text="word " * 400, url="https://example.com/a",
                                   key_points=["Yields fell", "Flows rose"], summary="s",
                                   topic="Markets and investing")
            self.assertEqual(vault.find_by_path(n.path).id, n.id)
            self.assertEqual(vault.find_by_path(n.path.relative_to(vault.root)).id, n.id)
            self.assertIsNone(vault.find_by_path(Path(tmp) / "elsewhere.md"))
            self.assertEqual([x.id for x in vault.read_since("2026-02-01", kinds=recall.KINDS)], [n.id])
            self.assertEqual(vault.read_since("2026-04-01", kinds=recall.KINDS), [])
            self.assertEqual([x.id for x in vault.read_since("2026-04-01", ids=[n.id])], [n.id])
            cfg = config.load(Path("/nonexistent/config.toml"))
            app = mock.Mock(cfg=cfg, bus=_Bus(), vault=vault, paused=False, privacy=None)
            with mock.patch.object(config, "DATA", Path(tmp) / "data"), \
                    mock.patch.object(vault, "recent", side_effect=AssertionError("whole vault read")):
                recall.offer_today(app, date(2026, 3, 2), wait_s=0)
                self.assertTrue(recall.note_opened(app, str(n.path), date(2026, 3, 2)))
            vault.close()


class SimulationTest(unittest.TestCase):
    def test_made_up_history_and_the_scheduler_helps(self):
        h = recall_sim.make_history(3)
        self.assertGreater(len(h.notes), 100)
        none = recall_sim.run(h, "none", seed=3)
        on = recall_sim.run(h, "scheduler", seed=3)
        self.assertGreater(on["remembered_worth"], none["remembered_worth"])
        self.assertLessEqual(on["max_reminders_day"], recall.DEFAULTS["per_day"])

    def test_history_is_repeatable(self):
        a, b = recall_sim.make_history(5), recall_sim.make_history(5)
        self.assertEqual([n.item.title for n in a.notes], [n.item.title for n in b.notes])


if __name__ == "__main__":
    unittest.main()
