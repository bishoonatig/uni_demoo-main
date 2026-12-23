from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from core.config import COURSE_ACTIVITY_TYPES
from core.database import connect
from core.utils import json_value
from services.group_service import build_group_sizes, sync_course_groups, sync_term_groups

if TYPE_CHECKING:
    import psycopg

try:
    import psycopg
except ImportError:
    psycopg = None  # type: ignore[assignment]


def is_seconded_lecture(activity_type: str, friday_available: bool) -> bool:
    """Check if an activity is an in-person lecture assigned to a seconded instructor."""
    return activity_type.upper() == "LECTURE" and friday_available


def normalize_room_type(value: str) -> str:
    """Normalize room type string to uppercase and validate."""
    normalized = value.strip().upper()
    if normalized not in {"LECTURE", "SECTION", "LAB"}:
        raise HTTPException(
            status_code=422,
            detail="Room type must be Lecture, Section, or Lab.",
        )
    return normalized


def normalize_teaching_types(values: Any) -> list[str]:
    """Validate and normalize a list of teaching types to unique lowercase strings."""
    if not isinstance(values, list):
        raise HTTPException(
            status_code=422,
            detail="Choose one or more class types.",
        )
    normalized = list(dict.fromkeys(str(value).strip().lower() for value in values))
    if not normalized or set(normalized) - COURSE_ACTIVITY_TYPES:
        raise HTTPException(
            status_code=422,
            detail="Select at least one class type: lecture, section, or lab.",
        )
    return normalized


def build_offering_activity_sessions(
    offerings: list[tuple],
    course_groups: list[tuple[int, int]],
) -> list[tuple[int, int | None, bool, bool, str, tuple[int, ...], int]]:
    """Allocate groups per activity type proportionally based on each offering's
    total_students relative to the sum of students for that same activity.

    Offering rows:
    (id, instructor_id, friday_available, weekly_lectures, weekly_sections,
     weekly_labs, course_id, academic_term_id, lecture_online, total_students)
    """
    total_groups = len(course_groups)

    # Bucket offerings by the activities they teach
    activity_offerings: dict[str, list[tuple]] = {
        "lecture": [],
        "section": [],
        "lab": [],
    }
    for offering in offerings:
        weekly_counts = {
            "lecture": offering[3],
            "section": offering[4],
            "lab": offering[5],
        }
        for activity, count in weekly_counts.items():
            if count > 0:
                activity_offerings[activity].append(offering)

    activity_sessions = []

    for activity in ("lecture", "section", "lab"):
        act_offerings = activity_offerings[activity]
        if not act_offerings:
            continue

        has_student_counts = any(len(o) > 9 for o in act_offerings)
        total_activity_students = (
            sum(o[9] for o in act_offerings if len(o) > 9)
            if has_student_counts
            else 0
        )
        cumulative = 0

        for i, offering in enumerate(act_offerings):
            (
                offering_id,
                instructor_id,
                friday_available,
                _weekly_lec,
                _weekly_sec,
                _weekly_lab,
                _course_id,
                _term_id,
                lecture_online,
                *rest,
            ) = offering
            offering_students = rest[0] if rest else 0

            # Proportional group slice for this instructor/activity
            if total_activity_students > 0:
                start_idx = round(cumulative * total_groups / total_activity_students)
                cumulative += offering_students
                end_idx = round(cumulative * total_groups / total_activity_students)
            elif i == 0:
                start_idx, end_idx = 0, total_groups
            else:
                continue

            offering_groups = course_groups[start_idx:end_idx]
            if not offering_groups:
                continue

            for activity_type, group_ids, student_count in build_course_activity_specs(
                offering_groups, [activity]
            ):
                activity_sessions.append(
                    (
                        offering_id,
                        instructor_id,
                        friday_available,
                        activity_type == "lecture" and bool(lecture_online),
                        activity_type,
                        group_ids,
                        student_count,
                    )
                )

    return activity_sessions


def build_course_activity_specs(
    offering_groups: list[tuple[int, int]], teaching_types: list[str]
) -> list[tuple[str, tuple[int, ...], int]]:
    """Build activity tuples (activity_type, group_ids, student_count) based on offering groups."""
    group_pairs = [
        offering_groups[index : index + 2]
        for index in range(0, len(offering_groups), 2)
    ]
    specs = []
    if "lecture" in teaching_types:
        specs.extend(
            (
                "lecture",
                tuple(group_id for group_id, _ in pair),
                sum(student_count for _, student_count in pair),
            )
            for pair in group_pairs
        )
    if "section" in teaching_types:
        specs.extend(
            ("section", (group_id,), student_count)
            for group_id, student_count in offering_groups
        )
    if "lab" in teaching_types:
        specs.extend(
            ("lab", (group_id,), student_count)
            for group_id, student_count in offering_groups
        )
    return specs


