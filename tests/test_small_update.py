"""Regression checks for the small reliability and presentation update.

Use real searches with tiny node budgets to exercise interrupted searches;
the UI tests reuse the project's offline Streamlit stand-in. No API calls.
"""

import tempfile
import unittest
from dataclasses import replace
from functools import partial
from pathlib import Path
from unittest.mock import patch

from experiments.run_experiments import run_repair
from scheduler import assistant
from scheduler.checker import check_plan
from scheduler.llm import FakeLLM
from scheduler.methods import run_hybrid, run_repair_min_change, run_solver
from scheduler.problem import Problem, Task
from scheduler.solver import SolveResult, repair, solve
from tests.helpers import translation_reply
from tests.test_app_smoke import FakeStreamlit, describe, run_app


class SearchStatusTest(unittest.TestCase):
    def setUp(self):
        self.problem, self.old = assistant.presentation_example()
        self.changed = assistant.add_event(self.problem, "Meeting", 840, 900).problem

    def test_no_candidate_means_unknown_not_infeasible(self):
        with patch("scheduler.methods.solve", partial(solve, max_nodes=1)):
            result = run_solver(self.problem)
        self.assertEqual(result.status, "error")
        self.assertEqual(result.extra["search_status"], "limit")
        self.assertIsNone(result.plan)
        self.assertIn("unknown", result.error)

    def test_limited_repair_retains_candidate_without_claiming_minimum(self):
        with patch("scheduler.methods.repair", partial(repair, max_nodes=4)):
            result = run_repair_min_change(self.changed, self.old)
        self.assertTrue(result.valid)
        self.assertTrue(check_plan(self.changed, result.plan).valid)
        self.assertEqual(result.extra["search_status"], "limit")
        self.assertEqual(result.extra["moved"], 2)  # the true optimum is 1
        self.assertFalse(result.extra["optimality_proven"])

    def test_completed_repair_proves_minimum(self):
        result = run_repair_min_change(self.changed, self.old)
        self.assertTrue(result.extra["optimality_proven"])
        self.assertEqual(result.extra["moved"], 1)

    def test_proven_infeasibility_still_reported(self):
        problem = Problem(780, 810, (Task("a", 60),))
        result = run_repair_min_change(problem, self.old)
        self.assertEqual(result.status, "infeasible")
        self.assertEqual(result.extra["search_status"], "infeasible")
        self.assertFalse(result.extra["optimality_proven"])

    def test_checker_can_reject_a_solver_candidate(self):
        bad_result = SolveResult("solved", self.old, 0, 5)
        with patch("scheduler.methods.repair", return_value=bad_result):
            result = run_repair_min_change(self.changed, self.old)
        self.assertFalse(result.valid)
        self.assertFalse(result.extra["optimality_proven"])
        self.assertIn("blocked_conflict", result.violations)

    def test_assistant_limit_does_not_claim_impossibility(self):
        with patch("scheduler.assistant.solve", partial(solve, max_nodes=1)):
            result = assistant.plan_from_description(
                "my day", FakeLLM([translation_reply(self.problem)]))
        self.assertEqual(result.status, "search_limit")
        self.assertIsNone(result.plan)

    def test_hybrid_limit_is_not_a_translation_failure(self):
        with patch("scheduler.methods.solve", partial(solve, max_nodes=1)):
            result = run_hybrid(self.problem, FakeLLM([translation_reply(self.problem)]))
        self.assertEqual(result.status, "error")
        self.assertEqual(result.extra["search_status"], "limit")
        self.assertTrue(result.extra["translation_correct"])
        self.assertEqual(result.violations, {})

    def test_experiment_stops_without_recording_an_unproven_reference(self):
        # Both limit outcomes (with and without a candidate) must stop safely.
        for limit in (1, 4):
            with self.subTest(limit=limit), tempfile.TemporaryDirectory() as folder:
                with patch("scheduler.methods.repair", partial(repair, max_nodes=limit)):
                    reference = run_repair_min_change(self.changed, self.old)
                path = Path(folder) / "repair.csv"
                with patch("experiments.run_experiments.run_repair_min_change",
                           return_value=reference):
                    summary = run_repair(None, ["easy"], [0],
                                         ("repair_min_change",), path, log=lambda _: None)
                self.assertEqual(summary["ran"], 0)
                self.assertIn("Could not prove", summary["stopped"])
                self.assertFalse(path.exists())


