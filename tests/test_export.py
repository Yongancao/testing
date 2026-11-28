import csv
import datetime
import io
import unittest

from scheduler.export import schedule_to_csv, schedule_to_ics

DAY = datetime.date(2026, 11, 25)
NOW = datetime.datetime(2026, 11, 25, 9, 30, 0)
PLAN = [
    {"task_id": "send_email", "start": 780, "end": 795},
    {"task_id": "write_report", "start": 540, "end": 660},
]


def events(text):
    """The VEVENT blocks of a calendar file, as dicts."""
    result, current = [], None
    for line in text.split("\r\n"):
        if line == "BEGIN:VEVENT":
            current = {}
        elif line == "END:VEVENT":
            result.append(current)
            current = None
        elif current is not None and ":" in line:
            key, value = line.split(":", 1)
            current[key] = value
    return result


class CalendarFileTest(unittest.TestCase):
    def setUp(self):
        self.text = schedule_to_ics(PLAN, DAY, now=NOW)

    def test_structure(self):
        self.assertTrue(self.text.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"))
        self.assertTrue(self.text.endswith("END:VCALENDAR\r\n"))
        self.assertEqual(self.text.count("BEGIN:VEVENT"), 2)
        self.assertEqual(self.text.count("END:VEVENT"), 2)

    def test_every_line_ends_with_crlf(self):
        self.assertNotIn("\n", self.text.replace("\r\n", ""))

    def test_events_are_in_time_order_with_the_right_times(self):
        first, second = events(self.text)
        self.assertEqual(first["SUMMARY"], "Write report")
        self.assertEqual((first["DTSTART"], first["DTEND"]),
                         ("20261125T090000", "20261125T110000"))
        self.assertEqual(second["SUMMARY"], "Send email")
        self.assertEqual((second["DTSTART"], second["DTEND"]),
                         ("20261125T130000", "20261125T131500"))
        self.assertEqual(first["DTSTAMP"], "20261125T093000Z")

    def test_times_after_midnight_land_on_the_next_day(self):
        text = schedule_to_ics([{"task_id": "study", "start": 1410, "end": 1530}], DAY, now=NOW)
        event = events(text)[0]
        self.assertEqual((event["DTSTART"], event["DTEND"]),
                         ("20261125T233000", "20261126T013000"))

    def test_ids_are_stable_and_unique(self):
        again = schedule_to_ics(PLAN, DAY, now=NOW)
        self.assertEqual(self.text, again)
        uids = [e["UID"] for e in events(self.text)]
        self.assertEqual(len(set(uids)), 2)
        self.assertNotEqual(uids, [e["UID"] for e in events(
            schedule_to_ics(PLAN, datetime.date(2026, 11, 26), now=NOW))])

    def test_special_characters_are_escaped(self):
        plan = [{"task_id": "call;mom,dad", "start": 60, "end": 90}]
        self.assertIn("SUMMARY:Call\\;mom\\,dad", schedule_to_ics(plan, DAY, now=NOW))

    def test_long_lines_are_folded(self):
        plan = [{"task_id": "x" * 200, "start": 60, "end": 90}]
        text = schedule_to_ics(plan, DAY, now=NOW)
        for line in text.split("\r\n"):
            self.assertLessEqual(len(line), 75)
        unfolded = text.replace("\r\n ", "")
        self.assertIn("SUMMARY:X" + "x" * 199, unfolded)

    def test_empty_plan_is_a_valid_empty_calendar(self):
        text = schedule_to_ics([], DAY, now=NOW)
        self.assertEqual(text.count("VEVENT"), 0)
        self.assertTrue(text.endswith("END:VCALENDAR\r\n"))

    def test_default_timestamp_is_utc_now(self):
        text = schedule_to_ics(PLAN, DAY)
        stamp = events(text)[0]["DTSTAMP"]
        self.assertRegex(stamp, r"^\d{8}T\d{6}Z$")


class CsvTest(unittest.TestCase):
    def test_rows(self):
        rows = list(csv.reader(io.StringIO(schedule_to_csv(PLAN))))
        self.assertEqual(rows[0], ["Task", "Start", "End", "Minutes"])
        self.assertEqual(rows[1], ["write_report", "09:00", "11:00", "120"])
        self.assertEqual(rows[2], ["send_email", "13:00", "13:15", "15"])

    def test_after_midnight_times_are_marked(self):
        text = schedule_to_csv([{"task_id": "a", "start": 1380, "end": 1500}])
        self.assertIn("01:00 (next day)", text)


if __name__ == "__main__":
    unittest.main()
