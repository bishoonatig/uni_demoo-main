from __future__ import annotations

from collections import defaultdict
from datetime import time
from statistics import mean, pstdev
from typing import Any

try:
    from services.timetable_diagnostics import build_quality_diagnostics
except ImportError:  # supports direct unit tests of the uploaded flat files
    from timetable_diagnostics import build_quality_diagnostics


# Stakeholder weights are percentages of the final assessment.
STAKEHOLDER_WEIGHTS = {
    "students": 33,
    "instructors": 33,
    "university": 34,
}

# Metrics are equally weighted inside their stakeholder category.
STAKEHOLDER_METRICS = {
    "students": ("course_distribution",),
    "instructors": (
        "instructor_daily_workload_balance",
        "instructor_schedule_compactness",
        "instructor_teaching_day_distribution",
    ),
    "university": (
        "room_capacity_fit",
        "room_time_utilization",
    ),
}

METRIC_LABELS = {
    "course_distribution": "Course Distribution",
    "instructor_daily_workload_balance": "Daily Teaching Workload Balance",
    "instructor_schedule_compactness": "Instructor Schedule Compactness",
    "instructor_teaching_day_distribution": "Teaching-Day Distribution",
    "room_capacity_fit": "Room Capacity Fit",
    "room_time_utilization": "Room Time Utilization",
}

WEEK_MINUTES = 7 * 24 * 60
DAY_LABELS = {
    1: "Monday",
    2: "Tuesday",
    3: "Wednesday",
    4: "Thursday",
    5: "Friday",
    6: "Saturday",
    7: "Sunday",
}


