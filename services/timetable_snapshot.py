"""Shared loader that normalizes a saved timetable for quality and diagnosis.

The quality score and the detailed diagnostics must agree on every rule:
how student cohorts are identified, how seconded lectures occupy periods,
and how instructor/room windows are computed. This module loads the saved
schedule once per request and returns one normalized snapshot for both.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import time
from typing import Any, Iterable

FRIDAY = 5
SATURDAY = 6
MAX_DAILY_SESSIONS = 4
MIN_DAILY_COURSES = 3
MAX_ATTENDANCE_DAYS = 5

DAY_NAMES = {
    1: "Monday",
    2: "Tuesday",
    3: "Wednesday",
    4: "Thursday",
    5: "Friday",
    6: "Saturday",
    7: "Sunday",
}


def minutes(value: time | str | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = time.fromisoformat(value)
    return value.hour * 60 + value.minute


def format_minutes(value: int) -> str:
    minute_of_day = value % 1440
    return f"{minute_of_day // 60:02d}:{minute_of_day % 60:02d}"


def format_period(start: int, end: int) -> str:
    return f"{format_minutes(start)}-{format_minutes(end)}"


def day_name(day: int | None) -> str:
    if day is None:
        return "Unknown day"
    return DAY_NAMES.get(int(day), f"Day {day}")


def session_label(session: dict[str, Any]) -> str:
    code = session.get("course_code") or "Course"
    activity = str(session.get("activity_type") or "session").title()
    number = session.get("session_number")
    label = f"{code} {activity}"
    if number is not None:
        label += f" #{number}"
    return label


def session_period(session: dict[str, Any]) -> str:
    start = session.get("start")
    end = session.get("end")
    if start is None or end is None:
        return "Unknown period"
    return format_period(int(start), int(end))


def _load_rooms(connection: Any) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT id, name, capacity, room_type
        FROM rooms
        ORDER BY capacity, id
        """
    ).fetchall()
    return [
        {
            "id": int(row[0]),
            "name": str(row[1]),
            "capacity": int(row[2]) if row[2] is not None else 0,
            "room_type": str(row[3]) if row[3] is not None else None,
        }
        for row in rows
    ]


def _load_slots(
    connection: Any,
) -> tuple[
    list[dict[str, Any]],
    dict[int, list[dict[str, Any]]],
    dict[int, dict[int, int]],
    dict[int, dict[str, Any]],
    dict[int, dict[str, Any]],
    dict[int, int],
    int,
    int,
]:
    rows = connection.execute(
        """
        SELECT id, day_of_week, start_time, end_time
        FROM time_slots
        ORDER BY day_of_week, start_time, end_time
        """
    ).fetchall()
    slots: list[dict[str, Any]] = []
    invalid_slot_rows = 0
    for row in rows:
        start = minutes(row[2])
        end = minutes(row[3])
        if start is None or end is None or end <= start:
            invalid_slot_rows += 1
            continue
        slots.append(
            {
                "id": int(row[0]),
                "day_of_week": int(row[1]),
                "start_time": row[2],
                "end_time": row[3],
                "start": start,
                "end": end,
                "duration": end - start,
            }
        )
    slots_by_day: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for slot in slots:
        slots_by_day[slot["day_of_week"]].append(slot)
    for day_slots in slots_by_day.values():
        day_slots.sort(key=lambda item: (item["start"], item["end"], item["id"]))

    next_slot_by_id: dict[int, dict[str, Any]] = {}
    slot_index_by_day: dict[int, dict[int, int]] = {}
    for day, day_slots in slots_by_day.items():
        slot_index_by_day[day] = {
            slot["id"]: index for index, slot in enumerate(day_slots)
        }
        for first, second in zip(day_slots, day_slots[1:]):
            next_slot_by_id[first["id"]] = second
    slot_by_id = {slot["id"]: slot for slot in slots}
    slot_minutes_by_id = {slot["id"]: slot["duration"] for slot in slots}
    return (
        slots,
        dict(slots_by_day),
        slot_index_by_day,
        slot_by_id,
        next_slot_by_id,
        slot_minutes_by_id,
        len(slots_by_day),
        invalid_slot_rows,
    )


