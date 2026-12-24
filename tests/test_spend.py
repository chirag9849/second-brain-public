import json
import os
import sys
import tempfile
import threading
import unittest
from datetime import datetime
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import secondbrain.spend as spend  # noqa: E402
from secondbrain.spend import Ledger, cost_usd, units  # noqa: E402


class FakeClock:
    def __init__(self, ts):
        self.ts = ts

    def __call__(self):
        return self.ts


def ts(*args):
    return datetime(*args).timestamp()


class UnitsTests(unittest.TestCase):
    def test_from_dict(self):
        u = units({"input_tokens": 10, "output_tokens": 5,
                   "cache_read_input_tokens": 3, "cache_creation_input_tokens": 2})
        self.assertEqual(u, {"in": 10, "out": 5, "cache_read": 3, "cache_write": 2})

    def test_from_object(self):
        obj = SimpleNamespace(input_tokens=7, output_tokens=8,
                              cache_read_input_tokens=9, cache_creation_input_tokens=1)
        self.assertEqual(units(obj), {"in": 7, "out": 8, "cache_read": 9, "cache_write": 1})

    def test_none_and_missing_fields(self):
        obj = SimpleNamespace(input_tokens=4, output_tokens=None, cache_read_input_tokens=None)
        self.assertEqual(units(obj), {"in": 4, "out": 0, "cache_read": 0, "cache_write": 0})
        self.assertEqual(units({}), {"in": 0, "out": 0, "cache_read": 0, "cache_write": 0})
        self.assertEqual(units(None), {"in": 0, "out": 0, "cache_read": 0, "cache_write": 0})


