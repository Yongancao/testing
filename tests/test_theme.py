import re
import unittest

from scheduler import theme


class CssTest(unittest.TestCase):
    def test_does_not_force_a_page_colour_so_light_and_dark_both_work(self):
        self.assertNotIn("background-color", theme.CSS)
        self.assertNotIn("color-scheme", theme.CSS)
        self.assertIn("background-image", theme.CSS)       # a wash on top of the base

    def test_text_colour_is_only_set_where_the_element_has_its_own_background(self):
        for number, line in enumerate(theme.CSS.splitlines(), start=1):
            stripped = line.strip()
            if re.match(r"^color:", stripped):
                self.assertTrue(
                    "white" in stripped,
                    f"line {number} sets a text colour that is not white: {stripped}",
                )

    def test_washes_and_panels_are_translucent(self):
        self.assertGreaterEqual(theme.CSS.count("rgba("), 8)

    def test_braces_balance_and_style_tags_wrap_everything(self):
        self.assertEqual(theme.CSS.count("{"), theme.CSS.count("}"))
        self.assertTrue(theme.CSS.strip().startswith("<style>"))
        self.assertTrue(theme.CSS.strip().endswith("</style>"))

    def test_primary_buttons_have_two_selectors(self):
        self.assertIn('[kind="primary"]', theme.CSS)
        self.assertIn("stBaseButton-primary", theme.CSS)


class HtmlTest(unittest.TestCase):
    def test_banner_escapes_text(self):
        html = theme.banner_html("<script>alert(1)</script>", "a & b")
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("a &amp; b", html)

    def test_steps_mark_done_active_and_upcoming(self):
        html = theme.steps_html(2)
        self.assertEqual(html.count('class="sra-step done"'), 1)
        self.assertEqual(html.count('class="sra-step active"'), 1)
        self.assertEqual(html.count('class="sra-step"'), 1)
        self.assertIn("✓ · Describe your day", html)
        self.assertIn("2 · Your schedule", html)

    def test_first_step_has_nothing_done(self):
        html = theme.steps_html(1)
        self.assertNotIn("done", html)
        self.assertEqual(html.count("sra-step active"), 1)

    def test_last_step(self):
        html = theme.steps_html(3)
        self.assertEqual(html.count("sra-step done"), 2)


if __name__ == "__main__":
    unittest.main()
