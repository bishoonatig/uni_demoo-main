import { h, clear } from "./dom.js";
import { state } from "./state.js";
import { api } from "./api.js";
import { toast, emptyState, badge, iconSpan } from "./ui.js";

const CATEGORY_LABELS = {
  students: "Student Experience",
  instructors: "Instructor Experience",
  university: "Room Suitability"
};
const CATEGORY_ORDER = ["students", "instructors", "university"];
const CATEGORY_ICONS = {
  students: "users",
  instructors: "book-open",
  university: "building"
};
const CATEGORY_SUBTITLES = {
  students: "Class load, days on campus, and how evenly classes are spread for each student group.",
  instructors: "Daily teaching load, free gaps, and teaching days for each instructor.",
  university:
    "How well classes are assigned to suitable room types. It does not measure how many rooms are used or how much room time is occupied."
};
const CATEGORY_MEANINGS = {
  university:
    "This score measures whether classes are assigned to suitable room types. It does not measure how frequently rooms are used or how much room time is occupied."
};
const SEVERITY_LABELS = {
  critical: "Critical",
  high: "High",
  medium: "Medium",
  low: "Low",
  info: "Info"
};
const SEVERITY_VARIANTS = {
  critical: "red",
  high: "red",
  medium: "amber",
  low: "blue",
  info: "neutral"
};
const SEVERITY_OPTIONS = [
  ["all", "All"],
  ["critical", "Critical"],
  ["high", "High"],
  ["medium", "Medium"],
  ["low", "Low"]
];
const TYPE_LABELS = {
  incomplete_data: "Data issue",
  measured_weakness: "Quality issue",
  opportunity: "Improvement idea",
  suspected_constraint: "Possible limit"
};
const STATUS_LABELS = {
  complete: "Checked",
  incomplete: "Incomplete",
  infeasible: "Rules broken",
  not_applicable: "Does not apply"
};
const METRIC_KEY_LABELS = {
  course_distribution: "Even Spread of Repeated Classes",
  student_daily_workload_balance: "Student Daily Class Balance",
  student_daily_workload_intensity: "Student Daily Class Load",
  student_attendance_days: "Days on Campus",
  instructor_daily_workload_balance: "Instructor Daily Teaching Balance",
  instructor_schedule_compactness: "Fewer Gaps in Instructor Days",
  instructor_teaching_day_distribution: "Instructor Teaching Days",
  room_type_suitability: "Suitable Room Type"
};
const FIELD_LABELS = {
  instructor: "Instructor",
  group: "Student group",
  groups: "Student groups",
  session: "Class",
  sessions: "Classes",
  room: "Room",
  from_room: "Room now",
  from_room_type: "Current room type",
  to_room: "Suggested room",
  to_room_type: "Suggested room type",
  name: "Name",
  course: "Course",
  activity: "Class type",
  day: "Day",
  days: "Days on campus",
  period: "Period",
  from_day: "From day",
  from_period: "From period",
  to_day: "To day",
  to_period: "To period",
  teaching_minutes: "Teaching hours",
  total_teaching_minutes: "Total teaching hours",
  idle_gap_minutes: "Free time between classes",
  day_span_minutes: "Time from first to last class",
  idle_periods: "Free periods",
  compactness_score: "Schedule gaps score",
  score: "Score",
  day_score: "Day score",
  active_days: "Days with classes",
  campus_days: "Days on campus",
  session_count: "Number of classes",
  physical_sessions: "In-person classes",
  teaching_days: "Teaching days",
  distribution: "Class time by day",
  meetings: "Class times",
  meeting_count: "Classes per week",
  gaps_between_meetings_hours: "Free time between classes (hours)",
  start_gaps_between_meetings_hours: "Time between class starts (hours)",
  ideal_start_gap_hours: "Ideal time between class starts (hours)",
  room_type: "Room type",
  expected_room_type: "Preferred room type",
  overlap: "Overlap",
  missing_periods: "Free periods",
  attendance_days: "Days on campus",
  limit: "Limit",
  course_count: "Different courses that day",
  required_courses: "Courses needed",
  courses: "Courses",
  actual_students: "Students",
  room_capacity: "Room seats",
  allowed_days: "Allowed days",
  alternatives: "Other periods that pass the checks",
  eligible_periods_checked: "Periods checked",
  main_blockers: "Main limits",
  session_number: "Class number",
  movable_sessions: "Classes that can move",
  movable_session_count: "Classes that can move",
  best_idle_minutes_reduced: "Most free time saved",
  idle_minutes_reduced: "Free time saved",
  students_unchanged: "Student timetable stays the same",
  instructors_unchanged: "Instructor timetable stays the same",
  room_type_suitability_effect: "Room Suitability effect",
  hard_constraints_screened: "Checks passed",
  duration_minutes: "Class length",
  target_score_percent: "Target score",
  potential_overall_points: "Possible improvement",
  quality_before: "Before the move",
  quality_after: "After the move",
  quality_changes: "Measured change",
  overall_score_change: "Overall score change",
  student_experience_change: "Student experience change",
  instructor_experience_change: "Instructor experience change",
  best_overall_score_change: "Best overall score change",
  best_instructor_experience_change: "Best instructor experience change"
};
const AFFECTED_PAGE_SIZE = 6;
const PREVIEW_COUNT = 3;

const METHOD_NOTES = [
  "Overall score = 35% Student Experience + 30% Instructor Experience + 35% Room Suitability.",
  "Each quality measure is scored from 0 to 100. The share of each measure inside its area is shown on its card. The shares of the scored measures in each area add up to 100%.",
  "If a measure does not apply, it is skipped and the other measures in its area share its weight by their nominal weights. The shares shown on complete measures are the effective shares used in the score. If any measure cannot be checked because data is missing or not valid, the overall score is not shown.",
  "Room Suitability measures whether classes are assigned to suitable room types. It does not measure how frequently rooms are used or how much room time is occupied.",
  "Rooms Used and Room Usage are descriptive statistics. They do not change the quality score. Unused room time is not automatically a scheduling problem, and using fewer rooms is not automatically better.",
  "Rating bands: Excellent 85 or more, Good 70 or more, Acceptable 55 or more, Poor under 55.",
  "Scheduling rules are checked separately and are never traded for quality points. Confirmed rule violations hide the overall score.",
  "A course that meets once a week is not scored for even spacing. A timetable with only one active day is not scored for balance across days. Neither counts as perfect.",
  "The score describes the saved timetable. It does not prove that no better timetable exists."
];

const ui = {
  qualityRef: null,
  severity: "all",
  category: "all",
  expanded: new Set(),
  search: new Map(),
  page: new Map()
};

function svgEl(tag, attrs = {}) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
  return el;
}

function progressVariant(score) {
  if (score == null) return "";
  const value = Number(score);
  if (value >= 85) return "good";
  if (value >= 70) return "ok";
  if (value >= 55) return "mid";
  return "bad";
}

function progressBar(score) {
  const value = Math.max(0, Math.min(100, Number(score) || 0));
  return h(
    "div",
    { class: "progress-track" },
    h("div", {
      class: `progress-fill ${progressVariant(score)}`.trim(),
      style: { width: `${value}%` }
    })
  );
}

function ratingVariant(rating) {
  if (rating === "Excellent") return "green";
  if (rating === "Good") return "blue";
  if (rating === "Acceptable") return "amber";
  if (rating === "Poor") return "red";
  return "neutral";
}

function statusVariant(status) {
  if (status === "complete") return "green";
  if (status === "incomplete") return "amber";
  if (status === "infeasible") return "red";
  return "neutral";
}

function statusBadge(status) {
  return badge(
    STATUS_LABELS[status] || String(status || "unknown").replaceAll("_", " "),
    statusVariant(status)
  );
}

function formatPercent(value) {
  return value == null ? "—" : `${Number(value).toFixed(1)}%`;
}

function formatNumber(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return String(value);
  return Number.isInteger(num) ? String(num) : String(Math.round(num * 10) / 10);
}

function formatHours(minutes) {
  const num = Number(minutes);
  if (!Number.isFinite(num)) return "—";
  const hours = Math.round((num / 60) * 10) / 10;
  return `${formatNumber(hours)} ${hours === 1 ? "hour" : "hours"}`;
}