def load_timetable_snapshot(
    connection: Any,
    session_ids: Iterable[int] | None = None,
) -> dict[str, Any]:
    """Load and normalize the saved timetable.

    ``session_ids=None`` loads every saved session (used by diagnostics).
    When a list is supplied, only those sessions are loaded (used by the
    quality score so it stays scoped to the sessions passed by the caller).
    """
    ids = sorted({int(value) for value in session_ids}) if session_ids is not None else None
    base_query = """
        SELECT ts.id, ts.academic_term_id,
               ts.room_id, room.name, room.capacity, room.room_type,
               ts.is_online,
               ts.instructor_id, instructor.name,
               COALESCE(instructor.friday_available, FALSE),
               ts.activity_type, offering.course_id,
               course.code, course.name,
               ts.session_number,
               slot.id, slot.day_of_week, slot.start_time, slot.end_time,
               student_group.id, student_group.student_count,
               student_group.academic_term_id, academic_term.name,
               student_group.course_id, student_group.group_number
        FROM timetable_sessions ts
        JOIN course_offerings offering ON offering.id = ts.offering_id
        JOIN courses course ON course.id = offering.course_id
        LEFT JOIN rooms room ON room.id = ts.room_id
        LEFT JOIN instructors instructor ON instructor.id = ts.instructor_id
        LEFT JOIN time_slots slot ON slot.id = ts.time_slot_id
        LEFT JOIN session_groups session_group
            ON session_group.session_id = ts.id
           AND session_group.time_slot_id = ts.time_slot_id
        LEFT JOIN student_groups student_group
            ON student_group.id = session_group.group_id
        LEFT JOIN academic_terms academic_term
            ON academic_term.id = student_group.academic_term_id
    """
    if ids is not None:
        rows = connection.execute(
            base_query + " WHERE ts.id = ANY(%s) ORDER BY ts.id, student_group.id",
            (ids,),
        ).fetchall()
    else:
        rows = connection.execute(
            base_query + " ORDER BY ts.id, student_group.id"
        ).fetchall()

    (
        slots,
        slots_by_day,
        slot_index_by_day,
        slot_by_id,
        next_slot_by_id,
        slot_minutes_by_id,
        defined_days,
        invalid_slot_rows,
    ) = _load_slots(connection)
    rooms = _load_rooms(connection)

    sessions: dict[int, dict[str, Any]] = {}
    cohort_labels: dict[tuple[int, int], str] = {}
    cohort_sizes: dict[tuple[int, int], int] = {}
    missing_group_sessions: set[int] = set()
    invalid_group_sessions: set[int] = set()

    for row in rows:
        (
            session_id,
            term_id,
            room_id,
            room_name,
            room_capacity,
            room_type,
            is_online,
            instructor_id,
            instructor_name,
            friday_available,
            activity_type,
            course_id,
            course_code,
            course_name,
            session_number,
            slot_id,
            day,
            start_time,
            end_time,
            group_id,
            group_student_count,
            group_term_id,
            group_term_name,
            group_course_id,
            group_number,
        ) = row
        session_id = int(session_id)
        activity = str(activity_type).casefold() if activity_type is not None else "unknown"
        online = bool(is_online)
        session = sessions.setdefault(
            session_id,
            {
                "session_id": session_id,
                "term_id": int(term_id) if term_id is not None else None,
                "room_id": int(room_id) if room_id is not None else None,
                "room_name": str(room_name) if room_name is not None else None,
                "room_capacity": int(room_capacity) if room_capacity is not None else None,
                "room_type": str(room_type) if room_type is not None else None,
                "online": online,
                "instructor_id": int(instructor_id) if instructor_id is not None else None,
                "instructor_name": str(instructor_name)
                if instructor_name is not None
                else "Unassigned instructor",
                "friday_available": bool(friday_available),
                "activity_type": activity,
                "course_id": int(course_id) if course_id is not None else None,
                "course_code": str(course_code) if course_code is not None else "",
                "course_name": str(course_name) if course_name is not None else "",
                "session_number": int(session_number)
                if session_number is not None
                else None,
                "slot_id": int(slot_id) if slot_id is not None else None,
                "day": int(day) if day is not None else None,
                "start_time": start_time,
                "end_time": end_time,
                "groups": set(),
                "group_ids": set(),
                "student_count": 0,
                "is_seconded_offline": (
                    activity == "lecture" and bool(friday_available) and not online
                ),
                "invalid_slot": False,
                "start": None,
                "end": None,
                "duration": 0,
                "window": None,
                "covered_slot_ids": [],
            },
        )

        if group_id is None:
            missing_group_sessions.add(session_id)
            continue
        group_id = int(group_id)
        if (
            group_term_id is None
            or group_course_id is None
            or group_number is None
            or session["term_id"] is None
            or session["course_id"] is None
            or int(group_term_id) != session["term_id"]
            or int(group_course_id) != session["course_id"]
            or int(group_student_count or 0) <= 0
        ):
            invalid_group_sessions.add(session_id)
            continue
        logical_key = (int(group_term_id), int(group_number))
        cohort_labels[logical_key] = (
            f"Group {int(group_number)} "
            f"(term {group_term_name or 'Unknown term'})"
        )
        cohort_sizes[logical_key] = max(
            cohort_sizes.get(logical_key, 0), int(group_student_count)
        )
        session["groups"].add(logical_key)
        if group_id not in session["group_ids"]:
            session["group_ids"].add(group_id)
            session["student_count"] += int(group_student_count)

    missing_sessions: list[int] = []
    if ids is not None:
        missing_sessions = sorted(set(ids) - set(sessions))

    invalid_slot_sessions: set[int] = set()
    for session in sessions.values():
        slot_id = session["slot_id"]
        day = session["day"]
        if slot_id is None or day is None:
            session["invalid_slot"] = True
            invalid_slot_sessions.add(session["session_id"])
            continue
        slot = slot_by_id.get(int(slot_id))
        if slot is None or slot["day_of_week"] != int(day):
            session["invalid_slot"] = True
            invalid_slot_sessions.add(session["session_id"])
            continue
        start = slot["start"]
        end = slot["end"]
        duration = slot["duration"]
        covered_slot_ids = [slot["id"]]
        if session["is_seconded_offline"] and day in (FRIDAY, SATURDAY):
            following = next_slot_by_id.get(slot["id"])
            if following is not None:
                end = following["end"]
                duration += following["duration"]
                covered_slot_ids.append(following["id"])
        session["start"] = start
        session["end"] = end
        session["duration"] = duration
        session["window"] = (start, end)
        session["covered_slot_ids"] = covered_slot_ids

    missing_group_sessions.update(
        session_id
        for session_id, session in sessions.items()
        if not session["groups"] and not session["invalid_slot"]
    )
    invalid_group_data = bool(missing_group_sessions or invalid_group_sessions)
    invalid_core_data = bool(
        invalid_slot_sessions or missing_sessions or invalid_slot_rows
    )
    data_issues: list[str] = []
    if missing_sessions:
        data_issues.append(
            f"{len(missing_sessions)} scheduled class(es) could not be loaded with complete data."
        )
    if invalid_slot_sessions:
        data_issues.append(
            f"{len(invalid_slot_sessions)} scheduled class(es) have missing, invalid, or mismatched time period data."
        )
    if invalid_slot_rows:
        data_issues.append(
            f"{invalid_slot_rows} time period(s) have invalid start or end times."
        )
    if missing_group_sessions:
        data_issues.append(
            f"{len(missing_group_sessions)} scheduled class(es) have no valid student group."
        )
    if invalid_group_sessions:
        data_issues.append(
            f"{len(invalid_group_sessions)} scheduled class(es) have student group data that does not match the class term or course."
        )

    return {
        "sessions": list(sessions.values()),
        "rooms": rooms,
        "slots": slots,
        "slots_by_day": slots_by_day,
        "slot_index_by_day": slot_index_by_day,
        "slot_by_id": slot_by_id,
        "next_slot_by_id": next_slot_by_id,
        "slot_minutes_by_id": slot_minutes_by_id,
        "defined_days": defined_days,
        "cohort_labels": cohort_labels,
        "cohort_sizes": cohort_sizes,
        "data_issues": data_issues,
        "missing_group_sessions": missing_group_sessions,
        "invalid_group_sessions": invalid_group_sessions,
        "invalid_slot_sessions": invalid_slot_sessions,
        "missing_sessions": missing_sessions,
        "invalid_core_data": invalid_core_data,
        "invalid_group_data": invalid_group_data,
    }


