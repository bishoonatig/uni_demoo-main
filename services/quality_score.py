from __future__ import annotations

from collections import defaultdict
from statistics import mean, pstdev
from typing import Any

try:
    from services.timetable_snapshot import (
        FRIDAY,
        MAX_ATTENDANCE_DAYS,
        MAX_DAILY_SESSIONS,
        MIN_DAILY_COURSES,
        SATURDAY,
        day_name,
        format_minutes,
        format_period,
        load_timetable_snapshot,
        room_resource_summary,
        session_label,
        session_period,
    )
    from services.timetable_diagnostics import build_quality_diagnostics
except ImportError:  # supports direct unit tests of the flat files
    from timetable_snapshot import (  # type: ignore[no-redef]
        FRIDAY,
        MAX_ATTENDANCE_DAYS,
        MAX_DAILY_SESSIONS,
        MIN_DAILY_COURSES,
        SATURDAY,
        day_name,
        format_minutes,
        format_period,
        load_timetable_snapshot,
        room_resource_summary,
        session_label,
        session_period,
    )
    from timetable_diagnostics import build_quality_diagnostics  # type: ignore[no-redef]


# ---------------------------------------------------------------------------
# Methodology constants
# ---------------------------------------------------------------------------

STAKEHOLDER_WEIGHTS = {
    "students": 35,
    "instructors": 30,
    "university": 35,
}

# Weights are percentages inside each perspective and sum to 100.
METRIC_WEIGHTS = {
    "students": {
        "course_distribution": 30,
        "student_daily_workload_balance": 30,
        "student_daily_workload_intensity": 20,
        "student_attendance_days": 20,
    },
    "instructors": {
        "instructor_daily_workload_balance": 30,
        "instructor_schedule_compactness": 45,
        "instructor_teaching_day_distribution": 25,
    },
    "university": {
        "room_type_suitability": 100,
    },
}

STAKEHOLDER_METRICS = {
    category: tuple(metric_weights.keys())
    for category, metric_weights in METRIC_WEIGHTS.items()
}

METRIC_LABELS = {
    "course_distribution": "Even Spread of Repeated Classes",
    "student_daily_workload_balance": "Student Daily Class Balance",
    "student_daily_workload_intensity": "Student Daily Class Load",
    "student_attendance_days": "Days on Campus",
    "instructor_daily_workload_balance": "Instructor Daily Teaching Balance",
    "instructor_schedule_compactness": "Fewer Gaps in Instructor Days",
    "instructor_teaching_day_distribution": "Instructor Teaching Days",
    "room_type_suitability": "Suitable Room Type",
}

RATING_BANDS = (
    (85.0, "Excellent"),
    (70.0, "Good"),
    (55.0, "Acceptable"),
    (0.0, "Poor"),
)

WEEK_MINUTES = 7 * 24 * 60
INTENSITY_COMFORT_MINUTES = 300
INTENSITY_ZERO_MINUTES = 540
CAMPUS_DAY_DECAY = 0.85
TEACHING_DAY_PENALTY = 10.0

# How the CP-SAT generation objective relates to each quality metric.
OPTIMIZER_ALIGNMENT = {
    "course_distribution": {
        "level": "direct",
        "objective": "Adds a small penalty when repeated classes of the same course and type are closer together than ideal, so they spread across the week.",
    },
    "student_daily_workload_balance": {
        "level": "direct",
        "objective": "Adds a small penalty when a student group has very different class time on different days.",
    },
    "student_daily_workload_intensity": {
        "level": "direct",
        "objective": "Adds a small penalty when a student group has more than 300 minutes (5 hours) of classes in one day.",
    },
    "student_attendance_days": {
        "level": "partial",
        "objective": "Adds a small penalty for each day a student group has classes. The score counts only days with in-person classes.",
    },
    "instructor_daily_workload_balance": {
        "level": "direct",
        "objective": "Adds a small penalty when an instructor has very different teaching time on different days.",
    },
    "instructor_schedule_compactness": {
        "level": "direct",
        "objective": "Adds a small penalty for free minutes between the first and last class on an instructor's day.",
    },
    "instructor_teaching_day_distribution": {
        "level": "direct",
        "objective": "Adds a small penalty for each day an instructor teaches.",
    },
    "room_type_suitability": {
        "level": "direct",
        "objective": "Adds a small penalty when a section uses a room that is not a SECTION room. Lectures and labs must match their room type by rule. Rooms used and room usage are for information only and are not optimized.",
    },
}

VIOLATION_ORDER = {
    "group_overlap": 0,
    "instructor_overlap": 1,
    "room_overlap": 2,
    "group_daily_limit": 3,
    "instructor_daily_limit": 4,
    "group_attendance_days": 5,
    "group_idle_gap": 6,
    "group_min_daily_courses": 7,
    "friday_not_allowed": 8,
    "seconded_lecture_day": 9,
    "seconded_lecture_two_periods": 10,
    "online_room_assigned": 11,
    "missing_room": 12,
    "room_capacity_exceeded": 13,
    "room_type_mismatch": 14,
}


def _bounded_score(score: float) -> float:
    return max(0.0, min(100.0, score))


def _metric(score: float | None, status: str, explanation: str) -> dict[str, Any]:
    return {
        "score": round(_bounded_score(score), 1) if score is not None else None,
        "status": status,
        "explanation": explanation,
    }


def _rating_for(score: float | None) -> str:
    if score is None:
        return "Not rated"
    for threshold, label in RATING_BANDS:
        if score >= threshold:
            return label
    return "Poor"


def _daily_balance_score(daily_minutes: list[int]) -> float | None:
    """100 / (1 + CV) across active days; None when fewer than two days."""
    values = [value for value in daily_minutes if value > 0]
    if len(values) < 2:
        return None
    average = mean(values)
    if average <= 0:
        return None
    return _bounded_score(100.0 / (1.0 + pstdev(values) / average))


def _intensity_day_score(minutes: int) -> float:
    if minutes <= INTENSITY_COMFORT_MINUTES:
        return 100.0
    if minutes >= INTENSITY_ZERO_MINUTES:
        return 0.0
    span = INTENSITY_ZERO_MINUTES - INTENSITY_COMFORT_MINUTES
    return _bounded_score(
        100.0 * (1.0 - (minutes - INTENSITY_COMFORT_MINUTES) / span)
    )


def _attendance_days_score(days: int) -> float | None:
    if days <= 0:
        return None
    if days == 1:
        return 100.0
    return _bounded_score(100.0 * (CAMPUS_DAY_DECAY ** (days - 1)))


def _teaching_days_score(days: int) -> float:
    return _bounded_score(100.0 - TEACHING_DAY_PENALTY * max(0, days - 1))


def _compactness_day_score(span: int, teaching: int) -> float:
    if span <= 0:
        return 100.0
    return _bounded_score(100.0 * teaching / span)


def _spacing_score(start_minutes: list[int]) -> float | None:
    """Evenness of cyclic weekly gaps between repeated meetings.

    Uses start-to-start gaps. For k >= 2 meetings the ideal gap is W/k and the
    score is 100 * (1 - total_absolute_deviation / maximum_deviation), where
    maximum_deviation is 2 * W * (k - 1) / k. One meeting returns None
    because spacing regularity cannot be measured from a single occurrence.
    """
    ordered = sorted(start_minutes)
    k = len(ordered)
    if k < 2:
        return None
    gaps: list[int] = []
    for index, current in enumerate(ordered):
        if index + 1 < k:
            next_value = ordered[index + 1]
        else:
            next_value = ordered[0] + WEEK_MINUTES
        gap = next_value - current
        if gap < 0:
            gap += WEEK_MINUTES
        gaps.append(gap)
    ideal = WEEK_MINUTES / k
    deviation = sum(abs(gap - ideal) for gap in gaps)
    maximum_deviation = 2.0 * WEEK_MINUTES * (k - 1) / k
    if maximum_deviation <= 0:
        return 100.0
    return _bounded_score(100.0 * (1.0 - deviation / maximum_deviation))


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
    starts = []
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
            f"{day_name(day)} "
            f"{format_minutes(start_minute)}-{format_minutes(end_minute)}"
        )
        starts.append(start)
    start_gaps = []
    k = len(ordered)
    for index in range(k):
        next_start = (
            ordered[index + 1][0] if index + 1 < k else ordered[0][0] + WEEK_MINUTES
        )
        start_gaps.append(round((next_start - ordered[index][0]) / 60.0, 1))
    return {
        "group": group,
        "course": course,
        "activity": activity.title(),
        "score": round(score, 1),
        "meeting_count": k,
        "meetings": meetings,
        "gaps_between_meetings_hours": gaps,
        "start_gaps_between_meetings_hours": start_gaps,
        "ideal_start_gap_hours": round(WEEK_MINUTES / k / 60.0, 1),
    }


