import unittest

from experiments.show_history import show
from scheduler.llm import FakeLLM
from scheduler.parsing import format_plan_json
from scheduler.problem import Block, Problem, Task


def collect(problem, replies):
    lines = []
    show(problem, FakeLLM(replies), out=lines.append)
    return "\n".join(lines)


class ShowHistoryTest(unittest.TestCase):
    PROBLEM = Problem(
        480, 720, (Task("a", 60), Task("b", 60)), (Block(600, 660, "dentist"),)
    )

    def test_flags_fixed_events_listed_as_tasks(self):
        reply = format_plan_json([
            {"task_id": "a", "start": 480, "end": 540},
            {"task_id": "b", "start": 540, "end": 600},
            {"task_id": "dentist", "start": 600, "end": 660},
        ])
        text = collect(self.PROBLEM, [reply])
        self.assertIn("entries that are not tasks: ['dentist']", text)
        self.assertIn("which are fixed events: ['dentist']", text)

    def test_flags_a_repeated_reply_and_stops_there(self):
        # The feedback loop gives up as soon as the model repeats itself,
        # so only two rounds are shown even though four replies were scripted.
        bad = format_plan_json([{"task_id": "a", "start": 480, "end": 540}])
        text = collect(self.PROBLEM, [bad, bad, bad, bad])
        self.assertEqual(text.count("identical to the previous reply"), 1)
        self.assertIn("final: invalid after 2 round(s)", text)

    def test_changing_replies_run_all_rounds(self):
        first = format_plan_json([{"task_id": "a", "start": 480, "end": 540}])
        second = format_plan_json([{"task_id": "b", "start": 480, "end": 540}])
        text = collect(self.PROBLEM, [first, second, first, second])
        self.assertNotIn("identical to the previous reply", text)
        self.assertIn("final: invalid after 4 round(s)", text)

    def test_reports_valid_result(self):
        good = format_plan_json([
            {"task_id": "a", "start": 480, "end": 540},
            {"task_id": "b", "start": 540, "end": 600},
        ])
        text = collect(self.PROBLEM, [good])
        self.assertIn("round 1: valid", text)
        self.assertIn("final: valid after 1 round(s)", text)

    def test_unreadable_reply_and_api_error(self):
        text = collect(self.PROBLEM, ["no json"])      # then FakeLLM errors out
        self.assertIn("could not be read", text)
        self.assertIn("API error", text)


if __name__ == "__main__":
    unittest.main()
