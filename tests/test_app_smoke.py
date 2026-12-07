"""Runs app.py from top to bottom against a stand-in for Streamlit.

The real Streamlit is not needed (or imported). The stand-in records what the
app displays and lets a test decide which buttons are "clicked" and what the
widgets return. This catches Python errors in the app (typos, wrong names,
crashes in any branch) and checks the flows end to end. It cannot check how
the page LOOKS; run `python -m streamlit run app.py` for that.

One difference from real Streamlit: a button's on_click callback runs when the
button is reached, not before the page is redrawn. Tests that click such a
button therefore run the app a second time (with no clicks) to see the result.
"""

import datetime
import io
import json
import runpy
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from scheduler import assistant
from scheduler.llm import FakeLLM, LLMConfigError
from scheduler.problem import Problem, Task
from tests.helpers import translation_reply

ROOT = Path(__file__).resolve().parent.parent


class Context:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeStreamlit(types.ModuleType):
    def __init__(self, state, clicks=(), mode="Use a generated example",
                 selections=None, times=None, numbers=None, checks=None, texts=None):
        super().__init__("streamlit")
        self.session_state = state
        self.clicks = set(clicks)
        self.mode = mode
        self.selections = selections or {}
        self.times = times or {}
        self.numbers = numbers or {}
        self.checks = checks or {}
        self.texts = texts or {}
        self.shown = []          # (kind, content) in display order
        self.sidebar = Context()

    # decorators / layout
    def cache_resource(self, function=None, **kwargs):
        return function if function is not None else (lambda f: f)

    def columns(self, spec):
        count = spec if isinstance(spec, int) else len(spec)
        return [Context() for _ in range(count)]

    def container(self, **kwargs):
        return Context()

    def spinner(self, text=""):
        return Context()

    def expander(self, label):
        return Context()

    def empty(self):
        outer = self

        class Placeholder:
            def markdown(self, content, **kwargs):
                outer.shown.append(("steps", content))
        return Placeholder()

    # output
    def _show(kind):
        def method(self, content=None, *args, **kwargs):
            self.shown.append((kind, content))
        return method

    set_page_config = _show("config")
    caption = _show("caption")
    header = _show("header")
    subheader = _show("subheader")
    markdown = _show("markdown")
    success = _show("success")
    error = _show("error")
    warning = _show("warning")
    info = _show("info")
    dataframe = _show("dataframe")
    toast = _show("toast")
    json = _show("json")

    def metric(self, label, value, *args, **kwargs):
        self.shown.append(("metric", (label, value)))

    def download_button(self, label, data=None, **kwargs):
        self.shown.append(("download", (label, data)))

    def pyplot(self, figure, *args, **kwargs):
        figure.savefig(io.BytesIO(), format="png")       # must really render
        self.shown.append(("pyplot", None))

    # input
    def radio(self, label, options, **kwargs):
        return self.mode

    def selectbox(self, label, options, **kwargs):
        options = list(options)
        return self.selections.get(label, options[0])

    def text_area(self, label, value="", key=None, **kwargs):
        return self.session_state.get(key, value) if key else value

    def text_input(self, label, value="", **kwargs):
        return self.texts.get(label, value)

    def number_input(self, label, value=0, **kwargs):
        return self.numbers.get(label, value)

    def checkbox(self, label, value=False, **kwargs):
        return self.checks.get(label, value)

    def time_input(self, label, value=None, **kwargs):
        return self.times.get(label, value)

    def button(self, label, on_click=None, args=(), **kwargs):
        self.shown.append(("button", label))
        clicked = label in self.clicks
        if clicked and on_click is not None:
            on_click(*args)
        return clicked

    # helpers for assertions
    def kinds(self, kind):
        return [content for k, content in self.shown if k == kind]

    def buttons(self):
        return self.kinds("button")


