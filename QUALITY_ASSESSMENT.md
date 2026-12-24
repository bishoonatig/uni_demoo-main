# Timetable Quality Assessment and Diagnosis

This document describes the redesigned quality score and diagnosis system used by the AAST Campus Timetable Generator. It uses an eight-metric scored assessment, separate hard-constraint verification, evidence-based diagnosis, and a CP-SAT objective that follows the same quality philosophy.

**Two room measures are not scored:** room capacity and room usage. Room capacity and room fit are verified as hard constraints only. Rooms Used and Room Usage are descriptive statistics. Using all rooms is not inherently bad, unused room time is not automatically a scheduling problem, and using fewer rooms is not automatically better.

## 1. Problems with the previous methodology

- **Arbitrary weights.** The old score used 33 / 33 / 34 across students, instructors, and university, and split each category equally without justification.
- **Misleading perfect scores.** A course with one weekly meeting scored 100 for "course distribution" because its cyclic gap had zero variance. A cohort or instructor active on one day scored 100 for balance or attendance. Missing variation was treated as excellence.
- **Perverse instructor metric.** "Teaching-day distribution" scored 100 for one teaching day and 0 for teaching all seven defined days. A normal five-day timetable scored 33.3.
- **Room capacity in the score.** Seat occupancy rewards room size and input size, not timetable quality. Capacity is now a hard constraint only.
- **Room usage penalty.** Dividing by the number of rooms opened treats every extra room as a defect. Using more rooms can be reasonable when it gives students and instructors better schedules. Rooms Used and Room Usage are now descriptive, not scored.
- **Wrong unit for student experience.** The old student metric did not measure daily load, campus days, daily intensity, or repeated-course spacing against an ideal interval.
- **Duplicated and generic diagnostics.** Old findings repeated similar statements and gave generic advice without naming affected entities.
- **Feasibility was not checked.** A timetable could break hard rules and still receive a quality percentage with one incomplete metric.
- **Optimizer mismatch.** The solver optimized different goals from the score, including a global physical-day term that existed only as a utilization proxy.

## 2. Stakeholder model and weights

Three perspectives cover the people and operations affected by a timetable:

| Perspective | Weight | What it measures and why it matters |
|---|---:|---|
| Students | 35% | Daily workload balance, workload intensity, campus attendance days, and spacing of repeated course meetings. Students are the largest affected group and attend every session of their cohort. |
| Instructors | 30% | Daily teaching balance, schedule compactness, and number of teaching days. These affect teaching quality, preparation time, and staff retention. |
| Room Suitability (API key `university`) | 35% | Room-type suitability: whether sessions use the suitable room type for their activity. This score measures whether classes are assigned to suitable room types. It does not measure how frequently rooms are used or how much room time is occupied. Rooms Used and Room Usage are descriptive and not scored. |

Weights inside each perspective sum to 100:

| Perspective | Metric | Weight | Weight justification |
|---|---|---:|---|
| Students | Course meeting spacing | 30% | Repeated meetings spread across the week improve retention and rhythm; only multi-meeting streams are measurable. |
| Students | Daily student workload balance | 30% | Uneven heavy and light days are the most common student scheduling complaint and are directly controllable by placing sessions. |
| Students | Daily student workload intensity | 20% | Long single days cause fatigue, but the metric overlaps partly with balance and attendance. |
| Students | Campus attendance days | 20% | Fewer campus days reduce travel and waiting, but campus days cannot fall below what hard attendance rules allow. |
| Instructors | Instructor daily workload balance | 30% | Uneven teaching load between days affects preparation and fatigue. |
| Instructors | Instructor schedule compactness | 45% | Idle gaps force instructors to wait on campus. This is the instructor inconvenience most directly reduced by moving sessions. |
| Instructors | Instructor teaching-day load | 25% | More teaching days reduce focus and preparation time, but the metric overlaps partly with compactness and balance. |
| Room Suitability | Room type suitability | 100% | It is the only defensible scored operational metric left after capacity and room usage were removed from scoring. |

