"""A small PAID test of the real Claude calls, on pictures this script draws itself.

Nothing from the screen is used: the "article" and the "spreadsheet" are drawn here, and
the "open workbook" is a made-up text, so the real Excel is never touched and no action
is carried out. It makes about five calls (two looks, a card and a summary on Haiku, and
an answer on Sonnet), a few rupees at most, and records them in the real spend ledger so
the day's total stays true. Notes go to a temporary vault, not the owner's.

Run:  .venv\\Scripts\\python.exe scripts\\smoke_api.py
"""
import json
import sys
import tempfile
import textwrap
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import anthropic  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from secondbrain import actions, config, reader  # noqa: E402
from secondbrain.brain import Brain  # noqa: E402
from secondbrain.privacy import Privacy  # noqa: E402
from secondbrain.spend import Ledger  # noqa: E402
from secondbrain.store import Vault  # noqa: E402

ARTICLE_TITLE = "Why terminal growth decides most of a DCF"
ARTICLE = [
    "In a typical discounted cash flow model, the terminal value accounts for sixty to "
    "eighty percent of the total. The single number that drives it is the terminal "
    "growth rate, and small changes in that rate move the valuation more than any "
    "forecast of next year's revenue.",
    "A terminal growth rate above the long-run growth rate of the economy implies that "
    "the company eventually becomes larger than the economy itself, which cannot happen. "
    "For that reason the rate should not exceed nominal GDP growth, and for a mature "
    "company it should usually sit below it.",
    "The second check is the gap between the discount rate and the growth rate. When "
    "the gap falls under three percentage points, the formula turns unstable and the "
    "terminal value swings wildly with each small change in either input.",
    "A practical habit is to compute the terminal value twice, once with a growth rate "
    "and once with an exit multiple, and to investigate whenever the two answers differ "
    "by more than a fifth.",
]
SHEET = [("Assumptions", ""), ("WACC", "8.0%"), ("Terminal growth rate", "6.5%"),
         ("Long-run nominal GDP growth", "4.0%"), ("Final year free cash flow", "1,250"),
         ("Terminal value", "88,750"), ("Share of value from terminal value", "91%")]
WORKBOOK = """# Workbook: DCF model.xlsx  (open in Excel, unsaved edits included)
Path: C:\\path\\to\\DCF model.xlsx
## Sheet: Valuation  (rows 2-8, cols B-C)
B2: Assumptions
B3: WACC
C3: 0.08
B4: Terminal growth rate
C4: 0.065
B5: Long-run nominal GDP growth
C5: 0.04
B6: Final year free cash flow
C6: 1250
B7: Terminal value
C7: =C6*(1+C4)/(C3-C4)  -> 88750
B8: Share of value from terminal value
C8: =C7/(C7+8800)  -> 0.9098
## Other sheets
Forecast
WACC"""


def font(size: int):
    for name in ("segoeui.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(f"C:\\Windows\\Fonts\\{name}", size)
        except OSError:
            continue
    return ImageFont.load_default()


def article_picture() -> Image.Image:
    img = Image.new("RGB", (1280, 720), "white")
    d = ImageDraw.Draw(img)
    d.text((90, 40), ARTICLE_TITLE, fill="black", font=font(34))
    y = 110
    for para in ARTICLE:
        for line in textwrap.wrap(para, 100):
            d.text((90, y), line, fill=(30, 30, 30), font=font(21))
            y += 31
        y += 16
    return img


def sheet_picture() -> Image.Image:
    """Rows 2 to 8, labels in column B (x 60 to 620), values in column C (x 620 to 860)."""
    img = Image.new("RGB", (1280, 720), "white")
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, 1280, 44), fill=(33, 115, 70))
    d.text((16, 8), "DCF model.xlsx  -  Excel", fill="white", font=font(22))
    for i, (label, value) in enumerate(SHEET):
        y = 80 + i * 46
        d.rectangle((60, y, 620, y + 46), outline=(190, 190, 190))
        d.rectangle((620, y, 860, y + 46), outline=(190, 190, 190))
        d.text((24, y + 10), str(i + 2), fill=(120, 120, 120), font=font(18))
        d.text((72, y + 9), label, fill="black", font=font(22))
        d.text((640, y + 9), value, fill="black", font=font(22))
    d.text((300, 54), "B", fill=(120, 120, 120), font=font(16))
    d.text((730, 54), "C", fill=(120, 120, 120), font=font(16))
    return img


C4_BOX = (620, 172, 860, 218)       # where the terminal growth value is in the picture


