# AI Day Scheduling Assistant

This project investigates how language models, checker feedback, and search
compare at building valid schedules. A second experiment measures how well
they repair a schedule when requirements change. The interactive app uses
Gemini to extract requirements from a description, a search-based solver to
build or repair the schedule, and an independent checker to validate it
against the structured requirements.

## What it does

**Planning experiment**: the same generated problems are given to five methods,
all judged by one independent checker.

| Method | Idea |
|---|---|
| `solver` | State-space search with a node limit (no LLM) |
| `greedy` | Earliest-deadline-first heuristic, no backtracking (no LLM) |
| `llm_only` | Ask the model once |
| `llm_feedback` | Show the model the checker's complaints and let it retry |
| `hybrid` | The model turns plain English into a structured problem; the solver schedules it |

**Repair experiment**: a schedule exists, then something changes (new
meeting, new task, longer task, shorter day, tighter deadline).

| Method | Idea |
|---|---|
| `repair_min_change` | Search for a valid plan that moves the fewest tasks; the minimum is proven only if search completes |
| `resolve_scratch` | Ignore the old schedule and solve again |
| `repair_llm` | Ask the model to fix the schedule |
| `repair_llm_feedback` | The same, with checker feedback on retries |

**Demo app** (Streamlit):

- Describe your day in plain English and get a verified schedule. If a task has
  no length, the AI suggests a duration estimate for you to confirm or edit.
  The solver then checks whether the tasks can actually fit together.
- Tell it what changed (new event, new task, longer task, tighter deadline,
  new hours, a removed task, a cancelled event), or edit several things at once.
  Changes are entered through forms. It repairs the schedule moving as few
  tasks as possible and says whether the minimum was proven.
- If a change leaves no valid schedule, it offers ways to make the day fit:
  extend the day, shorten the task, or remove a task.
- Undo any change, and export the schedule to a calendar (.ics) or CSV file.
- The look adapts to Streamlit's light and dark modes.
- A **Use presentation demo** mode provides a repeatable example without an
  API key: one task moves under repair, versus two when rebuilding from scratch.

## Setup (Windows PowerShell)

Run these commands from the project folder:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

For Gemini features, create `.env` from the provided template if you do not
already have it:

```powershell
Copy-Item .env.example .env
```

Set `GEMINI_API_KEY` to your own key and `GEMINI_MODEL` to the model you use.
Keep `.env` private. The presentation demo, generated examples, solver,
greedy baseline, and automated tests work without an API key. The
"Describe my day" mode and LLM experiment methods require a key.

## Run it

```powershell
python -m unittest discover -s tests      # automated tests, no API calls
python demo.py                            # generate -> solve -> change -> repair
python -m scheduler.llm                   # check your key and model work
python -m experiments.try_llm 3 hard      # one real LLM attempt, explained
python -m streamlit run app.py            # the demo app
```

### Quick presentation demo (no API request)

Choose **Use presentation demo**, then **Load presentation demo**. The original
schedule is homework 13:00-14:00, project 14:00-15:00, review 15:00-16:00.
Under **Something changed?**, select **A new fixed event**, name it "Meeting",
and set **From 14:00** and **To 15:00**. Click **Repair my schedule**.
The normal repair search moves project to 16:00-17:00 and keeps the other two
tasks in place. Rebuilding from scratch moves two tasks. Try **Keep this
schedule**, then **Undo last change**. Only the demo input is fixed; repaired
schedules are computed by the same solver used for other inputs.

### Running the Day Scheduling Assistant via Streamlit with API

Update or create a file called .env and add your AI API key and the model. 
This project currently uses Gemini 3.5 flash lite model, but it could be updated to other models. 
Rerun the streamlit to test the scheduling assistant app with mini repairs.

### Writing a description for the app

Plain English is fine; there is no fixed layout. It must say **your available
hours**. Task lengths, fixed events, deadlines, "not before" times and "after
X" rules are optional. A day may run past midnight ("from 12pm to 2am" works).
If a task has no length, the AI suggests an estimate that you can edit before
anything is scheduled. Estimates are adjusted to the overall time budget;
they do not guarantee realistic task lengths or a feasible schedule under
every constraint. Check the "What I understood" table, since the language
model can misread a description.

