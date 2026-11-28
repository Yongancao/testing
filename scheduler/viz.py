"""Timeline drawing for schedules (used by the demo app and by reports).

`timeline_figure` returns a matplotlib Figure: one row per fixed event and per
task, drawn against the clock. When an `old_plan` is given, tasks that moved
are highlighted and their previous position is shown as a hatched outline,
so a repair is visible at a glance.
"""

from __future__ import annotations

from typing import Optional

from .problem import Problem, fmt_time, sort_plan

COLORS = {
    "event": "#9d9d9d",   # fixed events
    "task": "#4c78a8",    # unchanged tasks
    "moved": "#f58518",   # tasks that moved after a change
    "new": "#54a24b",     # tasks that did not exist before the change
}


def _tick_label(minutes: int) -> str:
    """Clock label; times after midnight get a '+1' (26:00 -> '02:00+1')."""
    if minutes > 1440:
        return fmt_time(minutes - 1440) + "+1"
    return fmt_time(minutes)


def timeline_figure(
    problem: Problem,
    plan: list,
    old_plan: Optional[list] = None,
    title: str = "",
):
    from matplotlib.figure import Figure
    from matplotlib.patches import Patch

    entries = sort_plan(plan)
    old = {entry["task_id"]: entry for entry in (old_plan or [])}
    events = sorted(problem.blocks, key=lambda b: (b.start, b.end))

    row_count = len(events) + len(entries)
    figure = Figure(figsize=(9, max(2.4, 0.42 * row_count + 1.3)))
    ax = figure.subplots()

    low = min([problem.day_start] + [e["start"] for e in entries])
    high = max([problem.day_end] + [e["end"] for e in entries])
    ax.axvspan(problem.day_start, problem.day_end, color="#f2f2f2", zorder=0)

    labels = []
    row = 0
    for block in events:
        ax.broken_barh([(block.start, block.end - block.start)], (row - 0.4, 0.8),
                       facecolors=COLORS["event"])
        labels.append(block.label or "fixed event")
        row += 1

    for entry in entries:
        task_id = entry["task_id"]
        color = COLORS["task"]
        if old_plan is not None:
            if task_id not in old:
                color = COLORS["new"]
            elif old[task_id]["start"] != entry["start"]:
                color = COLORS["moved"]
                before = old[task_id]
                ax.broken_barh(
                    [(before["start"], before["end"] - before["start"])],
                    (row - 0.4, 0.8), facecolors="none",
                    edgecolors="#666666", hatch="///", linewidth=0.8,
                )
        ax.broken_barh([(entry["start"], entry["end"] - entry["start"])],
                       (row - 0.4, 0.8), facecolors=color)
        labels.append(task_id)
        row += 1

    ticks = list(range((low // 60) * 60, high + 1, 60))
    ax.set_xticks(ticks)
    ax.set_xticklabels([_tick_label(t) for t in ticks], fontsize=8)
    ax.set_xlim(low - 10, high + 10)
    ax.set_yticks(range(row_count))
    ax.set_yticklabels(labels, fontsize=9)
    ax.set_ylim(max(row_count, 1) - 0.5, -0.5)   # first row at the top
    ax.grid(axis="x", linewidth=0.4, alpha=0.6)
    if title:
        ax.set_title(title)

    legend = [Patch(color=COLORS["event"], label="fixed event"),
              Patch(color=COLORS["task"], label="task")]
    if old_plan is not None:
        legend += [Patch(color=COLORS["moved"], label="moved"),
                   Patch(color=COLORS["new"], label="new"),
                   Patch(facecolor="none", edgecolor="#666666", hatch="///",
                         label="previous time")]
    ax.legend(handles=legend, loc="upper center", ncol=len(legend), fontsize=8,
              bbox_to_anchor=(0.5, -0.08), frameon=False)
    figure.tight_layout()
    return figure
