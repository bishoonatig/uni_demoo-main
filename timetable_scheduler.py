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

BALANCED_MODE = "balanced"
INSTRUCTOR_FOCUSED_MODE = "instructor_focused"
INSTRUCTOR_LONG_SPAN_THRESHOLD = 360  # minutes

# Objective profiles only change soft priorities. Hard constraints below are
# shared by every mode. Balanced weights are the original weights, unchanged.
OPTIMIZATION_MODES: dict[str, dict[str, Any]] = {
    BALANCED_MODE: {
        "id": BALANCED_MODE,
        "name": "Balanced Strategy",
        "description": (
            "Balances student needs, instructor needs, and "
            "university room use."
        ),
        "uses_fairness": False,
        "objective_weights": {
            "student_daily_balance": 12,
            "student_attendance_days": 11,
            "student_daily_intensity": 10,
            "course_meeting_spacing": 10,
            "instructor_teaching_days": 8,
            "instructor_daily_balance": 18,
            "instructor_compactness": 15,
            "instructor_daily_intensity": 0,
            "instructor_long_span": 0,
            "instructor_isolated_day": 0,
            "fairness_worst_weekly_idle": 0,
            "fairness_worst_teaching_days": 0,
            "fairness_worst_daily_span": 0,
            "room_type_suitability": 8,
            "seconded_friday_preference": 3,
        },
    },
    INSTRUCTOR_FOCUSED_MODE: {
        "id": INSTRUCTOR_FOCUSED_MODE,
        "name": "Instructor-Focused Strategy",
        "description": (
            "Gives priority to fewer gaps for instructors, fewer teaching days, "
            "balanced daily teaching loads, and fair treatment of all "
            "instructors, while keeping student needs safe."
        ),
        "uses_fairness": True,
        "objective_weights": {
            "student_daily_balance": 12,
            "student_attendance_days": 12,
            "student_daily_intensity": 18,
            "course_meeting_spacing": 8,
            "instructor_teaching_days": 36,
            "instructor_daily_balance": 26,
            "instructor_compactness": 50,
            "instructor_daily_intensity": 120,
            "instructor_long_span": 10,
            "instructor_isolated_day": 24,
            "fairness_worst_weekly_idle": 24,
            "fairness_worst_teaching_days": 20,
            "fairness_worst_daily_span": 14,
            "room_type_suitability": 8,
            "seconded_friday_preference": 3,
        },
    },
}


def get_optimization_mode(
    optimization_mode: str | None,
) -> tuple[str, dict[str, Any]]:
    """Return the normalized mode id and profile, or raise ValueError."""
    mode_id = (optimization_mode or BALANCED_MODE).strip().lower() or BALANCED_MODE
    if mode_id not in OPTIMIZATION_MODES:
        available = ", ".join(repr(key) for key in OPTIMIZATION_MODES)
        raise ValueError(
            f"Unknown scheduling strategy '{mode_id}'. Available: {available}"
        )
    return mode_id, OPTIMIZATION_MODES[mode_id]