function humanKey(key) {
  return String(key)
    .replaceAll("_", " ")
    .trim()
    .replace(/^./, (char) => char.toUpperCase());
}

function polishText(value) {
  if (value == null) return "";
  return String(value)
    .replace(/\bMetrics\b/g, "Quality measures")
    .replace(/\bmetrics\b/g, "quality measures")
    .replace(/\bMetric\b/g, "Quality measure")
    .replace(/\bmetric\b/g, "quality measure")
    .replace(/\b1 class\(es\)/g, "1 class")
    .replace(/(\d[\d,]*) class\(es\)/g, "$1 classes")
    .replace(/\b1 ([A-Za-z][A-Za-z-]*(?: [A-Za-z][A-Za-z-]*){0,3})\(s\)/g, "1 $1")
    .replace(/(\d[\d,]*) ([A-Za-z][A-Za-z-]*(?: [A-Za-z][A-Za-z-]*){0,3})\(s\)/g, "$1 $2s");
}

function labelFor(key) {
  return FIELD_LABELS[key] || humanKey(key);
}

function isEmptyValue(value) {
  if (value == null || value === "") return true;
  if (Array.isArray(value)) return value.length === 0;
  if (typeof value === "object") return Object.keys(value).length === 0;
  return false;
}

function formatScalar(key, value) {
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value !== "number") return polishText(value);
  if (key.endsWith("_change")) {
    return `${value > 0 ? "+" : ""}${formatNumber(value)} points`;
  }
  if (key.includes("percentage_points")) return `${formatNumber(value)} points`;
  if (key.includes("points")) return `${formatNumber(value)} points`;
  if (key === "overall_score" || key.endsWith("_experience")) {
    return `${formatNumber(value)}%`;
  }
  if (key.includes("percent")) return `${formatNumber(value)}%`;
  if (key.endsWith("_minutes") || key === "idle_minutes_reduced" || key === "best_idle_minutes_reduced") {
    return formatHours(value);
  }
  if (key.endsWith("_score") || key === "score") return `${formatNumber(value)} / 100`;
  if (key.endsWith("_hours")) return `${formatNumber(value)} h`;
  return formatNumber(value);
}

function formatInline(key, value) {
  if (value == null) return "—";
  if (Array.isArray(value)) {
    return value
      .map((entry) => (entry && typeof entry === "object" ? labelFor(key) : formatScalar(key, entry)))
      .join(", ");
  }
  if (typeof value === "object") return labelFor(key);
  return formatScalar(key, value);
}

function formatQualitySnapshot(snapshot) {
  if (!snapshot || typeof snapshot !== "object") return null;
  const parts = [];
  if (snapshot.overall_score != null) {
    parts.push(`Overall ${formatNumber(snapshot.overall_score)}%`);
  }
  if (snapshot.student_experience != null) {
    parts.push(`Students ${formatNumber(snapshot.student_experience)}%`);
  }
  if (snapshot.instructor_experience != null) {
    parts.push(`Instructors ${formatNumber(snapshot.instructor_experience)}%`);
  }
  if (snapshot.metrics && typeof snapshot.metrics === "object") {
    const measures = Object.entries(snapshot.metrics)
      .filter(([, value]) => value != null)
      .map(
        ([key, value]) =>
          `${METRIC_KEY_LABELS[key] || humanKey(key)} ${formatNumber(value)}`
      );
    if (measures.length) parts.push(measures.join(", "));
  }
  return parts.length ? parts.join(" · ") : null;
}

function formatQualityChanges(changes) {
  if (!changes || typeof changes !== "object") return null;
  const parts = Object.entries(changes)
    .filter(([, value]) => value != null)
    .map(([key, value]) => {
      const sign = value > 0 ? "+" : "";
      return `${METRIC_KEY_LABELS[key] || humanKey(key)} ${sign}${formatNumber(value)}`;
    });
  return parts.length ? parts.join(", ") : "No measurable change";
}

function formatValue(key, value) {
  if (isEmptyValue(value)) return null;
  if (key === "quality_before" || key === "quality_after") {
    return formatQualitySnapshot(value);
  }
  if (key === "quality_changes") {
    return formatQualityChanges(value);
  }
  if (Array.isArray(value)) {
    if (value.every((entry) => entry == null || typeof entry !== "object")) {
      return value
        .filter((entry) => !isEmptyValue(entry))
        .map((entry) => formatScalar(key, entry))
        .join(", ");
    }
    const list = h("ul", { class: "q-mini-list" });
    value.forEach((entry) => {
      if (entry && typeof entry === "object") {
        const parts = Object.entries(entry)
          .filter(([, item]) => !isEmptyValue(item))
          .map(([itemKey, item]) => `${labelFor(itemKey)}: ${formatInline(itemKey, item)}`);
        if (parts.length) list.appendChild(h("li", { text: parts.join(" · ") }));
      } else if (!isEmptyValue(entry)) {
        list.appendChild(h("li", { text: formatScalar(key, entry) }));
      }
    });
    return list.childElementCount ? list : null;
  }
  if (typeof value === "object") {
    const parts = Object.entries(value)
      .filter(([, item]) => !isEmptyValue(item))
      .map(([itemKey, item]) => `${labelFor(itemKey)}: ${formatInline(itemKey, item)}`);
    return parts.length ? parts.join(" · ") : null;
  }
  return formatScalar(key, value);
}

/* ------------------------------------------------------------------ */
/* Affected people or groups                                           */
/* ------------------------------------------------------------------ */

function affectedGroupLabel(items) {
  const sample = items[0];
  if (sample && typeof sample === "object") {
    if (sample.instructor != null) return "instructors";
    if (sample.group != null) return "student groups";
    if (sample.session != null) return "classes";
    if (sample.room != null) return "rooms";
  }
  return "people or groups";
}

function affectedItemTitle(item) {
  return (
    item.instructor ||
    item.group ||
    item.session ||
    item.room ||
    item.name ||
    item.course ||
    "Item"
  );
}

function affectedItemMeta(item) {
  const parts = [];
  if (item.from_day && item.to_day) parts.push(`${item.from_day} to ${item.to_day}`);
  else if (item.day || item.from_day) parts.push(String(item.day || item.from_day));
  if (item.from_period && item.to_period && item.from_period !== item.to_period) {
    parts.push(`${item.from_period} to ${item.to_period}`);
  } else if (item.period || item.from_period) {
    parts.push(String(item.period || item.from_period));
  }
  if (item.teaching_minutes != null) parts.push(`Teaching: ${formatHours(item.teaching_minutes)}`);
  else if (item.total_teaching_minutes != null) {
    parts.push(`Total teaching: ${formatHours(item.total_teaching_minutes)}`);
  }
  if (item.idle_gap_minutes != null) {
    parts.push(`${formatHours(item.idle_gap_minutes)} free between classes`);
  }
  if (Array.isArray(item.idle_periods) && item.idle_periods.length) {
    parts.push(
      `${item.idle_periods.length} free ${item.idle_periods.length === 1 ? "period" : "periods"}`
    );
  }
  if (item.campus_days != null) parts.push(`${item.campus_days} days on campus`);
  else if (item.attendance_days != null) parts.push(`${item.attendance_days} days on campus`);
  else if (item.active_days != null) parts.push(`${item.active_days} days`);
  if (item.session_count != null) parts.push(`${item.session_count} classes`);
  else if (Array.isArray(item.sessions)) parts.push(`${item.sessions.length} classes`);
  if (item.physical_sessions != null) parts.push(`${item.physical_sessions} in-person`);
  if (item.movable_session_count != null) parts.push(`${item.movable_session_count} possible moves`);
  if (item.alternatives != null) parts.push(`${item.alternatives} other periods pass`);
  if (item.compactness_score != null) {
    parts.push(`Gaps score: ${formatNumber(item.compactness_score)} / 100`);
  } else if (item.day_score != null) {
    parts.push(`Day score: ${formatNumber(item.day_score)} / 100`);
  } else if (item.score != null) {
    parts.push(`Score: ${formatNumber(item.score)} / 100`);
  }
  return parts.slice(0, 5);
}

