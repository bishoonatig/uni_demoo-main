from __future__ import annotations

from datetime import time
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from core.config import TIMETABLE_RULES_VERSION
from core.database import connect
from schemas.schedule import ScheduleSessionSwap, ScheduleSessionUpdate
from services.quality_score import calculate_timetable_quality
from services.slot_service import schedule_slot_window
from services.timetable_diagnostics import analyze_timetable_bottlenecks

if TYPE_CHECKING:
    import psycopg

try:
    import psycopg
except ImportError:
    psycopg = None  # type: ignore[assignment]


def _validate_manual_assignment(
    connection: psycopg.Connection,
    *,
    activity_type: str,
    is_online: bool,
    group_ids: list[int],
    room_id: int | None,
    time_slot_id: int,
    friday_available: bool,
) -> tuple[int, time, time]:
    """Apply the same hard eligibility and room-fit rules as the CP-SAT solver.

    Manual edits and swaps must not be able to create assignments that a fresh
    timetable generation would reject.
    """
    normalized_activity = str(activity_type).casefold()
    seconded_offline_lecture = (
        normalized_activity == "lecture" and friday_available and not is_online
    )

    day, start_time, end_time = schedule_slot_window(
        connection, time_slot_id, seconded_offline_lecture
    )

    # Keep the manual editor's day eligibility identical to the solver.
    if seconded_offline_lecture:
        if day not in (5, 6):
            raise HTTPException(
                status_code=422,
                detail="Offline seconded lectures must be scheduled on Friday or Saturday.",
            )
        has_following_period = connection.execute(
            """
            SELECT EXISTS (
                SELECT 1 FROM time_slots
                WHERE day_of_week = %s AND start_time > %s
            )
            """,
            (day, start_time),
        ).fetchone()[0]
        if not has_following_period:
            raise HTTPException(
                status_code=422,
                detail="An offline seconded lecture needs two consecutive periods.",
            )
    elif day == 5 and not friday_available:
        raise HTTPException(
            status_code=422,
            detail="Friday is available only to instructors marked as Friday-available.",
        )

    if is_online:
        if room_id is not None:
            raise HTTPException(
                status_code=422,
                detail="Online sessions cannot be assigned a physical room.",
            )
        return day, start_time, end_time

    if room_id is None:
        raise HTTPException(
            status_code=422,
            detail="In-person sessions must be assigned a room.",
        )

    room = connection.execute(
        "SELECT capacity, room_type FROM rooms WHERE id = %s",
        (room_id,),
    ).fetchone()
    if room is None:
        raise HTTPException(status_code=404, detail="Room not found.")

    student_count = connection.execute(
        """
        SELECT COALESCE(SUM(student_count), 0)
        FROM student_groups
        WHERE id = ANY(%s)
        """,
        (group_ids,),
    ).fetchone()[0]
    if not group_ids or student_count <= 0:
        raise HTTPException(
            status_code=409,
            detail="This session has no valid student groups; regenerate the timetable after fixing its groups.",
        )

    if room[0] < student_count:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Room capacity is insufficient: this session needs {student_count} seats, "
                f"but the selected room has {room[0]}."
            ),
        )

    room_type = str(room[1]).casefold() if room[1] is not None else None
    # AAST permits SECTION activities to use any physical room type.
    room_type_is_compatible = (
        room_type is None
        or normalized_activity == "section"
        or room_type == normalized_activity
    )
    if not room_type_is_compatible:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Room type mismatch: a {activity_type} session cannot use a "
                f"{room[1]} room."
            ),
        )

    return day, start_time, end_time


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
               (session_lock.time_slot_id IS NOT NULL) AS is_locked,
               COALESCE(
                   array_agg(sg.group_id ORDER BY sg.group_id)
                       FILTER (WHERE sg.group_id IS NOT NULL),
                   ARRAY[]::BIGINT[]
               ) AS group_ids
        FROM timetable_sessions ts
        LEFT JOIN session_groups sg ON sg.session_id = ts.id
        LEFT JOIN instructors i ON i.id = ts.instructor_id
        LEFT JOIN timetable_session_locks session_lock
          ON session_lock.offering_id = ts.offering_id
         AND session_lock.academic_term_id = ts.academic_term_id
         AND session_lock.activity_type = ts.activity_type
         AND session_lock.session_number = ts.session_number
        GROUP BY ts.id, i.name, i.friday_available, session_lock.time_slot_id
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
            "is_locked": row[12],
            "group_ids": row[13],
        }
        for row in rows
    ]


def get_saved_schedule() -> dict[str, Any]:
    """Retrieve full saved timetable."""
    try:
        with connect() as connection:
            sessions = load_saved_schedule_sessions(connection)
            quality = calculate_timetable_quality(connection, sessions)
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
        "quality": quality,
        "is_current": bool(sessions)
        and all(
            session["schedule_version"] == TIMETABLE_RULES_VERSION
            for session in sessions
        ),
    }