def room_resource_summary(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Describe room coverage and room-time use without scoring them.

    Rooms Used is descriptive. Room Usage is the share of all available room
    time (all rooms multiplied by all defined period minutes in the week)
    occupied by scheduled in-person classes. Neither value is scored or
    treated as a quality weakness by itself. Room Suitability is scored
    separately from room type data.
    """
    note = (
        "Rooms used and room usage are for information only. "
        "They do not change the quality score. Unused room time is not a "
        "scheduling problem by itself."
    )
    if snapshot.get("invalid_core_data"):
        return {
            "scored": False,
            "available": False,
            "note": note,
            "room_coverage": None,
            "room_time_utilization": None,
            "per_room": [],
        }

    rooms = snapshot["rooms"]
    sessions = snapshot["sessions"]
    slots_by_day = snapshot["slots_by_day"]
    room_ids = {room["id"] for room in rooms}
    physical = [
        session
        for session in sessions
        if not session["online"] and not session["invalid_slot"]
    ]
    assigned = [session for session in physical if session["room_id"] in room_ids]
    unassigned_room_sessions = len(physical) - len(assigned)
    used_room_ids = {session["room_id"] for session in assigned}
    total_rooms = len(rooms)
    coverage_percent = (
        100.0 * len(used_room_ids) / total_rooms if total_rooms else None
    )

    defined_week_minutes = sum(
        slot["duration"] for day_slots in slots_by_day.values() for slot in day_slots
    )
    active_days = sorted(
        {session["day"] for session in physical if session["day"] is not None}
    )
    active_day_minutes = sum(
        slot["duration"]
        for day in active_days
        for slot in slots_by_day.get(day, [])
    )
    occupied_minutes = sum(session["duration"] for session in assigned)
    available_minutes = total_rooms * defined_week_minutes
    utilization_available = bool(
        assigned
        and unassigned_room_sessions == 0
        and total_rooms > 0
        and defined_week_minutes > 0
        and available_minutes > 0
    )

    room_occupied_minutes: dict[int, int] = defaultdict(int)
    room_session_counts: dict[int, int] = defaultdict(int)
    for session in assigned:
        room_occupied_minutes[session["room_id"]] += session["duration"]
        room_session_counts[session["room_id"]] += 1
    per_room: list[dict[str, Any]] = []
    for room in rooms:
        used_minutes = room_occupied_minutes.get(room["id"], 0)
        utilization = (
            100.0 * used_minutes / defined_week_minutes
            if defined_week_minutes > 0
            else 0.0
        )
        per_room.append(
            {
                "room": room["name"],
                "room_type": room["room_type"],
                "occupied_minutes": used_minutes,
                "active_day_minutes": active_day_minutes,
                "available_minutes": defined_week_minutes,
                "utilization_percent": round(utilization, 1),
                "sessions": room_session_counts.get(room["id"], 0),
                "in_use": used_minutes > 0,
            }
        )
    per_room.sort(key=lambda item: (item["utilization_percent"], item["room"]))

    coverage = {
        "available": True,
        "rooms_used": len(used_room_ids),
        "total_rooms": total_rooms,
        "coverage_percent": (
            round(coverage_percent, 1) if coverage_percent is not None else None
        ),
        "scored": False,
        "interpretation": (
            "Counts how many available rooms have at least one scheduled class. "
            "It is descriptive and not scored. Using all rooms can be fine."
        ),
    }
    if utilization_available:
        utilization_percent = 100.0 * occupied_minutes / available_minutes
        utilization = {
            "available": True,
            "utilization_percent": round(utilization_percent, 1),
            "occupied_room_minutes": occupied_minutes,
            "measured_room_minutes": available_minutes,
            "defined_week_minutes": defined_week_minutes,
            "rooms_available": total_rooms,
            "active_in_person_days": len(active_days),
            "active_day_defined_minutes": active_day_minutes,
            "rooms_used": len(used_room_ids),
            "unassigned_in_person_sessions": unassigned_room_sessions,
            "scored": False,
            "interpretation": (
                "Occupied room minutes divided by all rooms multiplied by "
                "all defined period minutes in the week. Room calendars are "
                "not stored, so every room is treated as available in every "
                "defined period. It is for information only, and unused room "
                "time is not a scheduling problem by itself."
            ),
        }
    else:
        utilization = {
            "available": False,
            "utilization_percent": None,
            "occupied_room_minutes": occupied_minutes,
            "measured_room_minutes": None,
            "defined_week_minutes": defined_week_minutes,
            "rooms_available": total_rooms,
            "active_in_person_days": len(active_days),
            "active_day_defined_minutes": active_day_minutes,
            "rooms_used": len(used_room_ids),
            "unassigned_in_person_sessions": unassigned_room_sessions,
            "scored": False,
            "interpretation": (
                "Room usage cannot be measured when an in-person class has "
                "no valid room or when no valid rooms and periods are defined."
            ),
        }
    return {
        "scored": False,
        "available": True,
        "note": note,
        "room_coverage": coverage,
        "room_time_utilization": utilization,
        "per_room": per_room,
    }
