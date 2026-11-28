import tempfile
import unittest

from scheduler.baselines import greedy_edf
from scheduler.checker import check_plan
from scheduler.generator import generate_preset
from scheduler.llm import CachedLLM, DiskCache, FakeLLM
from scheduler.generator import make_change
from scheduler.methods import (
    ALL_METHODS,
    PLANNING_METHODS,
    REPAIR_METHODS,
    TRANSLATION_INFEASIBLE,
    TRANSLATION_UNREADABLE,
    UNREADABLE,
    failure_kind,
    run_greedy,
    run_hybrid,
    run_llm_feedback,
    run_llm_only,
    run_method,
    run_repair_llm,
    run_repair_llm_feedback,
    run_repair_method,
    run_repair_min_change,
    run_resolve_scratch,
    run_solver,
)
from scheduler.parsing import format_plan_json
from scheduler.problem import Block, Problem, Task, moved_tasks
from scheduler.solver import solve
from tests.helpers import translation_reply


def small_problem() -> Problem:
    return Problem(480, 720, (Task("a", 60), Task("b", 60)))


GOOD_REPLY = format_plan_json([
    {"task_id": "a", "start": 480, "end": 540},
    {"task_id": "b", "start": 540, "end": 600},
])
OVERLAP_REPLY = format_plan_json([
    {"task_id": "a", "start": 480, "end": 540},
    {"task_id": "b", "start": 500, "end": 560},
])
MISSING_REPLY = format_plan_json([{"task_id": "a", "start": 480, "end": 540}])


class GreedyTest(unittest.TestCase):
    def test_greedy_can_fail_where_the_solver_succeeds(self):
        # Greedy picks b first (earlier deadline) but b cannot start before
        # 09:00, which leaves a no time to finish before its deadline.
        problem = Problem(480, 720, (
            Task("a", 60, deadline=600),
            Task("b", 30, earliest_start=540, deadline=580),
        ))
        verdict = check_plan(problem, greedy_edf(problem))
        self.assertFalse(verdict.valid)
        self.assertEqual(verdict.types(), ["missed_deadline"])
        self.assertTrue(solve(problem).solved)

    def test_greedy_solves_easy_problems(self):
        self.assertTrue(check_plan(small_problem(), greedy_edf(small_problem())).valid)

    def test_unplaceable_task_is_left_out(self):
        problem = Problem(480, 560, (Task("a", 60), Task("b", 60)))
        plan = greedy_edf(problem)
        self.assertEqual(len(plan), 1)
        self.assertEqual(check_plan(problem, plan).types(), ["missing_task"])

    def test_dependents_of_an_unplaceable_task_are_left_out(self):
        problem = Problem(480, 560, (
            Task("a", 90),
            Task("b", 30, depends_on=("a",)),
        ))
        self.assertEqual(greedy_edf(problem), [])

    def test_respects_dependencies(self):
        problem = Problem(480, 720, (
            Task("a", 30, deadline=500, depends_on=("b",)),   # deadline is moot
            Task("b", 30),
        ))
        order = [e["task_id"] for e in greedy_edf(problem)]
        self.assertEqual(order, ["b", "a"])


class NonLLMMethodsTest(unittest.TestCase):
    def test_solver_run(self):
        run = run_solver(small_problem())
        self.assertEqual(run.status, "valid")
        self.assertTrue(run.valid)
        self.assertEqual(run.violations, {})
        self.assertEqual((run.rounds, run.llm_calls, run.api_requests), (1, 0, 0))
        self.assertGreaterEqual(run.seconds, 0)
        self.assertTrue(check_plan(small_problem(), run.plan).valid)

    def test_solver_reports_infeasible(self):
        run = run_solver(Problem(480, 540, (Task("a", 90),)))
        self.assertEqual(run.status, "infeasible")
        self.assertIsNone(run.plan)
        self.assertFalse(run.valid)

    def test_greedy_run_records_violations(self):
        problem = Problem(480, 720, (
            Task("a", 60, deadline=600),
            Task("b", 30, earliest_start=540, deadline=580),
        ))
        run = run_greedy(problem)
        self.assertEqual(run.status, "invalid")
        self.assertEqual(run.violations, {"missed_deadline": 1})
        self.assertIsNotNone(run.plan)

    def test_solver_beats_greedy_on_hard_problems(self):
        solver_wins = 0
        for seed in range(30):
            problem, _ = generate_preset("hard", seed)
            self.assertTrue(run_solver(problem).valid)
            if not run_greedy(problem).valid:
                solver_wins += 1
        self.assertGreater(solver_wins, 5)


