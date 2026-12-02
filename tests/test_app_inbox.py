"""The controller's free paths that run with no Claude: search without a brain, and the
inbox Jarvis (or any script) writes to, data/heard.jsonl. A plain object stands in for
the Controller: no window, no Qt, no Windows call, no real vault or data folder."""
import json
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secondbrain import config, store  # noqa: E402
from secondbrain.app import Controller  # noqa: E402


def fake_controller(**extra):
    cards = []
    fake = types.SimpleNamespace(
        vault=None, cfg=config.load(Path(tempfile.gettempdir()) / "sb-none.toml"),
        bus=types.SimpleNamespace(card=types.SimpleNamespace(emit=cards.append)),
        cards=cards, paused=False, brain=None, **extra)
    fake._ensure_vault = lambda: Controller._ensure_vault(fake)
    return fake


class SearchWithoutBrainTest(unittest.TestCase):
    def test_search_works_in_a_dry_run_demo_or_without_a_key(self):
        # Before: the vault was opened only with the brain, so search (free, local) said
        # "Your notes aren't loaded yet. Try again in a moment." for ever.
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "vault"
            v = store.Vault(root, [])
            v.save_article(title="Discounted cash flow basics",
                           text="A DCF values a firm by its future cash flows.")
            v.close()
            fake = fake_controller()
            with mock.patch.object(config, "VAULT", root):
                Controller.on_search(fake, "cash flow")
                deadline = time.monotonic() + 10
                while not fake.cards and time.monotonic() < deadline:
                    time.sleep(0.02)
            self.assertEqual(len(fake.cards), 1)
            self.assertIn("Discounted cash flow basics", json.dumps(fake.cards[0], default=str))
            fake.vault.close()


class FakeBrain:
    def __init__(self):
        self.heard_lines, self.asked = [], []

    def heard(self, text):
        self.heard_lines.append(text)

    def ask(self, text):
        self.asked.append(text)


class HeardInboxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / "heard.jsonl"
        self.app = fake_controller(_heard_file=self.file, _heard_pos=0)
        self.app.brain = FakeBrain()
        self.app._do_by_voice = lambda which: self.app.cards.append({"do": which})

    def tearDown(self):
        self.tmp.cleanup()

    def check(self):
        Controller._check_heard(self.app)

    def test_a_half_written_line_waits_for_the_rest(self):
        line = json.dumps({"kind": "ask", "text": "what does this formula do?"}) + "\n"
        self.file.write_text(line[:20], encoding="utf-8")
        self.check()
        with open(self.file, "a", encoding="utf-8") as f:
            f.write(line[20:])
        self.check()
        self.assertEqual(self.app.brain.asked, ["what does this formula do?"])

    def test_a_byte_order_mark_does_not_lose_the_first_line(self):
        # Windows PowerShell 5 `Add-Content -Encoding UTF8` starts a new file with one.
        self.file.write_bytes(b"\xef\xbb\xbf" + b'{"kind": "heard", "text": "hello"}\r\n')
        self.check()
        self.assertEqual(self.app.brain.heard_lines, ["hello"])

    def test_text_that_isnt_utf8_never_jams_the_inbox(self):
        # Windows PowerShell 5 `>>` writes UTF-16. Before: an exception every second and
        # every later line stuck behind it.
        self.file.write_bytes('{"kind": "heard", "text": "a"}\r\n'.encode("utf-16"))
        self.check()
        with open(self.file, "ab") as f:
            f.write(b'\n{"kind": "heard", "text": "later"}\n')
        self.check()
        self.assertIn("later", self.app.brain.heard_lines)

    def test_a_bad_which_skips_one_line_only(self):
        self.file.write_text('{"kind": "do", "which": 1e999}\n'
                             '{"kind": "heard", "text": "after"}\n', encoding="utf-8")
        self.check()
        self.assertEqual(self.app.brain.heard_lines, ["after"])


if __name__ == "__main__":
    unittest.main()
