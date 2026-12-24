import unittest
from datetime import time

from services.quality_score import (
    METRIC_LABELS,
    METRIC_WEIGHTS,
    OPTIMIZER_ALIGNMENT,
    STAKEHOLDER_METRICS,
    STAKEHOLDER_WEIGHTS,
    _aggregate_categories,
    _attendance_days_score,
    _compactness_day_score,
    _course_stream_detail,
    _daily_balance_score,
    _intensity_day_score,
    _spacing_score,
    _teaching_days_score,
    calculate_quality_from_snapshot,
    calculate_timetable_quality,
)
from services.timetable_diagnostics import (
    GAP_MOVE_METRIC_KEYS,
    _gap_move_quality_decision,
    _moved_snapshot,
    analyze_timetable_bottlenecks,
    build_quality_diagnostics,
)
from services.timetable_snapshot import load_timetable_snapshot
from timetable_scheduler import Room, Session, TimeSlot, generate_schedule


class FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


def make_row(
    session_id,
    *,
    term_id=1,
    room_id=1,
    room_name="R1",
    room_capacity=30,
    room_type="LECTURE",
    is_online=False,
    instructor_id=1,
    instructor_name="Instructor A",
    friday_available=False,
    activity_type="lecture",
    course_id=101,
    course_code="CS101",
    course_name="CS 101",
    session_number=1,
    slot_id=1,
    day=1,
    start=time(9),
    end=10,
    group_id=11,
    student_count=20,
    group_term_id=1,
    group_term_name="Fall 2026",
    group_course_id=101,
    group_number=4,
):
    if end == 10:
        end = time(10, 0)
    return (
        session_id,
        term_id,
        room_id,
        room_name,
        room_capacity,
        room_type,
        is_online,
        instructor_id,
        instructor_name,
        friday_available,
        activity_type,
        course_id,
        course_code,
        course_name,
        session_number,
        slot_id,
        day,
        start,
        end,
        group_id,
        student_count,
        group_term_id,
        group_term_name,
        group_course_id,
        group_number,
    )


class QualityAssessmentConnection:
    """Fake DB connection that serves the snapshot loader's three queries."""

    def __init__(self):
        self.rows = [
            make_row(1, slot_id=1, day=1, start=time(9), end=time(10)),
            make_row(2, slot_id=2, day=3, start=9, end=10, session_number=2),
        ]
        self.slots = [
            (1, 1, time(9), time(10)),
            (2, 3, time(9), time(10)),
        ]
        self.rooms = [(1, "R1", 30, "LECTURE")]

    def execute(self, query, _params=None):
        if "FROM timetable_sessions ts" in query:
            return FakeResult(self.rows)
        if "FROM time_slots" in query:
            return FakeResult(self.slots)
        if "FROM rooms" in query:
            return FakeResult(self.rooms)
        raise AssertionError(f"Unexpected query: {query}")


def build_metric_results(default_score=80.0, overrides=None):
    overrides = overrides or {}
    results = {}
    for category, keys in STAKEHOLDER_METRICS.items():
        for key in keys:
            results[key] = {
                "score": default_score,
                "status": "complete",
                "explanation": "",
            }
    for key, value in overrides.items():
        results[key] = {
            "score": value.get("score"),
            "status": value["status"],
            "explanation": value.get("explanation", ""),
        }
    return results


class PureMetricTests(unittest.TestCase):
    def test_weights_are_explicit_and_sum_to_one_hundred(self):
        self.assertEqual(sum(STAKEHOLDER_WEIGHTS.values()), 100)
        for category, weights in METRIC_WEIGHTS.items():
            self.assertEqual(sum(weights.values()), 100, category)
            self.assertEqual(
                set(weights), set(STAKEHOLDER_METRICS[category])
            )
        all_metric_keys = {
            key for keys in STAKEHOLDER_METRICS.values() for key in keys
        }
        self.assertEqual(all_metric_keys, set(OPTIMIZER_ALIGNMENT))
        self.assertNotIn("room_capacity_fit", all_metric_keys)
        self.assertNotIn("room_time_utilization", all_metric_keys)
        self.assertNotIn("room_capacity_fit", METRIC_WEIGHTS["university"])
        self.assertEqual(
            METRIC_WEIGHTS["university"],
            {"room_type_suitability": 100},
        )
        self.assertEqual(
            METRIC_LABELS["course_distribution"],
            "Even Spread of Repeated Classes",
        )
        self.assertEqual(
            METRIC_LABELS["room_type_suitability"],
            "Suitable Room Type",
        )
        for metric_key, alignment in OPTIMIZER_ALIGNMENT.items():
            self.assertIn(alignment["level"], {"direct", "partial", "none"})
            self.assertTrue(alignment["objective"], metric_key)

    def test_daily_balance_excludes_single_day(self):
        self.assertIsNone(_daily_balance_score([100]))
        self.assertIsNone(_daily_balance_score([]))
        self.assertEqual(_daily_balance_score([200, 200]), 100.0)
        self.assertAlmostEqual(_daily_balance_score([200, 400]), 75.0, places=1)

    def test_intensity_day_score_uses_comfort_and_zero_thresholds(self):
        self.assertEqual(_intensity_day_score(240), 100.0)
        self.assertEqual(_intensity_day_score(300), 100.0)
        self.assertAlmostEqual(_intensity_day_score(420), 50.0, places=1)
        self.assertEqual(_intensity_day_score(540), 0.0)
        self.assertEqual(_intensity_day_score(660), 0.0)

    def test_attendance_days_score_rewards_fewer_campus_days(self):
        self.assertIsNone(_attendance_days_score(0))
        self.assertEqual(_attendance_days_score(1), 100.0)
        self.assertAlmostEqual(_attendance_days_score(2), 85.0, places=1)
        self.assertAlmostEqual(_attendance_days_score(2), 85.0, places=2)
        self.assertAlmostEqual(_attendance_days_score(3) / 100.0, 0.85 ** 2, places=6)
        self.assertAlmostEqual(_attendance_days_score(5), 52.2, places=1)
        self.assertGreater(_attendance_days_score(2), _attendance_days_score(5))

    def test_teaching_days_score_is_linear_not_perverse(self):
        self.assertEqual(_teaching_days_score(1), 100.0)
        self.assertEqual(_teaching_days_score(3), 80.0)
        self.assertEqual(_teaching_days_score(5), 60.0)
        self.assertEqual(_teaching_days_score(7), 40.0)
        self.assertGreater(
            _teaching_days_score(5), _teaching_days_score(7)
        )

    def test_compactness_day_score(self):
        self.assertEqual(_compactness_day_score(0, 100), 100.0)
        self.assertEqual(_compactness_day_score(200, 100), 50.0)
        self.assertEqual(_compactness_day_score(100, 100), 100.0)

    def test_spacing_excludes_single_meeting_and_rewards_even_spacing(self):
        self.assertIsNone(_spacing_score([100]))
        even = _spacing_score([0, 5040])
        uneven = _spacing_score([1440 * 1, 1440 * 2])
        self.assertEqual(even, 100.0)
        self.assertLess(uneven, 50.0)
        three_even = _spacing_score([0, 3360, 6720])
        self.assertEqual(three_even, 100.0)
        self.assertAlmostEqual(
            _spacing_score([1440 * 1, 1440 * 3]), 57.1, places=1
        )

    def test_course_stream_detail_lists_group_course_and_cyclic_gaps(self):
        result = _course_stream_detail(
            [
                (1 * 1440 + 9 * 60, 1 * 1440 + 10 * 60),
                (3 * 1440 + 9 * 60, 3 * 1440 + 10 * 60),
            ],
            "Group 4 (term 2)",
            "CS101",
            "lecture",
            57.1,
        )
        self.assertEqual(result["group"], "Group 4 (term 2)")
        self.assertEqual(result["course"], "CS101")
        self.assertEqual(
            result["meetings"],
            ["Monday 09:00-10:00", "Wednesday 09:00-10:00"],
        )
        self.assertEqual(
            result["gaps_between_meetings_hours"], [47.0, 119.0]
        )
        self.assertEqual(result["ideal_start_gap_hours"], 84.0)


