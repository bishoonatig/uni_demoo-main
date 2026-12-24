import { h, clear } from "./dom.js";
import { state } from "./state.js";
import { iconHtml } from "./icons.js";
import { emptyState, badge, iconSpan } from "./ui.js";

const CATEGORY_LABELS = {
  students: "Student",
  instructors: "Instructor",
  university: "Room Suitability"
};
const CATEGORY_ORDER = ["students", "instructors", "university"];

const QUICK_LINKS = [
  { label: "Course Offerings", description: "Manage offerings", href: "#/course-offerings", icon: "layers" },
  { label: "Student Groups", description: "View student groups", href: "#/student-groups", icon: "users-round" },
  { label: "Time Slots", description: "Weekly teaching periods", href: "#/time-slots", icon: "clock" },
  { label: "Timetable", description: "View timetable", href: "#/timetable", icon: "calendar-days" },
  { label: "Generation", description: "Build a timetable", href: "#/generation", icon: "sparkles" },
  { label: "Schedule Check", description: "Check quality and rules", href: "#/diagnostics", icon: "activity" }
];

function renderDashboardSkeleton(container) {
  const stats = h("div", { class: "stats-grid skeleton-stats", "aria-hidden": "true" });
  for (let i = 0; i < 6; i += 1) {
    stats.appendChild(
      h("div", { class: "skeleton-stat" },
        h("div", { class: "skeleton", style: { width: "46%" } }),
        h("div", { class: "skeleton", style: { width: "64%", height: "22px" } }),
        h("div", { class: "skeleton", style: { width: "74%" } })
      )
    );
  }
  const left = h("div", { class: "card" },
    h("div", { class: "card-body" },
      h("div", { class: "skeleton", style: { width: "32%", marginBottom: "18px" } }),
      h("div", { class: "skeleton", style: { width: "100%", height: "96px" } })
    )
  );
  const right = h("div", { class: "card" },
    h("div", { class: "card-body" },
      h("div", { class: "skeleton", style: { width: "40%", marginBottom: "18px" } }),
      h("div", { class: "skeleton", style: { width: "100%", height: "96px" } })
    )
  );
  container.append(
    stats,
    h("div", { class: "dashboard-grid" }, left, h("div", { class: "dashboard-stack" }, right))
  );
}

function progressVariant(score) {
  if (score == null) return "";
  if (Number(score) >= 85) return "good";
  if (Number(score) >= 70) return "ok";
  if (Number(score) >= 55) return "mid";
  return "bad";
}

function buildRetryError(title, message) {
  const retryButton = h("button", {
    type: "button",
    class: "btn btn-secondary btn-sm"
  }, iconSpan("refresh", 15), h("span", { text: "Retry" }));
  retryButton.addEventListener("click", () => window.location.reload());
  return h("div", { class: "card-body" },
    h("div", { class: "alert alert-error", role: "alert" },
      iconSpan("alert-circle", 16),
      h("span", { text: `${title}: ${message}` })
    ),
    h("div", { style: { marginTop: "12px" } }, retryButton)
  );
}

