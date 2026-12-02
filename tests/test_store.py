"""Tests for secondbrain.store. Temp folders only, fake clock, no network."""

import hashlib
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import secondbrain.store as store  # noqa: E402
from secondbrain.store import Vault, canonical_url  # noqa: E402

TOPICS = ["Valuation and corporate finance", "Markets", "Python"]


class FakeClock:
    def __init__(self, start=datetime(2026, 11, 19, 14, 5)):
        self.now = start
        self._lock = threading.Lock()

    def __call__(self):
        with self._lock:
            return self.now

    def advance(self, minutes=0, days=0):
        with self._lock:
            self.now += timedelta(minutes=minutes, days=days)


def words(prefix, n, extra=""):
    return " ".join(f"{prefix}{i}" for i in range(n)) + (" " + extra if extra else "")


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "vault"
        self.clock = FakeClock()
        self.v = Vault(self.root, TOPICS, clock=self.clock)

    def tearDown(self):
        self.v.close()
        self._tmp.cleanup()

    def reopen(self):
        self.v.close()
        self.v = Vault(self.root, TOPICS, clock=self.clock)


class TestSaveAndRead(Base):
    def test_save_and_read_back(self):
        n = self.v.save_article(
            title="Why terminal growth matters", text="First paragraph.\n\nSecond paragraph.",
            url="https://example.com/a", summary="Growth drives value.",
            key_points=["g below risk free", "check reinvestment"],
            topic="Valuation and corporate finance", entities=["Damodaran", "WACC"])
        self.assertEqual(len(n.id), 12)
        self.assertEqual(n.path, self.root / "Valuation and corporate finance" / "why-terminal-growth-matters.md")
        raw = n.path.read_text(encoding="utf-8")
        self.assertTrue(raw.startswith("---\nid: "))
        self.assertIn('title: "Why terminal growth matters"', raw)
        self.assertIn("url: https://example.com/a\n", raw)
        self.assertIn('entities: ["Damodaran", "WACC"]', raw)
        self.assertIn("first_read: 2026-11-19T14:05", raw)
        self.assertIn("## Key points\n\n- g below risk free\n", raw)
        g = self.v.get(n.id)
        self.assertEqual(g.title, "Why terminal growth matters")
        self.assertEqual(g.url, "https://example.com/a")
        self.assertEqual(g.summary, "Growth drives value.")
        self.assertEqual(g.key_points, ["g below risk free", "check reinvestment"])
        self.assertEqual(g.text, "First paragraph.\n\nSecond paragraph.")
        self.assertEqual(g.entities, ["Damodaran", "WACC"])
        self.assertEqual(g.visits, 1)
        self.assertEqual(g.kind, "article")
        self.assertEqual(g.source, "fetched")
        self.assertEqual(self.v.find_by_url("https://www.example.com/a/").id, n.id)
        self.assertIsNone(self.v.get("000000000000"))

    def test_resave_merges_and_bumps_visits(self):
        p1 = "Terminal growth should not exceed the risk free rate over the long run."
        p2 = "Reinvestment must be consistent with growth and return on capital."
        n = self.v.save_article(title="TG", text=f"{p1}\n\n{p2}", url="https://example.com/tg",
                                summary="old summary", topic="Markets")
        self.clock.advance(minutes=30)
        near = p2.replace("consistent", "consistant")  # one letter off: >= 0.9 similar
        n2 = self.v.save_article(title="TG", text=f"  {p1.upper()}  \n\n{near}\n\nA brand new paragraph here.",
                                 url="https://example.com/tg", summary="", topic="Unsorted")
        self.assertEqual(n2.id, n.id)
        self.assertEqual(n2.visits, 2)
        self.assertEqual(n2.first_read, "2026-11-19T14:05")
        self.assertEqual(n2.last_read, "2026-11-19T14:35")
        self.assertEqual(n2.summary, "old summary")
        self.assertEqual(n2.topic, "Markets")
        self.assertEqual(n2.text.split("\n\n"), [p1, p2, "A brand new paragraph here."])
        n3 = self.v.save_article(title="TG", text="", url="https://example.com/tg", summary="new summary")
        self.assertEqual(n3.summary, "new summary")
        self.assertEqual(self.v.get(n.id).visits, 3)

    def test_fetched_replaces_screen_text(self):
        n = self.v.save_article(title="Pay", text="ocr junk line", url="https://p.com/x", source="screen")
        n2 = self.v.save_article(title="Pay", text="Clean fetched text.", url="https://p.com/x", source="fetched")
        self.assertEqual(n2.id, n.id)
        self.assertEqual(n2.text, "Clean fetched text.")
        self.assertEqual(n2.source, "fetched")

    def test_tracking_params_same_note(self):
        a = "HTTPS://WWW.Example.com/post/?utm_source=x&id=3&fbclid=abc#frag"
        b = "https://example.com/post?id=3&gclid=zz&si=q&ref=tw"
        self.assertEqual(canonical_url(a), "https://example.com/post?id=3")
        self.assertEqual(canonical_url(b), "https://example.com/post?id=3")
        n1 = self.v.save_article(title="Post", text="Body one.", url=a)
        n2 = self.v.save_article(title="Post", text="Body two.", url=b)
        self.assertEqual(n1.id, n2.id)
        self.assertEqual(n2.visits, 2)
        self.assertEqual(self.v.stats()["notes"], 1)

    def test_no_url_keyed_by_title(self):
        n1 = self.v.save_article(title="My Notes On WACC", text="one", url=None, source="voice")
        n2 = self.v.save_article(title="my notes on wacc!", text="two", url=None, source="voice")
        n3 = self.v.save_article(title="Other title", text="three")
        self.assertEqual(n1.id, n2.id)
        self.assertEqual(n2.visits, 2)
        self.assertNotEqual(n1.id, n3.id)
        self.assertIsNone(self.v.get(n1.id).url)

    def test_append_text(self):
        n = self.v.save_article(title="Paywall", text="Para one is here.", url="https://pw.com/a", source="screen")
        self.assertEqual(self.v.append_text(n.id, "Para one is here.\n\nPara two is new."), 1)
        self.assertEqual(self.v.append_text(n.id, "para TWO is   new.\n\nPara three.\n\nPara four."), 2)
        self.assertEqual(self.v.append_text(n.id, ""), 0)
        self.assertEqual(self.v.append_text("nope00000000", "x"), 0)
        self.assertEqual(self.v.get(n.id).text.count("\n\n"), 3)
        self.assertEqual(self.v.get(n.id).visits, 1)

    def test_unknown_topic_goes_to_unsorted(self):
        n = self.v.save_article(title="Crypto stuff", text="text", topic="Crypto Things")
        self.assertEqual(n.topic, "Unsorted")
        self.assertEqual(n.path.parent.name, "Unsorted")
        lines = (self.root / ".proposed_topics.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(lines[-1])["topic"], "Crypto Things")
        m = self.v.save_article(title="Py", text="text", topic="python")  # case-insensitive match
        self.assertEqual(m.topic, "Python")
        self.assertEqual(self.v.topics_in_use(), {"Unsorted": 1, "Python": 1})

    def test_topic_change_moves_file(self):
        n = self.v.save_article(title="Mover", text="unique wombat text", url="https://m.com/1", topic="Markets")
        old = n.path
        n2 = self.v.save_article(title="Mover", text="", url="https://m.com/1", topic="Python")
        self.assertFalse(old.exists())
        self.assertTrue(n2.path.exists())
        self.assertEqual(n2.path.parent.name, "Python")
        res = self.v.search("wombat")
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0].path, n2.path)
        self.assertEqual(self.v.stats()["notes"], 1)

    def test_filename_clash_gets_id_suffix(self):
        a = self.v.save_article(title="Same Title", text="a", url="https://a.com/1")
        b = self.v.save_article(title="Same Title", text="b", url="https://b.com/1")
        self.assertNotEqual(a.path, b.path)
        self.assertEqual(b.path.name, f"same-title-{b.id[:6]}.md")
        self.assertEqual(self.v.get(a.id).text, "a")
        self.assertEqual(self.v.get(b.id).text, "b")


