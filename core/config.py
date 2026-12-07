from __future__ import annotations

import os
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

MAX_GROUP_SIZE = 20
PERIODS_PER_DAY = 6
PERIOD_DURATION_MINUTES = 100
BREAK_DURATION_MINUTES = 20
FRIDAY = 5
SATURDAY = 6
TEACHING_DAYS = (1, 2, 3, 4, 5, 6, 7)
COURSE_ACTIVITY_TYPES = frozenset({"lecture", "section", "lab"})
TIMETABLE_RULES_VERSION = 5

ENTITIES: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "departments": ("departments", "id", ("name",)),
    "academic_terms": (
        "academic_terms",
        "id",
        ("name", "start_date", "end_date"),
    ),
    "instructors": (
        "instructors",
        "id",
        (
            "name",
            "department_id",
            "part_time",
            "friday_available",
        ),
    ),
    "courses": (
        "courses",
        "id",
        ("code", "name", "department_id"),
    ),
    "rooms": ("rooms", "id", ("name", "capacity", "room_type")),
    "time_slots": (
        "time_slots",
        "id",
        ("day_of_week", "start_time", "end_time"),
    ),
    "student_groups": (
        "student_groups",
        "id",
        ("course_id", "academic_term_id", "group_number", "student_count"),
    ),
    "course_offerings": (
        "course_offerings",
        "id",
        (
            "course_id",
            "academic_term_id",
            "instructor_id",
            "total_students",
            "teaching_types",
            "lecture_online",
        ),
    ),
}

DELETABLE_ENTITIES = frozenset(
    {"departments", "academic_terms", "instructors", "courses", "rooms"}
)
