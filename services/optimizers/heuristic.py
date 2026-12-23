from __future__ import annotations

import time as _time
from collections import defaultdict
from typing import TYPE_CHECKING, Mapping, Sequence

from services.optimizers.base import BaseTimetableOptimizer
from services.optimizers.registry import register_optimizer
from timetable_scheduler import (
    Assignment,
    MAX_ATTENDANCE_DAYS,
    MAX_DAILY_SESSIONS,
    Room,
    ScheduleInfeasibleError,
    ScheduleTimeoutError,
    Session,
    TimeSlot,
    is_seconded_lecture,
)

FRIDAY = 5
SATURDAY = 6


@register_optimizer
class HeuristicBacktrackingOptimizer(BaseTimetableOptimizer):
    """Heuristic Backtracking & Constraint Propagation Optimizer.

    Uses Most-Constrained-Variable-First (MCVF) and Least-Constraining-Value (LCV)
    heuristics. Runs in pure Python without third-party solver dependencies.
    """

    id = "heuristic_backtracking"
    name = "Fast Method"
    description = (
        "Builds a valid timetable quickly with a simple step-by-step method. "
        "Useful as a fast baseline. Supports only the Balanced Strategy."
    )

    def generate_schedule(
        self,
        sessions: Sequence[Session],
        rooms: Sequence[Room],
        time_slots: Sequence[TimeSlot],
        locked_time_slots: Mapping[int, int] | None = None,
        locked_room_ids: Mapping[int, int] | None = None,
        optimization_mode: str = "balanced",
    ) -> list[Assignment]:
        if (optimization_mode or "balanced").strip().lower() != "balanced":
            raise ValueError(
                "The Fast Method supports only the Balanced Strategy."
            )
        start_time = _time.time()
        timeout_seconds = 15.0

        if not sessions:
            return []
        if not time_slots:
            raise ScheduleInfeasibleError("No teaching periods are available.")

        # Pre-validate room feasibility for in-person sessions
        in_person_sessions = [s for s in sessions if not s.online]
        for s in in_person_sessions:
            has_fitting_room = any(
                r.capacity >= s.student_count and (r.room_type is None or r.room_type.upper() == (s.activity_type or "").upper())
                for r in rooms
            )
            if not has_fitting_room:
                raise ScheduleInfeasibleError(
                    f"Class {s.session_id} has {s.student_count} students and type {s.activity_type}, "
                    f"but no matching room has enough seats."
                )

        # Build consecutive slot pairs for seconded double periods
        slot_map = {slot.time_slot_id: slot for slot in time_slots}
        slots_by_day = defaultdict(list)
        for slot in time_slots:
            slots_by_day[slot.day_of_week].append(slot)
        for day in slots_by_day:
            slots_by_day[day].sort(key=lambda x: x.start_minute)

        next_slot_map: dict[int, int | None] = {}
        for day, dslots in slots_by_day.items():
            for i in range(len(dslots) - 1):
                next_slot_map[dslots[i].time_slot_id] = dslots[i + 1].time_slot_id
            if dslots:
                next_slot_map[dslots[-1].time_slot_id] = None

        # Sort sessions by difficulty / constraint tightness (MCVF):
        # 1. Seconded offline lectures first (need double periods on Friday/Saturday)
        # 2. In-person with largest group count
        # 3. Largest student counts
        def session_difficulty(s: Session) -> tuple[int, int, int]:
            is_seconded = is_seconded_lecture(s) and not s.online
            return (
                0 if is_seconded else 1,
                -len(s.group_ids),
                -s.student_count,
            )

        sorted_sessions = sorted(sessions, key=session_difficulty)

        # State tracking structures
        instructor_busy: dict[tuple[int, int], int] = {}  # (instructor_id, slot_id) -> session_id
        group_busy: dict[tuple[int, int], int] = {}       # (group_id, slot_id) -> session_id
        room_busy: dict[tuple[int, int], int] = {}        # (room_id, slot_id) -> session_id

        instructor_day_count = defaultdict(lambda: defaultdict(int))  # instructor -> day -> count
        group_day_count = defaultdict(lambda: defaultdict(int))       # group -> day -> count
        group_days_attended = defaultdict(set)                        # group -> set of days

        assignments: dict[int, tuple[int | None, int]] = {}

        def can_assign(
            s: Session,
            slot_id: int,
            room: Room | None,
        ) -> bool:
            slot = slot_map[slot_id]
            is_seconded = is_seconded_lecture(s) and not s.online

            # Friday rules
            if slot.day_of_week == FRIDAY and not s.friday_available:
                return False

            # Seconded offline lecture double-period check
            second_slot_id = None
            if is_seconded:
                if slot.day_of_week not in (FRIDAY, SATURDAY):
                    return False
                second_slot_id = next_slot_map.get(slot_id)
                if second_slot_id is None:
                    return False

            slots_to_check = [slot_id] if second_slot_id is None else [slot_id, second_slot_id]

            # Check instructor availability & daily limits
            if s.instructor_id is not None:
                if any((s.instructor_id, sid) in instructor_busy for sid in slots_to_check):
                    return False
                if instructor_day_count[s.instructor_id][slot.day_of_week] + len(slots_to_check) > MAX_DAILY_SESSIONS:
                    return False

            # Check group availability & daily limits & rest days
            for gid in s.group_ids:
                if any((gid, sid) in group_busy for sid in slots_to_check):
                    return False
                if group_day_count[gid][slot.day_of_week] + len(slots_to_check) > MAX_DAILY_SESSIONS:
                    return False
                new_days = group_days_attended[gid] | {slot.day_of_week}
                if len(new_days) > MAX_ATTENDANCE_DAYS:
                    return False

            # Check room availability & fit
            if s.online:
                return True
            else:
                if room is None:
                    return False
                if room.capacity < s.student_count:
                    return False
                if room.room_type and s.activity_type and room.room_type.upper() != s.activity_type.upper():
                    return False
                if any((room.room_id, sid) in room_busy for sid in slots_to_check):
                    return False

            return True

        def place_session(s: Session, slot_id: int, room: Room | None):
            slot = slot_map[slot_id]
            is_seconded = is_seconded_lecture(s) and not s.online
            slots_used = [slot_id]
            if is_seconded:
                second_slot_id = next_slot_map.get(slot_id)
                if second_slot_id is not None:
                    slots_used.append(second_slot_id)

            if s.instructor_id is not None:
                for sid in slots_used:
                    instructor_busy[(s.instructor_id, sid)] = s.session_id
                instructor_day_count[s.instructor_id][slot.day_of_week] += len(slots_used)

            for gid in s.group_ids:
                for sid in slots_used:
                    group_busy[(gid, sid)] = s.session_id
                group_day_count[gid][slot.day_of_week] += len(slots_used)
                group_days_attended[gid].add(slot.day_of_week)

            if room is not None:
                for sid in slots_used:
                    room_busy[(room.room_id, sid)] = s.session_id

            assignments[s.session_id] = (room.room_id if room else None, slot_id)

        def remove_session(s: Session, slot_id: int, room: Room | None):
            slot = slot_map[slot_id]
            is_seconded = is_seconded_lecture(s) and not s.online
            slots_used = [slot_id]
            if is_seconded:
                second_slot_id = next_slot_map.get(slot_id)
                if second_slot_id is not None:
                    slots_used.append(second_slot_id)

            if s.instructor_id is not None:
                for sid in slots_used:
                    instructor_busy.pop((s.instructor_id, sid), None)
                instructor_day_count[s.instructor_id][slot.day_of_week] -= len(slots_used)

            for gid in s.group_ids:
                for sid in slots_used:
                    group_busy.pop((gid, sid), None)
                group_day_count[gid][slot.day_of_week] -= len(slots_used)
                if group_day_count[gid][slot.day_of_week] <= 0:
                    group_days_attended[gid].discard(slot.day_of_week)

            if room is not None:
                for sid in slots_used:
                    room_busy.pop((room.room_id, sid), None)

            assignments.pop(s.session_id, None)

        def backtrack(index: int) -> bool:
            if _time.time() - start_time > timeout_seconds:
                raise ScheduleTimeoutError("The Fast Method ran out of time.")

            if index == len(sorted_sessions):
                return True

            s = sorted_sessions[index]

            # Candidate rooms (sorted by least surplus capacity to preserve larger rooms)
            candidate_rooms: list[Room | None]
            if s.online:
                candidate_rooms = [None]
            else:
                suitable_rooms = [
                    r for r in rooms
                    if r.capacity >= s.student_count
                    and (r.room_type is None or r.room_type.upper() == (s.activity_type or "").upper())
                ]
                candidate_rooms = sorted(suitable_rooms, key=lambda r: r.capacity)

            # Candidate slots
            candidate_slots = time_slots
            is_seconded = is_seconded_lecture(s) and not s.online
            if is_seconded:
                candidate_slots = [sl for sl in time_slots if sl.day_of_week in (FRIDAY, SATURDAY)]

            for slot in candidate_slots:
                for r in candidate_rooms:
                    if can_assign(s, slot.time_slot_id, r):
                        place_session(s, slot.time_slot_id, r)
                        if backtrack(index + 1):
                            return True
                        remove_session(s, slot.time_slot_id, r)

            return False

        if not backtrack(0):
            raise ScheduleInfeasibleError("The Fast Method could not find a timetable without clashes. Try the Best Quality (CP-SAT) method.")

        return [
            Assignment(session_id, room_id, slot_id)
            for session_id, (room_id, slot_id) in assignments.items()
        ]
