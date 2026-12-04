"""The two shadow ideas (lab.py) and their report (labreport.py, scripts/lab_report.py).
Made-up notes, a fake meaning search, a fake clock, a temp folder: no model, no vault, no
Claude, nothing in data\\."""
import json
import sys
import tempfile
import unittest
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secondbrain import config, lab, labreport  # noqa: E402
from secondbrain.ocr import OcrLine  # noqa: E402
from secondbrain.privacy import Privacy  # noqa: E402

DAY = 86400.0
T0 = datetime(2026, 12, 5, 10, 0, 0).timestamp()


def note(nid, title="Terminal growth", points=("Terminal value is most of a DCF value today.",),
         first="2026-11-25 10:00:00", visits=1, last="2026-11-25 10:00:00", ents=("DCF",),
         kind="article"):
    return SimpleNamespace(id=nid, title=title, key_points=list(points), summary="",
                           entities=list(ents), kind=kind, first_read=first, visits=visits,
                           last_read=last, url=None, topic="Valuation")


class FakeVault:
    def __init__(self, notes):
        self.notes = {n.id: n for n in notes}

    def get(self, nid):
        return self.notes.get(nid)

    def find_by_url(self, url):
        return self.notes.get("reading") if "reading" in url else None

    def find_by_path(self, path):
        return self.notes.get(Path(path).stem)


class FakeMeaning:
    ready = True

    def __init__(self, vault, near=0.8):
        self.vault, self.near, self.queries = vault, near, []

    def query_vector(self, text):
        self.queries.append(text)
        return text

    def search(self, qvec, *, limit=5, floor=0.0, exclude_ids=(), skip_kinds=()):
        out = []
        for n in self.vault.notes.values():
            if n.id in exclude_ids or n.kind in skip_kinds:
                continue
            out.append(SimpleNamespace(note_id=n.id, score=self.near, text=n.key_points[0]))
        return out[:limit]

    def similarity(self, qvec, text):
        return self.near


def moment(kind="chat", app="Claude", reason="settled", text=None, url=None):
    body = text or "what is the terminal value of a DCF and how much of the value is it today for us"
    lines = [OcrLine(body, (10, 10, 600, 18))]
    return SimpleNamespace(kind=kind, app=app, reason=reason, text=body, lines=lines, url=url,
                           window=None, idle=1.0, size=(1280, 720))


PAGE = ("Terminal value is the largest part of a DCF valuation and analysts argue about the "
        "growth rate used for it every single year in their reports on listed companies. ") * 4


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cfg = config.load(self.dir / f"none-{uuid.uuid4().hex}.toml")
        self.now = [T0]
        self.vault = FakeVault([note("a"), note("b", title="Other", points=("Another long key point here.",))])
        self.meaning = FakeMeaning(self.vault)
        self.lab = self.make()

    def make(self):
        return lab.Lab(self.cfg, meaning=self.meaning, vault=self.vault, privacy=Privacy(),
                       data_dir=self.dir, clock=lambda: self.now[0])

    def tearDown(self):
        self.tmp.cleanup()

    def go(self, m):
        r = self.lab.offer(m)
        return self.lab.step() if r == "queued" else r

    def log(self):
        p = self.dir / lab.LOG_NAME
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


class Defaults(unittest.TestCase):
    def test_shadow_is_on_for_seven_days(self):
        self.assertTrue(config.DEFAULTS["lab"]["shadow"])
        self.assertEqual(config.DEFAULTS["lab"]["days"], 7)


class ShadowSetting(unittest.TestCase):
    def load(self, body):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "config.toml"
            f.write_text(body, encoding="utf-8")
            return config.load(f)

    def test_string_forms_read_as_the_word_they_say(self):
        for word in ("false", "False", "off", "no", "0", "none", ""):
            cfg = self.load(f'[lab]\nshadow = "{word}"\n')
            self.assertIs(cfg.lab.shadow, False, word)
        for word in ("true", "on", "yes", "1"):
            self.assertIs(self.load(f'[lab]\nshadow = "{word}"\n').lab.shadow, True, word)
        self.assertIs(self.load("[lab]\nshadow = false\n").lab.shadow, False)
        self.assertIs(self.load("[lab]\nshadow = true\n").lab.shadow, True)
        self.assertIs(self.load("").lab.shadow, True)               # the default

    def test_an_unreadable_value_is_off_with_a_warning(self):
        # Chosen: no showing and no shadow logging either (stay quiet when unsure).
        cfg = self.load('[lab]\nshadow = "maybe"\n')
        self.assertIs(cfg.lab.shadow, False)
        self.assertTrue(any("lab.shadow" in w for w in cfg.get("_warnings", [])))
        cfg = self.load("[lab]\nshadow = 5\n")
        self.assertIs(cfg.lab.shadow, False)


