import json
import pathlib
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from api.routes.generate import generate, get_optimization_modes
from schemas.schedule import GenerateTimetableRequest
from services.generator_service import _generate_timetable_core
from services.optimizers import get_optimizer, list_optimizers
from timetable_scheduler import (
    BALANCED_MODE,
    FRIDAY,
    INSTRUCTOR_FOCUSED_MODE,
    MAX_ATTENDANCE_DAYS,
    MAX_DAILY_SESSIONS,
    OPTIMIZATION_MODES,
    Room,
    SATURDAY,
    ScheduleInfeasibleError,
    ScheduleTimeoutError,
    Session,
    TimeSlot,
    generate_schedule,
    get_optimization_mode,
    list_optimization_modes,
)

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent


def _minutes(timeslot):
    return timeslot.start_minute, timeslot.end_minute


def _instructor_days(assignments, slots_by_id, instructor_id, sessions_by_id):
    days = {}
    for assignment in assignments:
        session = sessions_by_id[assignment.session_id]
        if session.instructor_id != instructor_id:
            continue
        slot = slots_by_id[assignment.time_slot_id]
        days.setdefault(slot.day_of_week, []).append(slot)
    return days


def _build_pressure_scenario():
    """Instructor 10 can either follow each student group's day or consolidate.

    Each of four groups has two locked sessions with another instructor on its
    own day. Balanced keeps instructor 10 on four separate student days to save
    student attendance days. Instructor-focused consolidates instructor 10
    because instructor teaching days, isolated days, and fairness matter more.
    """
    days = [1, 2, 3, 4]
    slots = []
    slot_id = 1
    for day in days:
        for period in range(6):
            slots.append(
                TimeSlot(slot_id, day, 540 + period * 120, 640 + period * 120)
            )
            slot_id += 1
    rooms = [Room(room_id, 100, "LECTURE") for room_id in range(1, 9)]
    sessions = []
    locked = {}
    session_id = 1
    for group_index, day in enumerate(days):
        group_id = 100 + group_index
        other_instructor = 20 + group_index
        day_slot_ids = [
            slot.time_slot_id for slot in slots if slot.day_of_week == day
        ]
        for position in range(2):
            sessions.append(
                Session(
                    session_id,
                    other_instructor,
                    (group_id,),
                    20,
                    "lecture",
                    course_id=50 + group_index,
                    group_sizes=(20,),
                )
            )
            locked[session_id] = day_slot_ids[position]
            session_id += 1
    for group_index in range(4):
        sessions.append(
            Session(
                session_id,
                10,
                (100 + group_index,),
                20,
                "lecture",
                course_id=80 + group_index,
                group_sizes=(20,),
            )
        )
        session_id += 1
    # Extra single-session instructors make the balanced student-attendance
    # penalty dominate the low balanced instructor teaching-day weight.
    for index in range(12):
        day = days[index % 4]
        day_slot_ids = [
            slot.time_slot_id for slot in slots if slot.day_of_week == day
        ]
        sessions.append(
            Session(
                session_id,
                200 + index,
                (500 + index,),
                1,
                "lecture",
                course_id=300 + index,
                group_sizes=(1,),
            )
        )
        locked[session_id] = day_slot_ids[5]
        session_id += 1
    return sessions, rooms, slots, locked


