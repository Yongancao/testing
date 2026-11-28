"""Replay one problem round by round and show what the model actually did.

    python -m experiments.show_history [preset] [seed]

    preset  easy | medium | hard (default hard)
    seed    problem seed (default 0)

This runs the llm_feedback method. If you already ran compare_methods on the
same problem, every reply is replayed from the cache, so it costs nothing and
shows exactly what happened. For each round it prints the problems the
checker found, and flags two things worth knowing about:

  * entries that are not tasks at all (for example, fixed events that the
    model listed in its schedule as if they were tasks)
  * a reply identical to the previous one (the model is stuck repeating
    itself, so another retry would be pointless)
"""

import sys

from scheduler.checker import check_plan
from scheduler.generator import generate_preset
from scheduler.llm import LLMConfigError, make_llm_from_env
from scheduler.methods import run_llm_feedback
from scheduler.parsing import parse_reply


def show(problem, llm, out=print) -> None:
    """Run llm_feedback on `problem` and describe each round via `out`."""
    run = run_llm_feedback(problem, llm)
    task_ids = set(problem.task_ids())
    event_labels = {block.label for block in problem.blocks if block.label}

    previous_reply = None
    for entry in run.history:
        out(f"--- round {entry['round']}: {entry['status']}")
        if entry["status"] == "error":
            out(f"    API error: {entry['error']}")
            continue

        reply = entry["reply"]
        if previous_reply is not None and reply.strip() == previous_reply.strip():
            out("    (identical to the previous reply: the model repeated itself)")
        previous_reply = reply

        parsed = parse_reply(reply)
        if not parsed.ok:
            for message in parsed.errors:
                out(f"    - {message}")
            continue

        extra = [e["task_id"] for e in parsed.plan if e["task_id"] not in task_ids]
        if extra:
            as_events = [name for name in extra if name in event_labels]
            out(f"    entries that are not tasks: {extra}")
            if as_events:
                out(f"    ...of which are fixed events: {as_events}")

        for message in check_plan(problem, parsed.plan).messages():
            out(f"    - {message}")

    out("")
    out(f"final: {run.status} after {run.rounds} round(s), "
        f"{run.api_requests} new API request(s)")


def main() -> int:
    preset = sys.argv[1] if len(sys.argv) > 1 else "hard"
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 0

    try:
        llm = make_llm_from_env()
    except LLMConfigError as error:
        print(f"Setup problem: {error}")
        return 1

    problem, _ = generate_preset(preset, seed)
    print(f"{preset} problem, seed {seed}\n")
    show(problem, llm)
    return 0


if __name__ == "__main__":
    sys.exit(main())