def offering_teaching_types(offering: dict[str, Any]) -> list[str]:
    """Extract list of active teaching types for a course offering record."""
    return [
        activity
        for activity, field in (
            ("lecture", "weekly_lectures"),
            ("section", "weekly_sections"),
            ("lab", "weekly_labs"),
        )
        if offering.get(field, 0) > 0
    ]


def prepare_course_offering(
    connection: psycopg.Connection,
    values: dict[str, Any],
    offering_id: int | None = None,
) -> tuple[list[str], int, int, int, int]:
    """Validate and compute derived session counts for a course offering."""
    required_fields = {
        "course_id",
        "academic_term_id",
        "instructor_id",
        "total_students",
        "teaching_types",
        "lecture_online",
    }
    if set(values) != required_fields:
        raise HTTPException(
            status_code=422,
            detail=(
                "Choose a course and term, enter the number of students, and select at least one "
                "class type. Instructor is optional."
            ),
        )
    total_students = values["total_students"]
    if (
        isinstance(total_students, bool)
        or not isinstance(total_students, int)
        or total_students < 1
    ):
        raise HTTPException(
            status_code=422,
            detail="The number of students in the course offering must be a whole number greater than 0.",
        )
    instructor_id = values["instructor_id"]
    if instructor_id is not None:
        instructor = connection.execute(
            "SELECT id FROM instructors WHERE id = %s",
            (instructor_id,),
        ).fetchone()
        if instructor is None:
            raise HTTPException(status_code=404, detail="Instructor not found.")

    teaching_types = normalize_teaching_types(values["teaching_types"])
    if not isinstance(values["lecture_online"], bool):
        raise HTTPException(
            status_code=422,
            detail="Choose whether the lectures are online.",
        )
    if values["lecture_online"] and "lecture" not in teaching_types:
        raise HTTPException(
            status_code=422,
            detail="You can set lectures to online only when Lecture is selected.",
        )
    course = connection.execute(
        "SELECT id FROM courses WHERE id = %s",
        (values["course_id"],),
    ).fetchone()
    if course is None:
        raise HTTPException(status_code=404, detail="Course not found.")

    term = connection.execute(
        "SELECT id FROM academic_terms WHERE id = %s",
        (values["academic_term_id"],),
    ).fetchone()
    if term is None:
        raise HTTPException(status_code=404, detail="Academic term not found.")

    # Count groups for THIS offering only (used for weekly session counts)
    group_count = len(build_group_sizes(total_students))

    return (
        teaching_types,
        total_students,
        (group_count + 1) // 2 if "lecture" in teaching_types else 0,
        group_count if "section" in teaching_types else 0,
        group_count if "lab" in teaching_types else 0,
    )


def create_course_offering(values: dict[str, Any]) -> dict[str, Any]:
    """Create a new course offering and sync groups & timetable."""
    try:
        with connect() as connection:
            (
                teaching_types,
                total_students,
                weekly_lectures,
                weekly_sections,
                weekly_labs,
            ) = prepare_course_offering(connection, values)
            cursor = connection.execute(
                """
                INSERT INTO course_offerings
                    (course_id, academic_term_id, instructor_id,
                     total_students, weekly_lectures, weekly_sections, weekly_labs,
                     has_lab, lecture_online)
                 VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING *
                """,
                (
                    values["course_id"],
                    values["academic_term_id"],
                    values["instructor_id"],
                    total_students,
                    weekly_lectures,
                    weekly_sections,
                    weekly_labs,
                    "lab" in teaching_types,
                    values["lecture_online"],
                ),
            )
            row = cursor.fetchone()
            columns = [column.name for column in cursor.description]
            generated_groups = sync_course_groups(
                connection, row[columns.index("id")]
            )
            connection.execute(
                "DELETE FROM timetable_sessions WHERE academic_term_id = %s",
                (values["academic_term_id"],),
            )
    except Exception as error:
        if psycopg and isinstance(error, psycopg.errors.ForeignKeyViolation):
            raise HTTPException(
                status_code=422,
                detail="One of the selected course, term, or instructor records no longer exists.",
            ) from error
        if psycopg and isinstance(error, psycopg.errors.UndefinedColumn):
            raise HTTPException(
                status_code=503,
                detail="The database schema is outdated. Run 02_timetable_schema.sql against this database, then try again.",
            ) from error
        if psycopg and isinstance(error, psycopg.Error):
            diag_msg = getattr(error, "diag", None)
            msg = getattr(diag_msg, "message_primary", None) if diag_msg else str(error)
            raise HTTPException(
                status_code=400,
                detail=f"Could not save the course offering: {msg or str(error)}",
            ) from error
        raise

    record = {key: json_value(value) for key, value in zip(columns, row)}
    record["derived_sessions"] = {
        "lectures": weekly_lectures,
        "sections": weekly_sections,
        "labs": weekly_labs,
    }
    record.update(generated_groups)
    record["teaching_types"] = teaching_types
    record["timetable_invalidated_terms"] = [values["academic_term_id"]]
    return record


