# Project guide

## The idea in one paragraph

A schedule is easy to check and hard to build. This project uses that gap: a
**checker** decides exactly whether a schedule breaks any rule, so we can
measure how well different builders do: an LLM, an LLM that gets the
checker's feedback, a greedy heuristic, an exact solver, and a hybrid where
the LLM only translates and the solver schedules. The same idea is applied to
*repair*: when the day changes, how well can each method fix the schedule
while disturbing as little as possible?

## How the pieces connect

```
generator ──problem──> methods ──plan──> checker ──valid / violations──> CSV ──> analyze
                          │
                          ├─ solver / greedy (no LLM)
                          └─ llm.py ── prompts.py ── Gemini
                                 └─ parsing.py (reply -> plan)
hybrid:  nl.py (problem -> English) -> LLM -> translation.py (-> problem) -> solver
```

## Running the real experiment, step by step

1. **Check the setup:** `python -m scheduler.llm` (one real call, repeated to
   show the cache), then `python -m experiments.try_llm 3 hard`.
2. **Estimate the cost:**
   `python -m experiments.run_experiments all --seeds 20 --estimate`.
   With the defaults the worst case is 300 planning + 240 repair = 540
   logical requests before API retries. Real use can be lower: replies are cached, the first attempt of
   `llm_feedback` is shared with `llm_only`, and stuck loops stop early.
3. **Run in sessions that fit your daily quota** (look at your real limit in
   the AI Studio dashboard):
   ```powershell
   python -m experiments.run_experiments planning --seeds 20 --max-requests 250
   python -m experiments.run_experiments repair   --seeds 20 --max-requests 250
   ```
   If it stops ("reached the limit" or "API errors in a row"), run the same
   command again later. Nothing is lost and nothing is repeated. Add `--rpm 10`
   to space requests out if you see rate-limit errors.
4. **Look closely at failures:** `python -m experiments.show_history hard 1`
   replays a problem round by round from the cache.
5. **Summarize:** `python -m experiments.analyze` writes `results/summary.md`
   and graphs.
6. **More data:** raise `--seeds` (for example 40) and run again. Existing
   rows are kept; new seeds are added.

## Things worth checking in your results

- Does `llm_only` get worse as difficulty rises? Where does it start to fail?
- Of the LLM failures, how many are *format* problems and how many *planning*?
- Does feedback help, and how many rounds does it take? How often is the
  model "stuck" (repeats itself)?
- In the hybrid, how often is the translation exactly right, and when it is
  wrong, does the schedule still come out valid?
- In repair: do LLMs keep tasks in place, or reshuffle? Compare "excess moved"
  with `resolve_scratch`.
- Which kinds of change are hardest for the LLM?

## Changing things

- **Harder problems:** add a preset to `PRESETS` in `generator.py`
  (more tasks, higher `utilization`, smaller `deadline_slack`).
- **Another model:** change `GEMINI_MODEL` in `.env`. Cache entries are keyed by
  model/configuration and prompt, but CSV resume keys are only difficulty,
  seed and method. Always use a separate `--out-dir` for a new model or setup.
- **Different feedback:** edit `build_feedback_prompt` in `prompts.py`.
  Changing a prompt creates new cache entries, but existing CSV rows will
  still be skipped. Use a fresh `--out-dir` to preserve the previous experiment.

## Interpreting results

- A repair is **valid** if the checker accepts it. It is **proven minimal**
  only if search finishes and `optimality_proven` is true. A limit with no
  candidate leaves feasibility unknown, not infeasible. The repair experiment
  stops if it cannot prove the reference minimum, rather than storing a guess.
- The objective is the number of existing tasks whose start changes. Total
  minutes shifted is descriptive only, not a second optimization objective.
- Feedback has up to four attempts; one-shot methods have one. This experiment
  measures the combined feedback-and-retry workflow, not feedback in isolation.
- Shared cache hits reduce reported API requests and latency. Those figures
  are not independent per-method deployment costs.
- Methods share the same cases. Confidence interval overlap alone does not
  establish significance; a formal comparison needs to account for pairing.
- Disruption averages include only valid repairs. LLM and solver averages may
  refer to different subsets, so compare validity as well as disruption.

## Short offline demo

Use **Use presentation demo** in the app, load it, then add a fixed event from
14:00 to 15:00. Repair moves project to 16:00 while preserving homework at
13:00 and review at 15:00. Rebuilding from scratch moves two tasks. The input
is fixed for repeatability; the solver computes the repair normally. No model
call is made in this mode. Use Describe my day to demonstrate language input.

## Known behaviors

- `shrink_window` changes are rarer than the others in the repair experiment:
  shrinking an already full day usually makes it unsolvable, so another kind
  of change is used instead (the CSV records the kind actually used).
- A reply that lists a fixed event as a task counts as a format error
  (`unknown_task`), and also as a conflict with that event.