class CostTests(unittest.TestCase):
    U = {"in": 1_000_000, "out": 1_000_000, "cache_read": 0, "cache_write": 0}

    def test_each_model_in_out(self):
        self.assertAlmostEqual(cost_usd({"in": 1_000, "out": 1_000, "cache_read": 0, "cache_write": 0},
                                        "claude-haiku-5-5"), 0.0006)
        self.assertAlmostEqual(cost_usd(self.U, "claude-sonnet-5-5"), 12.0)
        self.assertAlmostEqual(cost_usd(self.U, "claude-opus-5-5"), 24.0)

    def test_5_6_has_its_own_rows_and_5_5_keeps_its_own(self):
        cached = {"in": 0, "out": 0, "cache_read": 1_000_000, "cache_write": 1_000_000}
        with self.assertNoLogs("secondbrain.spend", "WARNING"):     # known, not guessed
            for v in ("5-5", "5-6"):
                self.assertAlmostEqual(cost_usd(self.U, "claude-sonnet-" + v), 12.0)
                self.assertAlmostEqual(cost_usd(self.U, "claude-opus-" + v), 24.0)
                self.assertAlmostEqual(cost_usd(cached, "claude-sonnet-" + v), 2.60)
                self.assertAlmostEqual(cost_usd(cached, "claude-opus-" + v), 5.20)

    def test_cache_tokens(self):
        u = {"in": 0, "out": 0, "cache_read": 1_000_000, "cache_write": 1_000_000}
        self.assertAlmostEqual(cost_usd(u, "claude-sonnet-5-5"), 0.10 + 2.50)
        self.assertAlmostEqual(cost_usd(u, "claude-opus-5-5"), 0.20 + 5.00)
        small = {"in": 0, "out": 0, "cache_read": 50_000, "cache_write": 40_000}
        self.assertAlmostEqual(cost_usd(small, "claude-haiku-5-5"), 0.05 * 0.01 + 0.04 * 0.125)

    def test_haiku_long_prompt(self):
        at = {"in": 100_000, "out": 1_000, "cache_read": 0, "cache_write": 0}
        self.assertAlmostEqual(cost_usd(at, "claude-haiku-5-5"), 0.1 * 0.10 + 0.001 * 0.50)
        over = {"in": 60_000, "out": 1_000, "cache_read": 30_000, "cache_write": 10_001}
        expected = 0.06 * 0.50 + 0.001 * 2.50 + 0.03 * 0.05 + 0.010001 * 0.625
        self.assertAlmostEqual(cost_usd(over, "claude-haiku-5-5"), expected)
        # Sonnet has no long rate.
        big = {"in": 200_000, "out": 0, "cache_read": 0, "cache_write": 0}
        self.assertAlmostEqual(cost_usd(big, "claude-sonnet-5-5"), 0.4)

    def test_unknown_ids_fall_back_by_family(self):
        with self.assertLogs("secondbrain.spend", "WARNING") as logs:
            self.assertAlmostEqual(cost_usd(self.U, "claude-opus-9-test-a"), 24.0)
            self.assertAlmostEqual(cost_usd(self.U, "claude-opus-9-test-a"), 24.0)
            self.assertAlmostEqual(cost_usd(self.U, "Claude-HAIKU-x-test"), 3.0)  # long rate
            self.assertAlmostEqual(cost_usd(self.U, "mystery-model-test"), 12.0)
        self.assertEqual(sum("claude-opus-9-test-a" in m for m in logs.output), 1)
        self.assertTrue(any("mystery-model-test" in m for m in logs.output))


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "sub", "spend.jsonl")
        self.clock = FakeClock(ts(2026, 11, 19, 14, 5, 3))

    def tearDown(self):
        self.tmp.cleanup()

    def usage(self, i=1_000_000, o=0):
        return {"input_tokens": i, "output_tokens": o}

    def test_record_writes_one_json_line(self):
        led = Ledger(self.path, clock=self.clock)
        usd = led.record(self.usage(), "claude-sonnet-5-5", "summary")
        self.assertAlmostEqual(usd, 2.0)
        with open(self.path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["t"], "2026-11-19 14:05:03")
        self.assertEqual(row["ts"], self.clock.ts)
        self.assertEqual(row["api"], "anthropic")
        self.assertEqual(row["model"], "claude-sonnet-5-5")
        self.assertEqual(row["purpose"], "summary")
        self.assertEqual(row["units"], {"in": 1_000_000, "out": 0, "cache_read": 0, "cache_write": 0})
        self.assertEqual(row["usd"], 2.0)
        self.assertAlmostEqual(led.today_usd(), 2.0)
        self.assertAlmostEqual(led.today_inr(), 176.0)
        self.assertEqual(led.calls_today(), 1)

    def test_usd_rounded_to_8_places(self):
        led = Ledger(self.path, clock=self.clock)
        usd = led.record({"input_tokens": 1, "output_tokens": 1}, "claude-haiku-5-5", "look")
        self.assertEqual(usd, round(0.1e-6 + 0.5e-6, 8))

    def test_totals_reload_from_file(self):
        led = Ledger(self.path, usd_to_inr=100, clock=self.clock)
        led.record(self.usage(), "claude-sonnet-5-5", "summary")
        led.record(self.usage(), "claude-opus-5-5", "chat")
        again = Ledger(self.path, usd_to_inr=100, clock=self.clock)
        self.assertAlmostEqual(again.today_inr(), 600.0)
        self.assertEqual(again.calls_today(), 2)
        self.assertEqual(again.by_purpose_today(), {"summary": 200.0, "chat": 400.0})

    def test_corrupt_line_skipped(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        good = json.dumps({"t": "x", "ts": self.clock.ts, "api": "anthropic", "model": "m",
                           "purpose": "look", "units": {}, "usd": 0.5})
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(good + "\n{not json\n" + json.dumps({"ts": "bad"}) + "\n\n" + good + "\n")
        with self.assertLogs("secondbrain.spend", "WARNING"):
            led = Ledger(self.path, usd_to_inr=10, clock=self.clock)
        self.assertEqual(led.calls_today(), 2)
        self.assertAlmostEqual(led.today_inr(), 10.0)

    def test_midnight_rollover_and_month(self):
        clock = FakeClock(ts(2026, 11, 19, 23, 59, 50))
        led = Ledger(self.path, usd_to_inr=100, clock=clock)
        led.record(self.usage(), "claude-sonnet-5-5", "think")
        self.assertAlmostEqual(led.today_inr(), 200.0)
        clock.ts = ts(2026, 11, 20, 0, 0, 5)
        self.assertEqual(led.today_inr(), 0.0)
        self.assertEqual(led.calls_today(), 0)
        self.assertEqual(led.by_purpose_today(), {})
        self.assertAlmostEqual(led.month_inr(), 200.0)
        led.record(self.usage(), "claude-sonnet-5-5", "think")
        self.assertAlmostEqual(led.today_inr(), 200.0)
        self.assertAlmostEqual(led.month_inr(), 400.0)
        clock.ts = ts(2026, 12, 1, 9, 0, 0)
        self.assertEqual(led.month_inr(), 0.0)
        # Reload on a later day keeps the old days out of today.
        clock.ts = ts(2026, 11, 20, 12, 0, 0)
        again = Ledger(self.path, usd_to_inr=100, clock=clock)
        self.assertEqual(again.calls_today(), 1)
        self.assertAlmostEqual(again.month_inr(), 400.0)

    def test_over_cap(self):
        # Opus 1M input tokens = 4 USD; 1 USD = 1 Rs here.
        led = Ledger(self.path, usd_to_inr=1, daily_cap_inr=8, clock=self.clock)
        self.assertFalse(led.over_cap())
        self.assertEqual(led.remaining_inr(), 8.0)
        led.record(self.usage(), "claude-opus-5-5", "chat")
        self.assertFalse(led.over_cap())  # below
        self.assertAlmostEqual(led.remaining_inr(), 4.0)
        led.record(self.usage(), "claude-opus-5-5", "chat")
        self.assertTrue(led.over_cap())  # at
        self.assertEqual(led.remaining_inr(), 0.0)
        led.record(self.usage(), "claude-opus-5-5", "chat")
        self.assertTrue(led.over_cap())  # above
        self.assertEqual(led.remaining_inr(), 0.0)

    def test_cap_zero_means_no_cap(self):
        led = Ledger(self.path, usd_to_inr=1, daily_cap_inr=0, clock=self.clock)
        led.record(self.usage(), "claude-opus-5-5", "chat")
        self.assertFalse(led.over_cap())
        self.assertEqual(led.remaining_inr(), float("inf"))
        self.assertIn("no cap", led.summary())

    def test_summary(self):
        led = Ledger(self.path, usd_to_inr=88, daily_cap_inr=25, clock=self.clock)
        self.assertEqual(led.summary(), "Rs 0.00 of Rs 25 today · 0 calls")
        led.record({"input_tokens": 0, "output_tokens": 77_272}, "claude-haiku-5-5", "look")
        self.assertEqual(led.summary(), "Rs 3.40 of Rs 25 today · 1 call")
        big = Ledger(os.path.join(self.tmp.name, "b.jsonl"), usd_to_inr=1, daily_cap_inr=12.5, clock=self.clock)
        big.record(self.usage(i=0, o=100_000_000), "claude-opus-5-5", "chat")
        self.assertEqual(big.summary(), "Rs 2000.00 of Rs 12.50 today · 1 call")

    def test_boost_cap_ends_while_the_app_keeps_running(self):
        # Before: the cap was worked out once at start, so a boost cap stayed on for as
        # long as the app ran past boost_until.
        from secondbrain import config
        cfg = config.Section(dict(config.DEFAULTS, spend=dict(
            config.DEFAULTS["spend"], daily_cap_inr=25, boost_cap_inr=200,
            boost_until="2026-11-19")))
        led = Ledger(self.path, usd_to_inr=1, daily_cap_inr=config.daily_cap(cfg, "2026-11-19"),
                     clock=self.clock, cap_for_day=lambda day: config.daily_cap(cfg, day))
        self.assertEqual(led.cap(), 200)
        self.clock.ts = ts(2026, 11, 20, 9, 0, 0)          # the next morning, still running
        self.assertEqual(led.cap(), 25)
        self.assertIn("of Rs 25 today", led.summary())

    def test_boost_until_must_be_a_real_date(self):
        # Before: "31-12-2026" was compared as text with "2026-12-02" and was always
        # later, so the boost cap never ended.
        from secondbrain import config
        for until, on, want in (("2026-12-31", "2026-12-02", 200), ("2026-12-31", "2027-06-01", 25),
                                ("31-12-2026", "2027-06-01", 25), ("31/12/2026", "2026-12-02", 25),
                                ("Dec 31 2026", "2027-06-01", 25), ("", "2026-12-02", 25)):
            with self.subTest(until=until, on=on):
                cfg = config.Section(dict(config.DEFAULTS, spend=dict(
                    config.DEFAULTS["spend"], daily_cap_inr=25, boost_cap_inr=200,
                    boost_until=until)))
                self.assertEqual(config.daily_cap(cfg, on), want)

    def test_write_failure_still_counts(self):
        led = Ledger(self.path, usd_to_inr=1, clock=self.clock)
        os.makedirs(self.path + ".dir")
        led.path = self.path + ".dir"  # opening a folder for append fails
        with self.assertLogs("secondbrain.spend", "ERROR"):
            led.record(self.usage(), "claude-opus-5-5", "chat")
        self.assertAlmostEqual(led.today_inr(), 4.0)

    def test_two_threads_lose_nothing(self):
        led = Ledger(self.path, usd_to_inr=1, clock=self.clock)
        u = {"input_tokens": 1_000, "output_tokens": 0}

        def work(purpose):
            for _ in range(500):
                led.record(u, "claude-sonnet-5-5", purpose)

        threads = [threading.Thread(target=work, args=(p,)) for p in ("look", "think")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(led.calls_today(), 1000)
        self.assertAlmostEqual(led.today_usd(), 1000 * 0.002)
        with open(self.path, encoding="utf-8") as f:
            rows = [json.loads(line) for line in f]
        self.assertEqual(len(rows), 1000)
        self.assertEqual(sum(r["purpose"] == "look" for r in rows), 500)
        self.assertEqual(Ledger(self.path, clock=self.clock).calls_today(), 1000)


if __name__ == "__main__":
    unittest.main()
