# Results summary

Rates show the share of valid schedules, with the count and a 95% Wilson confidence interval in brackets.

## Planning: how often is the schedule valid?

| Difficulty | Method | Valid | Mean rounds | Mean API requests |
|---|---|---|---|---|
| easy | solver | 100% (20/20) [84%-100%] | 1.0 | 0.00 |
| easy | greedy | 95% (19/20) [76%-99%] | 1.0 | 0.00 |
| easy | llm_only | 75% (15/20) [53%-89%] | 1.0 | 1.00 |
| easy | llm_feedback | 95% (19/20) [76%-99%] | 1.4 | 0.30 |
| easy | hybrid | 100% (20/20) [84%-100%] | 1.0 | 1.00 |
| medium | solver | 100% (20/20) [84%-100%] | 1.0 | 0.00 |
| medium | greedy | 65% (13/20) [43%-82%] | 1.0 | 0.00 |
| medium | llm_only | 45% (9/20) [26%-66%] | 1.0 | 1.00 |
| medium | llm_feedback | 95% (19/20) [76%-99%] | 1.9 | 0.85 |
| medium | hybrid | 100% (20/20) [84%-100%] | 1.0 | 1.00 |
| hard | solver | 100% (20/20) [84%-100%] | 1.0 | 0.00 |
| hard | greedy | 45% (9/20) [26%-66%] | 1.0 | 0.00 |
| hard | llm_only | 15% (3/20) [5%-36%] | 1.0 | 1.00 |
| hard | llm_feedback | 50% (10/20) [30%-70%] | 3.0 | 1.95 |
| hard | hybrid | 95% (19/20) [76%-99%] | 1.0 | 1.00 |

## Planning: what kind of failure?

Format failures are unreadable replies or invented task names. Planning failures are broken rules (overlaps, missed deadlines, fixed events, prerequisites).

| Difficulty | Method | Invalid | Format only | Planning | Stopped as stuck |
|---|---|---|---|---|---|
| easy | greedy | 1 | 0 | 1 | 0 |
| easy | llm_only | 5 | 0 | 5 | 0 |
| easy | llm_feedback | 1 | 0 | 1 | 0 |
| easy | hybrid | 0 | 0 | 0 | 0 |
| medium | greedy | 7 | 0 | 7 | 0 |
| medium | llm_only | 11 | 0 | 11 | 0 |
| medium | llm_feedback | 1 | 0 | 1 | 0 |
| medium | hybrid | 0 | 0 | 0 | 0 |
| hard | greedy | 11 | 0 | 11 | 0 |
| hard | llm_only | 17 | 0 | 17 | 0 |
| hard | llm_feedback | 10 | 0 | 10 | 0 |
| hard | hybrid | 1 | 0 | 1 | 0 |

Most common violations (number of failed runs containing each):

- **llm_only**: blocked_conflict (13), overlap (11), missed_deadline (11), wrong_duration (5), dependency_violation (1)
- **llm_feedback**: overlap (8), missed_deadline (6), wrong_duration (1), dependency_violation (1)
- **hybrid**: translated_problem_infeasible (1)
- **greedy**: missed_deadline (11), missing_task (8)

## Does checker feedback help?

Share of problems solved by each round (round 1 is the same as `llm_only`).

| Difficulty | Round 1 | Round 2 | Round 3 | Round 4 |
|---|---|---|---|---|
| easy | 75% | 95% | 95% | 95% |
| medium | 45% | 80% | 90% | 95% |
| hard | 15% | 40% | 50% | 50% |

## Hybrid: was the translation right?

| Difficulty | Problems | Translation exactly right | Valid when right | Valid when wrong |
|---|---|---|---|---|
| easy | 20 | 20/20 | 20/20 | 0/0 |
| medium | 20 | 20/20 | 20/20 | 0/0 |
| hard | 20 | 18/20 | 18/18 | 1/2 |

## Repair: validity and disruption

Excess moved = tasks moved beyond the minimum possible (0 is optimal). Moved, excess and shift are averaged over valid repairs only.

| Difficulty | Method | Valid | Mean moved | Mean excess moved | Mean shift (min) |
|---|---|---|---|---|---|
| easy | repair_min_change | 100% (20/20) [84%-100%] | 1.3 | 0.0 | 164 |
| easy | resolve_scratch | 100% (20/20) [84%-100%] | 2.5 | 1.2 | 184 |
| easy | repair_llm | 65% (13/20) [43%-82%] | 1.6 | 0.7 | 72 |
| easy | repair_llm_feedback | 80% (16/20) [58%-92%] | 2.0 | 0.8 | 135 |
| medium | repair_min_change | 100% (20/20) [84%-100%] | 1.6 | 0.0 | 200 |
| medium | resolve_scratch | 100% (20/20) [84%-100%] | 3.0 | 1.4 | 218 |
| medium | repair_llm | 50% (10/20) [30%-70%] | 2.1 | 1.3 | 78 |
| medium | repair_llm_feedback | 70% (14/20) [48%-85%] | 2.6 | 1.6 | 148 |
| hard | repair_min_change | 100% (20/20) [84%-100%] | 2.2 | 0.0 | 281 |
| hard | resolve_scratch | 100% (20/20) [84%-100%] | 3.2 | 0.9 | 298 |
| hard | repair_llm | 40% (8/20) [22%-61%] | 1.2 | 0.2 | 52 |
| hard | repair_llm_feedback | 50% (10/20) [30%-70%] | 1.5 | 0.2 | 74 |

## Repair: by kind of change (LLM methods)

| Change | Method | Valid |
|---|---|---|
| new_block | repair_llm | 31% (4/13) [13%-58%] |
| new_block | repair_llm_feedback | 62% (8/13) [36%-82%] |
| add_task | repair_llm | 80% (12/15) [55%-93%] |
| add_task | repair_llm_feedback | 80% (12/15) [55%-93%] |
| extend_task | repair_llm | 79% (11/14) [52%-92%] |
| extend_task | repair_llm_feedback | 86% (12/14) [60%-96%] |
| shrink_window | repair_llm | 0% (0/5) [0%-43%] |
| shrink_window | repair_llm_feedback | 0% (0/5) [0%-43%] |
| tighten_deadline | repair_llm | 31% (4/13) [13%-58%] |
| tighten_deadline | repair_llm_feedback | 62% (8/13) [36%-82%] |

## Notes

- Every schedule is judged by the same independent checker.
- `llm_feedback` shares its first attempt with `llm_only`.
- Problems are generated from fixed seeds, so runs are reproducible.
- Confidence intervals describe uncertainty in each rate; their overlap is not a significance test. Methods use the same cases, so a formal comparison should account for pairing.
- Feedback methods get up to four attempts versus one for the single-shot methods. These results do not isolate feedback from the benefit of extra attempts.
- API requests reflect shared cache use, not independent method costs; cached replies contribute zero API waiting time.
- Repair averages use valid repairs only; methods that fail on different cases therefore have different averaging subsets.
