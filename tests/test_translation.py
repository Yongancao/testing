import json
import unittest
from dataclasses import replace

from scheduler.generator import generate_preset
from scheduler.problem import Block, Problem, Task
from scheduler.translation import (
    build_translation_prompt,
    diff_problems,
    missing_durations,
    parse_problem_reply,
)
from tests.helpers import translation_reply

PROBLEM = Problem(
    480, 1080,
    (
        Task("write_report", 90, deadline=720),
        Task("gym", 60, earliest_start=840, depends_on=("write_report",)),
    ),
    (Block(780, 840, "team_meeting"),),
)


class PromptTest(unittest.TestCase):
    def test_contains_description_rules_and_format(self):
        prompt = build_translation_prompt("I am free all day.")
        for expected in ("I am free all day.", "lowercase", "24-hour HH:MM",
                         "JSON object", "duration_minutes", '"blocks"'):
            self.assertIn(expected, prompt)


class ParseProblemReplyTest(unittest.TestCase):
    def test_perfect_translation_round_trips(self):
        problem, errors = parse_problem_reply(translation_reply(PROBLEM))
        self.assertEqual(errors, ())
        self.assertEqual(diff_problems(PROBLEM, problem), [])

    def test_round_trips_for_generated_problems(self):
        for preset in ("easy", "medium", "hard"):
            for seed in range(20):
                original, _ = generate_preset(preset, seed)
                parsed, errors = parse_problem_reply(translation_reply(original))
                self.assertEqual(errors, (), (preset, seed))
                self.assertEqual(diff_problems(original, parsed), [], (preset, seed))

    def test_fenced_and_chatty_reply(self):
        reply = "Here you go!\n```json\n" + translation_reply(PROBLEM) + "\n```"
        problem, errors = parse_problem_reply(reply)
        self.assertEqual(errors, ())
        self.assertIsNotNone(problem)

    def test_unreadable_reply(self):
        for reply in ("I cannot", "", None, "[1, 2]"):
            with self.subTest(reply=reply):
                problem, errors = parse_problem_reply(reply)
                self.assertIsNone(problem)
                self.assertTrue(errors)

    def test_bad_times_are_reported(self):
        data = json.loads(translation_reply(PROBLEM))
        data["day_start"] = "8am"
        data["tasks"][0]["deadline"] = "noon"
        data["blocks"][0]["end"] = "49:00"
        problem, errors = parse_problem_reply(json.dumps(data))
        self.assertIsNone(problem)
        text = "\n".join(errors)
        for where in ("day_start", "task 1 deadline", "block 1 end"):
            self.assertIn(where, text)

    def test_structural_problems(self):
        data = json.loads(translation_reply(PROBLEM))
        data["tasks"][0]["depends_on"] = "gym"
        data["blocks"] = "none"
        problem, errors = parse_problem_reply(json.dumps(data))
        self.assertIsNone(problem)
        self.assertEqual(len(errors), 2)

    def test_invalid_problem_is_reported(self):
        data = json.loads(translation_reply(PROBLEM))
        data["tasks"][1]["depends_on"] = ["ghost"]        # unknown prerequisite
        problem, errors = parse_problem_reply(json.dumps(data))
        self.assertIsNone(problem)
        self.assertIn("ghost", errors[0])

    def test_duration_as_text_is_rejected(self):
        data = json.loads(translation_reply(PROBLEM))
        data["tasks"][0]["duration_minutes"] = "90 minutes"
        problem, errors = parse_problem_reply(json.dumps(data))
        self.assertIsNone(problem)

    def test_missing_optional_keys_are_fine(self):
        reply = ('{"day_start": "08:00", "day_end": "10:00",'
                 ' "tasks": [{"id": "a", "duration_minutes": 30}]}')
        problem, errors = parse_problem_reply(reply)
        self.assertEqual(errors, ())
        self.assertEqual(problem.blocks, ())


class DiffProblemsTest(unittest.TestCase):
    def test_identical(self):
        self.assertEqual(diff_problems(PROBLEM, PROBLEM), [])

    def test_labels_and_task_order_are_ignored(self):
        other = replace(
            PROBLEM,
            tasks=tuple(reversed(PROBLEM.tasks)),
            blocks=(Block(780, 840, "something else"),),
        )
        self.assertEqual(diff_problems(PROBLEM, other), [])

    def test_each_kind_of_difference_is_reported(self):
        cases = {
            "window": replace(PROBLEM, day_end=1020),
            "missing": replace(PROBLEM, tasks=PROBLEM.tasks[:1]),
            "extra": replace(PROBLEM, tasks=PROBLEM.tasks + (Task("nap", 15),)),
            "duration": replace(PROBLEM, tasks=(replace(PROBLEM.tasks[0], duration=60), PROBLEM.tasks[1])),
            "deadline": replace(PROBLEM, tasks=(replace(PROBLEM.tasks[0], deadline=None), PROBLEM.tasks[1])),
            "earliest": replace(PROBLEM, tasks=(PROBLEM.tasks[0], replace(PROBLEM.tasks[1], earliest_start=900))),
            "prereq": replace(PROBLEM, tasks=(PROBLEM.tasks[0], replace(PROBLEM.tasks[1], depends_on=()))),
            "block": replace(PROBLEM, blocks=(Block(780, 900, "team_meeting"),)),
        }
        for name, changed in cases.items():
            with self.subTest(name):
                self.assertEqual(len(diff_problems(PROBLEM, changed)), 1)


class OvernightAndMissingDurationTest(unittest.TestCase):
    def test_prompt_explains_midnight_and_unknown_lengths(self):
        prompt = build_translation_prompt("x")
        for expected in ("26:00", "24:00", "null", "Do not guess"):
            self.assertIn(expected, prompt)

    def test_overnight_day_is_read(self):
        reply = json.dumps({
            "day_start": "12:00", "day_end": "26:00", "blocks": [],
            "tasks": [{"id": "study", "duration_minutes": 240}],
        })
        problem, errors = parse_problem_reply(reply)
        self.assertEqual(errors, ())
        self.assertEqual((problem.day_start, problem.day_end), (720, 1560))

    def test_an_overnight_day_written_as_02_00_is_still_rejected_clearly(self):
        reply = json.dumps({
            "day_start": "12:00", "day_end": "02:00", "blocks": [],
            "tasks": [{"id": "study", "duration_minutes": 240}],
        })
        problem, errors = parse_problem_reply(reply)
        self.assertIsNone(problem)
        self.assertIn("end after it starts", errors[0])
        self.assertNotIn("..", errors[0])

    def test_missing_durations_are_listed(self):
        reply = json.dumps({
            "day_start": "12:00", "day_end": "26:00", "blocks": [],
            "tasks": [{"id": "ml_proj", "duration_minutes": None},
                      {"id": "dl_proj"},
                      {"id": "study", "duration_minutes": 240}],
        })
        problem, errors = parse_problem_reply(reply)
        self.assertIsNone(problem)
        self.assertEqual(missing_durations(errors), ["ml_proj", "dl_proj"])

    def test_no_missing_durations(self):
        self.assertEqual(missing_durations(("some other error.",)), [])
        self.assertEqual(missing_durations(()), [])

    def test_error_messages_are_cleanly_punctuated(self):
        data = json.loads(translation_reply(PROBLEM))
        data["tasks"][0]["duration_minutes"] = 0
        _, errors = parse_problem_reply(json.dumps(data))
        self.assertNotIn("..", errors[0])
        self.assertTrue(errors[0].endswith("."))


if __name__ == "__main__":
    unittest.main()
