"""The cost cuts in the paid calls (research/cost.md, levers 2, 3, 4, 5, 6, 7 and 13).

Design note: "You can do the ones that you do to cut the cost further". A fake
Claude and a fake meaning model only: no network, no key, no real screen, temp folders.
The real model is tried only with SB_REAL_MODEL=1 (it reads models\\, nothing else)."""
import json
import logging
import os
import re
import sys
import tempfile
import time
import unittest
import uuid
import zlib
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secondbrain import brain as brain_mod  # noqa: E402
from secondbrain import config, reader, savings  # noqa: E402
from secondbrain.brain import Brain  # noqa: E402
from secondbrain.meaning import Meaning, text_key  # noqa: E402
from secondbrain.privacy import Privacy  # noqa: E402
from secondbrain.spend import Ledger  # noqa: E402
from secondbrain.store import Vault  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CARD_NUMBER = "4111 1111 1111 1111"


def setUpModule():
    logging.disable(logging.CRITICAL)


def tearDownModule():
    logging.disable(logging.NOTSET)


# --- fakes, after tests/test_brain.py ---

def reply(data, stop="end_turn"):
    return SimpleNamespace(
        usage={"input_tokens": 1300, "output_tokens": 120}, stop_reason=stop, model=None,
        content=[SimpleNamespace(type="text", text=json.dumps(data))])


def see(**over):
    base = {"activity": "working", "what": "Building a DCF in Excel", "topic": "Unsorted",
            "is_article": False, "article_title": "", "visible_text": "", "keywords": [],
            "sensitive": False, "idea": "", "idea_strength": 0}
    base.update(over)
    return base


def card(**over):
    base = {"speak": True, "type": "check", "priority": "normal",
            "headline": "Tax rate in C9 differs from the inputs tab",
            "points": ["C9 uses 30%.", "The Inputs tab says 25%."], "why": "",
            "passage": 0, "quote": "", "target": {"found": False, "x": 0, "y": 0, "w": 0, "h": 0},
            "action": {"kind": "none", "label": "", "sheet": "", "cell": "", "value": "",
                       "text": ""}}
    base.update(over)
    return base


SILENT = card(speak=False, headline="", points=[])


class FakeClaude:
    def __init__(self):
        self.queues = {"look": [], "card": [], "answer": [], "summary": []}
        self.calls = []
        self.messages = SimpleNamespace(create=self._create)
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._beta))

    def _create(self, **kw):
        text = kw["system"][0]["text"]
        kind = ("look" if text is brain_mod.SEE_SYSTEM else
                "summary" if text is brain_mod.SUMMARY_SYSTEM else
                "card" if kw["max_tokens"] == 2500 else "answer")
        self.calls.append((kind, kw))
        return self.queues[kind].pop(0)

    def _beta(self, **kw):
        kw.pop("betas"), kw.pop("fallbacks")
        return self._create(**kw)

    def kinds(self):
        return [k for k, _ in self.calls]


def obs(app="Excel", kind="spreadsheet", exe="excel.exe", title="DCF.xlsx - Excel", url=None,
        hwnd=11, rect=(0, 0, 1920, 1032), size=(1280, 688), monitor=7, **extra):
    return SimpleNamespace(app=app, kind=kind, url=url, reason="settled", tokens=1150, seq=1,
                           window=SimpleNamespace(title=title, exe=exe, hwnd=hwnd,
                                                  monitor=monitor, rect=rect),
                           rect=rect, image=Image.new("RGB", size, "white"), **extra)


def page(url="https://news.example.com/paid-story", hwnd=22, **extra):
    return obs(app="Brave", kind="browser", exe="brave.exe", url=url, hwnd=hwnd,
               title="A paid story - News - Brave", **extra)


