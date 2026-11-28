import json
import unittest
from types import SimpleNamespace

from scheduler.assistant import (
    add_event,
    add_task,
    apply_lengths,
    combine,
    extend_task,
    finish_draft,
    minutes_from_clock,
    normalize_id,
    plan_from_description,
    problem_tables,
    rebuild_problem,
    remove_event,
    remove_task,
    schedule_table,
    set_hours,
    shorten_day,
    suggest_fixes,
    summary_stats,
    tighten_deadline,
)
from scheduler.checker import check_plan
from scheduler.llm import FakeLLM
from scheduler.problem import Block, Problem, ProblemError, Task
from scheduler.solver import repair, solve
from tests.helpers import translation_reply

DAY = Problem(
    540, 1080,
    (Task("write_report", 120, deadline=720),
     Task("send_email", 15, depends_on=("write_report",)),
     Task("gym", 60, earliest_start=840)),
    (Block(780, 840, "team_meeting"),),
)


class PlanFromDescriptionTest(unittest.TestCase):
    def test_builds_a_verified_schedule(self):
        result = plan_from_description("whatever the user typed", FakeLLM([translation_reply(DAY)]))
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.problem, DAY)
        self.assertTrue(check_plan(DAY, result.plan).valid)

    def test_the_users_text_reaches_the_model(self):
        llm = FakeLLM([translation_reply(DAY)])
        plan_from_description("I want to do my taxes", llm)
        self.assertIn("I want to do my taxes", llm.prompts[0])

    def test_unreadable_reply(self):
        result = plan_from_description("x", FakeLLM(["Sorry, I can't."]))
        self.assertEqual(result.status, "translation_failed")
        self.assertIsNone(result.problem)
        self.assertIsNone(result.plan)
        self.assertIn("could not understand", result.messages[0])

    def test_model_unavailable(self):
        result = plan_from_description("x", FakeLLM([]))
        self.assertEqual(result.status, "error")
        self.assertIn("could not be reached", result.messages[0])

    def test_impossible_day(self):
        impossible = Problem(540, 600, (Task("a", 90),))
        result = plan_from_description("x", FakeLLM([translation_reply(impossible)]))
        self.assertEqual(result.status, "infeasible")
        self.assertEqual(result.problem, impossible)
        self.assertIsNone(result.plan)


class ChangesTest(unittest.TestCase):
    def test_normalize_id(self):
        self.assertEqual(normalize_id("Call Mom!"), "call_mom")
        self.assertEqual(normalize_id("  gym  "), "gym")
        with self.assertRaises(ProblemError):
            normalize_id("   !!! ")

    def test_add_event(self):
        change = add_event(DAY, "Dentist", 600, 660)
        self.assertEqual(change.kind, "new_block")
        self.assertEqual(change.problem.blocks[-1], Block(600, 660, "dentist"))
        self.assertIn("dentist from 10:00 to 11:00", change.description)
        self.assertEqual(len(DAY.blocks), 1)            # original untouched

    def test_add_event_with_bad_times(self):
        with self.assertRaises(ProblemError):
            add_event(DAY, "x", 700, 650)

    def test_add_task(self):
        change = add_task(DAY, "Call Mom", 30, deadline=1000)
        self.assertEqual(change.problem.task("call_mom").deadline, 1000)
        self.assertIn("must be done by 16:40", change.description)
        self.assertNotIn("done by", add_task(DAY, "nap", 20).description)

    def test_add_duplicate_task(self):
        with self.assertRaises(ProblemError):
            add_task(DAY, "Gym", 30)

    def test_extend_task(self):
        change = extend_task(DAY, "gym", 90)
        self.assertEqual(change.problem.task("gym").duration, 90)
        self.assertIn("90 minutes instead of 60", change.description)
        with self.assertRaises(KeyError):
            extend_task(DAY, "ghost", 30)

    def test_shorten_day(self):
        change = shorten_day(DAY, 1020)
        self.assertEqual(change.problem.day_end, 1020)
        self.assertIn("end at 17:00 instead of 18:00", change.description)
        with self.assertRaises(ProblemError):
            shorten_day(DAY, 500)

    def test_tighten_deadline(self):
        change = tighten_deadline(DAY, "send_email", 700)
        self.assertEqual(change.problem.task("send_email").deadline, 700)
        with self.assertRaises(KeyError):
            tighten_deadline(DAY, "ghost", 700)

    def test_changes_feed_the_repair_pipeline(self):
        old_plan = solve(DAY).plan
        change = add_event(DAY, "dentist", old_plan[0]["start"], old_plan[0]["start"] + 60)
        result = repair(change.problem, old_plan)
        self.assertEqual(result.status, "solved")
        self.assertTrue(check_plan(change.problem, result.plan).valid)
        self.assertGreaterEqual(result.moved, 1)


