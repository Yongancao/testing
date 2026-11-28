"""Run every method on a few generated problems: a small live experiment.

    python -m experiments.compare_methods [preset] [first_seed] [count]

    preset      easy | medium | hard (default hard)
    first_seed  first problem seed (default 0)
    count       how many problems (default 3)

Each problem uses at most 4 real API requests (the llm_only attempt is
shared with the first attempt of llm_feedback through the cache), so the
default of 3 problems costs about 12 requests at most.
"""

import sys

from scheduler.generator import generate_preset
from scheduler.llm import LLMConfigError, make_llm_from_env
from scheduler.methods import ALL_METHODS, run_method


def describe(violations: dict) -> str:
    if not violations:
        return "-"
    return ", ".join(f"{name} x{count}" for name, count in violations.items())


def main() -> int:
    preset = sys.argv[1] if len(sys.argv) > 1 else "hard"
    first_seed = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    count = int(sys.argv[3]) if len(sys.argv) > 3 else 3

    try:
        llm = make_llm_from_env()
    except LLMConfigError as error:
        print(f"Setup problem: {error}")
        return 1

    print(f"{count} {preset} problems, seeds {first_seed}-{first_seed + count - 1}\n")
    print(f"{'seed':>4}  {'method':<13} {'status':<10} {'rounds':>6} "
          f"{'requests':>8}  violations")

    valid = {method: 0 for method in ALL_METHODS}
    for seed in range(first_seed, first_seed + count):
        problem, _ = generate_preset(preset, seed)
        for method in ALL_METHODS:
            run = run_method(method, problem, llm)
            valid[method] += run.valid
            print(f"{seed:>4}  {method:<13} {run.status:<10} {run.rounds:>6} "
                  f"{run.api_requests:>8}  {describe(run.violations)}")
            if run.error:
                print(f"      error: {run.error}")
        print()

    print("Valid schedules out of", count)
    for method in ALL_METHODS:
        print(f"  {method:<13} {valid[method]}/{count}")
    print("\nAPI usage this run:", llm.stats)
    return 0


if __name__ == "__main__":
    sys.exit(main())
