import unittest

from scheduler.generator import generate_preset, generate_with_solution
from scheduler.nl import describe_problem, fmt_12h, fmt_duration, spoken_name
from scheduler.problem import Block, Problem, Task


class FormatTest(unittest.TestCase):
    def test_12_hour_times(self):
        cases = {480: "8:00 AM", 0: "midnight", 1440: "midnight",
                 720: "12:00 PM", 725: "12:05 PM", 780: "1:00 PM",
                 810: "1:30 PM", 1095: "6:15 PM", 59: "12:59 AM"}
        for minutes, expected in cases.items():
            with self.subTest(minutes=minutes):
                self.assertEqual(fmt_12h(minutes), expected)

    def test_durations(self):
        cases = {15: "15 minutes", 45: "45 minutes", 60: "1 hour",
                 90: "1 hour 30 minutes", 120: "2 hours", 135: "2 hours 15 minutes",
                 1: "1 minute"}
        for minutes, expected in cases.items():
            with self.subTest(minutes=minutes):
                self.assertEqual(fmt_duration(minutes), expected)

    def test_spoken_name(self):
        self.assertEqual(spoken_name("write_report"), "write report")


class DescribeProblemTest(unittest.TestCase):
    PROBLEM = Problem(
        480, 1080,
        (
            Task("write_report", 90, deadline=720),
            Task("send_email", 15, depends_on=("write_report",)),
            Task("gym", 60, earliest_start=840, depends_on=("write_report", "send_email")),
        ),
        (Block(780, 840, "team_meeting"),),
    )

    def test_contains_all_information_in_plain_english(self):
        text = describe_problem(self.PROBLEM)
        for expected in ("8:00 AM", "6:00 PM", "1:00 PM", "2:00 PM",
                         "write report", "1 hour 30 minutes", "12:00 PM",
                         "send email", "15 minutes", "can't start before 2:00 PM",
                         "write report and send email"):
            self.assertIn(expected, text)
        self.assertIn("team meeting", text.lower())   # may start a sentence

    def test_machine_formats_do_not_leak(self):
        text = describe_problem(self.PROBLEM)
        for hidden in ("write_report", "team_meeting", "08:00", "13:00", "780"):
            self.assertNotIn(hidden, text)

    def test_same_problem_gives_same_text(self):
        self.assertEqual(describe_problem(self.PROBLEM), describe_problem(self.PROBLEM))

    def test_wording_varies_between_problems(self):
        texts = {describe_problem(generate_preset("medium", s)[0]).splitlines()[0]
                 for s in range(30)}
        self.assertGreater(len(texts), 1)

    def test_every_generated_task_is_mentioned(self):
        for seed in range(30):
            problem, _ = generate_with_solution(seed, n_tasks=8, n_blocks=2)
            text = describe_problem(problem)
            for task in problem.tasks:
                self.assertIn(spoken_name(task.id), text)

    def test_no_fixed_events(self):
        text = describe_problem(Problem(480, 600, (Task("a", 30),)))
        self.assertIn("a takes 30 minutes", text)


class OvernightTextTest(unittest.TestCase):
    def test_after_midnight_times(self):
        self.assertEqual(fmt_12h(1560), "2:00 AM the next day")
        self.assertEqual(fmt_12h(1500), "1:00 AM the next day")
        self.assertEqual(fmt_12h(2880), "midnight the next day")

    def test_overnight_problem_description(self):
        problem = Problem(720, 1560, (Task("study", 240),))
        text = describe_problem(problem)
        self.assertIn("12:00 PM", text)
        self.assertIn("2:00 AM the next day", text)


if __name__ == "__main__":
    unittest.main()