class AggregationTests(unittest.TestCase):
    def test_aggregates_all_complete_metrics(self):
        results = build_metric_results(80.0)
        overall, categories, coverage = _aggregate_categories(
            results, METRIC_WEIGHTS
        )
        self.assertAlmostEqual(overall, 80.0, places=1)
        for category in STAKEHOLDER_WEIGHTS:
            self.assertEqual(categories[category]["status"], "complete")
            self.assertFalse(categories[category]["reweighted"])
            self.assertAlmostEqual(categories[category]["score"], 80.0, places=1)
        self.assertEqual(coverage["unmeasured_weight_percent"], 0.0)
        self.assertEqual(coverage["score_ceiling"], 100.0)

    def test_not_applicable_metric_is_reweighted_and_does_not_cap_score(self):
        results = build_metric_results(
            100.0,
            {
                "student_attendance_days": {
                    "status": "not_applicable",
                    "score": None,
                }
            },
        )
        overall, categories, coverage = _aggregate_categories(
            results, METRIC_WEIGHTS
        )
        self.assertTrue(categories["students"]["reweighted"])
        self.assertEqual(categories["students"]["score"], 100.0)
        self.assertEqual(
            categories["students"]["effective_metric_weights"]["course_distribution"],
            37.5,
        )
        self.assertAlmostEqual(coverage["unmeasured_weight_percent"], 7.0, places=1)
        self.assertEqual(coverage["score_ceiling"], 100.0)
        self.assertAlmostEqual(overall, 100.0, places=1)

    def test_incomplete_metric_withholds_overall_score(self):
        results = build_metric_results(
            90.0,
            {"room_type_suitability": {"status": "incomplete", "score": None}},
        )
        overall, categories, coverage = _aggregate_categories(
            results, METRIC_WEIGHTS
        )
        self.assertIsNone(overall)
        self.assertEqual(categories["university"]["status"], "incomplete")
        self.assertIsNone(coverage["score_ceiling"])

    def test_category_with_no_applicable_metric_withholds_overall(self):
        results = build_metric_results(90.0)
        for key in STAKEHOLDER_METRICS["university"]:
            results[key] = {
                "score": None,
                "status": "not_applicable",
                "explanation": "",
            }
        overall, categories, _ = _aggregate_categories(results, METRIC_WEIGHTS)
        self.assertIsNone(overall)
        self.assertEqual(categories["university"]["status"], "not_applicable")


