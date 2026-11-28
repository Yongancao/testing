# Schedule Repair Assistant

Can an LLM be trusted to build a valid daily schedule, and to *repair* it when
the day changes? This project builds the tools to find out, and a small
assistant that combines the best of both worlds: the LLM understands your
words, an exact solver builds the schedule, and an independent checker
verifies every rule.

## What it does

**Planning experiment**: the same generated problems are given to five methods,
all judged by one independent checker.

| Method | Idea |
|---|---|
| `solver` | Exact state-space search (no LLM) |
| `greedy` | Earliest-deadline-first heuristic, no backtracking (no LLM) |
| `llm_only` | Ask the model once |
| `llm_feedback` | Show the model the checker's complaints and let it retry |
| `hybrid` | The model turns plain English into a structured problem; the solver schedules it |

**Repair experiment**: a schedule exists, then something changes (new
meeting, new task, longer task, shorter day, tighter deadline).

| Method | Idea |
|---|---|
| `repair_min_change` | Exact search for the valid plan that moves the fewest tasks |
| `resolve_scratch` | Ignore the old schedule and solve again |
| `repair_llm` | Ask the model to fix the schedule |
| `repair_llm_feedback` | The same, with checker feedback on retries |

**Demo app** (Streamlit):
- Describe your day in plain English and get a verified schedule. If a task has
  no length, the AI suggests one that fits your free time and you confirm or
  edit it.
- Tell it what changed (new event, new task, longer task, tighter deadline,
  new hours, a removed task, a cancelled event), or edit several things at once.
  It repairs the schedule moving as few tasks as possible.
- If a change leaves no valid schedule, it offers ways to make the day fit:
  extend the day, shorten the task, or remove a task.
- Undo any change, and export the schedule to a calendar (.ics) or CSV file.
- The look adapts to Streamlit's light and dark modes.

## Setup

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Put your Gemini key in `.env` (copy `.env.example`). Everything except the
LLM methods and the "Describe my day" mode of the app works without a key.

## Run it

```powershell
python -m unittest                        # all tests (about a minute)
python demo.py                            # generate -> solve -> change -> repair
python -m scheduler.llm                   # check your key and model work
python -m experiments.try_llm 3 hard      # one real LLM attempt, explained
python -m streamlit run app.py            # the demo app
```

### Writing a description for the app

Plain English is fine; there is no fixed layout. It must say **your available
hours**. Task lengths, fixed events, deadlines, "not before" times and "after
X" rules are optional. A day may run past midnight ("from 12pm to 2am" works).
If a task has no length, the AI suggests one that fits your free time (shown in
an editable table before anything is scheduled). Check the "What I understood"
table, since the language model can misread a description.

### Running the real experiments (free-tier friendly)

```powershell
python -m experiments.run_experiments all --seeds 20 --estimate   # how many requests?
python -m experiments.run_experiments planning --seeds 20 --max-requests 400
python -m experiments.run_experiments repair   --seeds 20 --max-requests 400
python -m experiments.analyze                                      # tables + graphs
```

Results go to `results/planning.csv` and `results/repair.csv`; the analysis
writes `results/summary.md` and PNG graphs. Runs **resume** automatically:
re-run the same command (for example the next day) and finished rows are
skipped. LLM replies are cached in `cache/`, so repeating a call costs nothing.
See `docs/PROJECT_GUIDE.md` for details and `docs/REPORT_OUTLINE.md` for the
write-up.

## Project layout

```
scheduler/
  problem.py      data format (Problem, Task, Block), plan helpers
  checker.py      check_plan(): every violation, in plain English
  solver.py       solve() and repair(): exact search
  generator.py    random solvable problems (easy/medium/hard) and changes
  baselines.py    greedy earliest-deadline-first heuristic
  llm.py          Gemini client: retries, rate spacing, disk cache, fake for tests
  prompts.py      planning, feedback and repair prompts
  parsing.py      LLM reply -> plan
  nl.py           problem -> plain-English description
  translation.py  plain English -> problem (prompt, parser, comparison)
  estimation.py   suggest lengths for tasks that have none, fit them to free time
  methods.py      all planning and repair methods, one result format
  viz.py          timeline drawing
  export.py       calendar (.ics) and CSV export
  theme.py        CSS, banner and step indicator for the app
  assistant.py    logic behind the app: changes, edits, fix suggestions (no UI code)
experiments/
  run_experiments.py   planning + repair experiments, CSV, resume, budgets
  analyze.py           tables, confidence intervals, graphs, summary.md
  try_llm.py, compare_methods.py, show_history.py   small live tools
tests/            unit tests, brute-force verification, app smoke test
app.py            Streamlit demo
demo.py           end-to-end tour of the core
docs/             project guide, report outline, commit guide
```

## Design decisions

- **Time** is an integer number of minutes after midnight inside the code; the
  LLM sees and writes 24-hour `HH:MM`, which is how people reason about a day.
- **One person, one day.** Tasks are continuous blocks of exactly their
  duration. Fixed events cannot be overlapped. Constraints are hard:
  availability window, fixed events, deadlines, earliest starts, prerequisites.
- **The checker is the ground truth**, written independently of the solver.
  Its messages are also the feedback given to the LLM.
- **Solvable by construction.** Each generated problem starts from a hidden
  valid schedule, so a failure is always the method's fault. Changes must
  break the old plan and keep the day solvable.
- **Fair comparisons.** `llm_feedback` starts with exactly the `llm_only`
  prompt (one shared cached request). The feedback loop stops early if the
  model repeats itself. Fixed seeds make every run reproducible.
- **Repair objective:** the fewest tasks whose start time changes (exact).
  Total minutes shifted is also reported but not optimized.
- **Solver:** depth-first search over task sequences with left-shift
  placement, dominance pruning, and branch and bound. Fast for the sizes used.
- **Failure types** are split into *format* (unreadable reply, invented task
  names) and *planning* (broken rules), so analysis can tell "did not follow
  the instructions" from "could not plan".

## Verification

- `tests/test_solver.py` compares the solver with exhaustive search on small
  problems: feasibility must agree, and repair must move exactly the minimum
  number of tasks (60 cases, feasible and infeasible).
- Every LLM-dependent path is tested with a scripted fake model, so the logic
  is verified without network access. **No results from the real Gemini model
  are included**: you produce them by running the experiments.
- `tests/test_app_smoke.py` runs `app.py` against a stand-in for Streamlit to
  catch Python errors in every branch. It cannot judge how the page looks.

### Facts you can reproduce without any API key

```powershell
python -m experiments.run_experiments planning --methods solver greedy --seeds 40
python -m experiments.analyze
```

| Difficulty | `solver` valid | `greedy` valid (40 problems) |
|---|---|---|
| easy | 100% | 95% |
| medium | 100% | 78% |
| hard | 100% | 32% |

The hard problems genuinely need look-ahead: the naive heuristic fails on
about two thirds of them.

## Limitations

- Synthetic problems from a fixed generator, one person, one stretch of
  at most 48 hours (a day may run past midnight, up to 48:00).
- One LLM (Gemini free tier); results may differ for other models.
- The solver is exact but exponential: fine up to about 18 tasks.
- Plain-English descriptions are generated from templates, so they are less
  varied than real human requests.

## AI assistance

This project was built for a university AI course with help from Claude
(Anthropic), as permitted by the course policy. The code was reviewed and
tested by the author. *(Edit this note to describe your own contribution.)*