def update_course_offering(offering_id: int, values: dict[str, Any]) -> dict[str, Any]:
    """Update an existing course offering."""
    try:
        with connect() as connection:
            existing = connection.execute(
                "SELECT academic_term_id, course_id FROM course_offerings WHERE id = %s FOR UPDATE",
                (offering_id,),
            ).fetchone()
            if existing is None:
                raise HTTPException(status_code=404, detail="Course offering not found.")
            (
                teaching_types,
                total_students,
                weekly_lectures,
                weekly_sections,
                weekly_labs,
            ) = prepare_course_offering(connection, values, offering_id)
            affected_terms = sorted({existing[0], values["academic_term_id"]})
            connection.execute(
                "DELETE FROM timetable_sessions WHERE academic_term_id = ANY(%s)",
                (affected_terms,),
            )
            cursor = connection.execute(
                """
                UPDATE course_offerings
                SET course_id = %s, academic_term_id = %s,
                    instructor_id = %s, total_students = %s, weekly_lectures = %s,
                    weekly_sections = %s, weekly_labs = %s, has_lab = %s,
                    lecture_online = %s
                WHERE id = %s
                RETURNING *
                """,
                (
                    values["course_id"],
                    values["academic_term_id"],
                    values["instructor_id"],
                    total_students,
                    weekly_lectures,
                    weekly_sections,
                    weekly_labs,
                    "lab" in teaching_types,
                    values["lecture_online"],
                    offering_id,
                ),
            )
            row = cursor.fetchone()
            columns = [column.name for column in cursor.description]
            generated_groups = sync_course_groups(connection, offering_id)
            if existing[0] != values["academic_term_id"]:
                sync_term_groups(connection, existing[0])
    except Exception as error:
        if psycopg and isinstance(error, psycopg.errors.ForeignKeyViolation):
            raise HTTPException(
                status_code=422,
                detail="One of the selected course, term, or instructor records no longer exists.",
            ) from error
        if psycopg and isinstance(error, psycopg.errors.UndefinedColumn):
            raise HTTPException(
                status_code=503,
                detail="The database schema is outdated. Run 02_timetable_schema.sql against this database, then try again.",
            ) from error
        if psycopg and isinstance(error, psycopg.Error):
            raise HTTPException(
                status_code=400,
                detail="Could not update the course offering; check the selected records.",
            ) from error
        raise

    record = {key: json_value(value) for key, value in zip(columns, row)}
    record["teaching_types"] = teaching_types
    record["derived_sessions"] = {
        "lectures": weekly_lectures,
        "sections": weekly_sections,
        "labs": weekly_labs,
    }
    record.update(generated_groups)
    record["timetable_invalidated_terms"] = affected_terms
    return record


def delete_course_offering(offering_id: int) -> dict[str, Any]:
    """Delete a course offering and clean up saved schedules."""
    try:
        with connect() as connection:
            offering = connection.execute(
                "SELECT academic_term_id, course_id FROM course_offerings WHERE id = %s FOR UPDATE",
                (offering_id,),
            ).fetchone()
            if offering is None:
                raise HTTPException(status_code=404, detail="Course offering not found.")
            connection.execute(
                "DELETE FROM timetable_sessions WHERE academic_term_id = %s",
                (offering[0],),
            )
            connection.execute(
                "DELETE FROM course_offerings WHERE id = %s",
                (offering_id,),
            )
            sync_term_groups(connection, offering[0])
    except Exception as error:
        if psycopg and isinstance(error, psycopg.Error):
            raise HTTPException(
                status_code=400,
                detail="Could not delete the course offering.",
            ) from error
        raise
    return {
        "id": offering_id,
        "timetable_invalidated_terms": [offering[0]],
    }
