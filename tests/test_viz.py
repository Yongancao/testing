import io
import unittest

from scheduler.generator import generate_preset, make_change
from scheduler.problem import Block, Problem, Task
from scheduler.solver import repair, solve
from scheduler.viz import timeline_figure


def bars(figure):
    """Number of bar groups drawn on the figure's only axes."""
    return len(figure.axes[0].collections)


class TimelineTest(unittest.TestCase):
    def test_one_bar_per_event_and_task(self):
        problem, _ = generate_preset("medium", 2)
        plan = solve(problem).plan
        figure = timeline_figure(problem, plan)
        self.assertEqual(bars(figure), len(problem.blocks) + len(plan))

    def test_row_labels(self):
        problem, _ = generate_preset("easy", 1)
        plan = solve(problem).plan
        labels = [t.get_text() for t in timeline_figure(problem, plan).axes[0].get_yticklabels()]
        for entry in plan:
            self.assertIn(entry["task_id"], labels)
        for block in problem.blocks:
            self.assertIn(block.label, labels)

    def test_repair_view_highlights_moved_tasks(self):
        problem, _ = generate_preset("medium", 4)
        old_plan = solve(problem).plan
        change = make_change(problem, old_plan, 1)
        new_plan = repair(change.problem, old_plan).plan
        moved = sum(1 for e in new_plan
                    if e["task_id"] in {o["task_id"]: o for o in old_plan}
                    and {o["task_id"]: o for o in old_plan}[e["task_id"]]["start"] != e["start"])

        plain = timeline_figure(change.problem, new_plan)
        marked = timeline_figure(change.problem, new_plan, old_plan=old_plan)
        # each moved task adds a hatched outline of its previous position
        self.assertEqual(bars(marked), bars(plain) + moved)

    def test_renders_to_png(self):
        problem, _ = generate_preset("hard", 0)
        buffer = io.BytesIO()
        timeline_figure(problem, solve(problem).plan, title="Test").savefig(buffer, format="png")
        self.assertEqual(buffer.getvalue()[:8], b"\x89PNG\r\n\x1a\n")

    def test_invalid_plans_outside_the_day_still_draw(self):
        problem = Problem(480, 600, (Task("a", 60),), (Block(500, 530, "x"),))
        plan = [{"task_id": "a", "start": 400, "end": 460}]
        timeline_figure(problem, plan).savefig(io.BytesIO(), format="png")

    def test_empty_day(self):
        figure = timeline_figure(Problem(480, 600, ()), [])
        figure.savefig(io.BytesIO(), format="png")
        self.assertEqual(bars(figure), 0)


class OvernightTimelineTest(unittest.TestCase):
    def test_draws_a_day_that_runs_past_midnight(self):
        problem = Problem(720, 1560, (Task("a", 120), Task("b", 120)))
        plan = [{"task_id": "a", "start": 1380, "end": 1500},
                {"task_id": "b", "start": 1500, "end": 1560}]
        figure = timeline_figure(problem, plan)
        figure.savefig(io.BytesIO(), format="png")
        labels = [t.get_text() for t in figure.axes[0].get_xticklabels()]
        self.assertIn("01:00+1", labels)
        self.assertIn("24:00", labels)


if __name__ == "__main__":
    unittest.main()
