from __future__ import annotations

from collections import defaultdict
from datetime import time
from statistics import mean, pstdev
from typing import Any

from timetable_scheduler import MAX_ATTENDANCE_DAYS

try:
    from services.timetable_diagnostics import build_quality_diagnostics
except ImportError:  # supports direct unit tests of the uploaded flat files
    from timetable_diagnostics import build_quality_diagnostics


# Weights are percentage points of the complete assessment. Within each
# stakeholder category, unavailable (N/A) metrics are reweighted proportionally.
QUALITY_WEIGHTS = {
    "student_daily_workload_balance": 12,
    "attendance_efficiency": 11,
    "course_distribution": 10,
    "instructor_daily_workload_balance": 18,
    "instructor_schedule_compactness": 15,
    "room_capacity_efficiency": 17,
    "room_time_utilization": 17,
}
STAKEHOLDER_WEIGHTS = {"students": 33, "instructors": 33, "university": 34}
STAKEHOLDER_METRICS = {
    "students": (
        "student_daily_workload_balance",
        "attendance_efficiency",
        "course_distribution",
    ),
    "instructors": (
        "instructor_daily_workload_balance",
        "instructor_schedule_compactness",
    ),
    "university": ("room_capacity_efficiency", "room_time_utilization"),
}
MIN_COURSE_GAP_MINUTES = 24 * 60
WEEK_MINUTES = 7 * 24 * 60

METRIC_LABELS = {
    "student_daily_workload_balance": "Student daily workload balance",
    "attendance_efficiency": "Attendance efficiency",
    "course_distribution": "Course distribution",
    "instructor_daily_workload_balance": "Instructor daily teaching workload balance",
    "instructor_schedule_compactness": "Instructor schedule compactness",
    "room_capacity_efficiency": "Room capacity efficiency",
    "room_time_utilization": "Room time utilization",
}


