from __future__ import annotations

from collections import Counter, defaultdict
from datetime import time
from statistics import mean, pstdev
from typing import Any


DAY_NAMES = {
    1: "Monday",
    2: "Tuesday",
    3: "Wednesday",
    4: "Thursday",
    5: "Friday",
    6: "Saturday",
    7: "Sunday",
}
FRIDAY = 5
SATURDAY = 6
MAX_DAILY_SESSIONS = 4
MIN_DAILY_COURSES = 3
MAX_ATTENDANCE_DAYS = 5


def _minutes(value: time | str | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = time.fromisoformat(value)
    return value.hour * 60 + value.minute


def _format_minutes(value: int) -> str:
    minute_of_day = value % 1440
    return f"{minute_of_day // 60:02d}:{minute_of_day % 60:02d}"


def _overlaps(first: tuple[int, int], second: tuple[int, int]) -> bool:
    return first[0] < second[1] and second[0] < first[1]


def _balance_score(counts: list[int]) -> float:
    if len(counts) <= 1:
        return 100.0
    average = mean(counts)
    if average <= 0:
        return 100.0
    return 100.0 / (1.0 + pstdev(counts) / average)


def _room_fits(room: dict[str, Any], session: dict[str, Any]) -> bool:
    room_type = room["room_type"]
    activity_type = session["activity_type"]
    return (
        int(room["capacity"] or 0) >= int(session["student_count"])
        and (
            room_type is None
            or activity_type is None
            or str(room_type).casefold() == str(activity_type).casefold()
        )
    )


def _session_window(
    session: dict[str, Any],
    slot: dict[str, Any],
    next_slot_by_id: dict[int, dict[str, Any]],
) -> tuple[int, tuple[int, int]] | None:
    start = _minutes(slot["start_time"])
    end = _minutes(slot["end_time"])
    if start is None or end is None:
        return None
    if session["is_biweekly"]:
        following = next_slot_by_id.get(int(slot["id"]))
        if following is None:
            return None
        following_end = _minutes(following["end_time"])
        if following_end is None:
            return None
        end = following_end
    return int(slot["day_of_week"]), (start, end)


def _eligible_slot(
    session: dict[str, Any],
    slot: dict[str, Any],
    next_slot_by_id: dict[int, dict[str, Any]],
) -> bool:
    day = int(slot["day_of_week"])
    if session["is_biweekly"]:
        return day in (FRIDAY, SATURDAY) and int(slot["id"]) in next_slot_by_id
    if day == FRIDAY and not session["friday_available"]:
        return False
    return True


def analyze_timetable_bottlenecks(connection: Any) -> dict[str, Any]:
    """Find observable quality weaknesses and direct resource bottlenecks.

    This is a post-generation diagnostic. It does not alter the timetable or
    prove global optimality. Candidate periods are checked for direct group,
    instructor, and room conflicts; daily-shape rules are not re-solved here.
    """
    rows = connection.execute(
        """
        SELECT ts.id, ts.offering_id, ts.academic_term_id,
               ts.activity_type, ts.session_number, ts.room_id,
               room.name, room.capacity, room.room_type,
               ts.is_online, ts.time_slot_id,
               slot.day_of_week, slot.start_time, slot.end_time,
               ts.instructor_id, instructor.name,
               COALESCE(instructor.friday_available, FALSE),
               course.code,
               student_group.academic_term_id,
               academic_term.name,
               student_group.group_number,
               student_group.student_count
        FROM timetable_sessions ts
        JOIN course_offerings offering ON offering.id = ts.offering_id
        JOIN courses course ON course.id = offering.course_id
        JOIN time_slots slot ON slot.id = ts.time_slot_id
        LEFT JOIN rooms room ON room.id = ts.room_id
        LEFT JOIN instructors instructor ON instructor.id = ts.instructor_id
        LEFT JOIN session_groups session_group
            ON session_group.session_id = ts.id
           AND session_group.time_slot_id = ts.time_slot_id
        LEFT JOIN student_groups student_group
            ON student_group.id = session_group.group_id
        LEFT JOIN academic_terms academic_term
            ON academic_term.id = student_group.academic_term_id
        ORDER BY ts.id, student_group.id
        """
    ).fetchall()

    room_rows = connection.execute(
        "SELECT id, name, capacity, room_type FROM rooms ORDER BY capacity, id"
    ).fetchall()
    slot_rows = connection.execute(
        """
        SELECT id, day_of_week, start_time, end_time
        FROM time_slots
        ORDER BY day_of_week, start_time
        """
    ).fetchall()

    rooms = [
        {
            "id": int(row[0]),
            "name": str(row[1]),
            "capacity": int(row[2]),
            "room_type": row[3],
        }
        for row in room_rows
    ]
    slots = [
        {
            "id": int(row[0]),
            "day_of_week": int(row[1]),
            "start_time": row[2],
            "end_time": row[3],
        }
        for row in slot_rows
    ]
    slots_by_day: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for slot in slots:
        slots_by_day[slot["day_of_week"]].append(slot)
    next_slot_by_id: dict[int, dict[str, Any]] = {}
    for day_slots in slots_by_day.values():
        for first, second in zip(day_slots, day_slots[1:]):
            next_slot_by_id[first["id"]] = second
    slot_index_by_day = {
        day: {slot["id"]: index for index, slot in enumerate(day_slots)}
        for day, day_slots in slots_by_day.items()
    }
    slot_minutes_by_id = {
        slot["id"]: max(
            0,
            int(_minutes(slot["end_time"]) or 0)
            - int(_minutes(slot["start_time"]) or 0),
        )
        for slot in slots
    }

    sessions: dict[int, dict[str, Any]] = {}
    group_day_counts: dict[tuple[int, int], Counter[int]] = defaultdict(Counter)
    group_days: dict[tuple[int, int], set[int]] = defaultdict(set)
    group_labels: dict[tuple[int, int], str] = {}
    instructor_day_counts: dict[int, Counter[int]] = defaultdict(Counter)
    instructor_day_minutes: dict[int, Counter[int]] = defaultdict(Counter)
    instructor_day_sessions: dict[int, dict[int, list[dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    instructor_names: dict[int, str] = {}
    group_course_day_counts: dict[tuple[tuple[int, int], int], Counter[str]] = defaultdict(Counter)
    group_day_slot_ids: dict[tuple[tuple[int, int], int], set[int]] = defaultdict(set)
    group_weekly_courses: dict[tuple[int, int], set[str]] = defaultdict(set)

    for row in rows:
        (
            session_id, offering_id, term_id, activity_type, session_number,
            room_id, room_name, room_capacity, room_type, is_online,
            slot_id, day, start_time, end_time, instructor_id, instructor_name,
            friday_available, course_code, group_term_id, group_term_name,
            group_number, student_count,
        ) = row
        sid = int(session_id)
        session = sessions.setdefault(
            sid,
            {
                "session_id": sid,
                "offering_id": int(offering_id),
                "term_id": int(term_id),
                "activity_type": str(activity_type).lower(),
                "session_number": int(session_number),
                "room_id": int(room_id) if room_id is not None else None,
                "room_name": room_name,
                "room_capacity": int(room_capacity) if room_capacity is not None else None,
                "room_type": room_type,
                "is_online": bool(is_online),
                "slot_id": int(slot_id),
                "day": int(day),
                "start_time": start_time,
                "end_time": end_time,
                "instructor_id": int(instructor_id) if instructor_id is not None else None,
                "instructor_name": instructor_name or "Unassigned instructor",
                "friday_available": bool(friday_available),
                "is_biweekly": (
                    str(activity_type).upper() == "LECTURE"
                    and not bool(is_online)
                    and bool(friday_available)
                ),
                "course_code": str(course_code),
                "student_count": 0,
                "groups": set(),
            },
        )
        if group_term_id is not None and group_number is not None:
            logical_group = (int(group_term_id), int(group_number))
            session["groups"].add(logical_group)
            session["student_count"] += int(student_count or 0)
            group_day_counts[logical_group][int(day)] += 1
            group_days[logical_group].add(int(day))
            group_labels[logical_group] = (
                f"Group {int(group_number)} (term {group_term_name or 'Unknown term'})"
            )

    # Session occupancy windows are also used to explain blocked alternatives.
    for session in sessions.values():
        slot = next((item for item in slots if item["id"] == session["slot_id"]), None)
        window = _session_window(session, slot, next_slot_by_id) if slot else None
        session["window"] = window[1] if window else (
            _minutes(session["start_time"]) or 0,
            _minutes(session["end_time"]) or 0,
        )
        session["occupied_slot_ids"] = [session["slot_id"]]
        if session["is_biweekly"] and session["slot_id"] in next_slot_by_id:
            session["occupied_slot_ids"].append(
                next_slot_by_id[session["slot_id"]]["id"]
            )
        session["teaching_minutes"] = sum(
            slot_minutes_by_id.get(slot_id, 0)
            for slot_id in session["occupied_slot_ids"]
        )
        if session["instructor_id"] is not None:
            instructor_id = session["instructor_id"]
            instructor_day_counts[instructor_id][session["day"]] += 1
            instructor_day_minutes[instructor_id][session["day"]] += session["teaching_minutes"]
            instructor_day_sessions[instructor_id][session["day"]].append(session)
            instructor_names[instructor_id] = session["instructor_name"]
        for logical_group in session["groups"]:
            group_course_day_counts[(logical_group, session["day"])][session["course_code"]] += 1
            group_day_slot_ids[(logical_group, session["day"])].update(
                session["occupied_slot_ids"]
            )
            group_weekly_courses[logical_group].add(session["course_code"])

    session_list = list(sessions.values())
    room_occupied_minutes: Counter[int] = Counter()
    for session in session_list:
        if not session["is_online"] and session["room_id"] is not None:
            room_occupied_minutes[session["room_id"]] += session["teaching_minutes"]
    available_minutes_per_room = sum(slot_minutes_by_id.values())
    room_utilization_details = [
        {
            "room": room["name"],
            "utilization_percent": round(
                100.0 * room_occupied_minutes[room["id"]] / available_minutes_per_room,
                1,
            ) if available_minutes_per_room else 0.0,
            "occupied_minutes": room_occupied_minutes[room["id"]],
            "available_minutes": available_minutes_per_room,
        }
        for room in rooms
    ]
    overall_room_utilization = (
        mean(item["utilization_percent"] for item in room_utilization_details)
        if room_utilization_details
        else None
    )
    room_low_use = []
    smaller_room_opportunities = 0
    smaller_room_blocked = 0
    for session in session_list:
        if session["is_online"] or not session["room_capacity"]:
            continue
        occupancy = session["student_count"] / session["room_capacity"]
        if occupancy < 0.60:
            same_time_window = (session["day"], session["window"])
            smaller_compatible = [
                room for room in rooms
                if room["capacity"] < session["room_capacity"]
                and _room_fits(room, session)
            ]
            smaller_free = []
            for room in smaller_compatible:
                occupied = any(
                    other["session_id"] != session["session_id"]
                    and other["room_id"] == room["id"]
                    and other["day"] == same_time_window[0]
                    and _overlaps(other["window"], same_time_window[1])
                    for other in session_list
                )
                if not occupied:
                    smaller_free.append(room)
            if smaller_free:
                smaller_room_opportunities += 1
                room_detail = (
                    f"A smaller compatible room ({smaller_free[0]['name']}, "
                    f"capacity {smaller_free[0]['capacity']}) is free at this period."
                )
            elif smaller_compatible:
                smaller_room_blocked += 1
                room_detail = "Smaller compatible rooms exist, but they are occupied during this period."
            else:
                room_detail = "No smaller compatible room exists in the current room inventory."
            room_low_use.append(
                {
                    "session": session,
                    "occupancy": occupancy * 100.0,
                    "room_detail": room_detail,
                }
            )

    # Count alternate periods that pass direct resource checks and the main
    # group/instructor daily rules represented in the current CP-SAT model.
    blocker_totals: Counter[str] = Counter()
    constrained_sessions = []
    total_alternatives = 0

    def slots_are_contiguous(group_slot_ids: set[int], day: int) -> bool:
        index_map = slot_index_by_day.get(day, {})
        indices = sorted({index_map[slot_id] for slot_id in group_slot_ids if slot_id in index_map})
        return not indices or indices[-1] - indices[0] + 1 == len(indices)

    for session in session_list:
        eligible_candidates = [
            slot for slot in slots
            if slot["id"] != session["slot_id"]
            and _eligible_slot(session, slot, next_slot_by_id)
        ]
        alternatives = 0
        blocked_for_session: Counter[str] = Counter()
        if not eligible_candidates:
            blocked_for_session["availability_restriction"] += 1

        for candidate in eligible_candidates:
            candidate_window = _session_window(session, candidate, next_slot_by_id)
            if candidate_window is None:
                blocked_for_session["double_period_unavailable"] += 1
                continue
            candidate_day, candidate_interval = candidate_window
            blockers = set()
            same_day_move = candidate_day == session["day"]

            for other in session_list:
                if other["session_id"] == session["session_id"] or other["day"] != candidate_day:
                    continue
                if not _overlaps(other["window"], candidate_interval):
                    continue
                if session["instructor_id"] is not None and (
                    other["instructor_id"] == session["instructor_id"]
                ):
                    blockers.add("instructor_conflict")
                if session["groups"] & other["groups"]:
                    blockers.add("student_group_conflict")

            # Check daily limits, attendance-day limits, no-gap rules, and the
            # minimum-distinct-courses rule for each affected logical group.
            candidate_slot_ids = [int(candidate["id"])]
            if session["is_biweekly"]:
                candidate_slot_ids.append(
                    int(next_slot_by_id[int(candidate["id"])]["id"])
                )

            for logical_group in session["groups"]:
                source_count = group_day_counts[logical_group][session["day"]]
                target_count = group_day_counts[logical_group][candidate_day]
                target_count_after = target_count if same_day_move else target_count + 1
                source_count_after = source_count if same_day_move else source_count - 1

                if target_count_after > MAX_DAILY_SESSIONS:
                    blockers.add("student_group_daily_limit")

                days_after = len(group_days[logical_group])
                if not same_day_move:
                    if candidate_day not in group_days[logical_group]:
                        days_after += 1
                    if source_count == 1:
                        days_after -= 1
                if days_after > MAX_ATTENDANCE_DAYS:
                    blockers.add("maximum_attendance_days")

                source_slots_after = set(
                    group_day_slot_ids[(logical_group, session["day"])]
                )
                target_slots_after = set(
                    group_day_slot_ids[(logical_group, candidate_day)]
                )
                if same_day_move:
                    source_slots_after.difference_update(session["occupied_slot_ids"])
                    source_slots_after.update(candidate_slot_ids)
                    if not slots_are_contiguous(source_slots_after, candidate_day):
                        blockers.add("no_idle_gap_rule")
                else:
                    source_slots_after.difference_update(session["occupied_slot_ids"])
                    target_slots_after.update(candidate_slot_ids)
                    if source_count_after > 0 and not slots_are_contiguous(
                        source_slots_after, session["day"]
                    ):
                        blockers.add("no_idle_gap_rule")
                    if not slots_are_contiguous(target_slots_after, candidate_day):
                        blockers.add("no_idle_gap_rule")

                if (
                    not same_day_move
                    and session["day"] != FRIDAY
                    and len(group_weekly_courses[logical_group]) >= MIN_DAILY_COURSES
                    and source_count_after > 0
                ):
                    source_courses_after = Counter(
                        group_course_day_counts[(logical_group, session["day"])]
                    )
                    source_courses_after[session["course_code"]] -= 1
                    if source_courses_after[session["course_code"]] <= 0:
                        source_courses_after.pop(session["course_code"], None)
                    if len(source_courses_after) < MIN_DAILY_COURSES:
                        blockers.add("minimum_daily_courses_rule")

                if (
                    candidate_day != FRIDAY
                    and len(group_weekly_courses[logical_group]) >= MIN_DAILY_COURSES
                ):
                    target_courses_after = set(
                        group_course_day_counts[(logical_group, candidate_day)]
                    )
                    target_courses_after.add(session["course_code"])
                    if target_count_after > 0 and len(target_courses_after) < MIN_DAILY_COURSES:
                        blockers.add("minimum_daily_courses_rule")

            instructor_id = session["instructor_id"]
            if instructor_id is not None and not same_day_move:
                if instructor_day_counts[instructor_id][candidate_day] + 1 > MAX_DAILY_SESSIONS:
                    blockers.add("instructor_daily_limit")

            if not session["is_online"]:
                compatible_rooms = [room for room in rooms if _room_fits(room, session)]
                room_available = any(
                    not any(
                        other["session_id"] != session["session_id"]
                        and other["room_id"] == room["id"]
                        and other["day"] == candidate_day
                        and _overlaps(other["window"], candidate_interval)
                        for other in session_list
                    )
                    for room in compatible_rooms
                )
                if not compatible_rooms or not room_available:
                    blockers.add("room_unavailable")

            if blockers:
                blocked_for_session.update(blockers)
            else:
                alternatives += 1

        total_alternatives += alternatives
        if alternatives <= 1:
            blocker_totals.update(blocked_for_session)
            constrained_sessions.append(
                {
                    "session": (
                        f"{session['course_code']} {session['activity_type'].title()} "
                        f"#{session['session_number']}"
                    ),
                    "day": DAY_NAMES.get(session["day"], str(session["day"])),
                    "period": (
                        f"{_format_minutes(session['window'][0])}-"
                        f"{_format_minutes(session['window'][1])}"
                    ),
                    "groups": sorted(
                        group_labels[group] for group in session["groups"]
                    ),
                    "instructor": session["instructor_name"],
                    "room": session["room_name"] or "Unassigned room",
                    "alternatives": alternatives,
                    "eligible_periods_checked": len(eligible_candidates),
                    "main_blockers": [
                        {"key": key, "count": count}
                        for key, count in blocked_for_session.most_common(4)
                    ],
                }
            )

    findings: list[dict[str, Any]] = []
    if room_low_use:
        average_occupancy = mean(item["occupancy"] for item in room_low_use)
        findings.append(
            {
                "key": "room_capacity_mismatch",
                "related_metric": "room_capacity_fit",
                "category": "Room allocation",
                "severity": "high" if average_occupancy < 40 else "medium",
                "title": f"{len(room_low_use)} sessions use less than 60% of room capacity",
                "evidence": (
                    f"Average occupancy among these sessions is {average_occupancy:.1f}%. "
                    f"Smaller compatible rooms are free for {smaller_room_opportunities} "
                    f"session(s); smaller rooms are occupied for {smaller_room_blocked}."
                ),
                "cause": (
                    "The generated assignment uses a larger room even though a smaller "
                    "compatible room is free at the same period. This shows that room-size "
                    "efficiency was not achieved for this session; the exact reason depends "
                    "on the selected scheduling algorithm."
                ),
                "recommendation": (
                    "Review the listed room assignments. Prioritize sessions with a "
                    "smaller compatible room available at the same period."
                ),
                "affected": [
                    {
                        "session": (
                            f"{item['session']['course_code']} "
                            f"{item['session']['activity_type'].title()} "
                            f"#{item['session']['session_number']}"
                        ),
                        "room": item["session"]["room_name"] or "Unassigned room",
                        "room_capacity": item["session"]["room_capacity"],
                        "occupancy": round(item["occupancy"], 1),
                        "actual_students": item["session"]["student_count"],
                        "detail": item["room_detail"],
                    }
                    for item in sorted(room_low_use, key=lambda item: item["occupancy"])
                ],
            }
        )
    if overall_room_utilization is not None and overall_room_utilization < 100:
        findings.append(
            {
                "key": "room_time_utilization",
                "related_metric": "room_time_utilization",
                "category": "Room utilization",
                "severity": "high" if overall_room_utilization < 20
                else "medium" if overall_room_utilization < 50
                else "low",
                "title": (
                    f"Defined room-time utilization is "
                    f"{overall_room_utilization:.1f}%"
                ),
                "evidence": (
                    "Per-room figures compare assigned physical teaching minutes with "
                    "all defined time-slot minutes for that room."
                ),
                "cause": (
                    "The score is lowered by unused room periods across the defined "
                    "timetable window; it does not mean each room is individually faulty."
                ),
                "recommendation": (
                    "Review the listed rooms with the lowest use. Consolidate assignments "
                    "only where course, capacity, room-type, group, and instructor rules allow."
                ),
                "affected": sorted(
                    room_utilization_details,
                    key=lambda item: (item["utilization_percent"], item["room"]),
                ),
            }
        )

    low_student_groups = []
    student_scores = []
    for group_key, counts in group_day_counts.items():
        score = _balance_score(list(counts.values()))
        student_scores.append(score)
        if score < 80:
            low_student_groups.append(
                {
                    "group": group_labels[group_key],
                    "score": round(score, 1),
                    "distribution": [
                        {"day": DAY_NAMES.get(day, str(day)), "sessions": count}
                        for day, count in sorted(counts.items())
                    ],
                }
            )
    if low_student_groups:
        findings.append(
            {
                "key": "student_workload_concentration",
                "category": "Student workload",
                "severity": "high" if min(item["score"] for item in low_student_groups) < 60 else "medium",
                "title": f"{len(low_student_groups)} student group(s) have uneven daily workloads",
                "evidence": (
                    "The affected groups have sessions concentrated on some attended "
                    "days rather than distributed evenly."
                ),
                "cause": (
                    "Their course sessions compete for a limited set of periods. "
                    "Instructor availability, shared student-group conflicts, and room "
                    "availability can reduce the number of usable alternatives."
                ),
                "recommendation": (
                    "Inspect the affected groups and their constrained sessions before "
                    "trying to redistribute their weekly workload."
                ),
                "affected": sorted(low_student_groups, key=lambda item: item["score"]),
            }
        )

    low_instructors = []
    for instructor_id, minutes_by_day in instructor_day_minutes.items():
        score = _balance_score(list(minutes_by_day.values()))
        if score < 100:
            low_instructors.append(
                {
                    "instructor": instructor_names.get(instructor_id, f"Instructor {instructor_id}"),
                    "score": round(score, 1),
                    "distribution": [
                        {"day": DAY_NAMES.get(day, str(day)), "teaching_minutes": minutes}
                        for day, minutes in sorted(minutes_by_day.items())
                    ],
                }
            )
    if low_instructors:
        findings.append(
            {
                "key": "instructor_workload_concentration",
                "related_metric": "instructor_daily_workload_balance",
                "category": "Instructor workload",
                "severity": "high" if min(item["score"] for item in low_instructors) < 60 else "medium" if min(item["score"] for item in low_instructors) < 80 else "low",
                "title": f"{len(low_instructors)} instructor(s) have uneven daily workloads",
                "evidence": (
                    "The affected instructors have teaching minutes concentrated on "
                    "some active days rather than evenly distributed across those days."
                ),
                "cause": (
                    "Instructor availability and conflicts with other scheduled sessions "
                    "can restrict the periods into which their sessions may move."
                ),
                "recommendation": (
                    "Review the instructor's available days and the alternative periods "
                    "for their affected sessions."
                ),
                "affected": sorted(low_instructors, key=lambda item: item["score"]),
            }
        )

    low_compactness_instructors = []
    for instructor_id, daily_sessions in instructor_day_sessions.items():
        daily_scores = []
        affected_days = []
        for day, day_sessions in daily_sessions.items():
            teaching_minutes = sum(
                session["teaching_minutes"] for session in day_sessions
            )
            span_start = min(session["window"][0] for session in day_sessions)
            span_end = max(session["window"][1] for session in day_sessions)
            span = span_end - span_start
            score = 100.0 if span <= 0 else min(100.0, 100.0 * teaching_minutes / span)
            daily_scores.append(score)
            if score < 100:
                affected_days.append(
                    {
                        "day": DAY_NAMES.get(day, str(day)),
                        "compactness_score": round(score, 1),
                        "idle_gap_minutes": max(0, span - teaching_minutes),
                        "sessions": [
                            {
                                "course": session["course_code"],
                                "activity": session["activity_type"].title(),
                                "number": session["session_number"],
                                "period": (
                                    f"{_format_minutes(session['window'][0])}-"
                                    f"{_format_minutes(session['window'][1])}"
                                ),
                            }
                            for session in sorted(
                                day_sessions, key=lambda item: item["window"][0]
                            )
                        ],
                    }
                )
        instructor_score = mean(daily_scores) if daily_scores else 100.0
        if instructor_score < 100:
            low_compactness_instructors.append(
                {
                    "instructor": instructor_names.get(
                        instructor_id, f"Instructor {instructor_id}"
                    ),
                    "score": round(instructor_score, 1),
                    "affected_days": affected_days,
                }
            )
    if low_compactness_instructors:
        findings.append(
            {
                "key": "instructor_schedule_compactness",
                "related_metric": "instructor_schedule_compactness",
                "category": "Instructor schedule",
                "severity": "high" if min(
                    item["score"] for item in low_compactness_instructors
                ) < 50 else "medium" if min(
                    item["score"] for item in low_compactness_instructors
                ) < 70 else "low",
                "title": (
                    f"{len(low_compactness_instructors)} instructor(s) have "
                    "idle gaps between daily sessions"
                ),
                "evidence": (
                    "Daily compactness is teaching time divided by the span from the "
                    "first session to the last session, matching the quality metric."
                ),
                "cause": (
                    "Sessions on the listed days are separated by unused periods. "
                    "Shared group, instructor, and room constraints can limit how "
                    "closely they can be placed."
                ),
                "recommendation": (
                    "Review each listed instructor-day and, where constraints permit, "
                    "move sessions into the idle periods shown between their classes."
                ),
                "affected": sorted(
                    low_compactness_instructors, key=lambda item: item["score"]
                ),
            }
        )

    defined_days = len(slots_by_day)
    if defined_days > 1:
        instructors_with_extra_days = []
        for instructor_id, counts in instructor_day_counts.items():
            active_days = len(counts)
            score = 100.0 * (defined_days - active_days) / (defined_days - 1)
            if active_days > 5:
                instructors_with_extra_days.append(
                    {
                        "instructor": instructor_names.get(
                            instructor_id, f"Instructor {instructor_id}"
                        ),
                        "score": round(score, 1),
                        "active_days": active_days,
                        "teaching_days": [
                            DAY_NAMES.get(day, str(day))
                            for day in sorted(counts)
                        ],
                    }
                )
        if instructors_with_extra_days:
            findings.append(
                {
                    "key": "instructor_teaching_day_distribution",
                    "related_metric": "instructor_teaching_day_distribution",
                    "category": "Instructor attendance",
                    "severity": "medium" if min(
                        item["score"] for item in instructors_with_extra_days
                    ) < 70 else "low",
                    "title": (
                        f"{len(instructors_with_extra_days)} instructor(s) teach "
                        "on more than five days"
                    ),
                    "evidence": (
                        "Only instructors assigned sessions on more than five distinct "
                        "teaching days are included."
                    ),
                    "cause": (
                        "The listed instructors' assigned sessions are spread across "
                        "multiple days in the current timetable."
                    ),
                    "recommendation": (
                        "Where availability and group constraints permit, consolidate "
                        "each instructor's sessions onto fewer teaching days."
                    ),
                    "affected": sorted(
                        instructors_with_extra_days,
                        key=lambda item: (item["score"], item["instructor"]),
                    ),
                }
            )

    high_attendance_groups = [
        {
            "group": group_labels[group_key],
            "days": len(days),
            "attendance_days": [DAY_NAMES.get(day, str(day)) for day in sorted(days)],
        }
        for group_key, days in group_days.items()
        if len(days) >= 4
    ]
    if high_attendance_groups:
        findings.append(
            {
                "key": "attendance_spread",
                "category": "Attendance efficiency",
                "severity": "high" if any(item["days"] >= 5 for item in high_attendance_groups) else "medium",
                "title": f"{len(high_attendance_groups)} group(s) attend on four or more days",
                "evidence": (
                    "These groups use at least four distinct teaching days, which leaves "
                    "less room to consolidate their weekly sessions."
                ),
                "cause": (
                    "The weekly sessions must fit around shared group conflicts, "
                    "instructor availability, room availability, and the solver's daily "
                    "scheduling rules."
                ),
                "recommendation": (
                    "Check whether sessions on lightly loaded days can be moved to days "
                    "where the group already attends, without creating new conflicts."
                ),
                "affected": sorted(high_attendance_groups, key=lambda item: (-item["days"], item["group"])),
            }
        )

    if constrained_sessions:
        findings.append(
            {
                "key": "low_scheduling_flexibility",
                "category": "Scheduling flexibility",
                "severity": "high" if len(constrained_sessions) >= max(2, len(session_list) * 0.2) else "medium",
                "title": f"{len(constrained_sessions)} session(s) have at most one direct alternative period",
                "evidence": (
                    "Alternative periods were checked against student-group, instructor, room, "
                    "and selected daily-rule constraints. Sessions with few alternatives are "
                    "less flexible and can restrict improvements elsewhere."
                ),
                "cause": (
                    "The most frequent blockers in these checks are "
                    + (
                        ", ".join(
                            f"{key.replace('_', ' ')} ({count})"
                            for key, count in blocker_totals.most_common(3)
                        )
                        if blocker_totals
                        else "limited eligible time slots"
                    )
                    + "."
                ),
                "recommendation": (
                    "Prioritize these sessions during manual review. A candidate period "
                    "must still be revalidated against all daily group rules before moving."
                ),
                "affected": constrained_sessions,
            }
        )

    findings.sort(
        key=lambda item: (
            {"high": 0, "medium": 1, "low": 2}.get(item["severity"], 3),
            item["category"],
        )
    )

    return {
        "available": True,
        "finding_count": len(findings),
        "findings": findings,
        "flexibility": {
            "total_sessions": len(session_list),
            "constrained_sessions": len(constrained_sessions),
            "average_direct_alternatives": round(
                total_alternatives / len(session_list), 2
            ) if session_list else 0,
            "blocker_counts": [
                {"key": key, "label": key.replace("_", " ").title(), "count": count}
                for key, count in blocker_totals.most_common()
            ],
        },
        "limitations": [
            "This analysis identifies observable bottlenecks; it does not prove that the current timetable is globally optimal or calculate a mathematically guaranteed best-possible score.",
            "Alternative periods are screened for direct room, instructor, and student-group conflicts, plus the modeled daily session limits, attendance-day limit, no-gap rule, and minimum-course rule. This remains a diagnostic approximation; a proposed move must still be checked by the full scheduler.",
            "Some cause descriptions are likely explanations based on the observed schedule, not proof that a single restriction is the only cause.",
        ],
    }


# ---------------------------------------------------------------------------
# Quality Assessment integration
# ---------------------------------------------------------------------------

CRITICAL_SCORE_THRESHOLD = 50.0


def build_quality_diagnostics(
    components: list[dict[str, Any]],
    stakeholder_weights: dict[str, int] | None = None,
    overall_score_valid: bool = True,
) -> dict[str, Any]:
    """Build prioritized improvement guidance for assessed quality components.

    This complements (and does not replace) analyze_timetable_bottlenecks().
    The existing detailed bottleneck analysis remains available unchanged.
    """
    stakeholder_weights = stakeholder_weights or {
        "students": 33,
        "instructors": 33,
        "university": 34,
    }
    component_counts = Counter(
        str(component.get("category", ""))
        for component in components
        if component.get("status") == "complete"
        and component.get("score") is not None
    )
    recommendations = {
        "course_distribution": (
            "Repeated meetings of some courses are unevenly spaced during the week.",
            "Distribute repeated meetings more evenly across the weekly timetable, while preserving hard constraints.",
        ),
        "instructor_daily_workload_balance": (
            "Some instructors have uneven teaching workloads across their active days.",
            "Redistribute teaching minutes more evenly across each instructor's active teaching days.",
        ),
        "instructor_schedule_compactness": (
            "Some instructor schedules contain substantial idle gaps between sessions.",
            "Where constraints permit, place each instructor's sessions closer together within the same day.",
        ),
        "instructor_teaching_day_distribution": (
            "Some instructors are required to attend campus on many different days.",
            "Where instructor availability and course requirements permit, consolidate each instructor's teaching into fewer days.",
        ),
        "room_capacity_fit": (
            "Assigned rooms have substantial unused seating capacity.",
            "Prefer smaller compatible rooms while preserving room capacity and room-type hard constraints.",
        ),
        "room_time_utilization": (
            "The overall room inventory is lightly used during the defined timetable periods.",
            "Review room inventory and the timetable operating window; this global metric does not identify a specific underused room.",
        ),
    }

    findings: list[dict[str, Any]] = []
    for component in components:
        score = component.get("score")
        key = str(component.get("key", "unknown"))
        label = str(component.get("label") or key.replace("_", " ").title())
        if component.get("status") == "incomplete":
            findings.append(
                {
                    "key": key,
                    "category": str(component.get("category", "")),
                    "severity": "critical",
                    "title": f"Cannot assess {label}",
                    "recommendation": component.get(
                        "explanation",
                        "Resolve the missing or invalid timetable data, then reassess.",
                    ),
                    "score": None,
                    "target_score_percent": 100.0,
                    "potential_overall_points": None,
                }
            )
            continue
        if component.get("status") != "complete" or score is None:
            continue

        score = float(score)
        if score >= 100.0:
            continue

        title, recommendation = recommendations.get(
            key,
            ("A quality metric is below the target range.", "Review this metric."),
        )
        category = str(component.get("category", ""))
        metric_count = component_counts.get(category, 0)
        category_weight = stakeholder_weights.get(category)
        potential_points = (
            category_weight / metric_count * (100.0 - score) / 100.0
            if overall_score_valid and metric_count and category_weight is not None
            else None
        )
        findings.append(
            {
                "key": key,
                "category": category,
                "severity": "critical" if score < CRITICAL_SCORE_THRESHOLD
                else "warning" if score < 70.0
                else "opportunity",
                "title": title,
                "recommendation": recommendation,
                "score": f"{score:.1f}",
                "target_score_percent": 100.0,
                "potential_overall_points": (
                    round(potential_points, 1)
                    if potential_points is not None
                    else None
                ),
            }
        )

    findings.sort(
        key=lambda item: (
            -(item["potential_overall_points"] or 0.0),
            {"critical": 0, "warning": 1, "opportunity": 2}.get(
                item["severity"], 3
            ),
        )
    )

    return {
        "available": True,
        "finding_count": len(findings),
        "findings": findings,
        "limitations": [
            "Findings are based on quality scores and are not proof that a suggested change is feasible.",
            "Hard-constraint validation is separate from quality scoring.",
            "Room-time utilization assumes all rooms are available during every defined time slot because individual room availability is not stored.",
            "Student course distribution is measured per course-specific student group, not across a student's complete set of courses.",
            "A low metric score does not prove that a recommended timetable change is feasible.",
        ],
    }
