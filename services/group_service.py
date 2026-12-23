from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from core.config import MAX_GROUP_SIZE

if TYPE_CHECKING:
    import psycopg


def group_label(group_number: int) -> str:
    """Convert a 1-based group number into an alphabetical label ('a', 'b', ..., 'z', 'aa', ...)."""
    label = ""
    while group_number:
        group_number, remainder = divmod(group_number - 1, 26)
        label = chr(ord("a") + remainder) + label
    return label


def build_schedule_group_ids(
    student_groups: list[tuple[int, int, int]],
) -> dict[int, int]:
    """Map database group IDs to shared schedule group IDs based on (academic_term_id, group_number)."""
    shared_ids: dict[tuple[int, int], int] = {}
    group_ids_by_id: dict[int, int] = {}
    for group_id, academic_term_id, group_number in student_groups:
        group_key = (academic_term_id, group_number)
        if group_key not in shared_ids:
            shared_ids[group_key] = len(shared_ids) + 1
        group_ids_by_id[group_id] = shared_ids[group_key]
    return group_ids_by_id


def build_group_sizes(total_students: int) -> list[int]:
    """Split total students into chunks of at most MAX_GROUP_SIZE."""
    return [
        min(MAX_GROUP_SIZE, total_students - start)
        for start in range(0, total_students, MAX_GROUP_SIZE)
    ]


def add_missing_groups_by_total(
    connection: psycopg.Connection,
    course_id: int,
    academic_term_id: int,
    total_students: int,
) -> dict[str, Any]:
    """Create student groups based on a given total_students count (sum across all offerings)."""
    existing_groups = connection.execute(
        """
        SELECT group_number, student_count
        FROM student_groups
        WHERE course_id = %s AND academic_term_id = %s
        ORDER BY group_number
        FOR UPDATE
        """,
        (course_id, academic_term_id),
    ).fetchall()
    existing_total = sum(student_count for _, student_count in existing_groups)

    first_group_number = max(
        (group_number for group_number, _ in existing_groups), default=0
    ) + 1
    group_sizes = build_group_sizes(max(0, total_students - existing_total))
    if group_sizes:
        group_rows = connection.execute(
            """
            INSERT INTO student_groups
                (course_id, academic_term_id, group_number, student_count)
            SELECT %s, %s, %s + group_data.ordinality::integer - 1,
                   group_data.student_count
            FROM unnest(%s::integer[]) WITH ORDINALITY
                AS group_data(student_count, ordinality)
            RETURNING id, group_number, student_count
            """,
            (course_id, academic_term_id, first_group_number, group_sizes),
        ).fetchall()
    else:
        group_rows = []
    generated_groups = [
        {
            "id": group_id,
            "group_number": group_number,
            "group_label": group_label(group_number),
            "student_count": student_count,
        }
        for group_id, group_number, student_count in sorted(
            group_rows, key=lambda group: group[1]
        )
    ]
    return {
        "groups": generated_groups,
        "group_count": len(existing_groups) + len(generated_groups),
    }


def add_missing_groups(
    connection: psycopg.Connection, offering_id: int
) -> dict[str, Any]:
    offering = connection.execute(
        """
        SELECT co.course_id, co.academic_term_id, co.total_students
        FROM course_offerings co
        WHERE co.id = %s
        FOR UPDATE OF co
        """,
        (offering_id,),
    ).fetchone()
    if offering is None:
        raise HTTPException(status_code=404, detail="Course offering not found.")
    course_id, academic_term_id, total_students = offering

    existing_groups = connection.execute(
        """
        SELECT group_number, student_count
        FROM student_groups
        WHERE course_id = %s AND academic_term_id = %s
        ORDER BY group_number
        FOR UPDATE
        """,
        (course_id, academic_term_id),
    ).fetchall()
    existing_total = sum(student_count for _, student_count in existing_groups)
    if existing_total > total_students:
        raise HTTPException(
            status_code=409,
            detail="The current student groups add up to more students than the course total.",
        )

    first_group_number = max(
        (group_number for group_number, _ in existing_groups), default=0
    ) + 1
    group_sizes = build_group_sizes(total_students - existing_total)
    if group_sizes:
        group_rows = connection.execute(
            """
            INSERT INTO student_groups
                (course_id, academic_term_id, group_number, student_count)
            SELECT %s, %s, %s + group_data.ordinality::integer - 1,
                   group_data.student_count
            FROM unnest(%s::integer[]) WITH ORDINALITY
                AS group_data(student_count, ordinality)
            RETURNING id, group_number, student_count
            """,
            (course_id, academic_term_id, first_group_number, group_sizes),
        ).fetchall()
    else:
        group_rows = []
    generated_groups = [
        {
            "id": group_id,
            "group_number": group_number,
            "group_label": group_label(group_number),
            "student_count": student_count,
        }
        for group_id, group_number, student_count in sorted(
            group_rows, key=lambda group: group[1]
        )
    ]

    return {
        "groups": generated_groups,
        "group_count": len(existing_groups) + len(generated_groups),
    }


