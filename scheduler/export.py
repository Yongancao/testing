"""Exporting a schedule: a calendar file (.ics) and a CSV table.

The calendar file can be opened by Google Calendar, Apple Calendar or Outlook.
Times are written as "floating" local times (no time zone), so each event
lands at the same clock time wherever the file is opened. A task scheduled
after midnight lands on the following day.
"""

from __future__ import annotations

import csv
import datetime
import hashlib
import io
from typing import Optional

from .problem import fmt_clock, sort_plan


def schedule_to_csv(plan: list) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["Task", "Start", "End", "Minutes"])
    for entry in sort_plan(plan):
        writer.writerow([
            entry["task_id"], fmt_clock(entry["start"]), fmt_clock(entry["end"]),
            entry["end"] - entry["start"],
        ])
    return buffer.getvalue()


def _escape(text: str) -> str:
    """Escape text for an iCalendar value."""
    return (text.replace("\\", "\\\\").replace(";", "\\;")
            .replace(",", "\\,").replace("\n", "\\n"))


def _fold(line: str) -> str:
    """Lines longer than 75 characters continue on the next line (RFC 5545)."""
    if len(line) <= 75:
        return line
    pieces = [line[:75]]
    rest = line[75:]
    while rest:
        pieces.append(" " + rest[:74])
        rest = rest[74:]
    return "\r\n".join(pieces)


def _spoken(task_id: str) -> str:
    words = task_id.replace("_", " ")
    return words[:1].upper() + words[1:]


def schedule_to_ics(
    plan: list,
    day: datetime.date,
    now: Optional[datetime.datetime] = None,
    calendar_name: str = "Schedule",
) -> str:
    """One calendar event per task, on `day`."""
    stamp = (now or datetime.datetime.now(datetime.timezone.utc)).strftime(
        "%Y%m%dT%H%M%SZ"
    )
    midnight = datetime.datetime.combine(day, datetime.time())

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Schedule Repair Assistant//EN",
        "CALSCALE:GREGORIAN",
        f"X-WR-CALNAME:{_escape(calendar_name)}",
    ]
    for entry in sort_plan(plan):
        start = midnight + datetime.timedelta(minutes=entry["start"])
        end = midnight + datetime.timedelta(minutes=entry["end"])
        uid = hashlib.sha1(
            f"{day}|{entry['task_id']}|{entry['start']}".encode("utf-8")
        ).hexdigest()[:20]
        lines += [
            "BEGIN:VEVENT",
            f"UID:{uid}@schedule-repair-assistant",
            f"DTSTAMP:{stamp}",
            f"DTSTART:{start:%Y%m%dT%H%M%S}",
            f"DTEND:{end:%Y%m%dT%H%M%S}",
            f"SUMMARY:{_escape(_spoken(entry['task_id']))}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"