class OptimizationModeProfileTests(unittest.TestCase):
    def test_both_modes_are_registered_with_balanced_as_default(self):
        modes = list_optimization_modes()
        self.assertEqual(
            [mode["id"] for mode in modes], [BALANCED_MODE, INSTRUCTOR_FOCUSED_MODE]
        )
        self.assertEqual(modes[0]["name"], "Balanced Strategy")
        self.assertEqual(modes[1]["name"], "Instructor-Focused Strategy")
        self.assertTrue(modes[0]["is_default"])
        self.assertFalse(modes[1]["is_default"])
        self.assertFalse(modes[0]["uses_fairness"])
        self.assertTrue(modes[1]["uses_fairness"])

    def test_mode_lookup_normalizes_input_and_rejects_unknown(self):
        self.assertEqual(get_optimization_mode(None)[0], BALANCED_MODE)
        self.assertEqual(get_optimization_mode(" ")[0], BALANCED_MODE)
        self.assertEqual(
            get_optimization_mode(" INSTRUCTOR_FOCUSED ")[0],
            INSTRUCTOR_FOCUSED_MODE,
        )
        with self.assertRaisesRegex(ValueError, "Unknown scheduling strategy"):
            get_optimization_mode("fastest")

    def test_instructor_focused_raises_instructor_weights_and_keeps_guardrails(self):
        balanced = OPTIMIZATION_MODES[BALANCED_MODE]["objective_weights"]
        focused = OPTIMIZATION_MODES[INSTRUCTOR_FOCUSED_MODE]["objective_weights"]
        # Balanced weights must remain the original values.
        self.assertEqual(
            balanced,
            {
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
        )
        for key in (
            "instructor_teaching_days",
            "instructor_daily_balance",
            "instructor_compactness",
        ):
            self.assertGreater(focused[key], balanced[key], key)
        for key in (
            "instructor_daily_intensity",
            "instructor_long_span",
            "instructor_isolated_day",
            "fairness_worst_weekly_idle",
            "fairness_worst_teaching_days",
            "fairness_worst_daily_span",
        ):
            self.assertEqual(balanced[key], 0, key)
            self.assertGreater(focused[key], 0, key)
        # Student guardrail weights stay active in the instructor-focused mode.
        for key in (
            "student_daily_balance",
            "student_attendance_days",
            "student_daily_intensity",
            "course_meeting_spacing",
        ):
            self.assertGreater(focused[key], 0, key)
        self.assertGreaterEqual(
            focused["student_daily_intensity"], balanced["student_daily_intensity"]
        )
        # University operations and seconded Friday preference are unchanged.
        self.assertEqual(
            focused["room_type_suitability"], balanced["room_type_suitability"]
        )
        self.assertEqual(
            focused["seconded_friday_preference"],
            balanced["seconded_friday_preference"],
        )

    def test_optimizer_metadata_reports_supported_modes(self):
        self.assertEqual(
            get_optimizer("cp_sat").supported_modes,
            (BALANCED_MODE, INSTRUCTOR_FOCUSED_MODE),
        )
        self.assertEqual(
            get_optimizer("heuristic_backtracking").supported_modes,
            (BALANCED_MODE,),
        )
        metadata = {item["id"]: item for item in list_optimizers()}
        self.assertIn(INSTRUCTOR_FOCUSED_MODE, metadata["cp_sat"]["supported_modes"])
        self.assertEqual(
            metadata["heuristic_backtracking"]["supported_modes"], [BALANCED_MODE]
        )
        self.assertEqual(list_optimizers()[0]["id"], "cp_sat")

    def test_heuristic_rejects_instructor_focused_mode(self):
        optimizer = get_optimizer("heuristic_backtracking")
        with self.assertRaisesRegex(ValueError, "Balanced Strategy"):
            optimizer.generate_schedule(
                [Session(1, 10, (100,), 20)],
                [Room(1, 30, "LECTURE")],
                [TimeSlot(1, 1, 540, 640)],
                optimization_mode=INSTRUCTOR_FOCUSED_MODE,
            )


class OptimizationModeApiTests(unittest.TestCase):
    def test_modes_route_returns_both_modes(self):
        payload = get_optimization_modes()
        self.assertEqual(
            [mode["id"] for mode in payload],
            [BALANCED_MODE, INSTRUCTOR_FOCUSED_MODE],
        )

    def test_generate_route_forwards_mode_and_defaults_to_balanced(self):
        sentinel = {"scheduled_sessions": 1}
        with patch("api.routes.generate.generate_timetable", return_value=sentinel) as mocked:
            response = generate(
                GenerateTimetableRequest(
                    optimizer="cp_sat", optimization_mode=INSTRUCTOR_FOCUSED_MODE
                )
            )
            self.assertIs(response, sentinel)
            mocked.assert_called_once_with(
                optimizer_id="cp_sat", optimization_mode=INSTRUCTOR_FOCUSED_MODE
            )
            generate(None)
            self.assertEqual(
                mocked.call_args.kwargs,
                {"optimizer_id": "cp_sat", "optimization_mode": BALANCED_MODE},
            )

    def test_request_schema_defaults_to_balanced(self):
        self.assertEqual(
            GenerateTimetableRequest().optimization_mode, BALANCED_MODE
        )
        self.assertEqual(
            GenerateTimetableRequest(
                optimization_mode=INSTRUCTOR_FOCUSED_MODE
            ).optimization_mode,
            INSTRUCTOR_FOCUSED_MODE,
        )

    def test_generator_rejects_unknown_mode_before_database_work(self):
        with self.assertRaises(HTTPException) as context:
            _generate_timetable_core(
                optimizer_id="cp_sat", optimization_mode="unknown_mode"
            )
        self.assertEqual(context.exception.status_code, 400)
        self.assertIn("Unknown scheduling strategy", context.exception.detail)

    def test_generator_rejects_unsupported_optimizer_mode_before_database_work(self):
        with self.assertRaises(HTTPException) as context:
            _generate_timetable_core(
                optimizer_id="heuristic_backtracking",
                optimization_mode=INSTRUCTOR_FOCUSED_MODE,
            )
        self.assertEqual(context.exception.status_code, 400)
        self.assertIn("not supported by the build method", context.exception.detail)


class OptimizationModeBehaviorTests(unittest.TestCase):
    def test_instructor_focused_reduces_teaching_days_and_isolated_days(self):
        sessions, rooms, slots, locked = _build_pressure_scenario()
        sessions_by_id = {session.session_id: session for session in sessions}
        slots_by_id = {slot.time_slot_id: slot for slot in slots}

        balanced = generate_schedule(
            sessions,
            rooms,
            slots,
            locked_time_slots=locked,
            optimization_mode=BALANCED_MODE,
        )
        focused = generate_schedule(
            sessions,
            rooms,
            slots,
            locked_time_slots=locked,
            optimization_mode=INSTRUCTOR_FOCUSED_MODE,
        )

        balanced_days = _instructor_days(balanced, slots_by_id, 10, sessions_by_id)
        focused_days = _instructor_days(focused, slots_by_id, 10, sessions_by_id)
        self.assertEqual(len(balanced_days), 4)
        self.assertLessEqual(len(focused_days), 2)
        self.assertLess(len(focused_days), len(balanced_days))
        self.assertEqual(sum(1 for day in balanced_days.values() if len(day) == 1), 4)
        self.assertLess(
            sum(1 for day in focused_days.values() if len(day) == 1),
            4,
        )
        # Locks and student guardrails remain intact in both modes.
        for assignments in (balanced, focused):
            assignment_by_session = {
                assignment.session_id: assignment for assignment in assignments
            }
            for session_id, slot_id in locked.items():
                self.assertEqual(
                    assignment_by_session[session_id].time_slot_id, slot_id
                )
        group_days = {}
        group_daily_minutes = {}
        for assignment in focused:
            slot = slots_by_id[assignment.time_slot_id]
            session = sessions_by_id[assignment.session_id]
            for group_id in session.group_ids:
                group_days.setdefault(group_id, set()).add(slot.day_of_week)
                key = (group_id, slot.day_of_week)
                group_daily_minutes[key] = (
                    group_daily_minutes.get(key, 0)
                    + slot.end_minute
                    - slot.start_minute
                )
        for days in group_days.values():
            self.assertLessEqual(len(days), MAX_ATTENDANCE_DAYS)
        for minutes in group_daily_minutes.values():
            self.assertLessEqual(minutes, 300)

    def test_instructor_focused_distributes_load_to_avoid_overloaded_day(self):
        rooms = [Room(room_id, 100, "LECTURE") for room_id in range(1, 7)]
        slots = []
        slot_id = 1
        for day in (1, 2):
            for period in range(6):
                slots.append(
                    TimeSlot(slot_id, day, 540 + period * 120, 640 + period * 120)
                )
                slot_id += 1
        sessions = [
            Session(index, 10, (200 + index,), 20, "lecture", course_id=index)
            for index in range(1, 5)
        ]
        slots_by_id = {slot.time_slot_id: slot for slot in slots}
        sessions_by_id = {session.session_id: session for session in sessions}

        balanced = generate_schedule(
            sessions, rooms, slots, optimization_mode=BALANCED_MODE
        )
        focused = generate_schedule(
            sessions, rooms, slots, optimization_mode=INSTRUCTOR_FOCUSED_MODE
        )

        balanced_days = _instructor_days(balanced, slots_by_id, 10, sessions_by_id)
        focused_days = _instructor_days(focused, slots_by_id, 10, sessions_by_id)
        self.assertEqual(len(balanced_days), 1)
        self.assertEqual(len(focused_days), 2)
        self.assertTrue(
            all(
                len(day_sessions) <= 2
                for day_sessions in focused_days.values()
            )
        )
        self.assertLess(
            max(len(day_sessions) for day_sessions in focused_days.values()),
            max(len(day_sessions) for day_sessions in balanced_days.values()),
        )

    def test_instructor_focused_keeps_compact_sessions_contiguous(self):
        rooms = [Room(1, 100, "LECTURE")]
        slots = [
            TimeSlot(1, 1, 540, 640),
            TimeSlot(2, 1, 660, 760),
            TimeSlot(3, 1, 780, 880),
            TimeSlot(4, 1, 900, 1000),
        ]
        sessions = [
            Session(index, 10, (200 + index,), 20, "lecture", course_id=index)
            for index in range(1, 3)
        ]
        assignments = generate_schedule(
            sessions, rooms, slots, optimization_mode=INSTRUCTOR_FOCUSED_MODE
        )
        assigned_slots = sorted(
            slot.time_slot_id
            for slot in slots
            if slot.time_slot_id
            in {assignment.time_slot_id for assignment in assignments}
        )
        self.assertEqual(len(assigned_slots), 2)
        self.assertEqual(assigned_slots[1] - assigned_slots[0], 1)

    def test_instructor_focused_preserves_hard_constraints_and_locks(self):
        slots = [
            TimeSlot(1, 1, 540, 640),
            TimeSlot(2, 1, 660, 760),
            TimeSlot(3, 2, 540, 640),
        ]
        rooms = [Room(1, 30, "LECTURE"), Room(2, 30, "LECTURE")]
        sessions = [
            Session(1, 10, (100,), 20, "lecture", course_id=1),
            Session(2, 11, (101,), 20, "lecture", course_id=2),
        ]
        assignments = generate_schedule(
            sessions,
            rooms,
            slots,
            locked_time_slots={1: 3},
            locked_room_ids={1: 2},
            optimization_mode=INSTRUCTOR_FOCUSED_MODE,
        )
        by_session = {assignment.session_id: assignment for assignment in assignments}
        self.assertEqual(by_session[1].time_slot_id, 3)
        self.assertEqual(by_session[1].room_id, 2)
        self.assertEqual(len(assignments), 2)

        # Friday eligibility and seconded two-period rules remain absolute.
        with self.assertRaisesRegex(ScheduleInfeasibleError, "seconded instructors"):
            generate_schedule(
                [Session(1, 10, (100,), 20, "lecture")],
                [Room(1, 40, "LECTURE")],
                [TimeSlot(1, FRIDAY, 540, 640)],
                optimization_mode=INSTRUCTOR_FOCUSED_MODE,
            )
        seconded = Session(1, 10, (100,), 20, "lecture", friday_available=True)
        friday_and_saturday = [
            TimeSlot(1, FRIDAY, 540, 640),
            TimeSlot(2, FRIDAY, 660, 760),
            TimeSlot(3, SATURDAY, 540, 640),
            TimeSlot(4, SATURDAY, 660, 760),
        ]
        friday_assignment = generate_schedule(
            [seconded],
            [Room(1, 30, "LECTURE")],
            friday_and_saturday,
            optimization_mode=INSTRUCTOR_FOCUSED_MODE,
        )[0]
        self.assertEqual(friday_assignment.time_slot_id, 1)
        saturday_assignment = generate_schedule(
            [seconded],
            [Room(1, 30, "LECTURE")],
            [
                TimeSlot(1, FRIDAY, 540, 640),
                TimeSlot(2, SATURDAY, 540, 640),
                TimeSlot(3, SATURDAY, 660, 760),
            ],
            optimization_mode=INSTRUCTOR_FOCUSED_MODE,
        )[0]
        self.assertEqual(saturday_assignment.time_slot_id, 2)
        with self.assertRaises(ScheduleInfeasibleError):
            generate_schedule(
                [seconded],
                [Room(1, 30, "LECTURE")],
                [
                    TimeSlot(1, FRIDAY, 540, 640),
                    TimeSlot(2, SATURDAY, 540, 640),
                ],
                optimization_mode=INSTRUCTOR_FOCUSED_MODE,
            )

    def test_instructor_focused_rejects_room_capacity_violation_and_handles_timeout(self):
        with self.assertRaisesRegex(
            ScheduleInfeasibleError, "capacity >= 31"
        ):
            generate_schedule(
                [Session(1, 10, (100,), 31)],
                [Room(1, 30)],
                [TimeSlot(1, 1, 540, 640)],
                optimization_mode=INSTRUCTOR_FOCUSED_MODE,
            )
        with patch("timetable_scheduler.MAX_SOLVE_SECONDS", 0.0):
            with self.assertRaises(ScheduleTimeoutError):
                generate_schedule(
                    [Session(1, 10, (100,), 20)],
                    [Room(1, 30)],
                    [TimeSlot(1, 1, 540, 640)],
                    optimization_mode=INSTRUCTOR_FOCUSED_MODE,
                )

    def test_instructor_focused_online_sessions_have_no_room(self):
        assignments = generate_schedule(
            [
                Session(
                    1,
                    10,
                    (100,),
                    20,
                    "lecture",
                    online=True,
                    course_id=1,
                )
            ],
            [],
            [TimeSlot(1, 1, 540, 640)],
            optimization_mode=INSTRUCTOR_FOCUSED_MODE,
        )
        self.assertIsNone(assignments[0].room_id)

    def test_frontend_exposes_mode_choice_and_sends_selected_mode(self):
        state_source = (PROJECT_ROOT / "static" / "js" / "state.js").read_text(
            encoding="utf-8"
        )
        generation_source = (
            PROJECT_ROOT / "static" / "js" / "generation.js"
        ).read_text(encoding="utf-8")
        self.assertIn("optimizationModes", state_source)
        self.assertIn("selectedOptimizationMode", state_source)
        self.assertIn("/api/optimization-modes", generation_source)
        self.assertIn('class: "section-heading", text: "Scheduling Strategy"', generation_source)
        self.assertIn('name: "optimization-mode"', generation_source)
        self.assertIn("optimization_mode: optimizationMode", generation_source)
        self.assertIn("optimization_mode_name", generation_source)
        self.assertIn("dataset: { optimizationMode: mode.id }", generation_source)
        self.assertIn("Scheduling strategy", generation_source)

    def test_frontend_uses_backend_mode_descriptions(self):
        payload = json.dumps(get_optimization_modes())
        self.assertIn("Balanced Strategy", payload)
        self.assertIn("Instructor-Focused Strategy", payload)
        self.assertIn("student", payload.lower())


if __name__ == "__main__":
    unittest.main()