class TablesTest(unittest.TestCase):
    def test_schedule_table(self):
        plan = solve(DAY).plan
        rows = schedule_table(plan)
        self.assertEqual([r["Task"] for r in rows],
                         [e["task_id"] for e in sorted(plan, key=lambda e: e["start"])])
        self.assertEqual(rows[0]["Start"], "09:00")
        self.assertTrue(all(r["Note"] == "" for r in rows))

    def test_schedule_table_marks_moved_and_new_tasks(self):
        old = [{"task_id": "a", "start": 540, "end": 600},
               {"task_id": "b", "start": 600, "end": 660}]
        new = [{"task_id": "a", "start": 540, "end": 600},
               {"task_id": "b", "start": 660, "end": 720},
               {"task_id": "c", "start": 720, "end": 750}]
        notes = {r["Task"]: r["Note"] for r in schedule_table(new, old)}
        self.assertEqual(notes, {"a": "", "b": "moved (was 10:00)", "c": "new"})

    def test_problem_tables(self):
        events, tasks = problem_tables(DAY)
        self.assertEqual(events, [{"Event": "team_meeting", "From": "13:00", "To": "14:00"}])
        by_name = {t["Task"]: t for t in tasks}
        self.assertEqual(by_name["write_report"]["Done by"], "12:00")
        self.assertEqual(by_name["gym"]["Not before"], "14:00")
        self.assertEqual(by_name["send_email"]["After"], "write_report")
        self.assertEqual(by_name["gym"]["After"], "")


def user_reply(durations):
    """What a model might return for: 3 projects, study ~4 hours, noon to 2 AM."""
    tasks = [{"id": "ml_proj", "duration_minutes": durations[0]},
             {"id": "dl_proj", "duration_minutes": durations[1]},
             {"id": "ai_proj", "duration_minutes": durations[2]},
             {"id": "study_for_finals", "duration_minutes": 240}]
    return json.dumps({"day_start": "12:00", "day_end": "26:00",
                       "blocks": [], "tasks": tasks})


class OvernightAndMissingInfoTest(unittest.TestCase):
    def test_missing_durations_can_be_asked_for_instead_of_suggested(self):
        result = plan_from_description(
            "x", FakeLLM([user_reply([None, None, None])]), suggest_lengths=False)
        self.assertEqual(result.status, "translation_failed")
        self.assertEqual(len(result.messages), 1)
        message = result.messages[0]
        self.assertIn("how long these take", message)
        self.assertIn("ml proj, dl proj, ai proj", message)
        self.assertNotIn("1440", message)

    def test_a_day_ending_at_2_am_works(self):
        result = plan_from_description("x", FakeLLM([user_reply([180, 180, 120])]))
        self.assertEqual(result.status, "ok")
        self.assertEqual((result.problem.day_start, result.problem.day_end), (720, 1560))
        self.assertTrue(check_plan(result.problem, result.plan).valid)

    def test_a_too_full_night_is_reported_as_infeasible(self):
        result = plan_from_description("x", FakeLLM([user_reply([400, 400, 400])]))
        self.assertEqual(result.status, "infeasible")

    def test_tables_mark_times_after_midnight(self):
        rows = schedule_table([{"task_id": "a", "start": 1380, "end": 1500}])
        self.assertEqual((rows[0]["Start"], rows[0]["End"]), ("23:00", "01:00 (next day)"))

    def test_clock_times_in_an_overnight_day(self):
        night = Problem(720, 1560, (Task("a", 30),))
        day = Problem(720, 1080, (Task("a", 30),))
        clock = lambda h, m: SimpleNamespace(hour=h, minute=m)
        self.assertEqual(minutes_from_clock(clock(15, 30), night), 930)    # afternoon
        self.assertEqual(minutes_from_clock(clock(1, 0), night), 1500)     # 1 AM next day
        self.assertEqual(minutes_from_clock(clock(0, 0), night), 1440)     # midnight
        self.assertEqual(minutes_from_clock(clock(12, 0), night), 720)     # start of day
        self.assertEqual(minutes_from_clock(clock(1, 0), day), 60)         # normal day


