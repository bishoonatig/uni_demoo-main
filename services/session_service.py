from __future__ import annotations

from datetime import time
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from core.config import TIMETABLE_RULES_VERSION
from core.database import connect
from schemas.schedule import ScheduleSessionSwap, ScheduleSessionUpdate
from services.offering_service import is_seconded_lecture
from services.slot_service import schedule_slot_window
from services.quality_score import calculate_timetable_quality

if TYPE_CHECKING:
    import psycopg

try:
    import psycopg
except ImportError:
    psycopg = None  # type: ignore[assignment]


def load_saved_schedule_sessions(connection: psycopg.Connection) -> list[dict[str, Any]]:
    """Load all saved timetable sessions and aggregated group IDs."""
    rows = connection.execute(
        """
        SELECT ts.id, ts.offering_id, ts.academic_term_id,
               ts.activity_type, ts.session_number, ts.room_id,
               ts.is_online, ts.time_slot_id, ts.instructor_id, i.name,
               (ts.activity_type = 'LECTURE' AND NOT ts.is_online
                   AND COALESCE(i.friday_available, FALSE)) AS is_biweekly,
               ts.schedule_version,
               COALESCE(
                   array_agg(sg.group_id ORDER BY sg.group_id)
                       FILTER (WHERE sg.group_id IS NOT NULL),
                   ARRAY[]::BIGINT[]
               ) AS group_ids
        FROM timetable_sessions ts
        LEFT JOIN session_groups sg ON sg.session_id = ts.id
        LEFT JOIN instructors i ON i.id = ts.instructor_id
        GROUP BY ts.id, i.name, i.friday_available
        ORDER BY ts.academic_term_id, ts.id
        """
    ).fetchall()
    return [
        {
            "session_id": row[0],
            "offering_id": row[1],
            "academic_term_id": row[2],
            "activity_type": row[3].lower(),
            "session_number": row[4],
            "room_id": row[5],
            "is_online": row[6],
            "time_slot_id": row[7],
            "instructor_id": row[8],
            "instructor_name": row[9],
            "is_biweekly": row[10],
            "schedule_version": row[11],
            "group_ids": row[12],
        }
        for row in rows
    ]


def get_saved_schedule() -> dict[str, Any]:
    """Retrieve full saved timetable."""
    try:
        with connect() as connection:
            sessions = load_saved_schedule_sessions(connection)
            quality_score = calculate_timetable_quality(connection, sessions)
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
            raise HTTPException(
                status_code=503, detail="Could not load the saved timetable."
            ) from error
        raise
    return {
        "scheduled_sessions": len(sessions),
        "sessions": sessions,
        "quality_score": quality_score,
        "is_current": bool(sessions)
        and all(
            session["schedule_version"] == TIMETABLE_RULES_VERSION
            for session in sessions
        ),
    }