function affectedMainIssue(item) {
  if (
    item.room_type &&
    item.expected_room_type &&
    String(item.room_type).toLowerCase() !== String(item.expected_room_type).toLowerCase()
  ) {
    return `Uses a ${item.room_type} room instead of ${item.expected_room_type}`;
  }
  if (item.from_room && item.to_room) return `Move to ${item.to_room}`;
  if (Array.isArray(item.main_blockers) && item.main_blockers.length) {
    const first = item.main_blockers[0];
    const label = (first && first.label) || humanKey((first && first.key) || "scheduling rule");
    return `Main limit: ${label}`;
  }
  if (item.idle_gap_minutes != null && Number(item.idle_gap_minutes) > 0) {
    return "Free time between classes";
  }
  if (Array.isArray(item.movable_sessions) && item.movable_sessions.length) {
    return "A class can move into the free time";
  }
  if (item.alternatives != null) {
    return `${item.alternatives} other ${item.alternatives === 1 ? "period passes" : "periods pass"} the checks`;
  }
  if (item.overlap) return "Classes overlap in time";
  if (item.campus_days != null || item.attendance_days != null) return "Too many days on campus";
  if (Array.isArray(item.gaps_between_meetings_hours) && item.gaps_between_meetings_hours.length) {
    return "Classes are not evenly spread";
  }
  if (Array.isArray(item.idle_periods) && item.idle_periods.length) return "Free time between classes";
  return "";
}

function resolveTimetableTarget(items) {
  for (const item of items) {
    if (!item || typeof item !== "object") continue;
    if (item.instructor) {
      const found = (state.data.instructors || []).find(
        (instructor) => instructor.name === item.instructor
      );
      if (found) return { mode: "instructor", target: String(found.id) };
    }
    if (item.group) {
      const match = /^Group\s+(\d+)\s+\(term\s+(.+)\)$/i.exec(String(item.group).trim());
      if (match) {
        const groupNumber = Number(match[1]);
        const termName = match[2].trim();
        const term = (state.data.academic_terms || []).find(
          (entry) => entry.name === termName
        );
        const found = (state.data.student_groups || []).find(
          (group) =>
            Number(group.group_number) === groupNumber &&
            (!term || group.academic_term_id === term.id)
        );
        if (found) {
          return {
            mode: "group",
            target: String(found.group_number),
            termId: term ? term.id : found.academic_term_id
          };
        }
      }
      const termId = state.latestSchedule?.academic_term_id;
      const found = (state.data.student_groups || []).find(
        (group) =>
          group.group_label === item.group &&
          (termId == null || group.academic_term_id === termId)
      );
      if (found) {
        return {
          mode: "group",
          target: String(found.group_number),
          termId: found.academic_term_id
        };
      }
    }
    if (item.room) {
      const found = (state.data.rooms || []).find((room) => room.name === item.room);
      if (found) return { mode: "room", target: String(found.id) };
    }
  }
  return null;
}

function buildTimetableAnchor(items, text = "Open timetable") {
  const target = resolveTimetableTarget(items);
  const link = h(
    "a",
    { class: "btn btn-secondary btn-xs q-row-link", href: "#/timetable" },
    iconSpan("calendar-days", 13),
    h("span", { text })
  );
  link.addEventListener("click", () => {
    const latest = state.latestSchedule;
    if (target) {
      if (target.mode === "group" && target.termId != null) {
        if (latest) latest.academic_term_id = Number(target.termId);
        state.selectedTermId = String(target.termId);
      }
      Object.assign(state.scheduleView, {
        mode: target.mode,
        target: target.target,
        courseId: "",
        departmentId: ""
      });
    } else {
      Object.assign(state.scheduleView, {
        mode: "all_groups",
        target: "all",
        courseId: "",
        departmentId: ""
      });
    }
  });
  return link;
}

function buildAffectedRow(item) {
  if (!item || typeof item !== "object") {
    return h("div", { class: "q-affected-row q-affected-plain", text: String(item) });
  }
  const title = affectedItemTitle(item);
  const meta = affectedItemMeta(item);
  const issue = affectedMainIssue(item);
  const titleKeys = new Set(["instructor", "group", "session", "room", "name"]);
  const fields = [];
  Object.entries(item).forEach(([key, value]) => {
    if (isEmptyValue(value)) return;
    if (titleKeys.has(key) && typeof value !== "object") return;
    const formatted = formatValue(key, value);
    if (formatted == null) return;
    const dd = h("dd");
    if (formatted instanceof Node) dd.appendChild(formatted);
    else dd.textContent = formatted;
    fields.push(
      h("div", { class: "q-affected-field" },
        h("dt", { text: labelFor(key) }),
        dd
      )
    );
  });
  const link = buildTimetableAnchor([item], "Show in timetable");
  return h(
    "details",
    { class: "q-affected-row" },
    h(
      "summary",
      { class: "q-affected-summary" },
      h("span", { class: "q-affected-title", text: title }),
      meta.length ? h("span", { class: "q-affected-meta", text: meta.join(" · ") }) : null,
      issue ? h("span", { class: "q-affected-issue", text: issue }) : null
    ),
    h(
      "div",
      { class: "q-affected-body" },
      fields.length
        ? h("dl", { class: "q-affected-fields" }, fields)
        : h("p", { class: "q-muted", text: "No other details for this item." }),
      h("div", { class: "q-affected-actions" }, link)
    )
  );
}

function itemSearchText(item) {
  const parts = [];
  const walk = (value) => {
    if (value == null) return;
    if (Array.isArray(value)) {
      value.forEach(walk);
      return;
    }
    if (typeof value === "object") {
      Object.values(value).forEach(walk);
      return;
    }
    parts.push(String(value));
  };
  walk(item);
  return parts.join(" ").toLowerCase();
}

function buildAffectedSection(finding, fid) {
  const items = Array.isArray(finding.affected) ? finding.affected : [];
  if (!items.length) return null;
  const label = affectedGroupLabel(items);
  const expanded = ui.expanded.has(fid);
  const section = h("div", { class: "q-affected" });
  const toggle =
    items.length > PREVIEW_COUNT
      ? h("button", {
          type: "button",
          class: "btn btn-ghost btn-xs q-toggle-affected",
          "aria-expanded": expanded ? "true" : "false",
          text: expanded
            ? `Show first ${PREVIEW_COUNT} ${label}`
            : `View all affected ${label} (${items.length})`
        })
      : null;
  if (toggle) {
    toggle.addEventListener("click", () => {
      if (expanded) {
        ui.expanded.delete(fid);
      } else {
        ui.expanded.add(fid);
        if (!ui.page.has(fid)) ui.page.set(fid, 0);
      }
      renderQualityPage();
    });
  }
  section.appendChild(
    h(
      "div",
      { class: "q-affected-head" },
      h("span", { class: "q-affected-heading", text: `Affected ${label} (${items.length})` }),
      toggle
    )
  );
  if (!expanded) {
    section.appendChild(
      h(
        "div",
        { class: "q-affected-list" },
        items.slice(0, PREVIEW_COUNT).map(buildAffectedRow)
      )
    );
    return section;
  }

  const searchInput = h("input", {
    type: "search",
    class: "q-search-input",
    placeholder: `Search ${label}`,
    "aria-label": `Search affected ${label}`,
    value: ui.search.get(fid) || ""
  });
  const listHost = h("div", { class: "q-affected-list" });
  const pagerHost = h("div", { class: "q-pager" });

  const update = () => {
    const raw = searchInput.value.trim();
    ui.search.set(fid, raw);
    const query = raw.toLowerCase();
    const filtered = query
      ? items.filter((item) => itemSearchText(item).includes(query))
      : items;
    let page = ui.page.get(fid) || 0;
    const pageCount = Math.max(1, Math.ceil(filtered.length / AFFECTED_PAGE_SIZE));
    if (page >= pageCount) page = pageCount - 1;
    if (page < 0) page = 0;
    ui.page.set(fid, page);
    clear(listHost);
    clear(pagerHost);
    if (!filtered.length) {
      listHost.appendChild(
        h("p", {
          class: "q-muted q-empty-inline",
          text: `No ${label} match "${raw}".`
        })
      );
      return;
    }
    const start = page * AFFECTED_PAGE_SIZE;
    const end = Math.min(filtered.length, start + AFFECTED_PAGE_SIZE);
    filtered.slice(start, end).forEach((item) => listHost.appendChild(buildAffectedRow(item)));
    const prev = h("button", {
      type: "button",
      class: "btn btn-secondary btn-xs",
      text: "Previous",
      disabled: page === 0
    });
    const next = h("button", {
      type: "button",
      class: "btn btn-secondary btn-xs",
      text: "Next",
      disabled: end >= filtered.length
    });
    prev.addEventListener("click", () => {
      ui.page.set(fid, page - 1);
      update();
    });
    next.addEventListener("click", () => {
      ui.page.set(fid, page + 1);
      update();
    });
    pagerHost.append(
      h("span", { class: "q-pager-text", text: `Showing ${start + 1}–${end} of ${filtered.length}` }),
      h("div", { class: "q-pager-buttons" }, prev, next)
    );
  };
  searchInput.addEventListener("input", () => {
    ui.page.set(fid, 0);
    update();
  });
  section.append(
    h("div", { class: "q-affected-tools" }, iconSpan("search", 14), searchInput),
    listHost,
    pagerHost
  );
  update();
  return section;
}