class LLMOnlyTest(unittest.TestCase):
    def test_valid_reply(self):
        llm = FakeLLM([GOOD_REPLY])
        run = run_llm_only(small_problem(), llm)
        self.assertEqual(run.status, "valid")
        self.assertEqual(run.violations, {})
        self.assertEqual((run.rounds, run.llm_calls, run.api_requests), (1, 1, 1))
        self.assertEqual(len(run.history), 1)
        self.assertEqual(run.history[0]["status"], "valid")

    def test_invalid_reply_records_violation_types(self):
        run = run_llm_only(small_problem(), FakeLLM([OVERLAP_REPLY]))
        self.assertEqual(run.status, "invalid")
        self.assertEqual(run.violations, {"overlap": 1})
        self.assertIsNotNone(run.plan)

    def test_unreadable_reply(self):
        run = run_llm_only(small_problem(), FakeLLM(["I cannot do that."]))
        self.assertEqual(run.status, "invalid")
        self.assertEqual(run.violations, {UNREADABLE: 1})
        self.assertIsNone(run.plan)

    def test_api_error_is_not_counted_as_a_wrong_answer(self):
        run = run_llm_only(small_problem(), FakeLLM([]))   # FakeLLM errors out
        self.assertEqual(run.status, "error")
        self.assertIn("no more scripted", run.error)
        self.assertEqual(run.history[0]["status"], "error")

    def test_never_retries(self):
        llm = FakeLLM([OVERLAP_REPLY, GOOD_REPLY])
        run_llm_only(small_problem(), llm)
        self.assertEqual(len(llm.prompts), 1)


class LLMFeedbackTest(unittest.TestCase):
    def test_valid_first_time_makes_one_call(self):
        llm = FakeLLM([GOOD_REPLY])
        run = run_llm_feedback(small_problem(), llm)
        self.assertEqual(run.status, "valid")
        self.assertEqual((run.rounds, run.llm_calls), (1, 1))

    def test_fixes_the_plan_after_feedback(self):
        llm = FakeLLM([OVERLAP_REPLY, GOOD_REPLY])
        run = run_llm_feedback(small_problem(), llm)
        self.assertEqual(run.status, "valid")
        self.assertEqual((run.rounds, run.llm_calls), (2, 2))
        self.assertEqual([h["status"] for h in run.history], ["invalid", "valid"])
        self.assertEqual(run.history[0]["violations"], {"overlap": 1})
        self.assertEqual(run.violations, {})
        self.assertTrue(check_plan(small_problem(), run.plan).valid)

    def test_second_prompt_contains_the_checkers_complaint(self):
        llm = FakeLLM([OVERLAP_REPLY, GOOD_REPLY])
        run_llm_feedback(small_problem(), llm)
        self.assertEqual(len(llm.prompts), 2)
        self.assertNotIn("A checker found", llm.prompts[0])
        self.assertIn("A checker found these problems", llm.prompts[1])
        self.assertIn("overlap from", llm.prompts[1])

    def test_unreadable_reply_gets_parse_feedback(self):
        llm = FakeLLM(["no json here", GOOD_REPLY])
        run = run_llm_feedback(small_problem(), llm)
        self.assertEqual(run.status, "valid")
        self.assertIn("could not be read", llm.prompts[1])
        self.assertIn("no json here", llm.prompts[1])

    def test_gives_up_after_the_retry_limit(self):
        llm = FakeLLM([OVERLAP_REPLY, MISSING_REPLY, OVERLAP_REPLY, MISSING_REPLY])
        run = run_llm_feedback(small_problem(), llm, max_feedback_rounds=2)
        self.assertEqual(run.status, "invalid")
        self.assertEqual((run.rounds, run.llm_calls), (3, 3))
        self.assertEqual(run.violations, {"overlap": 1})
        self.assertEqual(len(run.history), 3)
        self.assertFalse(run.stuck)

    def test_zero_feedback_rounds_equals_llm_only(self):
        llm = FakeLLM([OVERLAP_REPLY, GOOD_REPLY])
        run = run_llm_feedback(small_problem(), llm, max_feedback_rounds=0)
        self.assertEqual((run.status, run.llm_calls), ("invalid", 1))

    def test_api_error_midway_is_reported_as_error(self):
        llm = FakeLLM([OVERLAP_REPLY])         # second call errors out
        run = run_llm_feedback(small_problem(), llm)
        self.assertEqual(run.status, "error")
        self.assertEqual(run.llm_calls, 2)
        self.assertEqual([h["status"] for h in run.history], ["invalid", "error"])
        self.assertIsNotNone(run.plan)         # the last readable attempt is kept

    def test_each_round_uses_only_the_latest_attempt(self):
        llm = FakeLLM([OVERLAP_REPLY, MISSING_REPLY, GOOD_REPLY])
        run_llm_feedback(small_problem(), llm)
        self.assertIn("is missing from the plan", llm.prompts[2])
        self.assertNotIn("overlap from", llm.prompts[2])


