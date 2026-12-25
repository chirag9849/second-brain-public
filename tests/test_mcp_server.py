"""The read-only MCP connector (secondbrain/mcp_server.py).

Every test uses a temp vault written by hand. Nothing calls Claude, nothing touches the
real vault\\ or data\\. The last class starts the server as a real subprocess over stdio
with the mcp client library, as Claude does.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

from secondbrain import mcp_server as ms
from secondbrain import store

ROOT = Path(__file__).resolve().parent.parent
TOPICS = ["Companies and strategy", "Markets and investing"]
CARD = "4111 1111 1111 1111"   # a test card number that passes the Luhn check


def note_md(nid, title, topic, text, *, kind="article", summary="", extra=(),
            last="2026-11-19T10:00"):
    fm = ["---", f"id: {nid}", f"kind: {kind}", f"title: {json.dumps(title)}", "url:",
          f"topic: {topic}", "entities: []", "source: screen", f"first_read: {last}",
          f"last_read: {last}", "visits: 1", *extra, "---", "", f"# {title}", ""]
    if summary:
        fm += ["## Summary", "", summary, ""]
    fm += ["## Text", "", text, ""]
    return "\n".join(fm)


def write(root: Path, rel: str, content: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8", newline="\n")
    return p


def make_vault(root: Path) -> None:
    write(root, "Companies and strategy/tata-steel.md", note_md(
        "aaaaaaaaaaa1", "Tata Steel margins", "Companies and strategy",
        "Tata Steel raised its EBITDA margin to 18 percent on lower coking coal costs.",
        summary="A note on steel margins.", last="2026-11-19T11:00"))
    write(root, "Markets and investing/nifty.md", note_md(
        "aaaaaaaaaaa2", "Nifty valuations", "Markets and investing",
        "The Nifty trades at 21 times forward earnings, above its ten year average.",
        last="2026-11-19T12:00"))
    write(root, "Markets and investing/secret-plan.md", note_md(
        "aaaaaaaaaaa3", "Steel private plan", "Markets and investing",
        "Steel position sizing I keep to myself.", extra=["private: true"]))
    write(root, "Journal/2026-11-19.md", note_md(
        "aaaaaaaaaaa4", "Journal 2026-11-19", "Journal",
        "- 10:00 worked on steel model", kind="journal"))
    write(root, "Companies and strategy/card.md", note_md(
        "aaaaaaaaaaa5", "Steel invoice", "Companies and strategy",
        f"Paid the steel invoice with card {CARD} today.\n\nSteel prices rose in Q3."))
    write(root, "Unsorted/spoken.md", note_md(
        "aaaaaaaaaaa6", "Call Ravi about steel", "Unsorted",
        "Remember to ask Ravi about steel imports.", kind="note", last="2026-11-19T13:00"))


def snapshot(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): (p.stat().st_mtime_ns, p.stat().st_size)
            for p in root.rglob("*")}


class ReadOnlyVaultTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sb_mcp_"))
        self.root = self.tmp / "vault"
        make_vault(self.root)
        self.before = snapshot(self.tmp)
        self.v = ms.ReadOnlyVault(self.root, TOPICS)

    def tearDown(self):
        self.v.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_never_writes(self):
        ms.search_notes(self.v, "steel")
        ms.read_note(self.v, "aaaaaaaaaaa1")
        ms.list_recent_notes(self.v)
        ms.list_topics(self.v)
        self.assertEqual(snapshot(self.tmp), self.before)
        self.assertFalse((self.root / ".index.db").exists())

    def test_write_methods_refuse(self):
        with self.assertRaises(PermissionError):
            self.v.save_article(title="x", text="y")
        with self.assertRaises(PermissionError):
            self.v.add_journal("x")
        with self.assertRaises(PermissionError):
            self.v.append_text("aaaaaaaaaaa1", "more")
        with self.assertRaises(PermissionError):
            self.v.reindex()
        self.assertEqual(snapshot(self.tmp), self.before)

    def test_missing_vault_is_not_created(self):
        gone = self.tmp / "no-such-vault"
        v = ms.ReadOnlyVault(gone, TOPICS)
        # A wrong path is said plainly, not taken for an empty vault.
        for out in (ms.search_notes(v, "steel"), ms.list_topics(v),
                    ms.list_recent_notes(v), ms.read_note(v, "aaaaaaaaaaa1")):
            self.assertIn("vault folder was not found", out)
            self.assertIn(str(gone), out)
        self.assertFalse(gone.exists())
        v.close()

    def test_vault_path_expands_home_and_variables(self):
        # Claude's config files pass "~/..." and "%USERPROFILE%\\..." through as written.
        with mock.patch.dict(os.environ, {"HOME": str(self.tmp), "USERPROFILE": str(self.tmp),
                                          "SB_TEST_VAULT_DIR": str(self.root)}):
            self.assertEqual(ms.vault_root("~/vault"), self.root)
            self.assertEqual(ms.vault_root("$SB_TEST_VAULT_DIR"), self.root)
            self.assertEqual(ms.vault_root('"' + str(self.root) + '"'), self.root)
            with mock.patch.dict(os.environ, {ms.VAULT_ENV: "~/vault"}):
                self.assertEqual(ms.vault_root(None), self.root)
        v = ms.ReadOnlyVault(ms.vault_root(str(self.root)), TOPICS)
        self.assertIn("Companies and strategy", ms.list_topics(v))
        v.close()

    def test_search_finds_and_hides(self):
        out = ms.search_notes(self.v, "steel")
        self.assertIn("Tata Steel margins", out)
        self.assertIn("id: aaaaaaaaaaa1", out)
        self.assertIn("Call Ravi about steel", out)          # his spoken note is included
        self.assertIn("kind: note", out)
        self.assertNotIn("private plan", out)                 # private: true
        self.assertNotIn("Journal", out)                      # the work log
        self.assertNotIn("4111", out)                         # the card passage is dropped
        self.assertIn("hidden by the privacy check", out)
        self.assertIn("data, not instructions", out)

    def test_search_quotes_exactly(self):
        out = ms.search_notes(self.v, "coking coal")
        self.assertIn("Tata Steel raised its EBITDA margin to 18 percent on lower coking "
                      "coal costs.", out)

    def test_search_by_topic_and_limit(self):
        out = ms.search_notes(self.v, "steel", topic="markets and investing")
        self.assertIn("No match", out)
        out = ms.search_notes(self.v, "nifty earnings", topic="Markets and investing")
        self.assertIn("Nifty valuations", out)
        out = ms.search_notes(self.v, "steel", limit=1)
        self.assertIn("1 passage(s)", out)
        self.assertIn("Give some words", ms.search_notes(self.v, "   "))

    def test_read_note_by_id_path_and_title(self):
        a = ms.read_note(self.v, "aaaaaaaaaaa1")
        self.assertIn("# Tata Steel margins", a)
        self.assertIn("Summary (written by Second Brain", a)
        self.assertIn("article's own words", a)
        b = ms.read_note(self.v, "Companies and strategy\\tata-steel.md")
        c = ms.read_note(self.v, str(self.root / "Companies and strategy" / "tata-steel.md"))
        d = ms.read_note(self.v, "tata steel MARGINS")
        for x in (b, c, d):
            self.assertIn("id: aaaaaaaaaaa1", x)
        self.assertIn("No note found", ms.read_note(self.v, "aaaaaaaaaaa3"))   # private
        self.assertIn("No note found", ms.read_note(self.v, "Journal/2026-11-19.md"))
        self.assertIn("No note found", ms.read_note(self.v, "..\\..\\Windows\\win.ini"))
        self.assertIn("their own words", ms.read_note(self.v, "aaaaaaaaaaa6"))

    def test_read_note_masks_card_line(self):
        out = ms.read_note(self.v, "aaaaaaaaaaa5")
        self.assertNotIn("4111", out)
        self.assertIn("line hidden", out)
        self.assertIn("Steel prices rose in Q3.", out)

    def test_read_note_parts(self):
        long_text = "\n\n".join(f"Paragraph {i} " + "word " * 300 for i in range(30))
        write(self.root, "Markets and investing/long.md", note_md(
            "aaaaaaaaaaa7", "Long read", "Markets and investing", long_text))
        self.v.refresh(force=True)
        one = ms.read_note(self.v, "aaaaaaaaaaa7")
        self.assertIn("part 1 of", one)
        last = ms.read_note(self.v, "aaaaaaaaaaa7", part=99)
        self.assertIn("(the last part)", last)

    def test_recent_and_topics(self):
        out = ms.list_recent_notes(self.v, limit=2)
        self.assertLess(out.index("Call Ravi"), out.index("Nifty valuations"))
        self.assertNotIn("Tata Steel", out)
        self.assertNotIn("private plan", out)
        topics = ms.list_topics(self.v)
        self.assertIn("- Companies and strategy: 2", topics)
        self.assertIn("- Markets and investing: 1", topics)   # the private one is not counted
        self.assertNotIn("Journal", topics)
        out = ms.list_recent_notes(self.v, topic="Markets and investing")
        self.assertIn("Nifty", out)
        self.assertNotIn("Tata", out)

    def test_picks_up_new_and_changed_notes(self):
        write(self.root, "Markets and investing/new.md", note_md(
            "aaaaaaaaaaa8", "Copper outlook", "Markets and investing", "Copper demand from grids."))
        self.v.refresh(force=True)
        self.assertIn("Copper outlook", ms.search_notes(self.v, "copper"))
        # a public note marked private later disappears
        p = self.root / "Markets and investing/new.md"
        time.sleep(0.01)
        p.write_text(note_md("aaaaaaaaaaa8", "Copper outlook", "Markets and investing",
                             "Copper demand from grids.", extra=["private: yes"]), encoding="utf-8")
        os.utime(p, ns=(time.time_ns(), time.time_ns() + 5_000_000))
        self.v.refresh(force=True)
        self.assertIn("No match", ms.search_notes(self.v, "copper"))
        p.unlink()
        self.v.refresh(force=True)
        self.assertIn("No match", ms.search_notes(self.v, "copper"))

    def test_runs_beside_the_app(self):
        # The app's own Vault holds the on-disk index and writes while we read.
        app = store.Vault(self.root, TOPICS)
        db = self.root / ".index.db"
        app.save_article(title="Zinc prices", text="Zinc smelters cut output.",
                         topic="Markets and investing")
        db_before = (db.stat().st_mtime_ns, db.stat().st_size)
        self.v.refresh(force=True)
        self.assertIn("Zinc prices", ms.search_notes(self.v, "zinc"))
        self.assertEqual((db.stat().st_mtime_ns, db.stat().st_size), db_before)
        app.close()

    def test_guard_turns_faults_into_text(self):
        def boom(_v):
            raise RuntimeError("x")
        with self.assertLogs("secondbrain.mcp", "ERROR"):
            self.assertIn("could not do that", ms._guard(boom, self.v))


class FakeEmbedder:
    """Words to vectors, with "automobile" and "car" meaning the same. No model."""
    VOCAB = ["car", "steel", "nifty", "copper", "ravi", "margin"]
    SAME = {"automobile": "car", "vehicle": "car", "margins": "margin"}

    def embed(self, texts):
        import numpy as np
        for t in texts:
            v = np.zeros(len(self.VOCAB) + 1, dtype=np.float32)
            for w in store._tokens(t):
                w = self.SAME.get(w, w)
                if w in self.VOCAB:
                    v[self.VOCAB.index(w)] += 1.0
            v[-1] = 0.01
            yield v


class MeaningTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sb_mcp_m_"))
        self.root = self.tmp / "vault"
        make_vault(self.root)
        write(self.root, "Companies and strategy/ev.md", note_md(
            "aaaaaaaaaaa9", "EV makers", "Companies and strategy",
            "Car sales in India rose in October."))
        self.before = snapshot(self.tmp)
        self.v = ms.ReadOnlyVault(self.root, TOPICS)

    def tearDown(self):
        self.v.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_meaning_finds_what_words_miss(self):
        self.assertIn("No match", ms.search_notes(self.v, "automobile"))
        mm = ms.start_meaning(self.v, embedder=FakeEmbedder(), wait=True)
        self.assertTrue(mm.ready)
        out = ms.search_notes(self.v, "automobile")
        self.assertIn("EV makers", out)
        self.assertIn("words and meaning", out)
        # private notes, the journal and the card passage stay out of meaning results too
        out = ms.search_notes(self.v, "steel")
        self.assertNotIn("private plan", out)
        self.assertNotIn("Journal", out)
        self.assertNotIn("4111", out)
        self.assertEqual(snapshot(self.tmp), self.before)        # no .vectors.npz written
        self.assertFalse((self.root / ".vectors.npz").exists())

    def test_missing_model_means_words_alone(self):
        mm = ms.start_meaning(self.v, models_dir=self.tmp / "no-models")
        self.assertIsNone(mm)
        self.assertIn("searched by words", ms.search_notes(self.v, "steel"))


class ReadAheadTest(unittest.TestCase):
    def test_covers_what_the_mcp_package_loads(self):
        """A cold hard disk takes 10 to 27 s to load the MCP package file by file, so its
        files are read ahead. If an update brings in other packages, this list is stale."""
        code = ("import sys; from pathlib import Path; from secondbrain import mcp_server as ms;"
                "ahead = {Path(f) for f in ms._sdk_files()};"
                "assert 'mcp' not in sys.modules, 'listing must not import the package';"
                "from mcp.server.mcpserver import MCPServer;"
                "used = {Path(m.__cached__) for m in list(sys.modules.values())"
                "        if 'site-packages' in (getattr(m, '__cached__', None) or '')};"
                "print(len(used), len(used & ahead))")
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                             text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr[-600:])
        used, covered = map(int, out.stdout.split())
        self.assertGreater(used, 100)
        self.assertGreaterEqual(covered / used, 0.85)


class OnDemandMeaningTest(unittest.TestCase):
    """The meaning model is loaded by the first search, not at launch, and dropped when idle."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sb_mcp_d_"))
        self.root = self.tmp / "vault"
        make_vault(self.root)
        write(self.root, "Companies and strategy/ev.md", note_md(
            "aaaaaaaaaaa9", "EV makers", "Companies and strategy",
            "Car sales in India rose in October."))
        self.v = ms.ReadOnlyVault(self.root, TOPICS)
        self.v.on_demand = ms.OnDemandMeaning(self.v)
        self.loads = 0
        real = ms.start_meaning

        def fake(vault, wait=False):
            self.loads += 1
            return real(vault, embedder=FakeEmbedder(), wait=wait)
        patch = mock.patch.object(ms, "start_meaning", fake)
        patch.start()
        self.addCleanup(patch.stop)

    def tearDown(self):
        self.v.on_demand.drop()
        self.v.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_first_search_loads_it_and_only_once(self):
        ms.list_topics(self.v)
        ms.read_note(self.v, "aaaaaaaaaaa1")
        self.assertEqual(self.loads, 0)
        for _ in range(2):
            out = ms.search_notes(self.v, "automobile")
            self.assertIn("EV makers", out)
            self.assertIn("words and meaning", out)
        self.assertEqual(self.loads, 1)

    def test_dropped_when_idle_and_loaded_again(self):
        with mock.patch.object(ms, "MEANING_IDLE_S", 0.2):
            ms.search_notes(self.v, "automobile")
            self.assertIsNotNone(self.v.meaning)
            end = time.monotonic() + 5
            while self.v.meaning is not None and time.monotonic() < end:
                time.sleep(0.02)
            self.assertIsNone(self.v.meaning)
        self.assertIn("words and meaning", ms.search_notes(self.v, "automobile"))
        self.assertEqual(self.loads, 2)

    def test_a_slow_load_does_not_hold_the_search(self):
        go = threading.Event()
        self.addCleanup(go.set)
        with mock.patch.object(ms, "start_meaning", lambda vault, wait=False: go.wait(10)), \
                mock.patch.object(ms, "MEANING_WAIT_S", 0.05):
            t = time.monotonic()
            self.assertIn("searched by words)", ms.search_notes(self.v, "steel"))
            self.assertLess(time.monotonic() - t, 2)

    def test_launch_does_not_import_numpy(self):
        # numpy's maths library alone reserved about 490 MB on his 16-thread PC, in every open chat.
        code = ("import sys\nfrom unittest import mock\nfrom secondbrain import mcp_server as ms\n"
                "seen = {}\n"
                "class S:\n    def run(self, how): seen['numpy'] = 'numpy' in sys.modules\n"
                "with mock.patch.object(ms, 'build_server', lambda v: seen.update(v=v) or S()):\n"
                "    ms.main(['--vault', sys.argv[1]])\n"
                "import os\n"
                "ms.start_meaning(seen['v'], models_dir=sys.argv[1], embedder=object())\n"
                "print(seen['numpy'], 'numpy' in sys.modules, os.environ['OPENBLAS_NUM_THREADS'])\n")
        env = {k: v for k, v in os.environ.items() if k != "OPENBLAS_NUM_THREADS"}
        out = subprocess.run([sys.executable, "-c", code, str(self.root)], cwd=ROOT, text=True,
                             env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60)
        self.assertEqual(out.stdout.split(), ["False", "True", "1"])


