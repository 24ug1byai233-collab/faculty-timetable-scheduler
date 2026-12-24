"""Streamlit dashboard for college timetable generation and workload planning."""

from __future__ import annotations

import hmac
import json
import os
from pathlib import Path
from typing import Any

import matplotlib.pyplot as plt
import pandas as pd
import streamlit as st

from genetic_algorithm import generate_timetable_result
from report_export import (
    timetable_excel_bytes,
    timetable_html,
    timetable_pdf_bytes,
)
from timetable import (
    PERIODS,
    SLOTS,
    WEEKDAYS,
    SchedulingError,
    faculty_display_name,
    subject_sections,
    validate_timetable,
)

PROJECT_DIR = Path(__file__).resolve().parent
SAMPLE_DATA_FILE = PROJECT_DIR / "sample_data.json"
DATA_FILE = PROJECT_DIR / "data" / "college_data.json"
ALL_SLOT_LABELS = {
    slot["slot_id"]: f"{slot['day']} · {slot['period']}"
    for slot in SLOTS
}
DEFAULT_TIMETABLE_METADATA = {
    "college_name": "COLLEGE TIMETABLE",
    "academic_year": "",
    "semester": "",
    "section": "",
    "classroom_number": "",
    "version": "V1",
    "effective_date": "",
    "saturday_rule": "No classes on 1st and 3rd Saturdays",
}
DEFAULT_SCHEDULE_SETTINGS = {
    "enable_saturday_rule": True,
    "saturday_policy": "No main subject classes on Saturday",
    "minimum_weekly_workload": 4,
    "enforce_minimum_weekly_workload": True,
    "require_all_faculty_assigned": True,
}


def load_data() -> dict[str, Any]:
    """Load saved college records or create the local file from sample data."""
    if DATA_FILE.exists():
        try:
            data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise RuntimeError(f"Could not read saved college data: {error}") from error
    else:
        try:
            data = json.loads(SAMPLE_DATA_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise RuntimeError(f"Could not read bundled sample data: {error}") from error
        save_data(data)

    for key in ("faculty", "subjects", "classrooms"):
        if key not in data or not isinstance(data[key], list):
            raise RuntimeError(f"Saved college data must contain a '{key}' list.")
    metadata = data.get("timetable_metadata")
    if not isinstance(metadata, dict):
        metadata = {}
    data["timetable_metadata"] = {**DEFAULT_TIMETABLE_METADATA, **metadata}
    settings = data.get("schedule_settings")
    if not isinstance(settings, dict):
        settings = {}
    data["schedule_settings"] = {**DEFAULT_SCHEDULE_SETTINGS, **settings}
    if not isinstance(data.get("section_metadata"), dict):
        data["section_metadata"] = {}
    return data


def save_data(data: dict[str, Any]) -> None:
    """Write local records atomically so an interrupted save does not truncate data."""
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary_file = DATA_FILE.with_suffix(".tmp")
    try:
        temporary_file.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary_file, DATA_FILE)
    except OSError as error:
        raise RuntimeError(f"Could not save college data to {DATA_FILE}: {error}") from error


def validate_data(data: dict[str, Any]) -> None:
    """Check record fields that must be valid before saving."""
    checks = (
        ("faculty", "faculty_id", "Faculty ID"),
        ("subjects", "subject_code", "Subject code"),
        ("classrooms", "room_id", "Classroom ID"),
    )
    for collection, key, label in checks:
        values = [str(record.get(key, "")).strip() for record in data[collection]]
        if any(not value for value in values):
            raise ValueError(f"{label} cannot be empty.")
        if len(values) != len(set(values)):
            raise ValueError(f"{label} values must be unique.")

    faculty_ids = {faculty["faculty_id"] for faculty in data["faculty"]}
    for faculty in data["faculty"]:
        if not str(faculty.get("name", "")).strip():
            raise ValueError(f"{faculty['faculty_id']}: faculty name cannot be empty.")
        try:
            workload = int(faculty.get("max_weekly_workload", 0))
        except (TypeError, ValueError) as error:
            raise ValueError(f"{faculty['faculty_id']}: workload must be a whole number.") from error
        if workload < 1:
            raise ValueError(f"{faculty['faculty_id']}: maximum workload must be at least one.")

    for subject in data["subjects"]:
        code = subject["subject_code"]
        if not str(subject.get("subject_name", "")).strip():
            raise ValueError(f"{code}: subject name cannot be empty.")
        raw_sections = (
            subject["sections"]
            if "sections" in subject
            else [subject.get("section", "")]
        )
        if not isinstance(raw_sections, list) or any(
            not str(section).strip() for section in raw_sections
        ):
            raise ValueError(f"{code}: section names must be valid.")
        sections = subject_sections(subject)
        if not sections:
            raise ValueError(f"{code}: choose at least one class section.")
        if len(sections) != len(set(sections)):
            raise ValueError(f"{code}: section names must be unique.")
        try:
            lectures = int(subject.get("weekly_lectures", 0))
        except (TypeError, ValueError) as error:
            raise ValueError(f"{code}: weekly lectures must be a whole number.") from error
        if lectures < 1:
            raise ValueError(f"{code}: weekly lectures must be at least one.")
        try:
            credits = int(subject.get("credits", 0))
        except (TypeError, ValueError) as error:
            raise ValueError(f"{code}: credits must be a whole number.") from error
        if credits < 0:
            raise ValueError(f"{code}: credits cannot be negative.")
        try:
            duration = int(subject.get("duration", 1))
        except (TypeError, ValueError) as error:
            raise ValueError(f"{code}: duration must be a whole number.") from error
        if duration not in {1, 2}:
            raise ValueError(f"{code}: duration must be one or two periods.")
        if subject.get("course_type") not in {
            "Theory",
            "Lab",
            "Mini Project",
            "Project",
            "Activity",
        }:
            raise ValueError(
                f"{code}: choose Theory, Lab, Mini Project, Project, or Activity."
            )
        try:
            class_size = int(subject.get("class_size", 40))
        except (TypeError, ValueError) as error:
            raise ValueError(f"{code}: class size must be a whole number.") from error
        if class_size < 1:
            raise ValueError(f"{code}: class size must be at least one.")
        assigned_id = str(subject.get("faculty_id", "") or "")
        if assigned_id and assigned_id not in faculty_ids:
            raise ValueError(f"{code}: the selected faculty member no longer exists.")
        if subject.get("room_type") not in {"Classroom", "Lab"}:
            raise ValueError(f"{code}: choose Classroom or Lab.")

    for room in data["classrooms"]:
        if not str(room.get("room_number", "")).strip():
            raise ValueError(f"{room['room_id']}: classroom number cannot be empty.")
        try:
            capacity = int(room.get("capacity", 0))
        except (TypeError, ValueError) as error:
            raise ValueError(f"{room['room_id']}: capacity must be a whole number.") from error
        if capacity < 1:
            raise ValueError(f"{room['room_id']}: capacity must be at least one.")
        if room.get("room_type") not in {"Classroom", "Lab"}:
            raise ValueError(f"{room['room_id']}: choose Classroom or Lab.")


