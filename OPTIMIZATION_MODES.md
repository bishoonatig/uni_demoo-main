# Optimization Modes: Balanced and Instructor-Focused

This document describes the two optimization modes of the AAST Campus Timetable Generator and the measured comparison on the live database. Both modes use the same CP-SAT model, the same hard constraints, and the same quality assessment. Only the soft objective profile changes.

## 1. How the CP-SAT objective worked before this change

`timetable_scheduler.py` builds one CP-SAT model for all sessions and terms. Hard constraints are far above the objective:

- one period for each session, with classroom conflict, instructor conflict, and shared student-cohort conflict prevention;
- room capacity and room type fit (hard rules; capacity is never scored);
- at most 4 sessions per instructor per day and per cohort per day;
- at most 5 attended days per cohort, with at least 2 days off;
- no idle gaps inside a cohort day;
- at least 3 different courses on each non-Friday attended day when the cohort has at least 3 weekly courses;
- Friday eligibility and seconded offline lecture rules (Friday/Saturday, two consecutive periods);
- online sessions have no physical room;
- locked time slots and rooms are fixed;
- wall-clock timeout `TIMETABLE_MAX_SOLVE_SECONDS` (default 120 seconds).

The soft objective is a weighted sum scaled by `objective_scale = 1_000_000`:

| Soft term | Balanced weight | Purpose |
|---|---:|---|
| Student daily workload balance | 12 | Pairwise daily-minute differences across active cohort days |
| Student attendance days | 11 | Penalty for each attended cohort-day |
| Student daily workload intensity | 10 | Penalty for cohort minutes above 300 per day |
| Course meeting spacing | 10 | Penalty when repeated meetings are closer than ideal `W/k` |
| Instructor teaching days | 8 | Penalty for each instructor-day presence |
| Instructor daily workload balance | 18 | Pairwise daily-minute differences across active instructor days |
| Instructor schedule compactness | 15 | Penalty for idle minutes between first and last session on each instructor-day |
| Room type suitability | 8 | Penalty when a section uses a non-section room type |
| Seconded Friday preference | 3 | Penalty for seconded offline lectures on Saturday |

The quality assessment (`services/quality_score.py`) is unchanged and remains independent. It scores the saved timetable; the two modes do not change the score formula.

## 2. What was already implemented and what was missing

Already implemented instructor terms:

- **Instructor schedule compactness:** idle-minute penalty per instructor-day.
- **Instructor teaching-day load:** penalty for each instructor-day presence.
- **Instructor daily workload balance:** pairwise daily-minute difference penalty.
- **Seconded Friday preference:** soft penalty for Saturday placements.

Missing or weak points:

- **No fairness guard:** the compactness and day terms are averages across instructors. One instructor can receive a poor schedule while the average improves.
- **No isolated-day term:** a one-session teaching day costs the same as any other day and is not specifically discouraged.
- **No long-span term:** a long day span above 6 hours was not separately penalized.
- **No instructor overload guard:** concentrating all weekly hours into one exhausting day could still be chosen because compactness rewards fewer days.
- **No mode selection:** the objective weights were fixed and the API/frontend had no way to choose a strategy.

## 3. Chosen strategy: weighted objective with minimax fairness terms

A two-stage lexicographic solve was considered. It would first solve Balanced, freeze a student-quality bound, then solve Instructor-Focused. It was rejected because:

- it needs two CP-SAT solves inside the same wall-clock timeout, which increases timeout risk on the live 358-session model;
- the first stage may stop at a feasible solution rather than the optimum, so the frozen bound is not a stable reference;
- it adds substantial complexity to timeout and infeasibility handling.

The selected design uses one solve with explicit weights and **minimax fairness variables**:

- `worst_instructor_weekly_idle >= weekly idle minutes of each instructor`
- `worst_instructor_teaching_days >= active teaching days of each instructor`
- `worst_instructor_daily_span >= span of each instructor-day`

These terms penalize the worst individual schedule directly, so improving the average cannot hide a very poor instructor. The student terms stay active with comparable or stronger weights as guardrails, and hard constraints are unchanged. Unknown inputs stay infeasible; unknown mode names return HTTP 400.

### Objective profiles