/* ------------------------------------------------------------------ */
/* Recommendation cards                                                */
/* ------------------------------------------------------------------ */

function detailField(label, value) {
  if (isEmptyValue(value)) return null;
  return h(
    "div",
    { class: "q-detail-field" },
    h("strong", { text: label }),
    h("span", { text: polishText(value) })
  );
}

function buildFindingCard(finding, fid) {
  const severity = String(finding.severity || "info").toLowerCase();
  const items = Array.isArray(finding.affected) ? finding.affected : [];
  const label = items.length ? affectedGroupLabel(items) : "";
  const potential = finding.potential_overall_points;
  const score = finding.score;
  const categoryLabel = CATEGORY_LABELS[finding.category] || "";

  const card = h("article", { class: `q-rec-card sev-${severity}` });

  const titleRow = h(
    "div",
    { class: "q-rec-head" },
    h(
      "div",
      { class: "q-rec-title-wrap" },
      badge(SEVERITY_LABELS[severity] || severity, SEVERITY_VARIANTS[severity] || "blue"),
      h("span", { class: "q-chip q-chip-type", text: TYPE_LABELS[finding.type] || "Finding" }),
      h("h3", { class: "q-rec-title", text: polishText(finding.title || "Quality issue") })
    ),
    h("div", { class: "q-rec-actions" }, buildTimetableAnchor(items, "Open timetable"))
  );
  card.appendChild(titleRow);

  if (finding.what_is_wrong) {
    card.appendChild(h("p", { class: "q-rec-problem", text: polishText(finding.what_is_wrong) }));
  }
  const why = finding.who_affected || finding.why_it_happens;
  if (why) {
    card.appendChild(
      h(
        "p",
        { class: "q-rec-why" },
        h("strong", { text: "Why it matters: " }),
        h("span", { text: polishText(why) })
      )
    );
  }
  if (finding.recommendation) {
    card.appendChild(
      h(
        "div",
        { class: "q-rec-action" },
        h("span", { class: "q-rec-action-label", text: "Recommended action" }),
        h("p", { text: polishText(finding.recommendation) })
      )
    );
  }

  const chips = [];
  if (items.length) {
    chips.push(h("span", { class: "q-chip", text: `Affected: ${items.length} ${label}` }));
  }
  if (potential != null) {
    chips.push(
      h("span", {
        class: "q-chip q-chip-gain",
        text: `Possible improvement: up to ${Number(potential).toFixed(1)} points`
      })
    );
  }
  if (score != null) {
    chips.push(
      h("span", { class: "q-chip", text: `Score: ${Number(score).toFixed(1)} / 100` })
    );
  }
  if (categoryLabel) chips.push(h("span", { class: "q-chip", text: categoryLabel }));
  if (chips.length) card.appendChild(h("div", { class: "q-rec-chips" }, chips));

  const affected = buildAffectedSection(finding, fid);
  if (affected) card.appendChild(affected);

  const detailsFields = [];
  const metricKey = finding.related_metric || (finding.key && METRIC_KEY_LABELS[finding.key] ? finding.key : "");
  if (metricKey) {
    detailsFields.push(
      detailField("Quality measure", METRIC_KEY_LABELS[metricKey] || humanKey(metricKey))
    );
  }
  if (finding.type) detailsFields.push(detailField("Type", TYPE_LABELS[finding.type] || finding.type));
  detailsFields.push(detailField("Why it matters", finding.who_affected));
  detailsFields.push(detailField("Why it happens", finding.why_it_happens));
  detailsFields.push(detailField("Where to look", finding.where));
  detailsFields.push(detailField("Details", finding.evidence));
  detailsFields.push(detailField("Possible improvement", finding.expected_benefit));
  if (score != null) {
    detailsFields.push(detailField("Measure score", `${Number(score).toFixed(1)} / 100`));
  }
  const detailsBody = detailsFields.filter(Boolean);
  if (detailsBody.length) {
    card.appendChild(
      h(
        "details",
        { class: "q-details q-rec-details" },
        h("summary", { text: "More details" }),
        h("div", { class: "q-detail-fields" }, detailsBody)
      )
    );
  }
  return card;
}

function buildViolationCard(violation, index) {
  const items = Array.isArray(violation.affected) ? violation.affected : [];
  const label = items.length ? affectedGroupLabel(items) : "";
  const fid = `v-${index}`;
  const card = h("article", { class: "q-rec-card sev-critical" });
  card.appendChild(
    h(
      "div",
      { class: "q-rec-head" },
      h(
        "div",
        { class: "q-rec-title-wrap" },
        badge(SEVERITY_LABELS.critical, SEVERITY_VARIANTS.critical),
        h("span", { class: "q-chip q-chip-type", text: "Required rule" }),
        h("h3", { class: "q-rec-title", text: polishText(violation.title || "Scheduling rule violation") })
      ),
      h("div", { class: "q-rec-actions" }, buildTimetableAnchor(items, "Open timetable"))
    )
  );
  if (violation.description) {
    card.appendChild(h("p", { class: "q-rec-problem", text: polishText(violation.description) }));
  }
  card.appendChild(
    h(
      "p",
      { class: "q-rec-why" },
      h("strong", { text: "Why it matters: " }),
      h("span", { text: "This breaks a required scheduling rule. The quality score stays hidden until it is fixed." })
    )
  );
  if (violation.recommendation) {
    card.appendChild(
      h(
        "div",
        { class: "q-rec-action" },
        h("span", { class: "q-rec-action-label", text: "Recommended action" }),
        h("p", { text: polishText(violation.recommendation) })
      )
    );
  }
  if (items.length) {
    card.appendChild(
      h(
        "div",
        { class: "q-rec-chips" },
        h("span", { class: "q-chip", text: `Affected: ${items.length} ${label}` })
      )
    );
  }
  const affected = buildAffectedSection(violation, fid);
  if (affected) card.appendChild(affected);
  card.appendChild(
    h(
      "details",
      { class: "q-details q-rec-details" },
      h("summary", { text: "More details" }),
      h(
        "div",
        { class: "q-detail-fields" },
        detailField("Rule type", humanKey(violation.code || "scheduling rule")),
        detailField("Number of breaks", violation.affected_count ?? items.length)
      )
    )
  );
  return card;
}

/* ------------------------------------------------------------------ */
/* Summary                                                             */
/* ------------------------------------------------------------------ */

