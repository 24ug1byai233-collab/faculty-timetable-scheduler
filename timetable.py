"""Timetable data helpers, slot definitions, and hard-constraint validation."""

from __future__ import annotations

from collections import Counter
from typing import Any

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")
PERIODS = (
    "08:30-09:25",
    "09:25-10:20",
    "10:40-11:35",
    "11:35-12:30",
    "13:25-14:20",
    "14:20-15:15",
    "15:15-16:10",
)
BREAKS = (
    {"name": "Tea Break", "time": "10:20-10:40", "after_period": 2},
    {"name": "Lunch Break", "time": "12:30-13:25", "after_period": 4},
)
MAX_DAILY_PERIODS = 6
SLOTS = [
    {
        "slot_id": f"{day[:3]}|{period}",
        "day": day,
        "period": period,
        "period_number": period_number,
    }
    for day in WEEKDAYS
    for period_number, period in enumerate(PERIODS, start=1)
]
SLOT_BY_ID = {slot["slot_id"]: slot for slot in SLOTS}
SLOT_BY_DAY_PERIOD = {
    (slot["day"], slot["period_number"]): slot["slot_id"] for slot in SLOTS
}


class SchedulingError(ValueError):
    """Raised when supplied college data cannot produce a valid timetable."""


def subject_sections(subject: dict[str, Any]) -> list[str]:
    """Return sections for a subject, supporting old single-section records."""
    raw_sections = (
        subject["sections"]
        if "sections" in subject
        else [subject.get("section", "")]
    )
    if not isinstance(raw_sections, list):
        return []
    return [str(section).strip() for section in raw_sections if str(section).strip()]


def faculty_display_name(faculty: dict[str, Any]) -> str:
    """Combine an optional academic title with the preserved faculty name."""
    title = str(faculty.get("title", "")).strip()
    name = str(faculty.get("name", "")).strip()
    return f"{title} {name}".strip()


def active_weekdays(settings: dict[str, Any] | None = None) -> tuple[str, ...]:
    """Return the six working days used by the college timetable."""
    del settings
    return WEEKDAYS


