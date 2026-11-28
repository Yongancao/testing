import contextlib
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path

from experiments.run_experiments import (
    PLANNING_FIELDS,
    REPAIR_FIELDS,
    Budget,
    load_done,
    main,
    make_repair_case,
    run_planning,
    run_repair,
    worst_case_requests,
)
from scheduler.generator import CHANGE_KINDS, generate_preset
from scheduler.llm import FakeLLM
from scheduler.methods import PLANNING_METHODS, REPAIR_METHODS, run_repair_min_change
from scheduler.nl import describe_problem
from scheduler.parsing import format_plan_json
from scheduler.prompts import build_plan_prompt, build_repair_prompt
from scheduler.solver import solve
from scheduler.translation import build_translation_prompt
from tests.helpers import translation_reply

QUIET = lambda message: None


def read_rows(path):
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def perfect_planning_llm(presets, seeds):
    replies = {}
    for preset in presets:
        for seed in seeds:
            problem, _ = generate_preset(preset, seed)
            replies[build_plan_prompt(problem)] = format_plan_json(solve(problem).plan)
            replies[build_translation_prompt(describe_problem(problem))] = (
                translation_reply(problem)
            )
    return FakeLLM(lambda prompt: replies.get(prompt, "no idea"))


def perfect_repair_llm(presets, seeds):
    replies = {}
    for seed in seeds:
        for index, preset in enumerate(presets):
            _, old_plan, change = make_repair_case(preset, seed, index)
            best = run_repair_min_change(change.problem, old_plan)
            prompt = build_repair_prompt(change.problem, old_plan, change.description)
            replies[prompt] = format_plan_json(best.plan)
    return FakeLLM(lambda prompt: replies.get(prompt, "no idea"))


class PlanningExperimentTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / "planning.csv"

    def tearDown(self):
        self.folder.cleanup()

    def test_non_llm_methods_and_resume(self):
        args = (None, ["easy", "medium"], [0, 1], ("solver", "greedy"), self.path)
        summary = run_planning(*args, log=QUIET)
        self.assertEqual((summary["ran"], summary["skipped"]), (8, 0))

        rows = read_rows(self.path)
        self.assertEqual(len(rows), 8)
        self.assertEqual(list(rows[0].keys()), PLANNING_FIELDS)
        for row in rows:
            if row["method"] == "solver":
                self.assertEqual(row["valid"], "1")
                self.assertEqual(row["llm_calls"], "0")

        again = run_planning(*args, log=QUIET)
        self.assertEqual((again["ran"], again["skipped"]), (0, 8))
        self.assertEqual(len(read_rows(self.path)), 8)

    def test_a_perfect_llm_succeeds_everywhere(self):
        llm = perfect_planning_llm(["easy", "hard"], [0, 1])
        run_planning(llm, ["easy", "hard"], [0, 1], PLANNING_METHODS, self.path, log=QUIET)
        rows = read_rows(self.path)
        self.assertEqual(len(rows), 2 * 2 * len(PLANNING_METHODS))
        for row in rows:
            if row["method"] in ("llm_only", "llm_feedback", "hybrid"):
                self.assertEqual(row["valid"], "1", row)
            if row["method"] == "hybrid":
                self.assertEqual(row["translation_correct"], "1")
            else:
                self.assertEqual(row["translation_correct"], "")

    def test_failing_llm_is_recorded_with_reasons(self):
        run_planning(FakeLLM(lambda prompt: "nonsense"), ["easy"], [0],
                     ("llm_only", "llm_feedback", "hybrid"), self.path, log=QUIET)
        by_method = {row["method"]: row for row in read_rows(self.path)}

        only = by_method["llm_only"]
        self.assertEqual((only["status"], only["failure_kind"]), ("invalid", "format"))
        self.assertEqual(json.loads(only["violations"]), {"unreadable_reply": 1})

        feedback = by_method["llm_feedback"]
        self.assertEqual((feedback["rounds"], feedback["stuck"]), ("2", "1"))
        self.assertEqual(json.loads(feedback["round_statuses"]), ["invalid", "invalid"])

        hybrid = by_method["hybrid"]
        self.assertEqual(json.loads(hybrid["violations"]), {"translation_unreadable": 1})
        self.assertEqual(hybrid["translation_correct"], "0")

    def test_request_budget_stops_cleanly_and_resumes(self):
        llm = perfect_planning_llm(["easy"], [0, 1, 2])
        first = run_planning(llm, ["easy"], [0, 1, 2], ("llm_only",), self.path,
                             budget=Budget(max_requests=2), log=QUIET)
        self.assertEqual(first["ran"], 2)
        self.assertIn("limit of 2", first["stopped"])
        self.assertEqual(len(read_rows(self.path)), 2)

        second = run_planning(llm, ["easy"], [0, 1, 2], ("llm_only",), self.path, log=QUIET)
        self.assertEqual((second["ran"], second["skipped"]), (1, 2))
        self.assertIsNone(second["stopped"])
        self.assertEqual(sorted(r["seed"] for r in read_rows(self.path)), ["0", "1", "2"])

    def test_api_errors_stop_the_run_and_are_retried_later(self):
        broken = FakeLLM([])                         # every call is an API error
        first = run_planning(broken, ["easy"], [0, 1, 2, 3], ("llm_only",), self.path,
                             budget=Budget(max_consecutive_errors=2), log=QUIET)
        self.assertEqual(first["ran"], 2)
        self.assertIn("API errors in a row", first["stopped"])
        self.assertEqual({r["status"] for r in read_rows(self.path)}, {"error"})

        good = perfect_planning_llm(["easy"], [0, 1, 2, 3])
        second = run_planning(good, ["easy"], [0, 1, 2, 3], ("llm_only",), self.path, log=QUIET)
        self.assertEqual(second["ran"], 4)           # the two error rows were redone
        rows = read_rows(self.path)
        self.assertEqual(len(rows), 4)
        self.assertEqual({r["status"] for r in rows}, {"valid"})

    def test_llm_methods_without_a_client_are_rejected(self):
        with self.assertRaises(ValueError):
            run_planning(None, ["easy"], [0], ("llm_only",), self.path, log=QUIET)

    def test_different_columns_are_refused(self):
        self.path.write_text("a,b,c\n1,2,3\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            load_done(self.path, PLANNING_FIELDS)

    def test_results_are_balanced_when_a_run_stops_early(self):
        llm = perfect_planning_llm(["easy", "medium", "hard"], [0, 1])
        run_planning(llm, ["easy", "medium", "hard"], [0, 1], ("llm_only",), self.path,
                     budget=Budget(max_requests=3), log=QUIET)
        seeds_by_preset = {r["preset"]: r["seed"] for r in read_rows(self.path)}
        self.assertEqual(seeds_by_preset, {"easy": "0", "medium": "0", "hard": "0"})


class RepairExperimentTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / "repair.csv"

    def tearDown(self):
        self.folder.cleanup()

    def test_case_is_deterministic_and_changes_cycle_through_kinds(self):
        a = make_repair_case("medium", 3)
        b = make_repair_case("medium", 3)
        self.assertEqual(a[2], b[2])
        # Each kind is requested in turn. A kind that cannot be generated for a
        # particular problem (e.g. shrinking an already full day leaves it
        # unsolvable) is replaced by another, so look at several seeds.
        kinds = {make_repair_case("easy", seed)[2].kind for seed in range(20)}
        self.assertEqual(kinds, set(CHANGE_KINDS))

    def test_all_methods_with_a_perfect_llm(self):
        presets, seeds = ["medium", "hard"], [0, 1, 2]
        llm = perfect_repair_llm(presets, seeds)
        run_repair(llm, presets, seeds, REPAIR_METHODS, self.path, log=QUIET)

        rows = read_rows(self.path)
        self.assertEqual(len(rows), 2 * 3 * len(REPAIR_METHODS))
        self.assertEqual(list(rows[0].keys()), REPAIR_FIELDS)

        cases = {}
        for row in rows:
            cases.setdefault((row["preset"], row["seed"]), []).append(row)
        for case_rows in cases.values():
            self.assertEqual(len({r["optimal_moved"] for r in case_rows}), 1)
            self.assertEqual(len({r["change_description"] for r in case_rows}), 1)
            for row in case_rows:
                self.assertEqual(row["valid"], "1", row)
                excess = int(row["excess_moved"])
                self.assertGreaterEqual(excess, 0)
                if row["method"] in ("repair_min_change", "repair_llm",
                                     "repair_llm_feedback"):
                    self.assertEqual(excess, 0, row["method"])

    def test_resume_and_budget(self):
        presets, seeds = ["medium"], [0, 1, 2, 3]
        llm = perfect_repair_llm(presets, seeds)
        methods = ("repair_min_change", "repair_llm")

        first = run_repair(llm, presets, seeds, methods, self.path,
                           budget=Budget(max_requests=2), log=QUIET)
        self.assertIn("limit of 2", first["stopped"])
        done_after_first = len(read_rows(self.path))
        self.assertLess(done_after_first, 8)

        second = run_repair(llm, presets, seeds, methods, self.path, log=QUIET)
        self.assertIsNone(second["stopped"])
        self.assertEqual(len(read_rows(self.path)), 8)
        keys = [(r["seed"], r["method"]) for r in read_rows(self.path)]
        self.assertEqual(len(keys), len(set(keys)))

    def test_unhelpful_llm_is_recorded(self):
        run_repair(FakeLLM(lambda p: "no idea"), ["medium"], [0], ("repair_llm",),
                   self.path, log=QUIET)
        row = read_rows(self.path)[0]
        self.assertEqual(row["status"], "invalid")
        self.assertEqual(row["moved"], "")
        self.assertEqual(row["excess_moved"], "")


class PlanningTheRunTest(unittest.TestCase):
    def test_worst_case_requests(self):
        self.assertEqual(worst_case_requests("planning", PLANNING_METHODS, 3), 5)
        self.assertEqual(worst_case_requests("planning", ("llm_only",), 3), 1)
        self.assertEqual(worst_case_requests("planning", ("llm_feedback",), 3), 4)
        self.assertEqual(worst_case_requests("planning", ("solver", "greedy"), 3), 0)
        self.assertEqual(worst_case_requests("repair", REPAIR_METHODS, 3), 4)
        self.assertEqual(worst_case_requests("repair", ("repair_llm",), 3), 1)
        self.assertEqual(worst_case_requests("planning", PLANNING_METHODS, 1), 3)

    def test_estimate_prints_and_makes_no_calls(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = main(["all", "--seeds", "10", "--estimate"])
        self.assertEqual(code, 0)
        text = output.getvalue()
        self.assertIn("planning: 30 problems", text)
        self.assertIn("at most 150 API requests", text)     # 30 x 5
        self.assertIn("worst case in total: 270", text)     # + 30 x 4

    def test_methods_flag_filters_each_experiment(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            main(["all", "--seeds", "1", "--methods", "llm_only", "repair_llm",
                  "--estimate"])
        text = output.getvalue()
        self.assertIn("(llm_only)", text)
        self.assertIn("(repair_llm)", text)


if __name__ == "__main__":
    unittest.main()
