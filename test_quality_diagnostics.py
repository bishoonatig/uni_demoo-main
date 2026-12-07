import unittest
from datetime import time

from services.quality_score import (
    _course_stream_detail,
    calculate_timetable_quality,
)
from services.timetable_diagnostics import (
    analyze_timetable_bottlenecks,
    build_quality_diagnostics,
)


class FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class QualityAssessmentConnection:
    def __init__(self):
        self.quality_rows = [
            (
                session_id, 1, 1, 30, False, 1, False, "lecture", 101,
                slot_id, day, time(9), time(10), 11, 20, 1, "Fall 2026",
                101, "CS101", 4,
            )
            for session_id, slot_id, day in ((1, 1, 1), (2, 2, 3))
        ]
        self.bottleneck_rows = [
            (
                session_id, 201, 1, "lecture", session_number, 1, "R1", 30,
                "LECTURE", False, slot_id, day, time(9), time(10), 1,
                "Instructor A", False, "CS101", 1, "Fall 2026", 4, 20,
            )
            for session_id, session_number, slot_id, day in (
                (1, 1, 1, 1),
                (2, 2, 2, 3),
            )
        ]
        self.slots = [
            (1, 1, time(9), time(10)),
            (2, 3, time(9), time(10)),
            (3, 2, time(11), time(12)),
        ]
        self.rooms = [(1, "R1", 30, "LECTURE")]

    def execute(self, query, _params=None):
        if "ts.session_number" in query:
            return FakeResult(self.bottleneck_rows)
        if "WHERE ts.id = ANY(%s)" in query:
            return FakeResult(self.quality_rows)
        if "SELECT id, name, capacity, room_type FROM rooms" in query:
            return FakeResult(self.rooms)
        if "SELECT id, day_of_week, start_time, end_time" in query:
            return FakeResult(self.slots)
        if "SELECT COUNT(*) FROM rooms" in query:
            return FakeResult([(1,)])
        raise AssertionError(f"Unexpected query: {query}")


