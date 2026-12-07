"""AI Day Scheduling Assistant: the project's interactive demo.

    python -m streamlit run app.py

1. Describe your day in plain English (a language model turns it into a
   structured problem and suggests lengths for tasks that have none), or load
   a generated example (no API key needed).
2. An exact solver builds the schedule and an independent checker verifies it.
3. Tell the assistant what changed, or edit several things at once. It
   repairs the schedule by moving as few tasks as possible and shows what
   moved. If a change leaves no valid schedule, it suggests ways to make the
   day fit. Every change can be undone.

All logic lives in the `scheduler` package; this file only connects it to
widgets. Only "Describe my day" needs the Gemini key from your .env file.
"""

import datetime
from dataclasses import replace

import streamlit as st

from scheduler import assistant, export, theme
from scheduler.checker import check_plan
from scheduler.estimation import time_budget
from scheduler.generator import PRESETS, generate_preset
from scheduler.llm import LLMConfigError, make_llm_from_env
from scheduler.methods import run_repair_min_change, run_resolve_scratch, run_solver
from scheduler.problem import ProblemError, fmt_clock
from scheduler.viz import timeline_figure

SAMPLE_TEXT = """\
I'm available from 9:00 AM until 6:00 PM.
I have a team meeting from 1:00 PM to 2:00 PM, so I can't work on anything then.
Things I need to get done:
- write report takes 2 hours, and it must be finished by 12:00 PM.
- send email takes 15 minutes and it can only begin after I've finished write report.
- gym takes 1 hour, but it can't start before 2:00 PM.
- groceries takes 45 minutes, and I need it done by 5:00 PM."""

CHANGES = [
    "A new fixed event",
    "A new task",
    "A task takes longer",
    "A deadline moved earlier",
    "Change my available hours",
    "Remove a task",
    "Cancel a fixed event",
]

state = st.session_state


def pretty(task_id: str) -> str:
    return task_id.replace("_", " ")


