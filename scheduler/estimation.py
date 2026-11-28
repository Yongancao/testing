"""Suggesting how long tasks take, when the person did not say.

If someone writes "finish my ML project" without a length, the assistant
should not guess silently and should not give up either. This module builds
the request to the language model, reads its answer, and makes sure the
suggestions fit the time the person actually has:

    time_budget       how many minutes are left for the tasks without a length
    build_estimate_prompt / parse_estimates   ask the model, read the reply
    fit_estimates     scale suggestions down if they add up to too much
    even_split        a plain fallback if the model cannot be used

The suggestions are only a starting point: the app shows them in an editable
table, and nothing is scheduled until the person confirms.
"""

from __future__ import annotations

from typing import Any

from .parsing import extract_json
from .problem import Problem, fmt_clock

STEP = 5            # model suggestions are rounded to multiples of 5 minutes
MIN_MINUTES = 5
MAX_MINUTES = 1440


def time_budget(problem: Problem, missing: list) -> dict:
    """Free minutes in the day, minutes used by tasks whose length is known,
    and the minutes left for the tasks listed in `missing`."""
    free = problem.free_minutes()
    known = sum(task.duration for task in problem.tasks if task.id not in missing)
    return {"free": free, "known": known, "left": max(0, free - known)}


def build_estimate_prompt(problem: Problem, missing: list, description: str) -> str:
    budget = time_budget(problem, missing)

    lines = [f"Available hours: {fmt_clock(problem.day_start)} to "
             f"{fmt_clock(problem.day_end)}"]
    for block in sorted(problem.blocks, key=lambda b: (b.start, b.end)):
        label = block.label or "fixed event"
        lines.append(f"Fixed event: {label}, {fmt_clock(block.start)} to "
                     f"{fmt_clock(block.end)}")

    known = [task for task in problem.tasks if task.id not in missing]
    if known:
        lines.append("Tasks whose length is already known:")
        for task in known:
            lines.append(f"  - {task.id}: {task.duration} minutes")

    lines.append("Tasks that need a length:")
    for task in problem.tasks:
        if task.id in missing:
            extra = ""
            if task.deadline is not None:
                extra = f" (must be finished by {fmt_clock(task.deadline)})"
            lines.append(f"  - {task.id}{extra}")

    lines.append(
        f"Free time in total: {budget['free']} minutes. Used by the known "
        f"tasks: {budget['known']} minutes. Time left for the tasks that need "
        f"a length: {budget['left']} minutes."
    )

    return (
        "You are helping a person plan their day. Some tasks have no stated "
        "length. Suggest a realistic number of minutes for each of them, so "
        "that the whole day fits.\n\n"
        f'Their own words:\n"""\n{description}\n"""\n\n'
        + "\n".join(lines) + "\n\n"
        "Rules:\n"
        "- Use whole minutes, in multiples of 5.\n"
        "- Be realistic for the kind of task, but make the total for the tasks "
        "that need a length fit within the time left, with a little room to spare.\n\n"
        "Reply with ONLY a JSON object mapping each task id that needs a "
        "length to its minutes, with no explanation. Use the ids exactly as "
        'given. Example of the format: {"example_task": 90}'
    )


def parse_estimates(text: Any, missing: list) -> tuple:
    """Read the model's reply. Returns ({task id: minutes}, errors)."""
    try:
        data = extract_json(text)
    except ValueError as error:
        return {}, (f"The estimates could not be read: {error}.",)
    if not isinstance(data, dict):
        return {}, ("The estimates must be a JSON object.",)
    if isinstance(data.get("estimates"), dict):
        data = data["estimates"]

    estimates, errors = {}, []
    for task_id in missing:
        value = data.get(task_id)
        usable = (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and value == value            # not NaN
            and value > 0
        )
        if not usable:
            errors.append(f"There is no usable estimate for '{task_id}'.")
            continue
        minutes = int(round(value / STEP)) * STEP
        estimates[task_id] = min(max(minutes, MIN_MINUTES), MAX_MINUTES)
    return estimates, tuple(errors)


def fit_estimates(
    estimates: dict, budget: int, step: int = 15, minimum: int = 15
) -> tuple:
    """Scale estimates down so they add up to no more than `budget` minutes.

    Returns (estimates, scaled). `scaled` is False if nothing had to change.
    If even the minimum length for every task is more than the budget, the
    minimums are returned and the scheduler will report that it cannot fit.
    """
    total = sum(estimates.values())
    if not estimates or total <= budget:
        return dict(estimates), False

    factor = budget / total
    fitted = {
        task_id: max(minimum, int(minutes * factor // step) * step)
        for task_id, minutes in estimates.items()
    }
    while sum(fitted.values()) > budget:      # rounding up to the minimum overshoots
        largest = max(fitted, key=fitted.get)
        if fitted[largest] <= minimum:
            break
        fitted[largest] = max(minimum, fitted[largest] - step)
    return fitted, True


def even_split(budget: int, task_ids: list, step: int = 15, minimum: int = 15) -> dict:
    """The time left, shared equally (the fallback when no model is used)."""
    if not task_ids:
        return {}
    share = (budget // len(task_ids)) // step * step
    return {task_id: max(minimum, share) for task_id in task_ids}