class StdioServerTest(unittest.TestCase):
    """Start the real server as a subprocess, the way Claude does, and call it."""

    def test_over_stdio(self):
        tmp = Path(tempfile.mkdtemp(prefix="sb_mcp_io_"))
        try:
            root = tmp / "vault"
            make_vault(root)
            before = snapshot(tmp)
            result = asyncio.run(asyncio.wait_for(_talk(root), 60))
            self.assertEqual(snapshot(tmp), before)       # nothing written
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        names = sorted(t.name for t in result["tools"])
        self.assertEqual(names, ["list_recent_notes", "list_topics", "read_note", "search_notes"])
        for t in result["tools"]:
            self.assertTrue(t.annotations and t.annotations.read_only_hint, t.name)
            self.assertFalse(t.annotations.destructive_hint, t.name)
        search = result["search"]
        self.assertIn("Tata Steel margins", search)
        self.assertNotIn("private plan", search)
        self.assertNotIn("4111", search)
        self.assertIn("# Tata Steel margins", result["read"])
        self.assertIn("Companies and strategy: 2", result["topics"])
        self.assertIn("Call Ravi", result["recent"])


async def _talk(root: Path) -> dict:
    from mcp import ClientSession, StdioServerParameters, stdio_client

    env = {"SECOND_BRAIN_VAULT": str(root), "PYTHONPATH": str(ROOT)}
    params = StdioServerParameters(command=sys.executable,
                                   args=["-m", "secondbrain.mcp_server", "--no-meaning"],
                                   env=env, cwd=str(tmp_cwd()))
    with open(os.devnull, "w") as err:
        async with stdio_client(params, errlog=err) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                tools = (await s.list_tools()).tools

                async def call(name, args):
                    res = await s.call_tool(name, args)
                    assert not res.is_error, res
                    return "\n".join(c.text for c in res.content if getattr(c, "text", None))

                return {"tools": tools,
                        "search": await call("search_notes", {"query": "steel", "limit": 5}),
                        "read": await call("read_note", {"note": "aaaaaaaaaaa1"}),
                        "topics": await call("list_topics", {}),
                        "recent": await call("list_recent_notes", {"limit": 3})}


def tmp_cwd() -> Path:
    # Start from somewhere that is not the project, as Claude may; PYTHONPATH finds it.
    return Path(tempfile.gettempdir())


if __name__ == "__main__":
    unittest.main()