class FakeEmbedder:
    """Words to fixed random directions: texts sharing words point the same way."""

    def __init__(self, dim=64):
        self.dim = dim
        self.calls = 0

    def _word(self, w):
        rng = np.random.default_rng(zlib.crc32(w.encode()))
        return rng.standard_normal(self.dim)

    def embed(self, texts):
        for t in texts:
            self.calls += 1
            words = [w for w in re.findall(r"[a-z]+", t.lower()) if len(w) > 3]
            v = sum((self._word(w) for w in words), np.zeros(self.dim))
            yield v if np.any(v) else np.ones(self.dim)


def ocr_lines(paragraphs, *, top=120, line_h=22, words_per_line=9):
    """OCR lines as the watcher might give them: (text, (x, y, w, h)) in picture pixels."""
    out, y = [("Home News Opinion Markets Sign in", (40, 30, 600, 18))], top
    for para in paragraphs:
        words = para.split()
        for i in range(0, len(words), words_per_line):
            out.append((" ".join(words[i:i + words_per_line]), (200, y, 800, 18)))
            y += line_h
        y += line_h * 2
    out.append(("Share", (200, y, 60, 18)))
    return out


BODY1 = ("Central banks raised interest rates through the year to slow inflation, and "
         "bond yields followed them up across every maturity of the curve.")
BODY2 = ("Equity valuations held up better than expected because earnings kept growing "
         "while the cost of capital rose for most listed companies.")


IDEAS = ["Revenue in B2 grows faster than the market it sells into.",
         "Tax rate in C9 is typed in instead of linked to the inputs.",
         "Depreciation on row 20 ignores the capex schedule entirely.",
         "WACC uses a beta from a different industry than this firm.",
         "Working capital days jump in year three with no reason given.",
         "The email asks two questions but sets no reply date at all.",
         "Terminal value is ninety percent of the enterprise value here."]
HEADS = ["Revenue outgrows its market", "Tax rate is hard-coded", "Depreciation skips capex",
         "Beta from the wrong industry", "Working capital jumps in year 3",
         "Email has no deadline", "Terminal value dominates"]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = config.load(self.root / f"none-{uuid.uuid4().hex}.toml")
        self.vault = Vault(self.root / "vault", list(self.cfg.vault.topics))
        self.ledger = Ledger(self.root / "spend.jsonl", daily_cap_inr=25)
        self.claude = FakeClaude()
        self.cards, self.now, self.front = [], [1000.0], [0]
        self.workbook = SimpleNamespace(ok=False, why="error: Excel not running", path="",
                                        text="", kind="workbook", truncated=False)
        self.fetched = {}
        self.reader = SimpleNamespace(
            looks_fetchable=reader.looks_fetchable, normalise_url=reader.normalise_url,
            fetch_article=lambda url, **kw: self.fetched.get(
                url, reader.Article(ok=False, why="paywall or sign-in", url=url)),
            read_open_workbook=lambda **kw: self.workbook)
        self.meaning = None
        self.brain = self.make_brain()

    def make_brain(self):
        b = Brain(self.cfg, client=self.claude, vault=self.vault, ledger=self.ledger,
                  privacy=Privacy(), reader=self.reader, emit_card=self.cards.append,
                  front_hwnd=lambda: self.front[0], data_dir=self.root / "data",
                  clock=lambda: self.now[0], meaning=self.meaning)
        b.screen_info = lambda window: (96, (0, 0, 1920, 1080))
        b.cell_box = lambda path, cell, sheet="": None      # never the real Excel
        return b

    def tearDown(self):
        self.vault.close()
        self.tmp.cleanup()

    def look(self, ob=None, card_reply=None, **see_over):
        self.claude.queues["look"].append(reply(see(**see_over)))
        if card_reply is not None:
            self.claude.queues["card"].append(reply(card_reply))
        self.brain.process(ob or obs())

    def sent_text(self, i):
        return "\n".join(b["text"] for b in self.claude.calls[i][1]["messages"][0]["content"]
                         if b["type"] == "text")

    def rows(self):
        lines = (self.root / "spend.jsonl").read_text(encoding="utf-8").splitlines()
        return [json.loads(x) for x in lines if x.strip()]