| Objective term | Balanced | Instructor-Focused |
|---|---:|---:|
| Student daily workload balance | 12 | 12 |
| Student attendance days | 11 | 12 |
| Student daily workload intensity | 10 | 18 |
| Course meeting spacing | 10 | 8 |
| Instructor teaching days | 8 | 36 |
| Instructor daily workload balance | 18 | 26 |
| Instructor schedule compactness | 15 | 50 |
| Instructor daily intensity (above 300 minutes) | 0 | 120 |
| Instructor long span (above 360 minutes) | 0 | 10 |
| Instructor isolated single-session day | 0 | 24 |
| Fairness: worst instructor weekly idle | 0 | 24 |
| Fairness: worst instructor teaching days | 0 | 20 |
| Fairness: worst instructor daily span | 0 | 14 |
| Room type suitability | 8 | 8 |
| Seconded Friday preference | 3 | 3 |

Balanced values are exactly the original weights. Zero values in Balanced mean the new terms are not added to the Balanced model, so Balanced behavior is unchanged.

Normalization keeps terms comparable:

- per-day idle and intensity coefficients divide by the number of instructor-day options, so the weight is a global budget;
- minimax weekly idle divides by `7 × 720` minutes; minimax teaching days divides by 7; minimax daily span divides by 1440 minutes;
- room-type and seconded terms keep the original formulas.

### Student and university guardrails

Instructor-focused mode is not allowed to ignore students or operations:

- all student terms remain positive; student daily intensity rises from 10 to 18 and attendance from 11 to 12;
- every hard student rule remains absolute (daily session limit, attendance limit, no-gap rule, minimum daily courses, conflicts);
- room-type suitability and seconded Friday preference keep the same weights as Balanced;
- the daily instructor intensity penalty starts above 300 teaching minutes and penalizes overload, so compaction cannot create an exhausting day.

## 4. Reusing the existing architecture

- `timetable_scheduler.generate_schedule(..., optimization_mode="balanced")` selects the profile. The model and hard constraints are shared.
- `services/optimizers/base.py` adds `optimization_mode` to the optimizer interface.
- `services/optimizers/cp_sat.py` supports both modes and passes the mode into the scheduler.
- `services/optimizers/heuristic.py` supports Balanced only and rejects Instructor-Focused with a clear error.
- `GET /api/optimizers` now reports `supported_modes` for each optimizer.
- `GET /api/optimization-modes` returns mode id, name, description, default flag, fairness flag, and weights.
- `POST /api/generate` accepts `optimization_mode` (default `balanced`), validates it before database work, rejects unknown modes and unsupported optimizer/mode pairs with HTTP 400, and returns `optimization_mode`, `optimization_mode_name`, and `optimization_mode_description`.
- Locked time slots, locked rooms, Friday eligibility, seconded two-period rules, conflicts, daily rules, and timeout handling are unchanged and shared by both modes.

## 5. Frontend integration

`static/js/generation.js` adds a **Choose Optimization Strategy** section with radio cards for Balanced Optimization and Instructor-Focused Optimization. Each card shows the backend description. If the selected optimizer does not support a mode (the heuristic solver), that mode is disabled and the selection returns to Balanced. The generation request sends `optimization_mode`; the result summary and success message show the mode used, and the dashboard shows the strategy after generation. Unrelated sections are unchanged.

## 6. Measured comparison on the live database

Input data and hard constraints were identical for both generations: 358 sessions, 27 rooms, 42 time slots, 40 cohorts, and one existing locked session. Both runs used CP-SAT with the default solver timeout. Results from `GET /api/schedule` and `POST /api/generate`:

| Check | Balanced | Instructor-Focused |
|---|---|---|
| Scheduled sessions | 358 | 358 |
| Hard-constraint valid | true | true |
| Hard violations | 0 | 0 |
| Locked session `offering 14 / SECTION #6` slot 7, room 1 preserved | yes | yes |
| Overall quality score | 86.2 | 86.4 |
| Student perspective | 77.2 | 77.2 |
| Instructor perspective | 81.0 | 82.1 |
| Room Suitability perspective | 99.7 | 99.4 |
| Instructor compactness metric | 85.1 | 87.5 |
| Instructor daily balance metric | 78.2 | 77.4 |
| Instructor teaching-day metric | 77.1 | 78.0 |
| Student daily balance metric | 83.7 | 82.5 |
| Student daily intensity metric | 78.6 | 80.6 |
| Student campus attendance metric | 66.1 | 65.8 |
| Room type suitability metric | 99.7 | 99.4 |