def clock_value(minutes: int) -> datetime.time:
    """Minutes -> a clock time for a time picker (after-midnight wraps)."""
    return datetime.time((minutes // 60) % 24, minutes % 60)


def to_minutes(value: datetime.time) -> int:
    """Clock time -> minutes; after-midnight times in an overnight day count
    as the next morning."""
    return assistant.minutes_from_clock(value, state.get("problem"))


@st.cache_resource
def get_llm():
    return make_llm_from_env()


# --------------------------------------------------------------------------
# State changes (callbacks run before the page is redrawn)
# --------------------------------------------------------------------------

def set_schedule(problem, plan, note: str, remember: bool = False,
                 message: str = "") -> None:
    """Make this the current schedule; `remember` keeps the old one for Undo."""
    history = list(state.get("history") or []) if remember else []
    if remember and state.get("problem") is not None and state.get("plan") is not None:
        history.append((state["problem"], state["plan"], state.get("note", "")))
    state["history"] = history
    state["problem"], state["plan"], state["note"] = problem, plan, note
    state["schedule_message"] = message
    state["repair"] = None
    state["draft"] = None
    state["version"] = state.get("version", 0) + 1     # resets the edit widgets


def undo() -> None:
    history = list(state.get("history") or [])
    if history:
        state["problem"], state["plan"], state["note"] = history.pop()
        state["history"] = history
        state["repair"] = None
        state["schedule_message"] = ""
        state["version"] = state.get("version", 0) + 1


def keep_repair() -> None:
    repair = state.get("repair")
    if repair and repair["best"].valid and repair["best"].plan is not None:
        change = repair["change"]
        note = "After the change: " + change.description
        if not repair["best"].extra.get("optimality_proven", False):
            note += " (Verified repair; minimum number of moved tasks not proven.)"
        set_schedule(change.problem, repair["best"].plan,
                     note, remember=True)


def compute_repair(change, old_plan, focus=None) -> dict:
    best = run_repair_min_change(change.problem, old_plan)
    scratch = run_resolve_scratch(change.problem, old_plan)
    fixes = []
    if best.status == "infeasible":
        fixes = assistant.suggest_fixes(change.problem, focus)
    return {"change": change, "old_plan": old_plan, "best": best,
            "scratch": scratch, "fixes": fixes, "focus": focus}


def apply_fix(index: int) -> None:
    repair = state.get("repair")
    if repair and 0 <= index < len(repair["fixes"]):
        change = assistant.combine(repair["change"], repair["fixes"][index].change)
        state["repair"] = compute_repair(change, repair["old_plan"], repair.get("focus"))


def load_example_text() -> None:
    state["description"] = SAMPLE_TEXT


def build_from_text(text: str) -> None:
    try:
        llm = get_llm()
    except LLMConfigError as error:
        st.error(f"The language model is not set up: {error}")
        return
    with st.spinner("Reading your description..."):
        result = assistant.plan_from_description(text, llm)

    if result.status == "needs_lengths":          # ask the person to confirm lengths
        state["draft"] = result.draft
        state["draft_id"] = state.get("draft_id", 0) + 1
        return
    if result.status != "ok":
        for message in result.messages:
            if result.status == "search_limit":
                st.warning(message)
            else:
                st.error(message)
        if result.problem is not None:
            set_schedule(result.problem, None, "Your day, as I understood it",
                         message=" ".join(result.messages))
        return
    set_schedule(result.problem, result.plan, "Built from your description")
    st.toast("Schedule built and verified")


def build_from_example(preset: str, seed: int) -> None:
    problem, _ = generate_preset(preset, seed)
    result = run_solver(problem)
    message = ""
    if not result.valid:
        message = result.error or (
            "No schedule can satisfy these requirements." if result.status == "infeasible"
            else "The generated schedule failed verification."
        )
    set_schedule(problem, result.plan if result.valid else None,
                 f"Generated example: {preset} difficulty, number {seed}", message=message)
    if result.valid:
        st.toast("Example schedule built and verified")


def build_presentation_example() -> None:
    problem, plan = assistant.presentation_example()
    if not check_plan(problem, plan).valid:
        st.error("The presentation example failed verification.")
        return
    set_schedule(problem, plan, "Presentation example: an afternoon of study")
    st.toast("Example schedule loaded and verified")


def finish_lengths(draft, lengths: dict) -> None:
    result = assistant.finish_draft(draft, lengths)
    if result.status != "ok":                     # keep the draft so lengths can be edited
        for message in result.messages:
            if result.status == "search_limit":
                st.warning(message)
            else:
                st.error(message)
        return
    set_schedule(result.problem, result.plan,
                 "Built from your description, with the lengths you confirmed")
    st.toast("Schedule built and verified")


# --------------------------------------------------------------------------
# Page
# --------------------------------------------------------------------------

st.set_page_config(page_title="AI Day Scheduling Assistant", page_icon="🗓️", layout="wide")
st.markdown(theme.CSS, unsafe_allow_html=True)
st.markdown(
    theme.banner_html(
        "AI Day Scheduling Assistant",
        "A language model understands your words, an exact solver builds the "
        "schedule, and an independent checker verifies every rule.",
    ),
    unsafe_allow_html=True,
)
steps_slot = st.empty()        # filled in at the end, once this run's clicks are handled

with st.sidebar:
    st.header("How it works")
    st.markdown(
        "- **Language model (Gemini)** turns your description into a "
        "structured problem and suggests lengths for tasks that have none. It "
        "can misread things, so check *What I understood*.\n"
        "- **Solver** searches task orderings within a search limit. An "
        "unfinished search does not prove that a day is impossible.\n"
        "- **Checker** verifies the structured requirements independently.\n"
        "- **Repair** minimizes the number of existing tasks whose start "
        "times change. The result says whether that minimum was proven.\n\n"
        "Days can run past midnight, for example from 12pm to 2am."
    )

# ---- 1. describe -----------------------------------------------------------

with st.container(border=True):
    st.subheader("1 · Describe your day")
    mode = st.radio(
        "How do you want to start?",
        ["Describe my day", "Use a generated example", "Use presentation demo"],
        horizontal=True,
    )

    if mode == "Describe my day":
        if "description" not in state:
            state["description"] = SAMPLE_TEXT
        text = st.text_area(
            "Describe your available hours, fixed events and tasks in plain English.",
            key="description",
            height=220,
            help="Say when you are free and what you need to do. If you do not "
                 "know how long a task takes, leave it out and the AI will suggest a length.",
        )
        st.caption(
            "Include your available hours. Task lengths, deadlines, fixed "
            "events and 'after X' rules are optional."
        )
        first, second = st.columns(2)
        with first:
            build_clicked = st.button(
                "Build my schedule", type="primary",
                help="Read the description and build a verified schedule.",
            )
        with second:
            st.button("Try an example", on_click=load_example_text,
                      help="Fill the box with an example description.")
        if build_clicked:
            build_from_text(text)
    elif mode == "Use a generated example":
        left, right = st.columns(2)
        with left:
            preset = st.selectbox("Difficulty", list(PRESETS))
        with right:
            seed = st.number_input("Problem number", min_value=0, value=3, step=1)
        if st.button("Generate example", type="primary"):
            build_from_example(preset, int(seed))
    else:
        st.caption(
            "A repeatable example with three study tasks, from 13:00 to 17:00. "
            "Load it, then add a fixed event from 14:00 to 15:00 below. "
            "Repair moves one task; rebuilding from scratch moves two. "
            "This mode needs no API key."
        )
        if st.button("Load presentation demo", type="primary"):
            build_presentation_example()

# ---- 1b. lengths the AI suggested ---------------------------------------------

draft = state.get("draft")
if draft is not None:
    with st.container(border=True):
        st.subheader("How long should each task take?")
        st.info(draft.note)
        lengths = {}
        for task_id in draft.missing:
            lengths[task_id] = int(st.number_input(
                f"{pretty(task_id)} (minutes)",
                min_value=1, max_value=1440, step=1,
                value=int(draft.estimates[task_id]),
                key=f"len_{state.get('draft_id', 0)}_{task_id}",
            ))
        budget = time_budget(draft.problem, list(draft.missing))
        st.caption(
            f"These add up to {sum(lengths.values())} minutes. You have "
            f"{budget['left']} minutes left after your other tasks "
            f"({budget['free']} minutes free in total)."
        )
        if st.button("Build schedule with these lengths", type="primary"):
            finish_lengths(draft, lengths)

# ---- 2. the schedule -----------------------------------------------------------

problem = state.get("problem")
plan = state.get("plan")

if problem is None and state.get("draft") is None:
    st.info("Describe your day above and click **Build my schedule**, "
            "or choose *Use a generated example*.")

if problem is not None:
    with st.container(border=True):
        st.subheader("2 · Your schedule")
        st.caption(state.get("note", ""))

        if plan is not None:
            stats = assistant.summary_stats(problem, plan)
            cards = st.columns(4)
            with cards[0]:
                st.metric("Available task time", stats["free"])
            with cards[1]:
                st.metric("Tasks", stats["tasks"])
            with cards[2]:
                st.metric("Time used", stats["used"],
                          delta=f"{stats['percent']}% of available task time", delta_color="off")
            with cards[3]:
                st.metric("Finishes at", stats["finish"])

        left, right = st.columns([1, 2])
        with left:
            st.markdown("**What I understood**")
            events, tasks = assistant.problem_tables(problem)
            if events:
                st.caption("Fixed events")
                st.dataframe(events)
            st.caption("Tasks")
            st.dataframe(tasks)

        with right:
            if plan is None:
                st.warning(state.get("schedule_message") or
                           "No verified schedule is available. Edit your description "
                           "or the lengths and try again.")
            else:
                if check_plan(problem, plan).valid:
                    st.success("Verified by the checker: every rule is satisfied.")
                else:
                    st.error("The checker found a problem with this schedule.")
                st.dataframe(assistant.schedule_table(plan))
                st.pyplot(timeline_figure(problem, plan))

        if plan is not None:
            first, second, third = st.columns(3)
            with first:
                st.download_button(
                    "Add to calendar (.ics)",
                    data=export.schedule_to_ics(plan, datetime.date.today()),
                    file_name="schedule.ics", mime="text/calendar",
                    help="Opens in Google Calendar, Apple Calendar and Outlook.",
                )
            with second:
                st.download_button(
                    "Download as CSV", data=export.schedule_to_csv(plan),
                    file_name="schedule.csv", mime="text/csv",
                )
            with third:
                if state.get("history"):
                    st.button("↩ Undo last change", on_click=undo,
                              help="Go back to the schedule before the last repair.")

        with st.expander("Show what the AI understood (technical)"):
            st.json(problem.to_dict())

# ---- 3. changes ----------------------------------------------------------------

if problem is not None and plan is not None:
    version = state.get("version", 0)
    with st.container(border=True):
        st.subheader("3 · Something changed?")
        kind = st.selectbox("What changed?", CHANGES)
        task_ids = problem.task_ids()
        focus = None

        if kind == CHANGES[0]:
            name = st.text_input("What is it?", value="dentist")
            start = st.time_input("From", value=datetime.time(14, 0), step=900)
            end = st.time_input("To", value=datetime.time(15, 0), step=900)

            def make_change():
                return assistant.add_event(problem, name, to_minutes(start), to_minutes(end))

        elif kind == CHANGES[1]:
            name = st.text_input("Task name", value="call mom")
            minutes = st.number_input("How many minutes?", min_value=1, max_value=1440,
                                      value=30, step=1)
            has_deadline = st.checkbox("It has a deadline")
            deadline = st.time_input("Done by", value=datetime.time(17, 0), step=900)
            try:
                focus = assistant.normalize_id(name)
            except ProblemError:
                focus = None

            def make_change():
                return assistant.add_task(
                    problem, name, int(minutes),
                    to_minutes(deadline) if has_deadline else None,
                )

        elif kind == CHANGES[2]:
            task_id = st.selectbox("Which task?", task_ids)
            minutes = st.number_input("It now takes (minutes)", min_value=1,
                                      max_value=1440, value=90, step=1)
            focus = task_id

            def make_change():
                return assistant.extend_task(problem, task_id, int(minutes))

        elif kind == CHANGES[3]:
            task_id = st.selectbox("Which task?", task_ids)
            deadline = st.time_input("It must now be done by",
                                     value=datetime.time(12, 0), step=900)

            def make_change():
                return assistant.tighten_deadline(problem, task_id, to_minutes(deadline))

        elif kind == CHANGES[4]:
            new_start = st.time_input("My day starts at",
                                      value=clock_value(problem.day_start), step=900)
            new_end = st.time_input("My day ends at",
                                    value=clock_value(problem.day_end), step=900)
            new_hours = assistant.hours_from_clocks(new_start, new_end, problem)
            st.caption(f"Available hours: {fmt_clock(new_hours[0])} to "
                       f"{fmt_clock(new_hours[1])}.")

            def make_change():
                return assistant.set_hours(problem, *new_hours)

        elif kind == CHANGES[5]:
            removed = st.selectbox("Which task should be removed?", task_ids) if task_ids else None

            def make_change():
                if removed is None:
                    raise ProblemError("There is no task to remove")
                return assistant.remove_task(problem, removed)

        else:
            labels = [f"{block.label or 'fixed event'} "
                      f"({fmt_clock(block.start)}-{fmt_clock(block.end)})"
                      for block in problem.blocks]
            chosen = st.selectbox("Which fixed event was cancelled?", labels) if labels else None

            def make_change():
                if chosen is None:
                    raise ProblemError("There is no fixed event to cancel")
                return assistant.remove_event(problem, labels.index(chosen))

        if st.button("Repair my schedule", type="primary"):
            try:
                state["repair"] = compute_repair(make_change(), plan, focus)
            except (ProblemError, KeyError, IndexError) as error:
                st.error(f"That change is not possible: {error}")

        # ---- edit several things at once ---------------------------------------
        with st.expander("Edit several things at once"):
            st.caption("Change the hours, any task's length or deadline, remove "
                       "tasks or cancel events, then repair once.")
            hours_left, hours_right = st.columns(2)
            with hours_left:
                edit_start = st.time_input("Day starts at", value=clock_value(problem.day_start),
                                           step=900, key=f"edit{version}_start")
            with hours_right:
                edit_end = st.time_input("Day ends at", value=clock_value(problem.day_end),
                                         step=900, key=f"edit{version}_end")
            edit_hours = assistant.hours_from_clocks(edit_start, edit_end, problem)
            edited_window = replace(problem, day_start=edit_hours[0], day_end=edit_hours[1])
            st.caption(f"Available hours: {fmt_clock(edit_hours[0])} to "
                       f"{fmt_clock(edit_hours[1])}.")

            task_edits = {}
            for task in problem.tasks:
                name_col, minutes_col, due_col, due_time_col, remove_col = st.columns(
                    [2, 2, 2, 2, 1])
                with name_col:
                    st.markdown(f"**{pretty(task.id)}**")
                with minutes_col:
                    duration = int(st.number_input(
                        f"Minutes for {pretty(task.id)}", min_value=1, max_value=1440,
                        value=task.duration, step=1, key=f"edit{version}_min_{task.id}"))
                with due_col:
                    has_due = st.checkbox(
                        f"Deadline for {pretty(task.id)}", value=task.deadline is not None,
                        key=f"edit{version}_due_{task.id}")
                with due_time_col:
                    due_time = st.time_input(
                        f"Done by, {pretty(task.id)}",
                        value=clock_value(task.deadline if task.deadline is not None else 17 * 60),
                        step=900, key=f"edit{version}_duetime_{task.id}")
                with remove_col:
                    remove = st.checkbox(f"Remove {pretty(task.id)}",
                                         key=f"edit{version}_rm_{task.id}")
                task_edits[task.id] = {
                    "duration": duration,
                    "deadline": assistant.minutes_from_clock(
                        due_time, edited_window, previous=task.deadline) if has_due else None,
                    "remove": remove,
                }

            keep_events = []
            for index, block in enumerate(problem.blocks):
                cancel = st.checkbox(
                    f"Cancel {block.label or 'fixed event'} "
                    f"({fmt_clock(block.start)}-{fmt_clock(block.end)})",
                    key=f"edit{version}_ev_{index}")
                keep_events.append(not cancel)

            if st.button("Repair with these edits", type="primary"):
                try:
                    change = assistant.rebuild_problem(
                        problem, *edit_hours,
                        task_edits, keep_events)
                    state["repair"] = compute_repair(change, plan)
                except ProblemError as error:
                    st.error(f"Those edits are not possible: {error}")

        # ---- the result of a repair -----------------------------------------------
        repair = state.get("repair")
        if repair:
            change, best, scratch = repair["change"], repair["best"], repair["scratch"]
            st.markdown("---")
            st.info(change.description)

            if best.status == "infeasible":
                st.error("After this change no valid schedule exists.")
                if repair["fixes"]:
                    st.markdown("**Ways to make it fit:**")
                    for index, fix in enumerate(repair["fixes"]):
                        st.button(f"Apply: {fix.text}", key=f"fix_{version}_{index}",
                                  on_click=apply_fix, args=(index,))
                st.caption("You can also use *Edit several things at once* above to "
                           "shorten other tasks, change your hours or remove tasks.")
            elif not best.valid or best.plan is None:
                if best.extra.get("search_status") == "limit":
                    st.warning(best.error or "Search limit reached. Feasibility is still unknown.")
                else:
                    st.error(best.error or "No verified repair is available.")
                st.caption("Your current schedule has been kept. No repair was applied.")
            else:
                proven = best.extra.get("optimality_proven", False)
                if proven:
                    st.success("Verified repair. Minimum number of moved tasks proven.")
                else:
                    st.warning("Verified repair found before the search limit. "
                               "The minimum number of moved tasks is not proven.")
                first, second = st.columns(2)
                with first:
                    label = "Tasks moved (minimal repair)" if proven else "Tasks moved (best found)"
                    st.metric(label, best.extra["moved"])
                with second:
                    st.metric("Tasks moved if everything is re-planned",
                              scratch.extra.get("moved", "Not available") if scratch.valid
                              else "Not available")
                    if not scratch.valid:
                        st.caption(scratch.error or "No verified comparison schedule is available.")

                st.dataframe(assistant.schedule_table(best.plan, repair["old_plan"]))
                st.pyplot(timeline_figure(change.problem, best.plan,
                                          old_plan=repair["old_plan"]))
                st.caption("Orange: moved. Green: new. Hatched outline: where the "
                           "task was before.")
                st.button("Keep this schedule", type="primary", on_click=keep_repair)

# Step indicator: reflects this run's clicks because it is filled in last.
if state.get("repair"):
    step = 3
elif state.get("problem") is not None and state.get("plan") is not None:
    step = 2
else:
    step = 1
steps_slot.markdown(theme.steps_html(step), unsafe_allow_html=True)