class SharedCacheTest(unittest.TestCase):
    def test_both_llm_methods_share_the_first_request(self):
        with tempfile.TemporaryDirectory() as folder:
            inner = FakeLLM([GOOD_REPLY])
            llm = CachedLLM(inner, DiskCache(folder))

            first = run_llm_only(small_problem(), llm)
            second = run_llm_feedback(small_problem(), llm)

            self.assertEqual(first.status, "valid")
            self.assertEqual(second.status, "valid")
            self.assertEqual(len(inner.prompts), 1)          # one real request
            self.assertEqual(first.api_requests, 1)
            self.assertEqual(second.api_requests, 0)         # served from cache
            self.assertEqual(second.llm_calls, 1)

    def test_feedback_method_reuses_llm_only_failure_then_retries(self):
        with tempfile.TemporaryDirectory() as folder:
            inner = FakeLLM([OVERLAP_REPLY, GOOD_REPLY])
            llm = CachedLLM(inner, DiskCache(folder))

            only = run_llm_only(small_problem(), llm)
            feedback = run_llm_feedback(small_problem(), llm)

            self.assertEqual(only.status, "invalid")
            self.assertEqual(feedback.status, "valid")
            self.assertEqual(feedback.rounds, 2)
            self.assertEqual(len(inner.prompts), 2)   # 1 shared + 1 retry


class RunMethodTest(unittest.TestCase):
    def test_dispatch_by_name(self):
        llm = FakeLLM(lambda prompt: GOOD_REPLY)
        for name in ALL_METHODS:
            with self.subTest(name=name):
                run = run_method(name, small_problem(), llm)
                self.assertEqual(run.method, name)
                self.assertTrue(run.valid)

    def test_options_reach_the_feedback_method(self):
        llm = FakeLLM(lambda prompt: OVERLAP_REPLY)
        run = run_method("llm_feedback", small_problem(), llm, max_feedback_rounds=1)
        self.assertEqual(run.llm_calls, 2)

    def test_unknown_method(self):
        with self.assertRaises(ValueError):
            run_method("magic", small_problem())

    def test_llm_methods_require_a_client(self):
        for name in ("llm_only", "llm_feedback"):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    run_method(name, small_problem())


class StuckDetectionTest(unittest.TestCase):
    def test_repeated_reply_stops_the_loop(self):
        llm = FakeLLM(lambda prompt: OVERLAP_REPLY)
        run = run_llm_feedback(small_problem(), llm, max_feedback_rounds=5)
        self.assertTrue(run.stuck)
        self.assertEqual((run.rounds, run.llm_calls), (2, 2))
        self.assertEqual(run.status, "invalid")
        self.assertFalse(run.history[0]["repeated"])
        self.assertTrue(run.history[1]["repeated"])

    def test_changing_replies_are_not_stuck(self):
        llm = FakeLLM([OVERLAP_REPLY, MISSING_REPLY, GOOD_REPLY])
        run = run_llm_feedback(small_problem(), llm)
        self.assertFalse(run.stuck)
        self.assertEqual(run.status, "valid")

    def test_llm_only_is_never_stuck(self):
        self.assertFalse(run_llm_only(small_problem(), FakeLLM([OVERLAP_REPLY])).stuck)