def persist_changes(data: dict[str, Any], message: str) -> None:
    """Validate, persist, and invalidate a timetable made from older records."""
    try:
        validate_data(data)
        save_data(data)
    except (ValueError, RuntimeError) as error:
        st.error(str(error))
        return
    st.session_state.pop("generated_timetable", None)
    st.session_state.pop("generated_result", None)
    st.session_state["notice"] = message
    st.rerun()


def show_notice() -> None:
    notice = st.session_state.pop("notice", None)
    if notice:
        st.success(notice)


def require_authentication() -> bool:
    """Require the configured admin username and ID number for this session."""
    expected_username = os.environ.get("DASHBOARD_USERNAME", "").strip()
    expected_id_number = os.environ.get("DASHBOARD_ID_NUMBER", "").strip()
    if not expected_username or not expected_id_number:
        st.title("Dashboard access is locked")
        st.error(
            "Set both DASHBOARD_USERNAME and DASHBOARD_ID_NUMBER before starting the app."
        )
        st.code(
            '$env:DASHBOARD_USERNAME = "your-admin-username"\n'
            '$env:DASHBOARD_ID_NUMBER = "your-id-number"\n'
            "python -m streamlit run app.py",
            language="powershell",
        )
        return False

    if st.session_state.get("dashboard_authenticated"):
        return True

    _, center, _ = st.columns([0.6, 2.8, 0.6])
    with center:
        st.markdown(
            """
            <div class="login-banner">
                <div class="login-mark">FT</div>
                <div>
                    <div class="login-eyebrow">ADMINISTRATOR ACCESS</div>
                    <div class="login-heading">Welcome to your faculty timetable</div>
                    <div class="login-copy">Manage faculty, sections, rooms, and weekly schedules.</div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        with st.form("dashboard_login"):
            username = st.text_input("Admin username")
            id_number = st.text_input("Admin ID number", type="password")
            submitted = st.form_submit_button(
                "Unlock dashboard",
                type="primary",
                width="stretch",
            )
        if submitted:
            username_matches = hmac.compare_digest(
                username.strip(),
                expected_username,
            )
            id_matches = hmac.compare_digest(
                id_number.strip(),
                expected_id_number,
            )
            if username_matches and id_matches:
                st.session_state["dashboard_authenticated"] = True
                st.rerun()
            st.error("Incorrect username or ID number. Please try again.")
    return False


def record_table(records: list[dict[str, Any]], columns: list[str]) -> pd.DataFrame:
    return pd.DataFrame(records, columns=columns)


def timetable_dataframe(rows: list[dict[str, Any]]) -> pd.DataFrame:
    columns = [
        "day",
        "period",
        "subject_code",
        "subject_name",
        "section",
        "class_size",
        "faculty_name",
        "room_number",
        "room_type",
        "event_id",
    ]
    return pd.DataFrame(rows, columns=columns)


def display_grid(rows: list[dict[str, Any]], label: str) -> None:
    """Show one timetable dimension in the Monday-to-Friday grid."""
    if not rows:
        st.info(f"No timetable entries match this {label.lower()}.")
        return
    cells: dict[tuple[str, str], list[str]] = {}
    for row in rows:
        detail = (
            f"{row['subject_code']} · {row['subject_name']}\n"
            f"{row['faculty_name']} · {row['room_number']}"
        )
        cells.setdefault((row["period"], row["day"]), []).append(detail)
    grid = pd.DataFrame("", index=PERIODS, columns=WEEKDAYS)
    for (period, day), details in cells.items():
        grid.loc[period, day] = "\n\n".join(details)
    grid.index.name = "Time"
    st.dataframe(grid, width="stretch", height=430)


def workload_frame(
    faculty: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    minimum_weekly_workload: int = 4,
) -> pd.DataFrame:
    theory_counts: dict[str, int] = {}
    lab_counts: dict[str, int] = {}
    sections: dict[str, set[str]] = {}
    subjects: dict[str, set[str]] = {}
    conflicts: dict[str, int] = {}
    for row in rows:
        faculty_id = row["faculty_id"]
        duration = int(row.get("duration", 1))
        if row.get("course_type") == "Lab":
            lab_counts[faculty_id] = lab_counts.get(faculty_id, 0) + 1
        else:
            theory_counts[faculty_id] = theory_counts.get(faculty_id, 0) + duration
        sections.setdefault(faculty_id, set()).add(row["section"])
        subjects.setdefault(faculty_id, set()).add(row["subject_code"])
    for issue in validate_timetable(rows, faculty, []) if rows else []:
        faculty_id = issue.get("faculty_id", "")
        if faculty_id:
            conflicts[faculty_id] = conflicts.get(faculty_id, 0) + 1
    return pd.DataFrame(
        [
            {
                "Faculty ID": member["faculty_id"],
                "Faculty": member["name"],
                "Department": member["department"],
                "Assigned subjects": ", ".join(sorted(subjects.get(member["faculty_id"], set()))),
                "Sections handled": ", ".join(sorted(sections.get(member["faculty_id"], set()))),
                "Theory periods": theory_counts.get(member["faculty_id"], 0),
                "Lab sessions": lab_counts.get(member["faculty_id"], 0),
                "Total weekly workload": (
                    theory_counts.get(member["faculty_id"], 0)
                    + lab_counts.get(member["faculty_id"], 0) * 2
                ),
                "Free periods": max(
                    0,
                    member["max_weekly_workload"]
                    - theory_counts.get(member["faculty_id"], 0)
                    - lab_counts.get(member["faculty_id"], 0) * 2,
                ),
                "Scheduling conflicts": conflicts.get(member["faculty_id"], 0),
                "Maximum workload": member["max_weekly_workload"],
                "Status": (
                    "Below minimum"
                    if (
                        theory_counts.get(member["faculty_id"], 0)
                        + lab_counts.get(member["faculty_id"], 0) * 2
                    ) < minimum_weekly_workload
                    else "Overloaded"
                    if (
                        theory_counts.get(member["faculty_id"], 0)
                        + lab_counts.get(member["faculty_id"], 0) * 2
                    ) > member["max_weekly_workload"]
                    else "Within range"
                ),
            }
            for member in faculty
        ]
    )


def faculty_page(data: dict[str, Any]) -> None:
    st.header("Faculty management")
    st.caption("Add, edit, or remove faculty and manage teaching qualifications and availability.")
    st.divider()
    st.subheader("Clear all faculty")
    st.caption(
        "Remove every faculty record so you can build a completely different timetable."
    )
    clear_faculty = st.checkbox(
        "Confirm clearing every faculty record",
        key="clear_all_faculty_confirm",
    )
    if st.button(
        "Clear all faculty",
        disabled=not clear_faculty,
        type="secondary",
    ):
        persist_changes(
            {
                **data,
                "faculty": [],
                "subjects": [
                    {**subject, "faculty_id": "", "section_faculty": {}}
                    for subject in data["subjects"]
                ],
            },
            "All faculty records cleared.",
        )
    st.dataframe(
        record_table(
            [
                {
                    "Faculty ID": member["faculty_id"],
                    "Name": faculty_display_name(member),
                    "Department": member["department"],
                    "Qualified subjects": ", ".join(member.get("subjects", [])),
                    "Max weekly workload": member["max_weekly_workload"],
                    "Available slots": len(member.get("available_slots", [])) or "All",
                }
                for member in data["faculty"]
            ],
            [
                "Faculty ID",
                "Name",
                "Department",
                "Qualified subjects",
                "Max weekly workload",
                "Available slots",
            ],
        ),
        width="stretch",
        hide_index=True,
    )
    options = ["Add a faculty member"] + [member["faculty_id"] for member in data["faculty"]]
    selected = st.selectbox(
        "Choose a faculty record",
        options,
        format_func=lambda value: (
            value
            if value == options[0]
            else f"{value} — {faculty_display_name(next(member for member in data['faculty'] if member['faculty_id'] == value))}"
        ),
    )
    adding = selected == options[0]
    member = next((item for item in data["faculty"] if item["faculty_id"] == selected), {})
    record_key = "new" if adding else selected
    if not adding:
        st.caption("To remove this faculty member, confirm below. Their assigned subjects switch to automatic faculty assignment.")
        confirm = st.checkbox(
            "Confirm permanent deletion of this faculty member",
            key=f"delete_faculty_confirm_{selected}",
        )
        if st.button("Delete selected faculty member", disabled=not confirm, type="secondary"):
            updated = [item for item in data["faculty"] if item["faculty_id"] != selected]
            subjects = [
                {
                    **subject,
                    "faculty_id": ""
                    if subject.get("faculty_id") == selected
                    else subject.get("faculty_id", ""),
                }
                for subject in data["subjects"]
            ]
            persist_changes(
                {**data, "faculty": updated, "subjects": subjects},
                "Faculty record deleted; affected subjects are now set to automatic assignment.",
            )
    subject_codes = [item["subject_code"] for item in data["subjects"]]
    current_subjects = [code for code in member.get("subjects", []) if code in subject_codes]
    available_options = [slot["slot_id"] for slot in SLOTS]
    current_slots = [
        slot for slot in member.get("available_slots", []) if slot in available_options
    ]

    with st.form(f"faculty_form_{record_key}"):
        faculty_id = st.text_input(
            "Faculty ID",
            value="" if adding else member["faculty_id"],
            disabled=not adding,
            key=f"faculty_id_{record_key}",
        )
        name = st.text_input(
            "Faculty name",
            value=member.get("name", ""),
            key=f"faculty_name_{record_key}",
        )
        title = st.text_input(
            "Academic title",
            value=member.get("title", ""),
            key=f"faculty_title_{record_key}",
        )
        department = st.text_input(
            "Department",
            value=member.get("department", ""),
            key=f"faculty_department_{record_key}",
        )
        qualified_subjects = st.multiselect(
            "Subjects this faculty member can teach",
            subject_codes,
            default=current_subjects,
            key=f"faculty_subjects_{record_key}",
        )
        maximum = st.number_input(
            "Maximum weekly workload (lectures)",
            min_value=1,
            max_value=50,
            value=int(member.get("max_weekly_workload", 12)),
            key=f"faculty_workload_{record_key}",
        )
        available_slots = st.multiselect(
            "Available time slots (leave empty for full availability)",
            available_options,
            default=current_slots,
            format_func=lambda value: ALL_SLOT_LABELS[value],
            key=f"faculty_availability_{record_key}",
        )
        submitted = st.form_submit_button("Add faculty" if adding else "Save faculty")
    if submitted:
        new_member = {
            "faculty_id": faculty_id.strip(),
            "name": name.strip(),
            "title": title.strip(),
            "department": department.strip(),
            "subjects": qualified_subjects,
            "max_weekly_workload": int(maximum),
            "available_slots": available_slots,
        }
        updated = data["faculty"] + [new_member] if adding else [
            new_member if item["faculty_id"] == selected else item for item in data["faculty"]
        ]
        persist_changes({**data, "faculty": updated}, "Faculty details saved.")

def subject_page(data: dict[str, Any]) -> None:
    st.header("Subject management")
    st.caption(
        "A subject can be shared by multiple sections. Add or select all sections for the "
        "subject below; its weekly lecture count applies to each selected section."
    )
    st.divider()
    st.subheader("Clear all subjects")
    st.caption(
        "Remove every subject record so you can enter a different timetable plan."
    )
    clear_subjects = st.checkbox(
        "Confirm clearing every subject record",
        key="clear_all_subjects_confirm",
    )
    if st.button(
        "Clear all subjects",
        disabled=not clear_subjects,
        type="secondary",
    ):
        persist_changes(
            {**data, "subjects": []},
            "All subject records cleared.",
        )
    st.dataframe(
        record_table(
            [
                {
                    "Code": item["subject_code"],
                    "Subject": item["subject_name"],
                    "Faculty": item.get("faculty_id") or "Automatic (qualified faculty)",
                    "Lectures / week": item["weekly_lectures"],
                    "Credits": item.get("credits", 0),
                    "Duration": item.get("duration", 1),
                    "Type": item.get("course_type", "Theory"),
                    "Sections": ", ".join(subject_sections(item)),
                    "Students": item.get("class_size", 40),
                    "Room type": item["room_type"],
                }
                for item in data["subjects"]
            ],
            [
                "Code",
                "Subject",
                "Faculty",
                "Lectures / week",
                "Credits",
                "Duration",
                "Type",
                "Sections",
                "Students",
                "Room type",
            ],
        ),
        width="stretch",
        hide_index=True,
    )
    options = ["Add a subject"] + [item["subject_code"] for item in data["subjects"]]
    selected = st.selectbox(
        "Choose a subject record",
        options,
        format_func=lambda value: (
            value
            if value == options[0]
            else f"{value} — {next(item['subject_name'] for item in data['subjects'] if item['subject_code'] == value)}"
        ),
    )
    adding = selected == options[0]
    subject = next((item for item in data["subjects"] if item["subject_code"] == selected), {})
    record_key = "new" if adding else selected
    if not adding:
        st.divider()
        st.subheader("Remove selected subject")
        st.caption("This also removes the subject from faculty teaching qualifications.")
        confirm = st.checkbox(
            "Confirm permanent deletion of this subject",
            key=f"delete_subject_confirm_{selected}",
        )
        if st.button("Delete selected subject", disabled=not confirm, type="secondary"):
            updated = [item for item in data["subjects"] if item["subject_code"] != selected]
            new_faculty = [
                {
                    **member,
                    "subjects": [
                        code for code in member.get("subjects", []) if code != selected
                    ],
                }
                for member in data["faculty"]
            ]
            persist_changes(
                {**data, "subjects": updated, "faculty": new_faculty},
                "Subject record deleted.",
            )
    initial_code = "" if adding else subject["subject_code"]
    qualified_ids = [
        member["faculty_id"]
        for member in data["faculty"]
        if initial_code in member.get("subjects", [])
    ]
    faculty_choices = [""] + qualified_ids
    available_sections = sorted(
        {
            section
            for item in data["subjects"]
            for section in subject_sections(item)
        }
        | set(subject_sections(subject))
    )

    with st.form(f"subject_form_{record_key}"):
        code = st.text_input(
            "Subject code",
            value=initial_code,
            disabled=not adding,
            key=f"subject_code_{record_key}",
        )
        name = st.text_input(
            "Subject name",
            value=subject.get("subject_name", ""),
            key=f"subject_name_{record_key}",
        )
        if not adding:
            qualified_ids = [
                member["faculty_id"]
                for member in data["faculty"]
                if subject["subject_code"] in member.get("subjects", [])
            ]
            faculty_choices = [""] + qualified_ids
        current_faculty = subject.get("faculty_id", "")
        faculty_index = (
            faculty_choices.index(current_faculty)
            if current_faculty in faculty_choices
            else 0
        )
        assigned_faculty = st.selectbox(
            "Assigned faculty (or choose automatic assignment)",
            faculty_choices,
            index=faculty_index,
            format_func=lambda value: (
                "Automatic — any qualified faculty" if not value else
                f"{value} — {next(member['name'] for member in data['faculty'] if member['faculty_id'] == value)}"
            ),
            key=f"subject_faculty_{record_key}",
        )
        lecture_count = st.number_input(
            "Lectures per week (for each section)",
            min_value=1,
            max_value=30,
            value=int(subject.get("weekly_lectures", 3)),
            key=f"subject_lectures_{record_key}",
        )
        credits = st.number_input(
            "Credits",
            min_value=1,
            max_value=10,
            value=int(subject.get("credits", 3)),
            key=f"subject_credits_{record_key}",
        )
        duration = st.number_input(
            "Periods per scheduled session",
            min_value=1,
            max_value=2,
            value=int(subject.get("duration", 1)),
            key=f"subject_duration_{record_key}",
        )
        course_type = st.selectbox(
            "Course type",
            ["Theory", "Lab", "Mini Project", "Project", "Activity"],
            index=["Theory", "Lab", "Mini Project", "Project", "Activity"].index(
                subject.get("course_type", "Theory")
            ),
            key=f"subject_course_type_{record_key}",
        )
        sections = st.multiselect(
            "Sections offering this subject",
            available_sections,
            default=subject_sections(subject),
            accept_new_options=True,
            help="Select multiple sections to offer this subject to all of them. Type a new section name and press Enter to create it.",
            key=f"subject_sections_{record_key}",
        )
        class_size = st.number_input(
            "Students in each selected section",
            min_value=1,
            max_value=1000,
            value=int(subject.get("class_size", 40)),
            key=f"subject_class_size_{record_key}",
        )
        room_type = st.selectbox(
            "Required room type",
            ["Classroom", "Lab"],
            index=0 if subject.get("room_type", "Classroom") == "Classroom" else 1,
            key=f"subject_room_type_{record_key}",
        )
        submitted = st.form_submit_button("Add subject" if adding else "Save subject")
    if submitted:
        new_subject = {
            "subject_code": code.strip().upper(),
            "subject_name": name.strip(),
            "faculty_id": assigned_faculty,
            "weekly_lectures": int(lecture_count),
            "credits": int(credits),
            "duration": int(duration),
            "course_type": course_type,
            "sections": sections,
            "section": sections[0] if sections else "",
            "class_size": int(class_size),
            "room_type": room_type,
        }
        updated = data["subjects"] + [new_subject] if adding else [
            new_subject if item["subject_code"] == selected else item for item in data["subjects"]
        ]
        persist_changes({**data, "subjects": updated}, "Subject details saved.")


def classroom_page(data: dict[str, Any]) -> None:
    st.header("Classroom management")
    st.caption("Add teaching rooms and identify laboratory spaces for practical subjects.")
    st.dataframe(
        record_table(
            [
                {
                    "Room ID": room["room_id"],
                    "Room number": room["room_number"],
                    "Capacity": room["capacity"],
                    "Type": room["room_type"],
                }
                for room in data["classrooms"]
            ],
            ["Room ID", "Room number", "Capacity", "Type"],
        ),
        width="stretch",
        hide_index=True,
    )
    options = ["Add a classroom"] + [room["room_id"] for room in data["classrooms"]]
    selected = st.selectbox(
        "Choose a classroom record",
        options,
        format_func=lambda value: (
            value
            if value == options[0]
            else f"{value} — {next(room['room_number'] for room in data['classrooms'] if room['room_id'] == value)}"
        ),
    )
    adding = selected == options[0]
    room = next((item for item in data["classrooms"] if item["room_id"] == selected), {})
    record_key = "new" if adding else selected

    with st.form(f"classroom_form_{record_key}"):
        room_id = st.text_input(
            "Room ID",
            value="" if adding else room["room_id"],
            disabled=not adding,
            key=f"room_id_{record_key}",
        )
        room_number = st.text_input(
            "Classroom number / name",
            value=room.get("room_number", ""),
            key=f"room_number_{record_key}",
        )
        capacity = st.number_input(
            "Room capacity",
            min_value=1,
            max_value=1000,
            value=int(room.get("capacity", 40)),
            key=f"room_capacity_{record_key}",
        )
        room_type = st.selectbox(
            "Room type",
            ["Classroom", "Lab"],
            index=0 if room.get("room_type", "Classroom") == "Classroom" else 1,
            key=f"room_type_{record_key}",
        )
        submitted = st.form_submit_button("Add classroom" if adding else "Save classroom")
    if submitted:
        new_room = {
            "room_id": room_id.strip().upper(),
            "room_number": room_number.strip(),
            "capacity": int(capacity),
            "room_type": room_type,
        }
        updated = data["classrooms"] + [new_room] if adding else [
            new_room if item["room_id"] == selected else item for item in data["classrooms"]
        ]
        persist_changes({**data, "classrooms": updated}, "Classroom details saved.")
    if not adding:
        st.divider()
        st.subheader("Remove selected classroom")
        st.caption("The room will no longer be available for future timetable generation.")
        confirm = st.checkbox("Confirm permanent deletion of this classroom")
        if st.button("Delete selected classroom", disabled=not confirm, type="secondary"):
            updated = [item for item in data["classrooms"] if item["room_id"] != selected]
            persist_changes({**data, "classrooms": updated}, "Classroom record deleted.")


def navigate_to(page: str) -> None:
    st.session_state["page_navigation"] = page


def dashboard_page(data: dict[str, Any]) -> None:
    rows = st.session_state.get("generated_timetable", [])
    issues = validate_timetable(rows, data["faculty"], data["classrooms"]) if rows else []
    sections = {
        section
        for subject in data["subjects"]
        for section in subject_sections(subject)
    }
    st.markdown(
        """
        <section class="dashboard-hero">
            <div class="hero-orb"></div>
            <div class="hero-content">
                <h1>Make every hour<br>work beautifully.</h1>
            </div>
        </section>
        """,
        unsafe_allow_html=True,
    )

    action_cols = st.columns(2)
    action_cols[0].button(
        "✨  Generate schedule",
        type="primary",
        on_click=navigate_to,
        args=("Generate timetable",),
        width="stretch",
    )
    action_cols[1].button(
        "＋  Manage subjects",
        on_click=navigate_to,
        args=("Subjects",),
        width="stretch",
    )

    st.markdown('<div class="dashboard-section-title">SCHEDULING OVERVIEW</div>', unsafe_allow_html=True)
    metrics = st.columns(4)
    metrics[0].metric("👩‍🏫  Faculty", len(data["faculty"]))
    metrics[1].metric("📘  Subjects", len(data["subjects"]))
    metrics[2].metric("🏷️  Sections", len(sections))
    metrics[3].metric("🏫  Classrooms", len(data["classrooms"]))
    st.markdown('<div class="dashboard-section-title">SCHEDULE STATUS</div>', unsafe_allow_html=True)
    if rows and not issues:
        snapshot_title = "Your week is ready."
        snapshot_detail = (
            f"{len(rows)} lectures are placed across "
            f"{len({row['section'] for row in rows})} sections."
        )
        snapshot_class = "snapshot-ready"
    elif rows:
        snapshot_title = "A quick review is needed."
        snapshot_detail = f"Review {len(issues)} scheduling issue(s) before presenting."
        snapshot_class = "snapshot-review"
    else:
        snapshot_title = "Your schedule starts here."
        snapshot_detail = "Generate a timetable to see classes, faculty, and rooms arranged for the week."
        snapshot_class = "snapshot-waiting"
    st.markdown(
        f"""
        <div class="snapshot-card {snapshot_class}">
            <h3>{snapshot_title}</h3>
            <p>{snapshot_detail}</p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def generation_page(data: dict[str, Any]) -> None:
    st.header("Generate timetable")
    st.caption(
        "Schedules start in the morning, have no gaps, and use at most six periods per "
        "section each day, so classes can finish early. Faculty, room, availability, and "
        "workload limits are enforced."
    )
    st.divider()
    st.subheader("Start a different timetable")
    st.caption(
        "Clear all subjects and faculty together while keeping classrooms and timetable headings."
    )
    clear_plan = st.checkbox(
        "Confirm clearing all subjects and faculty",
        key="clear_all_plan_confirm",
    )
    if st.button(
        "Clear all subjects and faculty",
        disabled=not clear_plan,
        type="secondary",
    ):
        persist_changes(
            {
                **data,
                "subjects": [],
                "faculty": [],
            },
            "All subjects and faculty cleared. Add a new plan and generate again.",
        )
    if st.button("Generate a new timetable", type="primary"):
        with st.spinner("Searching for a valid timetable..."):
            try:
                result = generate_timetable_result(
                    data["faculty"],
                    data["subjects"],
                    data["classrooms"],
                    population_size=48,
                    generations=50,
                    settings=data["schedule_settings"],
                )
            except SchedulingError as error:
                st.error(str(error))
            else:
                st.session_state["generated_timetable"] = result["rows"]
                st.session_state["generated_result"] = result
                st.session_state["notice"] = (
                    f"Generated a valid timetable with {len(result['rows'])} scheduled lectures."
                )
                st.rerun()

    rows = st.session_state.get("generated_timetable", [])
    if rows:
        issues = validate_timetable(
            rows,
            data["faculty"],
            data["classrooms"],
            data["subjects"],
            data["schedule_settings"],
        )
        result = st.session_state.get("generated_result", {})
        fitness = result.get("fitness_score")
        if fitness is not None:
            st.metric("Genetic algorithm fitness", f"{fitness:.2f} / 100")
        if result:
            st.caption(
                f"Population: {result.get('population_size')} · "
                f"Generations: {result.get('generations')} · "
                f"Selection: {result.get('selection')} · "
                f"Crossover: {result.get('crossover')} · "
                f"Mutation: {result.get('mutation')}"
            )
        if issues:
            st.error("Conflicts were detected in the current timetable.")
            st.dataframe(pd.DataFrame(issues), width="stretch", hide_index=True)
        else:
            st.success(f"Valid schedule: all {len(rows)} weekly lectures are placed.")
            stats = st.columns(2)
            stats[0].metric("Lectures scheduled", len(rows))
            stats[1].metric("Class sections", len({row["section"] for row in rows}))
            show_timetable_filters(rows, "View timetable by", data)


def show_timetable_filters(
    rows: list[dict[str, Any]],
    heading: str,
    data: dict[str, Any],
) -> None:
    view_type = st.radio(
        heading,
        ["All classes", "Class-wise", "Faculty-wise", "Room-wise"],
        horizontal=True,
        key=f"timetable_view_{heading}",
    )
    filtered = rows
    if view_type in {"All classes", "Class-wise"}:
        choices = sorted({row["section"] for row in rows})
        if view_type == "All classes":
            tabs = st.tabs(choices)
            for tab, selected in zip(tabs, choices):
                with tab:
                    section_rows = [row for row in rows if row["section"] == selected]
                    section_metadata = {
                        **data["timetable_metadata"],
                        **data["section_metadata"].get(selected, {}),
                    }
                    st.markdown(
                        timetable_html(
                            section_rows,
                            data["subjects"],
                            data["faculty"],
                            section_metadata,
                            selected,
                        ),
                        unsafe_allow_html=True,
                    )
            return
        selected = st.selectbox("Class / section", choices, key=f"section_{heading}")
        section_rows = [row for row in rows if row["section"] == selected]
        section_metadata = {
            **data["timetable_metadata"],
            **data["section_metadata"].get(selected, {}),
        }
        st.markdown(
            timetable_html(
                section_rows,
                data["subjects"],
                data["faculty"],
                section_metadata,
                selected,
            ),
            unsafe_allow_html=True,
        )
        return
    elif view_type == "Faculty-wise":
        choices = sorted({row["faculty_id"] for row in rows})
        faculty_name = {row["faculty_id"]: row["faculty_name"] for row in rows}
        selected = st.selectbox(
            "Faculty member",
            choices,
            format_func=lambda value: f"{value} — {faculty_name[value]}",
            key=f"faculty_{heading}",
        )
        filtered = [row for row in rows if row["faculty_id"] == selected]
        faculty_metadata = {
            **data["timetable_metadata"],
            "section": faculty_name[selected],
            "classroom_number": "",
        }
        st.markdown(
            timetable_html(
                filtered,
                data["subjects"],
                data["faculty"],
                faculty_metadata,
                faculty_name[selected],
                label_name="Faculty",
            ),
            unsafe_allow_html=True,
        )
        return
    elif view_type == "Room-wise":
        choices = sorted({row["room_id"] for row in rows})
        room_name = {row["room_id"]: row["room_number"] for row in rows}
        selected = st.selectbox(
            "Classroom",
            choices,
            format_func=lambda value: f"{value} — {room_name[value]}",
            key=f"room_{heading}",
        )
        filtered = [row for row in rows if row["room_id"] == selected]
    display_grid(filtered, view_type)


def workload_page(data: dict[str, Any]) -> None:
    st.header("Faculty workload analysis")
    rows = st.session_state.get("generated_timetable", [])
    report = workload_frame(
        data["faculty"],
        rows,
        data["schedule_settings"].get("minimum_weekly_workload", 4),
    )
    st.caption(
        "The target is at least 4 weekly periods per faculty member. "
        "The current reference is preserved when a faculty member is below that target."
    )
    st.dataframe(report, width="stretch", hide_index=True)
    if report.empty:
        st.info("Add faculty members to view workload analysis.")
        return
    figure, axis = plt.subplots(figsize=(10, 4))
    colors = [
        "#dc6b59" if row["Status"] == "Overloaded" else
        "#e7b44b" if row["Status"] == "Below minimum" else
        "#278c83"
        for _, row in report.iterrows()
    ]
    axis.bar(report["Faculty"], report["Total weekly workload"], color=colors)
    axis.set_ylabel("Assigned lectures per week")
    axis.set_title("Faculty teaching workload")
    axis.tick_params(axis="x", rotation=25)
    axis.grid(axis="y", alpha=0.2)
    figure.tight_layout()
    st.pyplot(figure)
    plt.close(figure)
    overloaded = report.loc[report["Status"] == "Overloaded", "Faculty"].tolist()
    underloaded = report.loc[
        report["Status"] == "Below minimum", "Faculty"
    ].tolist()
    summary = st.columns(2)
    summary[0].metric("Overloaded faculty", len(overloaded))
    summary[1].metric("Below minimum faculty", len(underloaded))
    if overloaded:
        st.warning("Overloaded: " + ", ".join(overloaded))
    if underloaded:
        st.info("Below minimum: " + ", ".join(underloaded))


def downloads_page(data: dict[str, Any]) -> None:
    st.header("Download reports")
    rows = st.session_state.get("generated_timetable", [])
    if not rows:
        st.info("Generate a timetable first to enable timetable downloads.")
        st.download_button(
            "Download current college data (JSON)",
            json.dumps(data, indent=2).encode("utf-8"),
            file_name="college_data.json",
            mime="application/json",
        )
        return

    timetable = timetable_dataframe(rows)
    st.download_button(
        "Download complete timetable (CSV)",
        timetable.to_csv(index=False).encode("utf-8-sig"),
        file_name="complete_timetable.csv",
        mime="text/csv",
        type="primary",
    )
    st.download_button(
        "Download faculty workload report (CSV)",
        workload_frame(data["faculty"], rows).to_csv(index=False).encode("utf-8-sig"),
        file_name="faculty_workload_report.csv",
        mime="text/csv",
    )
    col1, col2 = st.columns(2)
    sections = sorted({row["section"] for row in rows})
    selected_section = col1.selectbox("Class timetable", sections)
    section_rows = [row for row in rows if row["section"] == selected_section]
    section_metadata = {
        **data["timetable_metadata"],
        **data["section_metadata"].get(selected_section, {}),
    }
    col1.download_button(
        "Download selected class (CSV)",
        timetable_dataframe(section_rows).to_csv(index=False).encode("utf-8-sig"),
        file_name=f"class_{selected_section.replace(' ', '_')}.csv",
        mime="text/csv",
    )
    col1.download_button(
        "Download selected class (PDF)",
        timetable_pdf_bytes(
            section_rows,
            data["subjects"],
            data["faculty"],
            section_metadata,
            selected_section,
        ),
        file_name=f"class_{selected_section.replace(' ', '_')}.pdf",
        mime="application/pdf",
    )
    col1.download_button(
        "Download selected class (Excel)",
        timetable_excel_bytes(
            section_rows,
            data["subjects"],
            data["faculty"],
            section_metadata,
            selected_section,
        ),
        file_name=f"class_{selected_section.replace(' ', '_')}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    faculty_ids = sorted({row["faculty_id"] for row in rows})
    faculty_names = {row["faculty_id"]: row["faculty_name"] for row in rows}
    selected_faculty = col2.selectbox(
        "Faculty timetable",
        faculty_ids,
        format_func=lambda value: f"{value} — {faculty_names[value]}",
    )
    faculty_rows = [row for row in rows if row["faculty_id"] == selected_faculty]
    col2.download_button(
        "Download selected faculty (CSV)",
        timetable_dataframe(faculty_rows).to_csv(index=False).encode("utf-8-sig"),
        file_name=f"faculty_{selected_faculty}.csv",
        mime="text/csv",
    )
    room_ids = sorted({row["room_id"] for row in rows})
    room_names = {row["room_id"]: row["room_number"] for row in rows}
    selected_room = st.selectbox(
        "Classroom timetable",
        room_ids,
        format_func=lambda value: f"{value} — {room_names[value]}",
    )
    room_rows = [row for row in rows if row["room_id"] == selected_room]
    st.download_button(
        "Download selected classroom (CSV)",
        timetable_dataframe(room_rows).to_csv(index=False).encode("utf-8-sig"),
        file_name=f"room_{selected_room}.csv",
        mime="text/csv",
    )


def main() -> None:
    st.set_page_config(
        page_title="Faculty Timetable Optimizer",
        page_icon="📚",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    st.markdown(
        """
        <style>
        :root {
            color-scheme: light;
            --primary-color: #0f766e;
            --background-color: #f3f6fa;
            --secondary-background-color: #ffffff;
            --text-color: #203047;
        }
        .stApp {
            background:
                radial-gradient(ellipse at 90% 6%, rgba(20, 163, 148, 0.17), transparent 34%),
                radial-gradient(ellipse at 6% 74%, rgba(99, 82, 205, 0.09), transparent 38%),
                linear-gradient(135deg, #f5f8fc 0%, #edf6f6 54%, #f3f1fa 100%);
            background-attachment: fixed;
            color: #203047 !important;
        }
        [data-testid="stMainBlockContainer"] {
            max-width: 1480px;
            padding-top: 1.8rem;
            padding-bottom: 3rem;
        }
        [data-testid="stMain"] {
            color: #203047 !important;
        }
        [data-testid="stMain"] h1,
        [data-testid="stMain"] h2,
        [data-testid="stMain"] h3 {
            color: #15324b !important;
        }
        [data-testid="stMain"] p,
        [data-testid="stMain"] label,
        [data-testid="stMain"] li,
        [data-testid="stMain"] [data-testid="stMarkdownContainer"] {
            color: #34465c !important;
        }
        [data-testid="stSidebar"] {
            background: linear-gradient(165deg, #10263e 0%, #153b58 55%, #0c5d62 100%);
        }
        [data-testid="stSidebar"] h1,
        [data-testid="stSidebar"] p,
        [data-testid="stSidebar"] label,
        [data-testid="stSidebar"] [data-testid="stMarkdownContainer"] {
            color: #f4f8fc !important;
        }
        [data-testid="stSidebar"] [data-testid="stRadio"] label {
            color: #f4f8fc !important;
        }
        [data-testid="stSidebar"] [data-testid="stRadio"] label:hover {
            color: #99f6e4 !important;
        }
        [data-testid="stSidebar"] button {
            background: rgba(255, 255, 255, 0.1);
            border: 1px solid rgba(255, 255, 255, 0.22);
            border-radius: 10px;
            color: #ffffff !important;
        }
        [data-testid="stSidebar"] button p {
            color: #ffffff !important;
        }
        [data-testid="stSidebar"] button:hover {
            background: rgba(255, 255, 255, 0.18);
            border-color: rgba(255, 255, 255, 0.36);
        }
        .admin-brand {
            align-items: center;
            display: flex;
            gap: 12px;
            margin: 8px 0 16px;
        }
        .admin-brand-icon {
            align-items: center;
            background: rgba(167, 243, 208, 0.13);
            border: 1px solid rgba(167, 243, 208, 0.25);
            border-radius: 13px;
            color: #a7f3d0;
            display: flex;
            font-size: 0.9rem;
            font-weight: 800;
            height: 44px;
            justify-content: center;
            width: 44px;
        }
        .admin-brand-kicker {
            color: #a7f3d0;
            display: block;
            font-size: 0.62rem;
            font-weight: 750;
            letter-spacing: 0.13em;
        }
        .admin-brand-title {
            color: #ffffff;
            display: block;
            font-size: 1.02rem;
            font-weight: 700;
            margin-top: 3px;
        }
        .admin-session {
            background: rgba(255, 255, 255, 0.07);
            border: 1px solid rgba(255, 255, 255, 0.12);
            border-radius: 9px;
            color: #d7e8ef;
            font-size: 0.7rem;
            letter-spacing: 0.07em;
            margin: 0 0 18px;
            padding: 9px 11px;
        }
        .admin-session span {
            color: #6ee7b7;
            margin-right: 7px;
        }
        div[data-testid="stMetric"] {
            background: #ffffff;
            border: 1px solid #e4ebf2;
            border-top: 3px solid #16a394;
            border-radius: 16px;
            box-shadow: 0 8px 24px rgba(21, 50, 75, 0.055);
            padding: 18px 18px 16px;
            transition: transform 160ms ease, box-shadow 160ms ease;
        }
        div[data-testid="stMetric"]:hover {
            box-shadow: 0 12px 28px rgba(21, 50, 75, 0.11);
            transform: translateY(-2px);
        }
        .dashboard-hero {
            align-items: center;
            background: linear-gradient(118deg, #102a43 0%, #123f58 56%, #087e78 100%);
            border: 1px solid rgba(255, 255, 255, 0.12);
            border-radius: 24px;
            box-shadow: 0 18px 42px rgba(21, 50, 75, 0.18);
            display: flex;
            justify-content: space-between;
            margin: 4px 0 18px;
            min-height: 190px;
            overflow: hidden;
            padding: 34px 42px;
            position: relative;
        }
        .hero-content {
            max-width: 720px;
            position: relative;
            z-index: 1;
        }
        .dashboard-hero h1 {
            color: #ffffff !important;
            font-size: clamp(2.25rem, 4vw, 3.25rem);
            font-weight: 750;
            letter-spacing: -0.045em;
            line-height: 1.08;
            margin: 0;
        }
        .hero-orb {
            background: radial-gradient(circle, rgba(167, 243, 208, 0.18) 0%, rgba(167, 243, 208, 0.04) 48%, transparent 70%);
            border: 1px solid rgba(167, 243, 208, 0.13);
            border-radius: 50%;
            height: 360px;
            position: absolute;
            right: 2%;
            top: -55px;
            width: 360px;
        }
        .hero-orb::before,
        .hero-orb::after {
            border: 1px solid rgba(220, 252, 240, 0.16);
            border-radius: 50%;
            content: "";
            inset: 34px;
            position: absolute;
        }
        .hero-orb::after {
            inset: 72px;
        }
        .dashboard-section-title {
            color: #52657b;
            font-size: 0.72rem;
            font-weight: 750;
            letter-spacing: 0.13em;
            margin: 22px 0 12px;
        }
        .login-banner {
            align-items: center;
            background: linear-gradient(118deg, #102a43 0%, #123f58 56%, #087e78 100%);
            border-radius: 22px;
            box-shadow: 0 18px 42px rgba(21, 50, 75, 0.16);
            color: #ffffff;
            display: flex;
            gap: 20px;
            margin: 10px auto 10px;
            max-width: 640px;
            overflow: hidden;
            padding: 18px;
            position: relative;
        }
        .login-banner::after {
            border: 1px solid rgba(220, 252, 240, 0.18);
            border-radius: 50%;
            box-shadow: 0 0 0 22px rgba(220, 252, 240, 0.035), 0 0 0 48px rgba(220, 252, 240, 0.025);
            content: "";
            height: 190px;
            position: absolute;
            right: -74px;
            top: -105px;
            width: 190px;
        }
        .login-banner > div {
            position: relative;
            z-index: 1;
        }
        .login-mark {
            align-items: center;
            background: rgba(255, 255, 255, 0.12);
            border: 1px solid rgba(255, 255, 255, 0.22);
            border-radius: 16px;
            color: #a7f3d0;
            display: flex;
            flex: 0 0 58px;
            font-size: 1.05rem;
            font-weight: 800;
            height: 58px;
            justify-content: center;
        }
        .login-eyebrow {
            color: #a7f3d0;
            font-size: 0.68rem;
            font-weight: 750;
            letter-spacing: 0.14em;
        }
        .login-heading {
            color: #ffffff;
            font-size: 1.35rem;
            font-weight: 700;
            margin: 5px 0;
        }
        .login-copy {
            color: #d7e8ef;
            font-size: 0.9rem;
        }
        [data-testid="stMain"] [data-testid="stForm"] {
            background: #ffffff;
            border: 1px solid #e4ebf2;
            border-radius: 18px;
            box-shadow: 0 12px 32px rgba(21, 50, 75, 0.08);
            margin-left: auto;
            margin-right: auto;
            max-width: 640px;
            padding: 16px;
        }
        .snapshot-card {
            border: 1px solid #e4ebf2;
            border-radius: 18px;
            padding: 20px 23px;
        }
        .snapshot-ready {
            background: linear-gradient(145deg, #effcf7, #ffffff 74%);
        }
        .snapshot-review {
            background: linear-gradient(145deg, #fff7ed, #ffffff 74%);
        }
        .snapshot-waiting {
            background: linear-gradient(145deg, #eff6ff, #ffffff 74%);
        }
        .snapshot-card h3 {
            color: #15324b !important;
            font-size: 1.35rem;
            margin: 0 0 8px;
        }
        .snapshot-card p {
            color: #52657b !important;
            font-size: 0.9rem;
            line-height: 1.6;
        }
        [data-testid="stMain"] [data-testid="stImage"] img,
        [data-testid="stMain"] [data-testid="stPyplot"] {
            border-radius: 16px;
        }
        div[data-testid="stMetric"] label {
            color: #52657b !important;
        }
        div[data-testid="stMetric"] [data-testid="stMetricValue"] {
            color: #15324b !important;
        }
        [data-testid="stMain"] input,
        [data-testid="stMain"] textarea,
        [data-testid="stMain"] [data-baseweb="select"] > div {
            background-color: #ffffff !important;
            color: #203047 !important;
            border-color: #cbd7e3 !important;
        }
        [data-testid="stMain"] input::placeholder,
        [data-testid="stMain"] textarea::placeholder {
            color: #718198 !important;
        }
        [data-testid="stMain"] [data-testid="stDataFrame"] {
            border: 1px solid #dce5ef;
            border-radius: 12px;
            overflow: hidden;
        }
        [data-testid="stMain"] button[kind="primary"] {
            background: #0f766e;
            border-color: #0f766e;
            color: #ffffff !important;
        }
        [data-testid="stMain"] button[kind="primaryFormSubmit"] {
            background: #0f766e;
            border-color: #0f766e;
            color: #ffffff !important;
        }
        [data-testid="stMain"] button[kind="primary"] p {
            color: #ffffff !important;
        }
        [data-testid="stMain"] button[kind="primaryFormSubmit"] p {
            color: #ffffff !important;
        }
        [data-testid="stMain"] button[kind="primary"]:hover {
            background: #115e59;
            border-color: #115e59;
        }
        [data-testid="stMain"] button[kind="primaryFormSubmit"]:hover {
            background: #115e59;
            border-color: #115e59;
        }
        [data-testid="stMain"] button[kind="secondary"] {
            color: #15324b !important;
            border-color: #b8c7d6;
        }
        [data-testid="stMain"] button[kind="secondary"] p {
            color: #15324b !important;
        }
        [data-testid="stMain"] [data-testid="stAlert"] {
            border-radius: 12px;
        }
        @media (max-width: 760px) {
            .dashboard-hero {
                min-height: auto;
                padding: 26px 22px;
            }
            .hero-orb {
                right: -180px;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    if not require_authentication():
        st.stop()

    st.title("Faculty Timetable Optimizer")
    st.caption("SMART SCHEDULING · FACULTY WORKLOADS · WEEKLY INSIGHTS")
    try:
        data = load_data()
    except RuntimeError as error:
        st.error(str(error))
        st.stop()
    show_notice()

    with st.sidebar:
        st.markdown(
            """
            <div class="admin-brand">
                <div class="admin-brand-icon">FT</div>
                <div>
                    <span class="admin-brand-kicker">FACULTY TIMETABLE</span>
                    <span class="admin-brand-title">Scheduler Admin</span>
                </div>
            </div>
            <div class="admin-session"><span>●</span> SECURE ADMIN SESSION</div>
            """,
            unsafe_allow_html=True,
        )
        page = st.radio(
            "Navigation",
            [
                "Dashboard",
                "Faculty",
                "Subjects",
                "Classrooms",
                "Generate timetable",
                "Workload analysis",
                "Downloads",
            ],
            key="page_navigation",
        )
        st.divider()
        if st.button("Log out", width="stretch"):
            st.session_state.pop("dashboard_authenticated", None)
            st.rerun()
        st.divider()
        st.caption("Your records are saved locally in `data/college_data.json`.")

    if page == "Dashboard":
        dashboard_page(data)
    elif page == "Faculty":
        faculty_page(data)
    elif page == "Subjects":
        subject_page(data)
    elif page == "Classrooms":
        classroom_page(data)
    elif page == "Generate timetable":
        generation_page(data)
    elif page == "Workload analysis":
        workload_page(data)
    else:
        downloads_page(data)


if __name__ == "__main__":
    main()