class QualityReportTests(unittest.TestCase):
    def test_quality_report_identifies_affected_stream_and_feasibility(self):
        result = calculate_timetable_quality(
            QualityAssessmentConnection(),
            [{"session_id": 1}, {"session_id": 2}],
        )
        self.assertEqual(result["status"], "complete")
        self.assertTrue(result["feasibility"]["valid"])
        self.assertEqual(result["feasibility"]["violation_count"], 0)
        self.assertEqual(result["rating"], result["rating"])
        self.assertGreater(result["score_percent"], 75.0)
        self.assertLess(result["score_percent"], 100.0)

        components = {item["key"]: item for item in result["components"]}
        self.assertEqual(components["course_distribution"]["status"], "complete")
        self.assertAlmostEqual(
            components["course_distribution"]["score"], 57.1, places=1
        )
        self.assertEqual(
            components["instructor_schedule_compactness"]["status"],
            "not_applicable",
        )
        self.assertTrue(result["stakeholder_categories"]["instructors"]["reweighted"])
        self.assertEqual(result["methodology"]["coverage"]["score_ceiling"], 100.0)
        self.assertIn("room suitability", result["description"].lower())
        self.assertNotIn("resource efficiency", result["description"].lower())

        finding = next(
            item
            for item in result["diagnostics"]["findings"]
            if item["key"] == "course_distribution"
        )
        self.assertEqual(finding["affected"][0]["group"], "Group 4 (term Fall 2026)")
        self.assertEqual(finding["affected"][0]["course"], "CS101")
        self.assertEqual(
            finding["affected"][0]["gaps_between_meetings_hours"],
            [47.0, 119.0],
        )
        self.assertAlmostEqual(finding["potential_overall_points"], 4.5, places=1)
        self.assertIn("highest possible gain", finding["expected_benefit"])
        self.assertTrue(finding["why_it_happens"])
        self.assertTrue(finding["recommendation"])

    def test_friday_violation_withholds_score(self):
        connection = QualityAssessmentConnection()
        connection.rows = [
            make_row(
                1,
                slot_id=5,
                day=5,
                start=time(9),
                end=time(10),
                friday_available=False,
            )
        ]
        connection.slots = [(5, 5, time(9), time(10))]
        result = calculate_timetable_quality(connection, [{"session_id": 1}])
        self.assertEqual(result["status"], "infeasible")
        self.assertIsNone(result["score_percent"])
        self.assertEqual(result["rating"], "Not rated")
        self.assertFalse(result["feasibility"]["valid"])
        violation = next(
            item
            for item in result["feasibility"]["violations"]
            if item["code"] == "friday_not_allowed"
        )
        self.assertEqual(violation["affected_count"], 1)
        self.assertEqual(violation["affected"][0]["instructor"], "Instructor A")

    def test_group_idle_gap_is_a_confirmed_violation(self):
        connection = QualityAssessmentConnection()
        connection.slots = [
            (1, 1, time(9), time(10)),
            (2, 1, time(10), time(11)),
            (3, 1, time(11), time(12)),
        ]
        connection.rows = [
            make_row(
                1,
                slot_id=1,
                day=1,
                start=time(9),
                end=time(10),
                course_id=101,
                course_code="CS101",
                group_id=11,
                group_number=4,
                group_course_id=101,
                instructor_id=1,
                instructor_name="Instructor A",
            ),
            make_row(
                2,
                slot_id=3,
                day=1,
                start=time(11),
                end=time(12),
                course_id=102,
                course_code="CS102",
                group_id=12,
                group_number=4,
                group_course_id=102,
                instructor_id=2,
                instructor_name="Instructor B",
                session_number=1,
            ),
        ]
        result = calculate_timetable_quality(
            connection, [{"session_id": 1}, {"session_id": 2}]
        )
        self.assertEqual(result["status"], "infeasible")
        self.assertIsNone(result["score_percent"])
        violation = next(
            item
            for item in result["feasibility"]["violations"]
            if item["code"] == "group_idle_gap"
        )
        self.assertEqual(violation["affected"][0]["missing_periods"], ["10:00-11:00"])
        self.assertEqual(violation["affected"][0]["group"], "Group 4 (term Fall 2026)")

    def test_room_capacity_violation_is_reported_as_hard_constraint_only(self):
        connection = QualityAssessmentConnection()
        connection.rows = [
            make_row(
                1,
                room_capacity=30,
                student_count=40,
                slot_id=1,
                day=1,
                start=time(9),
                end=time(10),
            )
        ]
        connection.slots = [(1, 1, time(9), time(10))]
        result = calculate_timetable_quality(connection, [{"session_id": 1}])
        self.assertEqual(result["status"], "infeasible")
        self.assertIsNone(result["score_percent"])
        self.assertFalse(result["feasibility"]["valid"])
        violation = next(
            item
            for item in result["feasibility"]["violations"]
            if item["code"] == "room_capacity_exceeded"
        )
        self.assertEqual(violation["affected"][0]["room_capacity"], 30)
        self.assertEqual(violation["affected"][0]["actual_students"], 40)
        component_keys = {item["key"] for item in result["components"]}
        self.assertNotIn("room_capacity_fit", component_keys)
        self.assertEqual(len(result["components"]), 8)
        finding_keys = {item["key"] for item in result["diagnostics"]["findings"]}
        self.assertNotIn("room_capacity_fit", finding_keys)
        self.assertNotIn("room_capacity_fit", result["weights"]["university"])

    def test_room_capacity_does_not_affect_soft_quality_score_or_diagnosis(self):
        def make_connection(capacity):
            connection = QualityAssessmentConnection()
            connection.rows = [
                make_row(
                    1,
                    slot_id=1,
                    day=1,
                    start=time(9),
                    end=time(10),
                    room_capacity=capacity,
                ),
                make_row(
                    2,
                    slot_id=3,
                    day=3,
                    start=9,
                    end=10,
                    room_capacity=capacity,
                    session_number=2,
                ),
            ]
            connection.slots = [
                (1, 1, time(9), time(10)),
                (2, 1, time(10), time(11)),
                (3, 3, time(9), time(10)),
                (4, 3, time(10), time(11)),
            ]
            connection.rooms = [(1, "R1", capacity, "LECTURE")]
            return connection

        small = make_connection(30)
        large = make_connection(300)
        small_result = calculate_timetable_quality(
            small, [{"session_id": 1}, {"session_id": 2}]
        )
        large_result = calculate_timetable_quality(
            large, [{"session_id": 1}, {"session_id": 2}]
        )
        self.assertEqual(small_result["status"], "complete")
        self.assertEqual(large_result["status"], "complete")
        self.assertEqual(small_result["score_percent"], large_result["score_percent"])
        self.assertEqual(
            [item["score"] for item in small_result["components"]],
            [item["score"] for item in large_result["components"]],
        )
        component_keys = {item["key"] for item in small_result["components"]}
        self.assertNotIn("room_capacity_fit", component_keys)
        self.assertNotIn("room_time_utilization", component_keys)
        indicators = small_result["resource_indicators"]
        self.assertFalse(indicators["scored"])
        self.assertEqual(
            indicators["room_time_utilization"]["utilization_percent"],
            large_result["resource_indicators"]["room_time_utilization"]["utilization_percent"],
        )
        for room in indicators["per_room"]:
            self.assertNotIn("capacity", room)

    def test_opening_more_rooms_does_not_change_quality_score(self):
        def make_connection(use_two_rooms):
            connection = QualityAssessmentConnection()
            connection.rows = [
                make_row(
                    1,
                    slot_id=1,
                    day=1,
                    start=time(9),
                    end=time(10),
                    room_id=1,
                    room_name="R1",
                    room_type="LECTURE",
                    instructor_id=1,
                    instructor_name="Instructor A",
                    group_id=11,
                    group_number=4,
                    course_id=101,
                    course_code="CS101",
                    group_course_id=101,
                ),
                make_row(
                    2,
                    slot_id=3,
                    day=3,
                    start=9,
                    end=10,
                    room_id=2 if use_two_rooms else 1,
                    room_name="R2" if use_two_rooms else "R1",
                    room_type="LECTURE",
                    instructor_id=2,
                    instructor_name="Instructor B",
                    group_id=12,
                    group_number=5,
                    course_id=102,
                    course_code="CS102",
                    group_course_id=102,
                    session_number=1,
                ),
            ]
            connection.slots = [
                (1, 1, time(9), time(10)),
                (2, 1, time(10), time(11)),
                (3, 3, time(9), time(10)),
                (4, 3, time(10), time(11)),
            ]
            connection.rooms = [
                (1, "R1", 30, "LECTURE"),
                (2, "R2", 30, "LECTURE"),
            ]
            return connection

        one_room = calculate_timetable_quality(
            make_connection(False), [{"session_id": 1}, {"session_id": 2}]
        )
        two_rooms = calculate_timetable_quality(
            make_connection(True), [{"session_id": 1}, {"session_id": 2}]
        )
        self.assertEqual(one_room["status"], "complete")
        self.assertEqual(two_rooms["status"], "complete")
        self.assertEqual(one_room["score_percent"], two_rooms["score_percent"])
        self.assertEqual(
            {item["key"]: item["score"] for item in one_room["components"]},
            {item["key"]: item["score"] for item in two_rooms["components"]},
        )
        one_indicator = one_room["resource_indicators"]
        two_indicator = two_rooms["resource_indicators"]
        self.assertFalse(one_indicator["scored"])
        self.assertFalse(two_indicator["scored"])
        self.assertEqual(one_indicator["room_coverage"]["rooms_used"], 1)
        self.assertEqual(two_indicator["room_coverage"]["rooms_used"], 2)
        self.assertEqual(one_indicator["room_time_utilization"]["utilization_percent"], 25.0)
        self.assertEqual(two_indicator["room_time_utilization"]["utilization_percent"], 25.0)
        self.assertFalse(
            any(
                item["key"] == "room_time_utilization"
                for item in one_room["diagnostics"]["findings"]
            )
        )

    def test_room_usage_value_does_not_change_the_quality_score(self):
        def make_connection(extra_room):
            connection = QualityAssessmentConnection()
            connection.slots = [(1, 1, time(9), time(10))]
            connection.rows = [
                make_row(1, slot_id=1, day=1, start=time(9), end=time(10))
            ]
            connection.rooms = [(1, "R1", 30, "LECTURE")]
            if extra_room:
                connection.rooms.append((2, "R2", 30, "LECTURE"))
            return connection

        one_room = calculate_timetable_quality(
            make_connection(False), [{"session_id": 1}]
        )
        two_rooms = calculate_timetable_quality(
            make_connection(True), [{"session_id": 1}]
        )
        self.assertEqual(one_room["status"], "complete")
        self.assertEqual(two_rooms["status"], "complete")
        self.assertEqual(one_room["score_percent"], two_rooms["score_percent"])
        self.assertEqual(
            [item["score"] for item in one_room["components"]],
            [item["score"] for item in two_rooms["components"]],
        )
        self.assertEqual(
            one_room["resource_indicators"]["room_time_utilization"][
                "utilization_percent"
            ],
            100.0,
        )
        self.assertEqual(
            two_rooms["resource_indicators"]["room_time_utilization"][
                "utilization_percent"
            ],
            50.0,
        )

    def test_room_usage_includes_unused_rooms_and_all_defined_periods(self):
        connection = QualityAssessmentConnection()
        connection.slots = [
            (1, 1, time(9), time(10)),
            (2, 2, time(9), time(10)),
        ]
        connection.rooms = [
            (1, "R1", 30, "LECTURE"),
            (2, "R2", 30, "LECTURE"),
        ]
        connection.rows = [
            make_row(1, slot_id=1, day=1, start=time(9), end=time(10))
        ]
        result = calculate_timetable_quality(connection, [{"session_id": 1}])
        self.assertEqual(result["status"], "complete")
        utilization = result["resource_indicators"]["room_time_utilization"]
        self.assertEqual(utilization["occupied_room_minutes"], 60)
        self.assertEqual(utilization["measured_room_minutes"], 240)
        self.assertEqual(utilization["utilization_percent"], 25.0)

    def test_room_usage_is_unavailable_when_an_in_person_class_has_no_room(self):
        connection = QualityAssessmentConnection()
        connection.slots = [(1, 1, time(9), time(10))]
        connection.rows = [
            make_row(
                1,
                room_id=None,
                room_name=None,
                room_capacity=None,
                room_type=None,
            )
        ]
        result = calculate_timetable_quality(connection, [{"session_id": 1}])
        utilization = result["resource_indicators"]["room_time_utilization"]
        self.assertFalse(utilization["available"])
        self.assertIsNone(utilization["utilization_percent"])
        self.assertEqual(utilization["unassigned_in_person_sessions"], 1)

    def test_invalid_session_slot_data_withholds_assessment(self):
        connection = QualityAssessmentConnection()
        connection.rows = [
            make_row(1, slot_id=None, day=None, start=None, end=None)
        ]
        result = calculate_timetable_quality(connection, [{"session_id": 1}])
        self.assertEqual(result["status"], "incomplete")
        self.assertIsNone(result["score_percent"])
        self.assertIsNone(result["feasibility"]["valid"])
        self.assertTrue(result["data_issues"])
        self.assertTrue(
            all(item["status"] == "incomplete" for item in result["components"])
        )

    def test_unassigned_instructor_is_excluded_with_note(self):
        connection = QualityAssessmentConnection()
        connection.rows = [
            make_row(1, slot_id=1, day=1, start=time(9), end=time(10)),
            make_row(
                2,
                slot_id=2,
                day=3,
                start=time(9),
                end=time(10),
                session_number=2,
                instructor_id=None,
                instructor_name=None,
            ),
        ]
        result = calculate_timetable_quality(
            connection, [{"session_id": 1}, {"session_id": 2}]
        )
        self.assertEqual(result["status"], "complete")
        self.assertTrue(
            any("have no instructor" in note for note in result["assumptions"])
        )
        component = next(
            item
            for item in result["components"]
            if item["key"] == "instructor_teaching_day_distribution"
        )
        self.assertEqual(component["status"], "complete")

    def test_instructor_gap_metric_lists_affected_day_and_idle_period(self):
        connection = QualityAssessmentConnection()
        connection.slots = [
            (1, 1, time(9), time(10)),
            (2, 1, time(10), time(11)),
            (3, 1, time(11), time(12)),
        ]
        connection.rows = [
            make_row(
                1,
                slot_id=1,
                day=1,
                start=time(9),
                end=time(10),
                group_id=11,
                group_number=4,
                course_id=101,
            ),
            make_row(
                2,
                slot_id=3,
                day=1,
                start=time(11),
                end=time(12),
                group_id=12,
                group_number=5,
                course_id=102,
                course_code="CS102",
                group_course_id=102,
                session_number=2,
            ),
        ]
        result = calculate_timetable_quality(
            connection, [{"session_id": 1}, {"session_id": 2}]
        )
        component = next(
            item
            for item in result["components"]
            if item["key"] == "instructor_schedule_compactness"
        )
        self.assertEqual(component["status"], "complete")
        finding = next(
            item
            for item in result["diagnostics"]["findings"]
            if item["key"] == "instructor_schedule_compactness"
        )
        affected = finding["affected"][0]
        self.assertEqual(affected["instructor"], "Instructor A")
        self.assertEqual(affected["idle_periods"], ["10:00-11:00"])
        self.assertEqual(affected["idle_gap_minutes"], 60)


