from __future__ import annotations

import logging
from collections import defaultdict
from statistics import mean, pstdev
from typing import Any

from timetable_scheduler import MAX_ATTENDANCE_DAYS
from services.timetable_diagnostics import analyze_timetable_bottlenecks


logger = logging.getLogger(__name__)


QUALITY_WEIGHTS = {
    "room_utilization": 0.30,
    "student_workload_balance": 0.30,
    "instructor_workload_balance": 0.20,
    "attendance_efficiency": 0.20,
}


def _balance_score(daily_counts: list[int]) -> float:
    """Score how evenly sessions are distributed across active days."""
    if len(daily_counts) <= 1:
        return 100.0
    average = mean(daily_counts)
    if average <= 0:
        return 100.0
    coefficient_of_variation = pstdev(daily_counts) / average
    return 100.0 / (1.0 + coefficient_of_variation)


def calculate_timetable_quality(
    connection: Any,
    sessions: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Evaluate saved timetable assignments without invoking an optimizer."""
    if not sessions:
        return None

    session_ids = [int(session["session_id"]) for session in sessions]
    rows = connection.execute(
        """
        SELECT ts.id, ts.room_id, r.capacity, slot.day_of_week,
               ts.instructor_id, ts.is_online,
               student_group.id, student_group.student_count,
               student_group.academic_term_id, student_group.course_id,
               student_group.group_number
        FROM timetable_sessions ts
        LEFT JOIN rooms r ON r.id = ts.room_id
        LEFT JOIN time_slots slot ON slot.id = ts.time_slot_id
        LEFT JOIN session_groups session_group
            ON session_group.session_id = ts.id
           AND session_group.time_slot_id = ts.time_slot_id
        LEFT JOIN student_groups student_group
            ON student_group.id = session_group.group_id
        WHERE ts.id = ANY(%s)
        ORDER BY ts.id, student_group.id
        """,
        (session_ids,),
    ).fetchall()

    # Count each saved session once for instructor and room metrics.
    session_info: dict[int, dict[str, Any]] = {}
    group_day_counts: dict[tuple[int, int], dict[int, int]] = defaultdict(
        lambda: defaultdict(int)
    )
    group_attendance_days: dict[tuple[int, int], set[int]] = defaultdict(set)
    instructor_day_counts: dict[int, dict[int, int]] = defaultdict(
        lambda: defaultdict(int)
    )

    for (
        session_id,
        room_id,
        room_capacity,
        day,
        instructor_id,
        is_online,
        group_id,
        student_count,
        _academic_term_id,
        _course_id,
        _group_number,
    ) in rows:
        info = session_info.setdefault(
            int(session_id),
            {
                "room_id": room_id,
                "room_capacity": room_capacity,
                "day": int(day) if day is not None else None,
                "instructor_id": instructor_id,
                "is_online": bool(is_online),
                "student_count": 0,
            },
        )
        if group_id is not None:
            info["student_count"] += int(student_count or 0)
            if day is not None:
                # Groups with the same number in a term represent the same
                # student cohort across all courses in that term.
                logical_group = (int(_academic_term_id), int(_group_number))
                group_day_counts[logical_group][int(day)] += 1
                group_attendance_days[logical_group].add(int(day))

    room_utilizations: list[float] = []
    for info in session_info.values():
        day = info["day"]
        if day is None:
            continue

        instructor_id = info["instructor_id"]
        if instructor_id is not None:
            instructor_day_counts[int(instructor_id)][day] += 1

        if not info["is_online"]:
            capacity = info["room_capacity"]
            if info["room_id"] is None or capacity is None or int(capacity) <= 0:
                room_utilizations.append(0.0)
            else:
                occupancy = info["student_count"] / int(capacity)
                room_utilizations.append(max(0.0, min(1.0, occupancy)) * 100.0)

    room_score = mean(room_utilizations) if room_utilizations else 100.0

    student_balance_scores = [
        _balance_score(list(day_counts.values()))
        for day_counts in group_day_counts.values()
    ]
    student_balance_score = (
        mean(student_balance_scores) if student_balance_scores else 100.0
    )

    instructor_balance_scores = [
        _balance_score(list(day_counts.values()))
        for day_counts in instructor_day_counts.values()
    ]
    instructor_balance_score = (
        mean(instructor_balance_scores) if instructor_balance_scores else 100.0
    )

    attendance_scores = [
        max(
            0.0,
            min(
                100.0,
                100.0
                * (MAX_ATTENDANCE_DAYS + 1 - len(days))
                / MAX_ATTENDANCE_DAYS,
            ),
        )
        for days in group_attendance_days.values()
    ]
    attendance_score = mean(attendance_scores) if attendance_scores else 100.0

    components = {
        "room_utilization": round(room_score, 1),
        "student_workload_balance": round(student_balance_score, 1),
        "instructor_workload_balance": round(instructor_balance_score, 1),
        "attendance_efficiency": round(attendance_score, 1),
    }
    overall = sum(
        components[name] * weight
        for name, weight in QUALITY_WEIGHTS.items()
    )

    try:
        diagnostics = analyze_timetable_bottlenecks(connection)
    except Exception:
        # Diagnostics are supplementary: a diagnostic failure must not make a
        # valid saved timetable unavailable to the frontend.
        logger.exception("Could not analyze timetable bottlenecks")
        diagnostics = {
            "available": False,
            "finding_count": 0,
            "findings": [],
            "flexibility": None,
            "limitations": [],
        }

    return {
        "score_percent": round(overall, 1),
        "components": [
            {
                "key": "room_utilization",
                "label": "Room utilization",
                "score": components["room_utilization"],
                "weight": 30,
            },
            {
                "key": "student_workload_balance",
                "label": "Student workload balance",
                "score": components["student_workload_balance"],
                "weight": 30,
            },
            {
                "key": "instructor_workload_balance",
                "label": "Instructor workload balance",
                "score": components["instructor_workload_balance"],
                "weight": 20,
            },
            {
                "key": "attendance_efficiency",
                "label": "Attendance efficiency",
                "score": components["attendance_efficiency"],
                "weight": 20,
            },
        ],
        "diagnostics": diagnostics,
        "description": (
            "A descriptive score calculated from the saved timetable. "
            "It evaluates schedule characteristics; it is not an optimizer "
            "accuracy or a guarantee of global optimality."
        ),
    }