Stakeholder weights remain 35 / 30 / 35. The Room Suitability perspective has one scored metric. Room usage does not penalize opening more rooms or leaving room time unused.

## 3. Scored metric definitions

All scores use a bounded 0–100 scale. Higher is better. A score of 100 means the best result the data can justify, not perfect feasibility or global optimality.

### 3.1 Even spread of repeated classes (students, 30%)

- **What it measures:** How evenly repeated meetings of the same course and activity are spread across the week for each cohort.
- **Formula:** For each cohort/course/activity stream with `k ≥ 2` meetings, cyclic start-to-start gaps `g_i` in minutes with `W = 10080` (7 days):
  `score = 100 × (1 − Σ|g_i − W/k| / (2W(k−1)/k))`.
  Stream scores are averaged weighted by cohort size.
- **Inputs:** Saved sessions, slot day and start, course, activity, cohort `(term_id, group_number)`, cohort size.
- **Normalization:** 100 = equal gaps of `W/k`; 0 = meetings clustered as closely as possible; 50 = halfway.
- **Edge cases:** Single-meeting streams are excluded, not scored 100. If no stream has two or more meetings, the metric is `not_applicable`.
- **Optimizer:** Direct soft penalty for pairs of repeated meetings closer than ideal `W/k`.

### 3.2 Daily student workload balance (students, 30%)

- **What it measures:** How evenly a cohort's teaching minutes are distributed across active days.
- **Formula:** For each cohort with at least two active days, `score = 100 / (1 + CV)` where `CV = population standard deviation(daily minutes) / mean(daily minutes)`. Cohort scores are averaged weighted by cohort size.
- **Inputs:** Cohort-daily sums of session duration; online and in-person sessions both contribute.
- **Normalization:** 100 = equal minutes on every active day; 50 = `CV = 1`.
- **Edge cases:** One-day or zero-day cohorts are excluded. If no cohort has two active days, `not_applicable`.
- **Optimizer:** Direct pairwise daily-minute difference penalty.

### 3.3 Daily student workload intensity (students, 20%)

- **What it measures:** Excessively long days, measured in teaching minutes.
- **Formula:** Each cohort-day scores 100 at `minutes ≤ 300` (5 hours), then falls linearly to 0 at `minutes ≥ 540` (9 hours):
  `score = 100 × (1 − (minutes − 300) / 240)` inside the ramp. Cohort-days are averaged weighted by cohort size.
- **Inputs:** Cohort-daily teaching minutes (online and in-person).
- **Normalization:** 100 = at most 5 hours; 50 = 7 hours; 0 = 9 or more hours.
- **Edge cases:** No cohort-days → `not_applicable`.
- **Optimizer:** Direct penalty above 300 daily cohort minutes.

### 3.4 Campus attendance days (students, 20%)

- **What it measures:** How many distinct days a cohort must come to campus.
- **Formula:** `score = 100 × 0.85^(days − 1)`, where `days` counts distinct days with at least one in-person session. Scores are averaged weighted by cohort size.
- **Inputs:** Saved sessions with `is_online`, day, cohort mapping.
- **Normalization:** 1 day = 100; 2 = 85; 3 = 72.25; 4 = 61.4; 5 = 52.2.
- **Edge cases:** Online-only days do not count as campus days. Cohorts with no in-person sessions are excluded; all online → `not_applicable`.
- **Optimizer:** Partial: penalizes every attended cohort-day, including online, which is at least as strong as the metric.

### 3.5 Instructor daily workload balance (instructors, 30%)

- **What it measures:** How evenly an instructor's teaching minutes are spread across active teaching days.
- **Formula:** For each instructor with at least two teaching days, `score = 100 / (1 + CV)` over daily teaching minutes. Qualifying instructors are averaged equally.
- **Inputs:** Assigned sessions, instructor id, day, duration.
- **Edge cases:** One-day instructors are excluded. Unassigned sessions are excluded with a note.
- **Optimizer:** Direct pairwise daily-minute difference penalty.