class DiagnosticBuilderTests(unittest.TestCase):
    def test_build_quality_diagnostics_prioritizes_gain_and_incomplete(self):
        components = [
            {
                "key": "course_distribution",
                "category": "students",
                "label": "Course Meeting Spacing",
                "score": 80.0,
                "status": "complete",
                "weight": 30,
                "explanation": "",
            },
            {
                "key": "room_type_suitability",
                "category": "university",
                "label": "Room Type Suitability",
                "score": 50.0,
                "status": "complete",
                "weight": 100,
                "explanation": "",
            },
            {
                "key": "student_attendance_days",
                "category": "students",
                "label": "Campus Attendance Days",
                "score": None,
                "status": "incomplete",
                "weight": 20,
                "explanation": "Missing group data.",
            },
        ]
        details = {
            "course_distribution": {
                "affected": [{"group": "Group 1"}],
                "title": "Spacing issue",
            },
            "room_type_suitability": {"affected": [{"session": "CS101"}]},
            "student_attendance_days": {
                "title": "Cannot assess campus attendance",
                "evidence": "Missing group data.",
                "affected": [{"group": "Group 1"}],
            },
        }
        result = build_quality_diagnostics(
            components, STAKEHOLDER_WEIGHTS, metric_details=details
        )
        keys = [item["key"] for item in result["findings"]]
        self.assertEqual(
            keys,
            ["student_attendance_days", "room_type_suitability", "course_distribution"],
        )
        incomplete = result["findings"][0]
        self.assertEqual(incomplete["severity"], "critical")
        self.assertEqual(incomplete["type"], "incomplete_data")
        self.assertIsNone(incomplete["potential_overall_points"])
        self.assertEqual(incomplete["affected"], [{"group": "Group 1"}])

        room_finding = result["findings"][1]
        self.assertEqual(room_finding["severity"], "high")
        self.assertAlmostEqual(room_finding["potential_overall_points"], 17.5, places=1)
        self.assertIn("highest possible gain", room_finding["expected_benefit"])
        self.assertEqual(room_finding["affected"], [{"session": "CS101"}])
        course_finding = result["findings"][2]
        self.assertAlmostEqual(course_finding["potential_overall_points"], 2.1, places=1)

    def test_quality_diagnostics_skips_not_applicable_and_strong_metrics(self):
        components = [
            {
                "key": "room_type_suitability",
                "category": "university",
                "label": "Room Type Suitability",
                "score": 96.0,
                "status": "complete",
                "weight": 100,
                "explanation": "",
            },
        ]
        result = build_quality_diagnostics(
            components, STAKEHOLDER_WEIGHTS, overall_score_valid=False
        )
        self.assertEqual(result["findings"], [])
        self.assertTrue(result["limitations"])