class PresentationAndLimitUITest(unittest.TestCase):
    def setUp(self):
        self.state = {}
        # Fail immediately if the offline demo ever tries to create an LLM.
        with patch("scheduler.llm.make_llm_from_env", side_effect=AssertionError("API used")):
            run_app(FakeStreamlit(self.state, mode="Use presentation demo",
                                 clicks=["Load presentation demo"]))

    def click_repair(self):
        return run_app(FakeStreamlit(self.state, mode="Use presentation demo",
                                    clicks=["Repair my schedule"], texts={"What is it?": "Meeting"}))

    def test_demo_repair_keep_and_undo(self):
        original = (self.state["problem"], self.state["plan"])
        self.assertTrue(check_plan(*original).valid)
        fake = self.click_repair()
        outcome = self.state["repair"]
        self.assertFalse(check_plan(outcome["change"].problem, original[1]).valid)
        self.assertEqual(outcome["best"].extra["moved"], 1)
        self.assertEqual(outcome["scratch"].extra["moved"], 2)
        self.assertTrue(outcome["best"].extra["optimality_proven"])
        self.assertTrue(any("proven" in x for x in fake.kinds("success")))
        run_app(FakeStreamlit(self.state, clicks=["Keep this schedule"]))
        self.assertTrue(check_plan(self.state["problem"], self.state["plan"]).valid)
        run_app(FakeStreamlit(self.state, clicks=["↩ Undo last change"]))
        self.assertEqual((self.state["problem"], self.state["plan"]), original)

    def test_limit_without_candidate_does_not_crash_or_offer_keep(self):
        old = self.state["plan"]
        with patch("scheduler.methods.repair", partial(repair, max_nodes=1)):
            fake = self.click_repair()
        self.assertTrue(any("unknown" in x for x in fake.kinds("warning")))
        self.assertNotIn("Keep this schedule", fake.buttons())
        self.assertEqual(self.state["plan"], old)
        self.assertEqual(self.state["repair"]["fixes"], [])

    def test_limited_candidate_is_available_but_not_labelled_minimal(self):
        with patch("scheduler.methods.repair", partial(repair, max_nodes=4)):
            fake = self.click_repair()
        labels = dict(fake.kinds("metric"))
        self.assertEqual(labels["Tasks moved (best found)"], 2)
        self.assertNotIn("Tasks moved (minimal repair)", labels)
        self.assertTrue(any("not proven" in x for x in fake.kinds("warning")))
        self.assertIn("Keep this schedule", fake.buttons())
        run_app(FakeStreamlit(self.state, clicks=["Keep this schedule"]))
        self.assertTrue(check_plan(self.state["problem"], self.state["plan"]).valid)
        self.assertIn("not proven", self.state["note"])

    def test_scratch_comparison_limit_does_not_hide_valid_repair(self):
        with patch("scheduler.methods.solve", partial(solve, max_nodes=1)):
            fake = self.click_repair()
        metrics = dict(fake.kinds("metric"))
        self.assertEqual(metrics["Tasks moved (minimal repair)"], 1)
        self.assertEqual(metrics["Tasks moved if everything is re-planned"], "Not available")
        self.assertIn("Keep this schedule", fake.buttons())

    def test_invalid_candidate_cannot_be_kept(self):
        self.click_repair()
        outcome = self.state["repair"]
        outcome["best"] = replace(outcome["best"], status="invalid")
        old = self.state["plan"]
        fake = run_app(FakeStreamlit(self.state, clicks=["Keep this schedule"]))
        self.assertNotIn("Keep this schedule", fake.buttons())
        self.assertEqual(self.state["plan"], old)

    def test_description_limit_message_survives_a_rerun(self):
        state = {}
        with patch("scheduler.assistant.solve", partial(solve, max_nodes=1)):
            describe(state, [translation_reply(self.state["problem"])])
        self.assertIsNone(state["plan"])
        shown = run_app(FakeStreamlit(state, mode="Describe my day"))
        warnings = shown.kinds("warning")
        self.assertTrue(any("does not prove" in x for x in warnings))
        self.assertFalse(any("No schedule can satisfy" in x for x in warnings))

    def test_generated_limit_does_not_toast_success(self):
        with patch("scheduler.methods.solve", partial(solve, max_nodes=1)):
            fake = run_app(FakeStreamlit({}, clicks=["Generate example"]))
        self.assertEqual(fake.kinds("toast"), [])
        self.assertTrue(any("unknown" in x for x in fake.kinds("warning")))


if __name__ == "__main__":
    unittest.main()