class LengthSuggestionTest(unittest.TestCase):
    """Tasks without a length: the AI suggests one that fits, the person confirms."""

    ESTIMATES = json.dumps({"ml_proj": 180, "dl_proj": 180, "ai_proj": 120})

    def start(self, estimate_reply, **kwargs):
        llm = FakeLLM([user_reply([None, None, None]), estimate_reply])
        return plan_from_description("my own words", llm, **kwargs), llm

    def test_a_draft_with_ai_suggestions(self):
        result, llm = self.start(self.ESTIMATES)
        self.assertEqual(result.status, "needs_lengths")
        draft = result.draft
        self.assertEqual(draft.missing, ("ml_proj", "dl_proj", "ai_proj"))
        self.assertEqual(draft.estimates, {"ml_proj": 180, "dl_proj": 180, "ai_proj": 120})
        self.assertEqual((draft.source, draft.scaled), ("ai", False))
        self.assertIn("suggested by the AI", draft.note)
        self.assertEqual(result.messages, (draft.note,))
        self.assertIsNone(result.plan)
        self.assertEqual(len(llm.prompts), 2)
        self.assertIn("my own words", llm.prompts[1])          # the estimator sees the text
        self.assertIn("Time left for the tasks that need a length", llm.prompts[1])

    def test_suggestions_too_long_for_the_free_time_are_scaled_down(self):
        # 14 h window, 4 h of studying known -> 10 h (600 min) left
        result, _ = self.start(json.dumps({"ml_proj": 400, "dl_proj": 400, "ai_proj": 400}))
        draft = result.draft
        self.assertTrue(draft.scaled)
        self.assertLessEqual(sum(draft.estimates.values()), 600)
        self.assertIn("scaled them down", draft.note)

    def test_unusable_suggestions_fall_back_to_an_even_split(self):
        result, _ = self.start("sorry, no idea")
        draft = result.draft
        self.assertEqual(draft.source, "even split")
        self.assertEqual(set(draft.estimates.values()), {195})       # 600 / 3 -> 200 -> 195
        self.assertIn("could not get suggestions", draft.note)

    def test_an_unreachable_estimator_also_falls_back(self):
        llm = FakeLLM([user_reply([None, None, None])])              # 2nd call errors out
        result = plan_from_description("x", llm)
        self.assertEqual(result.status, "needs_lengths")
        self.assertEqual(result.draft.source, "even split")

    def test_only_tasks_without_a_length_are_estimated(self):
        result, _ = self.start(json.dumps({"ml_proj": 90, "dl_proj": 90, "ai_proj": 90, "study_for_finals": 5}))
        self.assertNotIn("study_for_finals", result.draft.estimates)

    def test_confirming_the_lengths_builds_a_verified_schedule(self):
        result, _ = self.start(self.ESTIMATES)
        final = finish_draft(result.draft, {"ml_proj": 180, "dl_proj": 120, "ai_proj": 90})
        self.assertEqual(final.status, "ok")
        durations = {t.id: t.duration for t in final.problem.tasks}
        self.assertEqual(durations, {"ml_proj": 180, "dl_proj": 120, "ai_proj": 90,
                                     "study_for_finals": 240})
        self.assertTrue(check_plan(final.problem, final.plan).valid)

    def test_lengths_that_do_not_fit_are_reported(self):
        result, _ = self.start(self.ESTIMATES)
        final = finish_draft(result.draft, {"ml_proj": 600, "dl_proj": 600, "ai_proj": 600})
        self.assertEqual(final.status, "infeasible")

    def test_invalid_lengths_are_reported_not_raised(self):
        result, _ = self.start(self.ESTIMATES)
        final = finish_draft(result.draft, {"ml_proj": 0, "dl_proj": 60, "ai_proj": 60})
        self.assertEqual(final.status, "error")
        self.assertIn("not valid", final.messages[0])

    def test_apply_lengths_leaves_other_tasks_alone(self):
        changed = apply_lengths(DAY, {"gym": 45})
        self.assertEqual(changed.task("gym").duration, 45)
        self.assertEqual(changed.task("write_report"), DAY.task("write_report"))