def purge_term_schedule(connection: psycopg.Connection, academic_term_id: int) -> None:
    """session_groups references student_groups without ON DELETE CASCADE, so the
    term's saved timetable must go before any of its groups are deleted."""
    connection.execute(
        """
        DELETE FROM session_groups
        WHERE session_id IN (
            SELECT id FROM timetable_sessions WHERE academic_term_id = %s
        )
        """,
        (academic_term_id,),
    )
    connection.execute(
        "DELETE FROM timetable_sessions WHERE academic_term_id = %s",
        (academic_term_id,),
    )


def sync_term_groups(
    connection: psycopg.Connection, academic_term_id: int
) -> dict[str, Any]:
    """Groups are defined per term: the term's group count comes from the
    highest total_students among all its offerings (e.g. 120 -> 6 groups of 20).
    Every course offered in the term gets that same set of groups, so group
    letters mean the same students across the whole term."""
    total_students = (
        connection.execute(
            """
            SELECT MAX(total_students)
            FROM course_offerings
            WHERE academic_term_id = %s
            """,
            (academic_term_id,),
        ).fetchone()[0]
        or 0
    )
    expected_sizes = build_group_sizes(total_students)
    course_ids = [
        row[0]
        for row in connection.execute(
            """
            SELECT DISTINCT course_id
            FROM course_offerings
            WHERE academic_term_id = %s
            """,
            (academic_term_id,),
        ).fetchall()
    ]
    # Courses no longer offered in this term must not keep groups.
    stale = connection.execute(
        """
        SELECT 1 FROM student_groups
        WHERE academic_term_id = %s AND NOT (course_id = ANY(%s::bigint[]))
        LIMIT 1
        """,
        (academic_term_id, course_ids),
    ).fetchone()
    if stale is not None:
        purge_term_schedule(connection, academic_term_id)
        connection.execute(
            """
            DELETE FROM student_groups
            WHERE academic_term_id = %s AND NOT (course_id = ANY(%s::bigint[]))
            """,
            (academic_term_id, course_ids),
        )
    generated_groups: list[dict[str, Any]] = []
    for course_id in course_ids:
        existing_groups = connection.execute(
            """
            SELECT student_count
            FROM student_groups
            WHERE course_id = %s AND academic_term_id = %s
            ORDER BY group_number
            """,
            (course_id, academic_term_id),
        ).fetchall()
        if [count for (count,) in existing_groups] != expected_sizes:
            purge_term_schedule(connection, academic_term_id)
            connection.execute(
                """
                DELETE FROM student_groups
                WHERE course_id = %s AND academic_term_id = %s
                """,
                (course_id, academic_term_id),
            )
            result = add_missing_groups_by_total(
                connection, course_id, academic_term_id, total_students
            )
            generated_groups.extend(result["groups"])
    return {"groups": generated_groups, "group_count": len(expected_sizes)}


def resync_all_term_groups(connection: psycopg.Connection) -> None:
    """Bring every term's groups in line with its highest total_students.
    Terms whose groups changed lose their saved timetable (it is outdated)."""
    term_ids = [
        row[0]
        for row in connection.execute(
            """
            SELECT academic_term_id FROM course_offerings
            UNION
            SELECT academic_term_id FROM student_groups
            WHERE academic_term_id IS NOT NULL
            """
        ).fetchall()
    ]
    for term_id in sorted(term_ids):
        result = sync_term_groups(connection, term_id)
        if result["groups"]:
            connection.execute(
                "DELETE FROM timetable_sessions WHERE academic_term_id = %s",
                (term_id,),
            )


def sync_course_groups(
    connection: psycopg.Connection, offering_id: int
) -> dict[str, Any]:
    offering = connection.execute(
        "SELECT academic_term_id FROM course_offerings WHERE id = %s",
        (offering_id,),
    ).fetchone()
    if offering is None:
        raise HTTPException(status_code=404, detail="Course offering not found.")
    return sync_term_groups(connection, offering[0])
