# Commit guide

Each commit below adds files that depend only on earlier commits, and each can
be checked on its own. If you committed the earlier steps already, the first
group lists what changed since.

## Already committed (steps 1-9b)

1. Problem format: `scheduler/problem.py`, `tests/test_problem.py`
2. Checker: `scheduler/checker.py`, `tests/test_checker.py`
3. Solver: `scheduler/solver.py`
4. Generator: `scheduler/generator.py`, `tests/test_generator.py`
5. Brute-force verification: `tests/test_solver.py`
6. Demo and README: `demo.py`, `README.md`
7. LLM wrapper: `scheduler/llm.py`, `tests/test_llm.py`
8. Prompts and parsing: `scheduler/parsing.py`, `scheduler/prompts.py`,
   `experiments/try_llm.py`, tests
9. Baseline and methods: `scheduler/baselines.py`, `scheduler/methods.py`,
   `experiments/compare_methods.py`, `tests/test_methods.py`
10. Replay tool: `experiments/show_history.py`, `tests/test_show_history.py`

## Final delivery, in this order

| # | Commit message | Files | Check |
|---|---|---|---|
| 11 | Tell the model to list only tasks; add repair prompts | `scheduler/prompts.py` | `python -m unittest tests.test_prompts` |
| 12 | Add plain-English descriptions and translation | `scheduler/nl.py`, `scheduler/translation.py`, `tests/helpers.py`, `tests/test_nl.py`, `tests/test_translation.py` | `python -m unittest tests.test_nl tests.test_translation` |
| 13 | Add hybrid and repair methods, stuck detection | `scheduler/methods.py`, `tests/test_methods.py` | `python -m unittest tests.test_methods` |
| 14 | Add experiment runner | `experiments/run_experiments.py`, `tests/test_run_experiments.py` | `python -m unittest tests.test_run_experiments` |
| 15 | Add result analysis and graphs | `experiments/analyze.py`, `tests/test_analyze.py` | `python -m unittest tests.test_analyze` |
| 16 | Add timeline drawing and app logic | `scheduler/viz.py`, `scheduler/assistant.py`, `tests/test_viz.py`, `tests/test_assistant.py` | `python -m unittest tests.test_viz tests.test_assistant` |
| 17 | Add Streamlit demo | `app.py`, `tests/test_app_smoke.py` | `python -m unittest tests.test_app_smoke`, then `python -m streamlit run app.py` |
| 18 | Update README and add docs | `README.md`, `docs/` | read it |
| 18b | Suggest task lengths, edits, removals and fixes; redesign the app | `scheduler/estimation.py`, `scheduler/export.py`, `scheduler/theme.py`, `scheduler/translation.py`, `scheduler/assistant.py`, `scheduler/viz.py`, `app.py`, `README.md`, their tests | `python -m unittest`, then `python -m streamlit run app.py` |
| 19 | Add experiment results | `results/` (after you have run the experiments) | `python -m experiments.analyze` |

Use `git add <files>` then `git commit -m "<message>"` for each row, and run
the full `python -m unittest` before pushing.

## What to be able to explain for each part

- **Checker / solver:** why the checker is independent; how search finds a
  schedule; what dominance pruning and branch and bound do.
- **Generator:** why problems are solvable by construction.
- **LLM layer:** why the cache matters; what retries do.
- **Prompts / parsing:** why times are HH:MM for the model; what is forgiven
  and what is not.
- **Methods:** how `llm_feedback` shares its first attempt with `llm_only`;
  what "stuck" means; how the hybrid is judged against the true problem.
- **Runner:** why results are saved row by row and how resume works.
- **Analysis:** why confidence intervals, and what "excess moved" means.