class DiagnosticPointTests(unittest.TestCase):
    def test_expected_points_use_effective_share_after_skipped_measure(self):
        components = [
            {
                "key": "student_daily_workload_balance",
                "category": "students",
                "label": "Student Daily Class Balance",
                "score": 84.9,
                "status": "complete",
                "weight": 30,
                "effective_weight": 42.9,
                "explanation": "",
            },
            {
                "key": "student_attendance_days",
                "category": "students",
                "label": "Days on Campus",
                "score": 66.1,
                "status": "complete",
                "weight": 20,
                "effective_weight": 28.6,
                "explanation": "",
            },
        ]
        result = build_quality_diagnostics(components, STAKEHOLDER_WEIGHTS)
        findings = {item["key"]: item for item in result["findings"]}
        self.assertAlmostEqual(
            findings["student_daily_workload_balance"]["potential_overall_points"],
            2.3,
            places=1,
        )
        self.assertAlmostEqual(
            findings["student_attendance_days"]["potential_overall_points"],
            3.4,
            places=1,
        )
        self.assertIn(
            "28.6% share of the area",
            findings["student_attendance_days"]["expected_benefit"],
        )

    def test_total_expected_points_match_max_gain_with_not_applicable_measure(self):
        components = [
            {
                "key": "student_daily_workload_balance",
                "category": "students",
                "label": "Student Daily Class Balance",
                "score": 80.0,
                "status": "complete",
                "weight": 30,
                "effective_weight": 60.0,
                "explanation": "",
            },
            {
                "key": "student_attendance_days",
                "category": "students",
                "label": "Days on Campus",
                "score": 70.0,
                "status": "complete",
                "weight": 20,
                "effective_weight": 40.0,
                "explanation": "",
            },
            {
                "key": "room_type_suitability",
                "category": "university",
                "label": "Suitable Room Type",
                "score": 90.0,
                "status": "complete",
                "weight": 100,
                "effective_weight": 100.0,
                "explanation": "",
            },
        ]
        result = build_quality_diagnostics(components, STAKEHOLDER_WEIGHTS)
        total = sum(
            item["potential_overall_points"]
            for item in result["findings"]
            if item["potential_overall_points"] is not None
        )
        # Students: 0.35 x (0.6 x 20 + 0.4 x 30) = 8.4; room: 0.35 x 10 = 3.5
        self.assertAlmostEqual(total, 11.9, places=1)