def list_optimization_modes() -> list[dict[str, Any]]:
    """Return metadata for all optimization modes for the frontend UI."""
    return [
        {
            "id": profile["id"],
            "name": profile["name"],
            "description": profile["description"],
            "is_default": profile["id"] == BALANCED_MODE,
            "uses_fairness": profile["uses_fairness"],
            "objective_weights": dict(profile["objective_weights"]),
        }
        for profile in OPTIMIZATION_MODES.values()
    ]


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
        raise ScheduleInfeasibleError("The CP-SAT build method is not available on this system.")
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
                    f"Locked room {fixed_room_id} does not fit class {session_id}. "
                    "Unlock the class or choose a compatible room."
                )
            if any(
                start < existing_end and existing_start < end
                for existing_start, existing_end in intervals_by_room[fixed_room_id]
            ):
                raise ScheduleInfeasibleError(
                    f"Locked room {fixed_room_id} has two locked classes at the same time. "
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
    optimization_mode: str = BALANCED_MODE,
) -> list[Assignment]:
    """Assign each session a compatible room and time without resource conflicts."""
    mode_id, mode_profile = get_optimization_mode(optimization_mode)
    weights = mode_profile["objective_weights"]
    logger.info("timetable optimization mode: %s", mode_id)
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
            "Some locked classes no longer match the current course offerings. "
            "Review or remove those locks before you build the timetable again."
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
                    f"Locked class {session.session_id} cannot be placed in its saved "
                    "period under the current rules. Unlock it or choose a "
                    "different period."
                )
            detail = (
                f"Class {session.session_id} has no valid teaching period; "
                "Friday is available only to seconded instructors."
            )
            if is_seconded_lecture(session) and not session.online:
                detail += (
                    " In-person seconded lectures must be on Friday or Saturday "
                    "and need two periods in a row."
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
                    f"Online class {session.session_id} cannot be locked to a physical room."
                )
            classes_by_session[session.session_id] = []
            continue
        fixed_room_id = locked_room_ids.get(session.session_id)
        if fixed_room_id is not None:
            fixed_room = room_by_id.get(fixed_room_id)
            if fixed_room is None or not _room_fits(_room_class_key(fixed_room), session):
                raise ScheduleInfeasibleError(
                    f"Locked room {fixed_room_id} is not available or does not fit "
                    f"class {session.session_id}. Unlock it or choose a compatible room."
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
                    f"Class {session.session_id} ({session.activity_type or 'activity'}, "
                    f"{session.student_count} students) needs a room with "
                    f"capacity >= {session.student_count}; the largest matching room "
                    f"has {largest_capacity} seats."
                )
            raise ScheduleInfeasibleError(
                f"Class {session.session_id} ({session.activity_type or 'activity'}) "
                "has no room of the right type."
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
        raise ScheduleInfeasibleError("The CP-SAT build method is not available on this system.")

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
    room_type_mismatch_terms: list[Any] = []
    seconded_saturday_choices: list[Any] = []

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
            if (
                is_seconded_lecture(session)
                and not session.online
                and day == SATURDAY
            ):
                seconded_saturday_choices.append(selected)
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
                    if (
                        session.activity_type is not None
                        and session.activity_type.casefold() == "section"
                        and class_key[1] is not None
                        and class_key[1] != "section"
                    ):
                        room_type_mismatch_terms.append(room_var * teaching_duration)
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
    mode_weights = weights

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
                mode_weights["student_daily_balance"]
                * objective_scale
                * group_size_by_id[group_id]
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
                mode_weights["student_attendance_days"]
                * objective_scale
                * group_size_by_id[group_id]
                / ((MAX_ATTENDANCE_DAYS - 1) * total_student_cohort_weight)
            ),
        )
        for group_id in group_day_keys
    }
    objective_terms.extend(
        presence * attendance_coefficients[group_id]
        for (group_id, _), presence in group_presence_variables.items()
    )

    # Student daily workload intensity: penalize minutes above 300 per day.
    for (group_id, day), terms in group_daily_duration_terms.items():
        excess = model.NewIntVar(0, 1440, "student_daily_intensity_excess")
        model.Add(excess >= sum(terms) - 300)
        intensity_coefficient = max(
            1,
            int(
                mode_weights["student_daily_intensity"]
                * objective_scale
                * group_size_by_id[group_id]
                / (240 * total_student_cohort_weight)
            ),
        )
        objective_terms.append(excess * intensity_coefficient)

    # Course distribution: encourage repeated meetings to approach the ideal
    # cyclic start-to-start separation W/k by penalizing pairs closer than W/k.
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
        stream_size = len(stream)
        if stream_size < 2:
            continue
        ideal_gap = max(1, week_minutes // stream_size)
        course_gap_coefficient = max(
            1,
            int(
                mode_weights["course_meeting_spacing"]
                * objective_scale
                * group_size_by_id[group_id]
                / (max(1440, ideal_gap) * course_pair_weight)
            ),
        )
        for first_index, first_session in enumerate(stream):
            for second_session in stream[first_index + 1 :]:
                for first_slot in slots_by_session[first_session.session_id]:
                    first_var = slot_variables[first_session.session_id][first_slot.time_slot_id]
                    first_start = first_slot.day_of_week * 1440 + first_slot.start_minute
                    for second_slot in slots_by_session[second_session.session_id]:
                        second_var = slot_variables[second_session.session_id][second_slot.time_slot_id]
                        second_start = second_slot.day_of_week * 1440 + second_slot.start_minute
                        clockwise = (second_start - first_start) % week_minutes
                        separation = min(clockwise, week_minutes - clockwise)
                        spacing_deficit = max(0, ideal_gap - separation)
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

    total_instructor_day_options = max(1, len(instructor_day_presence))
    instructor_day_coefficient = max(
        1,
        int(mode_weights["instructor_teaching_days"] * objective_scale / total_instructor_day_options),
    )
    objective_terms.extend(
        presence * instructor_day_coefficient
        for presence in instructor_day_presence.values()
    )

    instructor_count = max(1, len(instructor_day_keys))
    for instructor_id, days in instructor_day_keys.items():
        pair_count = len(days) * (len(days) - 1) // 2
        instructor_balance_coefficient = max(
            1,
            int(
                mode_weights["instructor_daily_balance"]
                * objective_scale
                / (1440 * instructor_count * max(1, pair_count))
            ),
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
    instructor_idle_by_instructor: dict[int, list[Any]] = defaultdict(list)
    instructor_day_spans: dict[tuple[int, int], Any] = {}
    needs_span_variable = (
        mode_weights["instructor_long_span"] > 0
        or mode_weights["fairness_worst_daily_span"] > 0
    )
    for (instructor_id, day), candidates in instructor_day_candidates.items():
        compactness_coefficient = max(
            1,
            int(
                mode_weights["instructor_compactness"]
                * objective_scale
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
        instructor_idle_by_instructor[instructor_id].append(idle_minutes)

        if mode_weights["instructor_daily_intensity"] > 0:
            # Avoid concentrating an instructor's whole weekly load on one day.
            # The penalty starts above 300 teaching minutes (three 100-minute
            # sessions) and peaks at 540 minutes, matching the student comfort
            # scale used by the quality assessment.
            daily_excess = model.NewIntVar(
                0, 1440, "instructor_daily_intensity_excess"
            )
            model.Add(daily_excess >= teaching_minutes - 300)
            daily_intensity_coefficient = max(
                1,
                int(
                    mode_weights["instructor_daily_intensity"]
                    * objective_scale
                    / (
                        240
                        * instructor_count
                        * max(1, instructor_days_per_person[instructor_id])
                    )
                ),
            )
            objective_terms.append(daily_excess * daily_intensity_coefficient)

        if needs_span_variable:
            span = model.NewIntVar(0, 1440, "instructor_day_span")
            model.Add(span == last_end - first_start)
            instructor_day_spans[(instructor_id, day)] = span
            if mode_weights["instructor_long_span"] > 0:
                long_span_excess = model.NewIntVar(0, 1440, "instructor_long_span_excess")
                model.Add(long_span_excess >= span - INSTRUCTOR_LONG_SPAN_THRESHOLD)
                long_span_coefficient = max(
                    1,
                    int(
                        mode_weights["instructor_long_span"]
                        * objective_scale
                        / (
                            240
                            * instructor_count
                            * max(1, instructor_days_per_person[instructor_id])
                        )
                    ),
                )
                objective_terms.append(long_span_excess * long_span_coefficient)

    # Instructor-focused extras: isolated single-session teaching days and
    # minimax fairness terms that protect the worst-placed instructor.
    if mode_weights["instructor_isolated_day"] > 0:
        isolated_days: list[Any] = []
        for (instructor_id, day), variables in instructor_day_variables.items():
            present = instructor_day_presence[(instructor_id, day)]
            single = model.NewBoolVar("instructor_isolated_day")
            model.Add(sum(variables) <= 1).OnlyEnforceIf(single)
            model.Add(sum(variables) >= 2).OnlyEnforceIf([present, single.Not()])
            model.AddImplication(single, present)
            isolated_days.append(single)
        isolated_coefficient = max(
            1,
            int(
                mode_weights["instructor_isolated_day"]
                * objective_scale
                / max(1, total_instructor_day_options)
            ),
        )
        objective_terms.extend(
            single * isolated_coefficient for single in isolated_days
        )

    if (
        mode_weights["fairness_worst_weekly_idle"] > 0
        and instructor_idle_by_instructor
    ):
        worst_weekly_idle = model.NewIntVar(
            0, 7 * 1440, "worst_instructor_weekly_idle"
        )
        for idle_variables in instructor_idle_by_instructor.values():
            model.Add(worst_weekly_idle >= sum(idle_variables))
        worst_idle_coefficient = max(
            1,
            int(
                mode_weights["fairness_worst_weekly_idle"]
                * objective_scale
                / (7 * 720)
            ),
        )
        objective_terms.append(worst_weekly_idle * worst_idle_coefficient)

    if (
        mode_weights["fairness_worst_teaching_days"] > 0
        and instructor_day_keys
    ):
        worst_teaching_days = model.NewIntVar(
            0, 7, "worst_instructor_teaching_days"
        )
        for instructor_id, days in instructor_day_keys.items():
            model.Add(
                worst_teaching_days
                >= sum(
                    instructor_day_presence[(instructor_id, day)]
                    for day in days
                )
            )
        worst_days_coefficient = max(
            1,
            int(
                mode_weights["fairness_worst_teaching_days"]
                * objective_scale
                / 7
            ),
        )
        objective_terms.append(worst_teaching_days * worst_days_coefficient)

    if mode_weights["fairness_worst_daily_span"] > 0 and instructor_day_spans:
        worst_daily_span = model.NewIntVar(
            0, 1440, "worst_instructor_daily_span"
        )
        for span in instructor_day_spans.values():
            model.Add(worst_daily_span >= span)
        worst_span_coefficient = max(
            1,
            int(
                mode_weights["fairness_worst_daily_span"]
                * objective_scale
                / 1440
            ),
        )
        objective_terms.append(worst_daily_span * worst_span_coefficient)

    # Room type suitability: prefer the room type intended for the activity.
    # Room capacity remains a hard constraint only; it is not part of the soft
    # quality objective because the quality assessment excludes capacity.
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
    room_type_coefficient = max(
        1,
        int(
            mode_weights["room_type_suitability"]
            * objective_scale
            / max(1, total_physical_minutes)
        ),
    )
    objective_terms.extend(
        term * room_type_coefficient for term in room_type_mismatch_terms
    )

    # Documented rule: seconded offline lectures use Friday whenever possible.
    if seconded_saturday_choices:
        saturday_coefficient = max(
            1,
            int(
                mode_weights["seconded_friday_preference"]
                * objective_scale
                / max(1, len(sessions))
            ),
        )
        objective_terms.extend(
            choice * saturday_coefficient for choice in seconded_saturday_choices
        )

    # Room coverage and room-time utilization are descriptive only. They are not
    # scored and are not part of the soft objective, so the solver never favors
    # fewer rooms or fewer global in-person days just to raise utilization.
    if objective_terms:
        model.Minimize(sum(objective_terms))

    built = _time.monotonic()
    logger.info(
        "timetable model built in %.2fs (%d sessions)", built - started, len(sessions)
    )

    def timeout_error() -> ScheduleTimeoutError:
        return ScheduleTimeoutError(
            f"Could not find a valid timetable within {MAX_SOLVE_SECONDS:g} seconds. "
            "Reduce the number of classes or add more suitable rooms and teaching periods, "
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
        detail = "No valid timetable exists for these classes, rooms, and teaching periods."
        if any(is_seconded_lecture(session) for session in sessions):
            detail += (
                " Seconded lectures must be on Friday or Saturday, and "
                "in-person lectures need two periods in a row."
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
