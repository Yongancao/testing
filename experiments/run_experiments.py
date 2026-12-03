"""Run the experiments and save every result to a CSV file.

    python -m experiments.run_experiments planning --seeds 20
    python -m experiments.run_experiments repair   --seeds 20
    python -m experiments.run_experiments all      --seeds 20 --max-requests 400

    python -m experiments.run_experiments all --seeds 20 --estimate   (no calls)

Two experiments
---------------
planning  Build a schedule from scratch. For each difficulty preset and
          problem seed, every method in `--methods` (default: solver, greedy,
          llm_only, llm_feedback, hybrid) gets the same problem.
          -> results/planning.csv

repair    A schedule exists, then something changes (a new meeting, a new
          task, a longer task, a shorter day, a tighter deadline). Every
          repair method fixes the same changed day.
          -> results/repair.csv

Built for a free API tier
-------------------------
* Every result is appended to the CSV immediately, so nothing is lost if the
  run stops. Re-running the same command resumes where it left off: finished
  rows are skipped, and rows that failed with an API error are retried.
* --max-requests N stops cleanly after about N real API requests (cache hits
  are free). Run again tomorrow to continue.
* The run also stops after several API errors in a row (usually a spent
  quota) instead of recording hundreds of useless failures.
* Loops go seed -> preset -> method, so a run that stops early still has
  balanced results across difficulty levels.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path
from typing import Callable, Optional

from scheduler.generator import (
    CHANGE_KINDS,
    GenerationError,
    generate_preset,
    make_change,
)
from scheduler.methods import (
    LLM_METHODS,
    PLANNING_METHODS,
    REPAIR_LLM_METHODS,
    REPAIR_METHODS,
    failure_kind,
    run_method,
    run_repair_method,
    run_repair_min_change,
)
from scheduler.solver import solve

PLANNING_FIELDS = [
    "preset", "seed", "method", "status", "valid", "failure_kind", "rounds",
    "llm_calls", "api_requests", "seconds", "stuck", "violations",
    "round_statuses", "translation_correct", "n_tasks", "n_blocks", "error",
]
REPAIR_FIELDS = [
    "preset", "seed", "method", "change_kind", "change_description", "status",
    "valid", "failure_kind", "rounds", "llm_calls", "api_requests", "seconds",
    "stuck", "violations", "round_statuses", "moved", "shift",
    "optimal_moved", "excess_moved", "n_tasks", "error",
]
KEY_FIELDS = ("preset", "seed", "method")

DEFAULT_PRESETS = ("easy", "medium", "hard")


# --------------------------------------------------------------------------
# CSV with resume
# --------------------------------------------------------------------------

def load_done(path: Path, fields: list) -> set:
    """Keys of finished rows. Rows that ended in an API error are dropped
    from the file so that they are run again."""
    path = Path(path)
    if not path.exists() or path.stat().st_size == 0:
        return set()

    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != fields:
            raise ValueError(
                f"{path} has different columns than this version of the "
                "program writes. Move or delete it and run again."
            )
        rows = list(reader)

    kept = [row for row in rows if row["status"] != "error"]
    if len(kept) != len(rows):
        temporary = path.with_suffix(".tmp")
        with open(temporary, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(kept)
        os.replace(temporary, path)

    return {tuple(row[name] for name in KEY_FIELDS) for row in kept}


def append_row(path: Path, fields: list, row: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists() or path.stat().st_size == 0
    with open(path, "a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        if new_file:
            writer.writeheader()
        writer.writerow(row)


# --------------------------------------------------------------------------
# Stopping rules
# --------------------------------------------------------------------------

class Budget:
    """Stops a run after too many requests or too many errors in a row."""

    def __init__(
        self,
        max_requests: Optional[int] = None,
        max_consecutive_errors: int = 5,
    ):
        self.max_requests = max_requests
        self.max_consecutive_errors = max_consecutive_errors
        self.requests = 0
        self.consecutive_errors = 0

    def record(self, run) -> None:
        self.requests += run.api_requests
        if run.llm_calls:                       # only LLM runs can hit API errors
            self.consecutive_errors = (
                self.consecutive_errors + 1 if run.status == "error" else 0
            )

    def stop_reason(self) -> Optional[str]:
        if self.consecutive_errors >= self.max_consecutive_errors:
            return (f"{self.consecutive_errors} API errors in a row "
                    "(probably the quota is used up)")
        if self.max_requests is not None and self.requests >= self.max_requests:
            return f"reached the limit of {self.max_requests} API requests"
        return None


# --------------------------------------------------------------------------
# Rows
# --------------------------------------------------------------------------

def _common(run) -> dict:
    return {
        "method": run.method,
        "status": run.status,
        "valid": int(run.valid),
        "failure_kind": (
            failure_kind(run.violations) if run.status == "invalid" else ""
        ),
        "rounds": run.rounds,
        "llm_calls": run.llm_calls,
        "api_requests": run.api_requests,
        "seconds": round(run.seconds, 3),
        "stuck": int(run.stuck),
        "violations": json.dumps(run.violations, sort_keys=True),
        "round_statuses": json.dumps([h["status"] for h in run.history]),
        "error": run.error or "",
    }


def planning_row(preset: str, seed: int, problem, run) -> dict:
    row = _common(run)
    row.update({
        "preset": preset,
        "seed": seed,
        "translation_correct": (
            int(run.extra["translation_correct"])
            if "translation_correct" in run.extra else ""
        ),
        "n_tasks": len(problem.tasks),
        "n_blocks": len(problem.blocks),
    })
    return row


def repair_row(preset, seed, problem, change, run, optimal_moved) -> dict:
    row = _common(run)
    moved = run.extra.get("moved")
    row.update({
        "preset": preset,
        "seed": seed,
        "change_kind": change.kind,
        "change_description": change.description,
        "moved": "" if moved is None else moved,
        "shift": run.extra.get("shift", ""),
        "optimal_moved": optimal_moved,
        "excess_moved": (
            moved - optimal_moved if run.valid and moved is not None else ""
        ),
        "n_tasks": len(problem.tasks),
    })
    return row


# --------------------------------------------------------------------------
# Cases
# --------------------------------------------------------------------------

def make_repair_case(preset: str, seed: int, index: int = 0) -> tuple:
    """(problem, old_plan, change) for one repair trial.

    The old plan is the solver's schedule for the problem. The kind of change
    cycles through all five kinds so each gets equal weight; if a kind cannot
    be generated for this problem, any kind is used instead.
    """
    problem, _ = generate_preset(preset, seed)
    old_plan = solve(problem).plan
    kind = CHANGE_KINDS[(seed + index) % len(CHANGE_KINDS)]
    try:
        change = make_change(problem, old_plan, seed, kind=kind)
    except GenerationError:
        change = make_change(problem, old_plan, seed)
    return problem, old_plan, change


# --------------------------------------------------------------------------
# The two experiments
# --------------------------------------------------------------------------

def _check_llm_available(methods, llm_methods, llm) -> None:
    needs = [name for name in methods if name in llm_methods]
    if needs and llm is None:
        raise ValueError(f"Methods {needs} need an LLM client.")


def run_planning(
    llm,
    presets,
    seeds,
    methods,
    out_path,
    max_feedback_rounds: int = 3,
    budget: Optional[Budget] = None,
    log: Callable = print,
) -> dict:
    """Planning experiment. Returns {"ran", "skipped", "stopped"}."""
    llm_methods = LLM_METHODS + ("hybrid",)
    _check_llm_available(methods, llm_methods, llm)
    budget = budget or Budget()
    done = load_done(out_path, PLANNING_FIELDS)
    total = len(seeds) * len(presets) * len(methods)
    summary = {"ran": 0, "skipped": 0, "stopped": None}

    for seed in seeds:
        for preset in presets:
            problem, _ = generate_preset(preset, seed)
            for method in methods:
                key = (preset, str(seed), method)
                if key in done:
                    summary["skipped"] += 1
                    continue
                if method in llm_methods:
                    reason = budget.stop_reason()
                    if reason:
                        summary["stopped"] = reason
                        log(f"Stopping: {reason}. Run the same command again "
                            "later to continue.")
                        return summary

                options = (
                    {"max_feedback_rounds": max_feedback_rounds}
                    if method == "llm_feedback" else {}
                )
                run = run_method(method, problem, llm, **options)
                append_row(out_path, PLANNING_FIELDS,
                           planning_row(preset, seed, problem, run))
                budget.record(run)
                summary["ran"] += 1

                counted = summary["ran"] + summary["skipped"]
                log(f"[{counted}/{total}] {preset} seed {seed} {method}: "
                    f"{run.status}"
                    + (f" ({run.error})" if run.error else ""))
    return summary


def run_repair(
    llm,
    presets,
    seeds,
    methods,
    out_path,
    max_feedback_rounds: int = 3,
    budget: Optional[Budget] = None,
    log: Callable = print,
) -> dict:
    """Repair experiment. Returns {"ran", "skipped", "stopped"}."""
    _check_llm_available(methods, REPAIR_LLM_METHODS, llm)
    budget = budget or Budget()
    done = load_done(out_path, REPAIR_FIELDS)
    total = len(seeds) * len(presets) * len(methods)
    summary = {"ran": 0, "skipped": 0, "stopped": None}

    for seed in seeds:
        for index, preset in enumerate(presets):
            if all((preset, str(seed), m) in done for m in methods):
                summary["skipped"] += len(methods)
                continue

            problem, old_plan, change = make_repair_case(preset, seed, index)
            reference = run_repair_min_change(change.problem, old_plan)
            if not reference.valid or not reference.extra.get("optimality_proven", False):
                summary["stopped"] = (
                    f"Could not prove the minimum repair for {preset} seed {seed} "
                    f"(search status: {reference.extra.get('search_status', reference.status)}). "
                    "No results for this case were written."
                )
                log(summary["stopped"])
                return summary
            optimal_moved = reference.extra["moved"]

            for method in methods:
                key = (preset, str(seed), method)
                if key in done:
                    summary["skipped"] += 1
                    continue
                if method in REPAIR_LLM_METHODS:
                    reason = budget.stop_reason()
                    if reason:
                        summary["stopped"] = reason
                        log(f"Stopping: {reason}. Run the same command again "
                            "later to continue.")
                        return summary

                if method == "repair_min_change":
                    run = reference
                else:
                    options = (
                        {"max_feedback_rounds": max_feedback_rounds}
                        if method == "repair_llm_feedback" else {}
                    )
                    run = run_repair_method(
                        method, change.problem, old_plan,
                        change.description, llm, **options,
                    )
                append_row(out_path, REPAIR_FIELDS,
                           repair_row(preset, seed, problem, change, run,
                                      optimal_moved))
                budget.record(run)
                summary["ran"] += 1

                counted = summary["ran"] + summary["skipped"]
                log(f"[{counted}/{total}] {preset} seed {seed} "
                    f"({change.kind}) {method}: {run.status}"
                    + (f" ({run.error})" if run.error else ""))
    return summary


# --------------------------------------------------------------------------
# Planning the run
# --------------------------------------------------------------------------

def worst_case_requests(experiment: str, methods, max_feedback_rounds: int) -> int:
    """Most API requests ONE problem can use (cache hits and early stops
    make the real number lower)."""
    if experiment == "planning":
        single, looped, translate = "llm_only", "llm_feedback", "hybrid"
    else:
        single, looped, translate = "repair_llm", "repair_llm_feedback", None

    total = 0
    if looped in methods:
        total += 1 + max_feedback_rounds      # first attempt is shared with `single`
    elif single in methods:
        total += 1
    if translate and translate in methods:
        total += 1
    return total


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the scheduling experiments and save results to CSV."
    )
    parser.add_argument("experiment", choices=["planning", "repair", "all"])
    parser.add_argument("--presets", nargs="+", default=list(DEFAULT_PRESETS),
                        choices=["easy", "medium", "hard"])
    parser.add_argument("--seeds", type=int, default=20,
                        help="problems per preset (default 20)")
    parser.add_argument("--first-seed", type=int, default=0)
    parser.add_argument("--methods", nargs="+",
                        help="default: every method of the experiment")
    parser.add_argument("--max-feedback-rounds", type=int, default=3)
    parser.add_argument("--max-requests", type=int,
                        help="stop after about this many real API requests")
    parser.add_argument("--max-consecutive-errors", type=int, default=5)
    parser.add_argument("--rpm", type=float,
                        help="spread requests out to at most this many per minute")
    parser.add_argument("--out-dir", default="results")
    parser.add_argument("--estimate", action="store_true",
                        help="print the worst-case request count and exit")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    seeds = list(range(args.first_seed, args.first_seed + args.seeds))
    experiments = ["planning", "repair"] if args.experiment == "all" else [args.experiment]
    defaults = {"planning": PLANNING_METHODS, "repair": REPAIR_METHODS}

    plan = []
    for name in experiments:
        methods = tuple(args.methods) if args.methods else defaults[name]
        if args.methods:
            methods = tuple(m for m in methods if m in defaults[name])
        plan.append((name, methods))

    print("Plan:")
    grand_total = 0
    for name, methods in plan:
        per_problem = worst_case_requests(name, methods, args.max_feedback_rounds)
        problems = len(seeds) * len(args.presets)
        grand_total += per_problem * problems
        print(f"  {name}: {problems} problems x {len(methods)} methods "
              f"({', '.join(methods)}); at most {per_problem * problems} "
              "API requests")
    print(f"  worst case in total: {grand_total} API requests "
          "(usually fewer: cached replies are free)")
    if args.estimate:
        return 0

    llm = None
    if grand_total > 0:
        from scheduler.llm import LLMConfigError, make_llm_from_env
        try:
            options = {"requests_per_minute": args.rpm} if args.rpm else {}
            llm = make_llm_from_env(**options)
        except LLMConfigError as error:
            print(f"Setup problem: {error}")
            return 1

    budget = Budget(args.max_requests, args.max_consecutive_errors)
    out_dir = Path(args.out_dir)
    runners = {"planning": (run_planning, "planning.csv"),
               "repair": (run_repair, "repair.csv")}

    for name, methods in plan:
        runner, filename = runners[name]
        print(f"\n=== {name} experiment -> {out_dir / filename} ===")
        summary = runner(
            llm, args.presets, seeds, methods, out_dir / filename,
            max_feedback_rounds=args.max_feedback_rounds, budget=budget,
        )
        print(f"{summary['ran']} run, {summary['skipped']} already done.")
        if summary["stopped"]:
            break

    if llm is not None:
        print("\nAPI usage this session:", llm.stats)
    print("When the runs are finished: python -m experiments.analyze")
    return 0


if __name__ == "__main__":
    sys.exit(main())