function buildScoreRing(quality) {
  const score = quality.score_percent;
  const wrap = h("div", { class: "score-ring-wrap" });
  const svg = svgEl("svg", {
    class: "score-ring",
    viewBox: "0 0 132 132",
    width: "132",
    height: "132",
    "aria-hidden": "true"
  });
  svg.appendChild(svgEl("circle", { class: "score-ring-track", cx: "66", cy: "66", r: "52" }));
  if (score != null) {
    const radius = 52;
    const circumference = 2 * Math.PI * radius;
    const clamped = Math.max(0, Math.min(100, Number(score)));
    svg.appendChild(
      svgEl("circle", {
        class: `score-ring-value ${progressVariant(score)}`.trim(),
        cx: "66",
        cy: "66",
        r: String(radius),
        "stroke-dasharray": `${(circumference * clamped) / 100} ${circumference}`
      })
    );
  }
  wrap.appendChild(svg);
  let caption = "Overall score";
  if (quality.status === "infeasible") caption = "Hidden";
  else if (quality.status === "incomplete") caption = "Not available";
  wrap.appendChild(
    h(
      "div",
      { class: "score-ring-center" },
      h("span", {
        class: "score-ring-number",
        text: score == null ? "—" : `${Number(score).toFixed(1)}%`
      }),
      h("span", { class: "score-ring-caption", text: caption })
    )
  );
  return wrap;
}

function rulesBadge(feasibility) {
  if (feasibility.valid === true) {
    return badge("All scheduling rules passed", "green", "shield-check");
  }
  if (feasibility.valid === false) {
    const count = Number(feasibility.violation_count || 0);
    return badge(
      `${count} scheduling rule ${count === 1 ? "violation" : "violations"}`,
      "red",
      "alert-triangle"
    );
  }
  return badge("Scheduling rules not checked", "neutral");
}

function categoryMeaning(key, category) {
  if (CATEGORY_MEANINGS[key]) return CATEGORY_MEANINGS[key];
  if (!category || category.status === "not_applicable") {
    return "This area does not apply to the current timetable.";
  }
  if (category.status === "incomplete") {
    return "Some data is missing, so this area cannot be scored yet.";
  }
  if (category.status !== "complete" || category.score == null) {
    return "This area has no score yet.";
  }
  const score = Number(category.score);
  if (score >= 85) return "This area works well. Little change is needed.";
  if (score >= 70) return "This area is in good shape, with some room to improve.";
  if (score >= 55) return "This area needs attention. See the recommendations below.";
  return "This area needs a lot of improvement. See the recommendations below.";
}

function categoryNote(key, category, metricCount) {
  if (category.status === "not_applicable") {
    return "No quality measure applies to this area for the current timetable.";
  }
  if (category.status === "incomplete") {
    return "Required data is missing or not valid, so this area cannot be scored.";
  }
  if (category.reweighted) {
    const skipped = (category.not_applicable_metrics || []).length;
    return `${skipped} quality ${skipped === 1 ? "measure was" : "measures were"} skipped, and the other measures in this area share the weight.`;
  }
  return `${metricCount} quality ${metricCount === 1 ? "measure" : "measures"} scored.`;
}

function buildCoverageNote(quality) {
  const coverage = quality.methodology?.coverage;
  if (!coverage || quality.status !== "complete") return null;
  const unmeasured = Number(coverage.unmeasured_weight_percent || 0);
  if (!Number.isFinite(unmeasured) || unmeasured <= 0) return null;
  return h(
    "div",
    { class: "quality-callout" },
    h("strong", { text: "Some quality measures do not apply" }),
    h("p", {
      text:
        `${unmeasured.toFixed(1)}% of the overall weight is not scored because a measure does not apply to this timetable. ` +
        "The other measures in that area share its weight, and this does not lower the score."
    })
  );
}

function buildMissingScoreCallout(quality) {
  if (quality.score_percent != null) return null;
  const categories = quality.stakeholder_categories || {};
  const unavailable = CATEGORY_ORDER.filter(
    (key) => categories[key]?.status !== "complete"
  ).map(
    (key) =>
      `${CATEGORY_LABELS[key]} (${STATUS_LABELS[categories[key]?.status] || "unknown"})`
  );
  let text;
  if (quality.status === "infeasible") {
    text =
      "The score is hidden because the timetable breaks required scheduling rules. The measure scores are shown only to help you find the problem.";
  } else if (quality.status === "incomplete") {
    text = `Every area needs valid scores. Not available: ${unavailable.join(", ") || "required data"}.`;
  } else {
    text = "The overall score could not be calculated.";
  }
  return h(
    "div",
    { class: "quality-callout quality-callout-warning" },
    h("strong", { text: "Why is there no overall score?" }),
    h("p", { text })
  );
}

function buildDataIssuesCallout(quality) {
  const dataIssues = quality.data_issues || [];
  if (!dataIssues.length) return null;
  return h(
    "div",
    { class: "quality-callout quality-callout-warning" },
    h("strong", { text: "Timetable data issues" }),
    h("ul", { class: "method-list" }, dataIssues.map((issue) => h("li", { text: polishText(issue) }))),
    h("p", {
      text:
        "The quality score needs valid class, student group, room, and time-slot data. Fix these items, then check again."
    })
  );
}

function buildSummarySection(quality) {
  const categories = quality.stakeholder_categories || {};
  const weights = quality.stakeholder_weights || {};
  const feasibility = quality.feasibility || {};
  const findings = quality.diagnostics?.findings || [];
  const findingCount = findings.length;
  const violationCount = Number(feasibility.violation_count || 0);
  const components = Array.isArray(quality.components) ? quality.components : [];
  const status = quality.status;

  const section = h("section", { class: "q-summary" });

  let titleText;
  let noteText;
  if (status === "infeasible") {
    titleText = "Scheduling rules need attention";
    noteText =
      `The timetable breaks ${violationCount} required scheduling ${violationCount === 1 ? "rule" : "rules"}. ` +
      "The overall score is hidden until these are fixed.";
  } else if (status === "incomplete" || quality.score_percent == null) {
    titleText = "Quality score not available";
    noteText =
      "Some data is missing or not valid, so the overall score cannot be calculated yet.";
  } else {
    titleText = `${quality.rating || "Rated"} timetable quality`;
    noteText =
      `The overall score combines Student Experience (${weights.students ?? 35}%), ` +
      `Instructor Experience (${weights.instructors ?? 30}%), and ` +
      `Room Suitability (${weights.university ?? 35}%).`;
  }

  const facts = h(
    "div",
    { class: "q-fact-row" },
    h(
      "div",
      { class: "q-fact" },
      h("span", { class: "q-fact-label", text: "Issues found" }),
      h("strong", { class: "q-fact-value", text: String(findingCount) }),
      h("span", {
        class: "q-fact-note",
        text: findingCount === 1 ? "Quality issue needs review." : "Quality issues need review."
      })
    ),
    h(
      "div",
      { class: "q-fact" },
      h("span", { class: "q-fact-label", text: "Scheduling rule violations" }),
      h("strong", {
        class: `q-fact-value ${feasibility.valid === true ? "good" : violationCount ? "danger" : ""}`.trim(),
        text: feasibility.valid == null ? "—" : String(violationCount)
      }),
      h("span", {
        class: "q-fact-note",
        text:
          feasibility.valid === true
            ? "All required rules pass."
            : feasibility.valid === false
              ? "Required rules must be fixed first."
              : "Rule check needs complete data."
      })
    )
  );

  const actions = h("div", { class: "q-hero-actions" });
  if (findingCount > 0 || violationCount > 0) {
    const viewButton = h("button", {
      type: "button",
      class: "btn btn-primary btn-sm",
      text: findingCount > 0 ? "View recommendations" : "View rule violations"
    });
    viewButton.addEventListener("click", () => {
      const target = document.getElementById(findingCount > 0 ? "recommendations" : "ruleViolations");
      if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
    });
    actions.appendChild(viewButton);
  }
  actions.appendChild(buildTimetableAnchor([], "Open timetable"));

  const hero = h(
    "div",
    { class: "card q-hero" },
    h(
      "div",
      { class: "q-hero-score" },
      h("span", { class: "eyebrow", text: "Overall quality score" }),
      buildScoreRing(quality),
      h(
        "div",
        { class: "q-hero-badges" },
        quality.score_percent != null
          ? badge(quality.rating || "Not rated", ratingVariant(quality.rating))
          : statusBadge(quality.status),
        rulesBadge(feasibility)
      )
    ),
    h(
      "div",
      { class: "q-hero-info" },
      h("h2", { class: "q-hero-title", text: titleText }),
      h("p", { class: "q-hero-note", text: noteText }),
      facts,
      actions
    )
  );
  section.appendChild(hero);

  const perspectiveGrid = h("div", { class: "q-perspective-grid" });
  CATEGORY_ORDER.forEach((key) => {
    const category = categories[key] || {};
    perspectiveGrid.appendChild(
      h(
        "article",
        { class: "card q-perspective-card" },
        h(
          "div",
          { class: "q-perspective-top" },
          h("span", { class: "q-perspective-icon", html: iconSpan(CATEGORY_ICONS[key], 18).innerHTML }),
          h(
            "div",
            { class: "q-perspective-name-wrap" },
            h("span", { class: "q-perspective-name", text: CATEGORY_LABELS[key] }),
            h("span", {
              class: "q-perspective-weight",
              text: `${weights[key] ?? "—"}% of overall score`
            })
          )
        ),
        h(
          "div",
          { class: "q-perspective-score-row" },
          h("strong", { class: "q-perspective-score", text: formatPercent(category.score) }),
          statusBadge(category.status)
        ),
        category.score != null ? progressBar(category.score) : null,
        h("p", { class: "q-perspective-meaning", text: categoryMeaning(key, category) })
      )
    );
  });
  section.appendChild(perspectiveGrid);

  const missing = buildMissingScoreCallout(quality);
  if (missing) section.appendChild(missing);
  const coverage = buildCoverageNote(quality);
  if (coverage) section.appendChild(coverage);
  const issues = buildDataIssuesCallout(quality);
  if (issues) section.appendChild(issues);
  return section;
}