function buildOverviewBody() {
  const latest = state.latestSchedule;
  const status = state.generation.status || { kind: "", text: "" };
  if (!latest) {
    if (state.scheduleError) {
      return buildRetryError("Could not load the saved timetable", state.scheduleError);
    }
    const title = state.savedStale ? "Saved timetable is out of date" : "No timetable yet";
    const message = state.savedStale
      ? "The saved timetable uses old scheduling rules. Generate a new timetable to apply the current rules."
      : "Generate a timetable to schedule all terms together and avoid clashes between instructors and rooms.";
    return h("div", { class: "card-body" },
      emptyState({
        iconName: "calendar-days",
        title,
        message,
        action: {
          label: "Build a timetable",
          onClick: () => {
            window.location.hash = "#/generation";
          }
        }
      }),
      status.text
        ? h("div", { class: `status-line ${status.kind || ""}` },
            iconSpan(status.kind === "error" ? "alert-circle" : "info", 16),
            h("span", { text: status.text })
          )
        : null
    );
  }

  const sessions = Array.isArray(latest.sessions) ? latest.sessions : [];
  const quality = latest.quality || null;
  const sessionCount = latest.scheduled_sessions ?? sessions.length;
  const lockedCount = sessions.filter((session) => session.is_locked).length;
  const lastGeneration = state.lastGeneration || {};
  const selectedOptimizer = state.optimizers.find((item) => item.id === state.selectedOptimizerId);
  const selectedMode = state.optimizationModes.find(
    (item) => item.id === state.selectedOptimizationMode
  );
  let optimizerLabel = latest.optimizer_name || lastGeneration.optimizer_name || "";
  if (!optimizerLabel && latest.optimizer) {
    optimizerLabel =
      (state.optimizers.find((item) => item.id === latest.optimizer) || {}).name ||
      latest.optimizer;
  }
  if (!optimizerLabel) {
    optimizerLabel = selectedOptimizer
      ? `${selectedOptimizer.name || selectedOptimizer.id} (selected)`
      : "Not recorded";
  }
  let modeLabel = latest.optimization_mode_name || lastGeneration.optimization_mode_name || "";
  if (!modeLabel && (latest.optimization_mode || lastGeneration.optimization_mode)) {
    modeLabel =
      (state.optimizationModes.find(
        (item) => item.id === (latest.optimization_mode || lastGeneration.optimization_mode)
      ) || {}).name || (latest.optimization_mode || lastGeneration.optimization_mode);
  }
  if (!modeLabel) {
    modeLabel = selectedMode
      ? `${selectedMode.name || selectedMode.id} (selected)`
      : "Balanced Strategy";
  }

  const body = h("div", { class: "card-body" });
  if (state.scheduleError) {
    body.appendChild(
      h("div", { class: "alert alert-warning", style: { marginBottom: "12px" }, role: "alert" },
        iconSpan("alert-triangle", 16),
        h("span", { text: `Could not refresh the saved timetable: ${state.scheduleError}` })
      )
    );
  }

  if (quality && quality.score_percent != null) {
    const categories = quality.stakeholder_categories || {};
    const bars = h("div", { class: "mini-bars" });
    CATEGORY_ORDER.forEach((key) => {
      const category = categories[key] || {};
      const score = category.score;
      bars.appendChild(
        h("div", { class: "mini-bar-row" },
          h("span", { text: CATEGORY_LABELS[key] }),
          h("div", { class: "progress-track" },
            h("div", {
              class: `progress-fill ${progressVariant(score)}`,
              style: { width: `${score == null ? 0 : Math.max(0, Math.min(100, Number(score)))}%` }
            })
          ),
          h("strong", { text: score == null ? "—" : `${Number(score).toFixed(1)}%` })
        )
      );
    });
    body.appendChild(
      h("div", { class: "overview-quality" },
        h("div", { class: "overview-score" },
          h("span", { class: "overview-score-value", text: `${Number(quality.score_percent).toFixed(1)}%` }),
          h("span", { class: "overview-score-label", text: "Quality score" })
        ),
        bars
      )
    );
  } else if (quality) {
    body.appendChild(
      h("p", { class: "muted", text: "The overall quality score is not available for the current timetable. Open Schedule Check for details." })
    );
  } else {
    body.appendChild(
      h("p", { class: "muted", text: "The quality check is not available for the current timetable." })
    );
  }

  body.appendChild(
    h("div", { class: "overview-summary" },
      h("div", { class: "summary-item" },
        h("span", { class: "summary-label", text: "Scheduled classes" }),
        h("span", { class: "summary-value", text: String(sessionCount) })
      ),
      h("div", { class: "summary-item" },
        h("span", { class: "summary-label", text: "Status" }),
        h("span", { class: "summary-value" },
          badge(latest.is_current === false ? "Out of date" : "Current", latest.is_current === false ? "amber" : "green")
        )
      ),
      h("div", { class: "summary-item" },
        h("span", { class: "summary-label", text: "Locked classes" }),
        h("span", { class: "summary-value", text: String(lockedCount) })
      ),
      h("div", { class: "summary-item" },
        h("span", { class: "summary-label", text: "Build method" }),
        h("span", { class: "summary-value", text: optimizerLabel })
      ),
      modeLabel
        ? h("div", { class: "summary-item" },
            h("span", { class: "summary-label", text: "Scheduling strategy" }),
            h("span", { class: "summary-value", text: modeLabel })
          )
        : null
    )
  );

  body.appendChild(
    h("div", { class: "overview-actions" },
      h("a", { class: "btn btn-secondary btn-sm", href: "#/timetable" }, iconSpan("calendar-days", 15), h("span", { text: "Open timetable" })),
      h("a", { class: "btn btn-ghost btn-sm", href: "#/generation" }, iconSpan("sparkles", 15), h("span", { text: "Generate timetable" })),
      h("a", { class: "btn btn-ghost btn-sm", href: "#/diagnostics" }, iconSpan("activity", 15), h("span", { text: "Schedule Check" }))
    )
  );

  if (status.text) {
    const iconName = status.kind === "success" ? "check-circle" : status.kind === "error" ? "alert-circle" : "info";
    body.appendChild(
      h("div", { class: `status-line ${status.kind || ""}` },
        iconSpan(iconName, 16),
        h("span", { text: status.text })
      )
    );
  }
  return body;
}