### 3.6 Instructor schedule compactness (instructors, 45%)

- **What it measures:** Idle time between an instructor's sessions on the same day.
- **Formula:** For each instructor-day with at least two sessions, `score = 100 × teaching minutes ÷ (last end − first start)`. Each instructor averages qualifying days; qualifying instructors are averaged equally.
- **Inputs:** Instructor sessions with start/end times and covered periods for seconded two-period lectures.
- **Normalization:** 100 = contiguous sessions; 50 = half of the day span is teaching.
- **Edge cases:** Single-session days and free days are not penalized. No qualifying instructor-day → `not_applicable`.
- **Optimizer:** Direct idle-minute penalty per instructor-day.

### 3.7 Instructor teaching-day load (instructors, 25%)

- **What it measures:** Number of distinct days an instructor teaches.
- **Formula:** `score = max(0, 100 − 10 × (active teaching days − 1))` per assigned instructor, averaged equally.
- **Normalization:** 1 day = 100; 3 = 80; 5 = 60; 7 = 40.
- **Edge cases:** Unassigned sessions excluded; no assigned instructors → `not_applicable`.
- **Optimizer:** Direct penalty for each instructor-day presence.

### 3.8 Room type suitability (Room Suitability, 100% of area, 35% overall)

- **What it measures:** Whether in-person sessions use the preferred room type for their activity. This score measures whether classes are assigned to suitable room types. It does not measure how frequently rooms are used or how much room time is occupied.
- **Formula:** `100 × Σ(duration of matching sessions) ÷ Σ(duration of in-person sessions with a known lecture/section/lab type)`. Preferred matches: lecture → LECTURE, lab → LAB, section → SECTION.
- **Inputs:** Activity type, room type, duration for in-person sessions.
- **Normalization:** 100 = all in-person teaching minutes use the preferred room type; 50 = half do.
- **Interpretation:** Hard rules require lecture and lab rooms to match; sections may legally use any room, but a SECTION room is preferred, so a section in a lecture or lab room scores lower.
- **Edge cases:** Missing room or room type → `incomplete`; no recognized activity or no in-person sessions → `not_applicable`.
- **Optimizer:** Direct penalty when a section uses a non-SECTION room type. Room capacity, rooms used, and room usage are never part of the formula.

## 4. Descriptive room measurements and room-type move options

These room values are shown for information and diagnosis. Rooms Used and Room Usage are **not scored** and do not change the overall, perspective, or metric score. Room Suitability is the scored perspective in section 3.8.

### 4.1 Rooms Used (room coverage)

- **Definition:** `rooms_used`, `total_rooms`, and `coverage_percent = 100 × rooms_used ÷ total_rooms`.
- **Meaning:** Shows how many available rooms have at least one scheduled class.
- **Policy:** Not a quality weakness by itself. Using all rooms, or using very few rooms, is not automatically good or bad. It is not optimized by the scheduler.

### 4.2 Room Usage

- **Definition:** `100 × occupied room-minutes ÷ (all rooms × all defined weekly slot-minutes)`.
- **Inputs:** In-person sessions with a valid room, duration, day; all defined slots; all rooms. Room capacity is never read. Room calendars are not stored, so every room is assumed available in every defined period.
- **Meaning:** Shows the percentage of available room time occupied by scheduled in-person classes. All rooms and all defined weekly periods are in the denominator, including unused rooms and unused periods.
- **Policy:** Descriptive only, not scored. Unused room time is not automatically a scheduling problem, and using fewer rooms is not automatically better. If any in-person class has no valid room, room usage is marked unavailable instead of reporting a misleading value.

### 4.3 Room type move option (diagnostic opportunity only)

A room move is recommended only when all of these conditions hold:

1. The class is not in its preferred room type: lecture → LECTURE, lab → LAB, section → SECTION.
2. A free room of the preferred room type is available at the same day and period and has enough seats for the class.
3. The move keeps the same day, period, instructor, and student groups, so student and instructor schedules do not change.
4. All required scheduling rules, including room capacity and room type rules, still pass.