class QualityDiagnosticsTests(unittest.TestCase):
    def _analyze_bottlenecks_on_days(self, day_count):
        connection = QualityAssessmentConnection()
        connection.slots = [
            (day, day, time(9), time(10))
            for day in range(1, day_count + 1)
        ]
        connection.rooms = [(1, "R1", 40, "LECTURE")]
        connection.bottleneck_rows = [
            (
                day, 201, 1, "lecture", day, 1, "R1", 40, "LECTURE", False,
                day, day, time(9), time(10), 1, "Instructor A", False,
                "CS101", 1, "Fall 2026", 4, 20,
            )
            for day in range(1, day_count + 1)
        ]
        return analyze_timetable_bottlenecks(connection)

    def test_course_distribution_details_name_the_affected_group_and_course(self):
        result = _course_stream_detail(
            [(1 * 1440 + 9 * 60, 1 * 1440 + 10 * 60),
             (3 * 1440 + 9 * 60, 3 * 1440 + 10 * 60)],
            "Group 4 (term 2)",
            "CS101",
            "lecture",
            52.3,
        )

        self.assertEqual(result["group"], "Group 4 (term 2)")
        self.assertEqual(result["course"], "CS101")
        self.assertEqual(result["meetings"], [
            "Monday 09:00-10:00",
            "Wednesday 09:00-10:00",
        ])
        self.assertEqual(result["gaps_between_meetings_hours"], [47.0, 119.0])

    def test_quality_report_identifies_the_group_and_course_behind_low_spacing(self):
        result = calculate_timetable_quality(
            QualityAssessmentConnection(),
            [{"session_id": 1}, {"session_id": 2}],
        )

        finding = next(
            item for item in result["diagnostics"]["findings"]
            if item["key"] == "course_distribution"
        )
        self.assertEqual(finding["affected"][0]["group"], "Group 4 (term Fall 2026)")
        self.assertEqual(finding["affected"][0]["course"], "CS101")
        self.assertEqual(
            finding["affected"][0]["gaps_between_meetings_hours"],
            [47.0, 119.0],
        )
        self.assertNotIn("bottlenecks", result["diagnostics"])
        bottlenecks = analyze_timetable_bottlenecks(QualityAssessmentConnection())
        self.assertNotIn(
            "instructor_teaching_day_distribution",
            {item["key"] for item in bottlenecks["findings"]},
        )
        room_usage = next(
            item for item in bottlenecks["findings"]
            if item["key"] == "room_time_utilization"
        )
        self.assertEqual(room_usage["affected"][0]["room"], "R1")
        self.assertEqual(room_usage["affected"][0]["utilization_percent"], 66.7)
        self.assertIn("flexibility", bottlenecks)

    def test_instructor_day_finding_requires_more_than_five_days(self):
        five_day_report = self._analyze_bottlenecks_on_days(5)
        six_day_report = self._analyze_bottlenecks_on_days(6)

        self.assertNotIn(
            "instructor_teaching_day_distribution",
            {item["key"] for item in five_day_report["findings"]},
        )
        finding = next(
            item for item in six_day_report["findings"]
            if item["key"] == "instructor_teaching_day_distribution"
        )
        self.assertEqual(finding["affected"][0]["active_days"], 6)
        self.assertIn("more than five days", finding["title"])

    def test_attendance_spread_finding_requires_four_days(self):
        three_day_report = self._analyze_bottlenecks_on_days(3)
        four_day_report = self._analyze_bottlenecks_on_days(4)

        self.assertNotIn(
            "attendance_spread",
            {item["key"] for item in three_day_report["findings"]},
        )
        finding = next(
            item for item in four_day_report["findings"]
            if item["key"] == "attendance_spread"
        )
        self.assertEqual(finding["affected"][0]["days"], 4)
        self.assertIn("four or more days", finding["title"])

    def test_quality_report_includes_all_200_streams_and_academic_term_names(self):
        connection = QualityAssessmentConnection()
        connection.quality_rows = [
            (
                session_id, 1, 1, 30, False, 1, False, "lecture", 101,
                slot_id, day, time(9), time(10), group_number + 10, 20, 1,
                "Fall 2026", 101, "CS101", group_number,
            )
            for group_number in range(1, 201)
            for session_id, slot_id, day in ((1, 1, 1), (2, 2, 3))
        ]

        result = calculate_timetable_quality(
            connection,
            [{"session_id": 1}, {"session_id": 2}],
        )

        finding = next(
            item for item in result["diagnostics"]["findings"]
            if item["key"] == "course_distribution"
        )
        self.assertEqual(len(finding["affected"]), 200)
        self.assertEqual(finding["affected"][0]["group"], "Group 1 (term Fall 2026)")

    def test_bottleneck_report_includes_all_200_affected_sessions_and_term_names(self):
        connection = QualityAssessmentConnection()
        connection.bottleneck_rows = [
            (
                session_id, 201, 1, "lecture", session_id, 1, "R1", 30,
                "LECTURE", False, ((session_id - 1) % 3) + 1,
                (1, 3, 2)[(session_id - 1) % 3], time(9), time(10), 1,
                "Instructor A", False, "CS101", 1, "Fall 2026",
                session_id, 10,
            )
            for session_id in range(1, 201)
        ]

        result = analyze_timetable_bottlenecks(connection)

        room_finding = next(
            item for item in result["findings"]
            if item["key"] == "room_capacity_mismatch"
        )
        flexibility_finding = next(
            item for item in result["findings"]
            if item["key"] == "low_scheduling_flexibility"
        )
        self.assertEqual(len(room_finding["affected"]), 200)
        self.assertEqual(len(flexibility_finding["affected"]), 200)
        self.assertIn("term Fall 2026", flexibility_finding["affected"][0]["groups"][0])
        self.assertEqual(room_finding["affected"][0]["room_capacity"], 30)
        self.assertEqual(room_finding["affected"][0]["actual_students"], 10)

    def test_improvement_guidance_prioritizes_theoretical_overall_gain(self):
        components = [
            {
                "key": "course_distribution",
                "category": "students",
                "label": "Course Distribution",
                "score": 80.0,
                "status": "complete",
            },
            {
                "key": "instructor_daily_workload_balance",
                "category": "instructors",
                "label": "Daily Teaching Workload Balance",
                "score": 50.0,
                "status": "complete",
            },
            {
                "key": "instructor_schedule_compactness",
                "category": "instructors",
                "score": 100.0,
                "status": "complete",
            },
            {
                "key": "instructor_teaching_day_distribution",
                "category": "instructors",
                "score": 100.0,
                "status": "complete",
            },
            {
                "key": "room_capacity_fit",
                "category": "university",
                "score": 90.0,
                "status": "complete",
            },
            {
                "key": "room_time_utilization",
                "category": "university",
                "score": 100.0,
                "status": "complete",
            },
        ]

        result = build_quality_diagnostics(
            components,
            {"students": 33, "instructors": 33, "university": 34},
        )

        self.assertEqual(
            [finding["key"] for finding in result["findings"]],
            ["course_distribution", "instructor_daily_workload_balance", "room_capacity_fit"],
        )
        self.assertEqual(result["findings"][0]["potential_overall_points"], 6.6)
        self.assertEqual(result["findings"][1]["potential_overall_points"], 5.5)
        self.assertEqual(result["findings"][2]["potential_overall_points"], 1.7)
        self.assertEqual(result["findings"][0]["target_score_percent"], 100.0)

    def test_reports_incomplete_metric_but_skips_not_applicable_and_perfect_metrics(self):
        result = build_quality_diagnostics(
            [
                {
                    "key": "room_capacity_fit",
                    "category": "university",
                    "label": "Room Capacity Fit",
                    "score": None,
                    "status": "incomplete",
                    "explanation": "A physical session has no valid room.",
                },
                {
                    "key": "room_time_utilization",
                    "category": "university",
                    "score": None,
                    "status": "not_applicable",
                },
                {
                    "key": "course_distribution",
                    "category": "students",
                    "score": 80.0,
                    "status": "complete",
                },
            ],
            overall_score_valid=False,
        )

        incomplete = next(
            finding for finding in result["findings"]
            if finding["key"] == "room_capacity_fit"
        )
        student_metric = next(
            finding for finding in result["findings"]
            if finding["key"] == "course_distribution"
        )
        self.assertEqual(len(result["findings"]), 2)
        self.assertEqual(incomplete["severity"], "critical")
        self.assertEqual(
            incomplete["recommendation"],
            "A physical session has no valid room.",
        )
        self.assertIsNone(student_metric["potential_overall_points"])


if __name__ == "__main__":
    unittest.main()
