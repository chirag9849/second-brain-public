"""Draw the picture at the top of the README: the panel with its sample cards, beside a
made-up spreadsheet with the on-screen pointer. Nothing on the real screen is captured;
every word and number in the picture is made up (the panel's own SAMPLE_CARDS).

Runs on any system with PySide6 and Pillow (offscreen Qt off Windows):
    python scripts/readme_image.py docs/images/second-brain.png
"""
import os
import sys
import time
from pathlib import Path

if sys.platform != "win32":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw, ImageFilter, ImageFont  # noqa: E402
from PySide6.QtCore import QBuffer, QIODevice, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from secondbrain import config, winapi  # noqa: E402
from secondbrain import panel as panel_mod  # noqa: E402
from secondbrain.spotlight import _Bubble  # noqa: E402

W, H = 1600, 900
PANEL_W, PANEL_H = 430, 760


def to_pil(pixmap) -> Image.Image:
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.ReadWrite)
    pixmap.save(buf, "PNG")
    from io import BytesIO
    return Image.open(BytesIO(bytes(buf.data()))).convert("RGBA")


def pump(app, n=20):
    for _ in range(n):
        app.processEvents()
        time.sleep(0.02)


def font(size, bold=False):
    for name in (("Inter-Bold.otf" if bold else "Inter-Regular.otf"),
                 ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"),
                 ("segoeuib.ttf" if bold else "segoeui.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def spreadsheet(w, h) -> Image.Image:
    """A made-up DCF sheet, drawn by hand."""
    im = Image.new("RGB", (w, h), "#ffffff")
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, w, 44), fill="#217346")
    d.text((18, 12), "DCF model v3.xlsx  (made-up example)", fill="white", font=font(18, True))
    col_w, row_h, left, top = 180, 34, 50, 90
    cols = ["A", "B", "C", "D", "E"]
    for i, c in enumerate(cols):
        d.rectangle((left + i * col_w, top - row_h, left + (i + 1) * col_w, top), fill="#f3f3f3",
                    outline="#d0d0d0")
        d.text((left + i * col_w + col_w // 2 - 5, top - row_h + 8), c, fill="#555", font=font(15))
    rows = [("Valuation", "", "", "", ""), ("Revenue 2027", "", "1,240", "", ""),
            ("EBITDA margin", "", "18.0%", "", ""), ("Terminal growth", "", "6.5%", "", ""),
            ("Long-run GDP growth", "", "4.0%", "", ""), ("WACC", "", "11.2%", "", ""),
            ("Terminal value", "", "9,860", "", ""), ("Share of value", "", "78%", "", "")]
    for r, row in enumerate(rows):
        y = top + r * row_h
        d.rectangle((0, y, left, y + row_h), fill="#f3f3f3", outline="#d0d0d0")
        d.text((18, y + 8), str(r + 1), fill="#555", font=font(15))
        for i, val in enumerate(row):
            box = (left + i * col_w, y, left + (i + 1) * col_w, y + row_h)
            d.rectangle(box, outline="#e2e2e2")
            if val:
                d.text((box[0] + 10, y + 8), val, fill="#222", font=font(16, r == 0))
    return im


def main() -> int:
    out = next((a for a in sys.argv[1:] if not a.startswith("--")), "second-brain.png")
    # Windows-only window plumbing is not needed for a picture.
    winapi.make_companion = lambda *a, **k: []
    winapi.frosted_glass = lambda *a, **k: False
    panel_mod.Panel._register_hotkey = lambda self: None
    app = QApplication.instance() or QApplication(sys.argv[:1])
    cfg = config.load(Path("does-not-exist.toml"))        # the defaults only
    p = panel_mod.Panel(cfg, panel_mod.Bus())
    p.resize(PANEL_W, PANEL_H)
    p.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    p.set_status("watching", "Watching Excel")
    p.set_spend("Rs 3.40 of Rs 25 today")
    p.hint.setText("Ctrl+Alt+B pauses")
    now = time.time()
    for i, card in enumerate(panel_mod.SAMPLE_CARDS):
        p.add_card(dict(card, ts=now - 60 * (len(panel_mod.SAMPLE_CARDS) - i) ** 2))
    p.show()
    pump(app)
    panel_img = to_pil(p.grab())
    bubble = _Bubble(p.font())
    bubble.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    bubble.fill(panel_mod.SAMPLE_CARDS[1], lambda: None, lambda: None)
    bubble.show()
    pump(app, 10)
    bubble_img = to_pil(bubble.frame.grab())

    canvas = Image.new("RGB", (W, H), "#1b2230")
    sheet_w = W - PANEL_W - 120
    sheet = spreadsheet(sheet_w, H - 80)
    canvas.paste(sheet, (40, 40))
    # The panel's frosted glass: a blurred, darkened copy of what is behind it.
    px, py = W - PANEL_W - 40, (H - PANEL_H) // 2
    behind = canvas.crop((px, py, px + PANEL_W, py + PANEL_H)).filter(ImageFilter.GaussianBlur(18))
    tint = Image.new("RGB", behind.size, (10, 13, 19))
    glass = Image.blend(behind, tint, 0.78).convert("RGBA")
    mask = Image.new("L", glass.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, PANEL_W - 1, PANEL_H - 1), 12, fill=255)
    canvas.paste(glass, (px, py), mask)
    canvas.paste(panel_img, (px, py), panel_img)
    # The pointer: a ring on the cell and the bubble beside it.
    d = ImageDraw.Draw(canvas)
    cell = (40 + 50 + 2 * 180, 40 + 90 + 3 * 34, 40 + 50 + 3 * 180, 40 + 90 + 4 * 34)
    d.rounded_rectangle((cell[0] - 4, cell[1] - 4, cell[2] + 4, cell[3] + 4), 6,
                        outline="#ff6b6b", width=4)
    bx, by = cell[2] + 40, cell[1] - 20
    d.line((cell[2] + 6, (cell[1] + cell[3]) // 2, bx, by + 40), fill="#ff6b6b", width=3)
    canvas.paste(bubble_img, (bx, by), bubble_img)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out, optimize=True)
    print("saved", out, canvas.size)
    return 0


if __name__ == "__main__":
    sys.exit(main())