class MoreChangesTest(unittest.TestCase):
    def test_set_hours(self):
        change = set_hours(DAY, 600, 1020)
        self.assertEqual((change.problem.day_start, change.problem.day_end), (600, 1020))
        self.assertIn("start at 10:00 instead of 09:00", change.description)
        self.assertIn("end at 17:00 instead of 18:00", change.description)
        self.assertEqual(change.kind, "change_hours")

    def test_set_hours_single_end(self):
        description = set_hours(DAY, DAY.day_start, 1140).description
        self.assertNotIn("start at", description)

    def test_set_hours_rejects_no_change_and_bad_hours(self):
        with self.assertRaises(ProblemError):
            set_hours(DAY, DAY.day_start, DAY.day_end)
        with self.assertRaises(ProblemError):
            set_hours(DAY, 900, 800)

    def test_remove_task_drops_dependencies_on_it(self):
        change = remove_task(DAY, "write_report")
        self.assertEqual(change.problem.task_ids(), ["send_email", "gym"])
        self.assertEqual(change.problem.task("send_email").depends_on, ())
        self.assertIn("no longer wait for it: send_email", change.description)
        self.assertEqual(change.kind, "remove_task")
        self.assertEqual(DAY.task("send_email").depends_on, ("write_report",))   # untouched

    def test_remove_a_task_nobody_depends_on(self):
        change = remove_task(DAY, "gym")
        self.assertNotIn("no longer wait", change.description)
        self.assertEqual(len(change.problem.tasks), 2)

    def test_remove_unknown_task(self):
        with self.assertRaises(KeyError):
            remove_task(DAY, "ghost")

    def test_remove_the_last_task_leaves_an_empty_day(self):
        one = Problem(540, 600, (Task("a", 30),))
        self.assertEqual(remove_task(one, "a").problem.tasks, ())

    def test_remove_event(self):
        change = remove_event(DAY, 0)
        self.assertEqual(change.problem.blocks, ())
        self.assertIn("team_meeting", change.description)
        self.assertIn("13:00 to 14:00", change.description)
        with self.assertRaises(IndexError):
            remove_event(DAY, 3)


class RebuildProblemTest(unittest.TestCase):
    def test_several_edits_at_once(self):
        change = rebuild_problem(
            DAY, 540, 1140,
            task_edits={
                "write_report": {"duration": 90},
                "gym": {"deadline": 1000},
                "send_email": {"remove": True},
            },
            keep_events=[False],
        )
        problem = change.problem
        self.assertEqual(problem.day_end, 1140)
        self.assertEqual(problem.task("write_report").duration, 90)
        self.assertEqual(problem.task("gym").deadline, 1000)
        self.assertNotIn("send_email", problem.task_ids())
        self.assertEqual(problem.blocks, ())
        for expected in ("Available hours are now 09:00 to 19:00",
                         "'write_report' now takes 90 minutes instead of 120",
                         "'gym' must now be finished by 16:40",
                         "'send_email' was removed", "'team_meeting' was cancelled"):
            self.assertIn(expected, change.description)
        self.assertEqual(change.kind, "edit_day")

    def test_removing_a_task_frees_the_tasks_waiting_for_it(self):
        change = rebuild_problem(DAY, 540, 1080, {"write_report": {"remove": True}})
        self.assertEqual(change.problem.task("send_email").depends_on, ())

    def test_deadline_can_be_cleared(self):
        change = rebuild_problem(DAY, 540, 1080, {"write_report": {"deadline": None}})
        self.assertIsNone(change.problem.task("write_report").deadline)
        self.assertIn("no longer has a deadline", change.description)

    def test_nothing_changed_is_an_error(self):
        with self.assertRaises(ProblemError):
            rebuild_problem(DAY, DAY.day_start, DAY.day_end)
        with self.assertRaises(ProblemError):
            rebuild_problem(DAY, 540, 1080, {"gym": {"duration": 60}})   # same value

    def test_invalid_edits_raise(self):
        with self.assertRaises(ProblemError):
            rebuild_problem(DAY, 540, 1080, {"gym": {"duration": 0}})
        with self.assertRaises(ProblemError):
            rebuild_problem(DAY, 900, 800)

    def test_wrong_number_of_event_flags(self):
        with self.assertRaises(ValueError):
            rebuild_problem(DAY, 540, 1080, keep_events=[True, True])


