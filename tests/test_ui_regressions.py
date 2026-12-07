"""Offline regressions for duration inputs and availability editing."""

import datetime
import unittest
from unittest.mock import patch

from scheduler import assistant
from scheduler.checker import check_plan
from scheduler.methods import run_solver
from scheduler.problem import Problem, Task
from tests.test_app_smoke import FakeStreamlit, run_app


def clock(minutes):
    return datetime.time((minutes // 60) % 24, minutes % 60)


class AvailabilityConversionTest(unittest.TestCase):
    def test_edited_hours_keep_the_correct_day(self):
        cases = [
            # old start/end, selected start/end, expected start/end
            ((540, 1080), (540, 60), (540, 1500)),  # extend past midnight
            ((1200, 1560), (1140, 120), (1140, 1560)),  # start earlier
            ((0, 1440), (0, 0), (0, 1440)),  # preserve a full day
            ((540, 1080), (540, 0), (540, 1440)),  # end at midnight
            ((1200, 1560), (1200, 1380), (1200, 1380)),  # end same day
            ((540, 1080), (540, 540), (540, 1980)),  # equal clocks: 24h
            ((540, 1800), (540, 360), (540, 1800)),  # preserve >24h window
            ((0, 2880), (0, 0), (0, 2880)),  # preserve horizon endpoint
        ]
        for old, selected, expected in cases:
            with self.subTest(old=old, selected=selected):
                problem = Problem(*old, (Task("a", 2),))
                self.assertEqual(assistant.hours_from_clocks(
                    clock(selected[0]), clock(selected[1]), problem), expected)

    def test_unchanged_deadline_keeps_its_day_offset(self):
        problem = Problem(540, 1800, (Task("a", 30, deadline=1740),))
        self.assertEqual(assistant.minutes_from_clock(
            clock(1740), problem, previous=1740), 1740)


class DurationAndHoursUITest(unittest.TestCase):
    def make_state(self, start=540, end=1080, duration=30, deadline=None):
        problem = Problem(start, end, (Task("a", duration, deadline=deadline),))
        result = run_solver(problem)
        self.assertTrue(result.valid)
        return {"problem": problem, "plan": result.plan, "version": 1}

    def run_edit(self, state, *, bulk=False, times=None, numbers=None, checks=None):
        fake = FakeStreamlit(
            state, clicks=["Repair with these edits" if bulk else "Repair my schedule"],
            selections={"What changed?": "Change my available hours"},
            times=times, numbers=numbers, checks=checks)
        run_app(fake)
        self.assertEqual(fake.kinds("error"), [])
        result = state["repair"]
        self.assertTrue(result["best"].valid)
        self.assertTrue(check_plan(result["change"].problem, result["best"].plan).valid)
        return result["change"].problem

    def test_simple_hours_can_extend_past_midnight(self):
        changed = self.run_edit(self.make_state(), times={"My day ends at": clock(60)})
        self.assertEqual((changed.day_start, changed.day_end), (540, 1500))

    def test_simple_hours_can_start_earlier_in_an_overnight_day(self):
        changed = self.run_edit(self.make_state(1200, 1560),
                                times={"My day starts at": clock(1140)})
        self.assertEqual((changed.day_start, changed.day_end), (1140, 1560))

    def test_bulk_hours_can_extend_past_midnight(self):
        changed = self.run_edit(self.make_state(), bulk=True,
                                times={"Day ends at": clock(60)})
        self.assertEqual((changed.day_start, changed.day_end), (540, 1500))

    def test_bulk_hours_can_start_earlier_in_an_overnight_day(self):
        changed = self.run_edit(self.make_state(1200, 1560), bulk=True,
                                times={"Day starts at": clock(1140)})
        self.assertEqual((changed.day_start, changed.day_end), (1140, 1560))

    def test_duration_only_edit_preserves_midnight_start(self):
        changed = self.run_edit(self.make_state(0, 1440), bulk=True,
                                numbers={"Minutes for a": 31})
        self.assertEqual((changed.day_start, changed.day_end), (0, 1440))
        self.assertEqual(changed.task("a").duration, 31)

    def test_new_deadline_uses_the_edited_availability(self):
        changed = self.run_edit(
            self.make_state(), bulk=True,
            times={"Day ends at": clock(120), "Done by, a": clock(60)},
            checks={"Deadline for a": True})
        self.assertEqual(changed.task("a").deadline, 1500)

    def test_unchanged_deadline_is_not_shifted_by_new_hours(self):
        changed = self.run_edit(
            self.make_state(deadline=1020), bulk=True,
            times={"Day ends at": clock(60)})
        self.assertEqual(changed.task("a").deadline, 1020)

    def test_duration_only_edit_preserves_next_day_deadline(self):
        changed = self.run_edit(
            self.make_state(540, 2400, deadline=2280), bulk=True,
            numbers={"Minutes for a": 31})
        self.assertEqual(changed.task("a").deadline, 2280)
        self.assertEqual(changed.day_end, 2400)

    def test_short_task_fits_widget_bounds_and_can_be_edited(self):
        # The ordinary stand-in does not enforce numeric bounds; enforce them
        # here so this test detects the same failure as a real Streamlit widget.
        def bounded_input(fake, label, value=0, min_value=None, max_value=None, **kwargs):
            selected = fake.numbers.get(label, value)
            for number in (value, selected):
                if min_value is not None:
                    self.assertGreaterEqual(number, min_value, label)
                if max_value is not None:
                    self.assertLessEqual(number, max_value, label)
            return selected

        with patch.object(FakeStreamlit, "number_input", bounded_input):
            state = self.make_state(duration=2)
            run_app(FakeStreamlit(state))  # renders even with the editor collapsed
            changed = self.run_edit(state, bulk=True, numbers={"Minutes for a": 1})
        self.assertEqual(changed.task("a").duration, 1)


if __name__ == "__main__":
    unittest.main()
