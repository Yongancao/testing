"""Plain English -> structured Problem, the first half of the hybrid method.

The hybrid method uses an LLM to extract structured requirements from the
person's words, then a solver searches for a schedule. An independent checker
validates the resulting plan. Translation errors and search limits can still
prevent a valid result. This module holds the LLM-facing half:

    build_translation_prompt   asks the model to convert a description
    parse_problem_reply        turns its JSON reply into a Problem
    diff_problems              lists how a translated problem differs from
                               the true one (experiments only)

As with plans, the model works in 24-hour HH:MM times; they are converted
to minutes here. Fixed events are matched by their times, not their labels,
since a label is only a name.
"""

from __future__ import annotations

from typing import Any, Optional

from .parsing import extract_json, parse_clock
from .problem import Block, Problem, ProblemError, Task, fmt_time

TRANSLATION_FORMAT = """\
Reply with ONLY a JSON object, with no explanation, in exactly this format. Leave out "deadline", "earliest_start" and "depends_on" for a task that does not have them, and use "blocks": [] if there are no fixed events:
{
  "day_start": "08:00",
  "day_end": "18:00",
  "blocks": [{"label": "team_meeting", "start": "13:00", "end": "14:00"}],
  "tasks": [
    {"id": "write_report", "duration_minutes": 60, "deadline": "17:00", "earliest_start": "09:00", "depends_on": ["other_task_id"]}
  ]
}"""

TRANSLATION_RULES = """\
Rules:
- A task's id is its name in lowercase with spaces replaced by underscores (for example "write report" becomes write_report).
- All times use 24-hour HH:MM format. Convert AM/PM times (12:00 PM is 12:00, 1:30 PM is 13:30, 12:00 AM at the start of the day is 00:00).
- If the day continues past midnight, keep counting upward instead of starting over: "until midnight" is 24:00, 1:00 AM the next morning is 25:00, and 2:00 AM is 26:00.
- "deadline" is the time the task must be finished by. "earliest_start" is the time it cannot start before. "depends_on" lists the ids of tasks that must be finished before it starts.
- "duration_minutes" is the task's length in whole minutes. If the description does not say how long a task takes, set "duration_minutes" to null. Do not guess.
- Fixed events and appointments go in "blocks", never in "tasks"."""


MISSING_DURATION_PREFIX = "No duration was given for: "


def missing_durations(errors) -> list:
    """Names of tasks whose length was not stated, found in parse errors."""
    for message in errors:
        if message.startswith(MISSING_DURATION_PREFIX):
            names = message[len(MISSING_DURATION_PREFIX):].rstrip(".")
            return [name for name in names.split(", ") if name]
    return []


def build_translation_prompt(description: str) -> str:
    return (
        "You convert a person's description of their day into structured "
        "data for a scheduling program.\n\n"
        f'Description:\n"""\n{description}\n"""\n\n'
        f"{TRANSLATION_RULES}\n\n"
        f"{TRANSLATION_FORMAT}"
    )


PLACEHOLDER_MINUTES = 60   # stand-in length for a task whose length is unknown


def parse_problem_reply(text: Any) -> tuple:
    """Read a translation reply. Returns (Problem or None, errors).

    A task without a stated length is an error here (and is listed in the
    error text); see parse_problem_draft for the forgiving version.
    """
    problem, errors, _ = _parse(text, allow_missing=False)
    return problem, errors


def parse_problem_draft(text: Any) -> tuple:
    """Like parse_problem_reply, but tasks with no stated length are allowed.

    Those tasks get a placeholder length of 60 minutes and their ids are
    returned in the third value, so the caller can ask the person (or an
    estimator) for real lengths. Returns (Problem or None, errors, missing).
    """
    return _parse(text, allow_missing=True)