def run_app(fake):
    # Swap in only the "streamlit" entry. (mock.patch.dict on all of
    # sys.modules would also unload numpy/matplotlib imported during the run,
    # which breaks their next import.)
    previous = sys.modules.get("streamlit")
    sys.modules["streamlit"] = fake
    try:
        runpy.run_path(str(ROOT / "app.py"), run_name="__main__")
    finally:
        if previous is None:
            del sys.modules["streamlit"]
        else:
            sys.modules["streamlit"] = previous
    return fake


def fake_llm_factory(llm):
    return mock.patch("scheduler.llm.make_llm_from_env", return_value=llm)


def generate(state, preset="easy", seed=3):
    run_app(FakeStreamlit(state, clicks=["Generate example"],
                          selections={"Difficulty": preset},
                          numbers={"Problem number": seed}))


def describe(state, replies, **kwargs):
    """Click 'Build my schedule' with a scripted language model."""
    llm = FakeLLM(replies)
    with fake_llm_factory(llm):
        fake = run_app(FakeStreamlit(state, clicks=["Build my schedule"],
                                     mode="Describe my day", **kwargs))
    return fake, llm


def steps_marker(fake):
    """Which step the indicator showed last (1, 2 or 3)."""
    html = fake.kinds("steps")[-1]
    return int(html.split('class="sra-step active">')[1][0])


class FirstVisitTest(unittest.TestCase):
    def test_page_chrome(self):
        fake = run_app(FakeStreamlit({}))
        markdowns = [m for m in fake.kinds("markdown") if isinstance(m, str)]
        self.assertTrue(any("<style>" in m for m in markdowns))             # theme
        self.assertTrue(any("sra-banner" in m for m in markdowns))          # banner
        self.assertEqual(fake.kinds("config")[0], None)
        self.assertIn("1 · Describe your day", fake.kinds("subheader"))

    def test_empty_state_hint_and_no_schedule_sections(self):
        fake = run_app(FakeStreamlit({}))
        self.assertTrue(any("Describe your day above" in m for m in fake.kinds("info")))
        self.assertEqual(fake.kinds("pyplot"), [])
        self.assertNotIn("3 · Something changed?", fake.kinds("subheader"))
        self.assertEqual(steps_marker(fake), 1)

    def test_describe_mode_prefills_the_sample_text(self):
        state = {}
        run_app(FakeStreamlit(state, mode="Describe my day"))
        self.assertIn("team meeting", state["description"])


class ExampleFlowTest(unittest.TestCase):
    def test_schedule_cards_downloads_and_steps(self):
        state = {}
        generate(state)
        fake = run_app(FakeStreamlit(state))
        labels = [label for label, _ in fake.kinds("metric")]
        self.assertEqual(labels, ["Available task time", "Tasks", "Time used", "Finishes at"])
        self.assertTrue(any("Verified" in m for m in fake.kinds("success")))
        downloads = dict(fake.kinds("download"))
        self.assertIn("BEGIN:VCALENDAR", downloads["Add to calendar (.ics)"])
        self.assertTrue(downloads["Download as CSV"].startswith("Task,Start,End,Minutes"))
        self.assertEqual(len(fake.kinds("json")), 1)
        self.assertEqual(steps_marker(fake), 2)
        self.assertEqual(len(fake.kinds("pyplot")), 1)

    def test_repair_keep_and_undo(self):
        state = {}
        generate(state)
        original = (state["problem"], state["plan"])

        # an appointment on top of the first task: something has to move
        fake = run_app(FakeStreamlit(
            state, clicks=["Repair my schedule"],
            times={"From": datetime.time(8, 0), "To": datetime.time(9, 0)}))
        self.assertEqual(state["repair"]["best"].status, "valid")
        self.assertGreaterEqual(state["repair"]["best"].extra["moved"], 1)

        shown = run_app(FakeStreamlit(state))
        labels = [label for label, _ in shown.kinds("metric")]
        self.assertIn("Tasks moved (minimal repair)", labels)
        self.assertIn("Keep this schedule", shown.buttons())
        self.assertEqual(steps_marker(shown), 3)
        self.assertEqual(len(shown.kinds("pyplot")), 2)

        run_app(FakeStreamlit(state, clicks=["Keep this schedule"]))
        self.assertIsNone(state["repair"])
        self.assertEqual(len(state["history"]), 1)
        self.assertTrue(state["note"].startswith("After the change"))
        self.assertNotEqual(state["plan"], original[1])

        after = run_app(FakeStreamlit(state))
        self.assertIn("↩ Undo last change", after.buttons())

        run_app(FakeStreamlit(state, clicks=["↩ Undo last change"]))
        self.assertEqual((state["problem"], state["plan"]), original)
        self.assertEqual(state["history"], [])
        self.assertNotIn("↩ Undo last change", run_app(FakeStreamlit(state)).buttons())

    def test_generating_a_new_example_clears_the_undo_history(self):
        state = {}
        generate(state)
        run_app(FakeStreamlit(state, clicks=["Repair my schedule"],
                              times={"From": datetime.time(8, 0), "To": datetime.time(9, 0)}))
        run_app(FakeStreamlit(state, clicks=["Keep this schedule"]))
        self.assertEqual(len(state["history"]), 1)
        generate(state, seed=4)
        self.assertEqual(state["history"], [])