/* ------------------------------------------------------------------ */
/* Quality breakdown                                                   */
/* ------------------------------------------------------------------ */

function buildBreakdownSection(quality) {
  const components = Array.isArray(quality.components) ? quality.components : [];
  if (!components.length) return null;
  const categories = quality.stakeholder_categories || {};
  const weights = quality.stakeholder_weights || {};
  const section = h(
    "section",
    { class: "q-section" },
    h(
      "div",
      { class: "q-section-head" },
      h("h2", { class: "q-section-title", text: "Quality Breakdown" }),
      h("p", {
        class: "q-section-sub",
        text: "Three views of the timetable. Each card shows what the area covers and which quality measures need attention."
      })
    )
  );
  const list = h("div", { class: "q-breakdown" });
  CATEGORY_ORDER.forEach((key) => {
    const items = components.filter((item) => item.category === key);
    if (!items.length) return;
    const category = categories[key] || {};
    const card = h("article", { class: "card q-area-card" });
    card.appendChild(
      h(
        "div",
        { class: "q-area-head" },
        h(
          "div",
          { class: "q-area-title-wrap" },
          h("span", { class: "q-perspective-icon", html: iconSpan(CATEGORY_ICONS[key], 18).innerHTML }),
          h(
            "div",
            null,
            h("h3", { class: "q-area-title", text: CATEGORY_LABELS[key] }),
            h("p", { class: "q-area-sub", text: CATEGORY_SUBTITLES[key] }),
            h("p", {
              class: "q-area-sub",
              text: categoryNote(key, category, items.length)
            })
          )
        ),
        h(
          "div",
          { class: "q-area-score-wrap" },
          h(
            "div",
            { class: "q-area-score-line" },
            h("strong", { class: "q-area-score", text: formatPercent(category.score) }),
            statusBadge(category.status)
          ),
          category.score != null ? progressBar(category.score) : null,
          h("span", {
            class: "q-area-weight",
            text: `${weights[key] ?? "—"}% of overall score`
          })
        )
      )
    );
    card.appendChild(
      h("p", { class: "q-area-meaning", text: categoryMeaning(key, category) })
    );
    const grid = h("div", { class: "q-measure-grid" });
    items.forEach((component) => {
      const effective = Number(component.effective_weight);
      const share =
        component.status === "complete" && Number.isFinite(effective) && effective > 0
          ? effective
          : Number(component.weight);
      const weightText =
        component.status === "complete"
          ? `${formatNumber(share)}% of this area`
          : component.weight != null
            ? `${component.weight}% weight, not scored`
            : "";
      const tile = h("article", { class: "q-measure-card" });
      tile.appendChild(
        h(
          "div",
          { class: "q-measure-top" },
          h("span", {
            class: "q-measure-name",
            text: component.label || METRIC_KEY_LABELS[component.key] || humanKey(component.key)
          }),
          statusBadge(component.status)
        )
      );
      tile.appendChild(
        h(
          "div",
          { class: "q-measure-value-row" },
          h("strong", { class: "q-measure-value", text: formatPercent(component.score) }),
          h("span", {
            class: "q-measure-weight",
            text: weightText
          })
        )
      );
      if (component.score != null) tile.appendChild(progressBar(component.score));
      if (component.affected_count) {
        tile.appendChild(
          h("span", {
            class: "q-measure-affected",
            text: `${component.affected_count} ${component.affected_count === 1 ? "item" : "items"} scored below the top result`
          })
        );
      }
      tile.appendChild(
        h(
          "details",
          { class: "q-details" },
          h("summary", { text: "How this measure is calculated" }),
          h("p", { text: polishText(component.explanation) || "No explanation was provided for this measure." })
        )
      );
      grid.appendChild(tile);
    });
    card.appendChild(grid);
    list.appendChild(card);
  });
  section.appendChild(list);
  return section;
}

/* ------------------------------------------------------------------ */
/* Rule violations                                                     */
/* ------------------------------------------------------------------ */

function buildRulesSection(quality) {
  const feasibility = quality.feasibility || {};
  const violations = feasibility.violations || [];
  if (feasibility.valid !== false || !violations.length) return null;
  return h(
    "section",
    { class: "q-section", id: "ruleViolations" },
    h(
      "div",
      { class: "q-section-head" },
      h("h2", { class: "q-section-title", text: "Scheduling Rule Violations" }),
      h("p", {
        class: "q-section-sub",
        text: "These classes break required scheduling rules. Fix them first. Each card shows what is wrong and what to do."
      })
    ),
    h(
      "div",
      { class: "card q-rec-section" },
      h(
        "div",
        { class: "card-body q-rec-body" },
        h(
          "div",
          { class: "q-rec-list" },
          violations.map((violation, index) => buildViolationCard(violation, index))
        )
      )
    )
  );
}

/* ------------------------------------------------------------------ */
/* Improvement recommendations                                         */
/* ------------------------------------------------------------------ */

function categoryKeyFor(finding) {
  if (CATEGORY_ORDER.includes(finding.category)) return finding.category;
  if (CATEGORY_ORDER.includes(finding.perspective)) return finding.perspective;
  return "other";
}

function matchesFilters(finding) {
  const severity = String(finding.severity || "info").toLowerCase();
  if (ui.severity !== "all" && severity !== ui.severity) return false;
  if (ui.category !== "all" && categoryKeyFor(finding) !== ui.category) return false;
  return true;
}

function allFindingEntries(quality) {
  const entries = [];
  (quality.diagnostics?.findings || []).forEach((finding, index) => {
    entries.push({ finding, fid: `q-${index}` });
  });
  const bottlenecks = quality.diagnostics?.bottlenecks;
  if (bottlenecks) {
    (bottlenecks.findings || []).forEach((finding, index) => {
      entries.push({ finding, fid: `b-${index}` });
    });
  }
  return entries;
}

function buildFilterButton(label, active, onClick) {
  return h("button", {
    type: "button",
    class: `q-filter-btn${active ? " active" : ""}`,
    "aria-pressed": active ? "true" : "false",
    text: label,
    on: { click: onClick }
  });
}