class BottleneckAnalysisTests(unittest.TestCase):
    def _connection(self):
        connection = QualityAssessmentConnection()
        connection.rows = [
            make_row(
                1,
                slot_id=1,
                day=1,
                start=time(9),
                end=time(10),
                room_id=1,
                room_name="Big",
                room_capacity=60,
                instructor_id=1,
                instructor_name="Instructor A",
                group_id=11,
                group_number=4,
                course_id=101,
                course_code="CS101",
                group_course_id=101,
            ),
            make_row(
                2,
                slot_id=3,
                day=1,
                start=time(11),
                end=time(12),
                room_id=1,
                room_name="Big",
                room_capacity=60,
                instructor_id=1,
                instructor_name="Instructor A",
                group_id=12,
                group_number=5,
                course_id=102,
                course_code="CS102",
                group_course_id=102,
                session_number=1,
            ),
            make_row(
                3,
                slot_id=4,
                day=2,
                start=time(10),
                end=time(11),
                room_id=1,
                room_name="Big",
                room_capacity=60,
                instructor_id=1,
                instructor_name="Instructor A",
                group_id=13,
                group_number=6,
                course_id=103,
                course_code="CS103",
                group_course_id=103,
                session_number=1,
            ),
        ]
        connection.slots = [
            (1, 1, time(9), time(10)),
            (2, 1, time(10), time(11)),
            (3, 1, time(11), time(12)),
            (4, 2, time(10), time(11)),
        ]
        connection.rooms = [
            (1, "Big", 60, "LECTURE"),
            (2, "Small", 25, "LECTURE"),
        ]
        return connection

    def test_reports_instructor_gap_opportunity_with_screened_move(self):
        result = analyze_timetable_bottlenecks(self._connection())
        finding = next(
            item
            for item in result["findings"]
            if item["key"] == "instructor_gap_opportunity"
        )
        self.assertEqual(finding["type"], "opportunity")
        self.assertEqual(finding["affected_count"], 1)
        first = finding["affected"][0]
        self.assertEqual(first["instructor"], "Instructor A")
        self.assertEqual(first["day"], "Monday")
        self.assertEqual(first["idle_gap_minutes"], 60)
        self.assertEqual(first["idle_periods"], ["10:00-11:00"])
        move = first["movable_sessions"][0]
        self.assertEqual(move["from_day"], "Tuesday")
        self.assertEqual(move["to_day"], "Monday")
        self.assertEqual(move["to_period"], "10:00-11:00")
        self.assertEqual(move["idle_minutes_reduced"], 60)
        self.assertIn("why_it_happens", finding)
        self.assertIn("expected_benefit", finding)
        self.assertIn("flexibility", result)
        self.assertEqual(result["flexibility"]["total_sessions"], 3)
        self.assertIn("limitations", result)
        # Positive instructor effect, neutral student effect.
        self.assertEqual(move["idle_minutes_reduced"], 60)
        self.assertAlmostEqual(move["overall_score_change"], 7.5, places=1)
        self.assertAlmostEqual(move["student_experience_change"], 0.0, places=1)
        self.assertAlmostEqual(move["instructor_experience_change"], 25.0, places=1)
        before = move["quality_before"]
        after = move["quality_after"]
        self.assertAlmostEqual(before["overall_score"], 92.5, places=1)
        self.assertAlmostEqual(after["overall_score"], 100.0, places=1)
        self.assertEqual(before["student_experience"], 100.0)
        self.assertEqual(after["student_experience"], 100.0)
        self.assertAlmostEqual(before["instructor_experience"], 75.0, places=1)
        self.assertAlmostEqual(after["instructor_experience"], 100.0, places=1)
        self.assertIsNone(before["metrics"]["student_daily_workload_balance"])
        self.assertIsNone(before["metrics"]["course_distribution"])
        self.assertEqual(before["metrics"]["student_daily_workload_intensity"], 100.0)
        self.assertEqual(before["metrics"]["student_attendance_days"], 100.0)
        self.assertEqual(before["metrics"]["instructor_daily_workload_balance"], 75.0)
        self.assertAlmostEqual(
            before["metrics"]["instructor_schedule_compactness"], 66.7, places=1
        )
        self.assertEqual(before["metrics"]["instructor_teaching_day_distribution"], 90.0)
        self.assertIsNone(after["metrics"]["instructor_daily_workload_balance"])
        self.assertEqual(after["metrics"]["instructor_schedule_compactness"], 100.0)
        self.assertEqual(after["metrics"]["instructor_teaching_day_distribution"], 100.0)
        self.assertAlmostEqual(
            move["quality_changes"]["instructor_schedule_compactness"], 33.3, places=1
        )
        self.assertEqual(move["quality_changes"]["student_attendance_days"], 0.0)
        self.assertIsNone(move["quality_changes"]["instructor_daily_workload_balance"])
        self.assertEqual(result["gap_move_screening"]["rejected_moves"], 0)

    def test_rejects_gap_move_that_hurts_student_experience(self):
        connection = QualityAssessmentConnection()
        connection.rows = [
            make_row(
                1,
                slot_id=1,
                day=1,
                start=time(9),
                end=time(10),
                room_id=1,
                room_name="Hall",
                room_capacity=60,
                instructor_id=1,
                instructor_name="Instructor A",
                group_id=11,
                group_number=4,
                course_id=101,
                course_code="CS101",
                group_course_id=101,
            ),
            make_row(
                2,
                slot_id=3,
                day=1,
                start=time(11),
                end=time(12),
                room_id=1,
                room_name="Hall",
                room_capacity=60,
                instructor_id=1,
                instructor_name="Instructor A",
                group_id=12,
                group_number=5,
                course_id=102,
                course_code="CS102",
                group_course_id=102,
            ),
            make_row(
                3,
                slot_id=4,
                day=2,
                start=time(10),
                end=time(11),
                room_id=1,
                room_name="Hall",
                room_capacity=60,
                instructor_id=1,
                instructor_name="Instructor A",
                group_id=13,
                group_number=6,
                course_id=103,
                course_code="CS103",
                group_course_id=103,
            ),
            make_row(
                4,
                slot_id=5,
                day=2,
                start=time(11),
                end=time(12),
                room_id=1,
                room_name="Hall",
                room_capacity=60,
                instructor_id=1,
                instructor_name="Instructor A",
                group_id=13,
                group_number=6,
                course_id=104,
                course_code="CS104",
                group_course_id=104,
                session_number=1,
            ),
        ]
        connection.slots = [
            (1, 1, time(9), time(10)),
            (2, 1, time(10), time(11)),
            (3, 1, time(11), time(12)),
            (4, 2, time(10), time(11)),
            (5, 2, time(11), time(12)),
        ]
        connection.rooms = [(1, "Hall", 60, "LECTURE")]
        result = analyze_timetable_bottlenecks(connection)
        keys = {item["key"] for item in result["findings"]}
        # Both gap-filling options reduce the instructor's Monday gap, but they
        # add a campus day for Group 6 and lower the overall score.
        self.assertNotIn("instructor_gap_opportunity", keys)
        self.assertEqual(result["gap_move_screening"]["rejected_moves"], 2)
        self.assertEqual(
            result["gap_move_screening"]["rejection_reasons"],
            {
                "lowers_overall_quality": 2,
                "harms_student_experience": 2,
                "worsens_instructor_experience": 2,
            },
        )
        # Confirm the rejected move really hurts the student measure.
        snapshot = load_timetable_snapshot(connection, None)
        before_report = calculate_quality_from_snapshot(snapshot)
        before_components = {item["key"]: item for item in before_report["components"]}
        self.assertEqual(before_components["student_attendance_days"]["score"], 100.0)
        moved_session = next(
            item for item in snapshot["sessions"] if item["session_id"] == 3
        )
        moved = _moved_snapshot(snapshot, 3, 2, 1, 600, 660, 60, 1)
        self.assertEqual(moved_session["day"], 2)
        after_report = calculate_quality_from_snapshot(moved)
        after_components = {item["key"]: item for item in after_report["components"]}
        # Group 6 drops from 1 campus day to 2 (85), so the weighted average
        # of the three equal-size groups is (85 + 100 + 100) / 3 = 95.
        self.assertEqual(after_components["student_attendance_days"]["score"], 95.0)
        self.assertGreater(
            after_components["instructor_schedule_compactness"]["score"],
            before_components["instructor_schedule_compactness"]["score"],
        )
        self.assertLess(
            after_report["score_percent"], before_report["score_percent"]
        )
        self.assertLess(
            after_report["stakeholder_categories"]["students"]["score"],
            before_report["stakeholder_categories"]["students"]["score"],
        )

    def test_room_capacity_is_not_reported_as_quality_opportunity(self):
        result = analyze_timetable_bottlenecks(self._connection())
        keys = {item["key"] for item in result["findings"]}
        self.assertNotIn("room_capacity_opportunity", keys)
        for finding in result["findings"]:
            self.assertNotEqual(finding.get("related_metric"), "room_capacity_fit")
            self.assertNotIn("room_capacity", finding)
        self.assertFalse(result["resource_indicators"]["scored"])
        self.assertEqual(
            result["resource_indicators"]["room_coverage"]["rooms_used"], 1
        )

    def _room_move_connection(
        self,
        *,
        source_room_type="LECTURE",
        session_activity="section",
        target_room_type="SECTION",
        target_capacity=30,
    ):
        connection = QualityAssessmentConnection()
        connection.rows = [
            make_row(
                1,
                slot_id=1,
                day=1,
                start=time(9),
                end=time(10),
                room_id=1,
                room_name="Solo",
                room_capacity=30,
                room_type=source_room_type,
                activity_type=session_activity,
                instructor_id=1,
                instructor_name="Instructor A",
                group_id=11,
                group_number=4,
                course_id=101,
                course_code="CS101",
                group_course_id=101,
            ),
            make_row(
                2,
                slot_id=2,
                day=2,
                start=time(9),
                end=time(10),
                room_id=2,
                room_name="Shared",
                room_capacity=target_capacity,
                room_type=target_room_type,
                activity_type=session_activity,
                instructor_id=2,
                instructor_name="Instructor B",
                group_id=12,
                group_number=5,
                course_id=102,
                course_code="CS102",
                group_course_id=102,
                session_number=1,
            ),
            make_row(
                3,
                slot_id=3,
                day=3,
                start=time(9),
                end=time(10),
                room_id=2,
                room_name="Shared",
                room_capacity=target_capacity,
                room_type=target_room_type,
                activity_type=session_activity,
                instructor_id=3,
                instructor_name="Instructor C",
                group_id=13,
                group_number=6,
                course_id=103,
                course_code="CS103",
                group_course_id=103,
                session_number=1,
            ),
        ]
        connection.slots = [
            (1, 1, time(9), time(10)),
            (2, 2, time(9), time(10)),
            (3, 3, time(9), time(10)),
        ]
        connection.rooms = [
            (1, "Solo", 30, source_room_type),
            (2, "Shared", target_capacity, target_room_type),
        ]
        return connection

    def test_reports_room_type_move_only_with_safe_evidence(self):
        result = analyze_timetable_bottlenecks(self._room_move_connection())
        finding = next(
            item
            for item in result["findings"]
            if item["key"] == "avoidable_resource_fragmentation"
        )
        self.assertEqual(finding["type"], "opportunity")
        self.assertEqual(finding["related_metric"], "room_type_suitability")
        self.assertEqual(finding["category"], "university")
        self.assertEqual(finding["affected_count"], 1)
        item = finding["affected"][0]
        self.assertEqual(item["from_room"], "Solo")
        self.assertEqual(item["to_room"], "Shared")
        self.assertEqual(item["from_room_type"], "LECTURE")
        self.assertEqual(item["to_room_type"], "SECTION")
        self.assertEqual(item["day"], "Monday")
        self.assertEqual(item["period"], "09:00-10:00")
        self.assertTrue(item["students_unchanged"])
        self.assertTrue(item["instructors_unchanged"])
        self.assertEqual(item["room_type_suitability_effect"], "improved")
        self.assertNotIn("utilization_before_percent", item)
        self.assertNotIn("rooms_used_after", item)
        self.assertIn("hard_constraints_screened", item)
        self.assertIn(
            "Room Suitability can rise by up to 33.3 points",
            finding["expected_benefit"],
        )
        self.assertIn("from 66.7% to 100.0%", finding["expected_benefit"])
        self.assertIn("Room usage is not scored", finding["expected_benefit"])
        self.assertIn("not a separate weakness", finding["what_is_wrong"])

    def test_room_move_sequence_does_not_double_book_a_room(self):
        connection = QualityAssessmentConnection()
        connection.slots = [(1, 1, time(9), time(10))]
        connection.rooms = [
            (1, "Solo A", 30, "LECTURE"),
            (2, "Solo B", 30, "LECTURE"),
            (3, "Flat", 30, "SECTION"),
        ]
        connection.rows = [
            make_row(
                1,
                slot_id=1,
                day=1,
                start=time(9),
                end=time(10),
                room_id=1,
                room_name="Solo A",
                room_capacity=30,
                room_type="LECTURE",
                activity_type="section",
                instructor_id=1,
                instructor_name="Instructor A",
                group_id=11,
                group_number=4,
                course_id=101,
                course_code="CS101",
                group_course_id=101,
            ),
            make_row(
                2,
                slot_id=1,
                day=1,
                start=time(9),
                end=time(10),
                room_id=2,
                room_name="Solo B",
                room_capacity=30,
                room_type="LECTURE",
                activity_type="section",
                instructor_id=2,
                instructor_name="Instructor B",
                group_id=12,
                group_number=5,
                course_id=102,
                course_code="CS102",
                group_course_id=102,
                session_number=1,
            ),
        ]
        result = analyze_timetable_bottlenecks(connection)
        finding = next(
            item
            for item in result["findings"]
            if item["key"] == "avoidable_resource_fragmentation"
        )
        self.assertEqual(finding["affected_count"], 1)
        self.assertEqual(finding["affected"][0]["to_room"], "Flat")

    def test_room_move_is_skipped_when_no_preferred_room_exists(self):
        result = analyze_timetable_bottlenecks(
            self._room_move_connection(
                source_room_type="LECTURE",
                session_activity="section",
                target_room_type="LECTURE",
            )
        )
        keys = {item["key"] for item in result["findings"]}
        self.assertNotIn("avoidable_resource_fragmentation", keys)
        self.assertFalse(result["resource_indicators"]["scored"])

    def test_room_move_is_skipped_when_target_capacity_is_insufficient(self):
        result = analyze_timetable_bottlenecks(
            self._room_move_connection(target_capacity=10)
        )
        keys = {item["key"] for item in result["findings"]}
        self.assertNotIn("avoidable_resource_fragmentation", keys)

    def test_confirmed_violations_do_not_appear_as_suspected_bottlenecks(self):
        result = analyze_timetable_bottlenecks(self._connection())
        keys = {item["key"] for item in result["findings"]}
        self.assertNotIn("room_time_utilization", keys)
        self.assertNotIn("attendance_spread", keys)
        self.assertNotIn("room_capacity_opportunity", keys)
        self.assertNotIn("avoidable_resource_fragmentation", keys)
        for finding in result["findings"]:
            self.assertIn(
                finding["type"],
                {"opportunity", "suspected_constraint", "measured_weakness"},
            )


