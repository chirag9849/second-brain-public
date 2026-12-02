"""Emphasis marks: what a model may put in a card's line, and what can never get through."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from secondbrain import marks  # noqa: E402

RED = "#ff6b6b"


class MarksTest(unittest.TestCase):
    def test_bold_takes_the_cards_colour(self):
        out = marks.rich("Growth is **6.5%** here", RED)
        self.assertEqual(out, 'Growth is <span style="font-weight:700; color:#ff6b6b;">6.5%</span> here')

    def test_underline_is_white_and_underlined(self):
        out = marks.rich("Lower __C4__ now", RED)
        self.assertIn('<span style="text-decoration:underline; font-weight:700; color:#ffffff;">C4</span>', out)
        self.assertTrue(out.startswith("Lower ") and out.endswith(" now"))

    def test_both_in_one_line(self):
        out = marks.rich("**Lower** __C4__ to 4.0%", RED)
        self.assertEqual(out.count("<span"), 2)
        self.assertEqual(marks.plain("**Lower** __C4__ to 4.0%"), "Lower C4 to 4.0%")

    def test_plain_text_passes_through(self):
        self.assertEqual(marks.rich("Nothing marked here", RED), "Nothing marked here")
        self.assertEqual(marks.plain("Nothing marked here"), "Nothing marked here")
        self.assertEqual(marks.rich("", RED), "")
        self.assertEqual(marks.plain(None), "")

    def test_a_model_cannot_add_its_own_tags(self):
        evil = ('<a href="http://evil.example">click</a> <img src=x onerror=alert(1)> '
                '**<b>bold</b>** __<script>x</script>__ & "quoted"')
        out = marks.rich(evil, RED)
        for bad in ("<a ", "<img", "<script", "<b>", "href=\"http"):
            self.assertNotIn(bad, out)
        self.assertIn("&lt;a href=&quot;http://evil.example&quot;&gt;", out)
        self.assertIn("&amp;", out)
        # The only tags in the result are the spans this module writes.
        import re
        tags = set(re.findall(r"<(/?\w+)", out))
        self.assertEqual(tags, {"span", "/span"})

    def test_a_mark_cannot_carry_style_or_break_out_of_the_span(self):
        out = marks.rich('**x" style="font-size:90px** and __a;color:red">b__', RED)
        self.assertNotIn('style="font-size', out)
        self.assertEqual(out.count('style="'), 2)          # the two this module wrote

    def test_unbalanced_or_empty_marks_stay_as_text(self):
        self.assertEqual(marks.rich("a ** b", RED), "a ** b")
        self.assertEqual(marks.rich("snake_case__name", RED), "snake_case__name")
        self.assertEqual(marks.rich("2 ** 3 ** 4", RED), "2 ** 3 ** 4")     # spaces inside: not a mark
        self.assertEqual(marks.rich("****", RED), "****")
        self.assertEqual(marks.plain("a ** b"), "a ** b")

    def test_a_python_name_with_double_underscores_is_marked_only_when_closed(self):
        self.assertEqual(marks.plain("call __init__ first"), "call init first")
        self.assertEqual(marks.plain("one __dunder only"), "one __dunder only")

    def test_bad_colour_falls_back_to_white(self):
        for colour in ("red; background:url(x)", "", None, "#12", "#gggggg"):
            out = marks.rich("**x**", colour)
            self.assertIn("color:#ffffff;", out)

    def test_newlines_become_breaks(self):
        self.assertEqual(marks.rich("a\nb", RED), "a<br>b")

    def test_hindi_and_symbols_survive(self):
        text = "**" + chr(0x0930) + chr(0x093E) + chr(0x091C) + "** grows 5% → 6%"
        self.assertEqual(marks.plain(text), text.replace("**", ""))
        self.assertIn(chr(0x0930), marks.rich(text, RED))


if __name__ == "__main__":
    unittest.main()