def get_schedule_quality_diagnostics() -> dict[str, Any]:
    """Run the detailed schedule analysis separately from the fast score calculation."""
    try:
        with connect() as connection:
            return analyze_timetable_bottlenecks(connection)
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
                status_code=503,
                detail="Could not load detailed timetable quality diagnostics.",
            ) from error
        raise


def update_schedule_session(
    session_id: int, update: ScheduleSessionUpdate
) -> dict[str, Any]:
    """Manually update an individual session's room, period, or instructor."""
    try:
        with connect() as connection:
            session = connection.execute(
                """
                SELECT ts.instructor_id, ts.activity_type, ts.is_online,
                       ts.time_slot_id, ts.room_id, session_lock.time_slot_id,
                       session_lock.room_id,
                       (session_lock.time_slot_id IS NOT NULL) AS is_locked
                FROM timetable_sessions ts
                LEFT JOIN timetable_session_locks session_lock
                  ON session_lock.offering_id = ts.offering_id
                 AND session_lock.academic_term_id = ts.academic_term_id
                 AND session_lock.activity_type = ts.activity_type
                 AND session_lock.session_number = ts.session_number
                WHERE ts.id = %s
                FOR UPDATE OF ts
                """,
                (session_id,),
            ).fetchone()
            if session is None:
                raise HTTPException(status_code=404, detail="Scheduled session not found.")
            (
                instructor_id,
                activity_type,
                is_online,
                current_time_slot_id,
                current_room_id,
                locked_time_slot_id,
                locked_room_id,
                is_locked,
            ) = session
            target_time_slot_id = (
                update.time_slot_id
                if "time_slot_id" in update.model_fields_set
                else current_time_slot_id
            )
            target_room_id = (
                update.room_id
                if "room_id" in update.model_fields_set
                else current_room_id
            )
            if is_locked and (
                target_time_slot_id != locked_time_slot_id
                or target_room_id != locked_room_id
            ):
                raise HTTPException(
                    status_code=409,
                    detail="This session's room and day/time are locked. Unlock it before changing either.",
                )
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

            group_ids = [
                row[0]
                for row in connection.execute(
                    "SELECT group_id FROM session_groups WHERE session_id = %s",
                    (session_id,),
                ).fetchall()
            ]
            _, _, end_time = _validate_manual_assignment(
                connection,
                activity_type=activity_type,
                is_online=is_online,
                group_ids=group_ids,
                room_id=target_room_id,
                time_slot_id=target_time_slot_id,
                friday_available=bool(friday_available),
            )

            conflicts = connection.execute(
                """
                WITH overlapping_sessions AS (
                    SELECT other.id, other.room_id, other.instructor_id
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
                )
                SELECT
                    EXISTS (
                        SELECT 1 FROM overlapping_sessions
                        WHERE room_id = %s
                    ) AS room_conflict,
                    EXISTS (
                        SELECT 1 FROM overlapping_sessions
                        WHERE instructor_id = %s
                    ) AS instructor_conflict,
                    EXISTS (
                        SELECT 1
                        FROM overlapping_sessions other
                        JOIN session_groups other_group
                            ON other_group.session_id = other.id
                        JOIN student_groups other_students
                            ON other_students.id = other_group.group_id
                        JOIN session_groups current_group
                            ON current_group.session_id = %s
                        JOIN student_groups current_students
                            ON current_students.id = current_group.group_id
                        WHERE current_students.academic_term_id
                            = other_students.academic_term_id
                          AND current_students.group_number
                            = other_students.group_number
                    ) AS group_conflict
                """,
                (
                    target_time_slot_id,
                    session_id,
                    end_time,
                    target_room_id,
                    instructor_id,
                    session_id,
                ),
            ).fetchone()
            room_conflict, instructor_conflict, group_conflict = conflicts
            conflict_messages = []
            if room_conflict:
                conflict_messages.append("No room is available for this period.")
            if instructor_conflict:
                conflict_messages.append("The instructor is already teaching during this period.")
            if group_conflict:
                conflict_messages.append("The student group already has a session during this period.")
            if conflict_messages:
                raise HTTPException(
                    status_code=409,
                    detail=" ".join(conflict_messages),
                )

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
                (target_room_id, target_time_slot_id, instructor_id, session_id),
            )
            connection.cursor().executemany(
                """
                INSERT INTO session_groups (session_id, time_slot_id, group_id)
                VALUES (%s, %s, %s)
                """,
                [
                    (session_id, target_time_slot_id, group_id)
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
            locked = connection.execute(
                """
                SELECT EXISTS (
                    SELECT 1 FROM timetable_sessions ts
                    JOIN timetable_session_locks lock_row
                      ON lock_row.offering_id = ts.offering_id
                     AND lock_row.academic_term_id = ts.academic_term_id
                     AND lock_row.activity_type = ts.activity_type
                     AND lock_row.session_number = ts.session_number
                    WHERE ts.id = %s
                )
                """,
                (session_id,),
            ).fetchone()[0]
            if locked:
                raise HTTPException(status_code=409, detail="Unlock this session before removing it.")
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
                       ts.academic_term_id,
                       EXISTS (
                           SELECT 1 FROM timetable_session_locks lock_row
                           WHERE lock_row.offering_id = ts.offering_id
                             AND lock_row.academic_term_id = ts.academic_term_id
                             AND lock_row.activity_type = ts.activity_type
                             AND lock_row.session_number = ts.session_number
                       ) AS is_locked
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
                    "is_locked": row[7],
                    "group_ids": [],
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
                sessions[session_id]["group_ids"].append(group_id)
                group_keys[session_id].add((academic_term_id, group_number))

            first = sessions[update.first_session_id]
            second = sessions[update.second_session_id]
            if (update.swap_time or update.swap_room) and (
                first["is_locked"] or second["is_locked"]
            ):
                raise HTTPException(
                    status_code=409,
                    detail="A locked session's room and day/time cannot be changed through a swap. Unlock it first.",
                )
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
                day, start_time, end_time = _validate_manual_assignment(
                    connection,
                    activity_type=session["activity_type"],
                    is_online=session["is_online"],
                    group_ids=session["group_ids"],
                    room_id=assignment["room_id"],
                    time_slot_id=assignment["time_slot_id"],
                    friday_available=bool(instructor is not None and instructor[0]),
                )
                assignment_windows[session_id] = (day, start_time, end_time)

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

            # Remove the group links before changing the session time slots because
            # the database trigger validates each session_groups.time_slot_id against
            # the parent timetable_sessions.time_slot_id.
            connection.execute(
                "DELETE FROM session_groups WHERE session_id = ANY(%s)",
                (session_ids,),
            )

            # Clear the physical room temporarily so the unique
            # (term, room, time slot) constraint does not see a transient
            # duplicate while the two sessions exchange rooms/time slots.
            # The whole swap runs in one transaction, so no other request can
            # observe the temporary NULL room ids.
            connection.execute(
                """
                UPDATE timetable_sessions
                SET room_id = NULL
                WHERE id = ANY(%s)
                """,
                (session_ids,),
            )
            connection.execute(
                """
                UPDATE timetable_sessions
                SET room_id = CASE id
                        WHEN %s THEN %s
                        WHEN %s THEN %s
                        ELSE room_id
                    END,
                    time_slot_id = CASE id
                        WHEN %s THEN %s
                        WHEN %s THEN %s
                        ELSE time_slot_id
                    END
                WHERE id = ANY(%s)
                """,
                (
                    first["id"], proposed[first["id"]]["room_id"],
                    second["id"], proposed[second["id"]]["room_id"],
                    first["id"], proposed[first["id"]]["time_slot_id"],
                    second["id"], proposed[second["id"]]["time_slot_id"],
                    session_ids,
                ),
            )

            # Restore each session's group links using its new time slot.
            for session_id in session_ids:
                connection.cursor().executemany(
                    """
                    INSERT INTO session_groups (session_id, time_slot_id, group_id)
                    VALUES (%s, %s, %s)
                    """,
                    [
                        (session_id, proposed[session_id]["time_slot_id"], group_id)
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


def set_schedule_session_lock(session_id: int, locked: bool) -> dict[str, Any]:
    """Lock or unlock a session's current day/time as a persistent generation constraint."""
    try:
        with connect() as connection:
            session = connection.execute(
                """
                SELECT offering_id, academic_term_id, activity_type,
                       session_number, time_slot_id, room_id
                FROM timetable_sessions
                WHERE id = %s
                FOR UPDATE
                """,
                (session_id,),
            ).fetchone()
            if session is None:
                raise HTTPException(status_code=404, detail="Scheduled session not found.")
            offering_id, term_id, activity_type, session_number, time_slot_id, room_id = session
            if locked:
                connection.execute(
                    """
                    INSERT INTO timetable_session_locks
                        (offering_id, academic_term_id, activity_type, session_number,
                         time_slot_id, room_id)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (offering_id, academic_term_id, activity_type, session_number)
                    DO UPDATE SET
                        time_slot_id = EXCLUDED.time_slot_id,
                        room_id = EXCLUDED.room_id
                    """,
                    (offering_id, term_id, activity_type, session_number, time_slot_id, room_id),
                )
            else:
                connection.execute(
                    """
                    DELETE FROM timetable_session_locks
                    WHERE offering_id = %s AND academic_term_id = %s
                      AND activity_type = %s AND session_number = %s
                    """,
                    (offering_id, term_id, activity_type, session_number),
                )
            return next(
                item for item in load_saved_schedule_sessions(connection)
                if item["session_id"] == session_id
            )
    except HTTPException:
        raise
    except Exception as error:
        if psycopg and isinstance(error, psycopg.Error):
            diag_msg = getattr(error, "diag", None)
            msg = getattr(diag_msg, "message_primary", None) if diag_msg else str(error)
            raise HTTPException(
                status_code=503, detail=f"Could not update the session lock: {msg or 'database error'}"
            ) from error
        raise


def lock_schedule_session(session_id: int) -> dict[str, Any]:
    return set_schedule_session_lock(session_id, True)


def unlock_schedule_session(session_id: int) -> dict[str, Any]:
    return set_schedule_session_lock(session_id, False)