class ChangeKindsTest(unittest.TestCase):
    CHANGES = ["A new fixed event", "A new task", "A task takes longer",
               "A deadline moved earlier", "Change my available hours",
               "Remove a task", "Cancel a fixed event"]

    def setUp(self):
        self.state = {}
        generate(self.state, preset="medium", seed=2)

    def test_the_menu_matches_the_app(self):
        fake = run_app(FakeStreamlit(self.state))
        # the app's own list, read from its source, must match what we test
        source = (ROOT / "app.py").read_text(encoding="utf-8")
        for kind in self.CHANGES:
            self.assertIn(f'"{kind}"', source)

    def test_every_kind_of_change_runs_without_crashing(self):
        for kind in self.CHANGES:
            with self.subTest(kind=kind):
                self.state["repair"] = None
                # the hours form starts at the current hours, so give it a real change
                times = {"My day ends at": datetime.time(20, 0)}
                fake = run_app(FakeStreamlit(
                    self.state, clicks=["Repair my schedule"],
                    selections={"What changed?": kind}, times=times))
                self.assertIsNotNone(self.state["repair"], fake.shown)
                best = self.state["repair"]["best"]
                self.assertIn(best.status, ("valid", "infeasible"))
                # draw the result page too
                shown = run_app(FakeStreamlit(self.state, selections={"What changed?": kind},
                                              times=times))
                if best.status == "infeasible":
                    self.assertTrue(any("no valid schedule" in m for m in shown.kinds("error")))
                else:
                    self.assertIn("Keep this schedule", shown.buttons())

    def test_removing_a_task(self):
        victim = self.state["problem"].tasks[0].id
        run_app(FakeStreamlit(self.state, clicks=["Repair my schedule"],
                              selections={"What changed?": "Remove a task",
                                          "Which task should be removed?": victim}))
        problem = self.state["repair"]["change"].problem
        self.assertNotIn(victim, problem.task_ids())
        self.assertEqual(self.state["repair"]["best"].status, "valid")

    def test_cancelling_a_fixed_event(self):
        before = len(self.state["problem"].blocks)
        run_app(FakeStreamlit(self.state, clicks=["Repair my schedule"],
                              selections={"What changed?": "Cancel a fixed event"}))
        self.assertEqual(len(self.state["repair"]["change"].problem.blocks), before - 1)

    def test_changing_the_hours(self):
        run_app(FakeStreamlit(
            self.state, clicks=["Repair my schedule"],
            selections={"What changed?": "Change my available hours"},
            times={"My day ends at": datetime.time(20, 0)}))
        self.assertEqual(self.state["repair"]["change"].problem.day_end, 1200)

    def test_impossible_change_is_reported_not_raised(self):
        fake = run_app(FakeStreamlit(
            self.state, clicks=["Repair my schedule"],
            times={"From": datetime.time(16, 0), "To": datetime.time(15, 0)}))
        self.assertTrue(any("not possible" in m for m in fake.kinds("error")))
        self.assertIsNone(self.state["repair"])

    def test_duplicate_task_name_is_reported(self):
        existing = self.state["problem"].tasks[0].id
        fake = run_app(FakeStreamlit(
            self.state, clicks=["Repair my schedule"],
            selections={"What changed?": "A new task"}, texts={"Task name": existing}))
        self.assertTrue(any("already a task" in m for m in fake.kinds("error")))
        self.assertIsNone(self.state["repair"])


