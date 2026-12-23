from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from core.config import TIMETABLE_RULES_VERSION
from core.database import connect
from services.group_service import build_schedule_group_ids, resync_all_term_groups
from services.offering_service import build_offering_activity_sessions
from services.session_service import load_saved_schedule_sessions
from services.quality_score import calculate_timetable_quality
from services.slot_service import ensure_schedule_load_fits_slots

if TYPE_CHECKING:
    import psycopg

try:
    import psycopg
    from psycopg import sql
except ImportError:
    psycopg = None  # type: ignore[assignment]
    sql = None  # type: ignore[assignment]

_generate_lock = threading.Lock()


def generate_timetable(
    optimizer_id: str = "cp_sat", optimization_mode: str = "balanced"
) -> dict[str, Any]:
    """Acquire generation lock and execute timetable generation with the chosen optimizer."""
    if not _generate_lock.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail="A timetable is already being built. Please wait for it to finish.",
        )
    try:
        return _generate_timetable_core(
            optimizer_id=optimizer_id, optimization_mode=optimization_mode
        )
    finally:
        _generate_lock.release()


def _generate_timetable_core(
    optimizer_id: str = "cp_sat", optimization_mode: str = "balanced"
) -> dict[str, Any]:
    """Execute timetable generation algorithm and persist assignments."""
    from services.optimizers import get_optimizer
    from timetable_scheduler import (
        Room,
        ScheduleInfeasibleError,
        ScheduleTimeoutError,
        Session,
        TimeSlot,
        get_optimization_mode,
    )

    try:
        mode_id, mode_profile = get_optimization_mode(optimization_mode)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    try:
        optimizer = get_optimizer(optimizer_id)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    if mode_id not in optimizer.supported_modes:
        raise HTTPException(
            status_code=400,
            detail=(
                f"The scheduling strategy '{mode_id}' is not supported by the build "
                f"method '{optimizer.id}'. Supported strategies: "
                + ", ".join(optimizer.supported_modes)
                + "."
            ),
        )

    try:
        with connect() as connection:
            resync_all_term_groups(connection)
            offerings = connection.execute(
                """
                SELECT co.id, co.instructor_id,
                       COALESCE(i.friday_available, FALSE),
                       co.weekly_lectures, co.weekly_sections, co.weekly_labs,
                       co.course_id, co.academic_term_id, co.lecture_online,
                       co.total_students
                FROM course_offerings co
                LEFT JOIN instructors i ON i.id = co.instructor_id
                ORDER BY co.id
                """,
            ).fetchall()
            groups_by_course_term: dict[tuple[int, int], list[tuple[int, int]]] = {}
            group_rows = connection.execute(
                """
                SELECT sg.course_id, sg.academic_term_id, sg.id,
                       sg.student_count, sg.group_number
                FROM student_groups sg
                ORDER BY sg.academic_term_id, sg.group_number, sg.id
                """,
            ).fetchall()
            shared_group_ids_by_group_id = build_schedule_group_ids(
                [
                    (group_id, academic_term_id, group_number)
                    for _, academic_term_id, group_id, _, group_number
                    in group_rows
                ]
            )
            shared_group_sizes: dict[int, int] = {}
            for _, _, group_id, student_count, _ in group_rows:
                shared_id = shared_group_ids_by_group_id[group_id]
                shared_group_sizes[shared_id] = max(
                    shared_group_sizes.get(shared_id, 0), int(student_count)
                )
            for course_id, academic_term_id, group_id, student_count, _ in group_rows:
                groups_by_course_term.setdefault(
                    (course_id, academic_term_id), []
                ).append((group_id, student_count))
            locked_rows = connection.execute(
                """
                SELECT offering_id, academic_term_id, activity_type,
                       session_number, time_slot_id, room_id
                FROM timetable_session_locks
                ORDER BY offering_id, activity_type, session_number
                """
            ).fetchall()
            room_rows = connection.execute(
                "SELECT id, capacity, room_type FROM rooms ORDER BY id"
            ).fetchall()
            slot_rows = connection.execute(
                """
                SELECT id, day_of_week,
                       EXTRACT(HOUR FROM start_time)::int * 60 + EXTRACT(MINUTE FROM start_time)::int,
                       EXTRACT(HOUR FROM end_time)::int * 60 + EXTRACT(MINUTE FROM end_time)::int
                FROM time_slots ORDER BY day_of_week, start_time
                """
            ).fetchall()
        offerings_by_course_term: dict[tuple[int, int], list[tuple]] = {}
        for offering_row in offerings:
            key = (offering_row[6], offering_row[7])  # course_id, academic_term_id
            offerings_by_course_term.setdefault(key, []).append(offering_row)

        sessions: list[Session] = []
        metadata: dict[int, tuple[int, int, int, str]] = {}
        database_group_ids_by_session: dict[int, tuple[int, ...]] = {}
        session_numbers: dict[tuple[int, str], int] = {}
        next_session_id = 1
        for (course_id, academic_term_id), course_offerings in (
            offerings_by_course_term.items()
        ):
            course_groups = groups_by_course_term.get(
                (course_id, academic_term_id), []
            )
            if not course_groups:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Course offering {course_offerings[0][0]} in term "
                        f"{academic_term_id} needs student groups before you can "
                        "build the timetable."
                    ),
                )

            for (
                offering_id,
                instructor_id,
                friday_available,
                lecture_online,
                activity_type,
                group_ids,
                student_count,
            ) in build_offering_activity_sessions(
                course_offerings, course_groups
            ):
                database_group_ids_by_session[next_session_id] = group_ids
                session_key = (offering_id, activity_type)
                session_numbers[session_key] = (
                    session_numbers.get(session_key, 0) + 1
                )
                logical_group_ids = tuple(
                    shared_group_ids_by_group_id[group_id] for group_id in group_ids
                )
                sessions.append(
                    Session(
                        next_session_id,
                        instructor_id,
                        logical_group_ids,
                        student_count,
                        activity_type,
                        friday_available,
                        online=lecture_online,
                        course_id=course_id,
                        group_sizes=tuple(
                            shared_group_sizes[group_id] for group_id in logical_group_ids
                        ),
                    )
                )
                metadata[next_session_id] = (
                    offering_id,
                    academic_term_id,
                    session_numbers[session_key],
                    activity_type,
                )
                next_session_id += 1

        if not sessions:
            raise HTTPException(
                status_code=400,
                detail="No course offerings with weekly classes were found. Add a course offering first.",
            )

        time_slots = [TimeSlot(*row) for row in slot_rows]
        ensure_schedule_load_fits_slots(sessions, time_slots)
        session_id_by_lock_key = {
            (offering_id, academic_term_id, activity_type.upper(), session_number): session_id
            for session_id, (offering_id, academic_term_id, session_number, activity_type)
            in metadata.items()
        }
        locked_time_slots: dict[int, int] = {}
        locked_room_ids: dict[int, int] = {}
        unmatched_locks = []
        for offering_id, academic_term_id, activity_type, session_number, time_slot_id, room_id in locked_rows:
            key = (offering_id, academic_term_id, activity_type, session_number)
            session_id = session_id_by_lock_key.get(key)
            if session_id is None:
                unmatched_locks.append(
                    f"offering {offering_id} / {activity_type} #{session_number}"
                )
            else:
                locked_time_slots[session_id] = time_slot_id
                if room_id is not None:
                    locked_room_ids[session_id] = room_id
        if unmatched_locks:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Some saved class locks no longer match the current course offering "
                    "class counts: " + ", ".join(unmatched_locks) + ". Unlock or restore those classes before you build the timetable."
                ),
            )

        assignments = optimizer.generate_schedule(
            sessions,
            [Room(*row) for row in room_rows],
            time_slots,
            locked_time_slots=locked_time_slots,
            locked_room_ids=locked_room_ids,
            optimization_mode=mode_id,
        )

        sessions_by_id = {
            session.session_id: session for session in sessions
        }
        session_rows = []
        for assignment in assignments:
            (
                offering_id,
                academic_term_id,
                session_number,
                activity_type,
            ) = metadata[assignment.session_id]
            session = sessions_by_id[assignment.session_id]
            session_rows.append(
                (
                    offering_id,
                    academic_term_id,
                    session.instructor_id,
                    assignment.room_id,
                    assignment.time_slot_id,
                    activity_type.upper(),
                    session_number,
                    session.online,
                    TIMETABLE_RULES_VERSION,
                )
            )

        with connect() as connection:
            connection.execute("DELETE FROM timetable_sessions")
            if session_rows:
                row_values = sql.SQL(", ").join(
                    sql.SQL("({})").format(
                        sql.SQL(", ").join(sql.Placeholder() for _ in row)
                    )
                    for row in session_rows
                )
                inserted_sessions = connection.execute(
                    sql.SQL(
                        """
                        INSERT INTO timetable_sessions
                            (offering_id, academic_term_id, instructor_id, room_id,
                             time_slot_id, activity_type, session_number, is_online,
                             schedule_version)
                        VALUES {}
                        RETURNING id, offering_id, activity_type, session_number
                        """
                    ).format(row_values),
                    tuple(value for row in session_rows for value in row),
                ).fetchall()
                session_ids = {
                    (offering_id, activity_type, session_number): session_id
                    for session_id, offering_id, activity_type, session_number
                    in inserted_sessions
                }
                group_rows = []
                for assignment in assignments:
                    offering_id, _, session_number, activity_type = metadata[
                        assignment.session_id
                    ]
                    session_id = session_ids[
                        (offering_id, activity_type.upper(), session_number)
                    ]
                    group_rows.extend(
                        (
                            session_id,
                            assignment.time_slot_id,
                            group_id,
                        )
                        for group_id in database_group_ids_by_session[
                            assignment.session_id
                        ]
                    )
                if group_rows:
                    connection.execute(
                        """
                        INSERT INTO session_groups
                            (session_id, time_slot_id, group_id)
                        SELECT group_data.session_id,
                               group_data.time_slot_id,
                               group_data.group_id
                        FROM unnest(%s::bigint[], %s::bigint[], %s::bigint[])
                            AS group_data(session_id, time_slot_id, group_id)
                        """,
                        (
                            [row[0] for row in group_rows],
                            [row[1] for row in group_rows],
                            [row[2] for row in group_rows],
                        ),
                    )
            schedule_sessions = load_saved_schedule_sessions(connection)
            quality = calculate_timetable_quality(connection, schedule_sessions)
    except ScheduleTimeoutError as error:
        raise HTTPException(status_code=504, detail=str(error)) from error
    except ScheduleInfeasibleError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except Exception as error:
        if psycopg and isinstance(error, psycopg.errors.UndefinedColumn):
            raise HTTPException(
                status_code=503,
                detail=(
                    "The database schema is outdated. Run 02_timetable_schema.sql "
                    "against this database, then try again."
                ),
            ) from error
        if psycopg and isinstance(error, psycopg.Error):
            diag_msg = getattr(error, "diag", None)
            msg = getattr(diag_msg, "message_primary", None) if diag_msg else str(error)
            raise HTTPException(
                status_code=503,
                detail=f"The database operation failed: {msg or str(error)}",
            ) from error
        raise
    return {
        "scheduled_sessions": len(schedule_sessions),
        "sessions": schedule_sessions,
        "quality": quality,
        "is_current": True,
        "optimizer": optimizer.id,
        "optimizer_name": optimizer.name,
        "optimization_mode": mode_id,
        "optimization_mode_name": mode_profile["name"],
        "optimization_mode_description": mode_profile["description"],
    }