def _minutes(value: time | str | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = time.fromisoformat(value)
    return value.hour * 60 + value.minute


def _bounded_score(score: float) -> float:
    return max(0.0, min(100.0, score))


def _metric(score: float | None, status: str, explanation: str) -> dict[str, Any]:
    return {
        "score": round(_bounded_score(score), 1) if score is not None else None,
        "status": status,
        "explanation": explanation,
    }


def _balance_score(daily_minutes: list[int]) -> float:
    """Score workload equality across active days using 100 / (1 + CV)."""
    values = [value for value in daily_minutes if value > 0]
    if len(values) <= 1:
        return 100.0
    average = mean(values)
    if average <= 0:
        return 100.0
    coefficient_of_variation = pstdev(values) / average
    return 100.0 / (1.0 + coefficient_of_variation)


def _course_distribution_score(occurrences: list[tuple[int, int]]) -> float:
    """Score regularity of cyclic weekly gaps between course meetings.

    Each occurrence is (absolute_week_start_minute, absolute_week_end_minute).
    A lower coefficient of variation between the gaps means more even spacing.
    """
    ordered = sorted(occurrences)
    if not ordered:
        raise ValueError("At least one occurrence is required")

    # A timetable represents a repeating teaching week. With one occurrence,
    # the cyclic gap is the time from that meeting to the same meeting next week.
    # This gives a CV of zero (and a score of 100) for a regular weekly recurrence.
    gaps: list[int] = []
    for index, (_, current_end) in enumerate(ordered):
        if index + 1 < len(ordered):
            next_start = ordered[index + 1][0]
        else:
            next_start = ordered[0][0] + WEEK_MINUTES
        gap = next_start - current_end
        if gap < 0:
            # Overlapping occurrences are invalid schedule data, not a spacing score.
            raise ValueError("Repeated course sessions overlap")
        gaps.append(gap)

    average_gap = mean(gaps)
    if average_gap <= 0:
        return 0.0
    coefficient_of_variation = pstdev(gaps) / average_gap
    return 100.0 / (1.0 + coefficient_of_variation)


def _course_stream_detail(
    occurrences: list[tuple[int, int]],
    group: str,
    course: str,
    activity: str,
    score: float,
) -> dict[str, Any]:
    ordered = sorted(occurrences)
    gaps = []
    meetings = []
    for index, (start, end) in enumerate(ordered):
        next_start = (
            ordered[index + 1][0]
            if index + 1 < len(ordered)
            else ordered[0][0] + WEEK_MINUTES
        )
        gaps.append(round((next_start - end) / 60.0, 1))
        day = start // 1440
        start_minute = start % 1440
        end_minute = end % 1440
        meetings.append(
            f"{DAY_LABELS.get(day, f'Day {day}')} "
            f"{start_minute // 60:02d}:{start_minute % 60:02d}-"
            f"{end_minute // 60:02d}:{end_minute % 60:02d}"
        )
    return {
        "group": group,
        "course": course,
        "activity": activity.title(),
        "score": round(score, 1),
        "meetings": meetings,
        "gaps_between_meetings_hours": gaps,
    }


def _aggregate_categories(
    metric_results: dict[str, dict[str, Any]],
) -> tuple[float | None, dict[str, Any]]:
    """Aggregate equally weighted metrics within each category.

    N/A metrics are excluded and the remaining metrics are reweighted inside
    their own category. An incomplete metric makes its category incomplete.
    A category that has no applicable metrics prevents an overall score.
    """
    categories: dict[str, Any] = {}
    weighted_category_scores: list[tuple[float, int]] = []

    for category, metric_keys in STAKEHOLDER_METRICS.items():
        applicable = [
            key for key in metric_keys
            if metric_results[key]["status"] == "complete"
        ]
        incomplete = [
            key for key in metric_keys
            if metric_results[key]["status"] == "incomplete"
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

        category_score = mean(
            float(metric_results[key]["score"]) for key in applicable
        )
        categories[category] = {
            "score": round(category_score, 1),
            "status": "complete",
            "metrics": list(metric_keys),
            "reweighted": len(applicable) != len(metric_keys),
        }
        weighted_category_scores.append(
            (category_score, STAKEHOLDER_WEIGHTS[category])
        )

    if any(
        categories[category]["status"] != "complete"
        for category in STAKEHOLDER_WEIGHTS
    ):
        return None, categories

    overall = sum(
        score * weight for score, weight in weighted_category_scores
    ) / sum(STAKEHOLDER_WEIGHTS.values())
    return overall, categories


def calculate_timetable_quality(
    connection: Any,
    sessions: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Calculate the six-metric quality assessment for a saved timetable.

    Student course distribution is measured per course-specific student group.
    The current schema does not identify the same students across different
    courses, so this function does not claim to measure a student's full-week
    workload or attendance pattern.

    This assessment is descriptive. Hard-constraint validation remains a
    separate pass/fail responsibility of the scheduler.
    """
    if not sessions:
        return None

    session_ids = sorted({int(session["session_id"]) for session in sessions})
    rows = connection.execute(
        """
        SELECT ts.id, ts.academic_term_id, ts.room_id, room.capacity,
               ts.is_online, ts.instructor_id, instructor.friday_available,
               ts.activity_type, offering.course_id,
               slot.id, slot.day_of_week, slot.start_time, slot.end_time,
               student_group.id, student_group.student_count,
               student_group.academic_term_id, academic_term.name,
               student_group.course_id,
               course.code, student_group.group_number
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
        WHERE ts.id = ANY(%s)
        ORDER BY ts.id, student_group.id
        """,
        (session_ids,),
    ).fetchall()

    session_info: dict[int, dict[str, Any]] = {}
    group_sizes: dict[int, int] = {}
    group_labels: dict[int, str] = {}
    course_codes: dict[int, str] = {}
    invalid_core_data = False
    invalid_group_data = False
    missing_instructor_data = False

    for row in rows:
        (
            session_id, term_id, room_id, room_capacity, is_online,
            instructor_id, friday_available, activity_type, course_id,
            slot_id, day, start_time, end_time, group_id, student_count,
            group_term_id, group_term_name, group_course_id, course_code,
            group_number,
        ) = row

        session_id = int(session_id)
        start = _minutes(start_time)
        end = _minutes(end_time)
        if (
            slot_id is None or day is None or start is None or end is None
            or end <= start
        ):
            invalid_core_data = True
            continue

        activity = str(activity_type).casefold()
        online = bool(is_online)
        is_double_period = (
            activity == "lecture"
            and not online
            and bool(friday_available)
            and int(day) in (5, 6)
        )

        info = session_info.setdefault(
            session_id,
            {
                "term_id": int(term_id),
                "room_id": int(room_id) if room_id is not None else None,
                "capacity": int(room_capacity) if room_capacity is not None else None,
                "online": online,
                "instructor_id": int(instructor_id) if instructor_id is not None else None,
                "day": int(day),
                "slot_id": int(slot_id),
                "start": start,
                "end": end,
                "duration": end - start,
                "course_id": int(course_id),
                "course_code": str(course_code),
                "activity_type": activity,
                "double_period": is_double_period,
                "groups": set(),
                "student_count": 0,
            },
        )

        if instructor_id is None:
            missing_instructor_data = True
        if group_id is None:
            invalid_group_data = True
            continue
        if (
            group_term_id is None
            or group_course_id is None
            or group_number is None
            or int(group_term_id) != int(term_id)
            or int(group_course_id) != int(course_id)
        ):
            invalid_group_data = True
            continue

        group_id = int(group_id)
        course_codes[int(course_id)] = str(course_code)
        group_labels[group_id] = (
            f"Group {int(group_number)} (term {group_term_name or 'Unknown term'})"
        )
        size = int(student_count or 0)
        if size <= 0:
            invalid_group_data = True
            continue
        if group_id not in info["groups"]:
            info["groups"].add(group_id)
            info["student_count"] += size
            group_sizes[group_id] = size

    if len(session_info) != len(session_ids) or not rows:
        invalid_core_data = True

    # Resolve the next defined slot for offline double-period lectures.
    slot_rows = connection.execute(
        """
        SELECT id, day_of_week, start_time, end_time
        FROM time_slots
        ORDER BY day_of_week, start_time, end_time
        """
    ).fetchall()
    slots_by_day: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
    for slot_id, day, slot_start, slot_end in slot_rows:
        start = _minutes(slot_start)
        end = _minutes(slot_end)
        if start is None or end is None or end <= start:
            invalid_core_data = True
            continue
        slots_by_day[int(day)].append((int(slot_id), start, end))

    next_slot: dict[int, tuple[int, int]] = {}
    for day_slots in slots_by_day.values():
        for current, following in zip(day_slots, day_slots[1:]):
            next_slot[current[0]] = (following[1], following[2])

    for session in session_info.values():
        if not session["double_period"]:
            continue
        following = next_slot.get(session["slot_id"]) if "slot_id" in session else None
        if following is None:
            invalid_core_data = True
            continue
        second_start, second_end = following
        session["end"] = second_end
        # Teaching duration is the sum of the two periods. The end marker
        # includes any gap between periods for compactness calculations.
        session["duration"] += second_end - second_start

    instructors: dict[int, dict[str, Any]] = defaultdict(
        lambda: {"daily": defaultdict(int), "by_day": defaultdict(list), "days": set()}
    )
    group_course_occurrences: dict[
        tuple[int, int, str], list[tuple[int, int]]
    ] = defaultdict(list)
    course_distribution_affected: list[dict[str, Any]] = []
    physical_sessions: list[dict[str, Any]] = []

    for session in session_info.values():
        day = session["day"]
        start = session["start"]
        end = session["end"]
        duration = session["duration"]
        instructor_id = session["instructor_id"]

        if instructor_id is not None:
            instructor = instructors[instructor_id]
            instructor["daily"][day] += duration
            instructor["by_day"][day].append((start, end, duration))
            instructor["days"].add(day)

        absolute_start = day * 1440 + start
        absolute_end = day * 1440 + end
        for group_id in session["groups"]:
            stream_key = (group_id, session["course_id"], session["activity_type"])
            group_course_occurrences[stream_key].append(
                (absolute_start, absolute_end)
            )

        if not session["online"]:
            physical_sessions.append(session)

    # 1. Student Experience: course distribution.
    if invalid_group_data:
        course_distribution = _metric(
            None,
            "incomplete",
            "At least one scheduled session is missing a valid student-group association.",
        )
    elif invalid_core_data:
        course_distribution = _metric(
            None,
            "incomplete",
            "Invalid or incomplete session/time-slot data prevents reliable course-spacing calculations.",
        )
    else:
        stream_scores: list[tuple[float, int]] = []
        overlapping_stream = False
        for (group_id, course_id, activity), occurrences in group_course_occurrences.items():
            try:
                score = _course_distribution_score(occurrences)
            except ValueError:
                overlapping_stream = True
                break
            stream_scores.append((score, group_sizes[group_id]))
            if score < 100.0:
                course_distribution_affected.append(
                    _course_stream_detail(
                        occurrences,
                        group_labels[group_id],
                        course_codes[course_id],
                        activity,
                        score,
                    )
                )

        if overlapping_stream:
            course_distribution_affected = []
            course_distribution = _metric(
                None,
                "incomplete",
                "Repeated sessions for at least one course group overlap; resolve the hard-constraint violation before assessing quality.",
            )
        elif stream_scores:
            total_weight = sum(weight for _, weight in stream_scores)
            score = sum(value * weight for value, weight in stream_scores) / total_weight
            course_distribution = _metric(
                score,
                "complete",
                "Measures the regularity of cyclic weekly gaps between meetings of the same course and activity for each course-specific student group. A single weekly meeting is treated as a recurring weekly occurrence and receives a regularity score of 100. Groups are weighted by student count.",
            )
        else:
            course_distribution = _metric(
                None,
                "not_applicable",
                "No course/activity group has at least two scheduled meetings per week, so spacing regularity cannot be compared.",
            )

    # 2-4. Instructor Experience.
    if invalid_core_data or missing_instructor_data or not instructors:
        reason = (
            "Invalid session/time-slot data prevents instructor metrics."
            if invalid_core_data
            else "At least one scheduled session has no assigned instructor, so instructor metrics would be incomplete."
        )
        instructor_balance = _metric(None, "incomplete", reason)
        instructor_compactness = _metric(None, "incomplete", reason)
        instructor_days = _metric(None, "incomplete", reason)
    else:
        instructor_balance = _metric(
            mean(_balance_score(list(data["daily"].values())) for data in instructors.values()),
            "complete",
            "Calculates 100 / (1 + CV) from each instructor's daily teaching minutes across active teaching days, then averages across instructors.",
        )

        compactness_by_instructor: list[float] = []
        for data in instructors.values():
            daily_scores: list[float] = []
            for daily_sessions in data["by_day"].values():
                teaching_minutes = sum(item[2] for item in daily_sessions)
                schedule_span = max(item[1] for item in daily_sessions) - min(
                    item[0] for item in daily_sessions
                )
                daily_scores.append(
                    100.0 if schedule_span <= 0
                    else _bounded_score(100.0 * teaching_minutes / schedule_span)
                )
            if daily_scores:
                compactness_by_instructor.append(mean(daily_scores))
        instructor_compactness = _metric(
            mean(compactness_by_instructor),
            "complete",
            "Calculates teaching minutes divided by the first-session-to-last-session span for each instructor-day, averages days per instructor, then averages instructors. Free days are not penalized.",
        )

        defined_days = len(slots_by_day)
        if defined_days == 0:
            instructor_days = _metric(
                None,
                "incomplete",
                "No valid defined teaching days are available in the time-slot data.",
            )
        else:
            day_scores = []
            for data in instructors.values():
                active_days = len(data["days"])
                if defined_days <= 1:
                    score = 100.0
                else:
                    score = 100.0 * (defined_days - active_days) / (defined_days - 1)
                day_scores.append(_bounded_score(score))
            instructor_days = _metric(
                mean(day_scores),
                "complete",
                f"Scores each instructor based on active teaching days: 100 for one day and 0 for all {defined_days} defined timetable days; then averages across instructors.",
            )

    # 5. University: room capacity fit.
    if not physical_sessions:
        room_capacity = _metric(
            None,
            "not_applicable",
            "No in-person sessions were scheduled, so room capacity fit does not apply.",
        )
    elif invalid_group_data or invalid_core_data:
        room_capacity = _metric(
            None,
            "incomplete",
            "Missing student-group or session data prevents a reliable room occupancy calculation.",
        )
    elif any(
        item["room_id"] is None or item["capacity"] is None or item["capacity"] <= 0
        for item in physical_sessions
    ):
        room_capacity = _metric(
            None,
            "incomplete",
            "At least one in-person session is missing a valid assigned room or room capacity.",
        )
    elif any(item["student_count"] > item["capacity"] for item in physical_sessions):
        room_capacity = _metric(
            None,
            "incomplete",
            "At least one in-person session exceeds its assigned room capacity; this is a hard-constraint violation, not a quality-score trade-off.",
        )
    else:
        occupied_seat_minutes = sum(
            item["student_count"] * item["duration"] for item in physical_sessions
        )
        available_seat_minutes = sum(
            item["capacity"] * item["duration"] for item in physical_sessions
        )
        room_capacity = _metric(
            100.0 * occupied_seat_minutes / available_seat_minutes
            if available_seat_minutes else 0.0,
            "complete",
            "Compares occupied student seat-minutes with assigned room seat-minutes across in-person sessions. Higher values indicate less unused seating capacity; room-capacity violations must be rejected separately as hard-constraint failures.",
        )

    # 6. University: room-time utilization. This is a proxy because the schema
    # has no per-room availability calendar; all rooms are assumed available
    # during every defined time slot.
    room_count_row = connection.execute("SELECT COUNT(*) FROM rooms").fetchone()
    room_count = int(room_count_row[0] or 0)
    available_minutes_per_room = sum(
        end - start
        for day_slots in slots_by_day.values()
        for _, start, end in day_slots
    )
    if room_count <= 0 or available_minutes_per_room <= 0:
        room_time = _metric(
            None,
            "not_applicable",
            "Room-time utilization requires at least one room and valid defined time slots.",
        )
    else:
        occupied_room_minutes = sum(item["duration"] for item in physical_sessions)
        room_time = _metric(
            100.0 * occupied_room_minutes / (room_count * available_minutes_per_room),
            "complete",
            "Divides occupied physical room-minutes by room count multiplied by all defined slot-minutes. This is an availability proxy: it assumes every room is available during every defined time slot.",
        )

    metric_results = {
        "course_distribution": course_distribution,
        "instructor_daily_workload_balance": instructor_balance,
        "instructor_schedule_compactness": instructor_compactness,
        "instructor_teaching_day_distribution": instructor_days,
        "room_capacity_fit": room_capacity,
        "room_time_utilization": room_time,
    }

    # Invalid core slot/session data makes every metric unreliable.
    if invalid_core_data:
        for key, result in metric_results.items():
            metric_results[key] = _metric(
                None,
                "incomplete",
                "Invalid or incomplete saved session/time-slot data prevents a reliable assessment.",
            )

    overall, categories = _aggregate_categories(metric_results)
    metric_weights = {
        key: round(100.0 / len(metric_keys), 1)
        for metric_keys in STAKEHOLDER_METRICS.values()
        for key in metric_keys
    }
    components = []
    for category, metric_keys in STAKEHOLDER_METRICS.items():
        for key in metric_keys:
            result = metric_results[key]
            components.append(
                {
                    "key": key,
                    "category": category,
                    "label": METRIC_LABELS[key],
                    "score": result["score"],
                    "status": result["status"],
                    "weight": metric_weights[key],
                    "explanation": result["explanation"],
                }
            )

    diagnostics = build_quality_diagnostics(
        components,
        STAKEHOLDER_WEIGHTS,
        overall_score_valid=overall is not None,
    )
    if course_distribution_affected:
        course_distribution_affected.sort(key=lambda item: item["score"])
        for finding in diagnostics["findings"]:
            if finding["key"] == "course_distribution":
                finding["evidence"] = (
                    f"{len(course_distribution_affected)} course/group streams have "
                    "uneven weekly meeting gaps. The listed gap hours repeat cyclically."
                )
                finding["affected"] = course_distribution_affected
                break
    diagnostics["target_score_percent"] = 100.0
    diagnostics["potential_overall_points"] = (
        round(100.0 - overall, 1) if overall is not None else None
    )
    return {
        "score_percent": round(overall, 1) if overall is not None else None,
        "status": "complete" if overall is not None else "incomplete",
        "components": components,
        "stakeholder_categories": categories,
        "stakeholder_weights": STAKEHOLDER_WEIGHTS,
        "diagnostics": diagnostics,
        "weights": metric_weights,
        "assumptions": [
            "Student course distribution is measured per course-specific student group; the database does not identify individual students across different courses. The timetable is treated as a repeating weekly schedule, so a course/activity with one scheduled meeting is scored as one regular weekly recurrence.",
            "Instructor workload balance uses active teaching days only; free days are not included in its balance calculation.",
            "Teaching-day distribution uses the distinct days represented in the defined time-slot table.",
            "Room-time utilization assumes every room is available during every defined time slot because individual room availability is not stored.",
            "Offline lectures taught by Friday-available instructors on Friday or Saturday occupy the following defined time slot as well.",
            "Hard-constraint validation is separate; a quality score is not a feasibility certificate or a guarantee of global optimality.",
        ],
        "description": (
            "A descriptive assessment across student course-group experience, "
            "instructor experience, and university room-resource utilization. "
            "It does not replace hard-constraint validation or prove global optimality."
        ),
    }
