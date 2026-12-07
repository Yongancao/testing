"""The logic behind the demo app, kept free of any user-interface code.

Everything the app does that could be wrong lives here, where it can be
tested:

    * understanding a plain-English description (and suggesting lengths for
      tasks that have none)
    * applying changes: new events and tasks, longer tasks, removed tasks,
      cancelled events, new hours, or several edits at once
    * suggesting ways to make a day fit when a change leaves no valid schedule
    * summaries and tables for display

The app file only wires these to buttons.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Optional

from .checker import check_plan
from .estimation import (
    build_estimate_prompt, even_split, fit_estimates, parse_estimates,
    time_budget,
)
from .generator import Change
from .problem import (
    HORIZON_MINUTES, MINUTES_PER_DAY, Block, Problem, ProblemError, Task,
    fmt_clock, fmt_time,
)
from .solver import solve
from .translation import build_translation_prompt, parse_problem_draft


# --------------------------------------------------------------------------
# Plain English -> schedule
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Draft:
    """A day that was understood, except that some tasks have no length yet.

    problem    the day, with a placeholder length for the unknown tasks
    missing    ids of the tasks whose length is unknown
    estimates  suggested minutes for each of them
    source     "ai" if the language model suggested them, "even split" if the
               free time was simply shared out
    scaled     True if the suggestions were scaled down to fit the free time
    note       an explanation to show the person
    """

    problem: Problem
    missing: tuple
    estimates: dict
    source: str
    scaled: bool
    note: str


@dataclass(frozen=True)
class AssistantResult:
    """Outcome of turning a description into a schedule.

    status    "ok"                  a verified schedule was built
              "needs_lengths"       the day was understood, but some tasks
                                    have no length; see `draft`
              "translation_failed"  the model's reply could not be read
              "infeasible"          the day was understood, but no schedule
                                    can satisfy it
              "search_limit"        search stopped; feasibility is unknown
              "error"               API or internal verification failure
    problem   the day as understood (None if it could not be read)
    plan      the schedule (None unless status is "ok")
    messages  explanations to show the user
    draft     suggested lengths (only for "needs_lengths")
    """

    status: str
    problem: Optional[Problem]
    plan: Optional[list]
    messages: tuple = ()
    draft: Optional[Draft] = None


def _solve_and_verify(problem: Problem) -> AssistantResult:
    solved = solve(problem)
    if solved.status == "infeasible":
        return AssistantResult(
            "infeasible", problem, None,
            ("No schedule can satisfy all of these requirements. Try fewer "
             "tasks, shorter tasks, longer available hours, or looser "
             "deadlines.",),
        )
    if solved.plan is None:
        return AssistantResult(
            "search_limit", problem, None,
            ("Search limit reached before finding a schedule. This does not "
             "prove your day is impossible. Try a smaller set of tasks.",),
        )
    if not check_plan(problem, solved.plan).valid:   # should never happen
        return AssistantResult(
            "error", problem, None,
            ("Internal error: the schedule failed verification.",),
        )
    return AssistantResult("ok", problem, solved.plan)


def presentation_example() -> tuple:
    """A fixed, verified demo input; normal search performs every repair.

    Add a 14:00-15:00 event: repair moves project only, while solving from
    scratch moves project and review. No LLM or API key is needed.
    """
    problem = Problem(780, 1020, (
        Task("homework", 60), Task("project", 60), Task("review", 60),
    ))
    plan = [
        {"task_id": "homework", "start": 780, "end": 840},
        {"task_id": "project", "start": 840, "end": 900},
        {"task_id": "review", "start": 900, "end": 960},
    ]
    return problem, plan


def plan_from_description(
    description: str, llm, suggest_lengths: bool = True
) -> AssistantResult:
    """LLM reads the description, the solver schedules, the checker verifies.

    If some tasks have no length, the model is asked to suggest lengths that
    fit the free time and the result is a "needs_lengths" draft for the
    person to confirm (or, with suggest_lengths=False, a request to add them).
    """
    result = llm.complete(build_translation_prompt(description))
    if not result.ok:
        return AssistantResult(
            "error", None, None,
            (f"The language model could not be reached: {result.error}",),
        )

    problem, errors, missing = parse_problem_draft(result.text)
    if problem is None:
        return AssistantResult(
            "translation_failed", None, None,
            ("I could not understand that description. Try listing your "
             "available hours, fixed events and tasks more explicitly.",)
            + tuple(errors),
        )

    if missing:
        if suggest_lengths:
            draft = suggest_durations(problem, list(missing), description, llm)
            return AssistantResult("needs_lengths", problem, None,
                                   (draft.note,), draft)
        names = ", ".join(name.replace("_", " ") for name in missing)
        return AssistantResult(
            "translation_failed", None, None,
            (f"I need to know how long these take: {names}. Add a time "
             "estimate for each (for example, 'my ML project takes 3 "
             "hours') and try again.",),
        )

    return _solve_and_verify(problem)


def suggest_durations(
    problem: Problem, missing: list, description: str, llm
) -> Draft:
    """Ask the model for lengths; fall back to an even split if it fails."""
    budget = time_budget(problem, missing)["left"]

    estimates, source = {}, "ai"
    result = llm.complete(build_estimate_prompt(problem, missing, description))
    if result.ok:
        estimates, errors = parse_estimates(result.text, missing)
        if errors:
            estimates = {}
    if not estimates:
        estimates, source = even_split(budget, missing), "even split"

    estimates, scaled = fit_estimates(estimates, budget)

    if source == "even split":
        note = ("I could not get suggestions from the AI, so I shared your "
                "remaining free time evenly. Adjust the lengths as you like.")
    elif scaled:
        note = ("The AI's first suggestions were longer than your free time, "
                "so I scaled them down to fit. Adjust the lengths as you like.")
    else:
        note = ("These lengths were suggested by the AI to fit your free "
                "time. Adjust any of them.")
    return Draft(problem, tuple(missing), estimates, source, scaled, note)


def apply_lengths(problem: Problem, lengths: dict) -> Problem:
    """A copy of the problem with the given {task id: minutes} lengths."""
    tasks = tuple(
        replace(task, duration=lengths[task.id]) if task.id in lengths else task
        for task in problem.tasks
    )
    return replace(problem, tasks=tasks)


def finish_draft(draft: Draft, lengths: dict) -> AssistantResult:
    """Schedule a draft once the person has confirmed the lengths."""
    try:
        problem = apply_lengths(draft.problem, lengths)
    except ProblemError as error:
        return AssistantResult(
            "error", draft.problem, None,
            (f"Those lengths are not valid: {error}",),
        )
    return _solve_and_verify(problem)


# --------------------------------------------------------------------------
# Changes entered by the user (the repair step in the app)
# --------------------------------------------------------------------------

def hours_from_clocks(start, end, problem: Problem) -> tuple[int, int]:
    """Convert edited availability pickers without using the old start time.

    The start is on the first day. A new end at or before that start is on
    the following day. An unchanged end keeps its original day offset, so
    editing another field also preserves windows longer than 24 hours.
    """
    start_minutes = start.hour * 60 + start.minute
    end_minutes = end.hour * 60 + end.minute
    if end_minutes == problem.day_end % MINUTES_PER_DAY:
        end_minutes = problem.day_end
    if end_minutes <= start_minutes:
        end_minutes += MINUTES_PER_DAY
    return start_minutes, end_minutes


def minutes_from_clock(value, problem: Problem, *, previous=None) -> int:
    """A clock time the user picked (anything with .hour and .minute) -> minutes.

    In a day that runs past midnight, a time earlier than the day's start can
    only mean the next morning, so 01:00 becomes 25:00. In a day that ends at
    midnight, 00:00 means that end of the day (24:00). An unchanged previous
    value retains its day offset. Use hours_from_clocks for availability.
    """
    minutes = value.hour * 60 + value.minute
    if previous is not None and minutes == previous % MINUTES_PER_DAY:
        return previous
    if problem.day_end > MINUTES_PER_DAY and minutes < problem.day_start:
        minutes += MINUTES_PER_DAY
    elif minutes == 0 and problem.day_end == MINUTES_PER_DAY:
        minutes = MINUTES_PER_DAY
    return minutes


def normalize_id(text: str) -> str:
    """'Call Mom!' -> 'call_mom'."""
    cleaned = re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")
    if not cleaned:
        raise ProblemError("A name is required.")
    return cleaned


def add_event(problem: Problem, label: str, start: int, end: int) -> Change:
    name = normalize_id(label)
    changed = replace(problem, blocks=problem.blocks + (Block(start, end, name),))
    return Change("new_block", (
        f"A new fixed event was added: {name} from "
        f"{fmt_time(start)} to {fmt_time(end)}."
    ), changed)


def add_task(
    problem: Problem,
    name: str,
    duration: int,
    deadline: Optional[int] = None,
) -> Change:
    task_id = normalize_id(name)
    if task_id in problem.task_ids():
        raise ProblemError(f"There is already a task called '{task_id}'.")
    changed = replace(problem, tasks=problem.tasks + (
        Task(task_id, duration, deadline=deadline),
    ))
    text = f"A new task was added: '{task_id}' needs {duration} minutes"
    if deadline is not None:
        text += f" and must be done by {fmt_time(deadline)}"
    return Change("add_task", text + ".", changed)


def extend_task(problem: Problem, task_id: str, new_duration: int) -> Change:
    old = problem.task(task_id)
    tasks = tuple(
        replace(task, duration=new_duration) if task.id == task_id else task
        for task in problem.tasks
    )
    return Change("extend_task", (
        f"Task '{task_id}' now needs {new_duration} minutes "
        f"instead of {old.duration}."
    ), replace(problem, tasks=tasks))


def shorten_day(problem: Problem, new_end: int) -> Change:
    return Change("shrink_window", (
        f"Available hours now end at {fmt_time(new_end)} "
        f"instead of {fmt_time(problem.day_end)}."
    ), replace(problem, day_end=new_end))


def tighten_deadline(problem: Problem, task_id: str, new_deadline: int) -> Change:
    problem.task(task_id)  # raises KeyError for an unknown task
    tasks = tuple(
        replace(task, deadline=new_deadline) if task.id == task_id else task
        for task in problem.tasks
    )
    return Change("tighten_deadline", (
        f"Task '{task_id}' must now be finished by {fmt_time(new_deadline)}."
    ), replace(problem, tasks=tasks))


def set_hours(problem: Problem, start: int, end: int) -> Change:
    """New available hours (either end may change)."""
    parts = []
    if start != problem.day_start:
        parts.append(f"start at {fmt_clock(start)} instead of "
                     f"{fmt_clock(problem.day_start)}")
    if end != problem.day_end:
        parts.append(f"end at {fmt_clock(end)} instead of "
                     f"{fmt_clock(problem.day_end)}")
    if not parts:
        raise ProblemError("Those are already your available hours")
    changed = replace(problem, day_start=start, day_end=end)
    return Change("change_hours", "Available hours now " + " and ".join(parts) + ".",
                  changed)


def remove_task(problem: Problem, task_id: str) -> Change:
    """Delete a task. Tasks that had to come after it stop waiting for it."""
    problem.task(task_id)                      # KeyError if unknown
    dependents = [t.id for t in problem.tasks if task_id in t.depends_on]
    tasks = tuple(
        replace(t, depends_on=tuple(d for d in t.depends_on if d != task_id))
        for t in problem.tasks if t.id != task_id
    )
    text = f"Task '{task_id}' was removed."
    if dependents:
        text += (" These tasks had to come after it and no longer wait for "
                 f"it: {', '.join(dependents)}.")
    return Change("remove_task", text, replace(problem, tasks=tasks))


def remove_event(problem: Problem, index: int) -> Change:
    """Cancel a fixed event, given its position in `problem.blocks`."""
    block = problem.blocks[index]              # IndexError if out of range
    blocks = problem.blocks[:index] + problem.blocks[index + 1:]
    label = block.label or "fixed event"
    return Change("remove_event", (
        f"The fixed event '{label}' ({fmt_clock(block.start)} to "
        f"{fmt_clock(block.end)}) was cancelled."
    ), replace(problem, blocks=blocks))


def rebuild_problem(
    problem: Problem,
    day_start: int,
    day_end: int,
    task_edits: Optional[dict] = None,
    keep_events: Optional[list] = None,
) -> Change:
    """Apply several edits at once.

    task_edits   {task id: {"duration": int, "deadline": int or None,
                  "remove": bool}}; keys may be left out
    keep_events  one True/False per fixed event (False cancels it)
    """
    task_edits = task_edits or {}
    keep_events = keep_events if keep_events is not None else [True] * len(problem.blocks)
    if len(keep_events) != len(problem.blocks):
        raise ValueError("keep_events needs one entry per fixed event.")

    notes = []
    if (day_start, day_end) != (problem.day_start, problem.day_end):
        notes.append(f"Available hours are now {fmt_clock(day_start)} to "
                     f"{fmt_clock(day_end)}.")

    removed = {tid for tid, edit in task_edits.items() if edit.get("remove")}
    tasks = []
    for task in problem.tasks:
        if task.id in removed:
            notes.append(f"Task '{task.id}' was removed.")
            continue
        edit = task_edits.get(task.id, {})
        duration = edit.get("duration", task.duration)
        deadline = edit["deadline"] if "deadline" in edit else task.deadline
        if duration != task.duration:
            notes.append(f"Task '{task.id}' now takes {duration} minutes "
                         f"instead of {task.duration}.")
        if deadline != task.deadline:
            if deadline is None:
                notes.append(f"Task '{task.id}' no longer has a deadline.")
            else:
                notes.append(f"Task '{task.id}' must now be finished by "
                             f"{fmt_clock(deadline)}.")
        tasks.append(replace(
            task, duration=duration, deadline=deadline,
            depends_on=tuple(d for d in task.depends_on if d not in removed),
        ))

    blocks = []
    for block, keep in zip(problem.blocks, keep_events):
        if keep:
            blocks.append(block)
        else:
            notes.append(f"The fixed event '{block.label or 'fixed event'}' "
                         "was cancelled.")

    if not notes:
        raise ProblemError("Nothing was changed")
    changed = replace(problem, day_start=day_start, day_end=day_end,
                      tasks=tuple(tasks), blocks=tuple(blocks))
    return Change("edit_day", " ".join(notes), changed)


# --------------------------------------------------------------------------
# Making a day fit
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Fix:
    """One way to make an unsolvable day solvable.

    kind    "extend_day", "shorten_task" or "remove_task"
    text    a sentence for the button
    change  the change that applies it (to the day that has no schedule)
    """

    kind: str
    text: str
    change: Change


SUGGESTION_NODE_LIMIT = 200_000   # keeps suggestions quick on big days
MAX_EXTENSION = 4 * 60            # longest day extension that is suggested


def _fits(problem: Problem) -> bool:
    return solve(problem, max_nodes=SUGGESTION_NODE_LIMIT).solved


def _largest_true(low: int, high: int, test) -> Optional[int]:
    """Largest n in [low, high] with test(n) true, if test is true for small
    n and false for large n (monotone). None if even `low` fails."""
    if low > high or not test(low):
        return None
    while low < high:
        middle = (low + high + 1) // 2
        if test(middle):
            low = middle
        else:
            high = middle - 1
    return low


def suggest_fixes(problem: Problem, focus_task: Optional[str] = None) -> list:
    """Ways to make a day that has no valid schedule solvable.

    * extend the day by the smallest amount that works
    * shorten `focus_task` (the task that was just made longer) to the
      longest length that still fits
    * remove any single task whose removal makes the day fit
    """
    fixes = []

    # 1. extend the day (more time is never harder, so search by halving)
    steps = min(MAX_EXTENSION, HORIZON_MINUTES - problem.day_end) // 15
    if steps >= 1:
        largest_failing = _largest_true(
            0, steps,
            lambda n: not _fits(replace(problem, day_end=problem.day_end + 15 * n)),
        )
        if largest_failing is not None and largest_failing < steps:
            new_end = problem.day_end + 15 * (largest_failing + 1)
            fixes.append(Fix(
                "extend_day",
                f"Extend your day until {fmt_clock(new_end)} "
                f"(+{new_end - problem.day_end} min)",
                Change("change_hours", (
                    f"Available hours now end at {fmt_clock(new_end)} "
                    f"instead of {fmt_clock(problem.day_end)}."
                ), replace(problem, day_end=new_end)),
            ))

    # 2. shorten the task that was just made longer (shorter is never harder)
    if focus_task is not None and focus_task in problem.task_ids():
        task = problem.task(focus_task)

        def fits_with(steps_of_five: int) -> bool:
            tasks = tuple(
                replace(t, duration=5 * steps_of_five) if t.id == focus_task else t
                for t in problem.tasks
            )
            return _fits(replace(problem, tasks=tasks))

        best = _largest_true(1, (task.duration - 1) // 5, fits_with)
        if best is not None:
            minutes = 5 * best
            tasks = tuple(
                replace(t, duration=minutes) if t.id == focus_task else t
                for t in problem.tasks
            )
            fixes.append(Fix(
                "shorten_task",
                f"Make '{focus_task}' {minutes} minutes instead of "
                f"{task.duration} (the longest that fits)",
                Change("extend_task", (
                    f"Task '{focus_task}' now needs {minutes} minutes "
                    f"instead of {task.duration}."
                ), replace(problem, tasks=tasks)),
            ))

    # 3. remove one task, shortest first
    for task in sorted(problem.tasks, key=lambda t: (t.duration, t.id)):
        change = remove_task(problem, task.id)
        if _fits(change.problem):
            fixes.append(Fix(
                "remove_task",
                f"Remove '{task.id}' ({task.duration} min)",
                change,
            ))
    return fixes


def combine(first: Change, second: Change) -> Change:
    """Two changes in a row, shown to the person as one description."""
    return Change(second.kind, f"{first.description} {second.description}",
                  second.problem)


# --------------------------------------------------------------------------
# Summaries
# --------------------------------------------------------------------------

def _hours_text(minutes: int) -> str:
    hours, mins = divmod(minutes, 60)
    return f"{hours}h {mins:02d}m" if hours else f"{mins}m"


def summary_stats(problem: Problem, plan: list) -> dict:
    """Numbers for the summary cards above a schedule."""
    free = problem.free_minutes()
    used = sum(entry["end"] - entry["start"] for entry in plan)
    return {
        "free": _hours_text(free),
        "tasks": len(plan),
        "used": _hours_text(used),
        "percent": round(100 * used / free) if free else 0,
        "finish": fmt_clock(max((e["end"] for e in plan), default=problem.day_start)),
    }


# --------------------------------------------------------------------------
# Tables for display
# --------------------------------------------------------------------------

def schedule_table(plan: list, old_plan: Optional[list] = None) -> list:
    """Rows for showing a schedule; marks moved and new tasks if old_plan."""
    old = {entry["task_id"]: entry for entry in (old_plan or [])}
    rows = []
    for entry in sorted(plan, key=lambda e: (e["start"], e["task_id"])):
        note = ""
        if old_plan is not None:
            before = old.get(entry["task_id"])
            if before is None:
                note = "new"
            elif before["start"] != entry["start"]:
                note = f"moved (was {fmt_clock(before['start'])})"
        rows.append({
            "Task": entry["task_id"],
            "Start": fmt_clock(entry["start"]),
            "End": fmt_clock(entry["end"]),
            "Minutes": entry["end"] - entry["start"],
            "Note": note,
        })
    return rows


def problem_tables(problem: Problem) -> tuple:
    """(fixed-event rows, task rows) describing a problem for display."""
    events = [
        {"Event": block.label or "fixed event",
         "From": fmt_clock(block.start), "To": fmt_clock(block.end)}
        for block in sorted(problem.blocks, key=lambda b: (b.start, b.end))
    ]
    tasks = [
        {"Task": task.id, "Minutes": task.duration,
         "Done by": fmt_clock(task.deadline) if task.deadline is not None else "",
         "Not before": (fmt_clock(task.earliest_start)
                        if task.earliest_start is not None else ""),
         "After": ", ".join(task.depends_on)}
        for task in problem.tasks
    ]
    return events, tasks
