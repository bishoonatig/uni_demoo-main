export const dayNames = [
  "Monday",
  "Tuesday",
  "Wednesday",
  "Thursday",
  "Friday",
  "Saturday",
  "Sunday"
];

export const scheduleDayOrder = [6, 7, 1, 2, 3, 4, 5];

export const DEFAULT_GENERATION_STATUS =
  "Generate once to schedule all terms together and avoid instructor or room conflicts.";

export const state = {
  data: {},
  dataReady: false,
  loadError: "",
  latestSchedule: null,
  savedStale: false,
  selectedTermId: null,
  scheduleView: {
    mode: "all_groups",
    target: "all",
    courseId: "",
    departmentId: ""
  },
  swapSelection: [],
  editingOfferingId: null,
  optimizers: [],
  optimizersLoaded: false,
  optimizerError: "",
  selectedOptimizerId: "cp_sat",
  generation: {
    running: false,
    status: { kind: "", text: DEFAULT_GENERATION_STATUS },
    result: null
  },
  db: { status: "checking", message: "Checking database" },
  currentPage: "dashboard",
  sidebarCollapsed: false
};

export function getRecord(entity, id) {
  return (state.data[entity] || []).find((item) => String(item.id) === String(id));
}

export function recordLabel(entity, item) {
  if (!item) return "Unknown record";
  if (entity === "departments" || entity === "academic_terms" || entity === "rooms") {
    return item.name;
  }
  if (entity === "instructors") {
    const attributes = [];
    if (item.part_time) attributes.push("Part-time");
    if (item.friday_available) attributes.push("Seconded");
    return attributes.length ? `${item.name} (${attributes.join(", ")})` : item.name;
  }
  if (entity === "courses") return `${item.code} · ${item.name}`;
  if (entity === "student_groups") {
    const course = getRecord("courses", item.course_id);
    const term = getRecord("academic_terms", item.academic_term_id);
    return `${course?.code || "Course"} · ${term?.name || "Term"} · Group ${item.group_label} (${item.student_count})`;
  }
  if (entity === "time_slots") {
    return `${dayNames[item.day_of_week - 1]} ${formatTime(item.start_time)}–${formatTime(item.end_time)}`;
  }
  if (entity === "course_offerings") {
    const course = getRecord("courses", item.course_id);
    const term = getRecord("academic_terms", item.academic_term_id);
    return `${recordLabel("courses", course)} · ${term?.name || "Unknown term"}`;
  }
  return item.name || item.code || item.group_label || "Record";
}

export function formatTime(value) {
  if (!value) return "";
  const [hourText, minuteText] = String(value).slice(0, 5).split(":");
  const hour = Number(hourText);
  if (Number.isNaN(hour)) return String(value);
  return `${hour % 12 || 12}:${minuteText} ${hour >= 12 ? "PM" : "AM"}`;
}

export function formatDate(value) {
  if (!value) return "—";
  const text = String(value).slice(0, 10);
  const [year, month, day] = text.split("-").map(Number);
  if (!year || !month || !day) return String(value);
  return new Date(Date.UTC(year, month - 1, day)).toLocaleDateString("en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
    timeZone: "UTC"
  });
}

export function setGenerationStatus(kind, text) {
  state.generation.status = { kind: kind || "", text: text || "" };
}

export function titleCase(value) {
  if (!value) return "";
  return String(value).charAt(0).toUpperCase() + String(value).slice(1);
}
