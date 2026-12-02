"""Tests for secondbrain.reader.

No network, no real Excel and none of the owner's files. Every file is made in
a temp directory. The live Excel path uses fake objects only.
"""

import importlib.util
import logging
import re
import shutil
import sys
import tempfile
import unittest
import warnings
import zipfile
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import secondbrain.reader as reader  # noqa: E402
from secondbrain.reader import (  # noqa: E402
    fetch_article, looks_fetchable, normalise_url, read_file, read_open_workbook,
    read_workbook,
)

logging.getLogger("secondbrain.reader").setLevel(logging.CRITICAL)

try:
    from pywintypes import com_error
except ImportError:  # pywin32 missing: a stand-in with the same args layout
    class com_error(Exception):
        pass

CALL_REJECTED = -2147418111      # 0x80010001
EXCEL_BUSY = -2146777998         # 0x800AC472
MK_E_UNAVAILABLE = -2147221021   # 0x800401E3


# ---------------------------------------------------------------------------
# Web pages written for the tests
# ---------------------------------------------------------------------------

def _article_html(n_paras=40, extra_last="") -> str:
    topics = ["central banks", "bond yields", "credit spreads", "equity risk premia",
              "currency markets", "commodity prices", "labour data", "housing credit"]
    paras = []
    for i in range(n_paras):
        t = topics[i % len(topics)]
        paras.append(
            f"<p>Section {i + 1} looks at {t} in some detail. Analysts at firm number {i * 7 + 3} "
            f"argued that {t} moved by {i + 2} percent over the quarter, which surprised many "
            f"investors who had expected a calmer period. The report notes that the change in "
            f"{t} came after a long run of steady data, and that policy makers will watch the "
            f"next {i % 5 + 2} releases closely before acting on rates again this year.</p>")
    if extra_last:
        paras.append(f"<p>{extra_last}</p>")
    body = "\n".join(paras)
    return f"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8">