def _parse(text: Any, allow_missing: bool) -> tuple:
    try:
        data = extract_json(text)
    except ValueError as error:
        return None, (f"The reply could not be read: {error}.",), []
    if not isinstance(data, dict):
        return None, ("The reply must be a JSON object.",), []

    errors = []

    def clock(value: Any, where: str) -> Optional[int]:
        try:
            return parse_clock(value)
        except ValueError as problem:
            errors.append(f"{where}: {problem}.")
            return None

    day_start = clock(data.get("day_start"), "day_start")
    day_end = clock(data.get("day_end"), "day_end")

    blocks = []
    raw_blocks = data.get("blocks") or []
    if not isinstance(raw_blocks, list):
        errors.append("'blocks' must be a list.")
        raw_blocks = []
    for number, item in enumerate(raw_blocks, start=1):
        if not isinstance(item, dict):
            errors.append(f"Block {number} must be an object.")
            continue
        start = clock(item.get("start"), f"block {number} start")
        end = clock(item.get("end"), f"block {number} end")
        label = item.get("label")
        if start is not None and end is not None:
            blocks.append(Block(start, end, label if isinstance(label, str) else ""))

    tasks = []
    missing = []
    raw_tasks = data.get("tasks")
    if not isinstance(raw_tasks, list):
        errors.append("'tasks' must be a list.")
        raw_tasks = []
    for number, item in enumerate(raw_tasks, start=1):
        if not isinstance(item, dict):
            errors.append(f"Task {number} must be an object.")
            continue

        deadline = earliest = None
        if item.get("deadline") is not None:
            deadline = clock(item["deadline"], f"task {number} deadline")
        if item.get("earliest_start") is not None:
            earliest = clock(item["earliest_start"], f"task {number} earliest_start")

        duration = item.get("duration_minutes")
        if duration is None:
            name = item.get("id")
            missing.append(name if isinstance(name, str) else f"task {number}")
            if allow_missing:
                duration = PLACEHOLDER_MINUTES

        depends_on = item.get("depends_on") or []
        if not isinstance(depends_on, list) or not all(
            isinstance(name, str) for name in depends_on
        ):
            errors.append(f"Task {number}: 'depends_on' must be a list of ids.")
            depends_on = []

        tasks.append(Task(
            id=item.get("id"),
            duration=duration,
            deadline=deadline,
            earliest_start=earliest,
            depends_on=tuple(depends_on),
        ))

    if missing and not allow_missing:
        errors.append(MISSING_DURATION_PREFIX + ", ".join(missing) + ".")
    if errors:
        return None, tuple(errors), missing

    try:
        problem = Problem(day_start, day_end, tuple(tasks), tuple(blocks))
        return problem, (), missing
    except ProblemError as error:
        return None, (f"The described day is not valid: {error}.",), missing


def _show(minutes: Optional[int]) -> str:
    return "none" if minutes is None else fmt_time(minutes)


def diff_problems(expected: Problem, actual: Problem) -> list:
    """How `actual` differs from `expected`; an empty list means identical.

    Task ids, durations, deadlines, earliest starts and prerequisites must
    match exactly. Fixed events are compared by their times only.
    """
    differences = []

    if (expected.day_start, expected.day_end) != (actual.day_start, actual.day_end):
        differences.append(
            f"available hours: expected {fmt_time(expected.day_start)}-"
            f"{fmt_time(expected.day_end)}, got {fmt_time(actual.day_start)}-"
            f"{fmt_time(actual.day_end)}"
        )

    wanted = {task.id: task for task in expected.tasks}
    found = {task.id: task for task in actual.tasks}
    for task_id in sorted(wanted.keys() - found.keys()):
        differences.append(f"missing task '{task_id}'")
    for task_id in sorted(found.keys() - wanted.keys()):
        differences.append(f"extra task '{task_id}'")

    for task_id in sorted(wanted.keys() & found.keys()):
        want, got = wanted[task_id], found[task_id]
        if want.duration != got.duration:
            differences.append(
                f"task '{task_id}' duration: expected {want.duration}, "
                f"got {got.duration}"
            )
        for field in ("deadline", "earliest_start"):
            if getattr(want, field) != getattr(got, field):
                differences.append(
                    f"task '{task_id}' {field}: expected "
                    f"{_show(getattr(want, field))}, got "
                    f"{_show(getattr(got, field))}"
                )
        if set(want.depends_on) != set(got.depends_on):
            differences.append(
                f"task '{task_id}' prerequisites: expected "
                f"{sorted(want.depends_on)}, got {sorted(got.depends_on)}"
            )

    wanted_blocks = sorted((block.start, block.end) for block in expected.blocks)
    found_blocks = sorted((block.start, block.end) for block in actual.blocks)
    if wanted_blocks != found_blocks:
        differences.append(
            "fixed events differ: expected "
            f"{[(fmt_time(a), fmt_time(b)) for a, b in wanted_blocks]}, got "
            f"{[(fmt_time(a), fmt_time(b)) for a, b in found_blocks]}"
        )
    return differences
