"""A simple non-LLM baseline: greedy earliest-deadline-first.

Always do the available task with the earliest deadline, as early as it
fits, and never reconsider. This is what a sensible person does without
thinking hard, and it is a useful yardstick:

    * If the LLM only matches this heuristic, it is not doing real planning.
    * Where this heuristic fails but the exact solver succeeds, the problem
      genuinely requires looking ahead or backtracking.

Unlike the solver, the greedy plan is not guaranteed to be valid. It never
stops early: a missed deadline stays in the plan so the checker can report
it, the same way it reports an LLM's mistakes. A task that cannot be placed
at all (no gap is large enough) is left out, and the checker reports it as
missing.
"""

from __future__ import annotations

from .problem import Problem
from .solver import earliest_fit


def greedy_edf(problem: Problem) -> list:
    """Return a plan built greedily; it may violate deadlines."""
    free = problem.free_intervals()
    finished = set()
    remaining = list(problem.tasks)
    plan = []
    cursor = problem.day_start

    while remaining:
        available = [
            task for task in remaining
            if all(dependency in finished for dependency in task.depends_on)
        ]
        if not available:
            break  # the rest depend on a task that could not be placed

        task = min(available, key=lambda t: (
            t.deadline if t.deadline is not None else 10**9,
            t.duration,
            t.id,
        ))
        remaining.remove(task)

        lower_bound = max(cursor, task.earliest_start or 0)
        start = earliest_fit(free, task.duration, lower_bound)
        if start is None:
            continue  # no room left: leave the task out; it stays unfinished

        plan.append({
            "task_id": task.id,
            "start": start,
            "end": start + task.duration,
        })
        finished.add(task.id)
        cursor = start + task.duration

    return plan