def _minutes(value: time | str | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = time.fromisoformat(value)
    return value.hour * 60 + value.minute


def _balance_score(daily_minutes: list[int]) -> float:
    """Convert the coefficient of variation of active-day workload to 0..100."""
    values = [value for value in daily_minutes if value > 0]
    if len(values) <= 1:
        return 100.0
    average = mean(values)
    if average <= 0:
        return 100.0
    cv = pstdev(values) / average
    return 100.0 / (1.0 + cv)


def _metric(score: float | None, status: str, explanation: str) -> dict[str, Any]:
    return {
        "score": round(max(0.0, min(100.0, score)), 1) if score is not None else None,
        "status": status,
        "explanation": explanation,
    }


def _aggregate_weighted(
    metric_results: dict[str, dict[str, Any]],
) -> tuple[float | None, dict[str, Any]]:
    """Aggregate category metrics; N/A weights redistribute within category."""
    categories: dict[str, Any] = {}
    category_scores: list[tuple[float, int]] = []
    for category, metric_keys in STAKEHOLDER_METRICS.items():
        applicable = [
            key for key in metric_keys if metric_results[key]["status"] == "complete"
        ]
        incomplete = [
            key for key in metric_keys if metric_results[key]["status"] == "incomplete"
        ]
        if incomplete:
            categories[category] = {
                "score": None,
                "status": "incomplete",
                "metrics": list(metric_keys),
            }
            continue
        if not applicable:
            categories[category] = {
                "score": None,
                "status": "not_applicable",
                "metrics": list(metric_keys),
            }
            continue
        weight_sum = sum(QUALITY_WEIGHTS[key] for key in applicable)
        category_score = sum(
            float(metric_results[key]["score"]) * QUALITY_WEIGHTS[key]
            for key in applicable
        ) / weight_sum
        categories[category] = {
            "score": round(category_score, 1),
            "status": "complete",
            "metrics": list(metric_keys),
            "reweighted": len(applicable) != len(metric_keys),
        }
        category_scores.append((category_score, STAKEHOLDER_WEIGHTS[category]))

    # A missing stakeholder category makes the total incomplete. N/A is not
    # silently redistributed to another stakeholder category.
    if any(categories[name]["status"] != "complete" for name in STAKEHOLDER_WEIGHTS):
        return None, categories
    overall = sum(score * weight for score, weight in category_scores) / 100
    return overall, categories


def calculate_timetable_quality(
    connection: Any,
    sessions: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Calculate the seven-metric quality assessment for a saved timetable.

    The assessment is descriptive only. It does not change assignments or
    validate/relax the scheduler's hard constraints.
    """
    if not sessions:
        return None

    session_ids = [int(session["session_id"]) for session in sessions]
    rows = connection.execute(
        """
        SELECT ts.id, ts.room_id, room.capacity, ts.is_online,
               ts.instructor_id, instructor.friday_available,
               ts.activity_type, offering.course_id,
               slot.id, slot.day_of_week, slot.start_time, slot.end_time,
               student_group.id, student_group.student_count,
               student_group.academic_term_id, student_group.group_number
        FROM timetable_sessions ts
        JOIN course_offerings offering ON offering.id = ts.offering_id
        LEFT JOIN rooms room ON room.id = ts.room_id
        LEFT JOIN instructors instructor ON instructor.id = ts.instructor_id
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

    # A session is represented once for room/instructor metrics, while its
    # student-group associations are retained separately for cohort metrics.
    session_info: dict[int, dict[str, Any]] = {}
    cohorts: dict[tuple[int, int], dict[str, Any]] = defaultdict(
        lambda: {"daily": defaultdict(int), "days": set(), "size": 0, "courses": defaultdict(list)}
    )
    instructors: dict[int, dict[str, Any]] = defaultdict(
        lambda: {"daily": defaultdict(int), "by_day": defaultdict(list)}
    )
    invalid_schedule_data = False

    for row in rows:
        (
            session_id, room_id, room_capacity, is_online, instructor_id,
            friday_available, activity_type, course_id, slot_id, day,
            start_time, end_time, group_id, student_count, term_id, group_number,
        ) = row
        session_id = int(session_id)
        start = _minutes(start_time)
        end = _minutes(end_time)
        if day is None or start is None or end is None or end <= start:
            invalid_schedule_data = True
            continue
        day = int(day)
        duration = end - start
        # The scheduler reserves the following period for offline lectures
        # taught by Friday-available instructors on Friday/Saturday.
        is_double_period = (
            str(activity_type).casefold() == "lecture"
            and not bool(is_online)
            and bool(friday_available)
            and day in (5, 6)
        )
        info = session_info.setdefault(
            session_id,
            {
                "room_id": room_id,
                "slot_id": int(slot_id),
                "capacity": int(room_capacity) if room_capacity is not None else None,
                "online": bool(is_online),
                "instructor_id": int(instructor_id) if instructor_id is not None else None,
                "day": day,
                "start": start,
                "end": end,
                "duration": duration,
                "course_id": int(course_id),
                "activity_type": str(activity_type).casefold(),
                "double_period": is_double_period,
                "student_count": 0,
                "cohorts": set(),
            },
        )
        if group_id is not None and term_id is not None and group_number is not None:
            cohort_key = (int(term_id), int(group_number))
            if cohort_key not in info["cohorts"]:
                info["cohorts"].add(cohort_key)
                count = int(student_count or 0)
                info["student_count"] += count
                cohort = cohorts[cohort_key]
                cohort["size"] = max(cohort["size"], count)
                cohort["daily"][day] += duration
                cohort["days"].add(day)
                # Course distribution is evaluated separately for each
                # cohort/course/activity recurrence stream.
                stream_key = (int(course_id), str(activity_type).casefold(), bool(is_double_period))
                cohort["courses"][stream_key].append((day * 1440 + start, duration))

    # If the SQL join returned fewer distinct sessions than requested, or a
    # scheduled session has no student-cohort association, the evaluator
    # cannot claim a complete assessment.
    if len(session_info) != len(set(session_ids)) or any(
        not info["cohorts"] for info in session_info.values()
    ):
        invalid_schedule_data = True

    # Resolve the second period's end time for double-period sessions.
    slot_rows = connection.execute(
        """
        SELECT id, day_of_week, start_time, end_time
        FROM time_slots
        ORDER BY day_of_week, start_time
        """
    ).fetchall()
    slots_by_day: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
    for slot_id, day, slot_start, slot_end in slot_rows:
        start = _minutes(slot_start)
        end = _minutes(slot_end)
        if start is not None and end is not None:
            slots_by_day[int(day)].append((int(slot_id), start, end))
    next_slot: dict[int, tuple[int, int]] = {}
    for day_slots in slots_by_day.values():
        for index, (slot_id, _, _) in enumerate(day_slots[:-1]):
            next_slot[slot_id] = (day_slots[index + 1][1], day_slots[index + 1][2])

    for session in session_info.values():
        if session["double_period"]:
            slot_id = session["slot_id"]
            # Resolve using the saved session's slot ID; if the following
            # period is missing, treat the source data as incomplete. The
            # teaching/occupied duration is the sum of both slot durations,
            # while the end marker is retained for spacing and compactness.
            if slot_id in next_slot:
                second_start, second_end = next_slot[slot_id]
                session["end"] = second_end
                session["duration"] += second_end - second_start
            else:
                invalid_schedule_data = True

    # Rebuild duration-sensitive cohort/instructor totals using final session
    # durations, including the second period of double-period lectures.
    for cohort in cohorts.values():
        cohort["daily"] = defaultdict(int)
        cohort["courses"] = defaultdict(list)
    for session in session_info.values():
        day = session["day"]
        duration = session["duration"]
        if session["instructor_id"] is not None:
            instructor = instructors[session["instructor_id"]]
            instructor["daily"][day] += duration
            instructor["by_day"][day].append((session["start"], session["end"], duration))
        for cohort_key in session["cohorts"]:
            cohort = cohorts[cohort_key]
            cohort["daily"][day] += duration
            stream_key = (session["course_id"], session["activity_type"], session["double_period"])
            cohort["courses"][stream_key].append(
                (day * 1440 + session["start"], day * 1440 + session["end"])
            )

    # 1) Student daily workload balance, weighted by logical cohort size.
    if cohorts:
        cohort_scores = [
            (_balance_score(list(data["daily"].values())), max(1, data["size"]))
            for data in cohorts.values()
        ]
        score = sum(value * weight for value, weight in cohort_scores) / sum(
            weight for _, weight in cohort_scores
        )
        student_balance = _metric(score, "complete", "Compares total scheduled minutes across each cohort's active days; cohorts are weighted by their largest recorded group size.")
    else:
        student_balance = _metric(None, "incomplete", "Student-cohort associations are missing from the saved timetable.")

    # 2) Attendance efficiency: one day is ideal; MAX_ATTENDANCE_DAYS is zero.
    if cohorts:
        attendance_scores = []
        for data in cohorts.values():
            days = len(data["days"])
            if MAX_ATTENDANCE_DAYS <= 1:
                value = 100.0 if days <= 1 else 0.0
            else:
                value = 100.0 * (MAX_ATTENDANCE_DAYS - days) / (MAX_ATTENDANCE_DAYS - 1)
            attendance_scores.append((max(0.0, min(100.0, value)), max(1, data["size"])))
        score = sum(value * weight for value, weight in attendance_scores) / sum(
            weight for _, weight in attendance_scores
        )
        attendance = _metric(score, "complete", f"Scores each cohort from 100 at one attendance day to 0 at {MAX_ATTENDANCE_DAYS} days.")
    else:
        attendance = _metric(None, "incomplete", "Student-cohort attendance data is missing from the saved timetable.")

    # 3) Course distribution: cyclic weekly gaps between repeated occurrences.
    stream_scores: list[tuple[float, int]] = []
    for data in cohorts.values():
        for occurrences in data["courses"].values():
            if len(occurrences) < 2:
                continue
            ordered = sorted(occurrences)
            gaps = []
            for index, (_, end) in enumerate(ordered):
                next_start = ordered[(index + 1) % len(ordered)][0]
                gap = (next_start - end) % WEEK_MINUTES
                gaps.append(min(gap, MIN_COURSE_GAP_MINUTES))
            stream_scores.append((100.0 * sum(gaps) / (len(gaps) * MIN_COURSE_GAP_MINUTES), max(1, data["size"])))
    if stream_scores:
        score = sum(value * weight for value, weight in stream_scores) / sum(
            weight for _, weight in stream_scores
        )
        course_distribution = _metric(score, "complete", "Measures spacing between repeated sessions of the same course, cohort and activity. Gaps are capped at 24 hours; single-occurrence courses are excluded.")
    else:
        course_distribution = _metric(None, "not_applicable", "No course/activity stream had repeated weekly sessions to compare.")

    # 4/5) Instructor daily workload and compactness.
    if instructors:
        workload_scores = [_balance_score(list(data["daily"].values())) for data in instructors.values()]
        instructor_balance = _metric(mean(workload_scores), "complete", "Compares each instructor's total teaching minutes across active days, then averages across instructors.")
        instructor_compactness_scores = []
        for data in instructors.values():
            day_scores = []
            for sessions_for_day in data["by_day"].values():
                total_teaching = sum(item[2] for item in sessions_for_day)
                span = max(item[1] for item in sessions_for_day) - min(item[0] for item in sessions_for_day)
                day_scores.append(100.0 if span <= 0 else 100.0 * total_teaching / span)
            if day_scores:
                instructor_compactness_scores.append(mean(day_scores))
        instructor_compactness = _metric(mean(instructor_compactness_scores), "complete", "Measures teaching minutes divided by the first-to-last-session span for each instructor-day; free days are not penalized.")
    else:
        instructor_balance = _metric(None, "not_applicable", "No assigned instructors were available.")
        instructor_compactness = _metric(None, "not_applicable", "No assigned instructors were available.")

    # 6) Room capacity efficiency, weighted by seat-hours.
    physical_sessions = [item for item in session_info.values() if not item["online"]]
    if physical_sessions:
        if any(item["room_id"] is None or item["capacity"] is None or item["capacity"] <= 0 for item in physical_sessions):
            room_capacity = _metric(None, "incomplete", "At least one in-person session is missing a valid assigned room or room capacity.")
        else:
            occupied_seat_minutes = sum(item["student_count"] * item["duration"] for item in physical_sessions)
            available_seat_minutes = sum(item["capacity"] * item["duration"] for item in physical_sessions)
            room_capacity = _metric(100.0 * occupied_seat_minutes / available_seat_minutes if available_seat_minutes else 0.0, "complete", "Compares occupied student seat-minutes with available room seat-minutes across in-person sessions.")
    else:
        room_capacity = _metric(None, "not_applicable", "No in-person sessions were scheduled.")

    # 7) Global room-time utilization. Assumption: every room is available in
    # every defined time slot; session duration includes any reserved second slot.
    room_count = connection.execute("SELECT COUNT(*) FROM rooms").fetchone()[0]
    available_minutes_per_room = sum(
        (end - start) for slots in slots_by_day.values() for _, start, end in slots
    )
    if int(room_count or 0) > 0 and available_minutes_per_room > 0:
        occupied_room_minutes = sum(item["duration"] for item in physical_sessions)
        room_time = _metric(
            100.0 * occupied_room_minutes / (int(room_count) * available_minutes_per_room),
            "complete",
            "Global occupied room-minutes divided by all rooms multiplied by all defined slot-minutes; assumes every room is available in every defined slot.",
        )
    else:
        room_time = _metric(None, "not_applicable", "Room-time utilization needs at least one room and one defined time slot.")

    metric_results = {
        "student_daily_workload_balance": student_balance,
        "attendance_efficiency": attendance,
        "course_distribution": course_distribution,
        "instructor_daily_workload_balance": instructor_balance,
        "instructor_schedule_compactness": instructor_compactness,
        "room_capacity_efficiency": room_capacity,
        "room_time_utilization": room_time,
    }
    overall, categories = _aggregate_weighted(metric_results)
    components = [
        {
            "key": key,
            "label": METRIC_LABELS[key],
            "score": metric_results[key]["score"],
            "status": metric_results[key]["status"],
            "weight": QUALITY_WEIGHTS[key],
            "explanation": metric_results[key]["explanation"],
        }
        for key in QUALITY_WEIGHTS
    ]
    if invalid_schedule_data:
        overall = None
        for category in categories.values():
            category["status"] = "incomplete"
            category["score"] = None

    diagnostics = build_quality_diagnostics(components)
    return {
        "score_percent": round(overall, 1) if overall is not None else None,
        "status": "incomplete" if overall is None else "complete",
        "components": components,
        "stakeholder_categories": categories,
        "stakeholder_weights": STAKEHOLDER_WEIGHTS,
        "diagnostics": diagnostics,
        "weights": QUALITY_WEIGHTS,
        "assumptions": [
            "All rooms are assumed available during every defined time slot.",
            "Student cohorts are identified by (academic_term_id, group_number).",
            "Only active days are used for workload-balance calculations.",
            "Course distribution excludes course/activity streams with fewer than two weekly occurrences.",
        ],
        "description": (
            "A descriptive assessment of the saved timetable across students, "
            "instructors and university room resources. Hard constraints remain "
            "separate pass/fail rules; this score is not an optimizer accuracy "
            "or a guarantee of global optimality."
        ),
    }
