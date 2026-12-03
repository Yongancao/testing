"""The planning and repair methods being compared, all returning one MethodRun.

Planning (build a schedule from scratch)
    solver        exact search (no LLM)                         run_solver
    greedy        earliest-deadline-first heuristic (no LLM)    run_greedy
    llm_only      ask the model once                            run_llm_only
    llm_feedback  ask, then show it the checker's complaints    run_llm_feedback
                  and let it retry
    hybrid        the model translates plain English into a     run_hybrid
                  structured problem, the solver solves it

Repair (a schedule exists, then something changes)
    repair_min_change    exact search that moves as few tasks    run_repair_min_change
                         as possible
    resolve_scratch      ignore the old schedule, solve again    run_resolve_scratch
    repair_llm           ask the model to fix the schedule       run_repair_llm
    repair_llm_feedback  the same, with checker feedback         run_repair_llm_feedback

Every method is judged by the same checker, and every method reports the
same fields, so experiments can put them side by side in one table.

Note that `llm_feedback` starts with exactly the same prompt as `llm_only`
(and `repair_llm_feedback` the same as `repair_llm`). With the disk cache,
running both on one problem costs a single API request for their first
attempt. Feedback methods still have a larger attempt budget; API request
counts reflect shared cache use rather than independent runs.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from typing import Callable, Optional

from .baselines import greedy_edf
from .checker import check_plan
from .llm import LLMClient
from .nl import describe_problem
from .parsing import parse_reply
from .problem import Problem, moved_tasks, total_shift
from .prompts import (
    build_feedback_prompt,
    build_plan_prompt,
    build_repair_feedback_prompt,
    build_repair_prompt,
)
from .solver import repair, solve
from .translation import build_translation_prompt, diff_problems, parse_problem_reply

# Added to the checker's violation types for failures it cannot see.
UNREADABLE = "unreadable_reply"
TRANSLATION_UNREADABLE = "translation_unreadable"
TRANSLATION_INFEASIBLE = "translated_problem_infeasible"

# Violations about the *form* of an answer (wrong names, unreadable text)
# rather than the quality of the plan.
FORMAT_VIOLATIONS = frozenset({
    UNREADABLE, TRANSLATION_UNREADABLE, "invalid_structure", "unknown_task",
    "duplicate_task", "bad_time_range",
})

LLM_METHODS = ("llm_only", "llm_feedback")
ALL_METHODS = ("solver", "greedy") + LLM_METHODS
PLANNING_METHODS = ALL_METHODS + ("hybrid",)

REPAIR_METHODS = (
    "repair_min_change", "resolve_scratch", "repair_llm", "repair_llm_feedback",
)
REPAIR_LLM_METHODS = ("repair_llm", "repair_llm_feedback")


def failure_kind(violations: dict) -> str:
    """'none', 'format' (only form problems), or 'planning' (anything else)."""
    if not violations:
        return "none"
    if all(name in FORMAT_VIOLATIONS for name in violations):
        return "format"
    return "planning"


@dataclass(frozen=True)
class MethodRun:
    """The outcome of one method on one problem.

    status      "valid"       the final plan passes the checker
                "invalid"     a plan (or reply) was produced but it fails
                "error"       an API failure or search limit left no result
                "infeasible"  the solver proved that no valid plan exists
    plan        final plan in minutes, or None if nothing readable
    violations  checker violation types -> counts for the final plan
                (empty when valid; UNREADABLE for unreadable replies)
    rounds      attempts at producing a plan (1 for non-iterative methods)
    llm_calls   LLM calls made, cache hits included
    api_requests  real API requests, retries included (0 for cache hits)
    seconds     time spent: waiting on the API (0 for cache hits) or solving
    error       description of the API failure, if any
    history     one dict per round, for studying how feedback changes things
    stuck       True if the loop stopped because the model repeated its
                previous answer exactly (more retries would be pointless)
    extra       method-specific details: translation results for `hybrid`,
                moved / shift counts for the repair methods; search_status
                and search_nodes for search methods. A valid repair is only
                proven minimal when optimality_proven is True.
    """

    method: str
    status: str
    plan: Optional[list]
    violations: dict
    rounds: int
    llm_calls: int
    api_requests: int
    seconds: float
    error: Optional[str] = None
    history: tuple = ()
    stuck: bool = False
    extra: dict = field(default_factory=dict)

    @property
    def valid(self) -> bool:
        return self.status == "valid"


# --------------------------------------------------------------------------
# Methods that do not use an LLM
# --------------------------------------------------------------------------

def _judge_plan(problem: Problem, plan: list) -> tuple:
    verdict = check_plan(problem, plan)
    status = "valid" if verdict.valid else "invalid"
    return status, verdict.counts()


def _run_search(method: str, problem: Problem, search: Callable) -> MethodRun:
    """Run an exact search (`solve` or `repair`) and package the outcome."""
    started = time.perf_counter()
    result = search()
    seconds = time.perf_counter() - started
    extra = {"search_status": result.status, "search_nodes": result.nodes}
    if method == "repair_min_change":
        extra["optimality_proven"] = False

    if result.status == "infeasible":
        return MethodRun(method, "infeasible", None, {}, 1, 0, 0, seconds,
                         extra=extra)
    if result.plan is None:  # node limit reached with nothing found
        return MethodRun(method, "error", None, {}, 1, 0, 0, seconds,
                         error="Search limit reached before finding a valid schedule. "
                               "Whether a schedule exists is still unknown.",
                         extra=extra)

    status, violations = _judge_plan(problem, result.plan)
    if method == "repair_min_change":
        extra["optimality_proven"] = result.status == "solved" and status == "valid"
    return MethodRun(method, status, result.plan, violations, 1, 0, 0, seconds,
                     extra=extra)


def run_solver(problem: Problem) -> MethodRun:
    return _run_search("solver", problem, lambda: solve(problem))


def run_greedy(problem: Problem) -> MethodRun:
    started = time.perf_counter()
    plan = greedy_edf(problem)
    seconds = time.perf_counter() - started

    status, violations = _judge_plan(problem, plan)
    return MethodRun("greedy", status, plan, violations, 1, 0, 0, seconds)


# --------------------------------------------------------------------------
# Methods that use an LLM to build a schedule
# --------------------------------------------------------------------------

def _evaluate_reply(problem: Problem, reply: str) -> tuple:
    """Read and check a reply. Returns (plan or None, messages, counts)."""
    parsed = parse_reply(reply)
    if not parsed.ok:
        return None, list(parsed.errors), {UNREADABLE: 1}
    verdict = check_plan(problem, parsed.plan)
    return parsed.plan, verdict.messages(), verdict.counts()


def run_llm_only(problem: Problem, llm: LLMClient) -> MethodRun:
    """One prompt, one answer, no second chances."""
    return _run_llm(
        "llm_only", problem, llm, 0,
        build_plan_prompt(problem),
        lambda reply, plan, messages: "",
    )


def run_llm_feedback(
    problem: Problem, llm: LLMClient, max_feedback_rounds: int = 3
) -> MethodRun:
    """Ask, then repeat with the checker's complaints until valid.

    At most `max_feedback_rounds` retries follow the first attempt, so there
    are at most 1 + max_feedback_rounds LLM calls. The loop also stops early
    if the model repeats its previous answer exactly.
    """
    return _run_llm(
        "llm_feedback", problem, llm, max_feedback_rounds,
        build_plan_prompt(problem),
        lambda reply, plan, messages: build_feedback_prompt(
            problem, reply, plan, messages
        ),
    )


def _run_llm(
    method: str,
    problem: Problem,
    llm: LLMClient,
    max_feedback_rounds: int,
    first_prompt: str,
    make_feedback_prompt: Callable,
) -> MethodRun:
    """The ask / check / retry loop shared by all LLM methods.

    `problem` is what replies are judged against. `first_prompt` is round 1;
    later rounds call make_feedback_prompt(reply, plan, messages).
    """
    calls = requests = 0
    seconds = 0.0
    history = []
    plan = None
    messages = []
    counts = {}
    reply = ""
    previous_reply = None
    status = "invalid"
    error = None
    stuck = False

    for round_number in range(1, max_feedback_rounds + 2):
        if round_number == 1:
            prompt = first_prompt
        else:
            prompt = make_feedback_prompt(reply, plan, messages)

        result = llm.complete(prompt)
        calls += 1
        requests += result.attempts
        seconds += result.latency

        if not result.ok:
            status, error = "error", result.error
            history.append({"round": round_number, "status": "error",
                            "error": result.error})
            break

        reply = result.text
        repeated = (
            previous_reply is not None
            and reply.strip() == previous_reply.strip()
        )
        previous_reply = reply

        plan, messages, counts = _evaluate_reply(problem, reply)
        status = "valid" if not messages else "invalid"
        history.append({"round": round_number, "status": status,
                        "violations": counts, "reply": reply,
                        "repeated": repeated})
        if status == "valid":
            break
        if repeated:
            stuck = True   # same answer, same complaints: retrying is pointless
            break

    return MethodRun(
        method=method,
        status=status,
        plan=plan,
        violations=counts if status != "valid" else {},
        rounds=len(history),
        llm_calls=calls,
        api_requests=requests,
        seconds=seconds,
        error=error,
        history=tuple(history),
        stuck=stuck,
    )


# --------------------------------------------------------------------------
# Hybrid: the LLM translates, the solver schedules
# --------------------------------------------------------------------------

def run_hybrid(
    problem: Problem, llm: LLMClient, description: Optional[str] = None
) -> MethodRun:
    """Plain English -> (LLM) structured problem -> (solver) schedule.

    `problem` is the TRUE problem. The text given to the model is
    `description`, or a plain-English rendering of the true problem. The
    resulting schedule is judged against the true problem, so a translation
    mistake that matters shows up as an invalid schedule. `extra` records
    whether the translation was exactly right and what was wrong with it.
    """
    text = describe_problem(problem) if description is None else description
    result = llm.complete(build_translation_prompt(text))
    requests, seconds = result.attempts, result.latency

    if not result.ok:
        return MethodRun(
            "hybrid", "error", None, {}, 1, 1, requests, seconds,
            error=result.error,
            history=({"round": 1, "status": "error", "error": result.error},),
        )

    translated, errors = parse_problem_reply(result.text)
    if translated is None:
        return MethodRun(
            "hybrid", "invalid", None, {TRANSLATION_UNREADABLE: 1},
            1, 1, requests, seconds,
            history=({"round": 1, "status": "invalid",
                      "violations": {TRANSLATION_UNREADABLE: 1},
                      "reply": result.text},),
            extra={"translation_correct": False,
                   "translation_diffs": list(errors)},
        )

    differences = diff_problems(problem, translated)
    started = time.perf_counter()
    solved = solve(translated)
    seconds += time.perf_counter() - started

    error = None
    if solved.status == "infeasible":
        status, plan, violations = "invalid", None, {TRANSLATION_INFEASIBLE: 1}
    elif solved.plan is None:
        status, plan, violations = "error", None, {}
        error = ("Search limit reached before finding a schedule for the translated "
                 "requirements. Feasibility is still unknown.")
    else:
        plan = solved.plan
        status, violations = _judge_plan(problem, plan)

    return MethodRun(
        "hybrid", status, plan, violations, 1, 1, requests, seconds,
        error=error,
        history=({"round": 1, "status": status, "violations": violations,
                  "reply": result.text},),
        extra={"translation_correct": not differences,
               "translation_diffs": differences,
               "search_status": solved.status, "search_nodes": solved.nodes},
    )


# --------------------------------------------------------------------------
# Repair methods: `problem` is the day AFTER the change
# --------------------------------------------------------------------------

def _with_repair_metrics(old_plan: list, run: MethodRun) -> MethodRun:
    """Record how many tasks moved, and by how much, versus the old plan."""
    if run.plan is None:
        return run
    extra = dict(run.extra)
    extra["moved"] = len(moved_tasks(old_plan, run.plan))
    extra["shift"] = total_shift(old_plan, run.plan)
    return replace(run, extra=extra)


def run_repair_min_change(problem: Problem, old_plan: list) -> MethodRun:
    """Exact search for the valid plan that moves the fewest tasks."""
    run = _run_search(
        "repair_min_change", problem, lambda: repair(problem, old_plan)
    )
    return _with_repair_metrics(old_plan, run)


def run_resolve_scratch(problem: Problem, old_plan: list) -> MethodRun:
    """Ignore the old schedule and solve the changed day from scratch."""
    run = _run_search("resolve_scratch", problem, lambda: solve(problem))
    return _with_repair_metrics(old_plan, run)


def run_repair_llm(
    problem: Problem, old_plan: list, change_description: str, llm: LLMClient
) -> MethodRun:
    """Ask the model once to fix the schedule."""
    run = _run_llm(
        "repair_llm", problem, llm, 0,
        build_repair_prompt(problem, old_plan, change_description),
        lambda reply, plan, messages: "",
    )
    return _with_repair_metrics(old_plan, run)


def run_repair_llm_feedback(
    problem: Problem,
    old_plan: list,
    change_description: str,
    llm: LLMClient,
    max_feedback_rounds: int = 3,
) -> MethodRun:
    """Ask the model to fix the schedule, with checker feedback on retries."""
    run = _run_llm(
        "repair_llm_feedback", problem, llm, max_feedback_rounds,
        build_repair_prompt(problem, old_plan, change_description),
        lambda reply, plan, messages: build_repair_feedback_prompt(
            problem, old_plan, change_description, reply, plan, messages
        ),
    )
    return _with_repair_metrics(old_plan, run)


# --------------------------------------------------------------------------
# Entry points for experiments
# --------------------------------------------------------------------------

def run_method(
    name: str, problem: Problem, llm: Optional[LLMClient] = None, **options
) -> MethodRun:
    """Run a planning method by name; LLM methods need an `llm`."""
    if name == "solver":
        return run_solver(problem)
    if name == "greedy":
        return run_greedy(problem)
    if name in LLM_METHODS + ("hybrid",):
        if llm is None:
            raise ValueError(f"Method {name!r} needs an LLM client.")
        if name == "llm_only":
            return run_llm_only(problem, llm)
        if name == "hybrid":
            return run_hybrid(problem, llm, **options)
        return run_llm_feedback(problem, llm, **options)
    raise ValueError(
        f"Unknown method {name!r}; choose from {PLANNING_METHODS}."
    )


def run_repair_method(
    name: str,
    problem: Problem,
    old_plan: list,
    change_description: str = "",
    llm: Optional[LLMClient] = None,
    **options,
) -> MethodRun:
    """Run a repair method by name; LLM methods need an `llm`."""
    if name == "repair_min_change":
        return run_repair_min_change(problem, old_plan)
    if name == "resolve_scratch":
        return run_resolve_scratch(problem, old_plan)
    if name in REPAIR_LLM_METHODS:
        if llm is None:
            raise ValueError(f"Method {name!r} needs an LLM client.")
        if name == "repair_llm":
            return run_repair_llm(problem, old_plan, change_description, llm)
        return run_repair_llm_feedback(
            problem, old_plan, change_description, llm, **options
        )
    raise ValueError(
        f"Unknown repair method {name!r}; choose from {REPAIR_METHODS}."
    )