Instructor metrics computed from the saved sessions of both runs (66 assigned instructors):

| Instructor metric | Balanced | Instructor-Focused | Change |
|---|---:|---:|---:|
| Average active teaching days | 3.29 | 3.20 | -0.09 |
| Average instructor compactness | 85.05 | 87.47 | +2.42 |
| Worst instructor-day compactness | 51.72 | 66.53 | +14.81 |
| Average daily workload balance | 78.17 | 77.40 | -0.77 |
| Worst instructor balance | 58.58 | 56.41 | -2.17 |
| Total instructor idle time | 5520 min | 4800 min | -720 min (-13.0%) |
| Average weekly idle per instructor | 83.6 min | 72.7 min | -10.9 min |
| Longest individual instructor daily span | 700 min | 700 min | 0 |
| Instructors with a daily span > 360 min | 20 | 15 | -5 |
| Instructors with isolated single-session days | 56 | 52 | -4 |
| Isolated single-session instructor-days | 116 | 103 | -13 |
| Instructors with 5 or more teaching days | 15 | 17 | +2 |
| Maximum weekly idle for one instructor | 380 min | 440 min | +60 |

What improved and what did not:

- **Improved:** average compactness, worst-instructor compactness, total and average idle time, teaching days, isolated-day count, instructors with long daily spans, and the student intensity metric.
- **Slightly worse:** instructor daily workload balance and worst-instructor balance. Consolidating and compacting sessions puts more teaching minutes on fewer days, so daily minute distribution is less even even though total idle time falls. The overload guardrail limits very heavy days; the balance metric is reported as a real trade-off, not hidden.
- **Unchanged:** longest daily span (700 minutes). The same instructor has a long span because of shared cohort placements and room/slot availability; the hard limits and shared sessions prevent shortening it in this data. Maximum teaching days (6) is also unchanged because shared cohorts and the 5-day cohort limit force some instructors across 6 days.
- **Student guardrail result:** the student perspective score is unchanged at 77.2. Daily intensity improved by 2.0 points; workload balance and campus attendance dropped slightly by 1.2 and 0.3 points. Hard feasibility stays valid with zero violations.
- **Room Suitability result:** room-type suitability dropped 0.3 points because the new instructor placements slightly reduced preferred section-room matches. Room capacity remains a hard constraint only.

These are measured outputs from the two actual generated timetables. The overall quality score change (86.2 → 86.4) is small because the assessment weights students and university at 35% each and does not change for this feature; the mode difference is in the timetable itself.

## 7. Tests

`test_generation_modes.py` adds tests for:

- both modes and Balanced default;
- instructor objective weighting and unchanged Balanced weights;
- fairness/minimax and extra instructor terms in the profile;
- student and university guardrail weights;
- optimizer supported modes and heuristic rejection;
- API mode listing, request schema default, mode forwarding, unknown mode HTTP 400, unsupported optimizer/mode HTTP 400;
- teaching-day reduction and isolated-day reduction on a constructed trade-off scenario;
- daily workload distribution avoiding an overloaded day;
- contiguous instructor sessions;
- locks, Friday eligibility, seconded two-period behavior, room capacity, timeout, online sessions, and feasibility in Instructor-Focused mode;
- frontend mode selection markup, API fetch, and `optimization_mode` request payload.

Run all checks from the project root:

```bash
.venv/Scripts/python.exe -m unittest test_generation_modes test_quality_diagnostics
TIMETABLE_SOLVER_WORKERS=1 .venv/Scripts/python.exe -m unittest test_timetable_scheduler
```

## 8. Limitations

- Instructor availability in the database is only the `friday_available` flag. Preferred days, travel time, and campus location are not stored and are not invented.
- The solver remains a bounded-time weighted optimizer, not a proof of global optimality. The two modes can trade metrics differently as data changes.
- Room availability calendars are not stored; room choices remain subject to hard fit rules and room-type preference.
- The heuristic optimizer supports only Balanced Optimization because it has no soft objective to tune.
- The saved timetable does not store which mode generated it; the generate response and the current session UI show the mode used. No database schema change was made.