def _aggregate_categories(
    metric_results: dict[str, dict[str, Any]],
    metric_weights: dict[str, dict[str, int]] | None = None,
) -> tuple[float | None, dict[str, Any], dict[str, Any]]:
    """Aggregate metrics inside each perspective, then across perspectives.

    Not-applicable metrics are excluded and the remaining metrics in their
    perspective share its weight by their nominal weights. A perspective with
    an incomplete metric or no applicable metric prevents an overall score,
    so missing data never produces a perfect score. Complete measures are
    weighted by their effective share of the area, so the overall score is a
    weighted average of the available measurements.
    """
    metric_weights = metric_weights or METRIC_WEIGHTS
    categories: dict[str, Any] = {}
    category_scores: list[tuple[float, int]] = []
    missing_overall_weight = 0.0

    for category, metric_keys in STAKEHOLDER_METRICS.items():
        weights = metric_weights[category]
        complete = [
            key for key in metric_keys if metric_results[key]["status"] == "complete"
        ]
        incomplete = [
            key for key in metric_keys if metric_results[key]["status"] == "incomplete"
        ]
        not_applicable = [
            key
            for key in metric_keys
            if metric_results[key]["status"] == "not_applicable"
        ]
        missing_metric_weight = sum(
            weights[key] for key in [*incomplete, *not_applicable]
        )
        if incomplete:
            categories[category] = {
                "score": None,
                "status": "incomplete",
                "metrics": list(metric_keys),
                "weight": STAKEHOLDER_WEIGHTS[category],
                "reweighted": False,
                "not_applicable_metrics": not_applicable,
                "missing_weight_percent": round(float(missing_metric_weight), 1),
            }
            continue
        if not complete:
            categories[category] = {
                "score": None,
                "status": "not_applicable",
                "metrics": list(metric_keys),
                "weight": STAKEHOLDER_WEIGHTS[category],
                "reweighted": False,
                "not_applicable_metrics": not_applicable,
                "missing_weight_percent": 100.0,
            }
            continue

        total_weight = sum(weights[key] for key in complete)
        if total_weight <= 0:
            categories[category] = {
                "score": None,
                "status": "incomplete",
                "metrics": list(metric_keys),
                "weight": STAKEHOLDER_WEIGHTS[category],
                "reweighted": False,
                "not_applicable_metrics": not_applicable,
                "missing_weight_percent": 100.0,
            }
            continue
        category_score = sum(
            float(metric_results[key]["score"]) * weights[key] for key in complete
        ) / total_weight
        category_not_applicable_weight = sum(weights[key] for key in not_applicable)
        categories[category] = {
            "score": round(category_score, 1),
            "status": "complete",
            "metrics": list(metric_keys),
            "weight": STAKEHOLDER_WEIGHTS[category],
            "reweighted": len(complete) != len(metric_keys),
            "effective_metric_weights": {
                key: round(100.0 * weights[key] / total_weight, 1)
                for key in complete
            },
            "not_applicable_metrics": not_applicable,
            "missing_weight_percent": round(float(category_not_applicable_weight), 1),
        }
        missing_overall_weight += (
            STAKEHOLDER_WEIGHTS[category] / 100.0
        ) * (category_not_applicable_weight / 100.0)
        category_scores.append((category_score, STAKEHOLDER_WEIGHTS[category]))

    coverage = {
        "unmeasured_weight_percent": round(missing_overall_weight * 100.0, 2),
        "score_ceiling": None,
    }
    if any(
        categories[category]["status"] != "complete"
        for category in STAKEHOLDER_WEIGHTS
    ):
        return None, categories, coverage

    weighted_score = sum(
        score * weight for score, weight in category_scores
    ) / sum(STAKEHOLDER_WEIGHTS.values())
    coverage["score_ceiling"] = 100.0
    return weighted_score, categories, coverage