class TestMergeSpeed(unittest.TestCase):
    """Merging a screenful into a long note held the vault's lock for 20 s and more when
    the note was tables of numbers (every pair was compared letter by letter)."""

    def blocks(self, rng, n):
        labels = ["Revenue", "Cost of goods", "Gross profit", "EBITDA", "Net income"]
        return ["\n".join(f"{rng.choice(labels)} " + " ".join(
            f"{rng.randint(100, 99999):,}" for _ in range(8)) for _ in range(6)) for _ in range(n)]

    def test_table_blocks_skip_most_slow_comparisons(self):
        import difflib
        import random
        from unittest import mock
        rng = random.Random(2)
        saved, new = self.blocks(rng, 120), self.blocks(rng, 20)
        calls = []
        real = difflib.SequenceMatcher
        with mock.patch.object(store.difflib, "SequenceMatcher",
                               lambda *a, **k: calls.append(1) or real(*a, **k)):
            merged, added = store._merge_paragraphs(saved, new)
        self.assertEqual(added, 20)
        self.assertLess(len(calls), 0.5 * 120 * 20)

    def test_long_near_duplicates_are_still_known(self):
        para = " ".join(f"word{i} and the model says {i}" for i in range(12))
        near = para.replace("model", "rnodel", 3)        # an OCR misread, three times
        merged, added = store._merge_paragraphs([para], [near])
        self.assertEqual(added, 0)