# --- lever 3: the card gate ---

class CardGateTest(Base):
    def test_a_silent_card_call_starts_the_gap(self):
        self.look(idea="Tax rate in C9 looks off.", idea_strength=5, card_reply=SILENT)
        self.now[0] += 20                                       # inside the 40 s gap
        self.look(idea="Year 5 growth jumps above the fade.", idea_strength=5)
        self.assertEqual(self.claude.kinds(), ["look", "card", "look"])
        self.now[0] += 60
        self.look(idea="Year 5 growth jumps above the fade.", idea_strength=5,
                  card_reply=SILENT)
        self.assertEqual(self.claude.kinds(), ["look", "card", "look", "look", "card"])

    def test_an_idea_the_writer_declined_is_not_paid_for_again(self):
        idea = "Tax rate in C9 differs from the inputs tab."
        self.look(idea=idea, idea_strength=5, card_reply=SILENT)
        self.now[0] += 120
        self.look(idea=idea, idea_strength=5)
        self.assertEqual(self.claude.kinds(), ["look", "card", "look"])

    def test_passages_offered_and_turned_down_are_not_offered_again_for_a_while(self):
        self.vault.save_article(title="Rates and valuations", url="https://ex.com/rates",
                                text=BODY1 + "\n\n" + BODY2)
        kw = ["interest rates", "bond yields"]
        self.look(keywords=kw, card_reply=SILENT)
        self.assertEqual(self.claude.kinds(), ["look", "card"])
        self.now[0] += 120
        self.look(keywords=kw)                                  # same window: nothing new
        self.assertEqual(self.claude.kinds(), ["look", "card", "look"])
        self.now[0] += 60
        self.look(obs(hwnd=99), keywords=kw, card_reply=SILENT)    # another window may
        self.assertEqual(self.claude.kinds()[-1], "card")
        self.now[0] += 31 * 60                                  # forgotten after 30 min
        self.look(keywords=kw, card_reply=SILENT)
        self.assertEqual(self.claude.kinds()[-1], "card")

    def test_a_passage_needs_two_keywords_or_a_phrase(self):
        self.vault.save_article(title="Rates", url="https://ex.com/rates", text=BODY1)
        self.look(keywords=["inflation", "football"])           # one weak word
        self.assertEqual(self.claude.kinds(), ["look"])
        self.now[0] += 60
        self.look(keywords=["inflation", "yields"], card_reply=SILENT)
        self.assertEqual(self.claude.kinds()[-1], "card")
        self.assertEqual(savings.keyword_hits(["bond yields"], BODY1), (1, True))
        self.assertEqual(savings.keyword_hits(["yields bond"], BODY1), (0, False))
        self.assertEqual(savings.keyword_hits(["rate", "Banks"], BODY1), (2, False))

    def test_journal_lines_are_not_offered_to_automatic_cards(self):
        self.vault.add_journal("Interest rates and bond yields in the model today.")
        self.look(keywords=["interest rates", "bond yields"])
        self.assertEqual(self.claude.kinds(), ["look"])

    def test_the_gate_decision_is_logged_without_screen_text(self):
        with self.assertLogs("secondbrain.brain", level="INFO") as got:
            logging.disable(logging.NOTSET)
            try:
                self.look(idea="Secret plan in cell C9.", idea_strength=2,
                          visible_text="Secret plan in cell C9")
            finally:
                logging.disable(logging.CRITICAL)
        text = "\n".join(got.output)
        self.assertIn("card gate in Excel: no call (weak idea (2), no passages)", text)
        self.assertIn("look in Excel (settled)", text)
        self.assertNotIn("Secret plan", text)


# --- lever 6: idea strength ---

