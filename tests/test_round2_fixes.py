"""Fixes from the second bug hunt (2026-12-02). Each is a bug fix that leaves ordinary
use as it was. No network beyond a local test server, no real vault or data folder, no
Claude, no Windows call."""
import http.server
import json
import math
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from secondbrain import actions, config, reader, store  # noqa: E402
from secondbrain import mcp_server as ms  # noqa: E402
from secondbrain.app import Controller  # noqa: E402
from secondbrain.privacy import Privacy  # noqa: E402

from test_app_inbox import FakeBrain, fake_controller  # noqa: E402
from test_mcp_server import TOPICS  # noqa: E402

WORKBOOK = "## Sheet: DCF  (rows 1-40)\n"


def offered(value: str) -> bool:
    return actions.clean({"kind": "excel_set", "cell": "C4", "sheet": "DCF", "value": value},
                         app_is_excel=True, workbook_path=r"C:\path\to\Model.xlsx",
                         workbook_text=WORKBOOK) is not None


class ReaderSpeedTest(unittest.TestCase):
    """A page full of unclosed tags made the old regexes scan to the end of the page for
    every tag: 160 KB took about 11 s, a full 3 MB page hours."""

    def test_unclosed_tags_are_fast(self):
        for piece in ("<script ", "<!--", "<style", "<a"):
            page = "<html><body><article>" + piece * 150_000 + "</article></body></html>"
            start = time.monotonic()
            reader._visible_text(page)
            with self.subTest(piece=piece):
                self.assertLess(time.monotonic() - start, 5.0)

    def test_same_text_as_the_old_regexes(self):
        import random
        rnd = random.Random(7)
        toks = ["<!--", "-->", "<script>", "</script>", "</SCRIPT >", "<style a=1>",
                "</style>", "<svg", "</svg\n>", "<template>", "</template>", "<scripts>",
                "<", ">", "<>", "word", " ", "<p>", "</p>", "&amp;", "<b", "<!---->"]
        for _ in range(3000):
            s = "".join(rnd.choice(toks) for _ in range(rnd.randint(0, 25)))
            self.assertEqual(reader._drop_comments(s), reader._COMMENT_RE.sub(" ", s))
            self.assertEqual(reader._drop_blocks(s), reader._DROP_BLOCKS_RE.sub(" ", s))
            self.assertEqual(reader._drop_tags(s), reader._TAG_RE.sub(" ", s))

    def test_an_ordinary_page(self):
        page = ("<html><head><style>p{}</style><script>var a='<p>';</script></head>"
                "<body><!-- x --><p>Hello &amp; welcome</p><svg><g/></svg></body></html>")
        self.assertEqual(reader._visible_text(page), "Hello & welcome")


