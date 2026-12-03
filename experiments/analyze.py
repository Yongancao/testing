"""Turn the result CSVs into tables, graphs and a markdown summary.

    python -m experiments.analyze                  (reads results/*.csv)
    python -m experiments.analyze --results-dir results

Writes into the same folder:
    summary.md              all tables, ready to paste into a report
    planning_valid.png      valid-schedule rate by difficulty and method
    feedback_curve.png      does feedback help? valid rate after each round
    repair_quality.png      repair: valid rate and extra tasks moved

All numbers come straight from the CSV files. Rates carry a 95% Wilson
confidence interval, because with a few dozen problems per cell a plain
percentage can mislead: 8/10 and 80/100 are both "80%", but the first says
far less.

The calculations use only the standard library and are separate from the
plotting, so they can be tested without a display.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import Counter
from pathlib import Path
from typing import Optional

PRESET_ORDER = ["easy", "medium", "hard"]
PLANNING_ORDER = ["solver", "greedy", "llm_only", "llm_feedback", "hybrid"]
REPAIR_ORDER = ["repair_min_change", "resolve_scratch", "repair_llm",
                "repair_llm_feedback"]
KIND_ORDER = ["new_block", "add_task", "extend_task", "shrink_window",
              "tighten_deadline"]


# --------------------------------------------------------------------------
# Loading and small helpers
# --------------------------------------------------------------------------

def load_csv(path) -> list:
    """Rows of a results file, without the ones that ended in an API error."""
    with open(path, newline="", encoding="utf-8") as handle:
        return [row for row in csv.DictReader(handle) if row["status"] != "error"]


def wilson_interval(successes: int, n: int, z: float = 1.96) -> tuple:
    """95% confidence interval for a rate (Wilson score interval)."""
    if n == 0:
        return (0.0, 0.0)
    p = successes / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return (max(0.0, centre - margin), min(1.0, centre + margin))


def _mean(values: list) -> Optional[float]:
    return sum(values) / len(values) if values else None


def _ordered(values, order: list) -> list:
    present = set(values)
    return [v for v in order if v in present] + sorted(present - set(order))


def _rate(rows: list, predicate) -> dict:
    n = len(rows)
    k = sum(1 for row in rows if predicate(row))
    low, high = wilson_interval(k, n)
    return {"n": n, "k": k, "rate": k / n if n else 0.0,
            "ci_low": low, "ci_high": high}


def _is_valid(row: dict) -> bool:
    return row["valid"] == "1"


# --------------------------------------------------------------------------
# Planning experiment
# --------------------------------------------------------------------------

def planning_summary(rows: list) -> list:
    """One dict per (preset, method): valid rate and effort."""
    summary = []
    for preset in _ordered([r["preset"] for r in rows], PRESET_ORDER):
        for method in _ordered([r["method"] for r in rows], PLANNING_ORDER):
            chosen = [r for r in rows
                      if r["preset"] == preset and r["method"] == method]
            if not chosen:
                continue
            entry = {"preset": preset, "method": method}
            entry.update(_rate(chosen, _is_valid))
            entry["mean_rounds"] = _mean([int(r["rounds"]) for r in chosen])
            entry["mean_requests"] = _mean([int(r["api_requests"]) for r in chosen])
            entry["stuck"] = sum(int(r["stuck"]) for r in chosen)
            entry["format_only"] = sum(r["failure_kind"] == "format" for r in chosen)
            entry["planning_errors"] = sum(r["failure_kind"] == "planning" for r in chosen)
            summary.append(entry)
    return summary


def feedback_curve(rows: list) -> dict:
    """preset -> [(round, share of problems valid by that round), ...]

    A problem counts as valid at round r if any of its first r attempts was
    valid. Problems whose loop stopped early without success stay invalid.
    """
    chosen = [r for r in rows if r["method"] == "llm_feedback"]
    if not chosen:
        return {}
    statuses = {id(r): json.loads(r["round_statuses"]) for r in chosen}
    last_round = max(len(s) for s in statuses.values())

    curves = {}
    for preset in _ordered([r["preset"] for r in chosen], PRESET_ORDER):
        group = [r for r in chosen if r["preset"] == preset]
        curves[preset] = [
            (round_number,
             sum("valid" in statuses[id(r)][:round_number] for r in group) / len(group))
            for round_number in range(1, last_round + 1)
        ]
    return curves


def violation_breakdown(rows: list) -> dict:
    """method -> Counter(violation type -> number of failed runs with it)."""
    result = {}
    for method in ("llm_only", "llm_feedback", "hybrid", "greedy"):
        counter = Counter()
        failed = [r for r in rows if r["method"] == method and r["status"] == "invalid"]
        for row in failed:
            for name in json.loads(row["violations"]):
                counter[name] += 1
        if failed:
            result[method] = counter
    return result


def hybrid_summary(rows: list) -> list:
    """Translation accuracy, and how it relates to schedule validity."""
    summary = []
    for preset in _ordered([r["preset"] for r in rows], PRESET_ORDER):
        chosen = [r for r in rows
                  if r["preset"] == preset and r["method"] == "hybrid"]
        if not chosen:
            continue
        correct = [r for r in chosen if r["translation_correct"] == "1"]
        wrong = [r for r in chosen if r["translation_correct"] == "0"]
        summary.append({
            "preset": preset,
            "n": len(chosen),
            "translation_correct": len(correct),
            "valid_when_correct": sum(_is_valid(r) for r in correct),
            "n_wrong": len(wrong),
            "valid_when_wrong": sum(_is_valid(r) for r in wrong),
        })
    return summary


# --------------------------------------------------------------------------
# Repair experiment
# --------------------------------------------------------------------------

def repair_summary(rows: list) -> list:
    """One dict per (preset, method). Moved / excess / shift are averaged
    over the valid repairs only, since an invalid plan has no fair count."""
    summary = []
    for preset in _ordered([r["preset"] for r in rows], PRESET_ORDER):
        for method in _ordered([r["method"] for r in rows], REPAIR_ORDER):
            chosen = [r for r in rows
                      if r["preset"] == preset and r["method"] == method]
            if not chosen:
                continue
            valid = [r for r in chosen if _is_valid(r)]
            entry = {"preset": preset, "method": method}
            entry.update(_rate(chosen, _is_valid))
            entry["mean_moved"] = _mean([int(r["moved"]) for r in valid])
            entry["mean_excess"] = _mean([int(r["excess_moved"]) for r in valid])
            entry["mean_shift"] = _mean([int(r["shift"]) for r in valid])
            entry["stuck"] = sum(int(r["stuck"]) for r in chosen)
            summary.append(entry)
    return summary


def repair_by_change(rows: list) -> list:
    """Valid rate per change kind and method (LLM repair methods)."""
    summary = []
    llm_rows = [r for r in rows if r["method"].startswith("repair_llm")]
    for kind in _ordered([r["change_kind"] for r in llm_rows], KIND_ORDER):
        for method in _ordered([r["method"] for r in llm_rows], REPAIR_ORDER):
            chosen = [r for r in llm_rows
                      if r["change_kind"] == kind and r["method"] == method]
            if chosen:
                entry = {"change_kind": kind, "method": method}
                entry.update(_rate(chosen, _is_valid))
                summary.append(entry)
    return summary


# --------------------------------------------------------------------------
# Markdown report
# --------------------------------------------------------------------------

def _pct(value: Optional[float]) -> str:
    return "-" if value is None else f"{100 * value:.0f}%"


def _num(value: Optional[float], digits: int = 1) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def _cell_rate(entry: dict) -> str:
    return (f"{_pct(entry['rate'])} ({entry['k']}/{entry['n']}) "
            f"[{_pct(entry['ci_low'])}-{_pct(entry['ci_high'])}]")


def _table(headers: list, rows: list) -> str:
    lines = ["| " + " | ".join(headers) + " |",
             "|" + "|".join("---" for _ in headers) + "|"]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return "\n".join(lines)


def build_report(planning_rows: Optional[list], repair_rows: Optional[list]) -> str:
    parts = ["# Results summary", "",
             "Rates show the share of valid schedules, with the count and a "
             "95% Wilson confidence interval in brackets.", ""]

    if planning_rows:
        parts += ["## Planning: how often is the schedule valid?", "",
                  _table(
                      ["Difficulty", "Method", "Valid", "Mean rounds", "Mean API requests"],
                      [[e["preset"], e["method"], _cell_rate(e),
                        _num(e["mean_rounds"]), _num(e["mean_requests"], 2)]
                       for e in planning_summary(planning_rows)]),
                  ""]

        failing = [e for e in planning_summary(planning_rows)
                   if e["method"] in ("llm_only", "llm_feedback", "hybrid", "greedy")]
        parts += ["## Planning: what kind of failure?", "",
                  "Format failures are unreadable replies or invented task names. "
                  "Planning failures are broken rules (overlaps, missed deadlines, "
                  "fixed events, prerequisites).", "",
                  _table(["Difficulty", "Method", "Invalid", "Format only",
                          "Planning", "Stopped as stuck"],
                         [[e["preset"], e["method"], e["n"] - e["k"],
                           e["format_only"], e["planning_errors"], e["stuck"]]
                          for e in failing]),
                  ""]

        breakdown = violation_breakdown(planning_rows)
        if breakdown:
            parts += ["Most common violations (number of failed runs containing each):", ""]
            for method, counter in breakdown.items():
                top = ", ".join(f"{name} ({count})"
                                for name, count in counter.most_common(6))
                parts.append(f"- **{method}**: {top}")
            parts.append("")

        curves = feedback_curve(planning_rows)
        if curves:
            rounds = [r for r, _ in next(iter(curves.values()))]
            parts += ["## Does checker feedback help?", "",
                      "Share of problems solved by each round "
                      "(round 1 is the same as `llm_only`).", "",
                      _table(["Difficulty"] + [f"Round {r}" for r in rounds],
                             [[preset] + [_pct(rate) for _, rate in curve]
                              for preset, curve in curves.items()]),
                  ""]

        hybrid = hybrid_summary(planning_rows)
        if hybrid:
            parts += ["## Hybrid: was the translation right?", "",
                      _table(["Difficulty", "Problems", "Translation exactly right",
                              "Valid when right", "Valid when wrong"],
                             [[h["preset"], h["n"],
                               f"{h['translation_correct']}/{h['n']}",
                               f"{h['valid_when_correct']}/{h['translation_correct']}",
                               f"{h['valid_when_wrong']}/{h['n_wrong']}"]
                              for h in hybrid]),
                      ""]

    if repair_rows:
        parts += ["## Repair: validity and disruption", "",
                  "Excess moved = tasks moved beyond the minimum possible "
                  "(0 is optimal). Moved, excess and shift are averaged over "
                  "valid repairs only.", "",
                  _table(["Difficulty", "Method", "Valid", "Mean moved",
                          "Mean excess moved", "Mean shift (min)"],
                         [[e["preset"], e["method"], _cell_rate(e),
                           _num(e["mean_moved"]), _num(e["mean_excess"]),
                           _num(e["mean_shift"], 0)]
                          for e in repair_summary(repair_rows)]),
                  ""]

        by_change = repair_by_change(repair_rows)
        if by_change:
            parts += ["## Repair: by kind of change (LLM methods)", "",
                      _table(["Change", "Method", "Valid"],
                             [[e["change_kind"], e["method"], _cell_rate(e)]
                              for e in by_change]),
                      ""]

    if not planning_rows and not repair_rows:
        parts.append("No results found. Run `python -m experiments.run_experiments` first.")

    parts += ["## Notes", "",
              "- Every schedule is judged by the same independent checker.",
              "- `llm_feedback` shares its first attempt with `llm_only`.",
              "- Problems are generated from fixed seeds, so runs are reproducible.",
              "- Confidence intervals describe uncertainty in each rate; their "
              "overlap is not a significance test. Methods use the same cases, "
              "so a formal comparison should account for pairing.",
              "- Feedback methods get up to four attempts versus one for the "
              "single-shot methods. These results do not isolate feedback from "
              "the benefit of extra attempts.",
              "- API requests reflect shared cache use, not independent method "
              "costs; cached replies contribute zero API waiting time.",
              "- Repair averages use valid repairs only; methods that fail on "
              "different cases therefore have different averaging subsets.",
              ""]
    return "\n".join(parts)


# --------------------------------------------------------------------------
# Graphs (matplotlib is only needed from here down)
# --------------------------------------------------------------------------

def _grouped_bars(ax, groups: list, series: list, values: dict, errors: dict = None):
    """values[(group, series)] -> height; errors[...] -> (low, high) or None."""
    width = 0.8 / max(len(series), 1)
    for index, name in enumerate(series):
        xs, heights, lows, highs = [], [], [], []
        for position, group in enumerate(groups):
            if (group, name) not in values or values[(group, name)] is None:
                continue
            xs.append(position + (index - (len(series) - 1) / 2) * width)
            heights.append(values[(group, name)])
            if errors and errors.get((group, name)):
                low, high = errors[(group, name)]
                lows.append(max(0.0, values[(group, name)] - low))
                highs.append(max(0.0, high - values[(group, name)]))
        yerr = [lows, highs] if lows else None
        ax.bar(xs, heights, width * 0.95, label=name, yerr=yerr, capsize=2)
    ax.set_xticks(range(len(groups)))
    ax.set_xticklabels(groups)


def plot_planning(rows: list, path) -> None:
    from matplotlib.figure import Figure
    summary = planning_summary(rows)
    presets = _ordered([e["preset"] for e in summary], PRESET_ORDER)
    methods = _ordered([e["method"] for e in summary], PLANNING_ORDER)
    values = {(e["preset"], e["method"]): e["rate"] for e in summary}
    errors = {(e["preset"], e["method"]): (e["ci_low"], e["ci_high"]) for e in summary}

    fig = Figure(figsize=(9, 4.5))
    ax = fig.subplots()
    _grouped_bars(ax, presets, methods, values, errors)
    ax.set_ylim(0, 1.05)
    ax.set_ylabel("Share of valid schedules")
    ax.set_xlabel("Problem difficulty")
    ax.set_title("Planning: how often is the schedule valid? (95% interval)")
    ax.legend(loc="lower left", fontsize=8, ncol=2)
    fig.savefig(path, dpi=150, bbox_inches="tight")


def plot_feedback_curve(rows: list, path) -> None:
    from matplotlib.figure import Figure
    curves = feedback_curve(rows)
    fig = Figure(figsize=(6.5, 4.2))
    ax = fig.subplots()
    for preset, curve in curves.items():
        ax.plot([r for r, _ in curve], [v for _, v in curve], marker="o", label=preset)
    last = max((len(c) for c in curves.values()), default=1)
    ax.set_xticks(range(1, last + 1))
    ax.set_ylim(0, 1.05)
    ax.set_xlabel("Attempt (1 = first answer, no feedback)")
    ax.set_ylabel("Share of problems solved so far")
    ax.set_title("Does checker feedback help?")
    ax.legend(title="Difficulty")
    fig.savefig(path, dpi=150, bbox_inches="tight")


def plot_repair(rows: list, path) -> None:
    from matplotlib.figure import Figure
    summary = repair_summary(rows)
    presets = _ordered([e["preset"] for e in summary], PRESET_ORDER)
    methods = _ordered([e["method"] for e in summary], REPAIR_ORDER)

    fig = Figure(figsize=(11, 4.2))
    left, right = fig.subplots(1, 2)
    _grouped_bars(
        left, presets, methods,
        {(e["preset"], e["method"]): e["rate"] for e in summary},
        {(e["preset"], e["method"]): (e["ci_low"], e["ci_high"]) for e in summary},
    )
    left.set_ylim(0, 1.05)
    left.set_ylabel("Share of valid repairs")
    left.set_title("Repair: valid schedules")
    left.legend(fontsize=7, loc="lower left")

    _grouped_bars(
        right, presets, methods,
        {(e["preset"], e["method"]): e["mean_excess"] for e in summary},
    )
    right.set_ylabel("Extra tasks moved (0 = optimal)")
    right.set_title("Repair: disruption beyond the minimum (valid repairs)")
    fig.savefig(path, dpi=150, bbox_inches="tight")


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Summarize experiment results.")
    parser.add_argument("--results-dir", default="results")
    args = parser.parse_args(argv)

    folder = Path(args.results_dir)
    planning_path, repair_path = folder / "planning.csv", folder / "repair.csv"
    planning = load_csv(planning_path) if planning_path.exists() else None
    repair = load_csv(repair_path) if repair_path.exists() else None

    report = build_report(planning, repair)
    print(report)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "summary.md").write_text(report, encoding="utf-8")
    written = ["summary.md"]

    if planning:
        plot_planning(planning, folder / "planning_valid.png")
        written.append("planning_valid.png")
        if feedback_curve(planning):            # only if llm_feedback was run
            plot_feedback_curve(planning, folder / "feedback_curve.png")
            written.append("feedback_curve.png")
    if repair:
        plot_repair(repair, folder / "repair_quality.png")
        written.append("repair_quality.png")

    print(f"\nWrote to {folder}/: " + ", ".join(written))
    return 0


if __name__ == "__main__":
    sys.exit(main())
