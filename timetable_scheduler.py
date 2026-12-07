from __future__ import annotations

import logging
import os
import time as _time
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

try:
    from ortools.sat.python import cp_model
except (ImportError, OSError):
    cp_model = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Room:
    room_id: int
    capacity: int
    room_type: str | None = None


@dataclass(frozen=True)
class TimeSlot:
    time_slot_id: int
    day_of_week: int
    start_minute: int
    end_minute: int


@dataclass(frozen=True)
class Session:
    session_id: int
    instructor_id: int | None
    group_ids: tuple[int, ...]
    student_count: int
    activity_type: str | None = None
    friday_available: bool = False
    online: bool = False
    course_id: int | None = None
    group_sizes: tuple[int, ...] = ()


@dataclass(frozen=True)
class Assignment:
    session_id: int
    room_id: int | None
    time_slot_id: int


class ScheduleInfeasibleError(ValueError):
    pass


class ScheduleTimeoutError(TimeoutError):
    pass


MAX_DAILY_SESSIONS = 4
MIN_DAILY_COURSES = 3
MAX_ATTENDANCE_DAYS = 5
# Total wall-clock budget for the whole call (model building + every solve).
MAX_SOLVE_SECONDS = float(os.getenv("TIMETABLE_MAX_SOLVE_SECONDS", "120"))
FRIDAY = 5
SATURDAY = 6


def is_seconded_lecture(session: Session) -> bool:
    return session.friday_available and session.activity_type == "lecture"


def _room_class_key(room: Room) -> tuple[int, str | None]:
    # Two rooms with the same capacity and type are interchangeable for every
    # session, so the model only decides *how many* rooms of a class are busy.
    return (
        room.capacity,
        room.room_type.casefold() if room.room_type is not None else None,
    )


def _room_fits(room_key: tuple[int, str | None], session: Session) -> bool:
    capacity, room_type = room_key
    activity_type = session.activity_type.casefold() if session.activity_type else None
    return capacity >= session.student_count and (
        room_type is None
        or activity_type is None
        or activity_type == "section"
        or room_type == activity_type
    )


def _room_type_fits(room_key: tuple[int, str | None], session: Session) -> bool:
    _, room_type = room_key
    activity_type = session.activity_type.casefold() if session.activity_type else None
    return (
        room_type is None
        or activity_type is None
        or activity_type == "section"
        or room_type == activity_type
    )


def _worker_count() -> int:
    configured = os.getenv("TIMETABLE_SOLVER_WORKERS")
    if configured and configured.isdigit() and int(configured) > 0:
        return int(configured)
    # 8 is the size of CP-SAT's default search portfolio; more rarely helps and
    # oversubscribes small containers that report the host's CPU count.
    return min(max(os.cpu_count() or 4, 4), 8)


def _make_solver(time_limit: float) -> Any:
    if cp_model is None:
        raise ScheduleInfeasibleError("Google OR-Tools is not installed or available on this system.")
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max(time_limit, 1.0)
    try:
        solver.parameters.num_workers = _worker_count()
    except AttributeError:  # older OR-Tools
        solver.parameters.num_search_workers = _worker_count()
    solver.parameters.random_seed = 0
    if os.getenv("TIMETABLE_SOLVER_LOG") == "1":
        solver.parameters.log_search_progress = True
    return solver