Moves are screened in a deterministic sequence. After each accepted move, room intervals are updated so two classes never move into the same room at the same time. The finding reports the exact session, source and target room, unchanged schedules, hard checks, and the calculated change in Room Suitability. It does not recommend a move to raise room usage or to reduce the number of rooms used. The moves must be confirmed in the editor because room calendars are not stored.

## 5. Missing data and aggregation

The scoring code uses three metric statuses: `complete`, `not_applicable`, and `incomplete`.

1. **Not-applicable metric:** It is excluded and the remaining metrics in the perspective share its weight by their nominal weights. The API reports `reweighted`, `not_applicable_metrics`, and `effective_metric_weights`. Effective weights sum to 100 inside every complete perspective.
2. **Incomplete metric:** The perspective becomes incomplete and the overall score is withheld (`status: "incomplete"`).
3. **All metrics in a perspective not applicable:** That perspective is `not_applicable` and the overall score is withheld. Since Room Suitability has only room type suitability, a timetable with no in-person sessions with recognized activity withholds the overall score.
4. **Overall aggregation:** weighted average of the three perspective scores using 35 / 30 / 35, with effective metric weights inside each area. No extra ceiling is applied for metrics that do not apply, because they are excluded from the scored measurements and the overall score stays a weighted average of the available measurements. The API still reports `methodology.coverage.unmeasured_weight_percent` for transparency and `score_ceiling: 100.0` when all areas are complete (or `null` when a score is withheld). Rating bands: Excellent ≥ 85, Good ≥ 70, Acceptable ≥ 55, Poor < 55. Withheld score → "Not rated".

Invalid session or time-slot data (`invalid_core_data`) marks every scored metric incomplete and withholds all scores. Descriptive resource indicators are then marked unavailable.

## 6. Hard constraints versus soft quality

Hard constraints are pass/fail rules and are never quality points. `_validate_hard_constraints` in `services/quality_score.py` checks the saved timetable independently:

- overlaps for cohort, instructor, and physical room;
- instructor and cohort daily session limits (4 per day);
- cohort attendance-day limit (5 days);
- cohort no-idle-gap rule inside a day;
- minimum 3 distinct courses on non-Friday attended days when the cohort has at least 3 weekly courses;
- Friday eligibility;
- seconded offline lectures on Friday or Saturday across two consecutive periods;
- online sessions must not have a room;
- in-person sessions need a valid room, enough capacity, and required room type for lectures and labs.

A confirmed violation sets `feasibility.valid = false`, sets `status = "infeasible"`, withholds `score_percent`, and lists violations with affected entities. Component scores may still be returned for diagnosis, but the UI marks them as diagnostic only and displays no rating. Room capacity violations are reported only here as hard constraints; capacity never changes any soft metric.

A high score is not proof of feasibility and not proof of global optimality. The saved timetable is evaluated as data; the scheduler is the final authority for any proposed change.

## 7. Diagnosis methodology

### 7.1 Quality findings (`build_quality_diagnostics`)

One finding is created for each scored metric below `QUALITY_FINDING_THRESHOLD = 95`, plus critical findings for incomplete metrics. Fields:

- `key`, `type` (`measured_weakness` or `incomplete_data`), `category`, `severity` (`critical`, `high`, `medium`, `low`);
- `what_is_wrong`, `evidence`, `where`, `who_affected`, `why_it_happens` (likely cause, not proven fact), `recommendation`, `expected_benefit`;
- `affected`: structured affected entities with details;
- `potential_overall_points`: theoretical maximum `perspective weight × effective metric share × (100 − score)`, assuming other measures stay fixed. The effective share comes from `effective_metric_weights`, so it reflects weight shared with other measures when one measure in the area does not apply. It is a ceiling, not a guaranteed or predicted gain; the sum across findings equals the maximum remaining gain in the scored measures.

Severity: critical < 50, high < 65, medium < 80, low < 95. Incomplete data is always critical. Findings are sorted by expected overall gain and severity. Room usage has no quality finding because it is not scored.