class TestSearch(Base):
    def test_body_title_exclude_limit_cap(self):
        a = self.v.save_article(title="Aardvark valuation", text="The beta of a firm measures market risk.",
                                url="https://s.com/a")
        b = self.v.save_article(title="Other", text="Nothing about that animal, only beta coefficients.",
                                url="https://s.com/b")
        self.assertEqual({p.note_id for p in self.v.search("aardvark")}, {a.id})  # title only
        self.assertEqual({p.note_id for p in self.v.search("beta")}, {a.id, b.id})  # body
        self.assertEqual({p.note_id for p in self.v.search("beta", exclude_ids=(a.id,))}, {b.id})
        self.assertEqual(len(self.v.search("beta", limit=1)), 1)
        # porter stemming: "measuring" matches "measures"
        self.assertEqual(self.v.search("measuring")[0].note_id, a.id)
        # long note with many chunks: at most 2 passages per note
        long_text = "\n\n".join(words(f"w{i}x", 150, "zebra") for i in range(10))
        c = self.v.save_article(title="Zebra long", text=long_text, url="https://s.com/c")
        self.assertGreaterEqual(self.v.stats()["chunks"], 8)
        for i in range(3):
            self.v.save_article(title=f"Z{i}", text="a zebra crossing", url=f"https://s.com/z{i}")
        res = self.v.search("zebra", limit=10)
        per = {}
        for p in res:
            per[p.note_id] = per.get(p.note_id, 0) + 1
        self.assertEqual(per[c.id], 2)
        self.assertTrue(all(v <= 2 for v in per.values()))
        self.assertEqual(len(self.v.search("zebra", limit=3)), 3)
        self.assertTrue(all(isinstance(p.score, float) for p in res))
        # passage text is an exact slice of the stored note
        stored = self.v.get(c.id).text
        for p in res:
            if p.note_id == c.id:
                self.assertIn(p.text, stored)

    def test_list_query_and_phrases(self):
        a = self.v.save_article(title="Cost of capital", text="The weighted average cost of capital is key.")
        res = self.v.search(["weighted average", "nothing", "", "the"])
        self.assertEqual(res[0].note_id, a.id)
        self.assertEqual(self.v.search(["the", "of", "and"]), [])

    def test_hostile_input_never_raises(self):
        self.v.save_article(title="Plain", text="Some ordinary text about near and far markets.")
        hostile = ['"', "*", "(", ")", "NEAR", "AND", "OR", "NOT", "NEAR(a b)", '"unclosed', "a*b",
                   "title:plain", "col:x", "^start", "-x", "+y", "{a b}", "\u0000", "😀🔥🚀", "",
                   "   ", "the and of", "x" * 5000, ("markets " + '"*()^:{}' * 600)[:5000],
                   ["", '"', "AND", "*", None, 42], [], ("near",), None, 12345]
        for q in hostile:
            with self.subTest(q=str(q)[:30]):
                r = self.v.search(q)
                self.assertIsInstance(r, list)
        self.assertEqual(self.v.search(""), [])
        self.assertEqual(self.v.search("the and of"), [])
        self.assertEqual(self.v.search("NEAR"), [])  # a stop word on its own
        self.assertTrue(self.v.search(("markets " + '"*()^:{}' * 600)[:5000]))