FULL_DAY = Problem(540, 840, (Task("a", 120), Task("b", 120), Task("c", 60)))


class InfeasibleRepairTest(unittest.TestCase):
    """An exactly full day where one task is made longer: nothing fits."""

    def setUp(self):
        self.state = {}
        describe(self.state, [translation_reply(FULL_DAY)])
        run_app(FakeStreamlit(
            self.state, clicks=["Repair my schedule"],
            selections={"What changed?": "A task takes longer", "Which task?": "c"},
            numbers={"It now takes (minutes)": 90}))

    def test_fixes_are_offered_instead_of_a_dead_end(self):
        repair = self.state["repair"]
        self.assertEqual(repair["best"].status, "infeasible")
        kinds = [fix.kind for fix in repair["fixes"]]
        self.assertEqual(kinds[:2], ["extend_day", "shorten_task"])
        self.assertEqual(repair["focus"], "c")

        shown = run_app(FakeStreamlit(self.state, selections={"What changed?": "A task takes longer"}))
        self.assertTrue(any("no valid schedule" in m for m in shown.kinds("error")))
        for fix in repair["fixes"]:
            self.assertIn(f"Apply: {fix.text}", shown.buttons())
        self.assertNotIn("Keep this schedule", shown.buttons())

    def test_applying_a_fix_gives_a_valid_repair(self):
        first_fix = self.state["repair"]["fixes"][0]
        run_app(FakeStreamlit(self.state, clicks=[f"Apply: {first_fix.text}"],
                              selections={"What changed?": "A task takes longer"}))
        repair = self.state["repair"]
        self.assertEqual(repair["best"].status, "valid")
        self.assertIn("now needs 90 minutes", repair["change"].description)
        self.assertIn("Available hours now end", repair["change"].description)

        run_app(FakeStreamlit(self.state, clicks=["Keep this schedule"]))
        self.assertEqual(self.state["problem"].day_end, first_fix.change.problem.day_end)

    def test_applying_each_kind_of_fix_works(self):
        for index, fix in enumerate(self.state["repair"]["fixes"]):
            with self.subTest(fix=fix.text):
                state = {"problem": self.state["problem"], "plan": self.state["plan"],
                         "repair": self.state["repair"], "version": 1}
                run_app(FakeStreamlit(state, clicks=[f"Apply: {fix.text}"],
                                      selections={"What changed?": "A task takes longer"}))
                self.assertEqual(state["repair"]["best"].status, "valid")


