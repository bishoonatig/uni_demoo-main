from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException

from core.config import (
    BREAK_DURATION_MINUTES,
    FRIDAY,
    PERIOD_DURATION_MINUTES,
    PERIODS_PER_DAY,
    TEACHING_DAYS,
)
from core.database import connect

if TYPE_CHECKING:
    import psycopg
    from timetable_scheduler import Session, TimeSlot

try:
    import psycopg
except ImportError:
    psycopg = None  # type: ignore[assignment]


def schedule_slot_window(
    connection: psycopg.Connection,
    time_slot_id: int,
    requires_double_period: bool,
) -> tuple[int, time, time]:
    """Retrieve slot (day, start_time, end_time). Expands to double period if required."""
    slot = connection.execute(
        """
        SELECT day_of_week, start_time, end_time
        FROM time_slots
        WHERE id = %s
        """,
        (time_slot_id,),
    ).fetchone()
    if slot is None:
        raise HTTPException(status_code=404, detail="Time period not found.")
    day, start_time, end_time = slot
    if not requires_double_period:
        return day, start_time, end_time

    next_period = connection.execute(
        """
        SELECT end_time
        FROM time_slots
        WHERE day_of_week = %s AND start_time > %s
        ORDER BY start_time
        LIMIT 1
        """,
        (day, start_time),
    ).fetchone()
    if next_period is None:
        return day, start_time, end_time
    return day, start_time, next_period[0]


def build_daily_periods(
    start_time_value: str | time, end_time_value: str | time
) -> list[tuple[time, time]]:
    """Build daily periods from start and end time windows."""
    start_time = (
        time.fromisoformat(start_time_value)
        if isinstance(start_time_value, str)
        else start_time_value
    )
    end_time = (
        time.fromisoformat(end_time_value)
        if isinstance(end_time_value, str)
        else end_time_value
    )
    day = date.today()
    cursor = datetime.combine(day, start_time)
    day_end = datetime.combine(day, end_time)
    required_minutes = (
        PERIODS_PER_DAY * PERIOD_DURATION_MINUTES
        + (PERIODS_PER_DAY - 1) * BREAK_DURATION_MINUTES
    )
    if (day_end - cursor) != timedelta(minutes=required_minutes):
        raise HTTPException(
            status_code=422,
            detail="The daily time window must fit 6 periods of 100 minutes with 20-minute breaks (08:30–20:10).",
        )

    periods = []
    for period_number in range(PERIODS_PER_DAY):
        period_end = cursor + timedelta(minutes=PERIOD_DURATION_MINUTES)
        periods.append((cursor.time(), period_end.time()))
        cursor = period_end + timedelta(minutes=BREAK_DURATION_MINUTES)
    return periods


def replace_weekly_time_slots(values: dict[str, Any]) -> list[dict[str, Any]]:
    """Replace all weekly time slots based on daily start and end times."""
    required_fields = {"start_time", "end_time"}
    if set(values) != required_fields:
        raise HTTPException(
            status_code=422,
            detail="Enter the start and end times of the day.",
        )
    periods = build_daily_periods(values["start_time"], values["end_time"])
    expected = sorted(
        (day, start, end)
        for day in TEACHING_DAYS
        for start, end in periods
    )

    try:
        with connect() as connection:
            existing = connection.execute(
                "SELECT id, day_of_week, start_time, end_time FROM time_slots FOR UPDATE"
            ).fetchall()
            existing_periods = sorted(
                (day, start, end) for _, day, start, end in existing
            )
            if existing_periods == expected:
                return [
                    {
                        "id": slot_id,
                        "day_of_week": day,
                        "start_time": start.isoformat(),
                        "end_time": end.isoformat(),
                    }
                    for slot_id, day, start, end in existing
                ]

            existing_ids = [slot_id for slot_id, _, _, _ in existing]
            if existing_ids:
                is_used = connection.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM timetable_sessions WHERE time_slot_id = ANY(%s)
                        UNION ALL
                        SELECT 1 FROM session_groups WHERE time_slot_id = ANY(%s)
                        UNION ALL
                        SELECT 1 FROM timetable_session_locks WHERE time_slot_id = ANY(%s)
                    )
                    """,
                    (existing_ids, existing_ids, existing_ids),
                ).fetchone()[0]
                if is_used:
                    raise HTTPException(
                        status_code=409,
                        detail="These periods are already used by a saved timetable.",
                    )
                connection.execute("DELETE FROM time_slots")

            slot_rows = connection.execute(
                """
                INSERT INTO time_slots (day_of_week, start_time, end_time)
                SELECT slot_data.day_of_week, slot_data.start_time, slot_data.end_time
                FROM unnest(%s::smallint[], %s::time[], %s::time[])
                    AS slot_data(day_of_week, start_time, end_time)
                RETURNING id, day_of_week, start_time, end_time
                """,
                (
                    [day for day in TEACHING_DAYS for _ in periods],
                    [start for _ in TEACHING_DAYS for start, _ in periods],
                    [end for _ in TEACHING_DAYS for _, end in periods],
                ),
            ).fetchall()
            created = [
                {
                    "id": slot_id,
                    "day_of_week": day,
                    "start_time": start.isoformat(),
                    "end_time": end.isoformat(),
                }
                for slot_id, day, start, end in sorted(
                    slot_rows, key=lambda slot: (slot[1], slot[2])
                )
            ]
            return created
    except Exception as error:
        if psycopg and isinstance(error, psycopg.Error):
            raise HTTPException(
                status_code=400,
                detail="Could not save the weekly periods. Check the daily start and end times.",
            ) from error
        raise


def ensure_schedule_load_fits_slots(
    sessions: list[Session], time_slots: list[TimeSlot]
) -> None:
    """Validate that required sessions do not exceed available eligible slots."""
    resource_sessions: dict[tuple[str, int], list[Session]] = {}
    for session in sessions:
        for group_id in session.group_ids:
            resource_sessions.setdefault(("student group", group_id), []).append(session)
        if session.instructor_id is not None:
            resource_sessions.setdefault(("instructor", session.instructor_id), []).append(session)

    weekday_slot_count = sum(slot.day_of_week != FRIDAY for slot in time_slots)
    friday_slot_count = sum(slot.day_of_week == FRIDAY for slot in time_slots)
    for (resource_type, _), sessions_for_resource in resource_sessions.items():
        friday_eligible_count = sum(
            session.friday_available for session in sessions_for_resource
        )
        eligible_slot_count = weekday_slot_count + min(
            friday_slot_count, friday_eligible_count
        )
        if len(sessions_for_resource) > eligible_slot_count:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"A {resource_type} requires {len(sessions_for_resource)} sessions per week, "
                    f"but has only {eligible_slot_count} eligible periods. Add teaching days "
                    "or reduce the weekly session counts."
                ),
            )