class TestReindex(Base):
    def test_hand_edit_picked_up_and_unknown_keys_kept(self):
        n = self.v.save_article(title="Edited", text="Original text.", url="https://e.com/1",
                                summary="A summary.")
        raw = n.path.read_text(encoding="utf-8")
        raw = raw.replace("visits: 1\n", "visits: 1\nrating: 5\ncustom: [\"x\"]\n")
        raw = raw.replace("## Summary\n\nA summary.\n\n", "")  # owner deleted a section
        raw = raw.replace("Original text.", "Original text.\n\n\n\nQuokka sanctuary visit.")
        with open(n.path, "w", encoding="utf-8", newline="\r\n") as f:  # Windows line endings
            f.write(raw)
        st = n.path.stat()
        os.utime(n.path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        self.reopen()
        res = self.v.search("quokka")
        self.assertEqual(len(res), 1)
        g = self.v.get(n.id)
        self.assertEqual(g.summary, "")
        self.assertEqual(g.text, "Original text.\n\nQuokka sanctuary visit.")
        self.v.save_article(title="Edited", text="More.", url="https://e.com/1")
        raw2 = n.path.read_text(encoding="utf-8")
        self.assertIn("rating: 5\n", raw2)
        self.assertIn('custom: ["x"]\n', raw2)
        self.assertNotIn("\r", raw2)
        self.assertEqual(self.v.reindex(), 1)
        self.assertEqual(len(self.v.search("quokka")), 1)

    def test_rebuild_after_index_deleted(self):
        for i in range(5):
            self.v.save_article(title=f"Note {i}", text=f"pelican number {i}", url=f"https://r.com/{i}")
        before = self.v.stats()
        self.v.close()
        (self.root / ".index.db").unlink()
        self.v = Vault(self.root, TOPICS, clock=self.clock)
        self.assertEqual(self.v.stats(), before)
        self.assertEqual(len(self.v.search("pelican", limit=10)), 5)
        self.assertEqual(self.v.reindex(), 5)

    def test_corrupt_index_file_is_rebuilt(self):
        self.v.save_article(title="Keep", text="heron text")
        self.v.close()
        (self.root / ".index.db").write_bytes(b"this is not a database" * 100)
        with self.assertLogs("secondbrain.store", level="ERROR"):
            self.v = Vault(self.root, TOPICS, clock=self.clock)
        self.assertEqual(len(self.v.search("heron")), 1)

    def test_broken_file_skipped(self):
        self.v.save_article(title="Good", text="good ibis text")
        bad_dir = self.root / "Markets"
        bad_dir.mkdir(exist_ok=True)
        (bad_dir / "broken.md").write_text("no front matter here\nibis\n", encoding="utf-8")
        (bad_dir / "unclosed.md").write_text("---\nid: abc\ntitle: x\n\nibis\n", encoding="utf-8")
        self.v.close()
        with self.assertLogs("secondbrain.store", level="WARNING") as cm:
            self.v = Vault(self.root, TOPICS, clock=self.clock)
        self.assertTrue(any("broken.md" in m for m in cm.output))
        self.assertEqual(self.v.stats()["notes"], 1)
        with self.assertLogs("secondbrain.store", level="WARNING"):
            self.assertEqual(self.v.reindex(), 1)
        self.assertEqual(len(self.v.search("ibis")), 1)

    def test_deleted_file_dropped(self):
        n = self.v.save_article(title="Gone", text="osprey")
        n.path.unlink()
        self.assertIsNone(self.v.get(n.id))
        self.reopen()
        self.assertEqual(self.v.search("osprey"), [])
        self.assertEqual(self.v.stats()["notes"], 0)


class TestJournalUnicodeThreads(Base):
    def test_journal(self):
        j1 = self.v.add_journal("Learned a WACC lesson in the model.", app="Excel", topic="Valuation and corporate finance")
        self.clock.advance(minutes=25)
        j2 = self.v.add_journal("Remember to check   the beta\nsource.", topic="Nope topic")
        self.assertEqual(j1.id, j2.id)
        path = self.root / "Journal" / "2026-11-19.md"
        self.assertEqual(j2.path, path)
        self.assertEqual(j2.kind, "journal")
        self.assertEqual(j2.visits, 2)
        raw = path.read_text(encoding="utf-8")
        self.assertIn("- 14:05 [Excel] Learned a WACC lesson in the model.\n", raw)
        self.assertIn("- 14:30 Remember to check the beta source.\n", raw)
        self.assertIn('topics: ["Valuation and corporate finance"]', raw)
        self.assertEqual(self.v.search("wacc")[0].note_id, j1.id)
        self.clock.advance(days=1)
        j3 = self.v.add_journal("Next day note.")
        self.assertEqual(j3.path.name, "2026-11-20.md")
        self.assertNotEqual(j3.id, j1.id)
        self.assertEqual(self.v.topics_in_use(), {})
        self.reopen()
        self.assertEqual(self.v.get(j1.id).text.count("\n"), 1)
        with self.assertRaises(ValueError):
            self.v.add_journal("   ")

    def test_hindi_unicode_round_trip(self):
        title = "मूल्यांकन का महत्व"
        text = "पूंजी की लागत बहुत महत्वपूर्ण है।\n\nCafé naïve résumé 漢字 😀."
        n = self.v.save_article(title=title, text=text, entities=["दामोदरन"], topic="Markets")
        self.assertTrue(n.path.name.startswith("note-"))
        g = self.v.get(n.id)
        self.assertEqual(g.title, title)
        self.assertEqual(g.text, text)
        self.assertEqual(g.entities, ["दामोदरन"])
        self.assertEqual(self.v.search("लागत")[0].note_id, n.id)
        self.assertEqual(self.v.search("महत्व")[0].note_id, n.id)
        self.assertEqual(self.v.search("resume")[0].note_id, n.id)
        other = self.v.save_article(title="दूसरा लेख", text="अलग")
        self.assertNotEqual(other.id, n.id)
        self.reopen()
        self.assertEqual(self.v.get(n.id).text, text)

    def test_two_threads(self):
        errors = []

        def worker(tag):
            try:
                for i in range(15):
                    self.v.save_article(title=f"{tag} {i}", text=f"{tag} paragraph {i} kestrel",
                                        url=f"https://t.com/{tag}/{i}")
                    self.v.save_article(title="Shared", text=" ".join(hashlib.sha1(f"{tag}{i}{k}".encode()).hexdigest()[:10]
                                                  for k in range(6)),
                                        url="https://t.com/shared")
                    self.v.search("kestrel")
            except Exception as exc:  # report failures from the thread
                errors.append(exc)

        ts = [threading.Thread(target=worker, args=(t,)) for t in ("alpha", "beta")]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(errors, [])
        shared = self.v.find_by_url("https://t.com/shared")
        self.assertEqual(shared.visits, 30)
        self.assertEqual(shared.text.count("\n\n") + 1, 30)
        self.assertEqual(self.v.stats()["notes"], 31)
        self.assertEqual(self.v.reindex(), 31)
        self.assertEqual(list(self.root.rglob("*.tmp")), [])

    def test_recent_and_stats(self):
        a = self.v.save_article(title="First", text="one two three")
        self.clock.advance(minutes=1)
        b = self.v.save_article(title="Second", text="four five")
        self.clock.advance(minutes=1)
        self.v.save_article(title="First", text="six")
        self.assertEqual([n.id for n in self.v.recent()], [a.id, b.id])
        self.assertEqual(len(self.v.recent(1)), 1)
        s = self.v.stats()
        self.assertEqual(s["notes"], 2)
        self.assertEqual(s["words"], 6)
        self.assertGreaterEqual(s["chunks"], 2)


if __name__ == "__main__":
    unittest.main()
