# Small schedule repair update

This package is based on the `testing.zip` project you uploaded. It contains
eight replacement files, one new test file, and this guide. It is an overlay
for your existing project, not a complete standalone project.

## What changed

1. **Accurate search outcomes.** Running out of search budget is now distinct
   from proving a schedule impossible. A valid repair found before the limit
   remains usable, but is not labelled minimal until optimality is proven.
2. **Safer result display.** Missing repair/comparison results no longer cause
   missing-metric crashes. Unverified repairs cannot be kept. The experiment
   runner stops if it cannot prove the reference minimum.
3. **Repeatable presentation demo.** A new start mode loads three study tasks.
   Add an event from 14:00 to 15:00: normal repair search moves one task,
   while rebuilding from scratch moves two. No API call is needed. Only the
   input is fixed; the repair is computed by the ordinary solver.
4. **Correct documentation.** README results match the supplied 20-case-per-
   difficulty experiments. The guide and result notes explain the objective,
   search limits, feedback attempt budget, shared cache and statistical limits.

The solver algorithm, checker rules, Gemini client, prompts, requirements,
CSV data and charts are unchanged. No packages need to be installed, and no
new experiments or Gemini requests are required to apply this update.

## Apply the files on Windows

1. Stop Streamlit with **Ctrl+C** in its terminal.
2. Make a backup or commit your current work before replacing files. If you
   edited any of the files below after uploading `testing.zip`, preserve those
   edits before overwriting them.
3. Extract this ZIP into a temporary folder.
4. Copy **all contents inside that extracted folder** into your existing
   project root, the folder containing your current `app.py`.
5. Allow Windows to merge folders and choose **Replace the files in the
   destination**. Do not delete your existing `scheduler`, `tests`, `docs`,
   `experiments` or `results` folders; they contain other files the project needs.
6. Open a terminal in that existing project folder and run:

   ```powershell
   .\.venv\Scripts\python.exe -m streamlit run app.py --server.address localhost
   ```

Do not run the app from the extracted update folder by itself.

## Two-minute local check

1. Select **Use presentation demo** and click **Load presentation demo**.
2. Check that the original schedule shows:
   - homework: 13:00-14:00
   - project: 14:00-15:00
   - review: 15:00-16:00
3. Under **Something changed?**, select **A new fixed event**. Enter `Meeting`,
   set **From** to **14:00** and **To** to **15:00**, then click **Repair my schedule**.
4. Expect **1** task moved for minimal repair and **2** for rebuilding from
   scratch, with a verified/proven message. Project should move to 16:00-17:00;
   homework and review should keep their original times.
5. Click **Keep this schedule**, then **Undo last change**. Confirm the original
   schedule returns.

This demonstrates the search, repair and verification components. To show
the language-model component separately, use the existing **Describe my day**
mode with your configured Gemini key.

## Verification already completed

- Full existing suite plus regression tests: **425 tests passed** (410 existing,
  15 added), including real solver searches interrupted at tiny node budgets.
- Replayed **300 planning and 240 repair rows** using saved model replies:
  **zero mismatches** in status, violation counts, rounds, repair movement/shift
  metrics and translation correctness where applicable. All 60 reference
  repairs still completed with proven optimality.
- Replay used **434 cache hits and zero API calls**. This checks compatibility
  with the saved experiment, not new independent model performance.
- UI behavior was exercised through the project's Streamlit test stand-in.
  A real browser/Windows visual check was not performed here; use the short
  local check above.

If you want to run the complete offline test suite yourself:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

No full experiment rerun is needed for this patch. Saved CSVs and charts are
not included in the update. Only the explanatory notes in `results/summary.md`
changed; its numeric tables are identical.

## Files in this ZIP

| Path | Change |
|---|---|
| `app.py` | Search-limit handling, safe result display and presentation mode |
| `scheduler/assistant.py` | Distinguish unknown feasibility; demo input |
| `scheduler/methods.py` | Preserve search status and proof of optimality |
| `experiments/run_experiments.py` | Reject unproven reference minima |
| `experiments/analyze.py` | Correct interpretation notes in future summaries |
| `README.md` | Accurate capabilities, included results and demo instructions |
| `docs/PROJECT_GUIDE.md` | Correct experiment and interpretation guidance |
| `results/summary.md` | Correct interpretation notes; unchanged numbers |
| `tests/test_small_update.py` | New offline regression tests |
| `UPDATE_README.md` | This installation and verification guide |

## Commit after the local check

Inspect your diff, then stage this update and push:

```powershell
git diff --stat
git add app.py scheduler/assistant.py scheduler/methods.py experiments/run_experiments.py experiments/analyze.py README.md docs/PROJECT_GUIDE.md results/summary.md tests/test_small_update.py UPDATE_README.md
git commit -m "Fix search status handling and add repeatable repair demo"
git push
```

If your ignore rules exclude `results/summary.md`, leave that path out of the
staging command; the other changes can be committed normally.
