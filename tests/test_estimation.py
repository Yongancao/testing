import json
import unittest

from scheduler.estimation import (
    MAX_MINUTES,
    MIN_MINUTES,
    build_estimate_prompt,
    even_split,
    fit_estimates,
    parse_estimates,
    time_budget,
)
from scheduler.problem import Block, Problem, Task

# 09:00-18:00 = 540 min, minus a 60 min meeting = 480 free; known tasks use 120
DAY = Problem(
    540, 1080,
    (Task("write_report", 120),
     Task("ml_proj", 60, deadline=900),     # 60 is only a placeholder
     Task("dl_proj", 60)),
    (Block(780, 840, "team_meeting"),),
)
MISSING = ["ml_proj", "dl_proj"]


class TimeBudgetTest(unittest.TestCase):
    def test_budget(self):
        self.assertEqual(time_budget(DAY, MISSING),
                         {"free": 480, "known": 120, "left": 360})

    def test_never_negative(self):
        crowded = Problem(540, 600, (Task("a", 120), Task("b", 60)))
        self.assertEqual(time_budget(crowded, ["b"])["left"], 0)


class PromptTest(unittest.TestCase):
    def setUp(self):
        self.prompt = build_estimate_prompt(DAY, MISSING, "I need to do my projects.")

    def test_contains_the_facts_the_model_needs(self):
        for expected in ("I need to do my projects.", "09:00 to 18:00",
                         "team_meeting, 13:00 to 14:00", "write_report: 120 minutes",
                         "Free time in total: 480", "Time left for the tasks that need a length: 360",
                         "multiples of 5", "JSON object", "must be finished by 15:00"):
            self.assertIn(expected, self.prompt)

    def test_unknown_tasks_are_listed_without_their_placeholder_length(self):
        self.assertIn("  - ml_proj (must be finished by 15:00)", self.prompt)
        self.assertIn("  - dl_proj\n", self.prompt)
        self.assertNotIn("dl_proj: 60 minutes", self.prompt)

    def test_overnight_days_use_readable_clock_labels(self):
        night = Problem(720, 1560, (Task("a", 60),))
        self.assertIn("12:00 to 02:00 (next day)", build_estimate_prompt(night, ["a"], "x"))


class ParseEstimatesTest(unittest.TestCase):
    def test_valid_reply(self):
        estimates, errors = parse_estimates('{"ml_proj": 180, "dl_proj": 120}', MISSING)
        self.assertEqual(errors, ())
        self.assertEqual(estimates, {"ml_proj": 180, "dl_proj": 120})

    def test_chatty_fenced_and_wrapped_replies(self):
        for reply in ('Sure!\n```json\n{"ml_proj": 90, "dl_proj": 60}\n```',
                      '{"estimates": {"ml_proj": 90, "dl_proj": 60}}'):
            with self.subTest(reply=reply):
                estimates, errors = parse_estimates(reply, MISSING)
                self.assertEqual((errors, estimates), ((), {"ml_proj": 90, "dl_proj": 60}))

    def test_rounding_and_clamping(self):
        reply = '{"ml_proj": 47, "dl_proj": 48.6}'
        self.assertEqual(parse_estimates(reply, MISSING)[0], {"ml_proj": 45, "dl_proj": 50})
        estimates, _ = parse_estimates('{"ml_proj": 1, "dl_proj": 99999}', MISSING)
        self.assertEqual(estimates, {"ml_proj": MIN_MINUTES, "dl_proj": MAX_MINUTES})

    def test_extra_keys_are_ignored(self):
        estimates, errors = parse_estimates('{"ml_proj": 60, "dl_proj": 60, "nap": 20}', MISSING)
        self.assertEqual((errors, sorted(estimates)), ((), sorted(MISSING)))

    def test_unusable_values_are_reported(self):
        cases = [('{"ml_proj": 60}', "dl_proj"),                  # id left out
                 ('{"ml_proj": "long", "dl_proj": 60}', "ml_proj"),
                 ('{"ml_proj": true, "dl_proj": 60}', "ml_proj"),
                 ('{"ml_proj": null, "dl_proj": 60}', "ml_proj"),
                 ('{"ml_proj": 0, "dl_proj": 60}', "ml_proj"),
                 ('{"ml_proj": -30, "dl_proj": 60}', "ml_proj"),
                 ('{"ml_proj": NaN, "dl_proj": 60}', "ml_proj")]
        for reply, culprit in cases:
            with self.subTest(reply=reply):
                _, errors = parse_estimates(reply, MISSING)
                self.assertEqual(len(errors), 1)
                self.assertIn(culprit, errors[0])

    def test_unreadable_replies(self):
        for reply in ("I don't know", "", None, "[1, 2, 3]"):
            with self.subTest(reply=reply):
                estimates, errors = parse_estimates(reply, MISSING)
                self.assertEqual(estimates, {})
                self.assertTrue(errors)


class FitEstimatesTest(unittest.TestCase):
    def test_estimates_that_fit_are_untouched(self):
        fitted, scaled = fit_estimates({"a": 60, "b": 90}, 200)
        self.assertEqual((fitted, scaled), ({"a": 60, "b": 90}, False))

    def test_too_long_estimates_are_scaled_down_proportionally(self):
        fitted, scaled = fit_estimates({"a": 180, "b": 180, "c": 120}, 300)
        self.assertTrue(scaled)
        self.assertLessEqual(sum(fitted.values()), 300)
        self.assertGreater(sum(fitted.values()), 240)         # not wastefully small
        self.assertEqual(fitted["a"], fitted["b"])             # proportions kept
        self.assertGreater(fitted["a"], fitted["c"])
        for value in fitted.values():
            self.assertEqual(value % 15, 0)

    def test_minimums_can_force_a_trim(self):
        fitted, scaled = fit_estimates({"a": 15, "b": 15, "c": 600}, 100)
        self.assertTrue(scaled)
        self.assertLessEqual(sum(fitted.values()), 100)
        self.assertGreaterEqual(min(fitted.values()), 15)

    def test_hopeless_budget_returns_the_minimums(self):
        fitted, scaled = fit_estimates({"a": 60, "b": 60}, 10)
        self.assertEqual(fitted, {"a": 15, "b": 15})
        self.assertTrue(scaled)

    def test_empty(self):
        self.assertEqual(fit_estimates({}, 100), ({}, False))


class EvenSplitTest(unittest.TestCase):
    def test_split(self):
        self.assertEqual(even_split(360, ["a", "b", "c"]), {"a": 120, "b": 120, "c": 120})
        self.assertEqual(even_split(100, ["a", "b", "c"]), {"a": 30, "b": 30, "c": 30})

    def test_tiny_budget_still_gives_a_minimum(self):
        self.assertEqual(even_split(10, ["a", "b"]), {"a": 15, "b": 15})

    def test_nothing_to_split(self):
        self.assertEqual(even_split(100, []), {})


if __name__ == "__main__":
    unittest.main()