### 7.2 Opportunities and suspected bottlenecks (`analyze_timetable_bottlenecks`)

- **Instructor gap opportunity (`type: opportunity`):** Instructor-days with idle gaps where a session on another day of the same instructor has a screened alternative inside the gap that reduces total idle time. Every candidate move is also checked with the real quality formulas before and after (`calculate_quality_from_snapshot` on a moved copy of the snapshot). It compares the overall score, student experience, instructor experience, and the seven student/instructor measures: student daily balance, student daily intensity, student attendance days, course meeting spacing, instructor daily balance, instructor compactness, and instructor teaching days. A move is rejected if it fails a hard rule, lowers overall quality, lowers any student measure or student experience, or lowers instructor experience. Each listed move includes `quality_before`, `quality_after`, `quality_changes`, and the overall, student, and instructor changes. Rejected moves are counted in `gap_move_screening.rejected_moves` with `rejection_reasons`. Moves are sorted by instructor benefit, then overall benefit, then idle time reduced.
- **Room type move option (`key: avoidable_resource_fragmentation`, `type: opportunity`, `related_metric: room_type_suitability`):** Optional same-period room move that meets all conditions in section 4.3. The key is kept for API compatibility. The finding states that it is a checked move option for Suitable Room Type, not a separate weakness, and reports the calculated Room Suitability gain.
- **Low scheduling flexibility (`type: suspected_constraint`):** Sessions with at most one checked alternative period, with observed blockers. Blockers are facts about failed candidate checks, not proven root causes.
- **Flexibility summary:** total sessions, constrained-session count, average direct alternatives, blocker counts.
- **Resource indicators:** the same descriptive Rooms Used and Room Usage summary returned by the quality assessment.

Every screened candidate is a preliminary conflict-screened alternative, not a full-scheduler-verified move. Moves are checked one at a time or in a recorded sequence and can interact; re-assess after each change.

### 7.3 Separation of claims

| Claim type | Where it appears |
|---|---|
| Confirmed hard-constraint violation | `feasibility.violations` and the red feasibility card; status `infeasible` |
| Measured quality weakness | Quality finding with `type: measured_weakness`, score, evidence, affected entities |
| Improvement opportunity | Bottleneck finding with `type: opportunity`, screened alternative, expected effect |
| Suspected cause or bottleneck | `why_it_happens` text and `type: suspected_constraint`; described as likely or observed |
| Descriptive resource use | `resource_indicators`, marked `scored: false`; no quality points |

## 8. Recommendation methodology

Recommendations are data-based and name affected items where possible:

- move a named session from a listed source day/period to a target period, or reduce a named cohort's heavy day;
- consolidate named instructors' sessions or fill listed idle periods;
- reorganize room type usage using only activity type and room type, never room capacity;
- review listed constrained sessions and blockers before relaxing a structural limit.

A room type move is recommended only with the overall-safe evidence in section 4.3. The system does not suggest moving rooms just to raise room usage, fill empty rooms, or use fewer rooms. Gap-filling moves are rejected when they lower overall quality, lower student experience, or lower instructor experience, and each listed move reports actual before-and-after metrics from the existing formulas instead of estimated points. Other recommendations were screened against direct rules and consider effects on students and instructors. Expected score changes for quality weaknesses are always theoretical ceilings, not predicted improvements. There are no capacity-based recommendations.

## 9. Relationship with the CP-SAT optimizer

`timetable_scheduler.py` keeps every hard constraint and adds soft terms for scored quality dimensions. Room capacity remains a hard constraint only. Rooms Used and Room Usage are descriptive and have no optimizer term; the old seat-waste term and global physical-day term were removed.

There are now two optimization modes that share this CP-SAT model and these hard constraints. **Balanced Optimization** keeps the original weights unchanged and is the default. **Instructor-Focused Optimization** raises instructor compactness, teaching-day, and daily-balance weights, adds instructor overload, long-span, and isolated-day terms, and adds minimax fairness terms for the worst-placed instructor while keeping student guardrail weights. Mode selection is exposed through the API, frontend, and tests; details and measured results are in [OPTIMIZATION_MODES.md](OPTIMIZATION_MODES.md).

