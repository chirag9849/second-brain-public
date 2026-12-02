"""Settings, the Windows calls, the picture helpers and app naming.

The Windows tests make the real calls (a Jarvis lesson: at least one test runs the real
thing) but only read facts: the screens, the idle time, the window in front. No picture
of the screen is taken and no window is touched."""
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secondbrain import capture, config, context, winapi  # noqa: E402


class ConfigTest(unittest.TestCase):
    def test_defaults_without_a_file(self):
        cfg = config.load(Path(tempfile.gettempdir()) / f"missing-{uuid.uuid4().hex}.toml")
        self.assertEqual(cfg.panel.screen, 1)
        self.assertEqual(cfg.models.watch, "claude-haiku-5-5")
        self.assertEqual(cfg.spend.daily_cap_inr, 25)
        self.assertIn("AI and agents", cfg.vault.topics)

    def test_file_overrides_and_unknown_keys_are_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            p.write_text('[panel]\nscreen = 3\nnonsense = 1\n[watch]\nsettle_s = 2.5\n'
                         '[made_up]\nx = 1\n', encoding="utf-8")
            cfg = config.load(p)
        self.assertEqual(cfg.panel.screen, 3)
        self.assertEqual(cfg.panel.width, 430)          # untouched default
        self.assertEqual(cfg.watch.settle_s, 2.5)
        self.assertNotIn("nonsense", cfg.panel)
        self.assertNotIn("made_up", cfg)

    def test_broken_file_falls_back_and_says_so(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            p.write_text("[panel\nscreen = ", encoding="utf-8")
            cfg = config.load(p)
        self.assertEqual(cfg.panel.screen, 1)
        self.assertIn("mistake", cfg["_error"])

    def _load(self, data: bytes):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            p.write_bytes(data)
            return config.load(p)

    def test_byte_order_mark_and_utf16_are_read(self):
        # Notepad's "UTF-8 with BOM" and Windows PowerShell 5 (`>`, Out-File, Set-Content
        # -Encoding UTF8) save files like these. Before: every setting was dropped (BOM)
        # or config.load raised and the app never showed a window (UTF-16).
        text = '[spend]\ndaily_cap_inr = 50\n[privacy]\nextra_sites = ["bank.example"]\n'
        for name, data in (("utf-8 bom", b"\xef\xbb\xbf" + text.encode("utf-8")),
                           ("utf-16", text.encode("utf-16"))):
            with self.subTest(name):
                cfg = self._load(data)
                self.assertNotIn("_error", cfg)
                self.assertEqual(cfg.spend.daily_cap_inr, 50)
                self.assertEqual(cfg.privacy.extra_sites, ["bank.example"])

    def test_text_that_isnt_utf8_falls_back_and_says_so(self):
        cfg = self._load("[owner]\nabout = 'café'\n".encode("cp1252"))
        self.assertIn("UTF-8", cfg["_error"])
        self.assertEqual(cfg.owner.about, "")

    def test_a_string_where_a_list_belongs_is_one_item(self):
        # Before: "bank.example" was read letter by letter, so the site was never
        # blocked, and skip_titles = "Netflix" skipped every window with an "e" in it.
        cfg = self._load(b'[privacy]\nextra_sites = "bank.example"\nextra_apps = "diary.exe"\n'
                         b'[watch]\nskip_titles = "Netflix"\n')
        self.assertEqual(cfg.privacy.extra_sites, ["bank.example"])
        self.assertEqual(cfg.privacy.extra_apps, ["diary.exe"])
        self.assertEqual(cfg.watch.skip_titles, ["Netflix"])
        from secondbrain.privacy import Privacy
        p = Privacy(extra_sites=cfg.privacy.extra_sites, extra_apps=cfg.privacy.extra_apps)
        self.assertFalse(p.check("brave.exe", "Accounts", "https://bank.example/a").allowed)
        self.assertFalse(p.check("diary.exe", "My diary").allowed)

    def test_a_wrong_type_keeps_the_default_and_says_so(self):
        cfg = self._load(b'[spend]\ndaily_cap_inr = "25 INR"\nboost_until = 2026-12-31\n'
                         b'[panel]\nglass = "yes"\nwidth = 500.0\n')
        self.assertEqual(cfg.spend.daily_cap_inr, 25)
        self.assertIs(cfg.panel.glass, True)
        self.assertEqual(cfg.panel.width, 500.0)            # a float for an int is fine
        self.assertEqual(cfg.spend.boost_until, "2026-12-31")   # a TOML date is kept as text
        self.assertEqual(len(cfg["_warnings"]), 2)
        self.assertIn("spend.daily_cap_inr should be a number", cfg["_warnings"][0])
        self.assertEqual(config.daily_cap(cfg), 25.0)        # no crash at start

    def test_a_boost_date_in_another_format_is_flagged(self):
        cfg = self._load(b'[spend]\nboost_cap_inr = 200\nboost_until = "31-12-2026"\n')
        self.assertIn("boost_until", " ".join(cfg["_warnings"]))
        self.assertEqual(config.daily_cap(cfg, "2027-06-01"), 25.0)

    def test_wrong_shape_is_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            p.write_text('panel = 5\n', encoding="utf-8")
            cfg = config.load(p)
        self.assertEqual(cfg.panel.screen, 1)

    def test_no_section_name_hides_behind_a_dict_method(self):
        # cfg.keys once returned dict.keys instead of the [keys] section and crashed.
        cfg = config.load(Path(tempfile.gettempdir()) / f"missing-{uuid.uuid4().hex}.toml")
        for name, value in config.DEFAULTS.items():
            self.assertFalse(hasattr(dict, name), f"section '{name}' clashes with dict.{name}")
            for key in value:
                self.assertFalse(hasattr(dict, key), f"{name}.{key} clashes with dict.{key}")
        self.assertEqual(cfg.api.key_env, "SECOND_BRAIN_API_KEY")

    def test_missing_key_is_none(self):
        self.assertIsNone(config.api_key(f"SB_TEST_NO_SUCH_KEY_{uuid.uuid4().hex}"))


@unittest.skipUnless(sys.platform == "win32", "calls the real Windows APIs")
class WinapiTest(unittest.TestCase):
    def test_screens_are_numbered_and_sane(self):
        mons = winapi.monitors([144, 240, 60])
        self.assertGreaterEqual(len(mons), 1)
        self.assertEqual([m["number"] for m in mons], list(range(1, len(mons) + 1)))
        self.assertEqual(sum(1 for m in mons if m["primary"]), 1)
        for m in mons:
            l, t, r, b = m["rect"]
            self.assertGreater(r - l, 300)
            self.assertGreater(b - t, 200)
            self.assertTrue(m["device"].startswith("\\\\.\\DISPLAY"))
            self.assertGreater(m["hz"], 0)
            self.assertEqual(winapi.monitor_rect(m["handle"]), m["rect"])

    def test_refresh_order_decides_the_numbers(self):
        mons = winapi.monitors([])
        rates = [m["hz"] for m in mons]
        if len(set(rates)) < 2:
            self.skipTest("needs two screens with different refresh rates")
        wanted = sorted(set(rates))
        numbered = winapi.monitors(wanted)
        self.assertEqual([m["hz"] for m in numbered[:len(wanted)]], wanted)

    def test_idle_seconds(self):
        idle = winapi.idle_seconds()
        self.assertGreaterEqual(idle, 0.0)
        self.assertLess(idle, 60 * 60 * 24 * 50)

    def test_foreground_shape(self):
        win = winapi.foreground()
        if win is None:
            self.skipTest("no window in front (locked screen?)")
        self.assertIsInstance(win.title, str)
        self.assertEqual(win.exe, win.exe.lower())
        self.assertGreaterEqual(win.size[0], 0)
        self.assertGreater(win.pid, 0)

    def test_clip(self):
        self.assertEqual(winapi.clip((-8, -8, 1928, 1088), (0, 0, 1920, 1080)),
                         (0, 0, 1920, 1080))
        self.assertEqual(winapi.clip((100, 100, 300, 300), (0, 0, 1920, 1080)),
                         (100, 100, 300, 300))
        self.assertIsNone(winapi.clip((2000, 0, 2100, 100), (0, 0, 1920, 1080)))

    def test_parse_hotkey(self):
        self.assertEqual(winapi.parse_hotkey("ctrl+alt+b"),
                         (winapi.MOD_CONTROL | winapi.MOD_ALT | winapi.MOD_NOREPEAT, ord("B")))
        self.assertEqual(winapi.parse_hotkey("Ctrl + Shift + F9")[1], 0x78)
        self.assertIsNone(winapi.parse_hotkey("b"))             # a bare key would be swallowed
        self.assertIsNone(winapi.parse_hotkey("ctrl+alt"))
        self.assertIsNone(winapi.parse_hotkey("ctrl+banana"))
        self.assertIsNone(winapi.parse_hotkey(""))

    def test_single_instance_and_stop_event(self):
        tag = uuid.uuid4().hex
        mutex, event = f"Local\\SBTest-{tag}", f"Local\\SBTestStop-{tag}"
        self.assertFalse(winapi.is_running(mutex))
        self.assertTrue(winapi.claim_single_instance(mutex))
        self.assertTrue(winapi.is_running(mutex))
        self.assertFalse(winapi.claim_single_instance(mutex))       # a second copy
        self.assertFalse(winapi.request_stop(event))                # nobody listening yet
        handle = winapi.create_stop_event(event)
        self.assertIsNotNone(handle)
        self.assertFalse(winapi.stop_requested(handle))
        self.assertTrue(winapi.request_stop(event))
        self.assertTrue(winapi.stop_requested(handle))


class CaptureTest(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(7)
        self.img = Image.fromarray(rng.integers(0, 255, (1080, 1920, 3), dtype=np.uint8), "RGB")

    def test_thumb_and_change(self):
        a = capture.thumb(self.img)
        self.assertEqual(a.shape, (108, 192))
        self.assertEqual(capture.changed_fraction(a, a), 0.0)
        self.assertEqual(capture.changed_fraction(a, None), 1.0)
        self.assertEqual(capture.changed_fraction(a, a[:50]), 1.0)
        b = a.copy()
        b[:54] += 100                               # the top half changed
        self.assertAlmostEqual(capture.changed_fraction(a, b), 0.5, delta=0.1)

    def test_one_changed_line_of_text_is_below_the_threshold(self):
        page = Image.new("RGB", (1920, 1080), "white")
        a = capture.thumb(page)
        page.paste(Image.new("RGB", (2, 22), "black"), (400, 300))      # a text cursor
        self.assertLess(capture.changed_fraction(a, capture.thumb(page)), 0.012)

    def test_scrolled_page_is_above_the_threshold(self):
        page = Image.new("RGB", (1920, 1080), "white")
        for y in range(40, 1040, 60):
            page.paste(Image.new("RGB", (1400, 18), "black"), (200, y))
        scrolled = Image.new("RGB", (1920, 1080), "white")
        scrolled.paste(page, (0, -30))
        self.assertGreater(capture.changed_fraction(capture.thumb(page),
                                                    capture.thumb(scrolled)), 0.012)

    def test_mostly_black(self):
        self.assertTrue(capture.mostly_black(capture.thumb(Image.new("RGB", (800, 600), "black"))))
        self.assertFalse(capture.mostly_black(capture.thumb(self.img)))
        dark_page = Image.new("RGB", (800, 600), (30, 30, 30))          # a dark theme is not blank
        self.assertFalse(capture.mostly_black(capture.thumb(dark_page)))

    def test_shrink_and_tokens(self):
        small = capture.shrink(self.img, 1280)
        self.assertEqual(small.size, (1280, 720))
        self.assertEqual(capture.image_tokens(small.size), 46 * 26)
        self.assertIs(capture.shrink(small, 1280), small)               # already small enough
        tall = capture.shrink(Image.new("RGB", (900, 1800)), 1280)
        self.assertEqual(tall.size, (640, 1280))

    def test_png_round_trip(self):
        import io
        small = capture.shrink(self.img, 320)
        back = Image.open(io.BytesIO(capture.png_bytes(small)))
        self.assertEqual(back.size, small.size)
        self.assertEqual(back.format, "PNG")


class ContextTest(unittest.TestCase):
    def test_apps(self):
        self.assertEqual(context.app_kind("excel.exe", "DCF model v3.xlsx - Excel"),
                         ("spreadsheet", "Excel"))
        self.assertEqual(context.app_kind("claude.exe", "Claude"), ("ai chat", "Claude"))
        self.assertEqual(context.app_kind("EXCEL.EXE", "x")[0], "spreadsheet")
        self.assertEqual(context.app_kind("somegame.exe", "x"), ("other", "Somegame"))
        self.assertEqual(context.app_kind("", ""), ("other", "App"))

    def test_web_apps_inside_the_browser(self):
        self.assertEqual(context.app_kind("brave.exe", "Inbox (3) - Gmail - Brave"),
                         ("email", "Gmail (Brave)"))
        self.assertEqual(context.app_kind("brave.exe", "Claude - Brave"),
                         ("ai chat", "Claude (Brave)"))
        self.assertEqual(context.app_kind("brave.exe", "Why terminal growth matters - Mint - Brave"),
                         ("browser", "Brave"))
        self.assertEqual(context.app_kind("applicationframehost.exe", "WhatsApp"),
                         ("chat", "WhatsApp"))

    def test_page_title(self):
        self.assertEqual(context.page_title("An article - Mint - Brave"), "An article - Mint")
        self.assertEqual(context.page_title("An article " + chr(0x2014) + " Mozilla Firefox"),
                         "An article")
        self.assertEqual(context.page_title("Brave"), "Brave")


if __name__ == "__main__":
    unittest.main()