class IdeaStrengthTest(Base):
    def test_only_a_strong_idea_pays_for_a_card_call(self):
        for strength, called in ((1, False), (3, False), (4, True), (5, True)):
            with self.subTest(strength=strength):
                self.now[0] += 120
                n = len(self.claude.calls)
                self.look(idea=IDEAS[strength],
                          idea_strength=strength,
                          card_reply=SILENT if called else None)
                self.assertEqual(self.claude.kinds()[n:], ["look", "card"] if called
                                 else ["look"])

    def test_a_weak_idea_rides_along_when_a_passage_opens_the_gate(self):
        self.vault.save_article(title="Rates", url="https://ex.com/rates", text=BODY1)
        self.look(idea="Maybe check the rate assumption.", idea_strength=2,
                  keywords=["interest rates"], card_reply=SILENT)
        self.assertEqual(self.claude.kinds(), ["look", "card"])
        self.assertIn("Maybe check the rate assumption.", self.sent_text(1))

    def test_the_bar_is_a_setting_and_missing_strength_counts_as_strong(self):
        self.cfg["cost"]["min_idea_strength"] = 2
        self.look(idea="A fair point about C4.", idea_strength=2, card_reply=SILENT)
        self.assertEqual(self.claude.kinds(), ["look", "card"])
        props = brain_mod.see_schema(["A"])["properties"]
        self.assertEqual(props["idea_strength"], {"type": "integer"})
        self.assertIn("idea_strength", brain_mod.see_schema(["A"])["required"])


# --- lever 5: lean facts ---

class LeanFactsTest(Base):
    def test_no_topic_list_and_only_the_last_five_headlines(self):
        for i in range(7):
            self.now[0] += 120
            self.look(idea=IDEAS[i], idea_strength=5,
                      card_reply=card(headline=HEADS[i], points=[IDEAS[i] + " Point text."]))
        self.assertEqual(len(self.cards), 7)
        self.now[0] += 120
        self.look()
        last = self.sent_text(len(self.claude.calls) - 1)
        self.assertNotIn("Allowed topics", last)
        self.assertIn("Already shown this session", last)
        self.assertNotIn(HEADS[1], last)
        for i in range(2, 7):
            self.assertIn(HEADS[i], last)
        self.assertNotIn("Point text", last)
        self.assertIn("at most 15 words", brain_mod.SEE_SYSTEM)


# --- lever 4: Excel ---

WB_TEXT = "\n".join([
    "# Workbook: DCF.xlsx  (open in Excel, unsaved edits included)",
    r"Path: C:\path\to\DCF.xlsx",
    "## Sheet: DCF  (rows 1-120, cols A-H)",
    "A1: Revenue",
    "B2: =B1*1.1  -> 110",
    "C3: 0.035",
    "D4: =C3*2  -> 0.07",
    "  ... same pattern across E4:G4",
    "H4: =G3*2  -> 0.07",
    "B60: =SUM(B1:B59)  -> 9000",
    "C118: 42",
    "## Other sheets",
    "Inputs",
])