class EditSeveralThingsTest(unittest.TestCase):
    def setUp(self):
        self.state = {}
        generate(self.state, preset="easy", seed=3)
        self.tasks = [t.id for t in self.state["problem"].tasks]

    def test_nothing_changed_is_reported(self):
        fake = run_app(FakeStreamlit(self.state, clicks=["Repair with these edits"]))
        self.assertTrue(any("Nothing was changed" in m for m in fake.kinds("error")))
        self.assertIsNone(self.state["repair"])

    def test_removing_and_shortening_in_one_repair(self):
        victim, shorter = self.tasks[0], self.tasks[1]
        original = self.state["problem"].task(shorter).duration
        run_app(FakeStreamlit(
            self.state, clicks=["Repair with these edits"],
            checks={f"Remove {victim.replace('_', ' ')}": True},
            numbers={f"Minutes for {shorter.replace('_', ' ')}": 15}))
        change = self.state["repair"]["change"]
        self.assertNotIn(victim, change.problem.task_ids())
        self.assertEqual(change.problem.task(shorter).duration, 15)
        self.assertIn("was removed", change.description)
        self.assertIn("now takes 15 minutes", change.description)
        self.assertNotEqual(original, 15)
        self.assertEqual(self.state["repair"]["best"].status, "valid")

    def test_cancelling_an_event_and_changing_the_hours(self):
        block = self.state["problem"].blocks[0]
        label = f"Cancel {block.label} ({assistant.fmt_clock(block.start)}-{assistant.fmt_clock(block.end)})"
        run_app(FakeStreamlit(
            self.state, clicks=["Repair with these edits"],
            checks={label: True}, times={"Day ends at": datetime.time(19, 0)}))
        problem = self.state["repair"]["change"].problem
        self.assertEqual(problem.blocks, ())
        self.assertEqual(problem.day_end, 1140)

    def test_edit_widgets_get_fresh_keys_after_the_schedule_changes(self):
        # widgets are keyed by the schedule's version, so edited values from an
        # earlier schedule can never leak into a new one
        before = self.state["version"]
        generate(self.state, seed=5)
        self.assertGreater(self.state["version"], before)

    def test_a_deadline_can_be_removed(self):
        with_deadline = next(t.id for t in self.state["problem"].tasks if t.deadline is not None)
        run_app(FakeStreamlit(
            self.state, clicks=["Repair with these edits"],
            checks={f"Deadline for {with_deadline.replace('_', ' ')}": False}))
        change = self.state["repair"]["change"]
        self.assertIsNone(change.problem.task(with_deadline).deadline)
        self.assertIn("no longer has a deadline", change.description)


class DescribeModeTest(unittest.TestCase):
    DAY = Problem(540, 1080, (Task("write_report", 120, deadline=720), Task("gym", 60)))

    def test_description_becomes_a_verified_schedule(self):
        state = {}
        fake, llm = describe(state, [translation_reply(self.DAY)])
        self.assertEqual(state["problem"], self.DAY)
        self.assertIsNotNone(state["plan"])
        self.assertIn("I'm available from 9:00 AM", llm.prompts[0])      # the sample text
        self.assertEqual(fake.kinds("error"), [])
        self.assertTrue(any("built and verified" in m for m in fake.kinds("toast")))

    def test_try_an_example_fills_the_text_box(self):
        state = {"description": "something else"}
        run_app(FakeStreamlit(state, clicks=["Try an example"], mode="Describe my day"))
        self.assertIn("team meeting", state["description"])

    def test_unreadable_translation_shows_errors_and_no_schedule(self):
        state = {}
        fake, _ = describe(state, ["Sorry, no."])
        self.assertTrue(fake.kinds("error"))
        self.assertNotIn("problem", state)

    def test_unreachable_model(self):
        fake, _ = describe({}, [])
        self.assertTrue(any("could not be reached" in m for m in fake.kinds("error")))

    def test_missing_api_key_is_explained(self):
        with mock.patch("scheduler.llm.make_llm_from_env",
                        side_effect=LLMConfigError("GEMINI_API_KEY is not set.")):
            fake = run_app(FakeStreamlit({}, clicks=["Build my schedule"], mode="Describe my day"))
        self.assertTrue(any("not set up" in m for m in fake.kinds("error")))

    def test_impossible_day_is_shown_without_a_schedule(self):
        impossible = Problem(540, 600, (Task("a", 90),))
        state = {}
        fake, _ = describe(state, [translation_reply(impossible)])
        self.assertTrue(fake.kinds("error"))
        self.assertEqual(state["problem"], impossible)
        self.assertIsNone(state["plan"])
        shown = run_app(FakeStreamlit(state, mode="Describe my day"))
        self.assertTrue(any("No schedule can satisfy" in m for m in shown.kinds("warning")))
        self.assertNotIn("3 · Something changed?", shown.kinds("subheader"))