class _Redirector(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/start":
            self.send_response(302)
            self.send_header("Location", "/inside")
            self.end_headers()
            return
        body = b"<html><body><p>inside</p></body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class RedirectGuardTest(unittest.TestCase):
    def test_a_redirect_to_a_private_address_is_refused(self):
        server = http.server.HTTPServer(("127.0.0.1", 0), _Redirector)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            base = "http://127.0.0.1:%d" % server.server_port
            # The first address counts as public here; the redirect target as private.
            with mock.patch.object(reader, "_resolves_private", lambda u: u.endswith("/inside")), \
                    mock.patch.object(reader, "looks_fetchable", lambda u: True), \
                    mock.patch.dict("os.environ", {"NO_PROXY": "*", "no_proxy": "*"}):
                with self.assertRaises(reader._BlockedRedirect):
                    reader._default_fetcher(base + "/start", 5)
        finally:
            server.shutdown()
            server.server_close()


class InboxReadsEachLineOnceTest(unittest.TestCase):
    def test_a_do_line_runs_once_over_many_ticks(self):
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "heard.jsonl"
            app = fake_controller(_heard_file=file, _heard_pos=0)
            app.brain = FakeBrain()
            done = []
            app._do_by_voice = done.append
            file.write_text(json.dumps({"kind": "do", "which": 1}) + "\n", encoding="utf-8")
            for _ in range(3):
                Controller._check_heard(app)
            self.assertEqual(done, [1])
            with open(file, "a", encoding="utf-8") as f:
                f.write(json.dumps({"kind": "heard", "text": "next"}) + "\n")
            Controller._check_heard(app)
            Controller._check_heard(app)
            self.assertEqual(done, [1])
            self.assertEqual(app.brain.heard_lines, ["next"])


class BlockListMustLoadTest(unittest.TestCase):
    def test_nothing_is_watched_when_the_block_list_fails(self):
        statuses, problems = [], []
        fake = types.SimpleNamespace(
            cfg=config.load(Path(tempfile.gettempdir()) / "sb-none.toml"),
            bus=types.SimpleNamespace(
                status=types.SimpleNamespace(emit=lambda *a: statuses.append(a)),
                spend=types.SimpleNamespace(emit=lambda *a: None)),
            _problem=problems.append)
        with mock.patch("secondbrain.privacy.Privacy", side_effect=RuntimeError("broken")), \
                self.assertLogs("secondbrain", level="ERROR"):
            Controller._load_and_watch(fake)
        self.assertEqual(statuses, [("error", "Not watching: the block list didn't load")])
        self.assertEqual(len(problems), 1)
        self.assertFalse(hasattr(fake, "privacy"))
        self.assertFalse(hasattr(fake, "ledger"))
        self.assertFalse(hasattr(fake, "watcher"))


class SavedAddressTest(unittest.TestCase):
    def test_sign_in_and_share_secrets_are_not_kept(self):
        cases = {
            "https://share.example.com/doc/9?access_token=abc123": "https://share.example.com/doc/9",
            "https://user:pw@example.com/a": "https://example.com/a",
            "https://files.example.com/f?id=7&X-Amz-Signature=ff00&sig=1":
                "https://files.example.com/f?id=7",
        }
        for url, want in cases.items():
            with self.subTest(url=url):
                self.assertEqual(store.canonical_url(url), want)

    def test_ordinary_addresses_are_unchanged(self):
        for url in ("https://example.com/post/42?page=2", "https://news.example.org/a?id=5&lang=en",
                    "https://example.com:8443/x?q=dcf", "https://example.com/search?code=INR"):
            with self.subTest(url=url):
                self.assertEqual(store.canonical_url(url), url)

    def test_the_connector_never_shows_the_secret(self):
        with tempfile.TemporaryDirectory() as d:
            v = store.Vault(Path(d), TOPICS)
            note = v.save_article(title="Shared model notes", text="Notes about the shared model.",
                                  url="https://share.example.com/doc/9?access_token=abc123")
            v.close()
            text = (Path(d) / note.topic).glob("*.md").__next__().read_text(encoding="utf-8")
            self.assertNotIn("abc123", text)
            ro = ms.ReadOnlyVault(Path(d), TOPICS)
            try:
                self.assertNotIn("abc123", ms.read_note(ro, note.id))
            finally:
                ro.close()


class ExcelOutsideServicesTest(unittest.TestCase):
    def test_formulas_that_send_data_out_are_dropped(self):
        for value in ('=PY("import os")', "=_xlfn.PY(1)", '=COPILOT("sum this")',
                      "=TRANSLATE(A1)", "=DETECTLANGUAGE(A1)", "=_xll.FOO(1)",
                      "=1+1\n=2", "=SUM(A1:A3)\r+1"):
            with self.subTest(value=value):
                self.assertFalse(offered(value))

    def test_ordinary_values_still_offered(self):
        for value in ("=SUM(A1:A9)", "=NORM.S.DIST(1,TRUE)", "=_xlfn.STDEV.S(A1:A9)",
                      "Translate (later)", "Copy (draft)", "=EUROCONVERT(1,2,3)", "=HAPPY_RATE*2"):
            with self.subTest(value=value):
                self.assertTrue(offered(value))


class CardSpacesTest(unittest.TestCase):
    def test_card_digits_with_non_breaking_spaces(self):
        p = Privacy()
        digits = "4111" + "1111" * 3        # a well-known test card number
        for sep in ("\u00a0", "\u202f", "\u2007"):
            text = sep.join(digits[i:i + 4] for i in range(0, 16, 4))
            with self.subTest(sep=repr(sep)):
                self.assertFalse(p.check_text("Card: " + text).allowed)
        self.assertTrue(p.check_text("order 1234\u00a05678 and 2026").allowed)


class SpendCapTest(unittest.TestCase):
    def cap(self, body: str) -> tuple[float, list]:
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.toml"
            path.write_text(body, encoding="utf-8")
            cfg = config.load(path)
            return config.daily_cap(cfg, "2026-12-01"), list(cfg.get("_warnings") or [])

    def test_an_unusable_cap_falls_back_to_the_default(self):
        default = float(config.DEFAULTS["spend"]["daily_cap_inr"])
        for text in ("nan", "inf", "-5", "-inf"):
            with self.subTest(text=text):
                cap, warnings = self.cap(f"[spend]\ndaily_cap_inr = {text}\n")
                self.assertEqual(cap, default)
                self.assertTrue(math.isfinite(cap))
                self.assertTrue(any("daily_cap_inr" in w for w in warnings))

    def test_ordinary_caps_unchanged(self):
        self.assertEqual(self.cap("[spend]\ndaily_cap_inr = 0\n"), (0.0, []))
        self.assertEqual(self.cap("[spend]\ndaily_cap_inr = 40\n"), (40.0, []))
        cap, warnings = self.cap('[spend]\ndaily_cap_inr = 25\nboost_cap_inr = 200\n'
                                 'boost_until = "2026-12-31"\n')
        self.assertEqual((cap, warnings), (200.0, []))


class SuiteEntryTest(unittest.TestCase):
    def test_not_ticked_by_default(self):
        # It sends screen pictures to Claude: a friend ticks it on purpose.
        data = json.loads((Path(__file__).resolve().parent.parent / "suite.json")
                          .read_text(encoding="utf-8"))
        self.assertIs(data["default_on"], False)


if __name__ == "__main__":
    unittest.main()
