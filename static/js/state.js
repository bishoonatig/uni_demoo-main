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
  "Build a timetable once to schedule all terms together and avoid clashes between instructors and rooms.";

export const DEFAULT_OPTIMIZATION_MODE = "balanced";
const OPTIMIZATION_MODE_STORAGE_KEY = "aast-optimization-mode";
const LAST_GENERATION_STORAGE_KEY = "aast-last-generation";

export function loadPersistedOptimizationMode() {
  try {
    const value = window.localStorage.getItem(OPTIMIZATION_MODE_STORAGE_KEY);
    return value ? String(value) : DEFAULT_OPTIMIZATION_MODE;
  } catch {
    return DEFAULT_OPTIMIZATION_MODE;
  }
}

export function persistOptimizationMode(modeId) {
  const value = modeId || DEFAULT_OPTIMIZATION_MODE;
  try {
    window.localStorage.setItem(OPTIMIZATION_MODE_STORAGE_KEY, value);
  } catch {
    // Ignore storage restrictions.
  }
  return value;
}

export function selectOptimizationMode(modeId) {
  state.selectedOptimizationMode = persistOptimizationMode(modeId);
  return state.selectedOptimizationMode;
}

export function loadLastGenerationMeta() {
  try {
    const raw = window.localStorage.getItem(LAST_GENERATION_STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) : null;
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    return null;
  }
}

export function saveLastGenerationMeta(meta) {
  if (!meta) return null;
  try {
    window.localStorage.setItem(LAST_GENERATION_STORAGE_KEY, JSON.stringify(meta));
  } catch {
    // Ignore storage restrictions.
  }
  return meta;
}

export const state = {
  data: {},
  dataReady: false,
  dataError: "",
  scheduleError: "",
  lastGeneration: loadLastGenerationMeta(),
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
  optimizationModes: [],
  selectedOptimizationMode: loadPersistedOptimizationMode(),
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