class IdeaOne(Base):
    def test_a_chat_with_close_notes_would_show_and_logs_ids_only(self):
        self.assertEqual(self.go(moment()), "would show")
        row = self.log()[0]
        self.assertEqual((row["idea"], row["app"], row["would"]), (1, "Claude", True))
        self.assertEqual(sorted(row["notes"]), ["a", "b"])
        self.assertEqual(row["visits"], [1, 1])
        raw = (self.dir / lab.LOG_NAME).read_text()
        for word in ("terminal value", "DCF", "Terminal growth"):
            self.assertNotIn(word, raw)             # no screen text, no titles

    def test_nothing_close_is_logged_as_nothing(self):
        self.meaning.near = 0.1
        self.meaning.search = lambda *a, **k: []
        self.assertEqual(self.go(moment()), "nothing")
        self.assertFalse(self.log()[0]["would"])

    def test_it_shows_nothing_and_skips_no_look(self):
        # Only a log line: there is no card path and no skip path in the module.
        self.assertFalse(hasattr(self.lab, "emit_card"))
        self.go(moment())
        self.lab.looked(SimpleNamespace(kind="chat", app="Claude"))
        self.assertEqual(self.lab.chat_looks, 1)
        self.assertEqual([r["idea"] for r in self.log()], [1, "look"])

    def test_the_same_chat_is_logged_once_per_ten_minutes(self):
        self.go(moment())
        self.assertEqual(self.go(moment()), "repeat")
        self.now[0] += 700
        self.assertEqual(self.go(moment()), "would show")
        self.assertEqual(len(self.log()), 2)

    def test_typing_moments_and_other_windows_are_ignored(self):
        self.assertEqual(self.lab.offer(moment(reason="busy")), "typing")
        self.assertEqual(self.lab.offer(moment(kind="spreadsheet", app="Excel")), "other window")

    def test_a_note_the_block_list_refuses_is_left_out(self):
        self.vault.notes["a"].key_points = ["card 4111 1111 1111 1111 is in this note"]
        self.go(moment())
        self.assertEqual(self.log()[0]["notes"], ["b"])

    def test_no_meaning_search_yet_is_logged(self):
        self.meaning.ready = False
        self.go(moment())
        row = self.log()[0]
        self.assertFalse(row["would"])
        self.assertIn("no meaning", row["why"])


class IdeaTwo(Base):
    def test_an_older_note_with_overlap_would_show(self):
        self.assertEqual(self.go(moment("browser", "Brave", text=PAGE)), "would show")
        row = self.log()[0]
        self.assertEqual((row["idea"], row["notes"]), (2, ["a"]))

    def test_same_sitting_note_is_not_a_link(self):
        self.vault.notes["a"].first_read = "2026-12-05 08:00:00"      # 2 hours before
        self.assertEqual(self.go(moment("browser", "Brave", text=PAGE)), "nothing")

    def test_the_page_being_read_is_left_out(self):
        self.vault.notes["reading"] = note("reading")
        self.vault.notes.pop("a")
        self.assertEqual(self.go(moment("browser", "Brave", text=PAGE, url="https://x/reading")),
                         "nothing")

    def test_no_shared_words_is_no_link(self):
        page = ("Cricket scores from the weekend matches were close and the crowd stayed to the "
                "very end of the evening session in the city stadium. ") * 5
        self.assertEqual(self.go(moment("browser", "Brave", text=page)), "nothing")

    def test_below_the_floor_and_a_short_page(self):
        self.meaning.near = 0.6
        self.assertEqual(self.go(moment("browser", "Brave", text=PAGE)), "nothing")
        self.meaning.near = 0.9
        self.now[0] += 700
        self.assertEqual(self.go(moment("browser", "Brave", text="short page of words only")),
                         "nothing")

    def test_journal_notes_and_unknown_dates_are_not_links(self):
        self.vault.notes["a"].kind = "journal"
        self.vault.notes["b"].first_read = ""
        self.assertEqual(self.go(moment("browser", "Brave", text=PAGE)), "nothing")


class TheWeek(Base):
    def test_it_stops_by_itself_after_seven_days(self):
        self.assertEqual(self.go(moment()), "would show")
        self.assertTrue((self.dir / lab.STATE_NAME).exists())
        self.now[0] += 7 * DAY + 1
        with self.assertLogs("secondbrain.lab", level="INFO") as lg:
            self.assertEqual(self.lab.offer(moment()), "off")
        self.assertIn("shadow week over", "\n".join(lg.output))
        rows = len(self.log())
        self.assertEqual(self.lab.offer(moment()), "off")
        self.assertEqual(len(self.log()), rows)
        # a restart after the week does not start another one
        self.assertFalse(self.make().active(self.now[0] + 10))

    def test_the_week_starts_on_the_first_run_not_at_each_start(self):
        self.lab.active()
        self.now[0] += 3 * DAY
        again = self.make()
        self.assertTrue(again.active(self.now[0]))
        self.now[0] += 4 * DAY + 10
        self.assertFalse(again.active(self.now[0]))

    def test_switched_off_in_the_settings(self):
        self.cfg["lab"]["shadow"] = False
        self.assertEqual(self.make().offer(moment()), "off")

    def test_paused_logs_nothing(self):
        l = lab.Lab(self.cfg, meaning=self.meaning, vault=self.vault, privacy=Privacy(),
                    data_dir=self.dir, paused=lambda: True, clock=lambda: self.now[0])
        self.assertEqual(l.offer(moment()), "paused")
        self.assertEqual(self.log(), [])

    def test_the_thread_starts_and_stops(self):
        import time
        self.lab.start()
        self.lab.offer(moment())
        for _ in range(60):
            if self.log():
                break
            time.sleep(0.05)
        self.lab.stop()
        self.lab.join(timeout=3)
        self.assertFalse(self.lab.is_alive())
        self.assertEqual(len(self.log()), 1)


