# Report and presentation outline

Fill every number and figure from `results/summary.md` and the PNGs; do not
write conclusions before you have seen your own results.

1. **Problem and goal.** Daily scheduling with deadlines, fixed events and
   prerequisites; can LLMs be trusted to plan and to repair plans?
2. **Connection to the course** (see the table in the chat summary or write
   your own): state-space search (Searching), planning and plan revision
   (Practical Reasoning), logic and control (Binary Reasoning), knowledge
   representation and neuro-symbolic hybrids (Knowledge), natural language
   understanding and LLM reliability (Communication).
3. **System design.** The pipeline figure from `docs/PROJECT_GUIDE.md`; the
   problem format; why the checker is independent of the solver.
4. **Methods.** The five planning methods and four repair methods, one short
   paragraph each. Explain the solver: search over task sequences, left-shift
   placement, dominance pruning, branch and bound; and the repair objective.
5. **Experimental setup.** Generator and presets (table of knobs), number of
   problems per difficulty, the model and its settings (temperature 0, up to 3
   feedback rounds), the five change types, how results are judged, and how
   reproducibility is ensured (seeds, cache).
6. **Results.**
   - Planning: valid rate per method and difficulty with confidence intervals.
   - Failure analysis: format vs planning; most common violations.
   - Feedback: the curve, stuck rate, extra API cost.
   - Hybrid: translation accuracy and its effect.
   - Repair: validity, tasks moved vs the minimum, by change type.
7. **Discussion.** Answer the questions in `PROJECT_GUIDE.md`; connect to the
   lecture ideas (heuristic vs exhaustive search; descriptive vs normative
   reasoning; hybrid systems).
8. **Limitations and future work.** Synthetic data, one model, one day;
   possible extensions: soft preferences, multiple days or people, learning a
   search heuristic, other models.
9. **AI assistance statement** and what you did yourself (running the
   experiments, checking the code, interpreting results).

**Presentation (about 8 slides):** problem; pipeline diagram; the checker and
solver idea; planning results; feedback curve; hybrid; repair; demo of the app
(use the generated example mode if the API is slow).