function buildFilterBar(entries, filtered) {
  const bar = h("div", { class: "q-filter-bar" });
  const groups = h("div", { class: "q-filter-groups" });

  const severityGroup = h(
    "div",
    { class: "q-filter-group", role: "group", "aria-label": "Filter recommendations by severity" },
    h("span", { class: "q-filter-label", text: "Severity" })
  );
  SEVERITY_OPTIONS.forEach(([value, label]) => {
    severityGroup.appendChild(
      buildFilterButton(label, ui.severity === value, () => {
        ui.severity = value;
        renderQualityPage();
      })
    );
  });
  groups.appendChild(severityGroup);

  const categoryGroup = h(
    "div",
    { class: "q-filter-group", role: "group", "aria-label": "Filter recommendations by area" },
    h("span", { class: "q-filter-label", text: "Area" })
  );
  const categoryOptions = [["all", "All"], ...CATEGORY_ORDER.map((key) => [key, CATEGORY_LABELS[key]])];
  if (entries.some(({ finding }) => categoryKeyFor(finding) === "other")) {
    categoryOptions.push(["other", "Other"]);
  }
  categoryOptions.forEach(([value, label]) => {
    categoryGroup.appendChild(
      buildFilterButton(label, ui.category === value, () => {
        ui.category = value;
        renderQualityPage();
      })
    );
  });
  groups.appendChild(categoryGroup);
  bar.appendChild(groups);
  bar.appendChild(
    h("span", {
      class: "q-filter-summary",
      text: `Showing ${filtered.length} of ${entries.length} recommendation${entries.length === 1 ? "" : "s"}`
    })
  );
  return bar;
}

function buildRecommendationsSection(quality) {
  const entries = allFindingEntries(quality);
  const filtered = entries.filter(({ finding }) => matchesFilters(finding));
  const status = quality._bottleneckStatus || "idle";
  const section = h(
    "section",
    { class: "q-section", id: "recommendations" },
    h(
      "div",
      { class: "q-section-head" },
      h("h2", { class: "q-section-title", text: "Improvement Recommendations" }),
      h("p", {
        class: "q-section-sub",
        text: "Each card shows one issue, what to do, and who is affected. Start with the high priority cards."
      })
    )
  );
  const body = h("div", { class: "card-body q-rec-body" });

  if (entries.length) {
    body.appendChild(buildFilterBar(entries, filtered));
    const list = h("div", { class: "q-rec-list" });
    if (filtered.length) {
      filtered.forEach(({ finding, fid }) => list.appendChild(buildFindingCard(finding, fid)));
    } else {
      const clearButton = h("button", {
        type: "button",
        class: "btn btn-secondary btn-sm",
        text: "Clear filters"
      });
      clearButton.addEventListener("click", () => {
        ui.severity = "all";
        ui.category = "all";
        renderQualityPage();
      });
      list.appendChild(
        h(
          "div",
          { class: "quality-callout" },
          h("strong", { text: "No recommendations match these filters" }),
          h("p", { text: "Choose another severity or area, or clear the filters to see all recommendations." }),
          h("div", { class: "current-tt-actions" }, clearButton)
        )
      );
    }
    body.appendChild(list);
  }

  const loading = status === "loading" || status === "idle";
  if (loading) {
    body.appendChild(
      h(
        "div",
        { class: "q-note" },
        iconSpan("loader", 15),
        h("span", { text: "Checking other periods and room moves for more improvement ideas…" })
      )
    );
  } else if (status === "error") {
    const retry = h("button", {
      type: "button",
      class: "btn btn-secondary btn-sm",
      text: "Try again"
    });
    retry.addEventListener("click", () => {
      delete quality._bottleneckStatus;
      if (state.currentPage === "diagnostics") renderQualityPage();
    });
    body.appendChild(
      h(
        "div",
        { class: "quality-callout quality-callout-warning" },
        h("strong", { text: "The extra improvement check could not be loaded" }),
        h("p", { text: quality._bottleneckError || "Try again in a moment." }),
        h("div", { class: "current-tt-actions" }, retry)
      )
    );
  } else if (!entries.length) {
    body.appendChild(
      h(
        "div",
        { class: "quality-callout" },
        h("strong", { text: "No improvement recommendations" }),
        h("p", {
          text:
            "All scored quality measures are at 95 or above. The check for other periods found no improvement idea or scheduling limit."
        })
      )
    );
  }

  const bottlenecks = quality.diagnostics?.bottlenecks;
  if (bottlenecks) {
    const extra = h("details", { class: "q-details q-flex-details" });
    extra.appendChild(h("summary", { text: "Freedom to move classes" }));
    const flexibility = bottlenecks.flexibility;
    if (flexibility) {
      const blockers = bottlenecks.flexibility.blocker_counts || [];
      extra.appendChild(
        h("p", {
          class: "q-details-text",
          text:
            `${Number(flexibility.constrained_sessions || 0)} of ${Number(flexibility.total_sessions || 0)} classes ` +
            `have at most one other period that passes the checks. ` +
            `Average other periods per class: ${flexibility.average_direct_alternatives ?? 0}.`
        })
      );
      if (blockers.length) {
        extra.appendChild(
          h(
            "ul",
            { class: "method-list" },
            blockers.map((item) =>
              h("li", { text: polishText(`${item.label || humanKey(item.key)}: ${item.count} class(es)`) })
            )
          )
        );
      }
    }
    if (extra.querySelector("li, p")) body.appendChild(extra);
  }

  section.appendChild(h("div", { class: "card q-rec-section" }, body));
  return section;
}

/* ------------------------------------------------------------------ */
/* Room measurements                                                   */
/* ------------------------------------------------------------------ */

function buildRoomMeasurementsSection(quality) {
  const indicators = quality.resource_indicators || {};
  const categories = quality.stakeholder_categories || {};
  const weights = quality.stakeholder_weights || {};
  const roomCategory = categories.university || {};
  const roomComponent = (quality.components || []).find(
    (item) => item.key === "room_type_suitability"
  );
  const coverage = indicators.room_coverage || {};
  const utilization = indicators.room_time_utilization || {};
  const coverageText =
    coverage.available && coverage.total_rooms
      ? `${coverage.rooms_used} of ${coverage.total_rooms} rooms (${Number(coverage.coverage_percent).toFixed(1)}%)`
      : "Not available";
  const utilizationText =
    utilization.available && utilization.utilization_percent != null
      ? `${Number(utilization.utilization_percent).toFixed(1)}%`
      : "Not available";
  const suitabilityScore =
    roomCategory.score != null ? roomCategory.score : roomComponent?.score;
  const suitabilityText =
    suitabilityScore != null ? `${Number(suitabilityScore).toFixed(1)}%` : "Not available";
  const timeNote = utilization.available
    ? `${formatHours(utilization.occupied_room_minutes)} used out of ` +
      `${formatHours(utilization.measured_room_minutes)} available room time ` +
      `across ${utilization.rooms_available ?? coverage.total_rooms ?? "all"} rooms and all defined weekly periods.`
    : "";
  const stats = h(
    "div",
    { class: "resource-grid room-measure-grid" },
    h(
      "article",
      { class: "resource-stat" },
      h(
        "div",
        { class: "resource-stat-head" },
        h("span", { class: "resource-label", text: "Rooms Used" }),
        badge("Information only", "neutral")
      ),
      h("strong", { class: "resource-value", text: coverageText }),
      h("span", {
        class: "resource-note",
        text: "Shows how many available rooms have at least one scheduled class."
      }),
      h("span", { class: "resource-note", text: "This is not part of the quality score." })
    ),
    h(
      "article",
      { class: "resource-stat" },
      h(
        "div",
        { class: "resource-stat-head" },
        h("span", { class: "resource-label", text: "Room Usage" }),
        badge("Information only", "neutral")
      ),
      h("strong", { class: "resource-value", text: utilizationText }),
      h("span", {
        class: "resource-note",
        text: "Shows the percentage of available room time occupied by scheduled in-person classes."
      }),
      timeNote ? h("span", { class: "resource-note", text: timeNote }) : null,
      h("span", { class: "resource-note", text: "This is not part of the quality score." })
    ),
    h(
      "article",
      { class: "resource-stat resource-stat-scored" },
      h(
        "div",
        { class: "resource-stat-head" },
        h("span", { class: "resource-label", text: "Room Suitability" }),
        badge(`Scored · ${weights.university ?? 35}% of overall score`, "green")
      ),
      h("strong", { class: "resource-value", text: suitabilityText }),
      h("span", {
        class: "resource-note",
        text: "Shows whether classes are assigned to the correct room types."
      }),
      h("span", {
        class: "resource-note",
        text: "Counts the share of in-person class minutes in the preferred room type: SECTION for sections, LECTURE for lectures, and LAB for labs."
      }),
      suitabilityScore != null ? progressBar(suitabilityScore) : null
    )
  );
  const explanation = h(
    "div",
    { class: "quality-callout room-measure-callout" },
    h("strong", { text: "What is the difference?" }),
    h("p", {
      text:
        "Room suitability and room usage measure different things. A timetable can achieve 100% room suitability even when many rooms or room periods remain unused. Unused room time is not automatically a scheduling problem."
    })
  );
  const perRoom = Array.isArray(indicators.per_room) ? indicators.per_room : [];
  let perRoomDetails = null;
  if (perRoom.length) {
    perRoomDetails = h(
      "details",
      { class: "q-details" },
      h("summary", { text: `Room by room (${perRoom.length} rooms)` }),
      h(
        "ul",
        { class: "resource-room-list" },
        perRoom.map((room) =>
          h("li", {
            text:
              `${room.room} (${room.room_type || "unknown type"}): ${room.sessions} ${Number(room.sessions) === 1 ? "class" : "classes"}, ` +
              `${formatHours(room.occupied_minutes)} used, ` +
              `${Number(room.utilization_percent).toFixed(1)}% of available room time` +
              (room.in_use ? "" : " · not used")
          })
        )
      )
    );
  }
  return h(
    "section",
    { class: "q-section" },
    h(
      "div",
      { class: "q-section-head" },
      h("h2", { class: "q-section-title", text: "Room Measurements" }),
      h("p", {
        class: "q-section-sub",
        text:
          "Rooms Used and Room Usage are descriptive statistics and do not change the quality score. Room Suitability is the scored measure of room type fit."
      })
    ),
    h(
      "div",
      { class: "card q-rec-section" },
      h("div", { class: "card-body q-rec-body" }, stats, explanation, perRoomDetails)
    )
  );
}