def _assign_rooms(
    placements: list[tuple[Session, TimeSlot, TimeSlot | None, tuple[int, str | None]]],
    rooms_by_class: dict[tuple[int, str | None], list[Room]],
    locked_room_ids: Mapping[int, int] | None = None,
) -> dict[int, int]:
    """Assign concrete rooms while preserving every explicitly locked room."""
    locked_room_ids = dict(locked_room_ids or {})
    by_class: dict[tuple[int, str | None], list[tuple[int, int, int]]] = defaultdict(list)
    for session, slot, second_slot, class_key in placements:
        base = slot.day_of_week * 1440
        end_slot = second_slot or slot
        by_class[class_key].append(
            (base + slot.start_minute, base + end_slot.end_minute, session.session_id)
        )

    room_for_session: dict[int, int] = {}
    for class_key, items in by_class.items():
        rooms = rooms_by_class[class_key]
        room_by_id = {room.room_id: room for room in rooms}
        # Store all already-reserved intervals per physical room. Fixed rooms are
        # reserved first so an earlier flexible session cannot consume a room
        # needed by a later locked session.
        intervals_by_room: dict[int, list[tuple[int, int]]] = {
            room.room_id: [] for room in rooms
        }
        for start, end, session_id in items:
            fixed_room_id = locked_room_ids.get(session_id)
            if fixed_room_id is None:
                continue
            if fixed_room_id not in room_by_id:
                raise ScheduleInfeasibleError(
                    f"Locked room {fixed_room_id} is not compatible with session {session_id}. "
                    "Unlock the session or choose a compatible room."
                )
            if any(
                start < existing_end and existing_start < end
                for existing_start, existing_end in intervals_by_room[fixed_room_id]
            ):
                raise ScheduleInfeasibleError(
                    f"Locked room {fixed_room_id} has overlapping locked sessions. "
                    "Unlock one of them or choose a different room."
                )
            intervals_by_room[fixed_room_id].append((start, end))
            room_for_session[session_id] = fixed_room_id

        for start, end, session_id in sorted(items):
            if session_id in locked_room_ids:
                continue
            for room in rooms:
                if all(
                    not (start < existing_end and existing_start < end)
                    for existing_start, existing_end in intervals_by_room[room.room_id]
                ):
                    intervals_by_room[room.room_id].append((start, end))
                    room_for_session[session_id] = room.room_id
                    break
            else:  # pragma: no cover - the CP-SAT model makes this unreachable
                raise ScheduleInfeasibleError(
                    "Could not assign rooms to the generated timetable."
                )
    return room_for_session