class SuggestFixesTest(unittest.TestCase):
    """A day that is exactly full; then 'c' is made 30 minutes longer."""

    FULL = Problem(540, 840, (Task("a", 120), Task("b", 120), Task("c", 60)))   # 300 of 300
    TOO_LONG = extend_task(FULL, "c", 90).problem                              # 330 of 300

    def test_the_changed_day_really_has_no_schedule(self):
        self.assertFalse(solve(self.TOO_LONG).solved)

    def test_all_three_kinds_of_fix_are_offered(self):
        fixes = suggest_fixes(self.TOO_LONG, focus_task="c")
        kinds = [f.kind for f in fixes]
        self.assertEqual(kinds[:2], ["extend_day", "shorten_task"])
        self.assertEqual(kinds.count("remove_task"), 3)

    def test_every_fix_really_works(self):
        for fix in suggest_fixes(self.TOO_LONG, focus_task="c"):
            with self.subTest(fix=fix.text):
                self.assertTrue(solve(fix.change.problem).solved)

    def test_extension_is_the_smallest_that_works(self):
        fix = suggest_fixes(self.TOO_LONG)[0]
        self.assertEqual(fix.kind, "extend_day")
        self.assertEqual(fix.change.problem.day_end, 870)            # +30 minutes
        self.assertIn("+30 min", fix.text)
        shorter = Problem(540, 855, self.TOO_LONG.tasks)
        self.assertFalse(solve(shorter).solved)                       # 15 is not enough

    def test_shortening_gives_the_longest_length_that_fits(self):
        fix = [f for f in suggest_fixes(self.TOO_LONG, focus_task="c")
               if f.kind == "shorten_task"][0]
        self.assertEqual(fix.change.problem.task("c").duration, 60)
        self.assertIn("60 minutes instead of 90", fix.text)

    def test_removals_are_listed_shortest_first(self):
        removals = [f for f in suggest_fixes(self.TOO_LONG) if f.kind == "remove_task"]
        self.assertEqual([f.text.split("'")[1] for f in removals], ["c", "a", "b"])

    def test_only_removals_that_make_it_fit_are_offered(self):
        # 80 minutes of work in a 60 minute day: only dropping the big task helps
        problem = Problem(540, 600, (Task("big", 50), Task("s1", 10), Task("s2", 10), Task("s3", 10)))
        self.assertFalse(solve(problem).solved)
        removals = [f.text.split("'")[1] for f in suggest_fixes(problem) if f.kind == "remove_task"]
        self.assertEqual(removals, ["big"])

    def test_no_extension_when_the_day_cannot_grow(self):
        # already ends at 48:00, the latest allowed time
        crowded = Problem(1400, 2880, (Task("a", 800), Task("b", 800)))
        self.assertFalse(solve(crowded).solved)
        kinds = [f.kind for f in suggest_fixes(crowded)]
        self.assertNotIn("extend_day", kinds)
        self.assertEqual(kinds.count("remove_task"), 2)

    def test_a_day_that_already_fits_has_no_extension_or_shortening(self):
        kinds = [f.kind for f in suggest_fixes(self.FULL, focus_task="c")]
        self.assertNotIn("extend_day", kinds)

    def test_combine_joins_the_descriptions(self):
        first = extend_task(self.FULL, "c", 90)
        fix = suggest_fixes(first.problem, focus_task="c")[0]
        both = combine(first, fix.change)
        self.assertIn("now needs 90 minutes", both.description)
        self.assertIn("Available hours now end", both.description)
        self.assertEqual(both.problem, fix.change.problem)


class SummaryStatsTest(unittest.TestCase):
    def test_stats(self):
        plan = solve(DAY).plan
        stats = summary_stats(DAY, plan)
        self.assertEqual(stats["tasks"], 3)
        self.assertEqual(stats["free"], "8h 00m")                 # 9 h minus the 1 h meeting
        self.assertEqual(stats["used"], "3h 15m")
        self.assertEqual(stats["percent"], 41)
        self.assertRegex(stats["finish"], r"^\d\d:\d\d$")

    def test_empty_plan(self):
        stats = summary_stats(DAY, [])
        self.assertEqual((stats["tasks"], stats["used"], stats["percent"]), (0, "0m", 0))
        self.assertEqual(stats["finish"], "09:00")


class MidnightClockTest(unittest.TestCase):
    def test_00_00_is_the_end_of_a_day_that_ends_at_midnight(self):
        day = Problem(540, 1440, (Task("a", 30),))
        clock = lambda h, m: SimpleNamespace(hour=h, minute=m)
        self.assertEqual(minutes_from_clock(clock(0, 0), day), 1440)
        self.assertEqual(minutes_from_clock(clock(23, 30), day), 1410)

    def test_00_00_stays_zero_in_a_day_that_ends_earlier(self):
        day = Problem(540, 1080, (Task("a", 30),))
        self.assertEqual(minutes_from_clock(SimpleNamespace(hour=0, minute=0), day), 0)


if __name__ == "__main__":
    unittest.main()