def active_slots(settings: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Return slots available for the current Saturday rule."""
    weekdays = set(active_weekdays(settings))
    return [slot for slot in SLOTS if slot["day"] in weekdays]


def is_main_subject(event: dict[str, Any]) -> bool:
    """Return whether a course occupies a normal academic subject slot."""
    return str(event.get("course_type", "Theory")) in {
        "Theory",
        "Lab",
        "Mini Project",
    }


def _section_faculty_ids(
    subject: dict[str, Any],
    section: str,
) -> list[str]:
    mapping = subject.get("section_faculty", {})
    raw = (
        mapping.get(section, subject.get("faculty_id", ""))
        if isinstance(mapping, dict)
        else subject.get("faculty_id", "")
    )
    if isinstance(raw, list):
        return [str(faculty_id).strip() for faculty_id in raw if str(faculty_id).strip()]
    return [str(raw).strip()] if str(raw).strip() else []


def _batch_for_section(subject: dict[str, Any], section: str) -> str:
    batch = subject.get("batch", "")
    if isinstance(batch, dict):
        return str(batch.get(section, "")).strip()
    return str(batch).strip()


def build_events(
    subjects: list[dict[str, Any]],
    faculties: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Expand subject requirements into section-specific scheduling events."""
    faculty_by_id = {faculty["faculty_id"]: faculty for faculty in faculties}
    events: list[dict[str, Any]] = []
    seen_codes: set[str] = set()

    for subject in subjects:
        code = str(subject.get("subject_code", "")).strip()
        if not code:
            raise SchedulingError("Every subject must have a subject code.")
        if code in seen_codes:
            raise SchedulingError(f"Subject code {code} is duplicated.")
        seen_codes.add(code)
        if subject.get("schedule", True) is False:
            continue

        try:
            lecture_count = int(subject.get("weekly_lectures", 0))
        except (TypeError, ValueError) as error:
            raise SchedulingError(f"{code}: weekly lectures must be a whole number.") from error
        if lecture_count < 1:
            raise SchedulingError(f"{code}: weekly lectures must be at least one.")
        try:
            duration = int(subject.get("duration", 1))
        except (TypeError, ValueError) as error:
            raise SchedulingError(f"{code}: duration must be a whole number.") from error
        if duration < 1 or duration > 2:
            raise SchedulingError(f"{code}: duration must be one or two periods.")
        try:
            credits = int(subject.get("credits", 3))
        except (TypeError, ValueError) as error:
            raise SchedulingError(f"{code}: credits must be a whole number.") from error
        if credits < 0:
            raise SchedulingError(f"{code}: credits cannot be negative.")

        course_type = str(subject.get("course_type", "Theory"))
        sections = subject_sections(subject)
        if not sections:
            raise SchedulingError(f"{code}: choose at least one class section.")
        if len(sections) != len(set(sections)):
            raise SchedulingError(f"{code}: section names must be unique.")
        room_type = str(subject.get("room_type", "Classroom")).strip()
        if room_type not in {"Classroom", "Lab"}:
            raise SchedulingError(f"{code}: room type must be Classroom or Lab.")
        try:
            class_size = int(subject.get("class_size", 0) or 0)
        except (TypeError, ValueError) as error:
            raise SchedulingError(f"{code}: class size must be a whole number.") from error
        if class_size < 0:
            raise SchedulingError(f"{code}: class size cannot be negative.")

        for section_index, section in enumerate(sections, start=1):
            assigned_ids = _section_faculty_ids(subject, section)
            qualified = [
                faculty["faculty_id"]
                for faculty in faculties
                if code in faculty.get("subjects", [])
            ]
            if assigned_ids:
                for faculty_id in assigned_ids:
                    if faculty_id not in faculty_by_id:
                        raise SchedulingError(
                            f"{code}: assigned faculty {faculty_id} does not exist."
                        )
                    if faculty_id not in qualified:
                        raise SchedulingError(
                            f"{code}: assigned faculty {faculty_id} is not listed as "
                            "qualified to teach this subject."
                        )
                eligible_faculty = assigned_ids
            else:
                eligible_faculty = qualified
                if not eligible_faculty:
                    raise SchedulingError(
                        f"{code}: add at least one faculty member qualified to teach this subject."
                    )

            for lecture_number in range(1, lecture_count + 1):
                event_id = (
                    f"{code}-{lecture_number:02d}"
                    if len(sections) == 1
                    else f"{code}-S{section_index}-{lecture_number:02d}"
                )
                events.append(
                    {
                        "event_id": event_id,
                        "subject_code": code,
                        "subject_name": str(subject.get("subject_name", code)),
                        "section": section,
                        "room_type": room_type,
                        "class_size": class_size,
                        "eligible_faculty": eligible_faculty,
                        "duration": duration,
                        "credits": credits,
                        "course_type": course_type,
                        "batch": _batch_for_section(subject, section),
                    }
                )
    return events


def validate_timetable(
    rows: list[dict[str, Any]],
    faculties: list[dict[str, Any]],
    rooms: list[dict[str, Any]],
    subjects: list[dict[str, Any]] | None = None,
    settings: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    """Return all hard-constraint violations in a generated timetable."""
    settings = settings or {}
    faculty_by_id = {faculty["faculty_id"]: faculty for faculty in faculties}
    room_by_id = {room["room_id"]: room for room in rooms}
    issues: list[dict[str, str]] = []
    faculty_slots: dict[tuple[str, str], list[str]] = {}
    room_slots: dict[tuple[str, str], list[dict[str, Any]]] = {}
    section_slots: dict[tuple[str, str], list[dict[str, Any]]] = {}
    section_days: dict[tuple[str, str], set[int]] = {}
    subject_days: dict[tuple[str, str, str], int] = Counter()
    workloads: Counter[str] = Counter()
    assigned_faculty: set[str] = set()

    def add_issue(
        kind: str,
        message: str,
        slot_id: str = "",
        faculty_id: str = "",
    ) -> None:
        issues.append(
            {
                "type": kind,
                "message": message,
                "slot_id": slot_id,
                "faculty_id": faculty_id,
            }
        )

    if subjects is not None:
        expected_ids = {
            event["event_id"]
            for event in build_events(subjects, faculties)
        }
        actual_ids = {row.get("event_id", "") for row in rows}
        missing = sorted(expected_ids - actual_ids)
        extra = sorted(actual_ids - expected_ids)
        if missing:
            add_issue(
                "Subject requirements",
                f"Missing required events: {', '.join(missing[:5])}.",
            )
        if extra:
            add_issue(
                "Subject requirements",
                f"Unexpected events: {', '.join(extra[:5])}.",
            )

    for row in rows:
        slot_id = row.get("slot_id", "")
        event_id = row.get("event_id", "Lecture")
        faculty_id = str(row.get("faculty_id", "") or "")
        room_id = row.get("room_id", "")
        section = row.get("section", "")
        try:
            duration = int(row.get("duration", 1))
        except (TypeError, ValueError):
            duration = 0
        if duration < 1 or duration > 2:
            add_issue(
                "Invalid duration",
                f"{event_id} must occupy one or two consecutive periods.",
                slot_id,
            )
            continue
        if slot_id not in SLOT_BY_ID:
            add_issue("Invalid slot", f"{event_id} uses an unknown time slot.", str(slot_id))
            continue
        slot = SLOT_BY_ID[slot_id]
        period_number = int(slot["period_number"])
        occupied_periods = range(period_number, period_number + duration)
        if period_number + duration - 1 > len(PERIODS):
            add_issue(
                "Invalid duration",
                f"{event_id} extends beyond the final period.",
                slot_id,
            )
            continue
        if slot["day"] not in active_weekdays(settings):
            add_issue(
                "Saturday rule",
                f"{event_id} is scheduled on a closed Saturday.",
                slot_id,
            )
        if (
            settings.get("enable_saturday_rule", True)
            and slot["day"] == "Saturday"
            and is_main_subject(row)
        ):
            add_issue(
                "Saturday main-subject rule",
                f"{event_id} is a main subject and cannot be scheduled on Saturday.",
                slot_id,
            )
        if any(
            period_number
            <= break_info["after_period"]
            < period_number + duration - 1
            for break_info in BREAKS
        ):
            add_issue(
                "Break crossing",
                f"{event_id} crosses a tea or lunch break.",
                slot_id,
            )
        if row.get("course_type") == "Lab" and duration != 2:
            add_issue(
                "Lab duration",
                f"{event_id} must occupy a continuous two-period lab session.",
                slot_id,
            )
        occupied_slot_ids = [
            SLOT_BY_DAY_PERIOD[(slot["day"], occupied_period)]
            for occupied_period in occupied_periods
        ]
        for occupied_period, occupied_slot_id in zip(occupied_periods, occupied_slot_ids):
            section_slots.setdefault((section, occupied_slot_id), []).append(row)
            section_days.setdefault((section, slot["day"]), set()).add(occupied_period)
        subject_days[(section, slot["day"], row.get("subject_code", ""))] += 1

        if faculty_id:
            if faculty_id not in faculty_by_id:
                add_issue(
                    "Invalid faculty",
                    f"{event_id} uses an unknown faculty member.",
                    slot_id,
                    faculty_id,
                )
            else:
                assigned_faculty.add(faculty_id)
                for occupied_slot_id in occupied_slot_ids:
                    faculty_slots.setdefault((faculty_id, occupied_slot_id), []).append(
                        event_id
                    )
                workloads[faculty_id] += duration
                if faculty_id not in row.get("eligible_faculty", []):
                    add_issue(
                        "Faculty qualification",
                        f"{faculty_by_id[faculty_id]['name']} is not qualified for {event_id}.",
                        slot_id,
                        faculty_id,
                    )
                available = faculty_by_id[faculty_id].get("available_slots", [])
                if available and not set(occupied_slot_ids).issubset(set(available)):
                    add_issue(
                        "Faculty availability",
                        f"{faculty_by_id[faculty_id]['name']} is unavailable for {event_id}.",
                        slot_id,
                        faculty_id,
                    )

        if room_id not in room_by_id:
            add_issue("Invalid room", f"{event_id} uses an unknown classroom.", slot_id)
        else:
            for occupied_slot_id in occupied_slot_ids:
                room_slots.setdefault((room_id, occupied_slot_id), []).append(row)
            expected_type = row.get("room_type")
            actual_type = room_by_id[room_id].get("room_type")
            if actual_type != expected_type:
                add_issue(
                    "Room suitability",
                    f"{event_id} requires a {expected_type.lower()} but uses "
                    f"{actual_type.lower()} {room_id}.",
                    slot_id,
                )
            capacity = int(room_by_id[room_id].get("capacity", 0))
            class_size = int(row.get("class_size", 0))
            if class_size and capacity < class_size:
                add_issue(
                    "Room capacity",
                    f"{event_id} has {class_size} students but {room_id} holds {capacity}.",
                    slot_id,
                )

    for (section, day), occupied_periods in section_days.items():
        highest = max(occupied_periods)
        if occupied_periods != set(range(1, highest + 1)):
            add_issue(
                "Schedule gap",
                f"{section} has a free period before a class on {day}.",
            )
        if len(occupied_periods) > MAX_DAILY_PERIODS:
            add_issue(
                "Daily class limit",
                f"{section} has {len(occupied_periods)} periods on {day}; "
                f"the maximum is {MAX_DAILY_PERIODS}.",
            )

    for (section, day, subject_code), count in subject_days.items():
        if count > 1:
            add_issue(
                "Repeated subject",
                f"{section} has {subject_code} more than once on {day}.",
            )

    for (faculty_id, slot_id), event_ids in faculty_slots.items():
        if len(event_ids) > 1:
            name = faculty_by_id[faculty_id]["name"]
            add_issue(
                "Faculty clash",
                f"{name} is assigned to {', '.join(event_ids)} at the same time.",
                slot_id,
                faculty_id,
            )
    for (room_id, slot_id), slot_rows in room_slots.items():
        if len(slot_rows) > 1:
            add_issue(
                "Room clash",
                f"{room_id} is assigned to "
                f"{', '.join(row['event_id'] for row in slot_rows)} at the same time.",
                slot_id,
            )
    for (section, slot_id), slot_rows in section_slots.items():
        if len(slot_rows) > 1:
            lab_pair = (
                len({row["subject_code"] for row in slot_rows}) > 1
                and all(row.get("course_type") == "Lab" for row in slot_rows)
                and len({row.get("batch", "") for row in slot_rows}) == 1
            )
            if not lab_pair:
                add_issue(
                    "Class clash",
                    f"{section} has "
                    f"{', '.join(row['event_id'] for row in slot_rows)} at the same time.",
                    slot_id,
                )

    for faculty_id, count in workloads.items():
        maximum = int(faculty_by_id[faculty_id].get("max_weekly_workload", 0))
        if count > maximum:
            add_issue(
                "Faculty workload",
                f"{faculty_by_id[faculty_id]['name']} has {count} periods; "
                f"the maximum is {maximum}.",
                faculty_id=faculty_id,
            )
    minimum = int(settings.get("minimum_weekly_workload", 0))
    if settings.get("enforce_minimum_weekly_workload", False) and minimum:
        for faculty in faculties:
            faculty_id = faculty["faculty_id"]
            count = workloads[faculty_id]
            if count >= minimum:
                continue
            add_issue(
                "Faculty minimum workload",
                f"{faculty['name']} has {count} periods; "
                f"the minimum is {minimum}.",
                faculty_id=faculty_id,
            )
    if settings.get("require_all_faculty_assigned", False):
        for faculty in faculties:
            faculty_id = faculty["faculty_id"]
            if faculty_id not in assigned_faculty:
                add_issue(
                    "Faculty not assigned",
                    f"{faculty_display_name(faculty)} has no timetable assignment.",
                    faculty_id=faculty_id,
                )
    return issues


def timetable_rows(
    events: list[dict[str, Any]],
    genes: list[tuple[str, str, str]],
    faculties: list[dict[str, Any]],
    rooms: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Combine scheduled genes with readable event, faculty, and room details."""
    faculty_by_id = {faculty["faculty_id"]: faculty for faculty in faculties}
    room_by_id = {room["room_id"]: room for room in rooms}
    rows: list[dict[str, Any]] = []
    for event, (slot_id, faculty_id, room_id) in zip(events, genes):
        slot = SLOT_BY_ID[slot_id]
        duration = int(event.get("duration", 1))
        faculty = faculty_by_id.get(faculty_id)
        rows.append(
            {
                **event,
                "day": slot["day"],
                "period": slot["period"],
                "period_number": slot["period_number"],
                "slot_id": slot_id,
                "faculty_id": faculty_id,
                "room_id": room_id,
                "room_number": room_by_id[room_id]["room_number"],
                "duration": duration,
                "end_period_number": slot["period_number"] + duration - 1,
                "faculty_title": str(faculty.get("title", "")) if faculty else "",
                "faculty_name": (
                    faculty_display_name(faculty)
                    if faculty
                    else "Department / Activity"
                ),
            }
        )
    day_order = {day: index for index, day in enumerate(WEEKDAYS)}
    return sorted(
        rows,
        key=lambda row: (
            day_order[row["day"]],
            row["period_number"],
            row["section"],
            row["subject_code"],
            row["event_id"],
        ),
    )
