"""Evidence-based diagnosis for a saved timetable.

Two layers are provided:
* ``analyze_timetable_bottlenecks`` examines the saved timetable for specific
  improvement opportunities and constraint bottlenecks (fillable instructor
  gaps and sessions with very few alternative periods). Room capacity is not
  assessed as a soft quality criterion.
* ``build_quality_diagnostics`` turns quality metric results into prioritized,
  evidence-based findings with expected benefit and affected entities.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from statistics import mean
from typing import Any

from services.timetable_snapshot import (
    FRIDAY,
    MAX_ATTENDANCE_DAYS,
    MAX_DAILY_SESSIONS,
    MIN_DAILY_COURSES,
    SATURDAY,
    day_name,
    format_period,
    load_timetable_snapshot,
    room_resource_summary,
    session_label,
    session_period,
)

QUALITY_FINDING_THRESHOLD = 95.0
CRITICAL_SCORE_THRESHOLD = 50.0

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}

BLOCKER_LABELS = {
    "instructor_conflict": "Instructor clash",
    "student_group_conflict": "Student group clash",
    "group_daily_limit": "Student daily class limit",
    "maximum_attendance_days": "Limit on days on campus",
    "no_idle_gap_rule": "Student no-gap rule",
    "minimum_daily_courses_rule": "Minimum daily courses rule",
    "instructor_daily_limit": "Instructor daily class limit",
    "room_unavailable": "No free room that fits",
    "double_period_unavailable": "Needs two periods in a row",
    "availability_restriction": "Day or two-period availability limit",
}


def _overlaps(first: tuple[int, int], second: tuple[int, int]) -> bool:
    return first[0] < second[1] and second[0] < first[1]


def _room_fits(room: dict[str, Any], session: dict[str, Any]) -> bool:
    activity = session.get("activity_type")
    room_type = room.get("room_type")
    if int(room.get("capacity") or 0) < int(session.get("student_count") or 0):
        return False
    return (
        room_type is None
        or activity is None
        or str(activity).casefold() == "section"
        or str(room_type).casefold() == str(activity).casefold()
    )


def _eligible_slot(
    session: dict[str, Any],
    slot: dict[str, Any],
    next_slot_by_id: dict[int, dict[str, Any]],
) -> bool:
    if session["is_seconded_offline"]:
        return (
            slot["day_of_week"] in (FRIDAY, SATURDAY)
            and slot["id"] in next_slot_by_id
        )
    if slot["day_of_week"] == FRIDAY and not session["friday_available"]:
        return False
    return True


def _candidate_window(
    session: dict[str, Any],
    slot: dict[str, Any],
    next_slot_by_id: dict[int, dict[str, Any]],
) -> tuple[list[int], int, int, int] | None:
    """Return (occupied_slot_ids, start, end, teaching_minutes)."""
    covered = [slot["id"]]
    duration = slot["duration"]
    end = slot["end"]
    if session["is_seconded_offline"]:
        following = next_slot_by_id.get(slot["id"])
        if following is None:
            return None
        covered.append(following["id"])
        duration += following["duration"]
        end = following["end"]
    return covered, slot["start"], end, duration


def _instructor_idle_minutes(day_sessions: list[dict[str, Any]]) -> int:
    if not day_sessions:
        return 0
    teaching = sum(item["duration"] for item in day_sessions)
    span_start = min(item["window"][0] for item in day_sessions)
    span_end = max(item["window"][1] for item in day_sessions)
    return max(0, (span_end - span_start) - teaching)


def analyze_timetable_bottlenecks(connection: Any) -> dict[str, Any]:
    """Find actionable opportunities and structural bottlenecks.

    This post-generation diagnostic never changes the timetable. Alternative
    periods are screened against direct conflicts and the modelled daily rules.
    """
    snapshot = load_timetable_snapshot(connection, None)
    session_list = [s for s in snapshot["sessions"] if not s["invalid_slot"]]
    slots = snapshot["slots"]
    slots_by_day = snapshot["slots_by_day"]
    slot_index_by_day = snapshot["slot_index_by_day"]
    next_slot_by_id = snapshot["next_slot_by_id"]
    rooms = snapshot["rooms"]
    room_by_id = {room["id"]: room for room in rooms}
    cohort_labels = snapshot["cohort_labels"]

    def group_label(group_key: tuple[int, int]) -> str:
        return cohort_labels.get(group_key, f"Group {group_key[1]}")

    session_by_id = {session["session_id"]: session for session in session_list}
    sessions_by_day: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for session in session_list:
        sessions_by_day[session["day"]].append(session)

    group_day_sessions: dict[tuple[tuple[int, int], int], list[dict[str, Any]]] = defaultdict(list)
    group_days: dict[tuple[int, int], set[int]] = defaultdict(set)
    group_day_slot_ids: dict[tuple[tuple[int, int], int], set[int]] = defaultdict(set)
    group_weekly_courses: dict[tuple[int, int], set[int]] = defaultdict(set)
    group_day_course_counts: dict[tuple[tuple[int, int], int], Counter[int]] = defaultdict(Counter)
    instructor_day_sessions: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    instructor_day_counts: Counter[tuple[int, int]] = Counter()
    instructor_days: dict[int, set[int]] = defaultdict(set)
    room_intervals: dict[tuple[int, int], list[tuple[int, int, int]]] = defaultdict(list)
    physical_days: set[int] = set()

    for session in session_list:
        sid = session["session_id"]
        day = session["day"]
        for group_key in session["groups"]:
            group_day_sessions[(group_key, day)].append(session)
            group_days[group_key].add(day)
            group_day_slot_ids[(group_key, day)].update(session["covered_slot_ids"])
            if session["course_id"] is not None:
                group_weekly_courses[group_key].add(session["course_id"])
                group_day_course_counts[(group_key, day)][session["course_id"]] += 1
        if session["instructor_id"] is not None:
            instructor_day_sessions[(session["instructor_id"], day)].append(session)
            instructor_day_counts[(session["instructor_id"], day)] += 1
            instructor_days[session["instructor_id"]].add(day)
        if not session["online"]:
            physical_days.add(day)
            if session["room_id"] is not None:
                room_intervals[(session["room_id"], day)].append(
                    (session["start"], session["end"], sid)
                )

    def slots_are_contiguous(group_slot_ids: set[int], day: int) -> bool:
        index_map = slot_index_by_day.get(day, {})
        indices = sorted(
            {index_map[slot_id] for slot_id in group_slot_ids if slot_id in index_map}
        )
        return not indices or indices[-1] - indices[0] + 1 == len(indices)

    blocker_totals: Counter[str] = Counter()
    constrained_sessions: list[dict[str, Any]] = []
    total_alternatives = 0
    feasible_alternatives: dict[int, list[tuple[int, int, int, int, int]]] = defaultdict(list)

    for session in session_list:
        sid = session["session_id"]
        session_day = session["day"]
        eligible_candidates = [
            slot
            for slot in slots
            if slot["id"] != session["slot_id"]
            and _eligible_slot(session, slot, next_slot_by_id)
        ]
        alternatives = 0
        blocked_for_session: Counter[str] = Counter()
        if not eligible_candidates:
            blocked_for_session["availability_restriction"] += 1

        for candidate in eligible_candidates:
            candidate_info = _candidate_window(session, candidate, next_slot_by_id)
            if candidate_info is None:
                blocked_for_session["double_period_unavailable"] += 1
                continue
            candidate_covered, candidate_start, candidate_end, candidate_duration = candidate_info
            candidate_slot_ids = list(candidate_covered)
            candidate_interval = (candidate_start, candidate_end)
            candidate_day = candidate["day_of_week"]
            same_day_move = candidate_day == session_day
            blockers: set[str] = set()

            for other in sessions_by_day.get(candidate_day, []):
                if other["session_id"] == sid:
                    continue
                if not _overlaps(other["window"], candidate_interval):
                    continue
                if (
                    session["instructor_id"] is not None
                    and other["instructor_id"] == session["instructor_id"]
                ):
                    blockers.add("instructor_conflict")
                if session["groups"] & other["groups"]:
                    blockers.add("student_group_conflict")

            for group_key in session["groups"]:
                source_sessions = group_day_sessions.get((group_key, session_day), [])
                target_sessions = group_day_sessions.get((group_key, candidate_day), [])
                source_count = len(source_sessions)
                target_count = len(target_sessions)
                target_count_after = target_count if same_day_move else target_count + 1
                source_count_after = source_count if same_day_move else source_count - 1

                if target_count_after > MAX_DAILY_SESSIONS:
                    blockers.add("group_daily_limit")

                days_after = len(group_days.get(group_key, set()))
                if not same_day_move:
                    if candidate_day not in group_days.get(group_key, set()):
                        days_after += 1
                    if source_count_after <= 0:
                        days_after -= 1
                if days_after > MAX_ATTENDANCE_DAYS:
                    blockers.add("maximum_attendance_days")

                source_slots_after = set(
                    group_day_slot_ids.get((group_key, session_day), set())
                )
                target_slots_after = set(
                    group_day_slot_ids.get((group_key, candidate_day), set())
                )
                if same_day_move:
                    source_slots_after.difference_update(session["covered_slot_ids"])
                    source_slots_after.update(candidate_slot_ids)
                    if not slots_are_contiguous(source_slots_after, candidate_day):
                        blockers.add("no_idle_gap_rule")
                else:
                    source_slots_after.difference_update(session["covered_slot_ids"])
                    target_slots_after.update(candidate_slot_ids)
                    if source_count_after > 0 and not slots_are_contiguous(
                        source_slots_after, session_day
                    ):
                        blockers.add("no_idle_gap_rule")
                    if not slots_are_contiguous(target_slots_after, candidate_day):
                        blockers.add("no_idle_gap_rule")

                weekly_courses = group_weekly_courses.get(group_key, set())
                if (
                    not same_day_move
                    and session_day != FRIDAY
                    and len(weekly_courses) >= MIN_DAILY_COURSES
                    and source_count_after > 0
                    and session["course_id"] is not None
                ):
                    source_courses_after = Counter(
                        group_day_course_counts.get((group_key, session_day), Counter())
                    )
                    source_courses_after[session["course_id"]] -= 1
                    if source_courses_after[session["course_id"]] <= 0:
                        source_courses_after.pop(session["course_id"], None)
                    if len(source_courses_after) < MIN_DAILY_COURSES:
                        blockers.add("minimum_daily_courses_rule")

                if (
                    candidate_day != FRIDAY
                    and len(weekly_courses) >= MIN_DAILY_COURSES
                    and session["course_id"] is not None
                ):
                    target_courses_after = set(
                        group_day_course_counts.get((group_key, candidate_day), Counter())
                    )
                    target_courses_after.add(session["course_id"])
                    if target_count_after > 0 and len(target_courses_after) < MIN_DAILY_COURSES:
                        blockers.add("minimum_daily_courses_rule")

            instructor_id = session["instructor_id"]
            if instructor_id is not None and not same_day_move:
                if instructor_day_counts[(instructor_id, candidate_day)] + 1 > MAX_DAILY_SESSIONS:
                    blockers.add("instructor_daily_limit")

            if not session["online"]:
                compatible_rooms = [room for room in rooms if _room_fits(room, session)]
                room_available = False
                for room in compatible_rooms:
                    intervals = room_intervals.get((room["id"], candidate_day), [])
                    if not any(
                        other_id != sid
                        and _overlaps((start, end), candidate_interval)
                        for start, end, other_id in intervals
                    ):
                        room_available = True
                        break
                if not compatible_rooms or not room_available:
                    blockers.add("room_unavailable")

            if blockers:
                blocked_for_session.update(blockers)
            else:
                alternatives += 1
                feasible_alternatives[sid].append(
                    (
                        candidate["id"],
                        candidate_day,
                        candidate_start,
                        candidate_end,
                        candidate_duration,
                    )
                )

        total_alternatives += alternatives
        if alternatives <= 1:
            blocker_totals.update(blocked_for_session)
            constrained_sessions.append(
                {
                    "session": session_label(session),
                    "course": session["course_code"],
                    "activity": session["activity_type"].title(),
                    "session_number": session["session_number"],
                    "day": day_name(session_day),
                    "period": session_period(session),
                    "groups": sorted(group_label(group) for group in session["groups"]),
                    "instructor": session["instructor_name"],
                    "room": session["room_name"] or "Unassigned room",
                    "alternatives": alternatives,
                    "eligible_periods_checked": len(eligible_candidates),
                    "main_blockers": [
                        {
                            "key": key,
                            "label": BLOCKER_LABELS.get(key, key.replace("_", " ").title()),
                            "count": count,
                        }
                        for key, count in blocked_for_session.most_common(4)
                    ],
                }
            )

    findings: list[dict[str, Any]] = []
    resource_summary = room_resource_summary(snapshot)

    # ------------------------------------------------------------------
    # Avoidable resource fragmentation: recommend a room move only when it
    # releases a single-session room without hurting students, instructors,
    # hard constraints, or room-type suitability.
    # ------------------------------------------------------------------
    room_session_counts: Counter[int] = Counter()
    used_room_ids: set[int] = set()
    for session in session_list:
        if not session["online"] and session["room_id"] is not None:
            room_session_counts[session["room_id"]] += 1
            used_room_ids.add(session["room_id"])
    utilization_info = resource_summary.get("room_time_utilization") or {}
    rooms_used_before = len(used_room_ids)
    rooms_used_current = rooms_used_before
    active_day_minutes = int(utilization_info.get("active_day_defined_minutes") or 0)
    occupied_minutes = int(utilization_info.get("occupied_room_minutes") or 0)
    total_rooms = len(rooms)
    fragmentation: list[dict[str, Any]] = []
    if (
        utilization_info.get("available")
        and rooms_used_before > 1
        and active_day_minutes > 0
    ):
        # Screen moves in a deterministic sequence and update room use after
        # each accepted move. This prevents cyclic swaps where two moves are
        # individually attractive but cancel each other when both are applied.
        for session in sorted(
            session_list, key=lambda item: (item["room_id"] or 0, item["session_id"])
        ):
            activity = str(session.get("activity_type") or "").casefold()
            if (
                session["online"]
                or session["room_id"] is None
                or session["invalid_slot"]
                or activity not in ("lecture", "section", "lab")
            ):
                continue
            source_room_id = session["room_id"]
            if room_session_counts[source_room_id] != 1:
                continue
            if rooms_used_current <= 1:
                break
            source_room = room_by_id.get(source_room_id)
            if source_room is None or not source_room.get("room_type"):
                continue
            current_preferred = (
                str(source_room["room_type"]).casefold() == activity
            )
            candidates: list[tuple[int, int, dict[str, Any], bool]] = []
            for target_room in rooms:
                if target_room["id"] == source_room_id:
                    continue
                if room_session_counts[target_room["id"]] <= 0:
                    continue
                if not target_room.get("room_type"):
                    continue
                if not _room_fits(target_room, session):
                    continue
                target_preferred = (
                    str(target_room["room_type"]).casefold() == activity
                )
                # Never lower room-type suitability just to raise utilization.
                if target_preferred < current_preferred:
                    continue
                intervals = room_intervals.get((target_room["id"], session["day"]), [])
                if any(
                    other_id != session["session_id"]
                    and _overlaps((start, end), session["window"])
                    for start, end, other_id in intervals
                ):
                    continue
                candidates.append(
                    (0 if target_preferred else 1, target_room["id"], target_room, target_preferred)
                )
            if not candidates:
                continue
            candidates.sort(key=lambda item: (item[0], item[1]))
            _, _, target_room, target_preferred = candidates[0]
            rooms_used_after_move = rooms_used_current - 1
            available_before = rooms_used_current * active_day_minutes
            available_after = rooms_used_after_move * active_day_minutes
            utilization_before = 100.0 * occupied_minutes / available_before
            utilization_after = 100.0 * occupied_minutes / available_after
            coverage_before = (
                100.0 * rooms_used_current / total_rooms if total_rooms else 0.0
            )
            coverage_after = (
                100.0 * rooms_used_after_move / total_rooms if total_rooms else 0.0
            )
            fragmentation.append(
                {
                    "session": session_label(session),
                    "course": session["course_code"],
                    "activity": session["activity_type"].title(),
                    "day": day_name(session["day"]),
                    "period": session_period(session),
                    "groups": sorted(group_label(group) for group in session["groups"]),
                    "instructor": session["instructor_name"],
                    "from_room": source_room["name"],
                    "from_room_type": source_room["room_type"],
                    "to_room": target_room["name"],
                    "to_room_type": target_room["room_type"],
                    "students_unchanged": True,
                    "instructors_unchanged": True,
                    "room_type_suitability_effect": (
                        "improved"
                        if target_preferred and not current_preferred
                        else "unchanged"
                    ),
                    "hard_constraints_screened": [
                        "Target room is free at the same day and period.",
                        "Target room capacity fits the session.",
                        "Target room type satisfies the hard activity rule.",
                        "Day, period, instructor, and student groups stay the same.",
                    ],
                    "rooms_used_before": rooms_used_current,
                    "rooms_used_after": rooms_used_after_move,
                    "room_coverage_before_percent": round(coverage_before, 1),
                    "room_coverage_after_percent": round(coverage_after, 1),
                    "utilization_before_percent": round(utilization_before, 1),
                    "utilization_after_percent": round(utilization_after, 1),
                    "utilization_gain_percentage_points": round(
                        utilization_after - utilization_before, 1
                    ),
                    "duration_minutes": session["duration"],
                }
            )
            room_session_counts[source_room_id] = 0
            room_session_counts[target_room["id"]] += 1
            room_intervals[(target_room["id"], session["day"])].append(
                (session["start"], session["end"], session["session_id"])
            )
            rooms_used_current = rooms_used_after_move
    if fragmentation:
        rooms_used_after = rooms_used_current
        available_after = rooms_used_after * active_day_minutes
        utilization_after_all = 100.0 * occupied_minutes / available_after
        utilization_before = float(utilization_info.get("utilization_percent") or 0.0)
        gain_all = max(0.0, utilization_after_all - utilization_before)
        findings.append(
            {
                "key": "avoidable_resource_fragmentation",
                "type": "opportunity",
                "perspective": "university",
                "related_metric": None,
                "category": "Room use",
                "severity": "low",
                "priority_score": float(len(fragmentation)),
                "title": (
                    f"{len(fragmentation)} room(s) used by one class can be freed "
                    "without changing student or instructor timetables"
                ),
                "what_is_wrong": (
                    "Optional room cleanup, not a quality issue: "
                    "some rooms host only one class while another matching "
                    "room is already in use and free on the same day and period."
                ),
                "evidence": (
                    f"The timetable uses {rooms_used_before} of {total_rooms} rooms "
                    f"and room usage is "
                    f"{float(utilization_info.get('utilization_percent') or 0.0):.1f}% "
                    "(not scored). "
                    f"{len(fragmentation)} listed class(es) can move to a room that is "
                    "already in use on the same day and period, with enough seats, "
                    "the right room type, and no drop in room type match. "
                    "Student and instructor timetables do not change."
                ),
                "where": "See the affected classes, current rooms, and suggested rooms below.",
                "who_affected": (
                    "No student or instructor timetable changes. Only the room "
                    "changes for the listed classes. University "
                    f"operations can free {len(fragmentation)} room(s) from "
                    "active use."
                ),
                "why_it_happens": (
                    "A class uses a room that no other class uses, while a matching "
                    "room that is already in use is free at that period."
                ),
                "recommendation": (
                    "Review the listed room moves for the same period in the given order "
                    "in the timetable editor. Confirm each room is free in practice; "
                    "room calendars are not stored. Do not apply a move if it would "
                    "lower room type match or clash with another change."
                ),
                "expected_benefit": (
                    f"Can free up to {len(fragmentation)} room(s) from the rooms in use "
                    f"and raise room usage from "
                    f"{utilization_before:.1f}% to about {utilization_after_all:.1f}% "
                    f"(+{gain_all:.1f} percentage points) if all listed moves are "
                    "applied. It does not change the quality score, because rooms used "
                    "and room usage are not scored. Moves are checked in order. "
                    "Check again after each change."
                ),
                "affected": fragmentation,
                "affected_count": len(fragmentation),
            }
        )

    # ------------------------------------------------------------------
    # Instructor gap opportunity: a conflict-free move fills an idle gap.
    # ------------------------------------------------------------------
    gap_opportunities: list[dict[str, Any]] = []
    for (instructor_id, day), day_sessions in instructor_day_sessions.items():
        if len(day_sessions) < 2:
            continue
        occupied_slot_ids: set[int] = set()
        for session in day_sessions:
            occupied_slot_ids.update(session["covered_slot_ids"])
        index_map = slot_index_by_day.get(day, {})
        indices = sorted(
            {index_map[slot_id] for slot_id in occupied_slot_ids if slot_id in index_map}
        )
        if not indices:
            continue
        missing_indices = sorted(set(range(indices[0], indices[-1] + 1)) - set(indices))
        if not missing_indices:
            continue
        missing_slot_ids = {
            slots_by_day[day][index]["id"]
            for index in missing_indices
            if index < len(slots_by_day.get(day, []))
        }
        missing_periods = [
            format_period(slot["start"], slot["end"])
            for slot in slots_by_day.get(day, [])
            if slot["id"] in missing_slot_ids
        ]
        old_target_idle = _instructor_idle_minutes(day_sessions)
        old_source_idle_by_day = {
            other_day: _instructor_idle_minutes(other_sessions)
            for (other_instructor, other_day), other_sessions in instructor_day_sessions.items()
            if other_instructor == instructor_id and other_day != day
        }
        movable: list[dict[str, Any]] = []
        for (other_instructor, other_day), other_sessions in instructor_day_sessions.items():
            if other_instructor != instructor_id or other_day == day:
                continue
            for session in other_sessions:
                for (
                    candidate_slot_id,
                    candidate_day,
                    candidate_start,
                    candidate_end,
                    candidate_duration,
                ) in feasible_alternatives.get(session["session_id"], []):
                    if candidate_day != day or candidate_slot_id not in missing_slot_ids:
                        continue
                    source_without = [
                        item
                        for item in other_sessions
                        if item["session_id"] != session["session_id"]
                    ]
                    new_source_idle = _instructor_idle_minutes(source_without)
                    target_with = [
                        *day_sessions,
                        {
                            "window": (candidate_start, candidate_end),
                            "duration": candidate_duration,
                        },
                    ]
                    new_target_idle = _instructor_idle_minutes(target_with)
                    old_source_idle = old_source_idle_by_day.get(other_day, 0)
                    net_change = (
                        (new_source_idle - old_source_idle)
                        + (new_target_idle - old_target_idle)
                    )
                    if net_change >= 0:
                        continue
                    movable.append(
                        {
                            "session": session_label(session),
                            "from_day": day_name(session["day"]),
                            "from_period": session_period(session),
                            "to_day": day_name(candidate_day),
                            "to_period": format_period(candidate_start, candidate_end),
                            "idle_minutes_reduced": -net_change,
                        }
                    )
        if not movable:
            continue
        movable.sort(key=lambda item: (-item["idle_minutes_reduced"], item["session"]))
        instructor = day_sessions[0]["instructor_name"]
        gap_opportunities.append(
            {
                "instructor": instructor,
                "day": day_name(day),
                "idle_gap_minutes": old_target_idle,
                "idle_periods": missing_periods,
                "movable_sessions": movable[:5],
                "movable_session_count": len(movable),
                "best_idle_minutes_reduced": movable[0]["idle_minutes_reduced"],
            }
        )
    if gap_opportunities:
        gap_opportunities.sort(
            key=lambda item: (-item["best_idle_minutes_reduced"], item["instructor"])
        )
        total_fillable = sum(item["best_idle_minutes_reduced"] for item in gap_opportunities)
        findings.append(
            {
                "key": "instructor_gap_opportunity",
                "type": "opportunity",
                "perspective": "instructors",
                "related_metric": "instructor_schedule_compactness",
                "category": "Instructor timetable",
                "severity": "medium",
                "priority_score": round(total_fillable / 60.0, 1),
                "title": (
                    f"{len(gap_opportunities)} instructor day gap(s) can be reduced "
                    "by moves with no clashes"
                ),
                "what_is_wrong": (
                    "These instructor days have free periods between the first and "
                    "last class. At least one class on another day of the same "
                    "instructor has a checked option inside a gap."
                ),
                "evidence": (
                    f"{len(gap_opportunities)} instructor day(s) have free gaps and "
                    "at least one checked class move that reduces total free time. "
                    "The best single move in each gap reduces free time by the amount shown."
                ),
                "where": "See the affected instructor days, gaps, and candidate classes.",
                "who_affected": "The listed instructors and their students.",
                "why_it_happens": (
                    "Classes that could sit closer together have free "
                    "periods between them. The builder could not close the gap "
                    "without giving up other quality goals or breaking required rules."
                ),
                "recommendation": (
                    "Review the listed moves one at a time and apply them in the "
                    "timetable editor. Each move was checked for clashes and "
                    "student group daily rules, but the full builder is still the "
                    "final check."
                ),
                "expected_benefit": (
                    f"The listed best single moves could reduce instructor free time by "
                    f"up to {total_fillable} minutes per week in total. Moves can affect "
                    "each other, so check again after each change."
                ),
                "affected": gap_opportunities,
                "affected_count": len(gap_opportunities),
            }
        )

    # ------------------------------------------------------------------
    # Sudden/deep constraint check: sessions with very few alternatives.
    # ------------------------------------------------------------------
    if constrained_sessions:
        constrained_sessions.sort(
            key=lambda item: (item["alternatives"], item["eligible_periods_checked"], item["session"])
        )
        top_blockers = ", ".join(
            f"{BLOCKER_LABELS.get(key, key.replace('_', ' ').title())} ({count})"
            for key, count in blocker_totals.most_common(4)
        )
        findings.append(
            {
                "key": "low_scheduling_flexibility",
                "type": "suspected_constraint",
                "perspective": "university",
                "related_metric": None,
                "category": "Freedom to move classes",
                "severity": (
                    "high"
                    if len(constrained_sessions) >= max(2, len(session_list) * 0.2)
                    else "medium"
                ),
                "priority_score": round(
                    100.0 * len(constrained_sessions) / max(1, len(session_list)), 1
                ),
                "title": (
                    f"{len(constrained_sessions)} class(es) have at most one other period "
                    "that passes the checks"
                ),
                "what_is_wrong": (
                    "These classes have zero or one other period that passes the "
                    "room and daily rule checks. They are hard to move without "
                    "breaking another class or rule."
                ),
                "evidence": (
                    f"Checked every other valid period for each class. "
                    f"{len(constrained_sessions)} of {len(session_list)} classes have "
                    f"at most one other valid period; average other periods per "
                    f"class is {total_alternatives / len(session_list):.2f}. "
                    f"Most common limits: {top_blockers or 'few valid periods'}."
                ),
                "where": "See the affected classes, groups, instructors, and limits.",
                "who_affected": (
                    "The listed classes, their student groups, instructors, and rooms."
                ),
                "why_it_happens": (
                    "Other periods are blocked by the listed rules. These "
                    "are observed limits, not proof that one rule alone is "
                    "the cause. Some options fail several rules at once."
                ),
                "recommendation": (
                    "Use this list as your priority list for manual review. To give "
                    "classes more options, loosen a fixed limit (for example add suitable "
                    "rooms or periods) or review a required rule with the academic office. "
                    "The full builder must check any move."
                ),
                "expected_benefit": (
                    "Shows where quality gains are blocked by fixed limits. "
                    "More freedom to move classes does not directly change a score, but "
                    "it can unlock other quality gains."
                ),
                "affected": constrained_sessions,
                "affected_count": len(constrained_sessions),
            }
        )

    findings.sort(
        key=lambda item: (
            SEVERITY_ORDER.get(item.get("severity", "info"), 5),
            -float(item.get("priority_score") or 0.0),
            item.get("title", ""),
        )
    )

    return {
        "available": True,
        "finding_count": len(findings),
        "findings": findings,
        "resource_indicators": resource_summary,
        "flexibility": {
            "total_sessions": len(session_list),
            "constrained_sessions": len(constrained_sessions),
            "average_direct_alternatives": (
                round(total_alternatives / len(session_list), 2)
                if session_list
                else 0
            ),
            "blocker_counts": [
                {
                    "key": key,
                    "label": BLOCKER_LABELS.get(key, key.replace("_", " ").title()),
                    "count": count,
                }
                for key, count in blocker_totals.most_common()
            ],
        },
        "limitations": [
            "This check finds visible ideas and limits. It does not prove that a move passes every daily rule or that no better timetable exists.",
            "Other periods are checked for room, instructor, and student group clashes, plus the daily class limits, the limit on days on campus, the no-gap rule, and the minimum course rule. The full builder must still check any move.",
            "Gap-filling moves and room moves are compared one at a time. Moves can affect each other. Check again after each manual change.",
            "Rooms used and room usage are for information only, not scored. A room move is suggested only when a move in the same period frees a room used by one class, keeps student and instructor timetables the same, passes the rule check, and does not lower room type match.",
            "Room capacity is a required rule only. It is not scored and is not suggested as a quality gain.",
            "The reasons given are likely explanations based on the saved timetable, not proof of one single cause.",
        ],
    }


def build_quality_diagnostics(
    components: list[dict[str, Any]],
    stakeholder_weights: dict[str, int] | None = None,
    overall_score_valid: bool = True,
    metric_details: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build prioritized, evidence-based findings for quality components."""
    stakeholder_weights = stakeholder_weights or {
        "students": 35,
        "instructors": 30,
        "university": 35,
    }
    metric_details = metric_details or {}
    findings: list[dict[str, Any]] = []

    for component in components:
        key = str(component.get("key", "unknown"))
        label = str(component.get("label") or key.replace("_", " ").title())
        category = str(component.get("category", ""))
        status = component.get("status")
        detail = metric_details.get(key, {})
        affected = detail.get("affected") or []
        explanation = component.get("explanation") or ""
        weight = float(component.get("weight") or 0.0)

        if status == "incomplete":
            findings.append(
                {
                    "key": key,
                    "category": category,
                    "perspective": category,
                    "type": "incomplete_data",
                    "related_metric": key,
                    "severity": "critical",
                    "priority_score": 1000.0,
                    "title": detail.get("title") or f"Cannot check {label}",
                    "what_is_wrong": (
                        "This metric cannot be calculated reliably because required "
                        "timetable data is missing or not valid."
                    ),
                    "evidence": detail.get("evidence") or explanation,
                    "where": detail.get("where") or "See the data issues shown on the page.",
                    "who_affected": detail.get("who_affected") or "",
                    "why_it_happens": detail.get("why_it_happens")
                    or "Class, student group, room, or time-slot data is incomplete.",
                    "recommendation": detail.get("recommendation")
                    or "Fix the missing or invalid timetable data, then check again.",
                    "expected_benefit": (
                        "No overall score estimate is available until this metric can "
                        "be scored."
                    ),
                    "affected": affected,
                    "affected_count": len(affected),
                    "score": None,
                    "target_score_percent": 100.0,
                    "potential_overall_points": None,
                }
            )
            continue

        if status != "complete":
            continue
        score_value = component.get("score")
        if score_value is None:
            continue
        score = float(score_value)
        if score >= QUALITY_FINDING_THRESHOLD:
            continue

        category_weight = stakeholder_weights.get(category)
        potential_points = (
            (category_weight / 100.0)
            * (weight / 100.0)
            * (100.0 - score)
            if overall_score_valid and category_weight is not None and weight > 0
            else None
        )
        if score < CRITICAL_SCORE_THRESHOLD:
            severity = "critical"
        elif score < 65.0:
            severity = "high"
        elif score < 80.0:
            severity = "medium"
        else:
            severity = "low"
        if potential_points is not None:
            expected_benefit = (
                f"Up to {potential_points:.1f} points on the overall score if this "
                "metric reaches 100 and every other metric stays the same "
                f"({category_weight}% area weight × {weight:.0f}% metric weight "
                f"× {100.0 - score:.1f} missing points). This is the highest possible "
                "gain, not a guaranteed gain."
            )
        else:
            expected_benefit = (
                "The overall score is hidden, so an overall point estimate "
                "cannot be given. The metric score itself shows the size of the gap."
            )
        findings.append(
            {
                "key": key,
                "category": category,
                "perspective": category,
                "type": "measured_weakness",
                "related_metric": key,
                "severity": severity,
                "priority_score": round(
                    potential_points
                    if potential_points is not None
                    else (100.0 - score) * (weight / 100.0),
                    2,
                ),
                "title": detail.get("title") or f"{label} is below the target",
                "what_is_wrong": detail.get("what_is_wrong")
                or f"{label} scored {score:.1f} out of 100.",
                "evidence": detail.get("evidence") or explanation,
                "where": detail.get("where") or "",
                "who_affected": detail.get("who_affected") or "",
                "why_it_happens": detail.get("why_it_happens")
                or "The saved timetable layout lowers this score.",
                "recommendation": detail.get("recommendation")
                or "Review the affected items and improve this score where the rules allow.",
                "expected_benefit": expected_benefit,
                "affected": affected,
                "affected_count": len(affected),
                "score": round(score, 1),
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
            0 if item["type"] == "incomplete_data" else 1,
            -float(item.get("priority_score") or 0.0),
            SEVERITY_ORDER.get(item.get("severity", "info"), 5),
        )
    )

    return {
        "available": True,
        "finding_count": len(findings),
        "findings": findings,
        "limitations": [
            "Issues describe measured weaknesses in the saved timetable. They do not prove that a suggested change is valid or that no better timetable exists.",
            "Expected points use each metric's set weight and assume all other metrics stay the same. They are the highest possible gain, not predicted results.",
            "Scheduling rule violations hide the overall score and are reported separately from quality issues.",
            "Student class load uses data by student group, built from academic term plus group number, because individual student enrollments are not stored.",
            "Room usage assumes every room is free in every defined period because room calendars are not stored.",
            "Instructor availability is limited to the stored Friday-available flag. Preferred teaching days and locations are not stored.",
            "A metric that cannot be measured is skipped in its area average and lowers the highest possible overall score instead of adding points.",
        ],
    }