| Quality metric | Optimizer alignment |
|---|---|
| Course meeting spacing | Direct: pairwise penalty when repeated meetings are closer than ideal `W/k` separation. |
| Student daily workload balance | Direct: pairwise daily-minute difference penalty across attended days. |
| Student daily workload intensity | Direct: penalty for cohort daily minutes above 300. |
| Student campus attendance days | Partial: penalty for every attended cohort-day; score counts only in-person days. |
| Instructor daily workload balance | Direct: pairwise daily-minute difference penalty. |
| Instructor schedule compactness | Direct: idle-minute penalty per instructor-day. |
| Instructor teaching-day load | Direct: penalty for each instructor-day presence. |
| Room type suitability | Direct: penalty when a section uses a non-section room type. |

Limits:

- Room-type suitability is the only university metric in the objective because other room-use measures are descriptive.
- Student campus days count only in-person days in the score, while the hard model records every attended day including online. The solver penalty is at least as strong as the metric.
- Room capacity is enforced by hard constraints (`capacity >= student_count`) and never appears in the objective.
- The objective is still a weighted soft objective with a wall-clock timeout. A solved timetable is feasible and balanced toward quality, not guaranteed globally optimal.
- The documented "seconded offline lectures prefer Friday" rule remains a soft penalty for Saturday placements.

## 10. Frontend redesign and API changes

`static/js/quality.js` and `static/styles.css` render:

- overall score ring, rating, status, a note when measures do not apply, and hard-constraint badge;
- three perspective cards with weight, score, status, reweighting note, and strengths, with the Room Suitability explanation;
- confirmed hard-constraint violations in a dedicated card;
- prioritized quality findings with structured fields and collapsible affected lists;
- improvement opportunities and bottleneck analysis from `GET /api/schedule/quality-diagnostics`, with loading, error/retry, flexibility summary, and affected entities;
- a Room Measurements section with Rooms Used, Room Usage, and Room Suitability cards, the "Room suitability and room usage measure different things" explanation, and a collapsible per-room descriptive list;
- scored metric cards with score, effective weight, status, collapsible formula, and affected count;
- collapsible methodology card with formulas, weights, optimizer alignment, descriptive indicator rules, assumptions, and limitations.

The dashboard and schedule progress colors use the same rating thresholds. Manual session edits, swaps, deletes, and generation call `refreshQualityAssessment()`.

API behavior:

- `GET /api/schedule` still returns `sessions`, `quality`, `scheduled_sessions`, and `is_current`.
- The quality object keeps `score_percent`, `status`, `rating`, `components`, `stakeholder_categories`, `stakeholder_weights`, `diagnostics`, `weights`, `assumptions`, and `description`, and includes `feasibility`, `resource_indicators`, `data_issues`, and `methodology`.
- `resource_indicators` contains `room_coverage`, `room_time_utilization` (all rooms × all defined weekly period minutes), `per_room`, `scored: false`, and an explanatory note. No capacity values are included.
- `GET /api/schedule/quality-diagnostics` still returns findings, flexibility, limitations, and availability, and adds descriptive `resource_indicators`.
- Removed component keys: `room_capacity_fit` and `room_time_utilization`. The only university component is `room_type_suitability` at 100% of the perspective.
- No database schema change.

Files changed:

- `services/timetable_snapshot.py` (new shared normalized loader and `room_resource_summary`)
- `services/quality_score.py`
- `services/timetable_diagnostics.py`
- `timetable_scheduler.py`
- `static/js/quality.js`, `static/js/dashboard.js`, `static/js/schedule.js`, `static/styles.css`
- `test_quality_diagnostics.py`
- `README.md`
- `QUALITY_ASSESSMENT.md`

## 11. Data limitations and proposed future fields

