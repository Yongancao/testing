import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from experiments import analyze
from experiments.run_experiments import PLANNING_FIELDS, run_planning, run_repair
from scheduler.llm import FakeLLM
from scheduler.methods import PLANNING_METHODS, REPAIR_METHODS
from tests.test_run_experiments import (
    perfect_planning_llm,
    perfect_repair_llm,
)

QUIET = lambda message: None


def row(preset="easy", method="llm_only", valid=1, statuses=("valid",), **overrides):
    """A synthetic planning-CSV row (all values are strings, as in a CSV)."""
    base = {name: "" for name in PLANNING_FIELDS}
    base.update({
        "preset": preset, "seed": "0", "method": method,
        "status": "valid" if valid else "invalid", "valid": str(valid),
        "failure_kind": "" if valid else "planning",
        "rounds": str(len(statuses)), "llm_calls": "1", "api_requests": "1",
        "seconds": "1.0", "stuck": "0", "violations": "{}" if valid else '{"overlap": 1}',
        "round_statuses": json.dumps(list(statuses)),
    })
    base.update({k: str(v) for k, v in overrides.items()})
    return base


class WilsonTest(unittest.TestCase):
    def test_known_values(self):
        low, high = analyze.wilson_interval(0, 20)
        self.assertEqual(low, 0.0)
        self.assertAlmostEqual(high, 0.161, places=2)

        low, high = analyze.wilson_interval(10, 20)
        self.assertAlmostEqual(low, 0.299, places=2)
        self.assertAlmostEqual(high, 0.701, places=2)

        low, high = analyze.wilson_interval(20, 20)
        self.assertAlmostEqual(low, 0.839, places=2)
        self.assertEqual(high, 1.0)

    def test_no_data(self):
        self.assertEqual(analyze.wilson_interval(0, 0), (0.0, 0.0))

    def test_more_data_gives_a_narrower_interval(self):
        small = analyze.wilson_interval(8, 10)
        large = analyze.wilson_interval(80, 100)
        self.assertLess(large[1] - large[0], small[1] - small[0])


class PlanningSummaryTest(unittest.TestCase):
    def setUp(self):
        self.rows = (
            [row("easy", "llm_only", 1)] * 3 + [row("easy", "llm_only", 0)]
            + [row("hard", "llm_only", 0, failure_kind="format")] * 2
            + [row("hard", "llm_only", 1)]
            + [row("hard", "solver", 1, llm_calls=0, api_requests=0)] * 3
        )

    def test_rates_and_order(self):
        summary = analyze.planning_summary(self.rows)
        self.assertEqual([(e["preset"], e["method"]) for e in summary],
                         [("easy", "llm_only"), ("hard", "solver"), ("hard", "llm_only")]
                         if False else [("easy", "llm_only"), ("hard", "solver"), ("hard", "llm_only")])

    def test_counts(self):
        summary = {(e["preset"], e["method"]): e for e in analyze.planning_summary(self.rows)}
        easy = summary[("easy", "llm_only")]
        self.assertEqual((easy["n"], easy["k"]), (4, 3))
        self.assertAlmostEqual(easy["rate"], 0.75)
        hard = summary[("hard", "llm_only")]
        self.assertEqual((hard["n"], hard["k"]), (3, 1))
        self.assertEqual(hard["format_only"], 2)
        self.assertEqual(hard["planning_errors"], 0)
        self.assertEqual(summary[("hard", "solver")]["mean_requests"], 0)

    def test_violation_breakdown_counts_failed_runs(self):
        rows = [row(valid=0, violations='{"overlap": 2, "blocked_conflict": 1}'),
                row(valid=0, violations='{"overlap": 1}'),
                row(valid=1)]
        counter = analyze.violation_breakdown(rows)["llm_only"]
        self.assertEqual(counter, {"overlap": 2, "blocked_conflict": 1})


class FeedbackCurveTest(unittest.TestCase):
    def test_cumulative_rates(self):
        rows = [
            row(method="llm_feedback", statuses=("valid",)),
            row(method="llm_feedback", valid=1, statuses=("invalid", "valid")),
            row(method="llm_feedback", valid=0, statuses=("invalid", "invalid", "invalid")),
            row(method="llm_feedback", valid=0, statuses=("invalid", "invalid")),   # stopped early
        ]
        curve = analyze.feedback_curve(rows)["easy"]
        self.assertEqual(curve, [(1, 0.25), (2, 0.5), (3, 0.5)])

    def test_no_feedback_rows(self):
        self.assertEqual(analyze.feedback_curve([row()]), {})


