"""Describe a problem the way a person would, in plain English.

The hybrid method (LLM + solver) starts from text, not from structured data,
so the experiment needs realistic text whose correct translation is known.
This module writes it from a Problem.

It deliberately makes translation non-trivial, like real requests are:
    * times use 12-hour AM/PM ("1:30 PM"), but the structured format is 24-hour
    * durations are words ("1 hour 30 minutes")
    * task names are plain words ("write report"), the structured id is
      "write_report"
    * phrasing varies from sentence to sentence

The wording is chosen with a random generator seeded from the problem itself,
so the same problem always gives the same text (which keeps the LLM cache
valid) while different problems read differently.
"""

from __future__ import annotations

import hashlib
import json
import random

from .problem import Problem


def fmt_12h(minutes: int) -> str:
    """Minutes after midnight -> '1:30 PM' (0 and 1440 -> 'midnight')."""
    if minutes > 1440:                       # after midnight, next day
        return f"{fmt_12h(minutes - 1440)} the next day"
    if minutes in (0, 1440):
        return "midnight"
    hours, mins = divmod(minutes, 60)
    suffix = "AM" if hours < 12 else "PM"
    return f"{hours % 12 or 12}:{mins:02d} {suffix}"


def fmt_duration(minutes: int) -> str:
    """90 -> '1 hour 30 minutes'."""
    hours, mins = divmod(minutes, 60)
    parts = []
    if hours:
        parts.append(f"{hours} hour" + ("" if hours == 1 else "s"))
    if mins:
        parts.append(f"{mins} minute" + ("" if mins == 1 else "s"))
    return " ".join(parts)


def spoken_name(identifier: str) -> str:
    """'write_report' -> 'write report'."""
    return identifier.replace("_", " ")


def _join(names: list) -> str:
    names = [spoken_name(name) for name in names]
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + " and " + names[-1]


def _seed_for(problem: Problem) -> int:
    text = json.dumps(problem.to_dict(), sort_keys=True)
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:8], 16)


def describe_problem(problem: Problem) -> str:
    """The problem as a short paragraph-and-list of plain English."""
    rng = random.Random(_seed_for(problem))
    start, end = fmt_12h(problem.day_start), fmt_12h(problem.day_end)

    lines = [rng.choice([
        f"I'm available from {start} until {end}.",
        f"My day runs from {start} to {end}, and I can only work on things "
        "inside that window.",
    ])]

    for block in sorted(problem.blocks, key=lambda b: (b.start, b.end)):
        name = spoken_name(block.label) if block.label else "a fixed commitment"
        first, last = fmt_12h(block.start), fmt_12h(block.end)
        lines.append(rng.choice([
            f"I have {name} from {first} to {last}, so I can't work on "
            "anything then.",
            f"{name.capitalize()} is booked from {first} to {last}.",
            f"Between {first} and {last} I'm busy with {name}.",
        ]))

    lines.append("Things I need to get done:")
    for task in problem.tasks:
        sentence = f"- {spoken_name(task.id)} takes {fmt_duration(task.duration)}"
        if task.deadline is not None:
            sentence += rng.choice([
                f", and it must be finished by {fmt_12h(task.deadline)}",
                f", and I need it done by {fmt_12h(task.deadline)}",
            ])
        if task.earliest_start is not None:
            sentence += (
                f", but it can't start before {fmt_12h(task.earliest_start)}"
            )
        if task.depends_on:
            sentence += rng.choice([
                " and it can only begin after I've finished "
                f"{_join(list(task.depends_on))}",
                f" and it has to come after {_join(list(task.depends_on))}",
            ])
        lines.append(sentence + ".")

    return "\n".join(lines)