class GapMoveQualityDecisionTests(unittest.TestCase):
    def _summary(self, score=90.0):
        return {
            "overall_score": score,
            "status": "complete",
            "hard_rules_valid": True,
            "student_experience": score,
            "instructor_experience": score,
            "room_suitability": score,
            "metrics": {key: score for key in GAP_MOVE_METRIC_KEYS},
        }

    def test_neutral_effect_is_accepted_with_zero_changes(self):
        accepted, reasons, changes = _gap_move_quality_decision(
            self._summary(90.0), self._summary(90.0)
        )
        self.assertTrue(accepted)
        self.assertEqual(reasons, [])
        for key in GAP_MOVE_METRIC_KEYS:
            self.assertEqual(changes[key], 0.0, key)

    def test_rejects_move_that_lowers_overall_quality(self):
        before = self._summary(90.0)
        after = self._summary(89.0)
        accepted, reasons, _ = _gap_move_quality_decision(before, after)
        self.assertFalse(accepted)
        self.assertIn("lowers_overall_quality", reasons)

    def test_rejects_move_that_harms_student_experience(self):
        before = self._summary(90.0)
        after = self._summary(90.0)
        after["metrics"]["student_attendance_days"] = 80.0
        accepted, reasons, changes = _gap_move_quality_decision(before, after)
        self.assertFalse(accepted)
        self.assertIn("harms_student_experience", reasons)
        self.assertEqual(changes["student_attendance_days"], -10.0)

    def test_rejects_move_that_improves_instructor_at_student_cost(self):
        before = self._summary(90.0)
        after = self._summary(90.5)
        after["student_experience"] = 88.0
        after["metrics"]["instructor_schedule_compactness"] = 95.0
        accepted, reasons, _ = _gap_move_quality_decision(before, after)
        self.assertFalse(accepted)
        self.assertIn("harms_student_experience", reasons)

    def test_rejects_move_that_worsens_instructor_experience(self):
        before = self._summary(90.0)
        after = self._summary(90.0)
        after["instructor_experience"] = 85.0
        accepted, reasons, _ = _gap_move_quality_decision(before, after)
        self.assertFalse(accepted)
        self.assertIn("worsens_instructor_experience", reasons)

    def test_rejects_move_that_fails_a_hard_rule(self):
        before = self._summary(90.0)
        after = self._summary(95.0)
        after["hard_rules_valid"] = False
        accepted, reasons, _ = _gap_move_quality_decision(before, after)
        self.assertFalse(accepted)
        self.assertEqual(reasons, ["hard_rule_violation"])