<title>Rates and markets in a slow year | Example News</title>
<meta property="og:title" content="Rates and markets in a slow year">
<meta property="og:site_name" content="Example News">
<meta name="author" content="Asha Rao">
<meta property="article:published_time" content="2026-03-14T08:00:00Z">
</head><body>
<nav><a href="/">Home</a> <a href="/markets">Markets</a></nav>
<article>
<h1>Rates and markets in a slow year</h1>
{body}
</article>
<footer>Copyright Example News. All rights reserved.</footer>
</body></html>"""


PAYWALL_HTML = """<!DOCTYPE html><html><head><title>Big story | Paper</title></head><body>
<article><h1>Big story about the budget</h1>
<p>The finance ministry is set to announce a new plan for the fiscal deficit next week,
according to three people familiar with the matter who spoke on condition of anonymity.</p>
<p>The plan is expected to cut spending in several areas while raising capital outlay,
a balance that officials have struggled to strike in the past few budgets.</p>
<p>This article is for subscribers only. Subscribe to continue reading.
Already a subscriber? Sign in.</p>
</article></body></html>"""

SIGNIN_HTML = """<!DOCTYPE html><html><head><title>Sign in</title></head><body>
<main><h1>Welcome back</h1>
<p>Please sign in to continue to your account.</p>
<form><label>Email</label><input name="email"><label>Password</label>
<input type="password" name="pw"><button>Log in to continue</button></form>
</main></body></html>"""

BOT_HTML = """<!DOCTYPE html><html><head><title>Just a moment...</title></head><body>
<div class="main"><h1>example.com</h1>
<h2>Checking your browser before accessing example.com.</h2>
<p>Verify you are human by completing the action below.</p>
<noscript>Enable JavaScript and cookies to continue</noscript></div>
</body></html>"""

SHORT_HTML = """<!DOCTYPE html><html><head><title>Note</title></head><body>
<article><p>A short note about the weather today. It was sunny and warm in the afternoon,
with a light breeze from the sea.</p></article></body></html>"""


def fake_fetcher(status, ctype, body):
    calls = []

    def f(url, timeout):
        calls.append((url, timeout))
        return status, ctype, body
    f.calls = calls
    return f


class LooksFetchableTests(unittest.TestCase):
    def test_accepts_public_pages(self):
        for u in ["https://example.com/a/b?x=1", "http://example.com",
                  "example.com/path", "www.ft.com/content/abc-123",
                  "github.com/anthropics/repo", "https://github.com",
                  "news.ycombinator.com/item?id=1", "example.co.uk:8443/x",
                  "https://www.linkedin.com/pulse/some-article",
                  "https://x.com/someone/status/123", "8.8.8.8/page",
                  "https://notion.site/public-page"]:
            with self.subTest(u=u):
                self.assertTrue(looks_fetchable(u))

    def test_rejects_empty_and_search_phrases(self):
        for u in ["", "   ", "best biryani near me", "biryani", "hello world.com",
                  "example .com", None, 123]:
            with self.subTest(u=u):
                self.assertFalse(looks_fetchable(u))

    def test_rejects_private_hosts(self):
        for u in ["localhost", "localhost:8000/x", "http://localhost/", "127.0.0.1",
                  "http://127.0.0.5:9000", "10.0.0.4/admin", "192.168.1.1",
                  "172.16.0.1", "172.31.255.255/x", "printer.local", "nas.local/files",
                  "http://[::1]/", "intranet", "http://router/", "app.localhost",
                  "0.0.0.0", "169.254.1.1"]:
            with self.subTest(u=u):
                self.assertFalse(looks_fetchable(u))

    def test_public_172_outside_private_block_is_ok(self):
        self.assertTrue(looks_fetchable("172.32.0.1/page"))

    def test_rejects_non_web_schemes(self):
        for u in ["file:///C:/path/to/x.html", "blob:https://example.com/uuid", "data:text/html,hi",
                  "about:blank", "chrome://settings", "brave://settings",
                  "edge://newtab", "chrome-extension://abc/page.html",
                  "view-source:https://example.com", "ftp://example.com/file",
                  "javascript:alert(1)", "mailto:a@b.com"]:
            with self.subTest(u=u):
                self.assertFalse(looks_fetchable(u))

    def test_rejects_web_apps(self):
        for u in ["mail.google.com/mail/u/0/#inbox", "https://web.whatsapp.com",
                  "docs.google.com/document/d/1", "drive.google.com/drive",
                  "claude.ai/chat/abc", "https://chatgpt.com/c/1",
                  "chat.openai.com", "gemini.google.com/app",
                  "www.notion.so/workspace/page", "linkedin.com/feed/",
                  "https://www.linkedin.com/feed", "www.linkedin.com/messaging/thread/1",
                  "x.com/home", "https://twitter.com/home", "www.youtube.com/watch?v=1",
                  "m.youtube.com/watch?v=1", "youtube.com", "www.netflix.com/browse",
                  "open.spotify.com/track/1"]:
            with self.subTest(u=u):
                self.assertFalse(looks_fetchable(u))

    def test_rejects_credentials_in_address(self):
        self.assertFalse(looks_fetchable("https://user:pw@example.com/"))


class NormaliseUrlTests(unittest.TestCase):
    def test_adds_https(self):
        self.assertEqual(normalise_url("  example.com/a b "), "https://example.com/a b")
        self.assertEqual(normalise_url("example.com:8080/x"), "https://example.com:8080/x")
        self.assertEqual(normalise_url("//cdn.example.com/x"), "https://cdn.example.com/x")

    def test_leaves_scheme_alone(self):
        self.assertEqual(normalise_url("http://example.com/A?b=C"), "http://example.com/A?b=C")
        self.assertEqual(normalise_url("HTTPS://Example.com"), "HTTPS://Example.com")
        self.assertEqual(normalise_url("about:blank"), "about:blank")

    def test_empty(self):
        self.assertEqual(normalise_url(""), "")
        self.assertEqual(normalise_url("   "), "")


class FetchArticleTests(unittest.TestCase):
    def test_normal_article(self):
        f = fake_fetcher(200, "text/html; charset=utf-8", _article_html().encode("utf-8"))
        a = fetch_article("example.com/markets/slow-year", fetcher=f)
        self.assertTrue(a.ok, a.why)
        self.assertEqual(a.why, "fetched")
        self.assertEqual(a.url, "https://example.com/markets/slow-year")
        self.assertEqual(f.calls[0][0], "https://example.com/markets/slow-year")
        self.assertEqual(f.calls[0][1], 10.0)
        self.assertGreater(len(a.text), 5000)
        self.assertIn("Section 1 looks at central banks", a.text)
        self.assertIn("\n\n", a.text)
        self.assertNotIn("\n\n\n", a.text)
        self.assertNotIn("Copyright Example News", a.text)
        self.assertIn("Rates and markets", a.title)
        self.assertEqual(a.author, "Asha Rao")
        self.assertEqual(a.date, "2026-03-14")
        self.assertEqual(a.site, "Example News")

    def test_str_body_works(self):
        f = fake_fetcher(200, "text/html", _article_html())
        self.assertTrue(fetch_article("https://example.com/a", fetcher=f).ok)

    def test_long_article_mentioning_subscribe_is_not_paywall(self):
        html = _article_html(extra_last="If you liked this piece, subscribe to read more from our "
                                        "markets team. To continue reading our coverage, visit the site.")
        a = fetch_article("https://example.com/a", fetcher=fake_fetcher(200, "text/html", html))
        self.assertTrue(a.ok, a.why)

    def test_paywall_stub(self):
        a = fetch_article("https://paper.example/story",
                          fetcher=fake_fetcher(200, "text/html", PAYWALL_HTML))
        self.assertFalse(a.ok)
        self.assertEqual(a.why, "paywall or sign-in")

    def test_paywall_stub_with_low_min_chars(self):
        # Even when the stub passes min_chars, the wall phrase at the end wins.
        a = fetch_article("https://paper.example/story", min_chars=50,
                          fetcher=fake_fetcher(200, "text/html", PAYWALL_HTML))
        self.assertEqual(a.why, "paywall or sign-in")

    def test_sign_in_wall(self):
        a = fetch_article("https://app.example.com/login",
                          fetcher=fake_fetcher(200, "text/html", SIGNIN_HTML))
        self.assertFalse(a.ok)
        self.assertEqual(a.why, "paywall or sign-in")

    def test_is_accessible_for_free_false(self):
        html = PAYWALL_HTML.replace(
            "This article is for subscribers only. Subscribe to continue reading.\nAlready a subscriber? Sign in.",
            "More text about spending plans and capital outlay this year in several sectors " * 6
        ).replace("</head>", '<script type="application/ld+json">{"isAccessibleForFree": "False"}</script></head>')
        a = fetch_article("https://paper.example/story", min_chars=100,
                          fetcher=fake_fetcher(200, "text/html", html))
        self.assertEqual(a.why, "paywall or sign-in")

    def test_bot_check(self):
        a = fetch_article("https://example.com/x", fetcher=fake_fetcher(200, "text/html", BOT_HTML))
        self.assertFalse(a.ok)
        self.assertEqual(a.why, "bot check")

    def test_bot_check_on_403(self):
        a = fetch_article("https://example.com/x", fetcher=fake_fetcher(403, "text/html", BOT_HTML))
        self.assertEqual(a.why, "bot check")

    def test_pdf_content_type(self):
        a = fetch_article("https://example.com/report",
                          fetcher=fake_fetcher(200, "application/pdf", b"%PDF-1.7\n..."))
        self.assertFalse(a.ok)
        self.assertEqual(a.why, "pdf")

    def test_pdf_body_without_type(self):
        a = fetch_article("https://example.com/report",
                          fetcher=fake_fetcher(200, "application/octet-stream", b"%PDF-1.4 x"))
        self.assertEqual(a.why, "pdf")

    def test_http_404(self):
        a = fetch_article("https://example.com/missing",
                          fetcher=fake_fetcher(404, "text/html", "<html><body>Not found</body></html>"))
        self.assertFalse(a.ok)
        self.assertEqual(a.why, "error: HTTP 404")

    def test_not_html(self):
        a = fetch_article("https://example.com/api",
                          fetcher=fake_fetcher(200, "application/json", b'{"a": 1}'))
        self.assertEqual(a.why, "not html")

    def test_too_short(self):
        a = fetch_article("https://example.com/note", fetcher=fake_fetcher(200, "text/html", SHORT_HTML))
        self.assertFalse(a.ok)
        self.assertEqual(a.why, "too short")

    def test_fetcher_raises(self):
        def boom(url, timeout):
            raise ConnectionResetError("reset by peer")
        with self.assertLogs("secondbrain.reader", level="WARNING") as cm:
            a = fetch_article("https://example.com/a", fetcher=boom)
        self.assertFalse(a.ok)
        self.assertEqual(a.why, "error: ConnectionResetError")
        self.assertTrue(any("ConnectionResetError" in m for m in cm.output))

    def test_not_a_web_page_never_calls_fetcher(self):
        f = fake_fetcher(200, "text/html", _article_html())
        for u in ["", "best biryani near me", "localhost:3000", "chrome://settings",
                  "mail.google.com/mail"]:
            with self.subTest(u=u):
                a = fetch_article(u, fetcher=f)
                self.assertFalse(a.ok)
                self.assertEqual(a.why, "not a web page")
        self.assertEqual(f.calls, [])

    def test_cp1252_bytes_decode(self):
        html = _article_html().replace("Section 1 looks", "Caf\u00e9 Section 1 looks")
        body = html.replace('<meta charset="utf-8">', '<meta charset="windows-1252">').encode("cp1252")
        a = fetch_article("https://example.com/a", fetcher=fake_fetcher(200, "text/html", body))
        self.assertTrue(a.ok, a.why)
        self.assertIn("Caf\u00e9", a.text)


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

def _inject_cached_value(path: Path, sheet_xml: str, coord: str, value: str) -> None:
    """Add a cached value to one formula cell, as Excel would on save."""
    tmp = path.with_suffix(".tmp.zip")
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == sheet_xml:
                xml = data.decode("utf-8")
                pat = re.compile(r'(<c r="%s"[^>]*>\s*<f>[^<]*</f>)\s*(<v\s*/>|<v></v>)?' % coord)
                xml, n = pat.subn(lambda m: m.group(1) + f"<v>{value}</v>", xml, count=1)
                assert n == 1, "cell not found in sheet xml"
                data = xml.encode("utf-8")
            dst.writestr(item, data)
    tmp.replace(path)


class FileTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sb_reader_test_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class WorkbookTests(FileTestBase):
    def make_book(self) -> Path:
        import openpyxl
        from openpyxl.workbook.defined_name import DefinedName

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "DCF"
        ws["A1"] = "Revenue growth"
        ws["B2"] = 0.1
        for col in "CDEFGHIJKLM":
            ws[f"{col}2"] = 0.1
        ws["A4"] = "Revenue"
        ws["B4"] = 1000
        cols = "BCDEFGHIJKLM"
        for i, col in enumerate(cols):
            ws[f"{col}5"] = f"={col}4*(1+{col}$2)"
            if i + 1 < len(cols):
                ws[f"{cols[i + 1]}4"] = f"={col}5"
        ws["B12"] = 0.105
        ws["C12"] = 1250.123456789
        ws["D12"] = 1234567
        ws["A13"] = datetime(2026, 3, 31)
        ws["A14"] = "x" * 200
        ws["A15"] = "Merged title"
        ws.merge_cells("A15:C15")
        ws["A20"] = "#DIV/0!"
        ws["A21"] = "=1/0"
        ws["A22"] = True

        hidden = wb.create_sheet("Secret")
        hidden["A1"] = "do not read this"
        hidden.sheet_state = "hidden"
        very = wb.create_sheet("Deep")
        very["A1"] = "nor this"
        very.sheet_state = "veryHidden"

        uni = wb.create_sheet("R\u00e9sum\u00e9 \u20b9 \u6570\u636e")
        uni["A1"] = "\u0928\u092e\u0938\u094d\u0924\u0947"
        uni["B1"] = 42

        wb.create_sheet("Blank")
        wb.defined_names["WACC"] = DefinedName("WACC", attr_text="DCF!$B$12")

        path = self.tmp / "model.xlsx"
        wb.save(path)
        wb.close()
        _inject_cached_value(path, "xl/worksheets/sheet1.xml", "B5", "1100")
        return path

    def test_full_workbook(self):
        path = self.make_book()
        ft = read_workbook(path)
        self.assertTrue(ft.ok, ft.why)
        self.assertEqual(ft.kind, "workbook")
        self.assertFalse(ft.truncated)
        t = ft.text
        self.assertIn("## Sheet: DCF  (rows 1-22, cols A-M)", t)
        self.assertIn("A1: Revenue growth", t)
        self.assertIn("B5: =B4*(1+B$2)  -> 1100", t)
        self.assertIn("C5: =C4*(1+C$2)\n", t)  # no cached value, so no arrow
        self.assertIn("  ... same pattern across D5:L5", t)
        self.assertIn("M5: =M4*(1+M$2)", t)
        self.assertNotIn("G5:", t)
        self.assertIn("B12: 0.105", t)
        self.assertIn("C12: 1250.12", t)
        self.assertIn("D12: 1234567", t)
        self.assertIn("A13: 2026-03-31", t)
        self.assertIn("A14: " + "x" * 120 + "...", t)
        self.assertNotIn("x" * 121, t)
        self.assertIn("A15: Merged title", t)
        self.assertNotIn("B15:", t)
        self.assertIn("A20: #DIV/0!", t)
        self.assertIn("A21: =1/0", t)
        self.assertIn("A22: TRUE", t)
        self.assertIn("## Sheet: Secret  (hidden, not read)", t)
        self.assertIn("## Sheet: Deep  (veryHidden, not read)", t)
        self.assertNotIn("do not read this", t)
        self.assertNotIn("nor this", t)
        self.assertIn("## Sheet: R\u00e9sum\u00e9 \u20b9 \u6570\u636e  (rows 1-1, cols A-B)", t)
        self.assertIn("A1: \u0928\u092e\u0938\u094d\u0924\u0947", t)
        self.assertIn("## Sheet: Blank  (empty)", t)
        self.assertIn("## Names\nWACC = DCF!$B$12", t)
        # Row 4 formulas each point at the column to their left, so they also compress.
        self.assertIn("same pattern across E4:L4", t)

    def test_workbook_order(self):
        t = read_workbook(self.make_book()).text
        order = [t.index(s) for s in ("## Sheet: DCF", "## Sheet: Secret", "## Sheet: Deep",
                                      "## Sheet: R\u00e9sum\u00e9", "## Sheet: Blank")]
        self.assertEqual(order, sorted(order))

    def test_file_not_changed(self):
        path = self.make_book()
        before = (path.read_bytes(), path.stat().st_mtime_ns)
        read_workbook(path)
        read_file(path)
        self.assertEqual(before, (path.read_bytes(), path.stat().st_mtime_ns))
        # The file is closed again: renaming it works on Windows.
        path.rename(path.with_name("moved.xlsx"))

    def test_cell_cap(self):
        ft = read_workbook(self.make_book(), max_cells_per_sheet=5)
        self.assertTrue(ft.ok)
        self.assertTrue(ft.truncated)
        self.assertIn("(stopped after 5 cells)", ft.text)

    def test_char_cap(self):
        ft = read_workbook(self.make_book(), max_chars=200)
        self.assertTrue(ft.ok)
        self.assertTrue(ft.truncated)
        self.assertLessEqual(len(ft.text), 200)

    def test_empty_workbook(self):
        import openpyxl
        wb = openpyxl.Workbook()
        path = self.tmp / "empty.xlsx"
        wb.save(path)
        ft = read_workbook(path)
        self.assertFalse(ft.ok)
        self.assertEqual(ft.why, "empty")
        self.assertIn("(empty)", ft.text)

    def test_xlsm_via_read_file(self):
        src = self.make_book()
        path = src.with_name("macro.xlsm")
        shutil.copy(src, path)
        ft = read_file(path)
        self.assertTrue(ft.ok, ft.why)
        self.assertEqual(ft.kind, "workbook")

    def test_broken_workbook(self):
        path = self.tmp / "broken.xlsx"
        path.write_bytes(b"this is not a zip file at all")
        ft = read_workbook(path)
        self.assertFalse(ft.ok)
        self.assertTrue(ft.why.startswith("error: "), ft.why)

    def test_encrypted_workbook(self):
        path = self.tmp / "locked.xlsx"
        path.write_bytes(reader._OLE_MAGIC + b"\0" * 100)
        self.assertEqual(read_workbook(path).why, "error: encrypted or old format")

    def test_missing(self):
        self.assertEqual(read_workbook(self.tmp / "nope.xlsx").why, "not found")


class ReadFileTests(FileTestBase):
    def test_pdf(self):
        import pymupdf
        path = self.tmp / "paper.pdf"
        doc = pymupdf.open()
        for text in ("Hello PDF world", "Second page text"):
            page = doc.new_page()
            page.insert_text((72, 72), text)
        doc.save(path)
        doc.close()
        ft = read_file(path)
        self.assertTrue(ft.ok, ft.why)
        self.assertEqual(ft.kind, "pdf")
        self.assertIn("## Page 1\nHello PDF world", ft.text)
        self.assertIn("## Page 2\nSecond page text", ft.text)

    def test_pdf_truncated(self):
        import pymupdf
        path = self.tmp / "long.pdf"
        doc = pymupdf.open()
        for i in range(5):
            doc.new_page().insert_text((72, 72), f"Page body number {i} " * 3)
        doc.save(path)
        doc.close()
        ft = read_file(path, max_chars=60)
        self.assertTrue(ft.truncated)
        self.assertLessEqual(len(ft.text), 60)

    def test_docx(self):
        W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
               f'<w:document xmlns:w="{W}"><w:body>'
               f'<w:p><w:r><w:t>First paragraph</w:t></w:r><w:r><w:t xml:space="preserve"> continues.</w:t></w:r></w:p>'
               f'<w:p><w:r><w:t>Second</w:t></w:r><w:r><w:tab/><w:t>tabbed</w:t></w:r></w:p>'
               f'<w:p/>'
               f'<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Cell A</w:t></w:r></w:p></w:tc>'
               f'<w:tc><w:p><w:r><w:t>Cell B</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
               f'<w:p><w:r><w:t>Caf\u00e9 \u20b9</w:t></w:r></w:p>'
               f'<w:sectPr/></w:body></w:document>')
        path = self.tmp / "note.docx"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("[Content_Types].xml", "<Types/>")
            z.writestr("word/document.xml", doc.encode("utf-8"))
        ft = read_file(path)
        self.assertTrue(ft.ok, ft.why)
        self.assertEqual(ft.kind, "docx")
        self.assertEqual(ft.text, "First paragraph continues.\nSecond\ttabbed\nCell A | Cell B\nCaf\u00e9 \u20b9")

    def test_pptx_order_follows_presentation(self):
        P = "http://schemas.openxmlformats.org/presentationml/2006/main"
        A = "http://schemas.openxmlformats.org/drawingml/2006/main"
        R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        REL = "http://schemas.openxmlformats.org/package/2006/relationships"

        def slide(*paras):
            ps = "".join(f"<a:p><a:r><a:t>{t}</a:t></a:r></a:p>" for t in paras)
            return (f'<p:sld xmlns:p="{P}" xmlns:a="{A}"><p:cSld><p:spTree><p:sp><p:txBody>'
                    f'{ps}</p:txBody></p:sp></p:spTree></p:cSld></p:sld>')

        pres = (f'<p:presentation xmlns:p="{P}" xmlns:r="{R}"><p:sldIdLst>'
                f'<p:sldId id="256" r:id="rId3"/><p:sldId id="257" r:id="rId2"/>'
                f'</p:sldIdLst></p:presentation>')
        rels = (f'<Relationships xmlns="{REL}">'
                f'<Relationship Id="rId2" Target="slides/slide1.xml" Type="x"/>'
                f'<Relationship Id="rId3" Target="slides/slide2.xml" Type="x"/>'
                f'</Relationships>')
        path = self.tmp / "deck.pptx"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("ppt/presentation.xml", pres)
            z.writestr("ppt/_rels/presentation.xml.rels", rels)
            z.writestr("ppt/slides/slide1.xml", slide("Shown second"))
            z.writestr("ppt/slides/slide2.xml", slide("Opening title", "Opening point"))
        ft = read_file(path)
        self.assertTrue(ft.ok, ft.why)
        self.assertEqual(ft.kind, "pptx")
        self.assertEqual(ft.text, "## Slide 1\nOpening title\nOpening point\n## Slide 2\nShown second")

    def test_text_encodings(self):
        cases = {
            "a.txt": ("caf\u00e9 \u20b9".encode("utf-8"), "caf\u00e9 \u20b9"),
            "b.md": ("\ufeff# Title".encode("utf-8"), "# Title"),
            "c.sql": ("select 'caf\u00e9'".encode("cp1252"), "select 'caf\u00e9'"),
            "d.json": (b'{"a": 1}', '{"a": 1}'),
            "e.py": ("x = '\u20ac'".encode("utf-16"), "x = '\u20ac'"),
        }
        for name, (data, want) in cases.items():
            with self.subTest(name=name):
                p = self.tmp / name
                p.write_bytes(data)
                ft = read_file(p)
                self.assertTrue(ft.ok, ft.why)
                self.assertEqual(ft.kind, "text")
                self.assertEqual(ft.text, want)

    def test_csv_and_tsv(self):
        for name in ("t.csv", "t.tsv"):
            p = self.tmp / name
            p.write_text("a,b\n1,2\n", encoding="utf-8")
            ft = read_file(p)
            self.assertEqual((ft.ok, ft.kind), (True, "csv"))

    def test_missing(self):
        ft = read_file(self.tmp / "missing.pdf")
        self.assertEqual((ft.ok, ft.why), (False, "not found"))

    def test_unsupported(self):
        for name in ("old.xls", "b.xlsb", "c.doc", "d.ppt", "e.exe", "noext"):
            with self.subTest(name=name):
                p = self.tmp / name
                p.write_bytes(b"data")
                self.assertEqual(read_file(p).why, "unsupported type")

    def test_too_big(self):
        p = self.tmp / "big.txt"
        p.write_text("x" * 100, encoding="utf-8")
        ft = read_file(p, max_bytes=10)
        self.assertEqual((ft.ok, ft.why), (False, "too big"))

    def test_empty(self):
        p = self.tmp / "empty.txt"
        p.write_bytes(b"")
        self.assertEqual(read_file(p).why, "empty")

    def test_truncation(self):
        p = self.tmp / "long.txt"
        p.write_text("abcdefghij" * 10, encoding="utf-8")
        ft = read_file(p, max_chars=25)
        self.assertTrue(ft.ok)
        self.assertTrue(ft.truncated)
        self.assertEqual(len(ft.text), 25)

    def test_locked(self):
        p = self.tmp / "busy.txt"
        p.write_text("hello", encoding="utf-8")
        with mock.patch.object(Path, "read_bytes", side_effect=PermissionError(13, "in use")):
            ft = read_file(p)
        self.assertEqual((ft.ok, ft.why), (False, "locked"))

    def test_odd_input_never_raises(self):
        self.assertFalse(read_file(None).ok)
        self.assertFalse(read_file(self.tmp).ok)  # a folder
        bad = self.tmp / "bad.docx"
        bad.write_bytes(b"not a zip")
        self.assertTrue(read_file(bad).why.startswith("error: "))


# ---------------------------------------------------------------------------
# Fake Excel
# ---------------------------------------------------------------------------

FORBIDDEN = {"Save", "SaveAs", "SaveCopyAs", "Close", "Quit", "Calculate", "CalculateFull",
             "Select", "Activate", "Delete", "ClearContents", "Clear", "Copy", "Paste",
             "Run", "Open", "Add", "Insert"}


class Seq:
    """A property whose reads return (or raise) the next item; the last one repeats."""

    def __init__(self, *items):
        self.items = list(items)

    def next(self):
        item = self.items.pop(0) if len(self.items) > 1 else self.items[0]
        if isinstance(item, BaseException):
            raise item
        return item


class Fake:
    """Allows property reads and Range(...) only. Anything else is recorded and fails."""

    def __init__(self, journal, name, **attrs):
        object.__setattr__(self, "_journal", journal)
        object.__setattr__(self, "_name", name)
        object.__setattr__(self, "_attrs", attrs)

    def __getattr__(self, attr):
        journal = object.__getattribute__(self, "_journal")
        name = object.__getattribute__(self, "_name")
        attrs = object.__getattribute__(self, "_attrs")
        if attr in FORBIDDEN:
            journal.append(("FORBIDDEN", f"{name}.{attr}"))
            raise AssertionError(f"{name}.{attr} must never be used")
        if attr not in attrs:
            journal.append(("UNKNOWN", f"{name}.{attr}"))
            raise AttributeError(attr)
        journal.append(("get", f"{name}.{attr}"))
        v = attrs[attr]
        return v.next() if isinstance(v, Seq) else v

    def __setattr__(self, attr, value):
        journal = object.__getattribute__(self, "_journal")
        journal.append(("SET", f"{object.__getattribute__(self, '_name')}.{attr}"))
        raise AssertionError("setting a property on Excel is not allowed")

    def __delattr__(self, attr):
        self.__setattr__(attr, None)


def make_excel(formulas, values, address, *, journal=None, other_sheets=(("Inputs", -1), ("Old", 0)),
               sheet_name="DCF", range_maker=None, no_workbook=False):
    journal = [] if journal is None else journal
    used = Fake(journal, "UsedRange", Address=address, Formula=formulas, Value=values)
    range_calls = []

    def Range(addr):
        journal.append(("get", f"Sheet.Range({addr})"))
        range_calls.append(addr)
        return range_maker(addr) if range_maker else used

    sheet = Fake(journal, "Sheet", Name=sheet_name, UsedRange=used, Range=Range, Visible=-1)
    sheets = [sheet] + [Fake(journal, f"Sheet[{n}]", Name=n, Visible=v) for n, v in other_sheets]
    wb = Fake(journal, "Workbook", FullName=r"C:\fake\Model.xlsx", Name="Model.xlsx", Sheets=sheets)
    # What is in view and selected (cost plan lever 4, 2026-11-20): read-only too.
    window = Fake(journal, "ActiveWindow",
                  VisibleRange=Fake(journal, "VisibleRange", Address="$A$1:$S$40"))
    app = Fake(journal, "Excel", ActiveWorkbook=None if no_workbook else wb, ActiveSheet=sheet,
               ActiveWindow=window, Selection=Fake(journal, "Selection", Address="$C$3"))
    app_journal = journal
    return app, app_journal, range_calls, used


NORMAL_FORMULAS = (
    ("Revenue growth", "", "", "", "", "", ""),
    ("", "0.1", "0.1", "0.1", "0.1", "0.1", "0.1"),
    ("Revenue", "1000", "=B3*(1+C$2)", "=C3*(1+D$2)", "=D3*(1+E$2)", "=E3*(1+F$2)", "=F3*(1+G$2)"),
    ("Ratio", "=1/0", "", "", "", "", ""),
    ("Date", "46112", "", "", "", "", ""),
)
NORMAL_VALUES = (
    ("Revenue growth", None, None, None, None, None, None),
    (None, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1),
    ("Revenue", 1000.0, 1100.0, 1210.0, 1331.0, 1464.1, 1610.51),
    ("Ratio", -2146826281, None, None, None, None, None),
    ("Date", datetime(2026, 3, 31), None, None, None, None, None),
)


class OpenWorkbookTests(unittest.TestCase):
    def setUp(self):
        self.sleeps = []

    def sleep(self, s):
        self.sleeps.append(s)

    def test_normal(self):
        app, journal, _, _ = make_excel(NORMAL_FORMULAS, NORMAL_VALUES, "$A$1:$G$5")
        ft = read_open_workbook(excel=app, sleep=self.sleep)
        self.assertTrue(ft.ok, ft.why)
        self.assertEqual(ft.kind, "workbook")
        self.assertEqual(ft.path, r"C:\fake\Model.xlsx")
        self.assertFalse(ft.truncated)
        t = ft.text
        self.assertTrue(t.startswith("# Workbook: Model.xlsx"))
        self.assertIn("## Sheet: DCF  (rows 1-5, cols A-G)", t)
        self.assertIn("A1: Revenue growth", t)
        self.assertIn("B2: 0.1", t)
        self.assertIn("B3: 1000", t)
        self.assertIn("C3: =B3*(1+C$2)  -> 1100", t)
        self.assertIn("D3: =C3*(1+D$2)  -> 1210", t)
        self.assertIn("  ... same pattern across E3:F3", t)
        self.assertIn("G3: =F3*(1+G$2)  -> 1610.51", t)
        self.assertIn("B4: =1/0  -> #DIV/0!", t)
        self.assertIn("B5: 2026-03-31", t)
        self.assertIn("## Other sheets\nInputs\nOld  (hidden)", t)
        self.assertEqual(self.sleeps, [])
        # The active sheet comes before the list of other sheets.
        self.assertLess(t.index("## Sheet: DCF"), t.index("## Other sheets"))

    def test_only_property_reads(self):
        app, journal, _, _ = make_excel(NORMAL_FORMULAS, NORMAL_VALUES, "$A$1:$G$5")
        ft = read_open_workbook(excel=app, sleep=self.sleep)
        self.assertTrue(ft.ok, ft.why)
        bad = [e for e in journal if e[0] != "get"]
        self.assertEqual(bad, [])
        self.assertTrue(journal)
        # Formula and Value are each read once: two bulk calls.
        reads = [e[1] for e in journal]
        self.assertEqual(reads.count("UsedRange.Formula"), 1)
        self.assertEqual(reads.count("UsedRange.Value"), 1)

    def test_view_and_selection_are_read(self):
        # Cost plan lever 4 (2026-11-20): a look gets only the cells in view.
        app, journal, _, _ = make_excel(NORMAL_FORMULAS, NORMAL_VALUES, "$A$1:$G$5")
        ft = read_open_workbook(excel=app, sleep=self.sleep)
        self.assertEqual((ft.view, ft.selection), ("$A$1:$S$40", "$C$3"))
        self.assertEqual([e for e in journal if e[0] != "get"], [])

    def test_no_view_is_not_a_failure(self):
        journal = []
        app, _, _, _ = make_excel(NORMAL_FORMULAS, NORMAL_VALUES, "$A$1:$G$5", journal=journal)
        object.__getattribute__(app, "_attrs").pop("ActiveWindow")
        object.__getattribute__(app, "_attrs").pop("Selection")
        ft = read_open_workbook(excel=app, sleep=self.sleep)
        self.assertTrue(ft.ok)
        self.assertEqual((ft.view, ft.selection), ("", ""))

    def test_forbidden_call_is_caught_by_fake(self):
        # Proves the fake itself would catch a Save or a property set.
        journal = []
        f = Fake(journal, "Workbook", Name="x")
        with self.assertRaises(AssertionError):
            f.Save()
        with self.assertRaises(AssertionError):
            f.Name = "y"
        self.assertEqual([e[0] for e in journal], ["FORBIDDEN", "SET"])

    def test_single_cell_scalar(self):
        app, journal, _, _ = make_excel("=1+1", 2.0, "$A$1", other_sheets=())
        ft = read_open_workbook(excel=app, sleep=self.sleep)
        self.assertTrue(ft.ok, ft.why)
        self.assertIn("## Sheet: DCF  (rows 1-1, cols A-A)", ft.text)
        self.assertIn("A1: =1+1  -> 2", ft.text)
        self.assertNotIn("Other sheets", ft.text)

    def test_single_constant_offset(self):
        app, _, _, _ = make_excel("hello", "hello", "$C$7", other_sheets=())
        ft = read_open_workbook(excel=app, sleep=self.sleep)
        self.assertIn("C7: hello", ft.text)

    def test_no_workbook(self):
        app, journal, _, _ = make_excel("", None, "$A$1", no_workbook=True)
        ft = read_open_workbook(excel=app, sleep=self.sleep)
        self.assertFalse(ft.ok)
        self.assertEqual(ft.why, "error: no workbook open")
        self.assertEqual([e for e in journal if e[0] != "get"], [])

    def test_busy_then_clears(self):
        err = com_error(CALL_REJECTED, "Call was rejected by callee.", None, None)
        app, journal, _, used = make_excel(Seq(err, NORMAL_FORMULAS), NORMAL_VALUES, "$A$1:$G$5")
        ft = read_open_workbook(excel=app, sleep=self.sleep)
        self.assertTrue(ft.ok, ft.why)
        self.assertEqual(self.sleeps, [0.3])
        self.assertIn("C3: =B3*(1+C$2)  -> 1100", ft.text)

    def test_busy_in_excepinfo_then_clears(self):
        err = com_error(-2147352567, "Exception occurred.", (0, None, None, None, 0, EXCEL_BUSY), None)
        app, _, _, _ = make_excel(NORMAL_FORMULAS, Seq(err, err, NORMAL_VALUES), "$A$1:$G$5")
        ft = read_open_workbook(excel=app, sleep=self.sleep)
        self.assertTrue(ft.ok, ft.why)
        self.assertEqual(self.sleeps, [0.3, 0.3])

    def test_busy_never_clears(self):
        err = com_error(CALL_REJECTED, "Call was rejected by callee.", None, None)
        app, journal, _, _ = make_excel(Seq(err), NORMAL_VALUES, "$A$1:$G$5")
        with self.assertLogs("secondbrain.reader", level="WARNING"):
            ft = read_open_workbook(excel=app, sleep=self.sleep)
        self.assertFalse(ft.ok)
        self.assertEqual(ft.why, "locked")
        self.assertEqual(self.sleeps, [0.3, 0.3, 0.3])
        self.assertEqual([e for e in journal if e[0] != "get"], [])

    def test_other_com_error(self):
        err = com_error(-2147023174, "The RPC server is unavailable.", None, None)
        app, _, _, _ = make_excel(Seq(err), NORMAL_VALUES, "$A$1:$G$5")
        with self.assertLogs("secondbrain.reader", level="WARNING"):
            ft = read_open_workbook(excel=app, sleep=self.sleep)
        self.assertFalse(ft.ok)
        self.assertTrue(ft.why.startswith("error: "), ft.why)
        self.assertEqual(self.sleeps, [])

    def test_oversize_used_range(self):
        journal = []
        made = {}

        def range_maker(addr):
            rows, cols = 200, 60
            f = tuple(tuple(f"=R{r}C{c}" if c == 1 else str(r * c) for c in range(1, cols + 1))
                      for r in range(1, rows + 1))
            v = tuple(tuple(float(r * c) for c in range(1, cols + 1)) for r in range(1, rows + 1))
            made["range"] = Fake(journal, "SubRange", Formula=f, Value=v)
            return made["range"]

        app, journal, range_calls, _ = make_excel(None, None, "$B$3:$BZ$900", journal=journal,
                                                  range_maker=range_maker)
        ft = read_open_workbook(excel=app, sleep=self.sleep, max_chars=1_000_000)
        self.assertTrue(ft.ok, ft.why)
        self.assertTrue(ft.truncated)
        self.assertEqual(range_calls, ["B3:BI202"])
        self.assertIn("(cut to the first 200 rows x 60 cols)", ft.text)
        self.assertIn("rows 3-202, cols B-BI", ft.text)
        self.assertNotIn("UsedRange.Formula", [e[1] for e in journal])
        self.assertEqual([e for e in journal if e[0] != "get"], [])

    def test_char_cap(self):
        app, _, _, _ = make_excel(NORMAL_FORMULAS, NORMAL_VALUES, "$A$1:$G$5")
        ft = read_open_workbook(excel=app, sleep=self.sleep, max_chars=90)
        self.assertTrue(ft.ok)
        self.assertTrue(ft.truncated)
        self.assertLessEqual(len(ft.text), 90)

    @unittest.skipIf(importlib.util.find_spec("win32com") is None,
                     "needs pywin32 (win32com), which is Windows only")
    def test_excel_not_running_uses_get_active_object_only(self):
        # Patched, so the owner's real Excel is never touched.
        import win32com.client
        err = com_error(MK_E_UNAVAILABLE, "Operation unavailable", None, None)
        with mock.patch.object(win32com.client, "GetActiveObject", side_effect=err) as gao, \
                mock.patch.object(win32com.client, "Dispatch") as disp, \
                mock.patch("pythoncom.CoInitialize"), mock.patch("pythoncom.CoUninitialize"):
            ft = read_open_workbook(sleep=self.sleep)
        self.assertEqual((ft.ok, ft.why), (False, "error: Excel not running"))
        gao.assert_called_once_with("Excel.Application")
        disp.assert_not_called()


class ImportTests(unittest.TestCase):
    def test_import_is_light(self):
        import subprocess
        code = ("import sys; sys.path.insert(0, r'%s'); import secondbrain.reader; "
                "heavy = [m for m in ('trafilatura', 'fitz', 'pymupdf', 'openpyxl', 'win32com', "
                "'pythoncom', 'urllib.request') if m in sys.modules]; sys.stdout.write(repr(heavy))") % ROOT
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                             timeout=60, encoding="utf-8")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "[]")


if __name__ == "__main__":
    warnings.simplefilter("ignore")
    unittest.main()