def generate_schedule(
    sessions: Sequence[Session],
    rooms: Sequence[Room],
    time_slots: Sequence[TimeSlot],
    locked_time_slots: Mapping[int, int] | None = None,
    locked_room_ids: Mapping[int, int] | None = None,
) -> list[Assignment]:
    """Assign each session a compatible room and time without resource conflicts."""
    if not sessions:
        return []

    started = _time.monotonic()
    deadline = started + MAX_SOLVE_SECONDS
    locked_time_slots = dict(locked_time_slots or {})
    locked_room_ids = dict(locked_room_ids or {})
    session_ids = {session.session_id for session in sessions}
    unknown_locked_sessions = (set(locked_time_slots) | set(locked_room_ids)) - session_ids
    if unknown_locked_sessions:
        raise ScheduleInfeasibleError(
            "Some locked timetable sessions no longer exist in the current offerings. "
            "Review or remove those locks before generating again."
        )

    slots_by_day: dict[int, list[TimeSlot]] = {}
    for slot in time_slots:
        slots_by_day.setdefault(slot.day_of_week, []).append(slot)
    for day_slots in slots_by_day.values():
        day_slots.sort(key=lambda slot: (slot.start_minute, slot.end_minute))
    next_slot_by_id = {
        first.time_slot_id: second
        for day_slots in slots_by_day.values()
        for first, second in zip(day_slots, day_slots[1:])
    }

    def course_of(session: Session) -> int:
        return session.course_id if session.course_id is not None else session.session_id

    # ------------------------------------------------------------------
    # Eligibility (identical rules to the previous implementation)
    # ------------------------------------------------------------------
    slots_by_session: dict[int, list[TimeSlot]] = {}
    second_slots_by_session: dict[int, dict[int, TimeSlot]] = {}
    for session in sessions:
        eligible_slots = [
            slot
            for slot in time_slots
            if (
                slot.day_of_week in (FRIDAY, SATURDAY)
                if is_seconded_lecture(session) and not session.online
                else slot.day_of_week != FRIDAY or session.friday_available
            )
        ]
        second_slots = (
            {
                slot.time_slot_id: next_slot_by_id[slot.time_slot_id]
                for slot in eligible_slots
                if slot.time_slot_id in next_slot_by_id
            }
            if is_seconded_lecture(session) and not session.online
            else {}
        )
        if is_seconded_lecture(session) and not session.online:
            eligible_slots = [
                slot for slot in eligible_slots if slot.time_slot_id in second_slots
            ]
        locked_slot_id = locked_time_slots.get(session.session_id)
        if locked_slot_id is not None:
            eligible_slots = [
                slot for slot in eligible_slots
                if slot.time_slot_id == locked_slot_id
            ]
        if not eligible_slots:
            if locked_slot_id is not None:
                raise ScheduleInfeasibleError(
                    f"Locked session {session.session_id} cannot be placed in its saved "
                    "period under the current teaching rules. Unlock it or choose a "
                    "different period."
                )
            detail = (
                f"Session {session.session_id} has no eligible teaching slots; "
                "Friday is available only to seconded instructors."
            )
            if is_seconded_lecture(session) and not session.online:
                detail += (
                    " Offline seconded lectures must be on Friday or Saturday "
                    "and need two consecutive periods."
                )
            raise ScheduleInfeasibleError(detail)
        slots_by_session[session.session_id] = eligible_slots
        second_slots_by_session[session.session_id] = second_slots

    # Room classes: rooms with identical (capacity, type) are interchangeable.
    rooms_by_class: dict[tuple[int, str | None], list[Room]] = defaultdict(list)
    for room in rooms:
        rooms_by_class[_room_class_key(room)].append(room)
    classes_by_session: dict[int, list[tuple[int, str | None]]] = {}
    room_by_id = {room.room_id: room for room in rooms}
    for session in sessions:
        if session.online:
            if session.session_id in locked_room_ids:
                raise ScheduleInfeasibleError(
                    f"Online session {session.session_id} cannot be locked to a physical room."
                )
            classes_by_session[session.session_id] = []
            continue
        fixed_room_id = locked_room_ids.get(session.session_id)
        if fixed_room_id is not None:
            fixed_room = room_by_id.get(fixed_room_id)
            if fixed_room is None or not _room_fits(_room_class_key(fixed_room), session):
                raise ScheduleInfeasibleError(
                    f"Locked room {fixed_room_id} is unavailable or incompatible with "
                    f"session {session.session_id}. Unlock it or choose a compatible room."
                )
            compatible = [_room_class_key(fixed_room)]
        else:
            compatible = [key for key in rooms_by_class if _room_fits(key, session)]
        if not compatible:
            type_compatible = [
                key for key in rooms_by_class if _room_type_fits(key, session)
            ]
            if type_compatible:
                largest_capacity = max(key[0] for key in type_compatible)
                raise ScheduleInfeasibleError(
                    f"Session {session.session_id} ({session.activity_type or 'activity'}, "
                    f"{session.student_count} students) needs a compatible room with "
                    f"capacity >= {session.student_count}; the largest compatible room "
                    f"has capacity {largest_capacity}."
                )
            raise ScheduleInfeasibleError(
                f"Session {session.session_id} ({session.activity_type or 'activity'}) "
                "has no room of a compatible type."
            )
        classes_by_session[session.session_id] = compatible

    # Periods a session occupies when it starts in `slot` (the slot itself,
    # plus the following one for two-period lectures).
    def occupied_ids(session: Session, slot: TimeSlot) -> tuple[int, ...]:
        second = second_slots_by_session[session.session_id].get(slot.time_slot_id)
        if second is None:
            return (slot.time_slot_id,)
        return (slot.time_slot_id, second.time_slot_id)

    # ------------------------------------------------------------------
    # Indexes (built once instead of re-scanning every session per group/day)
    # ------------------------------------------------------------------
    sessions_by_group: dict[int, list[Session]] = defaultdict(list)
    weekly_group_courses: dict[int, set[int]] = defaultdict(set)
    for session in sessions:
        for group_id in set(session.group_ids):
            sessions_by_group[group_id].append(session)
            weekly_group_courses[group_id].add(course_of(session))

    if cp_model is None:
        raise ScheduleInfeasibleError("Google OR-Tools is not installed or available on this system.")

    model = cp_model.CpModel()
    slot_variables: dict[int, dict[int, cp_model.IntVar]] = {}
    # (session_id, slot_id) -> [(class_key, var)]
    room_variables: dict[tuple[int, int], list[tuple[tuple[int, str | None], cp_model.IntVar]]] = {}
    group_slot_variables: dict[tuple[int, int], list[cp_model.IntVar]] = defaultdict(list)
    instructor_slot_variables: dict[tuple[int, int], list[cp_model.IntVar]] = defaultdict(list)
    class_slot_variables: dict[tuple[tuple[int, str | None], int], list[cp_model.IntVar]] = defaultdict(list)
    group_day_variables: dict[tuple[int, int], list[cp_model.IntVar]] = defaultdict(list)
    group_course_day_variables: dict[tuple[int, int, int], list[cp_model.IntVar]] = defaultdict(list)
    instructor_day_variables: dict[tuple[int, int], list[cp_model.IntVar]] = defaultdict(list)
    group_daily_duration_terms: dict[tuple[int, int], list[Any]] = defaultdict(list)
    instructor_daily_duration_terms: dict[tuple[int, int], list[Any]] = defaultdict(list)
    instructor_day_candidates: dict[tuple[int, int], list[tuple[Any, int, int, int]]] = defaultdict(list)
    capacity_waste_terms: list[Any] = []

    slot_by_id = {item.time_slot_id: item for item in time_slots}
    for session in sessions:
        session_id = session.session_id
        course_id = course_of(session)
        slot_variables[session_id] = {}
        choices = []
        for slot in slots_by_session[session_id]:
            selected = model.NewBoolVar("")
            slot_variables[session_id][slot.time_slot_id] = selected
            choices.append(selected)
            covered = occupied_ids(session, slot)
            day = slot.day_of_week
            teaching_duration = sum(
                slot_by_id[slot_id].end_minute - slot_by_id[slot_id].start_minute
                for slot_id in covered
            )
            occupied_end = slot_by_id[covered[-1]].end_minute

            if session.instructor_id is not None:
                instructor_day_key = (session.instructor_id, day)
                instructor_day_variables[instructor_day_key].append(selected)
                instructor_daily_duration_terms[instructor_day_key].append(
                    selected * teaching_duration
                )
                instructor_day_candidates[instructor_day_key].append(
                    (selected, slot.start_minute, occupied_end, teaching_duration)
                )
                for slot_id in covered:
                    instructor_slot_variables[(session.instructor_id, slot_id)].append(selected)
            for group_id in set(session.group_ids):
                group_day_key = (group_id, day)
                group_day_variables[group_day_key].append(selected)
                group_daily_duration_terms[group_day_key].append(selected * teaching_duration)
                group_course_day_variables[(group_id, course_id, day)].append(selected)
                for slot_id in covered:
                    group_slot_variables[(group_id, slot_id)].append(selected)

            if not session.online:
                options = []
                for class_key in classes_by_session[session_id]:
                    room_var = model.NewBoolVar("")
                    options.append(room_var)
                    room_variables.setdefault((session_id, slot.time_slot_id), []).append(
                        (class_key, room_var)
                    )
                    for slot_id in covered:
                        class_slot_variables[(class_key, slot_id)].append(room_var)
                    capacity_waste_terms.append(
                        room_var
                        * max(0, class_key[0] - session.student_count)
                        * teaching_duration
                    )
                # Picking this period means picking exactly one room class.
                model.Add(sum(options) == selected)
        model.AddExactlyOne(choices)

    # ------------------------------------------------------------------
    # Resource conflicts: at most one session per period (booleans only)
    # ------------------------------------------------------------------
    for variables in group_slot_variables.values():
        if len(variables) > 1:
            model.AddAtMostOne(variables)
    for variables in instructor_slot_variables.values():
        if len(variables) > 1:
            model.AddAtMostOne(variables)
    for (class_key, _), variables in class_slot_variables.items():
        room_count = len(rooms_by_class[class_key])
        if len(variables) > room_count:
            if room_count == 1:
                model.AddAtMostOne(variables)
            else:
                model.Add(sum(variables) <= room_count)
    for variables in instructor_day_variables.values():
        if len(variables) > MAX_DAILY_SESSIONS:
            model.Add(sum(variables) <= MAX_DAILY_SESSIONS)

    # ------------------------------------------------------------------
    # Student-group daily rules
    # ------------------------------------------------------------------
    group_presence_variables: dict[tuple[int, int], cp_model.IntVar] = {}
    for group_id in sessions_by_group:
        group_attendance_days = []
        group_courses = weekly_group_courses[group_id]
        for day, day_slots in slots_by_day.items():
            daily_session_variables = group_day_variables.get((group_id, day))
            if not daily_session_variables:
                continue

            # present <=> at least one session on this day (as clauses)
            present = model.NewBoolVar("")
            group_presence_variables[(group_id, day)] = present
            for variable in daily_session_variables:
                model.AddImplication(variable, present)
            model.AddBoolOr([present.Not(), *daily_session_variables])
            if len(daily_session_variables) > MAX_DAILY_SESSIONS:
                model.Add(sum(daily_session_variables) <= MAX_DAILY_SESSIONS)
            group_attendance_days.append(present)

            # active[slot] <=> the group is busy in that period
            active_by_slot: list[cp_model.IntVar] = []
            for slot in day_slots:
                possible = group_slot_variables.get((group_id, slot.time_slot_id))
                active = model.NewBoolVar("")
                if possible:
                    for variable in possible:
                        model.AddImplication(variable, active)
                    model.AddBoolOr([active.Not(), *possible])
                else:
                    model.Add(active == 0)
                active_by_slot.append(active)

            # No idle gaps inside a day: busy, free, busy is forbidden.
            for first in range(len(active_by_slot)):
                for last in range(first + 2, len(active_by_slot)):
                    for missing in range(first + 1, last):
                        model.AddBoolOr(
                            [
                                active_by_slot[first].Not(),
                                active_by_slot[last].Not(),
                                active_by_slot[missing],
                            ]
                        )

            # Minimum number of distinct courses on a attended day.
            if day != FRIDAY and len(group_courses) >= MIN_DAILY_COURSES:
                daily_course_variables = []
                for course_id in group_courses:
                    course_variables = group_course_day_variables.get(
                        (group_id, course_id, day)
                    )
                    if not course_variables:
                        continue
                    course_present = model.NewBoolVar("")
                    for variable in course_variables:
                        model.AddImplication(variable, course_present)
                    model.AddBoolOr([course_present.Not(), *course_variables])
                    daily_course_variables.append(course_present)
                model.Add(sum(daily_course_variables) >= MIN_DAILY_COURSES).OnlyEnforceIf(
                    present
                )

        if group_attendance_days:
            model.Add(sum(group_attendance_days) <= MAX_ATTENDANCE_DAYS)

    # ------------------------------------------------------------------
    # Soft quality objective (hard constraints above remain unchanged)
    # ------------------------------------------------------------------
    objective_terms: list[Any] = []
    objective_scale = 1_000_000

    # Student daily workload balance: minimize pairwise differences in total
    # teaching minutes, comparing only days on which the cohort is present.
    group_day_keys: dict[int, list[int]] = defaultdict(list)
    for group_id, day in group_day_variables:
        group_day_keys[group_id].append(day)
    group_size_by_id: dict[int, int] = defaultdict(lambda: 1)
    for session in sessions:
        for index, group_id in enumerate(session.group_ids):
            size = session.group_sizes[index] if index < len(session.group_sizes) else 1
            group_size_by_id[group_id] = max(group_size_by_id[group_id], int(size))
    total_student_cohort_weight = sum(
        group_size_by_id[group_id] for group_id in group_day_keys
    ) or 1
    for group_id, days in group_day_keys.items():
        pair_count = len(days) * (len(days) - 1) // 2
        student_balance_coefficient = max(
            1,
            int(
                12 * objective_scale * group_size_by_id[group_id]
                / (1440 * total_student_cohort_weight * max(1, pair_count))
            ),
        )
        for index, first_day in enumerate(days):
            for second_day in days[index + 1 :]:
                difference = model.NewIntVar(0, 1440, "student_daily_workload_diff")
                both_days_active = [
                    group_presence_variables[(group_id, first_day)],
                    group_presence_variables[(group_id, second_day)],
                ]
                first_minutes = sum(group_daily_duration_terms[(group_id, first_day)])
                second_minutes = sum(group_daily_duration_terms[(group_id, second_day)])
                model.Add(difference >= first_minutes - second_minutes).OnlyEnforceIf(
                    both_days_active
                )
                model.Add(difference >= second_minutes - first_minutes).OnlyEnforceIf(
                    both_days_active
                )
                objective_terms.append(difference * student_balance_coefficient)

    # Attendance efficiency: fewer distinct attendance days per logical group.
    attendance_coefficients = {
        group_id: max(
            1,
            int(
                11 * objective_scale * group_size_by_id[group_id]
                / ((MAX_ATTENDANCE_DAYS - 1) * total_student_cohort_weight)
            ),
        )
        for group_id in group_day_keys
    }
    objective_terms.extend(
        presence * attendance_coefficients[group_id]
        for (group_id, _), presence in group_presence_variables.items()
    )

    # Course distribution: penalize selected pairs of repeated sessions whose
    # cyclic weekly gap in either direction is shorter than 24 hours.
    course_streams: dict[tuple[int, int, str, bool], list[Session]] = defaultdict(list)
    for group_id, group_sessions in sessions_by_group.items():
        for session in group_sessions:
            course_streams[(
                group_id,
                course_of(session),
                (session.activity_type or "").casefold(),
                bool(is_seconded_lecture(session) and not session.online),
            )].append(session)
    course_pair_weight = sum(
        (len(stream) * (len(stream) - 1) // 2) * group_size_by_id[group_id]
        for (group_id, _, _, _), stream in course_streams.items()
    ) or 1
    week_minutes = 7 * 1440
    for (group_id, _, _, _), stream in course_streams.items():
        course_gap_coefficient = max(
            1,
            int(
                10 * objective_scale * group_size_by_id[group_id]
                / (1440 * course_pair_weight)
            ),
        )
        for first_index, first_session in enumerate(stream):
            for second_session in stream[first_index + 1 :]:
                for first_slot in slots_by_session[first_session.session_id]:
                    first_var = slot_variables[first_session.session_id][first_slot.time_slot_id]
                    first_covered = occupied_ids(first_session, first_slot)
                    first_start = first_slot.day_of_week * 1440 + first_slot.start_minute
                    first_end = (
                        first_slot.day_of_week * 1440
                        + slot_by_id[first_covered[-1]].end_minute
                    )
                    for second_slot in slots_by_session[second_session.session_id]:
                        second_var = slot_variables[second_session.session_id][second_slot.time_slot_id]
                        second_covered = occupied_ids(second_session, second_slot)
                        second_start = second_slot.day_of_week * 1440 + second_slot.start_minute
                        second_end = (
                            second_slot.day_of_week * 1440
                            + slot_by_id[second_covered[-1]].end_minute
                        )
                        first_to_second = (second_start - first_end) % week_minutes
                        second_to_first = (first_start - second_end) % week_minutes
                        spacing_deficit = max(0, 1440 - first_to_second) + max(
                            0, 1440 - second_to_first
                        )
                        if spacing_deficit <= 0:
                            continue
                        both_selected = model.NewBoolVar("course_sessions_too_close")
                        model.AddBoolAnd([first_var, second_var]).OnlyEnforceIf(
                            both_selected
                        )
                        model.AddBoolOr(
                            [first_var.Not(), second_var.Not(), both_selected]
                        )
                        objective_terms.append(
                            both_selected * spacing_deficit * course_gap_coefficient
                        )

    # Instructor daily workload balance and compactness.
    instructor_day_presence: dict[tuple[int, int], cp_model.IntVar] = {}
    instructor_day_keys: dict[int, list[int]] = defaultdict(list)
    for instructor_id, day in instructor_day_variables:
        instructor_day_keys[instructor_id].append(day)
        variables = instructor_day_variables[(instructor_id, day)]
        present = model.NewBoolVar("instructor_present_day")
        instructor_day_presence[(instructor_id, day)] = present
        for variable in variables:
            model.AddImplication(variable, present)
        model.AddBoolOr([present.Not(), *variables])

    instructor_count = max(1, len(instructor_day_keys))
    for instructor_id, days in instructor_day_keys.items():
        pair_count = len(days) * (len(days) - 1) // 2
        instructor_balance_coefficient = max(
            1,
            int(18 * objective_scale / (1440 * instructor_count * max(1, pair_count))),
        )
        for index, first_day in enumerate(days):
            for second_day in days[index + 1 :]:
                difference = model.NewIntVar(0, 1440, "instructor_daily_workload_diff")
                both_days_active = [
                    instructor_day_presence[(instructor_id, first_day)],
                    instructor_day_presence[(instructor_id, second_day)],
                ]
                first_minutes = sum(
                    instructor_daily_duration_terms[(instructor_id, first_day)]
                )
                second_minutes = sum(
                    instructor_daily_duration_terms[(instructor_id, second_day)]
                )
                model.Add(difference >= first_minutes - second_minutes).OnlyEnforceIf(
                    both_days_active
                )
                model.Add(difference >= second_minutes - first_minutes).OnlyEnforceIf(
                    both_days_active
                )
                objective_terms.append(difference * instructor_balance_coefficient)

    instructor_days_per_person: dict[int, int] = defaultdict(int)
    for instructor_id, _ in instructor_day_candidates:
        instructor_days_per_person[instructor_id] += 1
    for (instructor_id, day), candidates in instructor_day_candidates.items():
        compactness_coefficient = max(
            1,
            int(
                15 * objective_scale
                / (720 * instructor_count * max(1, instructor_days_per_person[instructor_id]))
            ),
        )
        first_start = model.NewIntVar(0, 1440, "instructor_first_start")
        last_end = model.NewIntVar(0, 1440, "instructor_last_end")
        model.Add(last_end >= first_start)
        for selected, start_minute, end_minute, _ in candidates:
            model.Add(first_start <= start_minute + 1440 * (1 - selected))
            model.Add(last_end >= end_minute - 1440 * (1 - selected))
        teaching_minutes = sum(
            selected * duration for selected, _, _, duration in candidates
        )
        idle_minutes = model.NewIntVar(0, 1440, "instructor_idle_minutes")
        model.Add(idle_minutes == last_end - first_start - teaching_minutes)
        objective_terms.append(idle_minutes * compactness_coefficient)

    # Room capacity efficiency: prefer the smallest compatible room class.
    # The denominator (scheduled seat-hours) varies with the chosen room, so
    # this is an integer-scaled wasted-seat-minute surrogate.
    max_room_capacity = max((room.capacity for room in rooms), default=1)
    total_physical_minutes = sum(
        max(
            sum(
                slot_by_id[slot_id].end_minute - slot_by_id[slot_id].start_minute
                for slot_id in occupied_ids(session, slot)
            )
            for slot in slots_by_session[session.session_id]
        )
        for session in sessions
        if not session.online
    )
    room_capacity_coefficient = max(
        1,
        int(
            17 * objective_scale
            / max(1, max_room_capacity * max(1, total_physical_minutes))
        ),
    )
    objective_terms.extend(
        term * room_capacity_coefficient for term in capacity_waste_terms
    )

    # Room time utilization is intentionally not an objective: with all rooms
    # assumed available in every slot and a fixed set of sessions, occupied
    # room-minutes are constant regardless of the selected placements.
    if objective_terms:
        model.Minimize(sum(objective_terms))

    built = _time.monotonic()
    logger.info(
        "timetable model built in %.2fs (%d sessions)", built - started, len(sessions)
    )

    def timeout_error() -> ScheduleTimeoutError:
        return ScheduleTimeoutError(
            f"Could not find a valid timetable within {MAX_SOLVE_SECONDS:g} seconds. "
            "Reduce the number of sessions or add more eligible rooms and time slots, "
            "then try again."
        )

    remaining = deadline - built
    if remaining <= 0:
        raise timeout_error()

    # Seconded lectures may go on Friday or Saturday freely: single solve.
    solver = _make_solver(remaining)
    status = solver.Solve(model)
    logger.info("timetable solve: %s in %.2fs", solver.StatusName(status), solver.WallTime())

    if status == cp_model.UNKNOWN:
        raise timeout_error()
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        detail = "No valid timetable exists for these sessions, rooms, and time slots."
        if any(is_seconded_lecture(session) for session in sessions):
            detail += (
                " Seconded lectures are restricted to Friday or Saturday, and "
                "offline lectures need two consecutive periods."
            )
        raise ScheduleInfeasibleError(detail)

    # ------------------------------------------------------------------
    # Read the solution, then turn room classes into concrete rooms
    # ------------------------------------------------------------------
    chosen_slot: dict[int, TimeSlot] = {}
    placements = []
    for session in sessions:
        slot = next(
            slot
            for slot in slots_by_session[session.session_id]
            if solver.BooleanValue(slot_variables[session.session_id][slot.time_slot_id])
        )
        chosen_slot[session.session_id] = slot
        if session.online:
            continue
        class_key = next(
            key
            for key, variable in room_variables[(session.session_id, slot.time_slot_id)]
            if solver.BooleanValue(variable)
        )
        second = second_slots_by_session[session.session_id].get(slot.time_slot_id)
        placements.append((session, slot, second, class_key))

    room_for_session = _assign_rooms(
        placements, rooms_by_class, locked_room_ids=locked_room_ids
    )
    logger.info("timetable total %.2fs", _time.monotonic() - started)
    return [
        Assignment(
            session.session_id,
            room_for_session.get(session.session_id),
            chosen_slot[session.session_id].time_slot_id,
        )
        for session in sessions
    ]