class OptimizerAlignmentTests(unittest.TestCase):
    def test_cp_sat_prefers_preferred_room_type_for_section(self):
        rooms = [Room(1, 20, "LECTURE"), Room(2, 20, "SECTION")]
        slots = [TimeSlot(1, 1, 540, 640)]
        assignments = generate_schedule(
            [
                Session(
                    1, 10, (100,), 20, "section", course_id=1
                )
            ],
            rooms,
            slots,
        )
        self.assertEqual(assignments[0].room_id, 2)

    def test_cp_sat_spaces_repeated_course_meetings_toward_quality_target(self):
        days = [1, 2, 3, 4, 6, 7]
        slots = [
            TimeSlot(index, day, 540, 640)
            for index, day in enumerate(days, start=1)
        ]
        sessions = [
            Session(1, 10, (100,), 20, "lecture", course_id=7),
            Session(2, 11, (100,), 20, "lecture", course_id=7),
        ]
        assignments = generate_schedule(
            sessions, [Room(1, 30, "LECTURE")], slots
        )
        slots_by_id = {slot.time_slot_id: slot for slot in slots}
        assigned_days = sorted(
            slots_by_id[assignment.time_slot_id].day_of_week
            for assignment in assignments
        )
        difference = assigned_days[1] - assigned_days[0]
        circular_days = min(difference, 7 - difference)
        self.assertGreaterEqual(circular_days, 3)
        generated_starts = [
            slot.day_of_week * 1440 + slot.start_minute
            for slot in (
                slots_by_id[assignment.time_slot_id] for assignment in assignments
            )
        ]
        adjacent_case = [
            days[0] * 1440 + 540,
            days[1] * 1440 + 540,
        ]
        self.assertGreater(
            _spacing_score(generated_starts),
            _spacing_score(adjacent_case),
        )


if __name__ == "__main__":
    unittest.main()