When editing available hours, an end time at or before the start is treated
as the following day. An unchanged end time keeps its current day offset.
The form shows the interpreted hours before you request a repair.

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
See `docs/PROJECT_GUIDE.md` for reproduction and interpretation details.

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
  estimation.py   suggest missing durations and adjust estimates to the time budget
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
docs/             project guide for reproducing and interpreting experiments
```

## Design decisions

- **Time** is an integer number of minutes after midnight inside the code; the
  LLM sees and writes 24-hour `HH:MM`, which is how people reason about a day.
- **One person, one day.** Tasks are continuous blocks of exactly their
  duration. Fixed events cannot be overlapped. Constraints are hard:
  availability window, fixed events, deadlines, earliest starts, prerequisites.
- **The checker validates the structured requirements**, independently of the
  solver. It cannot detect that an LLM misread a user's intent unless the true
  requirements are supplied separately, as in the hybrid experiment.
  Its messages are also the feedback given to the LLM.
- **Solvable by construction.** Each generated problem starts from a hidden
  valid schedule. Generated repair changes break the old plan but preserve
  feasibility. A failed run therefore means the method did not return a
  verified schedule; its status distinguishes planning failures from API,
  parsing, or search-limit errors.
- **Shared starting attempt.** `llm_feedback` starts with exactly the `llm_only`
  prompt (one shared cached request). The feedback loop stops early if the
  model repeats itself. Fixed seeds reproduce the inputs, and cached replies
  reproduce the saved outputs. Feedback gets up to four attempts rather than
  one, so extra attempts and feedback are not isolated experimentally.
- **Repair objective:** the fewest existing tasks whose start time changes.
  The minimum is proven only when repair completes its search.
  Total minutes shifted is also reported but not optimized.
- **Solver:** depth-first search over task sequences with left-shift
  placement and dominance pruning; repair also uses branch and bound to
  minimize moved tasks. Both searches have a default 2,000,000-node limit.
  At the limit, a checked candidate can still be used without an optimality
  claim. If no candidate was found, feasibility remains unknown.
- **Failure types** are split into *format* (unreadable reply, invented task
  names) and *planning* (broken rules), so analysis can tell "did not follow
  the instructions" from "could not plan".

## Verification

- `tests/test_solver.py` compares the solver with exhaustive search on small
  problems: feasibility must agree, and repair must move exactly the minimum
  number of tasks (60 cases, feasible and infeasible).
- Every LLM-dependent path is tested with a scripted fake model, so the logic
  can be verified without network access. The project includes
  saved Gemini responses and experiment results: 20 seeds per difficulty,
  300 planning rows and 240 repair rows. These are distinct from fake-model tests.
- `tests/test_app_smoke.py` runs `app.py` against a stand-in for Streamlit to
  catch Python errors in every branch. It cannot judge how the page looks.
- `tests/test_ui_regressions.py` checks short task durations and edits to
  availability and deadlines around midnight.

### Included results (20 cases per difficulty)

| Planning method | Easy | Medium | Hard |
|---|---|---|---|
| Solver | 20/20 | 20/20 | 20/20 |
| Greedy | 19/20 | 13/20 | 9/20 |
| LLM only | 15/20 | 9/20 | 3/20 |
| LLM with feedback | 19/20 | 19/20 | 10/20 |
| Hybrid | 20/20 | 20/20 | 19/20 |

Across the 60 repair cases, both search methods found valid repairs on all
cases. Minimal repair moved 1.70 tasks on average versus 2.92 for rebuilding
from scratch. LLM repair succeeded on 31/60 cases; feedback repair on 40/60.
See `results/summary.md` for the full tables and interpretation notes.

The saved cache identifies `gemini-3.5-flash-lite` with temperature 0. The CSVs
do not store model/configuration metadata, so keep results from different
models or prompt versions in separate output folders. Cache replay reproduces
stored replies; it is not a new independent run of the model.

## Limitations

- Synthetic problems from a fixed generator, one person, one stretch of
  at most 48 hours (a day may run past midnight, up to 48:00).
- One LLM (Gemini free tier); results may differ for other models.
- The solver is exponential; practical limits depend on the constraints, not
  just the number of tasks. A search limit is not proof of infeasibility.
- Repair does not freeze completed or in-progress tasks. This is a schedule
  revision prototype, not a live calendar integration.
- Plain-English descriptions are generated from templates, so they are less
  varied than real human requests.

## AI assistance

This project was built with the help of Claude and ChatGPT, as they assisted with implementation, debugging, documentation,
and review. Gemini is the language model used by the application's AI
features and the saved experiments. AI-assisted development and the model
evaluated in the experiments are separate roles.