class SuggestedLengthsTest(unittest.TestCase):
    """Tasks without a length: the AI suggests, the person confirms."""

    def reply(self, durations):
        tasks = [{"id": name, "duration_minutes": minutes} for name, minutes in zip(
            ["ml_proj", "dl_proj", "ai_proj", "study_for_finals"], durations)]
        return json.dumps({"day_start": "12:00", "day_end": "26:00",
                           "blocks": [], "tasks": tasks})

    ESTIMATES = json.dumps({"ml_proj": 180, "dl_proj": 180, "ai_proj": 120})

    def test_suggest_then_confirm_then_a_1_am_event(self):
        state = {}
        describe(state, [self.reply([None, None, None, 240]), self.ESTIMATES])
        self.assertIsNotNone(state["draft"])
        self.assertNotIn("plan", state)

        shown = run_app(FakeStreamlit(state, mode="Describe my day"))
        self.assertIn("How long should each task take?", shown.kinds("subheader"))
        self.assertTrue(any("suggested by the AI" in m for m in shown.kinds("info")))
        self.assertIn("Build schedule with these lengths", shown.buttons())
        self.assertTrue(any("480 minutes" in m for m in shown.kinds("caption") if m))

        run_app(FakeStreamlit(state, mode="Describe my day",
                              clicks=["Build schedule with these lengths"],
                              numbers={"ml proj (minutes)": 150}))
        durations = {t.id: t.duration for t in state["problem"].tasks}
        self.assertEqual(durations, {"ml_proj": 150, "dl_proj": 180, "ai_proj": 120,
                                     "study_for_finals": 240})
        self.assertEqual(state["problem"].day_end, 1560)
        self.assertIsNotNone(state["plan"])
        self.assertIsNone(state["draft"])

        # a 1-2 AM call: typed as clock times, understood as the next morning
        run_app(FakeStreamlit(
            state, clicks=["Repair my schedule"], mode="Describe my day",
            times={"From": datetime.time(1, 0), "To": datetime.time(2, 0)}))
        added = state["repair"]["change"].problem.blocks[-1]
        self.assertEqual((added.start, added.end), (1500, 1560))

    def test_lengths_that_do_not_fit_keep_the_draft_open(self):
        state = {}
        describe(state, [self.reply([None, None, None, 240]), self.ESTIMATES])
        fake = run_app(FakeStreamlit(
            state, mode="Describe my day", clicks=["Build schedule with these lengths"],
            numbers={"ml proj (minutes)": 600, "dl proj (minutes)": 600, "ai proj (minutes)": 600}))
        self.assertTrue(any("No schedule can satisfy" in m for m in fake.kinds("error")))
        self.assertIsNotNone(state["draft"])                       # still editable
        self.assertNotIn("plan", state)

    def test_estimates_that_cannot_be_read_fall_back_to_an_even_split(self):
        state = {}
        describe(state, [self.reply([None, None, None, 240]), "no idea"])
        self.assertEqual(state["draft"].source, "even split")
        shown = run_app(FakeStreamlit(state, mode="Describe my day"))
        self.assertTrue(any("could not get suggestions" in m for m in shown.kinds("info")))

    def test_a_new_description_gets_fresh_length_widgets(self):
        state = {}
        describe(state, [self.reply([None, None, None, 240]), self.ESTIMATES])
        first = state["draft_id"]
        describe(state, [self.reply([None, None, None, 240]), self.ESTIMATES])
        self.assertGreater(state["draft_id"], first)


if __name__ == "__main__":
    unittest.main()