function buildSystemStatusCard() {
  const latest = state.latestSchedule;
  const slots = state.data.time_slots || [];
  const dbStatus = state.db.status;
  const dbDot = dbStatus === "connected" ? "ok" : dbStatus === "error" ? "err" : "warn";
  const dbValueClass = dbStatus === "connected" ? "ok" : dbStatus === "error" ? "err" : "";

  let ttDot = "";
  let ttValue = "No timetable yet";
  let ttClass = "";
  if (latest) {
    if (latest.is_current === false) {
      ttDot = "warn";
      ttValue = "Out of date";
      ttClass = "warn";
    } else {
      ttDot = "ok";
      ttValue = "Current";
      ttClass = "ok";
    }
  } else if (state.savedStale) {
    ttDot = "warn";
    ttValue = "Out of date";
    ttClass = "warn";
  }

  const slotDot = slots.length ? "ok" : "warn";
  const slotValue = slots.length ? `${slots.length} teaching periods defined` : "No teaching periods defined";
  const slotClass = slots.length ? "ok" : "warn";

  let optimizerValue = "Loading…";
  let optimizerDot = "";
  let optimizerClass = "";
  if (state.optimizersLoaded) {
    if (state.optimizerError && !state.optimizers.length) {
      optimizerValue = "Could not load the list";
      optimizerDot = "warn";
      optimizerClass = "warn";
    } else if (state.optimizers.length) {
      optimizerValue = state.optimizers.map((item) => item.name || item.id).join(" · ");
      optimizerDot = "ok";
      optimizerClass = "ok";
    } else {
      optimizerValue = "Default build method";
      optimizerDot = "warn";
    }
  }

  const selectedMode = state.optimizationModes.find(
    (item) => item.id === state.selectedOptimizationMode
  );
  let strategyValue = "Loading…";
  let strategyDot = "";
  let strategyClass = "";
  if (state.optimizersLoaded) {
    if (state.optimizerError && !state.optimizationModes.length) {
      strategyValue = "Could not load strategies";
      strategyDot = "warn";
      strategyClass = "warn";
    } else if (selectedMode) {
      strategyValue = selectedMode.name || selectedMode.id;
      strategyDot = "ok";
      strategyClass = "ok";
    } else {
      strategyValue = "No strategy selected";
      strategyDot = "warn";
      strategyClass = "warn";
    }
  }

  const rows = [
    ["Database", dbDot, dbValueClass, state.db.message],
    ["Timetable", ttDot, ttClass, ttValue],
    ["Time slots", slotDot, slotClass, slotValue],
    ["Build methods", optimizerDot, optimizerClass, optimizerValue],
    ["Scheduling strategy", strategyDot, strategyClass, strategyValue]
  ];

  return h(
    "section",
    { class: "card" },
    h("div", { class: "card-header plain" },
      h("div", { class: "card-title", text: "System status" })
    ),
    h("div", { class: "card-body" },
      h("div", { class: "system-list" },
        rows.map(([label, dot, valueClass, value]) =>
          h("div", { class: "system-row" },
            h("span", { class: "system-key" },
              h("span", { class: `sys-dot ${dot}`.trim(), "aria-hidden": "true" }),
              h("span", { text: label })
            ),
            h("span", { class: `system-value ${valueClass}`.trim(), text: value })
          )
        )
      )
    )
  );
}