def update_schedule_session(
    session_id: int, update: ScheduleSessionUpdate
) -> dict[str, Any]:
    """Manually update an individual session's room, period, or instructor."""
    try:
        with connect() as connection:
            session = connection.execute(
                """
                SELECT ts.instructor_id, ts.activity_type, ts.is_online
                FROM timetable_sessions ts
                WHERE ts.id = %s
                FOR UPDATE OF ts
                """,
                (session_id,),
            ).fetchone()
            if session is None:
                raise HTTPException(status_code=404, detail="Scheduled session not found.")
            instructor_id, activity_type, is_online = session
            instructor_id = (
                update.instructor_id
                if "instructor_id" in update.model_fields_set
                else instructor_id
            )
            friday_available = False
            if instructor_id is not None:
                instructor = connection.execute(
                    "SELECT friday_available FROM instructors WHERE id = %s",
                    (instructor_id,),
                ).fetchone()
                if instructor is None:
                    raise HTTPException(status_code=404, detail="Instructor not found.")
                friday_available = instructor[0]

            if update.room_id is not None:
                room_exists = connection.execute(
                    "SELECT EXISTS (SELECT 1 FROM rooms WHERE id = %s)",
                    (update.room_id,),
                ).fetchone()[0]
                if not room_exists:
                    raise HTTPException(status_code=404, detail="Room not found.")

            seconded_lecture = is_seconded_lecture(
                activity_type, friday_available
            )
            _, _, end_time = schedule_slot_window(
                connection,
                update.time_slot_id,
                seconded_lecture and not is_online,
            )

            has_conflict = connection.execute(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM timetable_sessions other
                    JOIN time_slots other_slot ON other_slot.id = other.time_slot_id
                    LEFT JOIN instructors other_instructor
                        ON other_instructor.id = other.instructor_id
                    JOIN time_slots target_slot ON target_slot.id = %s
                    WHERE other.id <> %s
                      AND other_slot.day_of_week = target_slot.day_of_week
                      AND target_slot.start_time < CASE
                          WHEN other.activity_type = 'LECTURE'
                               AND NOT other.is_online
                               AND COALESCE(other_instructor.friday_available, FALSE)
                          THEN COALESCE(
                              (
                                  SELECT next_slot.end_time
                                  FROM time_slots next_slot
                                  WHERE next_slot.day_of_week = other_slot.day_of_week
                                    AND next_slot.start_time > other_slot.start_time
                                  ORDER BY next_slot.start_time
                                  LIMIT 1
                              ),
                              other_slot.end_time
                          )
                          ELSE other_slot.end_time
                      END
                      AND other_slot.start_time < %s
                      AND (
                          other.room_id = %s
                          OR other.instructor_id = %s
                          OR EXISTS (
                              SELECT 1
                              FROM session_groups current_group
                              JOIN session_groups other_group
                                  ON other_group.session_id = other.id
                              JOIN student_groups current_students
                                  ON current_students.id = current_group.group_id
                              JOIN student_groups other_students
                                  ON other_students.id = other_group.group_id
                              WHERE current_group.session_id = %s
                                AND current_students.academic_term_id
                                    = other_students.academic_term_id
                                AND current_students.group_number
                                    = other_students.group_number
                          )
                      )
                )
                """,
                (
                    update.time_slot_id,
                    session_id,
                    end_time,
                    update.room_id,
                    instructor_id,
                    session_id,
                ),
            ).fetchone()[0]
            if has_conflict:
                raise HTTPException(
                    status_code=409,
                    detail="That period conflicts with this room, instructor, or student group.",
                )

            group_ids = [
                row[0]
                for row in connection.execute(
                    "SELECT group_id FROM session_groups WHERE session_id = %s",
                    (session_id,),
                ).fetchall()
            ]
            connection.execute(
                "DELETE FROM session_groups WHERE session_id = %s",
                (session_id,),
            )
            connection.execute(
                """
                UPDATE timetable_sessions
                SET room_id = %s, time_slot_id = %s, instructor_id = %s
                WHERE id = %s
                """,
                (update.room_id, update.time_slot_id, instructor_id, session_id),
            )
            connection.cursor().executemany(
                """
                INSERT INTO session_groups (session_id, time_slot_id, group_id)
                VALUES (%s, %s, %s)
                """,
                [
                    (session_id, update.time_slot_id, group_id)
                    for group_id in group_ids
                ],
            )
            updated_session = next(
                item
                for item in load_saved_schedule_sessions(connection)
                if item["session_id"] == session_id
            )
    except Exception as error:
        if psycopg and isinstance(error, psycopg.Error):
            diag_msg = getattr(error, "diag", None)
            msg = getattr(diag_msg, "message_primary", None) if diag_msg else str(error)
            raise HTTPException(
                status_code=503,
                detail=f"Could not update the scheduled session: {msg or 'database error'}",
            ) from error
        raise
    return updated_session


def delete_schedule_session(session_id: int) -> dict[str, int]:
    """Delete a single scheduled session."""
    try:
        with connect() as connection:
            deleted = connection.execute(
                "DELETE FROM timetable_sessions WHERE id = %s RETURNING id",
                (session_id,),
            ).fetchone()
            if deleted is None:
                raise HTTPException(status_code=404, detail="Scheduled session not found.")
    except Exception as error:
        if psycopg and isinstance(error, psycopg.Error):
            raise HTTPException(
                status_code=503, detail="Could not delete the scheduled session."
            ) from error
        raise
    return {"id": session_id}


def swap_schedule_sessions(update: ScheduleSessionSwap) -> dict[str, Any]:
    """Swap room and/or time period between two scheduled sessions with conflict validation."""
    if update.first_session_id == update.second_session_id:
        raise HTTPException(status_code=422, detail="Choose two different sessions.")
    if not update.swap_time and not update.swap_room:
        raise HTTPException(
            status_code=422, detail="Choose whether to swap the time, the room, or both."
        )

    session_ids = [update.first_session_id, update.second_session_id]
    try:
        with connect() as connection:
            rows = connection.execute(
                """
                SELECT ts.id, ts.instructor_id, ts.activity_type,
                       ts.room_id, ts.is_online, ts.time_slot_id,
                       ts.academic_term_id
                FROM timetable_sessions ts
                WHERE ts.id = ANY(%s)
                ORDER BY ts.id
                FOR UPDATE OF ts
                """,
                (session_ids,),
            ).fetchall()
            if len(rows) != 2:
                raise HTTPException(status_code=404, detail="One or both sessions were not found.")

            sessions = {
                row[0]: {
                    "id": row[0],
                    "instructor_id": row[1],
                    "activity_type": row[2],
                    "room_id": row[3],
                    "is_online": row[4],
                    "time_slot_id": row[5],
                    "academic_term_id": row[6],
                }
                for row in rows
            }
            group_rows = connection.execute(
                """
                SELECT sg.session_id, sg.group_id, student_group.academic_term_id,
                       student_group.group_number
                FROM session_groups sg
                JOIN student_groups student_group ON student_group.id = sg.group_id
                WHERE sg.session_id = ANY(%s)
                """,
                (session_ids,),
            ).fetchall()
            group_ids = {session_id: [] for session_id in session_ids}
            group_keys = {session_id: set() for session_id in session_ids}
            for (
                session_id,
                group_id,
                academic_term_id,
                group_number,
            ) in group_rows:
                group_ids[session_id].append(group_id)
                group_keys[session_id].add((academic_term_id, group_number))

            first = sessions[update.first_session_id]
            second = sessions[update.second_session_id]
            proposed = {
                first["id"]: {
                    "room_id": second["room_id"] if update.swap_room else first["room_id"],
                    "time_slot_id": second["time_slot_id"] if update.swap_time else first["time_slot_id"],
                },
                second["id"]: {
                    "room_id": first["room_id"] if update.swap_room else second["room_id"],
                    "time_slot_id": first["time_slot_id"] if update.swap_time else second["time_slot_id"],
                },
            }
            slots = {
                row[0]: row[1]
                for row in connection.execute(
                    """
                    SELECT id, day_of_week
                    FROM time_slots
                    WHERE id = ANY(%s)
                    """,
                    ([item["time_slot_id"] for item in proposed.values()],),
                ).fetchall()
            }
            if any(
                assignment["time_slot_id"] not in slots
                for assignment in proposed.values()
            ):
                raise HTTPException(status_code=404, detail="A session time period was not found.")

            assignment_windows: dict[int, tuple[int, time, time]] = {}
            for session_id in session_ids:
                session = sessions[session_id]
                assignment = proposed[session_id]
                instructor = (
                    connection.execute(
                        "SELECT friday_available FROM instructors WHERE id = %s",
                        (session["instructor_id"],),
                    ).fetchone()
                    if session["instructor_id"] is not None
                    else None
                )
                seconded_lecture = is_seconded_lecture(
                    session["activity_type"],
                    instructor is not None and instructor[0],
                )
                day, start_time, end_time = schedule_slot_window(
                    connection,
                    assignment["time_slot_id"],
                    seconded_lecture and not session["is_online"],
                )
                assignment_windows[session_id] = (day, start_time, end_time)
                if assignment["room_id"] is not None:
                    room_exists = connection.execute(
                        "SELECT EXISTS (SELECT 1 FROM rooms WHERE id = %s)",
                        (assignment["room_id"],),
                    ).fetchone()[0]
                    if not room_exists:
                        raise HTTPException(status_code=404, detail="A session room was not found.")

                has_conflict = connection.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1
                        FROM timetable_sessions other
                        JOIN time_slots other_slot ON other_slot.id = other.time_slot_id
                        LEFT JOIN instructors other_instructor
                            ON other_instructor.id = other.instructor_id
                        JOIN time_slots target_slot ON target_slot.id = %s
                        WHERE NOT (other.id = ANY(%s))
                          AND other_slot.day_of_week = target_slot.day_of_week
                          AND target_slot.start_time < CASE
                              WHEN other.activity_type = 'LECTURE'
                                   AND NOT other.is_online
                                   AND COALESCE(other_instructor.friday_available, FALSE)
                              THEN COALESCE(
                                  (
                                      SELECT next_slot.end_time
                                      FROM time_slots next_slot
                                      WHERE next_slot.day_of_week = other_slot.day_of_week
                                        AND next_slot.start_time > other_slot.start_time
                                      ORDER BY next_slot.start_time
                                      LIMIT 1
                                  ),
                                  other_slot.end_time
                              )
                              ELSE other_slot.end_time
                          END
                          AND other_slot.start_time < %s
                          AND (
                              other.room_id = %s
                              OR other.instructor_id = %s
                              OR EXISTS (
                                  SELECT 1
                                  FROM session_groups current_group
                                  JOIN session_groups other_group
                                      ON other_group.session_id = other.id
                                  JOIN student_groups current_students
                                      ON current_students.id = current_group.group_id
                                  JOIN student_groups other_students
                                      ON other_students.id = other_group.group_id
                                  WHERE current_group.session_id = %s
                                        AND current_students.academic_term_id
                                            = other_students.academic_term_id
                                        AND current_students.group_number
                                            = other_students.group_number
                                  )
                          )
                    )
                    """,
                    (
                        assignment["time_slot_id"],
                        session_ids,
                        end_time,
                        assignment["room_id"],
                        session["instructor_id"],
                        session_id,
                    ),
                ).fetchone()[0]
                if has_conflict:
                    raise HTTPException(
                        status_code=409,
                        detail="The swap conflicts with another room, instructor, or student group.",
                    )

            first_slot = assignment_windows[first["id"]]
            second_slot = assignment_windows[second["id"]]
            overlap = (
                first_slot[0] == second_slot[0]
                and first_slot[1] < second_slot[2]
                and second_slot[1] < first_slot[2]
            )
            shared_group = bool(
                group_keys[first["id"]] & group_keys[second["id"]]
            )
            same_resource = (
                (
                    proposed[first["id"]]["room_id"] is not None
                    and proposed[first["id"]]["room_id"]
                    == proposed[second["id"]]["room_id"]
                )
                or (
                    first["instructor_id"] is not None
                    and first["instructor_id"] == second["instructor_id"]
                )
                or shared_group
            )
            if overlap and same_resource:
                raise HTTPException(
                    status_code=409,
                    detail="The swapped sessions would conflict with each other.",
                )

            connection.execute(
                "DELETE FROM session_groups WHERE session_id = ANY(%s)",
                (session_ids,),
            )
            cursor = connection.cursor()
            if update.swap_time:
                temporary_slots: dict[int, int] = {}
                for session_id in session_ids:
                    session = sessions[session_id]
                    excluded_temporary_slots = {
                        temporary_slot
                        for other_id, temporary_slot in temporary_slots.items()
                        if (
                            sessions[other_id]["academic_term_id"]
                            == session["academic_term_id"]
                            and sessions[other_id]["instructor_id"]
                            == session["instructor_id"]
                        )
                    }
                    temporary_slot = connection.execute(
                        """
                        SELECT slot.id
                        FROM time_slots slot
                        WHERE NOT (slot.id = ANY(%s))
                          AND NOT EXISTS (
                              SELECT 1
                              FROM timetable_sessions occupied
                              WHERE occupied.id <> ALL(%s)
                                AND occupied.academic_term_id = %s
                                AND occupied.instructor_id = %s
                                AND occupied.time_slot_id = slot.id
                          )
                        ORDER BY slot.id
                        LIMIT 1
                        """,
                        (
                            list(excluded_temporary_slots),
                            session_ids,
                            session["academic_term_id"],
                            session["instructor_id"],
                        ),
                    ).fetchone()
                    if temporary_slot is None:
                        raise HTTPException(
                            status_code=409,
                            detail=(
                                "There is no free temporary period to safely swap these "
                                "sessions. Move one session to a free period first."
                            ),
                        )
                    temporary_slots[session_id] = temporary_slot[0]

                for session_id in session_ids:
                    cursor.execute(
                        "UPDATE timetable_sessions SET time_slot_id = %s WHERE id = %s",
                        (temporary_slots[session_id], session_id),
                    )

            for session_id in session_ids:
                assignment = proposed[session_id]
                cursor.execute(
                    """
                    UPDATE timetable_sessions
                    SET room_id = %s, time_slot_id = %s
                    WHERE id = %s
                    """,
                    (
                        assignment["room_id"],
                        assignment["time_slot_id"] if update.swap_time else sessions[session_id]["time_slot_id"],
                        session_id,
                    ),
                )
                cursor.executemany(
                    """
                    INSERT INTO session_groups (session_id, time_slot_id, group_id)
                    VALUES (%s, %s, %s)
                    """,
                    [
                        (session_id, assignment["time_slot_id"], group_id)
                        for group_id in group_ids[session_id]
                    ],
                )

            updated_sessions = [
                item
                for item in load_saved_schedule_sessions(connection)
                if item["session_id"] in session_ids
            ]
    except Exception as error:
        if psycopg and isinstance(error, psycopg.Error):
            diag_msg = getattr(error, "diag", None)
            msg = getattr(diag_msg, "message_primary", None) if diag_msg else str(error)
            raise HTTPException(
                status_code=503,
                detail=f"Could not swap the scheduled sessions: {msg or 'database error'}",
            ) from error
        raise
    return {"sessions": updated_sessions}