class FailureKindTest(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(failure_kind({}), "none")
        self.assertEqual(failure_kind({UNREADABLE: 1}), "format")
        self.assertEqual(failure_kind({"unknown_task": 2}), "format")
        self.assertEqual(failure_kind({TRANSLATION_UNREADABLE: 1}), "format")
        self.assertEqual(failure_kind({"overlap": 1}), "planning")
        self.assertEqual(failure_kind({"unknown_task": 1, "overlap": 1}), "planning")
        self.assertEqual(failure_kind({TRANSLATION_INFEASIBLE: 1}), "planning")


class HybridTest(unittest.TestCase):
    def setUp(self):
        self.problem, _ = generate_preset("hard", 3)

    def perfect(self):
        return FakeLLM(lambda prompt: translation_reply(self.problem))

    def test_perfect_translation_gives_a_valid_schedule(self):
        llm = self.perfect()
        run = run_hybrid(self.problem, llm)
        self.assertEqual(run.status, "valid")
        self.assertEqual(run.violations, {})
        self.assertTrue(run.extra["translation_correct"])
        self.assertEqual(run.extra["translation_diffs"], [])
        self.assertEqual((run.rounds, run.llm_calls, run.api_requests), (1, 1, 1))
        self.assertTrue(check_plan(self.problem, run.plan).valid)

    def test_prompt_contains_the_plain_english_description(self):
        llm = self.perfect()
        run_hybrid(self.problem, llm)
        self.assertIn("Things I need to get done", llm.prompts[0])

    def test_custom_description_is_used(self):
        llm = self.perfect()
        run_hybrid(self.problem, llm, description="custom words here")
        self.assertIn("custom words here", llm.prompts[0])

    def test_unreadable_translation(self):
        run = run_hybrid(self.problem, FakeLLM(["Sorry, no."]))
        self.assertEqual(run.status, "invalid")
        self.assertEqual(run.violations, {TRANSLATION_UNREADABLE: 1})
        self.assertIsNone(run.plan)
        self.assertFalse(run.extra["translation_correct"])

    def test_api_error(self):
        run = run_hybrid(self.problem, FakeLLM([]))
        self.assertEqual(run.status, "error")

    def test_translated_problem_that_cannot_be_solved(self):
        import json
        data = json.loads(translation_reply(self.problem))
        for task in data["tasks"]:
            task["duration_minutes"] = 400
        run = run_hybrid(self.problem, FakeLLM([json.dumps(data)]))
        self.assertEqual(run.status, "invalid")
        self.assertEqual(run.violations, {TRANSLATION_INFEASIBLE: 1})
        self.assertFalse(run.extra["translation_correct"])

    def test_a_translation_mistake_shows_up_as_an_invalid_schedule(self):
        # The real day has a 08:00-09:00 fixed event; the model forgets it, so
        # the solver happily schedules the task inside it.
        true_problem = Problem(480, 600, (Task("a", 60),),
                               (Block(480, 540, "standup"),))
        wrong = Problem(480, 600, (Task("a", 60),))
        run = run_hybrid(true_problem, FakeLLM([translation_reply(wrong)]))
        self.assertEqual(run.status, "invalid")
        self.assertEqual(run.violations, {"blocked_conflict": 1})
        self.assertFalse(run.extra["translation_correct"])
        self.assertIn("fixed events differ", run.extra["translation_diffs"][0])

    def test_harmless_translation_difference_is_still_valid(self):
        # Fixed-event labels are not part of the problem's meaning.
        import json
        data = json.loads(translation_reply(self.problem))
        for block in data["blocks"]:
            block["label"] = "renamed"
        run = run_hybrid(self.problem, FakeLLM([json.dumps(data)]))
        self.assertEqual(run.status, "valid")
        self.assertTrue(run.extra["translation_correct"])

    def test_dispatch(self):
        run = run_method("hybrid", self.problem, self.perfect())
        self.assertEqual(run.method, "hybrid")
        self.assertIn("hybrid", PLANNING_METHODS)
        with self.assertRaises(ValueError):
            run_method("hybrid", self.problem)


class RepairMethodsTest(unittest.TestCase):
    def setUp(self):
        self.problem, _ = generate_preset("medium", 4)
        self.old_plan = solve(self.problem).plan
        self.change = make_change(self.problem, self.old_plan, 1)
        self.after = self.change.problem
        self.best = run_repair_min_change(self.after, self.old_plan)

    def test_min_change_repair(self):
        run = self.best
        self.assertEqual(run.method, "repair_min_change")
        self.assertEqual(run.status, "valid")
        self.assertTrue(check_plan(self.after, run.plan).valid)
        self.assertEqual(run.extra["moved"], len(moved_tasks(self.old_plan, run.plan)))
        self.assertGreaterEqual(run.extra["shift"], 0)
        self.assertEqual(run.llm_calls, 0)

    def test_resolve_from_scratch_moves_at_least_as_much(self):
        scratch = run_resolve_scratch(self.after, self.old_plan)
        self.assertEqual(scratch.status, "valid")
        self.assertGreaterEqual(scratch.extra["moved"], self.best.extra["moved"])

    def test_repair_llm_prompt_mentions_the_change_and_the_old_plan(self):
        llm = FakeLLM([format_plan_json(self.best.plan)])
        run = run_repair_llm(self.after, self.old_plan, self.change.description, llm)
        self.assertEqual(run.status, "valid")
        self.assertEqual(run.method, "repair_llm")
        self.assertEqual(run.extra["moved"], self.best.extra["moved"])
        self.assertIn(self.change.description, llm.prompts[0])
        self.assertIn("earlier schedule", llm.prompts[0])
        self.assertEqual(llm.prompts[0].count('"task_id"') - 1, len(self.old_plan))

    def test_repair_llm_with_the_unchanged_plan_is_invalid(self):
        llm = FakeLLM([format_plan_json(self.old_plan)])
        run = run_repair_llm(self.after, self.old_plan, self.change.description, llm)
        self.assertEqual(run.status, "invalid")
        self.assertTrue(run.violations)

    def test_repair_llm_feedback_retries_with_complaints(self):
        llm = FakeLLM([format_plan_json(self.old_plan), format_plan_json(self.best.plan)])
        run = run_repair_llm_feedback(
            self.after, self.old_plan, self.change.description, llm
        )
        self.assertEqual(run.status, "valid")
        self.assertEqual(run.rounds, 2)
        self.assertIn("A checker found these problems", llm.prompts[1])
        self.assertIn(self.change.description, llm.prompts[1])

    def test_unreadable_reply_has_no_repair_metrics(self):
        run = run_repair_llm(self.after, self.old_plan, "x", FakeLLM(["nope"]))
        self.assertNotIn("moved", run.extra)

    def test_dispatch(self):
        llm = FakeLLM(lambda prompt: format_plan_json(self.best.plan))
        for name in REPAIR_METHODS:
            with self.subTest(name=name):
                run = run_repair_method(
                    name, self.after, self.old_plan, self.change.description, llm
                )
                self.assertEqual(run.method, name)
                self.assertTrue(run.valid)
                self.assertIn("moved", run.extra)

    def test_dispatch_errors(self):
        with self.assertRaises(ValueError):
            run_repair_method("magic", self.after, self.old_plan)
        with self.assertRaises(ValueError):
            run_repair_method("repair_llm", self.after, self.old_plan)

    def test_feedback_and_single_shot_share_their_first_request(self):
        with tempfile.TemporaryDirectory() as folder:
            inner = FakeLLM([format_plan_json(self.best.plan)])
            llm = CachedLLM(inner, DiskCache(folder))
            run_repair_llm(self.after, self.old_plan, self.change.description, llm)
            run_repair_llm_feedback(self.after, self.old_plan, self.change.description, llm)
            self.assertEqual(len(inner.prompts), 1)

    def test_old_plan_infeasible_change_is_reported(self):
        impossible = Problem(480, 540, (Task("a", 120),))
        run = run_repair_min_change(impossible, [{"task_id": "a", "start": 480, "end": 600}])
        self.assertEqual(run.status, "infeasible")


if __name__ == "__main__":
    unittest.main()
