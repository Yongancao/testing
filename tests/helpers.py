"""Shared helpers for tests."""

import json

from scheduler.problem import fmt_time


def translation_reply(problem) -> str:
    """The reply a perfect translator would give for `problem`."""
    tasks = []
    for task in problem.tasks:
        entry = {"id": task.id, "duration_minutes": task.duration}
        if task.deadline is not None:
            entry["deadline"] = fmt_time(task.deadline)
        if task.earliest_start is not None:
            entry["earliest_start"] = fmt_time(task.earliest_start)
        if task.depends_on:
            entry["depends_on"] = list(task.depends_on)
        tasks.append(entry)
    return json.dumps({
        "day_start": fmt_time(problem.day_start),
        "day_end": fmt_time(problem.day_end),
        "blocks": [
            {"label": block.label, "start": fmt_time(block.start),
             "end": fmt_time(block.end)}
            for block in problem.blocks
        ],
        "tasks": tasks,
    }, indent=2)