def main() -> int:
    cfg = config.load()
    key = config.api_key(cfg.api.key_env)
    if not key:
        print(f"No key saved under {cfg.api.key_env}.")
        return 1
    client = anthropic.Anthropic(api_key=key, timeout=60.0, max_retries=1)
    tmp = tempfile.TemporaryDirectory()
    vault = Vault(Path(tmp.name) / "vault", list(cfg.vault.topics))
    ledger = Ledger(config.DATA / "spend.jsonl", usd_to_inr=float(cfg.spend.usd_to_inr),
                    daily_cap_inr=config.daily_cap(cfg))
    before = ledger.today_inr()
    cards: list[dict] = []
    fake_reader = SimpleNamespace(
        looks_fetchable=reader.looks_fetchable, normalise_url=reader.normalise_url,
        fetch_article=reader.fetch_article,
        read_open_workbook=lambda **kw: reader.FileText(
            ok=True, why="ok", path="C:\\path\\to\\DCF model.xlsx", kind="workbook", text=WORKBOOK))
    brain = Brain(cfg, client=client, vault=vault, ledger=ledger, privacy=Privacy(),
                  reader=fake_reader, emit_card=cards.append, screen_number=lambda m: 2,
                  data_dir=None)

    answers = []
    real_ask, real_record = brain._ask, ledger.record

    def ask(**kw):
        t = time.monotonic()
        out = real_ask(**kw)
        answers.append((kw["purpose"], kw["model"], round(time.monotonic() - t, 1), out))
        return out

    usages = []

    def record(usage, model, purpose):
        usd = real_record(usage, model, purpose)
        usages.append((purpose, model, usage.input_tokens, usage.output_tokens,
                       getattr(usage, "cache_read_input_tokens", 0) or 0, usd))
        return usd

    brain._ask, ledger.record = ask, record

    def look(img, **kw):
        base = dict(reason="settled", tokens=0, seq=1, url=None, rect=(0, 0, 1280, 720))
        base.update(kw)
        brain.process(SimpleNamespace(image=img, **base))

    print("1. A drawn article in a browser")
    look(article_picture(), app="Brave", kind="browser",
         window=SimpleNamespace(title=f"{ARTICLE_TITLE} - Example - Brave", exe="brave.exe",
                                hwnd=1, monitor=0))
    print("2. A drawn spreadsheet with terminal growth above GDP growth, as if in Excel")
    look(sheet_picture(), app="Excel", kind="spreadsheet",
         window=SimpleNamespace(title="DCF model.xlsx - Excel", exe="excel.exe", hwnd=2,
                                monitor=0))
    print("3. A spoken question")
    brain.answer("What is the biggest problem with this model, and what should I change first?")

    print("\n--- what Claude answered ---")
    for purpose, model, secs, out in answers:
        print(f"\n[{purpose}] {model}, {secs} s")
        print(json.dumps(out, indent=1, ensure_ascii=False)[:1500] if out else "  (no usable answer)")
    print("\n--- cards the panel would show ---")
    for c in cards:
        print(f"\n[{c['kind'].upper()}]{' IMPORTANT' if c.get('priority') == 'high' else ''}  "
              f"{c.get('where', '')}")
        print(f"  {c.get('headline')}")
        for p in c.get("points") or []:
            print(f"   - {p}")
        if c.get("why"):
            print(f"  Why: {c['why']}")
        if c.get("quote"):
            print(f'  "{c["quote"]}"  From: {c.get("source_title")}')
        if c.get("action"):
            print(f"  IMPLEMENT -> {actions.describe(c['action'])}   ({c['action']['label']})")
        if c.get("target"):
            t = c["target"]
            hit = not (t[2] < C4_BOX[0] or t[0] > C4_BOX[2] or t[3] < C4_BOX[1] or t[1] > C4_BOX[3])
            print(f"  ARROW at {t}; the C4 cell is at {C4_BOX}; overlaps it: {hit}")
    print("\n--- what it cost ---")
    for purpose, model, tin, tout, cread, usd in usages:
        print(f"{purpose:8} {model:18} in {tin:5}  out {tout:4}  cache read {cread:5}  "
              f"Rs {usd * float(cfg.spend.usd_to_inr):.4f}")
    print(f"Total for this test: Rs {ledger.today_inr() - before:.3f}")
    print(f"Ledger now: {ledger.summary()}")

    kinds = [a[0] for a in answers]
    card_kinds = [c["kind"] for c in cards]
    ok = (all(a[3] is not None for a in answers) and "card" in kinds and "answer" in kinds
          and "summary" in kinds and "answer" in card_kinds
          and any(k in card_kinds for k in ("fix", "check", "link", "improve")))
    print(f"\nCalls: {kinds}. Cards: {card_kinds}.")
    print("RESULT:", "the real API accepts every call" if ok else "something needs fixing")
    vault.close()
    tmp.cleanup()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