class ExcelTest(Base):
    def open(self, text=WB_TEXT, view="$A$1:$H$30", selection="$C$3"):
        self.workbook = SimpleNamespace(ok=True, why="ok", path=r"C:\path\to\DCF.xlsx",
                                        kind="workbook", truncated=False, text=text,
                                        view=view, selection=selection)

    def test_the_look_gets_the_view_and_the_card_gets_everything(self):
        self.open()
        self.look(idea="D4 doubles the rate.", idea_strength=5, card_reply=SILENT)
        look, card_call = self.sent_text(0), self.sent_text(1)
        self.assertIn("The part of the open workbook in view", look)
        for line in ("A1: Revenue", "D4: =C3*2", "same pattern across E4:G4", "## Other sheets"):
            self.assertIn(line, look)
        self.assertNotIn("B60:", look)
        self.assertNotIn("C118:", look)
        self.assertIn("2 other filled cells are out of view", look)
        self.assertIn("B60: =SUM(B1:B59)", card_call)              # the card checks it all
        self.assertIn("C118: 42", card_call)
        self.assertEqual(self.rows()[0]["detail"]["workbook"], "view")

    def test_unchanged_workbook_is_one_line(self):
        self.open()
        self.look()
        self.now[0] += 60
        self.look()
        second = self.sent_text(1)
        self.assertIn("is unchanged since the last look", second)
        self.assertNotIn("A1: Revenue", second)
        self.assertEqual(self.rows()[1]["detail"]["workbook"], "unchanged")

    def test_a_change_out_of_view_is_sent_and_scrolling_sends_the_new_view(self):
        self.open()
        self.look()
        self.now[0] += 60
        self.open(text=WB_TEXT.replace("C118: 42", "C118: 43"))
        self.look()
        second = self.sent_text(1)
        self.assertIn("Changed since the last look, outside the view", second)
        self.assertIn("C118: 43", second)
        self.assertNotIn("B60:", second)
        self.now[0] += 60
        self.open(text=WB_TEXT.replace("C118: 42", "C118: 43"), view="$A$100:$H$130",
                  selection="$C$118")
        self.look()
        third = self.sent_text(2)
        self.assertIn("C118: 43", third)
        self.assertNotIn("A1: Revenue", third)

    def test_no_view_known_sends_the_whole_workbook_once(self):
        self.open(view="", selection="")
        self.look()
        self.assertIn("B60: =SUM(B1:B59)", self.sent_text(0))
        self.now[0] += 60
        self.look()
        self.assertIn("is unchanged since the last look", self.sent_text(1))

    def test_switched_off_sends_everything_every_time(self):
        self.cfg["cost"]["excel_view_only"] = False
        self.open()
        self.look()
        self.now[0] += 60
        self.look()
        for i in (0, 1):
            self.assertIn("C118: 42", self.sent_text(i))

    def test_parse_range(self):
        self.assertEqual(savings.parse_range("$A$1:$T$40"), (1, 1, 40, 20))
        self.assertEqual(savings.parse_range("$C$3"), (3, 3, 3, 3))
        self.assertEqual(savings.parse_range("Sheet1!$B$2:$AA$9,$D$4"), (2, 2, 9, 27))
        for bad in ("", "$A:$C", "<MagicMock id=1>", "1:5"):
            self.assertIsNone(savings.parse_range(bad), bad)


# --- lever 2: text the PC already has ---