class HybridSummaryTest(unittest.TestCase):
    def test_translation_accuracy(self):
        rows = [row(method="hybrid", valid=1, translation_correct=1),
                row(method="hybrid", valid=1, translation_correct=1),
                row(method="hybrid", valid=1, translation_correct=0),
                row(method="hybrid", valid=0, translation_correct=0)]
        summary = analyze.hybrid_summary(rows)[0]
        self.assertEqual((summary["n"], summary["translation_correct"]), (4, 2))
        self.assertEqual(summary["valid_when_correct"], 2)
        self.assertEqual((summary["n_wrong"], summary["valid_when_wrong"]), (2, 1))


class EndToEndTest(unittest.TestCase):
    """Real CSVs from the runner, read back by the analysis."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.folder.name)
        presets, seeds = ["easy", "hard"], [0, 1, 2]

        run_planning(perfect_planning_llm(presets, seeds), presets, seeds,
                     PLANNING_METHODS, cls.dir / "planning.csv", log=QUIET)
        # a second, useless model for contrast: add rows for other seeds
        run_planning(FakeLLM(lambda p: "nonsense"), presets, [3, 4],
                     PLANNING_METHODS, cls.dir / "planning.csv", log=QUIET)
        run_repair(perfect_repair_llm(presets, seeds), presets, seeds,
                   REPAIR_METHODS, cls.dir / "repair.csv", log=QUIET)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def test_summaries_read_the_runner_output(self):
        planning = analyze.load_csv(self.dir / "planning.csv")
        summary = {(e["preset"], e["method"]): e for e in analyze.planning_summary(planning)}
        self.assertEqual(summary[("easy", "solver")]["rate"], 1.0)
        self.assertEqual(summary[("easy", "llm_only")]["n"], 5)
        self.assertAlmostEqual(summary[("easy", "llm_only")]["rate"], 3 / 5)
        self.assertEqual(summary[("easy", "llm_feedback")]["stuck"], 2)

        repair = analyze.repair_summary(analyze.load_csv(self.dir / "repair.csv"))
        for entry in repair:
            self.assertEqual(entry["rate"], 1.0)
        best = [e for e in repair if e["method"] == "repair_min_change"]
        self.assertTrue(all(e["mean_excess"] == 0 for e in best))

    def test_report_has_every_section(self):
        report = analyze.build_report(
            analyze.load_csv(self.dir / "planning.csv"),
            analyze.load_csv(self.dir / "repair.csv"),
        )
        for heading in ("Planning: how often", "what kind of failure",
                        "Does checker feedback help", "Hybrid: was the translation",
                        "Repair: validity", "by kind of change", "Notes"):
            self.assertIn(heading, report)

    def test_main_writes_summary_and_graphs(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = analyze.main(["--results-dir", str(self.dir)])
        self.assertEqual(code, 0)
        for name in ("summary.md", "planning_valid.png", "feedback_curve.png",
                     "repair_quality.png"):
            path = self.dir / name
            self.assertTrue(path.exists(), name)
            self.assertGreater(path.stat().st_size, 1000, name)
        png = (self.dir / "planning_valid.png").read_bytes()
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")

    def test_no_feedback_graph_without_feedback_results(self):
        with tempfile.TemporaryDirectory() as folder:
            run_planning(None, ["easy"], [0, 1], ("solver", "greedy"),
                         Path(folder) / "planning.csv", log=QUIET)
            with contextlib.redirect_stdout(io.StringIO()):
                analyze.main(["--results-dir", folder])
            self.assertTrue((Path(folder) / "planning_valid.png").exists())
            self.assertFalse((Path(folder) / "feedback_curve.png").exists())

    def test_main_with_no_results(self):
        with tempfile.TemporaryDirectory() as empty:
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(analyze.main(["--results-dir", empty]), 0)
            self.assertIn("No results found", output.getvalue())


if __name__ == "__main__":
    unittest.main()