class Report(Base):
    def test_numbers_and_verdicts(self):
        rows = []
        for i in range(12):
            rows.append({"t": T0 + i * 3600, "idea": 1, "app": "Claude", "would": True,
                         "notes": ["a"], "visits": [1], "last_read": [""]})
        rows += [{"t": T0 + 5, "idea": "look", "app": "Claude", "kind": "chat"}] * 10
        rows.append({"t": T0, "idea": 1, "app": "WhatsApp", "would": False, "notes": []})
        # three of the twelve cases: he opened note a within a day (an "opened" row)
        for i in range(3):
            rows.append({"t": T0 + i * 3600 + 600, "idea": "opened", "note": "a"})
        s = labreport.summarize(rows, self.vault.get, baseline=0.1)
        self.assertEqual(s["idea1"]["would_show"], 12)
        self.assertEqual(s["idea1"]["opened_later"], 3)
        self.assertEqual(s["chat_looks"], 10)
        self.assertIn("Worth showing", s["idea1"]["verdict"])      # 25% and 2.5x chance
        self.assertIn("Not enough", s["idea2"]["verdict"])
        text = "\n".join(labreport.lines(s))
        self.assertIn("would have shown 12", text)
        self.assertNotIn("Terminal", text)

    def test_reread_counts_as_opened(self):
        self.vault.notes["a"].visits = 2
        self.vault.notes["a"].last_read = "2026-12-05 12:00:00"
        row = {"t": T0, "idea": 1, "would": True, "notes": ["a"], "visits": [1]}
        s = labreport.summarize([row] * 12, self.vault.get, baseline=0.0)
        self.assertEqual(s["idea1"]["opened_later"], 12)

    def test_verdict_bands(self):
        self.assertIn("Not enough", labreport.verdict(9, 9, 0.0))
        self.assertIn("Maybe", labreport.verdict(20, 3, 0.1))
        self.assertIn("Maybe", labreport.verdict(20, 6, 0.4))        # 30% but not above chance
        self.assertIn("Not worth", labreport.verdict(20, 1, 0.0))

    def test_baseline_and_log_reading(self):
        notes = [note("a", last="2026-12-06 10:00:00"), note("b", last="2026-10-01 10:00:00")]
        self.assertEqual(labreport.baseline_share(notes, T0, T0 + 6 * DAY), 0.5)
        p = self.dir / "x.jsonl"
        p.write_text('{"idea": 1, "t": 1}\nnot json\n{"nope": 1}\n')
        self.assertEqual(len(labreport.read_rows(p)), 1)
        self.assertEqual(labreport.read_rows(self.dir / "missing.jsonl"), [])


class ReadOnlyReport(unittest.TestCase):
    def test_the_report_reads_note_files_and_never_the_index(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "vault"
            (root / "Valuation").mkdir(parents=True)
            (root / "Valuation" / "a.md").write_text(
                "---\nid: abc123\ntitle: Terminal growth\nvisits: 3\n"
                "last_read: 2026-12-06T10:00\n---\n# Terminal growth\nbody\n", encoding="utf-8")
            (root / "Valuation" / "bad.md").write_text("no front matter\n", encoding="utf-8")
            (root / ".hidden").mkdir()
            (root / ".hidden" / "x.md").write_text("---\nid: zzz\n---\n", encoding="utf-8")
            before = sorted((p.name, p.stat().st_mtime_ns) for p in root.rglob("*"))
            notes = labreport.ReadOnlyNotes(root)
            self.assertEqual(sorted(notes.notes), ["abc123"])
            self.assertEqual(notes.get("ABC123").visits, 3)
            self.assertTrue(notes.get("abc123").last_read.startswith("2026-12-06"))
            self.assertIsNone(notes.get("zzz"))
            self.assertEqual(len(notes.recent()), 1)
            after = sorted((p.name, p.stat().st_mtime_ns) for p in root.rglob("*"))
            self.assertEqual(before, after)                 # nothing written, no .index.db
            self.assertFalse((root / ".index.db").exists())
            self.assertEqual(labreport.ReadOnlyNotes(Path(d) / "missing").notes, {})

    def test_the_script_does_not_open_the_vault_class(self):
        src = (Path(__file__).resolve().parent.parent / "scripts" / "lab_report.py").read_text()
        self.assertNotIn("Vault(", src)
        self.assertIn("ReadOnlyNotes", src)


if __name__ == "__main__":
    unittest.main()
