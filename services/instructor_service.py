from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from core.database import connect
from schemas.instructors import FridayAvailabilityUpdate, InstructorPermissionsUpdate

if TYPE_CHECKING:
    import psycopg

try:
    import psycopg
    from psycopg import sql
except ImportError:
    psycopg = None  # type: ignore[assignment]
    sql = None  # type: ignore[assignment]


def invalidate_instructor_schedule(
    connection: psycopg.Connection, instructor_id: int
) -> None:
    """Mark an instructor's saved timetable sessions as outdated."""
    connection.execute(
        """
        UPDATE timetable_sessions
        SET schedule_version = 0
        WHERE instructor_id = %s
        """,
        (instructor_id,),
    )


def update_instructor_permissions(
    instructor_id: int, update: InstructorPermissionsUpdate
) -> dict[str, Any]:
    """Update instructor part-time and Friday availability attributes."""
    updates = update.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(status_code=422, detail="Choose an instructor setting to update.")
    if set(updates) - {"part_time", "friday_available"}:
        raise HTTPException(status_code=422, detail="This instructor setting is not valid.")
    try:
        with connect() as connection:
            assignments = sql.SQL(", ").join(
                sql.SQL("{} = %s").format(sql.Identifier(field)) for field in updates
            )
            query = sql.SQL(
                "UPDATE instructors SET {} WHERE id = %s RETURNING id, name, part_time, friday_available"
            ).format(assignments)
            row = connection.execute(
                query, (*updates.values(), instructor_id)
            ).fetchone()
            if row is not None and "friday_available" in updates:
                invalidate_instructor_schedule(connection, instructor_id)
    except Exception as error:
        if psycopg and isinstance(error, psycopg.Error):
            raise HTTPException(
                status_code=503, detail="Could not update the instructor settings."
            ) from error
        raise
    if row is None:
        raise HTTPException(status_code=404, detail="Instructor not found.")
    result = {
        "id": row[0],
        "name": row[1],
        "part_time": row[2],
        "friday_available": row[3],
        "schedule_outdated": "friday_available" in updates,
    }
    return result


def update_friday_availability(
    instructor_id: int, update: FridayAvailabilityUpdate
) -> dict[str, Any]:
    """Update instructor Friday availability."""
    try:
        with connect() as connection:
            row = connection.execute(
                """
                UPDATE instructors
                SET friday_available = %s
                WHERE id = %s
                RETURNING id, name, friday_available
                """,
                (update.friday_available, instructor_id),
            ).fetchone()
            if row is not None:
                invalidate_instructor_schedule(connection, instructor_id)
    except Exception as error:
        if psycopg and isinstance(error, psycopg.Error):
            raise HTTPException(
                status_code=503, detail="Could not update instructor availability."
            ) from error
        raise
    if row is None:
        raise HTTPException(status_code=404, detail="Instructor not found.")
    return {
        "id": row[0],
        "name": row[1],
        "friday_available": row[2],
        "schedule_outdated": True,
    }