function buildQuickActionsCard() {
  return h(
    "section",
    { class: "card" },
    h("div", { class: "card-header plain" },
      h("div", { class: "card-title", text: "Quick actions" })
    ),
    h("div", { class: "card-body" },
      h("div", { class: "quick-grid" },
        QUICK_LINKS.map((link) =>
          h("a", { class: "quick-card", href: link.href },
            h("span", { class: "icon", html: iconHtml(link.icon, 18) }),
            h("div", null,
              h("span", { text: link.label }),
              h("small", { text: link.description })
            )
          )
        )
      )
    )
  );
}

export function renderDashboard(container) {
  clear(container);
  if (!state.dataReady) {
    renderDashboardSkeleton(container);
    return;
  }
  const data = state.data;
  const courses = data.courses || [];
  const instructors = data.instructors || [];
  const rooms = data.rooms || [];
  const offerings = data.course_offerings || [];
  const departments = data.departments || [];
  const partTime = instructors.filter((item) => item.part_time).length;
  const seconded = instructors.filter((item) => item.friday_available).length;
  const totalSeats = rooms.reduce((sum, room) => sum + Number(room.capacity || 0), 0);
  const offeringTerms = new Set(offerings.map((item) => item.academic_term_id)).size;

  const stats = [
    {
      label: "Courses",
      value: courses.length,
      icon: "book-open",
      href: "#/courses",
      meta: departments.length
        ? `Across ${departments.length} department${departments.length === 1 ? "" : "s"}`
        : "No departments yet"
    },
    {
      label: "Instructors",
      value: instructors.length,
      icon: "users",
      href: "#/instructors",
      meta: `${partTime} part-time · ${seconded} seconded`
    },
    {
      label: "Rooms",
      value: rooms.length,
      icon: "door",
      href: "#/rooms",
      meta: totalSeats ? `${totalSeats} total seats` : "No seat capacity recorded"
    },
    {
      label: "Student Groups",
      value: (data.student_groups || []).length,
      icon: "users-round",
      href: "#/student-groups",
      meta: "Created from course offerings"
    },
    {
      label: "Course Offerings",
      value: offerings.length,
      icon: "layers",
      href: "#/course-offerings",
      meta: offeringTerms ? `${offeringTerms} term${offeringTerms === 1 ? "" : "s"} with offerings` : "No terms covered yet"
    },
    {
      label: "Academic Terms",
      value: (data.academic_terms || []).length,
      icon: "calendar",
      href: "#/academic-terms",
      meta: "Group offerings and timetables"
    }
  ];

  const statsGrid = h(
    "div",
    { class: "stats-grid" },
    stats.map((stat) =>
      h("a", { class: "stat-card", href: stat.href },
        h("div", { class: "stat-card-top" },
          h("span", { class: "stat-icon", "aria-hidden": "true", html: iconHtml(stat.icon, 17) }),
          h("span", { class: "stat-arrow", html: iconHtml("arrow-up-right", 16) })
        ),
        h("span", { class: "stat-value", text: String(stat.value) }),
        h("span", { class: "stat-label", text: stat.label }),
        h("span", { class: "stat-meta", text: stat.meta })
      )
    )
  );

  const overviewCard = h(
    "section",
    { class: "card" },
    h("div", { class: "card-header" },
      h("div", null,
        h("div", { class: "card-title", text: "Timetable overview" }),
        h("p", { class: "card-subtitle", text: "Saved timetable and quality score at a glance." })
      )
    ),
    buildOverviewBody()
  );

  if (state.dataError) {
    container.appendChild(
      h("div", { class: "alert alert-error", role: "alert", style: { marginBottom: "16px" } },
        iconSpan("alert-circle", 16),
        h("span", { text: `Some records could not be loaded: ${state.dataError}` })
      )
    );
  }

  container.append(
    statsGrid,
    h("div", { class: "dashboard-grid" },
      overviewCard,
      h("div", { class: "dashboard-stack" }, buildSystemStatusCard(), buildQuickActionsCard())
    )
  );
}