class ScreenTextTest(Base):
    def test_a_page_already_fetched_is_not_copied_again(self):
        self.vault.save_article(title="Saved story", url="https://news.example.com/saved",
                                text=BODY1, source="fetched")
        self.look(page(url="https://news.example.com/saved"), activity="reading",
                  is_article=True, article_title="Saved story")
        self.assertIn("already saved in the user's notes", self.sent_text(0))
        self.assertEqual(self.rows()[0]["detail"]["copy"], "saved")

    def test_a_paywalled_page_is_saved_from_the_screen_text_not_a_paid_copy(self):
        lines = ocr_lines([BODY1, BODY2])
        self.look(page(ocr_lines=lines), activity="reading", is_article=True,
                  article_title="A paid story", visible_text="")
        self.assertIn("already read on the PC", self.sent_text(0))
        note = self.vault.recent(1)[0]
        self.assertEqual(note.source, "screen")
        self.assertEqual(note.text, BODY1 + "\n\n" + BODY2)         # menus and buttons gone
        self.assertNotIn("Sign in", note.text)
        self.assertEqual(self.rows()[0]["detail"]["copy"], "pc")

    def test_too_little_screen_text_falls_back_to_the_models_copy(self):
        model_copy = "The model copied this paragraph because OCR had too little. " * 4
        self.look(page(ocr_lines=[("Two words", (10, 200, 80, 18))]), activity="reading",
                  is_article=True, article_title="A paid story", visible_text=model_copy)
        self.assertNotIn("already read on the PC", self.sent_text(0))
        self.assertIn("The model copied this paragraph", self.vault.recent(1)[0].text)

    def test_without_ocr_it_works_as_before(self):
        model_copy = "Paragraph copied by the model as before. " * 6
        self.look(page(), activity="reading", is_article=True, article_title="A paid story",
                  visible_text=model_copy)
        self.assertNotIn("already read on the PC", self.sent_text(0))
        self.assertIn("Paragraph copied by the model", self.vault.recent(1)[0].text)

    def test_the_card_writer_gets_the_pc_text(self):
        lines = ocr_lines([BODY1])
        self.look(obs(ocr_lines=lines), idea="The yields claim lacks a source.",
                  idea_strength=5, card_reply=SILENT)
        self.assertIn("Text on screen:", self.sent_text(1))
        self.assertIn("bond yields followed them up", self.sent_text(1))

    def test_a_secret_in_the_screen_text_keeps_nothing(self):
        lines = ocr_lines([BODY1, f"Paid with card {CARD_NUMBER} on Tuesday for the subscription renewal."])
        self.look(page(ocr_lines=lines), activity="reading", is_article=True,
                  article_title="A paid story", idea="x", idea_strength=5)
        self.assertEqual(self.claude.kinds(), ["look"])
        self.assertEqual(self.vault.stats()["notes"], 0)
        self.assertEqual(self.cards, [])

    def test_ocr_shapes(self):
        dicts = [{"text": "Menu", "box": {"x": 0, "y": 10, "w": 40, "h": 18}},
                 {"text": "one two three four five six seven", "x": 0, "y": 200},
                 {"text": "eight nine ten eleven twelve thirteen", "rect": (0, 222, 9, 240)}]
        ob = SimpleNamespace(ocr_lines=dicts)
        self.assertEqual(savings.article_text(ob, skip_top=50),
                         "one two three four five six seven eight nine ten eleven twelve "
                         "thirteen")
        plain = SimpleNamespace(ocr_lines=None, ocr_text="Menu\n" + BODY1)
        self.assertEqual(savings.article_text(plain), BODY1)
        self.assertEqual(savings.screen_text(plain), "Menu\n" + BODY1)
        self.assertEqual(savings.article_text(SimpleNamespace()), "")


# --- lever 13: the browser's bars ---

class CropTest(Base):
    def test_browser_bars_are_cut_and_the_arrow_still_lands_right(self):
        self.look(page(), idea="The headline overstates the rate rise.", idea_strength=5,
                  card_reply=card(target={"found": True, "x": 100, "y": 100, "w": 200, "h": 40}))
        img = None
        for b in self.claude.calls[0][1]["messages"][0]["content"]:
            if b["type"] == "image":
                import base64, io
                img = Image.open(io.BytesIO(base64.b64decode(b["source"]["data"])))
        crop = int(76 * 688 / 1032)
        self.assertEqual(img.size, (1280, 688 - crop))
        self.assertIn(f"Picture size: 1280 by {688 - crop} pixels.", self.sent_text(0))
        # 1.5 real pixels per picture pixel; the picture now starts 76 real pixels lower.
        top = round(crop * 1032 / 688)
        self.assertEqual(self.cards[-1]["target"], (150, top + 150, 450, top + 210))
        self.assertEqual(self.rows()[0]["detail"]["crop"], crop)

    def test_not_for_excel_full_screen_or_when_switched_off(self):
        self.assertEqual(savings.bars_crop(obs(), 76, lambda w: (96, None)), 0)
        full = page(rect=(0, 0, 1920, 1080))
        self.assertEqual(savings.bars_crop(full, 76, lambda w: (96, (0, 0, 1920, 1080))), 0)
        self.assertEqual(savings.bars_crop(page(), 0, lambda w: (96, None)), 0)
        scaled = savings.bars_crop(page(), 76, lambda w: (120, None))
        self.assertEqual(scaled, int(95 * 688 / 1032))              # 125% scaling

    def test_crop_keeps_a_dataclass_a_dataclass(self):
        from secondbrain.watcher import Observation
        ob = Observation(ts=0.0, reason="settled", window=SimpleNamespace(exe="brave.exe"),
                         kind="browser", app="Brave", url=None,
                         image=Image.new("RGB", (100, 100)), tokens=16, rect=(0, 0, 100, 100))
        out = savings.crop_top(ob, 10)
        self.assertIsInstance(out, Observation)
        self.assertEqual((out.image.size, out.rect), ((100, 90), (0, 10, 100, 100)))
        self.assertEqual(ob.image.size, (100, 100))                 # the original is untouched


