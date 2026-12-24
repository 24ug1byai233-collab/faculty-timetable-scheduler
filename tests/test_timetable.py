import json
import unittest
from pathlib import Path

from genetic_algorithm import generate_timetable
from timetable import SchedulingError, validate_timetable


PROJECT_DIR = Path(__file__).resolve().parents[1]


class TimetableGenerationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sample = json.loads((PROJECT_DIR / "sample_data.json").read_text(encoding="utf-8"))
        cls.faculty = sample["faculty"]
        cls.subjects = sample["subjects"]
        cls.rooms = sample["classrooms"]

    def test_sample_data_generates_complete_clash_free_timetable(self):
        rows = generate_timetable(
            self.faculty,
            self.subjects,
            self.rooms,
            population_size=24,
            generations=30,
            seed=7,
        )

        expected_lectures = sum(subject["weekly_lectures"] for subject in self.subjects)
        self.assertEqual(len(rows), expected_lectures)
        self.assertEqual(validate_timetable(rows, self.faculty, self.rooms), [])
        for subject in self.subjects:
            scheduled = [row for row in rows if row["subject_code"] == subject["subject_code"]]
            self.assertEqual(len(scheduled), subject["weekly_lectures"])
        daily_periods = {}
        for row in rows:
            periods = daily_periods.setdefault((row["section"], row["day"]), set())
            periods.update(range(row["period_number"], row["end_period_number"] + 1))
        self.assertTrue(all(len(periods) <= 6 for periods in daily_periods.values()))

    def test_subject_is_scheduled_for_each_selected_section(self):
        subject = {
            "subject_code": "CS101",
            "subject_name": "Programming Fundamentals",
            "faculty_id": "",
            "weekly_lectures": 2,
            "sections": ["CSE-A", "CSE-B"],
            "class_size": 30,
            "room_type": "Classroom",
        }
        faculty = [self.faculty[0]]
        rooms = [room for room in self.rooms if room["room_type"] == "Classroom"][:2]

        rows = generate_timetable(
            faculty,
            [subject],
            rooms,
            population_size=16,
            generations=20,
            seed=13,
        )

        self.assertEqual(len(rows), 4)
        for section in subject["sections"]:
            section_rows = [row for row in rows if row["section"] == section]
            self.assertEqual(len(section_rows), 2)
        self.assertEqual(validate_timetable(rows, faculty, rooms), [])

    def test_impossible_section_load_is_rejected(self):
        subjects = [
            {
                "subject_code": "OVER",
                "subject_name": "Overloaded section",
                "faculty_id": "",
                "weekly_lectures": 43,
                "section": "CSE-X",
                "room_type": "Classroom",
            }
        ]
        faculty = [
            {
                "faculty_id": "F1",
                "name": "Faculty One",
                "subjects": ["OVER"],
                "max_weekly_workload": 40,
                "available_slots": [],
            }
        ]
        with self.assertRaises(SchedulingError):
            generate_timetable(
                faculty,
                subjects,
                self.rooms,
                population_size=8,
                generations=1,
                seed=1,
            )

    def test_room_must_fit_the_class_enrollment(self):
        subject = {
            "subject_code": "CS101",
            "subject_name": "Small room test",
            "faculty_id": "F001",
            "weekly_lectures": 1,
            "section": "CSE-S",
            "class_size": 41,
            "room_type": "Classroom",
        }
        small_room = [room for room in self.rooms if room["room_id"] == "R102"]
        with self.assertRaisesRegex(SchedulingError, "no classroom can hold 41 students"):
            generate_timetable(
                self.faculty,
                [subject],
                small_room,
                population_size=8,
                generations=1,
                seed=1,
            )

    def test_assigned_faculty_must_be_qualified(self):
        subject = {
            "subject_code": "CS101",
            "subject_name": "Programming Fundamentals",
            "faculty_id": "F003",
            "weekly_lectures": 1,
            "section": "CSE-S",
            "class_size": 30,
            "room_type": "Classroom",
        }
        with self.assertRaisesRegex(SchedulingError, "not listed as qualified"):
            generate_timetable(
                self.faculty,
                [subject],
                self.rooms,
                population_size=8,
                generations=1,
                seed=1,
            )

    def test_infeasible_faculty_minimum_is_reported_before_search(self):
        faculty = [
            {
                "faculty_id": "F1",
                "name": "Faculty One",
                "subjects": ["CS101"],
                "max_weekly_workload": 12,
                "available_slots": [],
            }
        ]
        subject = {
            "subject_code": "CS101",
            "subject_name": "Programming Fundamentals",
            "faculty_id": "F1",
            "weekly_lectures": 3,
            "section": "CSE-S",
            "class_size": 30,
            "room_type": "Classroom",
        }
        with self.assertRaisesRegex(
            SchedulingError,
            "4-period faculty minimum is not achievable",
        ):
            generate_timetable(
                faculty,
                [subject],
                self.rooms,
                settings={
                    "minimum_weekly_workload": 4,
                    "enforce_minimum_weekly_workload": True,
                },
            )

    def test_classes_can_finish_before_the_last_period(self):
        subjects = [{
            "subject_code": "CS101",
            "subject_name": "Programming Fundamentals",
            "faculty_id": "F001",
            "weekly_lectures": 3,
            "section": "CSE-EARLY",
            "class_size": 30,
            "room_type": "Classroom",
        }]
        rows = generate_timetable(
            [self.faculty[0]],
            subjects,
            self.rooms,
            population_size=12,
            generations=2,
            seed=3,
        )
        self.assertEqual(len(rows), 3)
        self.assertLess(max(row["end_period_number"] for row in rows), 7)
        self.assertEqual(validate_timetable(rows, [self.faculty[0]], self.rooms), [])

    def test_no_subject_repeats_on_the_same_day(self):
        subject = {
            "subject_code": "CS101",
            "subject_name": "Programming Fundamentals",
            "faculty_id": "F001",
            "weekly_lectures": 5,
            "section": "CSE-S",
            "class_size": 30,
            "room_type": "Classroom",
        }
        rows = generate_timetable(
            self.faculty,
            [subject],
            self.rooms,
            population_size=16,
            generations=20,
            seed=13,
        )
        seen: set[tuple[str, str, str]] = set()
        for row in rows:
            key = (row["section"], row["day"], row["subject_code"])
            self.assertNotIn(key, seen)
            seen.add(key)
        self.assertEqual(validate_timetable(rows, self.faculty, self.rooms), [])

    def test_minimum_faculty_workload_is_optional(self):
        subject = {
            "subject_code": "CS101",
            "subject_name": "Programming Fundamentals",
            "faculty_id": "F001",
            "weekly_lectures": 3,
            "section": "CSE-S",
            "class_size": 30,
            "room_type": "Classroom",
        }
        rows = generate_timetable(
            self.faculty,
            [subject],
            self.rooms,
            population_size=16,
            generations=20,
            seed=13,
        )
        issues = validate_timetable(
            rows,
            self.faculty,
            self.rooms,
            settings={
                "minimum_weekly_workload": 4,
                "enforce_minimum_weekly_workload": True,
            },
        )
        self.assertTrue(
            any(issue["type"] == "Faculty minimum workload" for issue in issues)
        )
        self.assertTrue(
            any(
                issue["type"] == "Faculty minimum workload"
                and issue["faculty_id"] == "F002"
                for issue in issues
            )
        )


if __name__ == "__main__":
    unittest.main()