- Cohorts are `(academic_term_id, group_number)`. Individual student enrollment is not stored; group size is the cohort weight.
- Student workload includes online and in-person sessions; campus attendance counts only in-person days.
- Instructor availability is only the stored `friday_available` flag. Preferred days and campus locations are not stored, so travel between locations cannot be scored.
- Room availability calendars, equipment, and maintenance blocks are not stored; room usage assumes every room is usable in every defined slot. Room type moves must be confirmed in the editor.
- Proposed fields not added now: per-student enrollment, instructor preferred days, room availability calendars and equipment, campus locations, and travel times. They would improve future assessment but are not required for this redesign.

## 12. Tests and validation

`test_quality_diagnostics.py` contains 44 tests covering:

- metric formulas, thresholds, boundary values, and pure helper functions;
- weights summing to 100, exact room suitability weight (`room_type_suitability: 100`), metric labels, and optimizer alignment having only scored metrics;
- absence of `room_capacity_fit` and `room_time_utilization` from weights, components, and diagnostics;
- aggregation, not-applicable reweighting without a score cap, effective metric weights, incomplete metrics, categories with no applicable metric;
- edge cases: single meeting excluded from spacing, single day excluded from balance, intensity thresholds, room capacity hard violation, invalid slot data, unassigned instructors;
- hard-constraint separation: Friday eligibility, cohort idle gaps, capacity violation reported only as hard constraint;
- capacity independence: changing room capacity does not change the soft score or answer metrics;
- descriptive room independence: adding an unused room changes Rooms Used and Room Usage but leaves the quality score and components unchanged; room usage includes unused rooms and all defined weekly periods; an in-person class without a room marks room usage unavailable;
- descriptive indicators marked `scored: false`; no room-time quality finding;
- diagnosis: prioritization, expected points using effective area share, incomplete data, affected entities, instructor gap opportunities;
- gap-filling quality checks: positive instructor effect with neutral student metrics accepted and reported before/after; a move that lowers overall quality, student attendance days, and instructor experience is rejected and counted; pure decision tests cover neutral effect, lower overall quality, student harm, instructor gain at student cost, lower instructor experience, and hard-rule failure;
- room type moves: verified same-period move with unchanged student/instructor schedules and calculated Room Suitability gain; skipped when no preferred room exists or target capacity is insufficient; sequential screening avoids double-booking a room; no move is based on room usage; no capacity recommendation;
- optimizer alignment: preferred room type for sections, spacing repeated meetings.

Scheduler tests in `test_timetable_scheduler.py` cover hard constraints, generation behavior, room-type preference, seconded Friday/Saturday rule, and room capacity limits; with `TIMETABLE_SOLVER_WORKERS=1` all 34 pass. The default multi-worker run can show a pre-existing suite-only StopIteration in `test_student_has_no_gaps_and_at_least_two_days_off`; the test passes alone and the failure also exists on the untouched baseline.

Live example (358 sessions, 27 rooms, 42 slots): status `complete`, score 85.4 (`Excellent`), feasibility valid. Student Experience 77.9, Instructor Experience 77.2, Room Suitability 100.0. One measure (Even Spread of Repeated Classes, 10.5% of overall weight) does not apply because every course series meets once per week; the other measures in Student Experience share its weight (42.9% / 28.6% / 28.6%), and `score_ceiling` is 100.0. Rooms Used: 21 of 27 rooms (77.8%). Room Usage: 31.0% (35,100 occupied room-minutes out of 113,400 available room-minutes across all 27 rooms and all 4,200 defined weekly period-minutes). Room Suitability is 100.0%: all in-person class minutes use the preferred room type. Both room-use values are descriptive and not scored. Six quality findings are reported, with possible overall improvements summing to the remaining 14.6 points (3.4 + 3.0 + 2.3 + 2.1 + 2.0 + 1.8); no room type move is suggested because suitability is already 100%.

Run validation from the project root:

```bash
.venv/Scripts/python.exe -m unittest test_quality_diagnostics
TIMETABLE_SOLVER_WORKERS=1 .venv/Scripts/python.exe -m unittest test_timetable_scheduler
```