# --- ledger detail ---

class LedgerDetailTest(Base):
    def test_each_call_says_why_it_was_made(self):
        self.look(idea="Tax rate in C9 looks off.", idea_strength=5, card_reply=SILENT)
        look, card_row = self.rows()
        self.assertEqual(look["purpose"], "look")
        self.assertEqual(look["detail"], {"reason": "settled", "app": "Excel",
                                          "kind": "spreadsheet", "copy": "model",
                                          "workbook": "none", "crop": 0})
        self.assertEqual(card_row["detail"], {"app": "Excel", "gate": "idea", "strength": 5,
                                              "passages": 0, "by_meaning": 0,
                                              "picture": True})
        self.assertEqual(self.ledger.calls_today(), 2)
        reloaded = Ledger(self.root / "spend.jsonl", daily_cap_inr=25)
        self.assertEqual(reloaded.calls_today(), 2)

    def test_a_wrapped_record_without_detail_still_works(self):
        seen = []
        real = self.ledger.record
        self.ledger.record = lambda usage, model, purpose: seen.append(purpose) or real(
            usage, model, purpose)
        self.look()
        self.assertEqual(seen, ["look"])


# --- lever 7: meaning search ---

class MeaningTest(Base):
    def make_meaning(self, embedder=None):
        m = Meaning(self.vault, embedder=embedder or FakeEmbedder())
        self.assertTrue(m.load())
        return m

    def test_vectors_are_kept_beside_the_vault_and_rebuilt_when_missing(self):
        self.vault.save_article(title="Rates", url="https://ex.com/r", text=BODY1)
        emb = FakeEmbedder()
        m = self.make_meaning(emb)
        store = self.root / "vault" / ".vectors.npz"
        self.assertTrue(store.exists())
        first = emb.calls
        again = self.make_meaning(emb)                  # read back, nothing embedded again
        self.assertEqual(emb.calls, first)
        self.assertEqual(again.refresh(), m.refresh())
        store.unlink()
        self.make_meaning(emb)
        self.assertGreater(emb.calls, first)
        self.assertTrue(store.exists())
        # The vault's own index ignores it (dot files are not notes).
        self.assertEqual(self.vault.stats()["notes"], 1)

    def test_search_by_meaning_and_new_notes_are_picked_up(self):
        m = self.make_meaning()
        q = m.query_vector("interest rates bond yields inflation central banks")
        self.assertEqual(m.search(q), [])
        self.vault.save_article(title="Rates", url="https://ex.com/r", text=BODY1)
        self.vault.save_article(title="Football", url="https://ex.com/f",
                                text="The striker scored twice in the derby on Sunday evening.")
        hits = m.search(q, floor=0.3)
        self.assertEqual([h.title for h in hits], ["Rates"])
        self.assertGreater(hits[0].score, 0.3)
        self.assertEqual(m.search(q, floor=0.3, exclude_ids=(hits[0].note_id,)), [])
        self.assertIsNone(m.similarity(None, BODY1))
        self.assertGreater(m.similarity(q, BODY1), m.similarity(
            q, "The striker scored twice in the derby on Sunday evening."))

    def test_a_card_finds_a_passage_by_meaning_alone(self):
        self.vault.save_article(title="Rates", url="https://ex.com/r", text=BODY1)
        self.meaning = self.make_meaning()
        self.cfg["meaning"]["floor"] = 0.3
        self.brain = self.make_brain()
        self.look(what="central banks interest rates inflation bond yields",
                  keywords=["monetary"], card_reply=SILENT)
        self.assertEqual(self.claude.kinds(), ["look", "card"])
        self.assertIn('From "Rates"', self.sent_text(1))
        self.assertEqual(self.rows()[1]["detail"]["by_meaning"], 1)

    def test_a_keyword_passage_far_in_meaning_is_not_offered(self):
        self.vault.save_article(title="Rates", url="https://ex.com/r", text=BODY1)
        self.meaning = self.make_meaning()
        self.cfg["meaning"]["floor"] = 0.99
        self.cfg["meaning"]["floor_with_keywords"] = 0.99
        self.brain = self.make_brain()
        self.look(what="football derby striker", keywords=["interest rates"])
        self.assertEqual(self.claude.kinds(), ["look"])

    def test_a_model_that_fails_to_load_leaves_keyword_search(self):
        class Broken:
            def embed(self, texts):
                raise RuntimeError("no model")
        self.vault.save_article(title="Rates", url="https://ex.com/r", text=BODY1)
        m = Meaning(self.vault, embedder=Broken())
        self.assertFalse(m.load())
        self.assertTrue(m.failed)
        self.assertFalse(m.ready)
        self.meaning = m
        self.brain = self.make_brain()
        self.look(keywords=["interest rates"], card_reply=SILENT)
        self.assertEqual(self.claude.kinds(), ["look", "card"])

    def test_not_ready_yet_means_keyword_search(self):
        self.vault.save_article(title="Rates", url="https://ex.com/r", text=BODY1)
        self.meaning = Meaning(self.vault, embedder=FakeEmbedder())     # never loaded
        self.brain = self.make_brain()
        self.look(keywords=["interest rates"], card_reply=SILENT)
        self.assertEqual(self.claude.kinds(), ["look", "card"])
        self.assertEqual(self.meaning.search(np.ones(64)), [])

    def test_loads_on_its_own_thread(self):
        import threading
        names = []

        class Slow(FakeEmbedder):
            def embed(self, texts):
                names.append(threading.current_thread().name)
                return super().embed(texts)
        self.vault.save_article(title="Rates", url="https://ex.com/r", text=BODY1)
        m = Meaning(self.vault, embedder=Slow())
        m.start()
        self.assertTrue(m.wait(10))
        self.assertEqual(names[0], "meaning")
        self.assertEqual(text_key("a"), text_key("a"))

    @unittest.skipUnless(os.environ.get("SB_REAL_MODEL") == "1",
                         "set SB_REAL_MODEL=1 to try the real model in models\\")
    def test_real_model_on_the_cpu(self):
        from secondbrain.meaning import load_model
        t = time.monotonic()
        model = load_model(ROOT / "models")
        loaded = time.monotonic() - t
        self.vault.save_article(title="Terminal growth", url="https://ex.com/tg", text=(
            "A terminal growth rate above the growth rate of the economy implies the firm "
            "eventually becomes the economy, which cannot happen."))
        self.vault.save_article(title="Dinner", url="https://ex.com/d",
                                text="We booked a table for eight people on Saturday night.")
        m = Meaning(self.vault, embedder=model, store_path=self.root / "v.npz")
        self.assertTrue(m.load())
        q = m.query_vector("Building the revenue forecast tab of a DCF; terminal growth 6.5%")
        hits = m.search(q, floor=0.0)
        print(f"\nreal model: loaded in {loaded:.1f} s; " + ", ".join(
            f"{h.title}={h.score:.2f}" for h in hits))
        self.assertEqual(hits[0].title, "Terminal growth")


if __name__ == "__main__":
    unittest.main()