def _validate_hard_constraints(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Verify every hard scheduling constraint from the saved timetable data."""
    if snapshot["invalid_core_data"]:
        return {
            "valid": None,
            "violation_count": 0,
            "violation_type_count": 0,
            "violations": [],
            "note": "Rule checks need complete class and time-slot data.",
        }

    sessions = [s for s in snapshot["sessions"] if not s["invalid_slot"]]
    cohort_labels = snapshot["cohort_labels"]
    slots_by_day = snapshot["slots_by_day"]
    slot_index_by_day = snapshot["slot_index_by_day"]
    next_slot_by_id = snapshot["next_slot_by_id"]
    violations: dict[str, dict[str, Any]] = {}

    def add(
        code: str,
        title: str,
        description: str,
        recommendation: str,
        affected_item: dict[str, Any],
    ) -> None:
        entry = violations.setdefault(
            code,
            {
                "code": code,
                "title": title,
                "severity": "critical",
                "description": description,
                "recommendation": recommendation,
                "affected": [],
            },
        )
        entry["affected"].append(affected_item)

    def group_label(group_key: tuple[int, int]) -> str:
        return cohort_labels.get(group_key, f"Group {group_key[1]}")

    session_by_id = {s["session_id"]: s for s in sessions}

    # Overlap checks (group cohort, instructor, physical room).
    sessions_by_group_day: dict[tuple[tuple[int, int], int], list[dict[str, Any]]] = defaultdict(list)
    sessions_by_instructor_day: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    sessions_by_room_day: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    for session in sessions:
        for group_key in session["groups"]:
            sessions_by_group_day[(group_key, session["day"])].append(session)
        if session["instructor_id"] is not None:
            sessions_by_instructor_day[(session["instructor_id"], session["day"])].append(session)
        if not session["online"] and session["room_id"] is not None:
            sessions_by_room_day[(session["room_id"], session["day"])].append(session)

    def find_overlap_pairs(items: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        ordered = sorted(items, key=lambda s: (s["start"], s["end"], s["session_id"]))
        pairs = []
        for index, first in enumerate(ordered):
            for second in ordered[index + 1 :]:
                if second["start"] >= first["end"]:
                    break
                if first["start"] < second["end"] and second["start"] < first["end"]:
                    pairs.append((first, second))
        return pairs

    for (group_key, day), items in sessions_by_group_day.items():
        for first, second in find_overlap_pairs(items):
            overlap_start = max(first["start"], second["start"])
            overlap_end = min(first["end"], second["end"])
            add(
                "group_overlap",
                "Two classes at the same time for the same student group",
                "Two classes that share a student group overlap in time. This breaks the no-clash rule for student groups.",
                "Move one of the classes to another period, then check again.",
                {
                    "group": group_label(group_key),
                    "day": day_name(day),
                    "overlap": format_period(overlap_start, overlap_end),
                    "period": f"{session_period(first)} and {session_period(second)}",
                    "sessions": [session_label(first), session_label(second)],
                },
            )
    for (instructor_id, day), items in sessions_by_instructor_day.items():
        for first, second in find_overlap_pairs(items):
            overlap_start = max(first["start"], second["start"])
            overlap_end = min(first["end"], second["end"])
            add(
                "instructor_overlap",
                "Two classes at the same time for the same instructor",
                "Two classes for the same instructor overlap in time. This breaks the no-clash rule for instructors.",
                "Move one of the classes to another period, then check again.",
                {
                    "instructor": first["instructor_name"],
                    "day": day_name(day),
                    "overlap": format_period(overlap_start, overlap_end),
                    "period": f"{session_period(first)} and {session_period(second)}",
                    "sessions": [session_label(first), session_label(second)],
                },
            )
    for (room_id, day), items in sessions_by_room_day.items():
        for first, second in find_overlap_pairs(items):
            overlap_start = max(first["start"], second["start"])
            overlap_end = min(first["end"], second["end"])
            add(
                "room_overlap",
                "Two classes in the same room at the same time",
                "Two in-person classes use the same room at overlapping times. This breaks the no-clash rule for rooms.",
                "Move one of the classes to another room or period, then check again.",
                {
                    "room": first["room_name"] or f"Room {room_id}",
                    "day": day_name(day),
                    "overlap": format_period(overlap_start, overlap_end),
                    "period": f"{session_period(first)} and {session_period(second)}",
                    "sessions": [session_label(first), session_label(second)],
                },
            )

    # Daily session limits and attendance-day limits.
    group_day_sessions: dict[tuple[tuple[int, int], int], set[int]] = defaultdict(set)
    group_days: dict[tuple[int, int], set[int]] = defaultdict(set)
    group_day_slot_ids: dict[tuple[tuple[int, int], int], set[int]] = defaultdict(set)
    group_weekly_courses: dict[tuple[int, int], set[int]] = defaultdict(set)
    group_day_course_counts: dict[tuple[tuple[int, int], int], dict[int, int]] = defaultdict(lambda: defaultdict(int))
    instructor_day_sessions: dict[tuple[int, int], set[int]] = defaultdict(set)
    for session in sessions:
        sid = session["session_id"]
        day = session["day"]
        if session["instructor_id"] is not None:
            instructor_day_sessions[(session["instructor_id"], day)].add(sid)
        for group_key in session["groups"]:
            group_day_sessions[(group_key, day)].add(sid)
            group_days[group_key].add(day)
            group_day_slot_ids[(group_key, day)].update(session["covered_slot_ids"])
            if session["course_id"] is not None:
                group_weekly_courses[group_key].add(session["course_id"])
                group_day_course_counts[(group_key, day)][session["course_id"]] += 1

    for (group_key, day), session_ids in group_day_sessions.items():
        if len(session_ids) > MAX_DAILY_SESSIONS:
            add(
                "group_daily_limit",
                "Student group has too many classes in one day",
                f"A student group has more than {MAX_DAILY_SESSIONS} classes on one day. This breaks the daily limit rule.",
                f"Move classes so the group has at most {MAX_DAILY_SESSIONS} classes on this day.",
                {
                    "group": group_label(group_key),
                    "day": day_name(day),
                    "session_count": len(session_ids),
                    "limit": MAX_DAILY_SESSIONS,
                    "sessions": sorted(session_label(session_by_id[sid]) for sid in session_ids),
                },
            )
    for (instructor_id, day), session_ids in instructor_day_sessions.items():
        if len(session_ids) > MAX_DAILY_SESSIONS:
            sample = session_by_id[next(iter(session_ids))]
            add(
                "instructor_daily_limit",
                "Instructor has too many classes in one day",
                f"An instructor has more than {MAX_DAILY_SESSIONS} classes on one day. This breaks the daily limit rule.",
                f"Move classes so the instructor has at most {MAX_DAILY_SESSIONS} classes on this day.",
                {
                    "instructor": sample["instructor_name"],
                    "day": day_name(day),
                    "session_count": len(session_ids),
                    "limit": MAX_DAILY_SESSIONS,
                    "sessions": sorted(session_label(session_by_id[sid]) for sid in session_ids),
                },
            )
    for group_key, days in group_days.items():
        if len(days) > MAX_ATTENDANCE_DAYS:
            add(
                "group_attendance_days",
                "Student group comes to campus on more than five days",
                f"A student group has classes on {len(days)} different days. This breaks the limit of {MAX_ATTENDANCE_DAYS} days on campus.",
                "Move classes onto days the group already attends, without creating gaps or clashes.",
                {
                    "group": group_label(group_key),
                    "attendance_days": len(days),
                    "limit": MAX_ATTENDANCE_DAYS,
                    "days": [day_name(day) for day in sorted(days)],
                },
            )

    # Student no-gap rule.
    for (group_key, day), slot_ids in group_day_slot_ids.items():
        index_map = slot_index_by_day.get(day, {})
        indices = sorted(
            {index_map[slot_id] for slot_id in slot_ids if slot_id in index_map}
        )
        if not indices:
            continue
        missing_indices = sorted(set(range(indices[0], indices[-1] + 1)) - set(indices))
        if not missing_indices:
            continue
        day_slots = slots_by_day.get(day, [])
        missing_periods = [
            format_period(day_slots[index]["start"], day_slots[index]["end"])
            for index in missing_indices
            if index < len(day_slots)
        ]
        add(
            "group_idle_gap",
            "Student group has free gaps between classes",
            "A student group has an unused period between two classes on the same day. This breaks the no-gap rule.",
            "Move one of the classes so the group's day has no free periods, without breaking other rules.",
            {
                "group": group_label(group_key),
                "day": day_name(day),
                "missing_periods": missing_periods,
                "sessions": sorted(
                    session_label(session_by_id[sid])
                    for sid in group_day_sessions.get((group_key, day), set())
                ),
            },
        )

    # Minimum distinct courses on non-Friday attended days.
    for (group_key, day), session_ids in group_day_sessions.items():
        if day == FRIDAY:
            continue
        if len(group_weekly_courses.get(group_key, set())) < MIN_DAILY_COURSES:
            continue
        courses_today = group_day_course_counts.get((group_key, day), {})
        if len(courses_today) < MIN_DAILY_COURSES:
            codes = sorted(
                {
                    session_by_id[sid]["course_code"]
                    for sid in session_ids
                    if session_by_id[sid]["course_code"]
                }
            )
            add(
                "group_min_daily_courses",
                "Day on campus has fewer than three different courses",
                f"A student group with at least {MIN_DAILY_COURSES} courses per week has fewer than {MIN_DAILY_COURSES} different courses on a day on campus other than Friday. This breaks the minimum course rule.",
                "Move a class from another course into this day, or spread the group's classes differently.",
                {
                    "group": group_label(group_key),
                    "day": day_name(day),
                    "course_count": len(courses_today),
                    "required_courses": MIN_DAILY_COURSES,
                    "courses": codes,
                    "sessions": sorted(session_label(session_by_id[sid]) for sid in session_ids),
                },
            )

    # Day eligibility, seconded lectures, rooms, and online room rules.
    for session in sessions:
        label = session_label(session)
        day = session["day"]
        period = session_period(session)
        if day == FRIDAY and not session["friday_available"]:
            add(
                "friday_not_allowed",
                "Friday class for an instructor who is not Friday-available",
                "A class is scheduled on Friday for an instructor who is not marked as Friday-available.",
                "Move the class to a day other than Friday, or mark the instructor as Friday-available.",
                {
                    "session": label,
                    "instructor": session["instructor_name"],
                    "day": day_name(day),
                    "period": period,
                },
            )
        if session["is_seconded_offline"]:
            if day not in (FRIDAY, SATURDAY):
                add(
                    "seconded_lecture_day",
                    "Seconded in-person lecture outside Friday or Saturday",
                    "An in-person lecture taught by a Friday-available instructor is placed on a day other than Friday or Saturday.",
                    "Place the lecture on Friday or Saturday in two periods in a row.",
                    {
                        "session": label,
                        "instructor": session["instructor_name"],
                        "day": day_name(day),
                        "period": period,
                        "allowed_days": ["Friday", "Saturday"],
                    },
                )
            elif session["slot_id"] not in next_slot_by_id:
                add(
                    "seconded_lecture_two_periods",
                    "Seconded in-person lecture has no second period in a row",
                    "An in-person lecture taught by a Friday-available instructor needs the next period on the same day, but no period follows.",
                    "Place the lecture in a period that has another period after it on the same day.",
                    {
                        "session": label,
                        "instructor": session["instructor_name"],
                        "day": day_name(day),
                        "period": period,
                    },
                )
        if session["online"]:
            if session["room_id"] is not None:
                add(
                    "online_room_assigned",
                    "Online class has a physical room",
                    "An online class has a physical room assigned. Online classes must not use a room.",
                    "Clear the room for this online class.",
                    {
                        "session": label,
                        "room": session["room_name"] or f"Room {session['room_id']}",
                        "day": day_name(day),
                        "period": period,
                    },
                )
            continue
        if (
            session["room_id"] is None
            or session["room_capacity"] is None
            or session["room_capacity"] <= 0
        ):
            add(
                "missing_room",
                "In-person class has no valid room",
                "An in-person class has no valid room or room capacity. A fitting room is required.",
                "Assign a room with enough seats and the right type.",
                {
                    "session": label,
                    "room": session["room_name"] or "Unassigned room",
                    "day": day_name(day),
                    "period": period,
                    "actual_students": session["student_count"],
                },
            )
            continue
        if session["student_count"] > session["room_capacity"]:
            add(
                "room_capacity_exceeded",
                "Room has fewer seats than the class needs",
                "The assigned room has fewer seats than the number of students in the class. This breaks the room capacity rule.",
                "Assign a room with at least as many seats as the class has students.",
                {
                    "session": label,
                    "room": session["room_name"] or f"Room {session['room_id']}",
                    "room_capacity": session["room_capacity"],
                    "actual_students": session["student_count"],
                    "day": day_name(day),
                    "period": period,
                },
            )
        activity = session["activity_type"]
        if (
            session["room_type"] is not None
            and activity not in ("section", None, "unknown")
            and str(session["room_type"]).casefold() != str(activity)
        ):
            add(
                "room_type_mismatch",
                "Room type does not match the class type",
                "A lecture or lab is assigned to a room whose type does not match. Sections may use any room type.",
                "Assign a room that matches the class type (LECTURE for lectures, LAB for labs).",
                {
                    "session": label,
                    "activity": str(activity).title(),
                    "room": session["room_name"] or f"Room {session['room_id']}",
                    "room_type": session["room_type"],
                    "expected_room_type": str(activity).upper(),
                    "day": day_name(day),
                    "period": period,
                },
            )

    violation_list = [
        violations[code]
        for code in sorted(
            violations, key=lambda code: VIOLATION_ORDER.get(code, 99)
        )
    ]
    for violation in violation_list:
        violation["affected_count"] = len(violation["affected"])
    total = sum(violation["affected_count"] for violation in violation_list)
    return {
        "valid": not violation_list,
        "violation_count": total,
        "violation_type_count": len(violation_list),
        "violations": violation_list,
    }


def calculate_timetable_quality(
    connection: Any,
    sessions: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Calculate the redesigned quality assessment for a saved timetable."""
    if not sessions:
        return None

    session_ids = sorted({int(session["session_id"]) for session in sessions})
    snapshot = load_timetable_snapshot(connection, session_ids=session_ids)
    return calculate_quality_from_snapshot(snapshot)


def calculate_quality_from_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Calculate the quality assessment from one normalized snapshot.

    This is pure: it does not read the database. Diagnostics use it to compare
    a timetable before and after a proposed move with the same formulas as the
    saved timetable assessment.
    """
    valid_sessions = [
        session for session in snapshot["sessions"] if not session["invalid_slot"]
    ]
    invalid_core_data = snapshot["invalid_core_data"]
    invalid_group_data = snapshot["invalid_group_data"]
    cohort_labels = snapshot["cohort_labels"]
    cohort_sizes = snapshot["cohort_sizes"]
    slots_by_day = snapshot["slots_by_day"]
    slot_index_by_day = snapshot["slot_index_by_day"]

    def cohort_label(group_key: tuple[int, int]) -> str:
        return cohort_labels.get(group_key, f"Group {group_key[1]}")

    cohort_daily_minutes: dict[tuple[int, int], dict[int, int]] = defaultdict(lambda: defaultdict(int))
    cohort_daily_sessions: dict[tuple[tuple[int, int], int], list[dict[str, Any]]] = defaultdict(list)
    cohort_physical_days: dict[tuple[int, int], set[int]] = defaultdict(set)
    cohort_physical_sessions: dict[tuple[tuple[int, int], int], list[dict[str, Any]]] = defaultdict(list)
    course_streams: dict[tuple[tuple[int, int], int, str], list[dict[str, Any]]] = defaultdict(list)
    instructor_data: dict[int, dict[str, Any]] = defaultdict(
        lambda: {
            "name": "",
            "daily": defaultdict(int),
            "by_day": defaultdict(list),
            "days": set(),
        }
    )
    physical_sessions: list[dict[str, Any]] = []
    unassigned_sessions = 0

    for session in valid_sessions:
        day = session["day"]
        duration = session["duration"]
        if session["instructor_id"] is not None:
            data = instructor_data[session["instructor_id"]]
            data["name"] = session["instructor_name"]
            data["daily"][day] += duration
            data["by_day"][day].append(session)
            data["days"].add(day)
        else:
            unassigned_sessions += 1
        for group_key in session["groups"]:
            cohort_daily_minutes[group_key][day] += duration
            cohort_daily_sessions[(group_key, day)].append(session)
            if not session["online"]:
                cohort_physical_days[group_key].add(day)
                cohort_physical_sessions[(group_key, day)].append(session)
            if session["course_id"] is not None:
                course_streams[
                    (group_key, session["course_id"], session["activity_type"])
                ].append(session)
        if not session["online"]:
            physical_sessions.append(session)

    metric_results: dict[str, dict[str, Any]] = {}
    metric_details: dict[str, dict[str, Any]] = {}

    # 1. Course meeting spacing.
    if invalid_group_data or invalid_core_data:
        metric_results["course_distribution"] = _metric(
            None,
            "incomplete",
            "Class spacing cannot be scored because student group or time-slot data is missing or not valid.",
        )
        metric_details["course_distribution"] = {
            "title": "Cannot check class spacing",
            "evidence": "At least one class is missing valid student group or time-slot data.",
        }
    else:
        stream_scores: list[tuple[float, int]] = []
        affected_streams: list[dict[str, Any]] = []
        single_meeting_streams = 0
        for (group_key, course_id, activity), stream_sessions in course_streams.items():
            if len(stream_sessions) < 2:
                single_meeting_streams += 1
                continue
            starts = sorted(
                session["day"] * 1440 + int(session["start"])
                for session in stream_sessions
            )
            score_value = _spacing_score(starts)
            if score_value is None:
                continue
            weight = max(1, cohort_sizes.get(group_key, 1))
            stream_scores.append((score_value, weight))
            if score_value < 95.0:
                occurrences = sorted(
                    (
                        session["day"] * 1440 + int(session["start"]),
                        session["day"] * 1440 + int(session["end"]),
                    )
                    for session in stream_sessions
                )
                course_code = next(
                    (session["course_code"] for session in stream_sessions if session["course_code"]),
                    str(course_id),
                )
                affected_streams.append(
                    _course_stream_detail(
                        occurrences,
                        cohort_label(group_key),
                        course_code,
                        activity,
                        score_value,
                    )
                )
        if not stream_scores:
            metric_results["course_distribution"] = _metric(
                None,
                "not_applicable",
                "No student group has more than one class of the same course and type in a week, so class spacing cannot be measured. A single weekly class is not scored as perfect spacing.",
            )
            metric_details["course_distribution"] = {
                "title": "Class spacing cannot be measured",
                "evidence": "Every student group has at most one class per week of each course and type.",
                "recommendation": "No spacing change is needed for the current timetable. Repeated classes would be checked automatically.",
            }
        else:
            total_weight = sum(weight for _, weight in stream_scores)
            score_value = (
                sum(value * weight for value, weight in stream_scores) / total_weight
                if total_weight
                else 0.0
            )
            affected_streams.sort(key=lambda item: item["score"])
            metric_results["course_distribution"] = _metric(
                score_value,
                "complete",
                "Measures how evenly each student group's repeated classes of the same course and type are spread across the week. Each repeated class set is scored from 0 to 100 and weighted by the group's student count. A score of 100 means every start-to-start gap equals the ideal gap of one week divided by the number of classes per week. Courses with one class per week are skipped, not scored 100. Sets below 95 are listed.",
            )
            metric_details["course_distribution"] = {
                "title": f"{len(affected_streams)} repeated class set(s) are not spread evenly across the week",
                "what_is_wrong": "Repeated classes of the same course and type for a student group are close together or leave long gaps across the week.",
                "evidence": f"Checked {len(stream_scores)} student group, course, and class type sets with two or more classes per week; {len(affected_streams)} score below 95. {single_meeting_streams} set(s) with one class per week were skipped.",
                "where": "See the affected student groups and classes below.",
                "who_affected": f"{len({item['group'] for item in affected_streams})} student group(s) and their repeated classes.",
                "why_it_happens": "Repeated classes are placed close together or far apart. Spacing is one of several goals the builder balances, along with fewer gaps, room fit, and required rules for student groups.",
                "recommendation": "Where the rules allow, move each listed class toward an even gap across the week. The gap in hours is shown for each item.",
                "affected": affected_streams,
            }

    # 2. Daily student workload balance.
    if invalid_group_data or invalid_core_data:
        metric_results["student_daily_workload_balance"] = _metric(
            None,
            "incomplete",
            "Class balance across days cannot be scored because student group or time-slot data is missing or not valid.",
        )
        metric_details["student_daily_workload_balance"] = {
            "title": "Cannot check daily class balance for students",
            "evidence": "At least one class is missing valid student group or time-slot data.",
        }
    else:
        balance_entries: list[tuple[float, int]] = []
        affected_balances: list[dict[str, Any]] = []
        for group_key, day_map in cohort_daily_minutes.items():
            score_value = _daily_balance_score(list(day_map.values()))
            if score_value is None:
                continue
            weight = max(1, cohort_sizes.get(group_key, 1))
            balance_entries.append((score_value, weight))
            if score_value < 85.0:
                affected_balances.append(
                    {
                        "group": cohort_label(group_key),
                        "score": round(score_value, 1),
                        "active_days": len(day_map),
                        "distribution": [
                            {
                                "day": day_name(day),
                                "teaching_minutes": minutes,
                                "sessions": len(cohort_daily_sessions.get((group_key, day), [])),
                            }
                            for day, minutes in sorted(day_map.items())
                        ],
                    }
                )
        if not balance_entries:
            metric_results["student_daily_workload_balance"] = _metric(
                None,
                "not_applicable",
                "Every student group has classes on at most one day, so balance across days cannot be measured. A single day is not scored as perfect balance.",
            )
            metric_details["student_daily_workload_balance"] = {
                "title": "Student daily class balance cannot be measured",
                "evidence": "Every student group has classes on at most one day.",
                "recommendation": "Balance across days cannot be checked for the current timetable.",
            }
        else:
            total_weight = sum(weight for _, weight in balance_entries)
            score_value = (
                sum(value * weight for value, weight in balance_entries) / total_weight
                if total_weight
                else 0.0
            )
            affected_balances.sort(key=lambda item: item["score"])
            metric_results["student_daily_workload_balance"] = _metric(
                score_value,
                "complete",
                "For each student group with classes on at least two days, compares the class minutes on each day and gives a score from 0 to 100. A group with equal class minutes on every day scores 100. Groups with more students count more. A group with only one day of classes is skipped, not scored 100.",
            )
            metric_details["student_daily_workload_balance"] = {
                "title": f"{len(affected_balances)} student group(s) have uneven daily class loads",
                "what_is_wrong": "Some student groups have much more class time on some days than on others.",
                "evidence": f"Checked {len(balance_entries)} student groups with classes on at least two days; {len(affected_balances)} score below 85.",
                "where": "See the affected student groups and their class time per day below.",
                "who_affected": f"{len(affected_balances)} student group(s).",
                "why_it_happens": "Classes are grouped on some days. Daily limits, the no-gap rule, shared instructors, and room availability limit how classes can move between days.",
                "recommendation": "Move classes from the busiest days to lighter days of the same student group where there is an option with no clashes.",
                "affected": affected_balances,
            }

    # 3. Daily student workload intensity.
    if invalid_group_data or invalid_core_data:
        metric_results["student_daily_workload_intensity"] = _metric(
            None,
            "incomplete",
            "Daily class load cannot be scored because student group or time-slot data is missing or not valid.",
        )
        metric_details["student_daily_workload_intensity"] = {
            "title": "Cannot check daily class load for students",
            "evidence": "At least one class is missing valid student group or time-slot data.",
        }
    else:
        intensity_weighted_sum = 0.0
        intensity_total_weight = 0.0
        intensity_days = 0
        affected_intensity: list[dict[str, Any]] = []
        for group_key, day_map in cohort_daily_minutes.items():
            weight = max(1, cohort_sizes.get(group_key, 1))
            for day, minutes in day_map.items():
                intensity_days += 1
                day_score = _intensity_day_score(minutes)
                intensity_weighted_sum += day_score * weight
                intensity_total_weight += weight
                if minutes > INTENSITY_COMFORT_MINUTES:
                    sessions_today = cohort_daily_sessions.get((group_key, day), [])
                    affected_intensity.append(
                        {
                            "group": cohort_label(group_key),
                            "day": day_name(day),
                            "teaching_minutes": minutes,
                            "day_score": round(day_score, 1),
                            "session_count": len(sessions_today),
                            "sessions": [
                                f"{session_label(session)} {session_period(session)}"
                                for session in sorted(
                                    sessions_today, key=lambda item: item["start"]
                                )
                            ],
                        }
                    )
        if intensity_days == 0 or intensity_total_weight <= 0:
            metric_results["student_daily_workload_intensity"] = _metric(
                None,
                "not_applicable",
                "No student group has scheduled class time, so daily class load cannot be measured.",
            )
            metric_details["student_daily_workload_intensity"] = {
                "title": "Student daily class load cannot be measured",
                "evidence": "No class time was found for any student group on any day.",
            }
        else:
            score_value = intensity_weighted_sum / intensity_total_weight
            affected_intensity.sort(
                key=lambda item: (-item["teaching_minutes"], item["group"])
            )
            metric_results["student_daily_workload_intensity"] = _metric(
                score_value,
                "complete",
                "For each student group and day, the score is 100 up to 300 minutes (5 hours) of classes and falls steadily to 0 at 540 minutes (9 hours). Days are averaged, and groups with more students count more. Class time is measured in minutes, not by the number of classes.",
            )
            metric_details["student_daily_workload_intensity"] = {
                "title": f"{len(affected_intensity)} student group day(s) have more than 5 hours of classes",
                "what_is_wrong": "Some student groups have more than 300 minutes (5 hours) of classes on one day.",
                "evidence": f"{len(affected_intensity)} of {intensity_days} student group days have more than 300 minutes. The score averages all group days and counts groups with more students more.",
                "where": "See the affected student groups, days, and classes below.",
                "who_affected": f"{len({item['group'] for item in affected_intensity})} student group(s).",
                "why_it_happens": "Classes for the same student group are stacked on one day. The daily class limit is one of several goals the builder balances, along with fewer days on campus.",
                "recommendation": "Avoid more than 5 hours of classes for one student group in a day. Move a class to a lighter day where there is an option with no clashes.",
                "affected": affected_intensity,
            }

    # 4. Campus attendance days.
    if invalid_group_data or invalid_core_data:
        metric_results["student_attendance_days"] = _metric(
            None,
            "incomplete",
            "Days on campus cannot be scored because student group or time-slot data is missing or not valid.",
        )
        metric_details["student_attendance_days"] = {
            "title": "Cannot check days on campus",
            "evidence": "At least one class is missing valid student group or time-slot data.",
        }
    else:
        attendance_entries: list[tuple[float, int]] = []
        affected_attendance: list[dict[str, Any]] = []
        cohorts_with_physical = 0
        for group_key, days_set in cohort_physical_days.items():
            if not days_set:
                continue
            cohorts_with_physical += 1
            days_count = len(days_set)
            score_value = _attendance_days_score(days_count)
            if score_value is None:
                continue
            weight = max(1, cohort_sizes.get(group_key, 1))
            attendance_entries.append((score_value, weight))
            if days_count >= 3:
                affected_attendance.append(
                    {
                        "group": cohort_label(group_key),
                        "campus_days": days_count,
                        "score": round(score_value, 1),
                        "days": [
                            {
                                "day": day_name(day),
                                "physical_sessions": len(
                                    cohort_physical_sessions.get((group_key, day), [])
                                ),
                                "teaching_minutes": sum(
                                    session["duration"]
                                    for session in cohort_physical_sessions.get(
                                        (group_key, day), []
                                    )
                                ),
                            }
                            for day in sorted(days_set)
                        ],
                    }
                )
        if not attendance_entries:
            metric_results["student_attendance_days"] = _metric(
                None,
                "not_applicable",
                "No in-person classes are scheduled, so days on campus cannot be checked.",
            )
            metric_details["student_attendance_days"] = {
                "title": "Days on campus cannot be measured",
                "evidence": "The timetable has no in-person classes.",
            }
        else:
            total_weight = sum(weight for _, weight in attendance_entries)
            score_value = (
                sum(value * weight for value, weight in attendance_entries) / total_weight
                if total_weight
                else 0.0
            )
            affected_attendance.sort(
                key=lambda item: (-item["campus_days"], item["score"], item["group"])
            )
            metric_results["student_attendance_days"] = _metric(
                score_value,
                "complete",
                "Scores days on campus with the formula 100 × 0.85^(days−1): one day on campus is 100, two are 85, three are 72.2, and five are 52.2. Only days with at least one in-person class count. Groups with more students count more. Days with only online classes do not count as days on campus. Groups with only online classes are skipped.",
            )
            metric_details["student_attendance_days"] = {
                "title": f"{len(affected_attendance)} student group(s) come to campus on three or more days",
                "what_is_wrong": "Some student groups must come to campus on three or more days for in-person classes.",
                "evidence": f"Checked {cohorts_with_physical} student group(s) with in-person classes; {len(affected_attendance)} come to campus on three or more days.",
                "where": "See the affected student groups and their days on campus below.",
                "who_affected": f"{len(affected_attendance)} student group(s).",
                "why_it_happens": "In-person classes are spread over several days because of daily limits, the no-gap rule, instructor availability, and room availability.",
                "recommendation": "Where the rules allow, group in-person classes onto fewer days and keep online classes flexible.",
                "affected": affected_attendance,
            }

    # 5-7. Instructor experience.
    if invalid_core_data:
        for key in (
            "instructor_daily_workload_balance",
            "instructor_schedule_compactness",
            "instructor_teaching_day_distribution",
        ):
            metric_results[key] = _metric(
                None,
                "incomplete",
                "Instructor scores cannot be checked because class or time-slot data is missing or not valid.",
            )
            metric_details[key] = {
                "title": "Cannot check instructor scores",
                "evidence": "At least one class has missing or invalid time-slot data.",
            }
    elif not instructor_data:
        reason = "No scheduled class has an instructor, so the instructor area cannot be checked."
        for key in (
            "instructor_daily_workload_balance",
            "instructor_schedule_compactness",
            "instructor_teaching_day_distribution",
        ):
            metric_results[key] = _metric(None, "not_applicable", reason)
            metric_details[key] = {
                "title": "Instructor scores cannot be measured",
                "evidence": "No scheduled class has an assigned instructor.",
            }
    else:
        unassigned_note = (
            f" {unassigned_sessions} class(es) have no instructor and are not included in the instructor scores."
            if unassigned_sessions
            else ""
        )

        # 5. Instructor daily workload balance.
        instructor_balance_entries: list[float] = []
        affected_instructor_balances: list[dict[str, Any]] = []
        for instructor_id, data in instructor_data.items():
            score_value = _daily_balance_score(list(data["daily"].values()))
            if score_value is None:
                continue
            instructor_balance_entries.append(score_value)
            if score_value < 85.0:
                affected_instructor_balances.append(
                    {
                        "instructor": data["name"],
                        "score": round(score_value, 1),
                        "total_teaching_minutes": sum(data["daily"].values()),
                        "active_days": len(data["daily"]),
                        "distribution": [
                            {
                                "day": day_name(day),
                                "teaching_minutes": minutes,
                                "sessions": len(data["by_day"].get(day, [])),
                            }
                            for day, minutes in sorted(data["daily"].items())
                        ],
                    }
                )
        if not instructor_balance_entries:
            metric_results["instructor_daily_workload_balance"] = _metric(
                None,
                "not_applicable",
                "No instructor teaches on more than one day, so balance across days cannot be measured. A single teaching day is not scored as perfect balance." + unassigned_note,
            )
            metric_details["instructor_daily_workload_balance"] = {
                "title": "Instructor daily teaching balance cannot be measured",
                "evidence": "Every instructor with classes teaches on at most one day.",
            }
        else:
            affected_instructor_balances.sort(key=lambda item: item["score"])
            metric_results["instructor_daily_workload_balance"] = _metric(
                mean(instructor_balance_entries),
                "complete",
                "For each instructor who teaches on at least two days, compares teaching minutes on each day and gives a score from 0 to 100. An instructor with equal teaching minutes every day scores 100. Scores are averaged across instructors. An instructor with only one teaching day is skipped, not scored 100." + unassigned_note,
            )
            metric_details["instructor_daily_workload_balance"] = {
                "title": f"{len(affected_instructor_balances)} instructor(s) have uneven daily teaching loads",
                "what_is_wrong": "Some instructors have much more teaching time on some days than on others.",
                "evidence": f"Checked {len(instructor_balance_entries)} instructor(s) with at least two teaching days; {len(affected_instructor_balances)} score below 85." + unassigned_note,
                "where": "See the affected instructors and their daily teaching time below.",
                "who_affected": f"{len(affected_instructor_balances)} instructor(s) and their students.",
                "why_it_happens": "Instructor classes are grouped on some days. Availability, clashes with other classes, and student group daily rules limit how classes can move.",
                "recommendation": "Spread teaching time more evenly across each instructor's teaching days where there is an option with no clashes.",
                "affected": affected_instructor_balances,
            }

        # 6. Instructor schedule compactness.
        compactness_instructors: list[float] = []
        affected_compactness: list[dict[str, Any]] = []
        qualifying_instructor_days = 0
        for instructor_id, data in instructor_data.items():
            daily_scores: list[float] = []
            for day, day_sessions in data["by_day"].items():
                if len(day_sessions) < 2:
                    continue
                qualifying_instructor_days += 1
                teaching_minutes = sum(session["duration"] for session in day_sessions)
                span_start = min(session["window"][0] for session in day_sessions)
                span_end = max(session["window"][1] for session in day_sessions)
                span = span_end - span_start
                idle = max(0, span - teaching_minutes)
                day_score = _compactness_day_score(span, teaching_minutes)
                daily_scores.append(day_score)
                if idle > 0:
                    occupied_slot_ids: set[int] = set()
                    for session in day_sessions:
                        occupied_slot_ids.update(session["covered_slot_ids"])
                    index_map = slot_index_by_day.get(day, {})
                    indices = sorted(
                        {
                            index_map[slot_id]
                            for slot_id in occupied_slot_ids
                            if slot_id in index_map
                        }
                    )
                    missing_indices = (
                        sorted(set(range(indices[0], indices[-1] + 1)) - set(indices))
                        if indices
                        else []
                    )
                    day_slots = slots_by_day.get(day, [])
                    idle_periods = [
                        format_period(day_slots[index]["start"], day_slots[index]["end"])
                        for index in missing_indices
                        if index < len(day_slots)
                    ]
                    affected_compactness.append(
                        {
                            "instructor": data["name"],
                            "day": day_name(day),
                            "compactness_score": round(day_score, 1),
                            "teaching_minutes": teaching_minutes,
                            "day_span_minutes": span,
                            "idle_gap_minutes": idle,
                            "idle_periods": idle_periods,
                            "sessions": [
                                {
                                    "session": session_label(session),
                                    "course": session["course_code"],
                                    "activity": session["activity_type"].title(),
                                    "period": session_period(session),
                                }
                                for session in sorted(
                                    day_sessions, key=lambda item: item["window"][0]
                                )
                            ],
                        }
                    )
            if daily_scores:
                compactness_instructors.append(mean(daily_scores))
        if not compactness_instructors:
            metric_results["instructor_schedule_compactness"] = _metric(
                None,
                "not_applicable",
                "No instructor teaches two or more classes on the same day, so free gaps cannot occur." + unassigned_note,
            )
            metric_details["instructor_schedule_compactness"] = {
                "title": "Fewer gaps in instructor days cannot be measured",
                "evidence": "Every instructor teaches at most one class per day.",
            }
        else:
            affected_compactness.sort(
                key=lambda item: (-item["idle_gap_minutes"], item["instructor"])
            )
            metric_results["instructor_schedule_compactness"] = _metric(
                mean(compactness_instructors),
                "complete",
                "For each instructor day with at least two classes, the score is 100 × teaching minutes ÷ time from the first class start to the last class end. An instructor's score averages their scored days, and scores are then averaged across instructors. Days with one class and days with no classes are not penalized." + unassigned_note,
            )
            metric_details["instructor_schedule_compactness"] = {
                "title": f"{len(affected_compactness)} instructor day(s) have free gaps",
                "what_is_wrong": "Some instructor days have free periods between the first and last class.",
                "evidence": f"Checked {qualifying_instructor_days} instructor day(s) with at least two classes; {len(affected_compactness)} have free gaps.",
                "where": "See the affected instructor days, free periods, and classes below.",
                "who_affected": f"{len({item['instructor'] for item in affected_compactness})} instructor(s).",
                "why_it_happens": "Classes on the listed days have unused periods between them. Shared student groups, instructor limits, and room availability can limit how close they can be.",
                "recommendation": "Review each listed instructor day and, where the rules allow, move classes into the free periods shown.",
                "affected": affected_compactness,
            }

        # 7. Instructor teaching-day load.
        teaching_day_scores: list[float] = []
        affected_teaching_days: list[dict[str, Any]] = []
        for instructor_id, data in instructor_data.items():
            days_count = len(data["days"])
            if days_count <= 0:
                continue
            score_value = _teaching_days_score(days_count)
            teaching_day_scores.append(score_value)
            if days_count >= 4:
                affected_teaching_days.append(
                    {
                        "instructor": data["name"],
                        "active_days": days_count,
                        "score": round(score_value, 1),
                        "total_teaching_minutes": sum(data["daily"].values()),
                        "teaching_days": [
                            {
                                "day": day_name(day),
                                "teaching_minutes": minutes,
                                "sessions": len(data["by_day"].get(day, [])),
                            }
                            for day, minutes in sorted(data["daily"].items())
                        ],
                    }
                )
        if not teaching_day_scores:
            metric_results["instructor_teaching_day_distribution"] = _metric(
                None,
                "not_applicable",
                "No scheduled class has an instructor, so teaching days cannot be measured.",
            )
            metric_details["instructor_teaching_day_distribution"] = {
                "title": "Instructor teaching days cannot be measured",
                "evidence": "No classes with an assigned instructor were found.",
            }
        else:
            affected_teaching_days.sort(
                key=lambda item: (-item["active_days"], item["score"], item["instructor"])
            )
            metric_results["instructor_teaching_day_distribution"] = _metric(
                mean(teaching_day_scores),
                "complete",
                "Gives each instructor 100 − 10 × (teaching days − 1), with a minimum of 0: one day = 100, three days = 80, five days = 60, seven days = 40. Scores are then averaged across instructors." + unassigned_note,
            )
            metric_details["instructor_teaching_day_distribution"] = {
                "title": f"{len(affected_teaching_days)} instructor(s) teach on four or more days",
                "what_is_wrong": "Some instructors teach on four or more different days.",
                "evidence": f"Checked {len(teaching_day_scores)} instructor(s) with classes; {len(affected_teaching_days)} teach on four or more days." + unassigned_note,
                "where": "See the affected instructors and their teaching days below.",
                "who_affected": f"{len(affected_teaching_days)} instructor(s).",
                "why_it_happens": "The instructor's classes are spread over several days. Availability, shared student group timetables, and the daily class limit limit how much they can be combined.",
                "recommendation": "Where availability and student group rules allow, group each instructor's classes onto fewer teaching days.",
                "affected": affected_teaching_days,
            }

    # 8. Room type suitability.
    room_type_affected: list[dict[str, Any]] = []
    if not physical_sessions:
        metric_results["room_type_suitability"] = _metric(
            None,
            "not_applicable",
            "No in-person classes were scheduled, so room type match does not apply.",
        )
        metric_details["room_type_suitability"] = {
            "title": "Room suitability cannot be measured",
            "evidence": "The timetable has no in-person classes.",
        }
    elif invalid_core_data:
        metric_results["room_type_suitability"] = _metric(
            None,
            "incomplete",
            "Room type match cannot be checked because class or time-slot data is missing or not valid.",
        )
        metric_details["room_type_suitability"] = {
            "title": "Cannot check room type match",
            "evidence": "At least one class has invalid time-slot data.",
        }
    elif any(
        session["room_id"] is None or session["room_type"] is None
        for session in physical_sessions
    ):
        metric_results["room_type_suitability"] = _metric(
            None,
            "incomplete",
            "At least one in-person class has no valid room or room type.",
        )
        metric_details["room_type_suitability"] = {
            "title": "Cannot check room type match",
            "evidence": "At least one in-person class has no valid room or room type.",
        }
    else:
        total_minutes = 0
        matched_minutes = 0
        for session in physical_sessions:
            activity = session["activity_type"]
            if activity not in ("lecture", "section", "lab"):
                continue
            total_minutes += session["duration"]
            if str(session["room_type"]).casefold() == activity:
                matched_minutes += session["duration"]
            else:
                room_type_affected.append(
                    {
                        "session": session_label(session),
                        "course": session["course_code"],
                        "activity": activity.title(),
                        "room": session["room_name"] or "Unassigned room",
                        "room_type": session["room_type"],
                        "expected_room_type": activity.upper(),
                        "day": day_name(session["day"]),
                        "period": session_period(session),
                    }
                )
        if total_minutes <= 0:
            metric_results["room_type_suitability"] = _metric(
                None,
                "not_applicable",
                "No in-person class has a known class type, so room type match cannot be measured.",
            )
            metric_details["room_type_suitability"] = {
                "title": "Room suitability cannot be measured",
                "evidence": "No in-person class has a known lecture, section, or lab type.",
            }
        else:
            score_value = 100.0 * matched_minutes / total_minutes
            room_type_affected.sort(
                key=lambda item: (item["activity"], item["room_type"], item["session"])
            )
            metric_results["room_type_suitability"] = _metric(
                score_value,
                "complete",
                "Share of in-person class minutes with a known class type (lecture, section, or lab) placed in the preferred room type: lecture→LECTURE, lab→LAB, section→SECTION. Longer classes count more. Required rules require LECTURE and LAB rooms for lectures and labs. Sections may use any room type, but a SECTION room is preferred. Classes with an unknown class type are skipped. Room use and room usage are not part of this score.",
            )
            metric_details["room_type_suitability"] = {
                "title": f"{len(room_type_affected)} in-person class(es) are not in the preferred room type",
                "what_is_wrong": "Some in-person classes use a room type other than the preferred type for their class.",
                "evidence": f"{score_value:.1f}% of in-person class minutes use the preferred room type (lecture→LECTURE, lab→LAB, section→SECTION); {len(room_type_affected)} class(es) differ.",
                "where": "See the affected classes, rooms, and preferred room types below.",
                "who_affected": "The students in the affected classes and the rooms they use.",
                "why_it_happens": "Sections may use any room type, and matching every class to its preferred room type is one of several goals the builder balances. Room availability and other goals can put sections in other room types. A lecture or lab in the wrong room type is also a required-rule violation.",
                "recommendation": "Prefer SECTION rooms for sections, LECTURE rooms for lectures, and LAB rooms for labs when a matching room is free.",
                "affected": room_type_affected,
            }

    # Rooms used and room usage are descriptive, not scored.
    resource_indicators = room_resource_summary(snapshot)

    if invalid_core_data:
        for key in metric_results:
            metric_results[key] = _metric(
                None,
                "incomplete",
                "Saved class or time-slot data is missing or not valid, so a reliable check is not possible.",
            )

    overall, categories, coverage_info = _aggregate_categories(
        metric_results, METRIC_WEIGHTS
    )
    feasibility = _validate_hard_constraints(snapshot)
    status = "complete"
    if invalid_core_data:
        status = "incomplete"
    elif feasibility["valid"] is False:
        status = "infeasible"
        overall = None
    elif overall is None:
        status = "incomplete"
    rating = _rating_for(overall) if status == "complete" else "Not rated"

    components: list[dict[str, Any]] = []
    for category, metric_keys in STAKEHOLDER_METRICS.items():
        category_info = categories.get(category, {})
        effective_weights = category_info.get("effective_metric_weights") or {}
        for key in metric_keys:
            result = metric_results[key]
            component = {
                "key": key,
                "category": category,
                "label": METRIC_LABELS[key],
                "score": result["score"],
                "status": result["status"],
                "weight": METRIC_WEIGHTS[category][key],
                "effective_weight": effective_weights.get(key, 0.0),
                "explanation": result["explanation"],
                "affected_count": len(metric_details.get(key, {}).get("affected", []) or []),
            }
            components.append(component)

    diagnostics = build_quality_diagnostics(
        components,
        STAKEHOLDER_WEIGHTS,
        overall_score_valid=overall is not None,
        metric_details=metric_details,
    )
    diagnostics["target_score_percent"] = 100.0
    diagnostics["potential_overall_points"] = (
        round(100.0 - overall, 1) if overall is not None else None
    )

    assumptions = [
        "A student group is identified by academic term plus group number, the same way the timetable builder groups students across courses. The database does not store individual student enrollments.",
        "Student class minutes include online and in-person classes. Days on campus count only days with at least one in-person class.",
        "A course with only one class per week is skipped in class spacing rather than scored 100. A student group or instructor with only one active day is skipped in balance across days rather than scored 100.",
        "Instructor scores cover instructors with classes only. Instructor availability is limited to the stored Friday-available flag. Preferred teaching days and campus locations are not stored, so travel between locations cannot be checked.",
        "In-person lectures taught by Friday-available instructors on Friday or Saturday also use the next period on that day. Online lectures do not use a second period.",
        "Room capacity and room fit are required rules only. Capacity is checked in the rule check and is not part of the quality score, quality checks, or quality suggestions.",
        "Room type suitability treats a SECTION room as the preferred type for sections, although the required rule allows sections in any room type. A lecture or lab in the wrong room type is also a rule violation. Room type suitability counts in-person class minutes with a known class type and weighs longer classes more.",
        "Rooms used and room usage are for information only. They do not change the quality score, and using more rooms is not treated as a weakness. Room usage is occupied room minutes divided by all available rooms multiplied by all defined weekly period minutes. Unused room time is not automatically a scheduling problem. Room suitability and room usage measure different things.",
        "A room move is suggested only when a move in the same period puts a class in its preferred room type, keeps student and instructor timetables the same, meets room capacity, and passes the rule check. It is not suggested to raise room usage. Room calendars are not stored, so room usage assumes every room is free in every defined period.",
        "The rule check looks at clashes, room fit and type, daily class limits, limits on days on campus, the student no-gap rule, the minimum daily course rule, Friday eligibility, the two-period rule for seconded lectures, and the online room rule. Rule violations hide the overall score. They are never traded for quality points.",
        "A quality measure that does not apply is skipped and the other measures in its area share its weight by their nominal weights. The overall score is the weighted average of the completed areas using those effective shares. If a quality measure cannot be checked because data is missing or not valid, the overall score is not shown.",
        "The quality score describes the saved timetable. It does not prove that the timetable is valid or that no better timetable exists. Scheduling rules are checked separately from quality.",
    ]
    if unassigned_sessions:
        assumptions.append(
            f"{unassigned_sessions} scheduled class(es) have no instructor and are not included in the instructor scores."
        )
    assumptions.extend(snapshot["data_issues"])

    methodology = {
        "version": "4.1",
        "perspective_weights": STAKEHOLDER_WEIGHTS,
        "metric_weights": METRIC_WEIGHTS,
        "rating_bands": [
            {"min_score": threshold, "label": label}
            for threshold, label in RATING_BANDS
        ],
        "thresholds": {
            "student_comfort_daily_minutes": INTENSITY_COMFORT_MINUTES,
            "student_zero_intensity_daily_minutes": INTENSITY_ZERO_MINUTES,
            "campus_day_decay_per_extra_day": CAMPUS_DAY_DECAY,
            "instructor_teaching_day_penalty": TEACHING_DAY_PENALTY,
            "quality_finding_threshold": 95.0,
        },
        "optimizer_alignment": OPTIMIZER_ALIGNMENT,
        "descriptive_indicators": {
            "room_coverage": {
                "scored": False,
                "why": "Counts how many available rooms have at least one scheduled class. It is not scored. Using all rooms can be fine when it gives students and instructors better timetables.",
            },
            "room_time_utilization": {
                "scored": False,
                "why": "Occupied room minutes divided by all rooms multiplied by all defined weekly period minutes. It is shown for information only. Unused room time is not automatically a scheduling problem.",
            },
            "avoidable_resource_fragmentation": {
                "scored": False,
                "diagnosis": "Legacy key. Shown only when a move in the same period puts a class in its preferred room type, keeps student and instructor timetables the same, meets room capacity, and passes the required rules. It is not based on room usage.",
            },
        },
        "coverage": coverage_info,
    }

    return {
        "score_percent": round(overall, 1) if overall is not None else None,
        "status": status,
        "rating": rating,
        "feasibility": feasibility,
        "resource_indicators": resource_indicators,
        "data_issues": snapshot["data_issues"],
        "components": components,
        "stakeholder_categories": categories,
        "stakeholder_weights": STAKEHOLDER_WEIGHTS,
        "diagnostics": diagnostics,
        "weights": METRIC_WEIGHTS,
        "methodology": methodology,
        "assumptions": assumptions,
        "description": (
            "A quality score across student experience (35%), instructor "
            "experience (30%), and room suitability (35%). Each "
            "area has weighted quality measures scored from 0 to 100. Rooms used and "
            "room usage are shown separately for information and do not change the score. "
            "Room suitability measures whether classes are assigned to suitable room types. "
            "It does not measure how frequently rooms are used or how much room time is "
            "occupied. Scheduling rules are checked separately, and the score is hidden "
            "when a rule is broken. The score does not prove that the timetable is valid "
            "or that no better timetable exists."
        ),
    }