/* ------------------------------------------------------------------ */
/* How scores are calculated                                           */
/* ------------------------------------------------------------------ */

function buildMethodologyCard(quality) {
  const notes = [
    ...METHOD_NOTES,
    ...(quality.assumptions || [])
  ].filter((item, index, all) => item && all.indexOf(item) === index);

  const weightRows = [];
  const weights = quality.weights || {};
  const labels = Object.fromEntries(
    (quality.components || []).map((item) => [
      item.key,
      METRIC_KEY_LABELS[item.key] || item.label || humanKey(item.key)
    ])
  );
  const componentByKey = new Map(
    (quality.components || []).map((item) => [item.key, item])
  );
  CATEGORY_ORDER.forEach((category) => {
    const metricWeights = weights[category];
    if (!metricWeights) return;
    Object.entries(metricWeights).forEach(([key, weight]) => {
      const component = componentByKey.get(key);
      const effective = Number(component?.effective_weight);
      const usedNote =
        component?.status === "complete" &&
        Number.isFinite(effective) &&
        effective > 0 &&
        Math.abs(effective - Number(weight)) > 0.05
          ? ` — ${formatNumber(effective)}% used after a measure was skipped`
          : component?.status === "complete"
            ? ""
            : " — not scored";
      weightRows.push(
        h("li", {
          text: polishText(
            `${CATEGORY_LABELS[category]} · ${labels[key] || humanKey(key)}: ${weight}% of this area${usedNote}`
          )
        })
      );
    });
  });

  const alignment = quality.methodology?.optimizer_alignment || {};
  const alignmentLevels = { direct: "used directly", partial: "partly used" };
  const alignmentItems = Object.entries(alignment).map(([key, item]) =>
    h("li", {
      text: polishText(`${labels[key] || humanKey(key)} (${alignmentLevels[item.level] || item.level}): ${item.objective}`)
    })
  );

  const limitNotes = [
    ...(quality.diagnostics?.limitations || []),
    ...(quality.diagnostics?.bottlenecks?.limitations || [])
  ].filter((item, index, all) => item && all.indexOf(item) === index);

  const methodCard = h(
    "details",
    { class: "method-card q-method-card" },
    h("summary", { text: "How scores are calculated, and their limits" })
  );
  methodCard.appendChild(
    h("ul", { class: "method-list" }, notes.map((note) => h("li", { text: polishText(note) })))
  );
  if (weightRows.length) {
    const weightDetails = h(
      "details",
      { class: "method-subcard" },
      h("summary", { text: "Quality measure weights" }),
      h("ul", { class: "method-list" }, weightRows)
    );
    methodCard.appendChild(weightDetails);
  }
  if (limitNotes.length) {
    const limitDetails = h(
      "details",
      { class: "method-subcard" },
      h("summary", { text: "Schedule check limits" }),
      h("ul", { class: "method-list" }, limitNotes.map((note) => h("li", { text: polishText(note) })))
    );
    methodCard.appendChild(limitDetails);
  }
  if (alignmentItems.length) {
    methodCard.appendChild(
      h(
        "details",
        { class: "method-subcard" },
        h("summary", { text: "How timetable building uses these scores" }),
        h("ul", { class: "method-list" }, alignmentItems)
      )
    );
  }
  return methodCard;
}

/* ------------------------------------------------------------------ */
/* Page                                                                */
/* ------------------------------------------------------------------ */

function buildQualityView(quality) {
  const page = h("div", { class: "quality-page" });
  page.appendChild(buildSummarySection(quality));
  const rules = buildRulesSection(quality);
  if (rules) page.appendChild(rules);
  const breakdown = buildBreakdownSection(quality);
  if (breakdown) page.appendChild(breakdown);
  page.appendChild(buildRoomMeasurementsSection(quality));
  page.appendChild(buildRecommendationsSection(quality));
  page.appendChild(buildMethodologyCard(quality));
  return page;
}

async function loadQualityBottlenecks() {
  const latest = state.latestSchedule;
  const quality = latest?.quality;
  if (!quality) return;
  if (quality.diagnostics?.bottlenecks) return;
  if (quality._bottleneckStatus === "loading") return;
  quality._bottleneckStatus = "loading";
  if (state.currentPage === "diagnostics") renderQualityPage();
  try {
    const diagnostics = await api("/api/schedule/quality-diagnostics");
    if (state.latestSchedule !== latest || latest.quality !== quality) return;
    latest.quality.diagnostics = {
      ...(latest.quality.diagnostics || {}),
      bottlenecks: diagnostics
    };
    quality._bottleneckStatus = "done";
  } catch (error) {
    if (state.latestSchedule !== latest || latest.quality !== quality) return;
    quality._bottleneckStatus = "error";
    quality._bottleneckError = error instanceof Error ? error.message : String(error);
  }
  if (state.currentPage === "diagnostics") renderQualityPage();
}

export function renderQualityPage(host = document.getElementById("pageRoot")) {
  if (!host) return;
  clear(host);
  const quality = state.latestSchedule?.quality || null;
  if (!quality) {
    host.appendChild(
      emptyState({
        iconName: "activity",
        title: "No quality check yet",
        message: "Build or load a timetable to check its quality and see the results.",
        action: {
          label: "Generate timetable",
          onClick: () => {
            window.location.hash = "#/generation";
          }
        }
      })
    );
    return;
  }
  if (ui.qualityRef !== quality) {
    ui.qualityRef = quality;
    ui.severity = "all";
    ui.category = "all";
    ui.expanded = new Set();
    ui.search = new Map();
    ui.page = new Map();
  }
  host.appendChild(buildQualityView(quality));
  loadQualityBottlenecks();
}

export async function refreshQualityAssessment() {
  if (!state.latestSchedule) return;
  try {
    const saved = await api("/api/schedule");
    state.latestSchedule.quality = saved.quality || null;
    if (state.latestSchedule.quality) {
      delete state.latestSchedule.quality._bottleneckStatus;
      delete state.latestSchedule.quality._bottleneckError;
    }
    if (state.currentPage === "diagnostics") renderQualityPage();
  } catch (error) {
    toast(
      "error",
      `Timetable saved, but the quality score could not be refreshed: ${error.message}`
    );
  }
}
