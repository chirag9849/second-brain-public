"""Fixes from the 2026-12-02 bug hunt and guard: each is a bug fix that leaves ordinary
use as it was. No network, no real vault or data folder, no Claude, no Windows call."""
import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from secondbrain import actions, reader, store  # noqa: E402
from secondbrain import mcp_server as ms  # noqa: E402
from secondbrain.privacy import Privacy  # noqa: E402
from secondbrain.spend import Ledger  # noqa: E402

from test_mcp_server import TOPICS, note_md, write  # noqa: E402

WORKBOOK = "## Sheet: DCF  (rows 1-40)\n"


def offered(value: str) -> bool:
    return actions.clean({"kind": "excel_set", "cell": "C4", "sheet": "DCF", "value": value},
                         app_is_excel=True, workbook_path=r"C:\path\to\Model.xlsx",
                         workbook_text=WORKBOOK) is not None


class ExcelOutsideTest(unittest.TestCase):
    def test_more_outside_reaching_functions_are_dropped(self):
        for value in ('=SQL.REQUEST("DSN=x")', '=REGISTER.ID("k","W","JCJ")',
                      '=CUBEVALUE("x")', '=CUBEMEMBER("x","y")', '=STOCKHISTORY("MSFT",1)',
                      "=file:/x.txt", "file://server/share/y.ini"):
            with self.subTest(value=value):
                self.assertFalse(offered(value))

    def test_ordinary_values_still_offered(self):
        for value in ("=SUM(A1:A9)", "=C4*(1+C5)", "4.0%", "=NPV(C3,D4:H4)",
                      '=IF(A1>0,"ok","no")', "=VLOOKUP(A2,Table1[Sales],2,FALSE)",
                      "Risk profile: high", "Data file: see notes", "=EUROCONVERT(1,2,3)"):
            with self.subTest(value=value):
                self.assertTrue(offered(value))


class SecretsTest(unittest.TestCase):
    def setUp(self):
        self.p = Privacy()

    def test_private_key_header_in_any_case(self):
        dash = "-" * 5   # built at run time so secret scanners do not flag this test
        for kind in ("", "begin private key", "RSA ", "PGP "):
            head = (dash + kind + dash if kind == "begin private key" else
                    dash + "BEGIN " + kind + "PRIVATE KEY" + (" BLOCK" if kind == "PGP " else "") + dash)
            with self.subTest(head=head):
                self.assertFalse(self.p.check_text("x\n" + head + "\nMIIE").allowed)

    def test_aws_secret_line(self):
        secret = "".join(chr(65 + (i * 7) % 26) for i in range(40))   # made up, 40 letters
        self.assertFalse(self.p.check_text(f"aws_secret_access_key = {secret}").allowed)
        self.assertFalse(self.p.check_text(f'AWS_SECRET_ACCESS_KEY: "{secret}"').allowed)

    def test_plain_text_still_allowed(self):
        for text in ("aws_secret_access_key = <your key here>", "Begin private key rotation",
                     "The hf_hub_download helper", "Revenue grew 12% to 4,500 crore"):
            with self.subTest(text=text):
                self.assertTrue(self.p.check_text(text).allowed)


class LedgerTest(unittest.TestCase):
    def test_damaged_lines_never_switch_the_cap_off(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "spend.jsonl"
            now = 1_800_000_000.0
            rows = [{"ts": now, "usd": 0.5, "purpose": "look"},
                    {"ts": now, "usd": "nan", "purpose": "x"},
                    {"ts": now, "usd": -5000, "purpose": "x"},
                    {"ts": 1e300, "usd": 0.1, "purpose": "x"},
                    {"ts": "inf", "usd": 0.1, "purpose": "x"}]
            path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            led = Ledger(path, usd_to_inr=88, daily_cap_inr=25, clock=lambda: now)
            self.assertAlmostEqual(led.today_inr(), 44.0)
            self.assertTrue(led.over_cap())


class StoreTest(unittest.TestCase):
    def test_reserved_title_gets_a_safe_file_name(self):
        with tempfile.TemporaryDirectory() as d:
            v = store.Vault(Path(d) / "vault", [])
            try:
                note = v.save_article(title="CON", text="A short note about the CON title.")
                self.assertNotEqual(note.path.stem.lower(), "con")
            finally:
                v.close()

    def test_lone_surrogate_saves_and_leaves_no_tmp(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "vault"
            v = store.Vault(root, [])
            try:
                note = v.save_article(title="Odd text", text="Before \ud800 after, some words.")
                self.assertTrue(note.path.exists())
                self.assertEqual(list(root.rglob("*.tmp")), [])
            finally:
                v.close()


class ConnectorPrivateTest(unittest.TestCase):
    def test_private_marked_in_common_yaml_ways(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "vault"
            ways = {"comment": ["private: true  # keep out"],
                    "taglist": ["tags:", "  - reading", "  - private"],
                    "noai": ["no-ai: yes"]}
            for i, (name, extra) in enumerate(ways.items()):
                write(root, f"Markets and investing/{name}.md", note_md(
                    f"bbbbbbbbbbb{i}", f"Zinc {name} note", "Markets and investing",
                    "Zinc position sizing I keep to myself.", extra=extra))
            write(root, "Markets and investing/open.md", note_md(
                "ccccccccccc1", "Zinc open note", "Markets and investing",
                "Zinc prices rose in Q3.", extra=["tags:", "  - reading"]))
            v = ms.ReadOnlyVault(root, TOPICS)
            try:
                out = ms.search_notes(v, "zinc")
            finally:
                v.close()
            self.assertIn("Zinc open note", out)
            for name in ways:
                self.assertNotIn(f"Zinc {name} note", out)


class ReaderTest(unittest.TestCase):
    def test_action_links_and_secret_addresses_are_not_fetched(self):
        for url in ("https://x.example.com/logout", "https://news.example.com/unsubscribe?u=4",
                    "https://app.example.com/magic-link?code=998877",
                    "https://shop.example.com/verify-email?token=abc",
                    "https://share.example.com/doc/9f8e?access_token=SECRET"):
            with self.subTest(url=url):
                self.assertFalse(reader.looks_fetchable(url))

    def test_ordinary_articles_still_fetchable(self):
        for url in ("https://www.example.com/2026/why-companies-cancel-projects",
                    "https://blog.example.org/how-to-verify-a-dcf?utm_source=x",
                    "https://example.com/post/42?page=2"):
            with self.subTest(url=url):
                self.assertTrue(reader.looks_fetchable(url))

    def test_a_name_that_points_at_this_pc_is_not_fetched(self):
        def fake(host, port, *a, **k):
            addr = {"rebind.example.com": "127.0.0.1", "pub.example.com": "93.184.215.14"}[host]
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (addr, port))]

        with mock.patch.object(socket, "getaddrinfo", fake):
            self.assertTrue(reader._resolves_private("http://rebind.example.com/a"))
            self.assertFalse(reader._resolves_private("https://pub.example.com/a"))
            self.assertTrue(reader._resolves_private("http://127.0.0.1/a"))
        with mock.patch.object(socket, "getaddrinfo", fake), \
                mock.patch("urllib.request.OpenerDirector.open") as opened:
            with self.assertRaises(reader._BlockedRedirect):
                reader._default_fetcher("http://rebind.example.com/article", 5)
            opened.assert_not_called()


if __name__ == "__main__":
    unittest.main()
