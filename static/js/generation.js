import { h, clear } from "./dom.js";
import { state, setGenerationStatus } from "./state.js";
import { api } from "./api.js";
import { iconHtml } from "./icons.js";
import { toast, badge, iconSpan } from "./ui.js";
import { renderSchedule } from "./schedule.js";

const CONSTRAINTS = [
  "No instructor, room, or student-group conflicts.",
  "Room capacity and room type must fit each in-person session.",
  "Each instructor and each student group has at most four sessions per day.",
  "Groups attend at most five days per week, with at least two days off.",
  "No idle gaps between a student group's sessions on the same day.",
  "Groups with at least three weekly courses get at least three different courses on each non-Friday attended day.",
  "Friday is used only by Friday-available instructors; seconded offline lectures use Friday, then Saturday, across two consecutive periods (every other week).",
  "Online lectures do not use a physical room.",
  "Locked session placements keep their room and day/time."
];

export async function loadOptimizers() {
  try {
    const optimizers = await api("/api/optimizers");
    state.optimizers = Array.isArray(optimizers) ? optimizers : [];
    state.optimizerError = "";
    if (!state.optimizers.some((item) => item.id === state.selectedOptimizerId)) {
      const fallback = state.optimizers.find((item) => item.is_default) || state.optimizers[0];
      state.selectedOptimizerId = fallback ? fallback.id : "cp_sat";
    }
  } catch (error) {
    console.warn("Could not fetch optimizers list:", error);
    state.optimizers = [];
    state.optimizerError = error instanceof Error ? error.message : String(error);
  } finally {
    state.optimizersLoaded = true;
  }
}

function rerenderGeneration() {
  if (state.currentPage !== "generation") return;
  const host = document.getElementById("pageRoot");
  if (host) renderGenerationPage(host);
}

function buildOptimizerSection() {
  const wrap = h("div", null);
  if (!state.optimizersLoaded) {
    wrap.appendChild(
      h("div", { class: "skeleton-table", "aria-hidden": "true" },
        h("div", { class: "skeleton", style: { width: "55%" } }),
        h("div", { class: "skeleton", style: { width: "70%" } })
      )
    );
    return wrap;
  }
  if (state.optimizerError && !state.optimizers.length) {
    const retryButton = h("button", {
      type: "button",
      class: "btn btn-secondary btn-sm",
      html: `${iconHtml("refresh", 15)}<span>Retry</span>`
    });
    retryButton.addEventListener("click", async () => {
      retryButton.disabled = true;
      state.optimizersLoaded = false;
      await loadOptimizers();
      rerenderGeneration();
    });
    wrap.appendChild(
      h(
        "div",
        { class: "optimizer-error" },
        h(
          "div",
          { class: "alert alert-error", role: "alert" },
          iconSpan("alert-circle", 16),
          h("span", { text: `Could not load the optimizers list: ${state.optimizerError}. Generation will use the default optimizer (cp_sat).` })
        ),
        h("div", null, retryButton)
      )
    );
    return wrap;
  }
  if (!state.optimizers.length) {
    wrap.appendChild(
      h("div", { class: "alert alert-warning" },
        iconSpan("alert-triangle", 16),
        h("span", { text: "No optimizers were returned by the backend. Generation will use the default optimizer (cp_sat)." })
      )
    );
    return wrap;
  }
  const list = h("div", { class: "optimizer-list", role: "radiogroup", "aria-label": "Optimizer" });
  state.optimizers.forEach((optimizer) => {
    const selected = optimizer.id === state.selectedOptimizerId;
    const radio = h("input", {
      type: "radio",
      name: "optimizer",
      value: optimizer.id,
      checked: selected
    });
    radio.addEventListener("change", () => {
      if (radio.checked) {
        state.selectedOptimizerId = optimizer.id;
        rerenderGeneration();
      }
    });
    const card = h(
      "label",
      { class: `optimizer-card${selected ? " selected" : ""}` },
      radio,
      h("div", { class: "optimizer-content" },
        h("div", { class: "optimizer-name" },
          h("span", { text: optimizer.name || optimizer.id }),
          optimizer.is_default ? badge("Default", "blue") : null
        ),
        optimizer.description
          ? h("p", { class: "optimizer-desc", text: optimizer.description })
          : null
      )
    );
    list.appendChild(card);
  });
  wrap.appendChild(list);
  return wrap;
}

function buildReadinessCard() {
  const body = h("div", { class: "card-body" });
  if (!state.dataReady) {
    body.appendChild(
      h("div", { class: "skeleton-table", "aria-hidden": "true" },
        h("div", { class: "skeleton", style: { width: "80%" } }),
        h("div", { class: "skeleton", style: { width: "65%" } }),
        h("div", { class: "skeleton", style: { width: "72%" } })
      )
    );
    return h("section", { class: "card" }, body);
  }
  const offerings = state.data.course_offerings || [];
  const groups = state.data.student_groups || [];
  const slots = state.data.time_slots || [];
  const rooms = state.data.rooms || [];
  const instructors = state.data.instructors || [];
  const termsWithOfferings = new Set(offerings.map((item) => item.academic_term_id)).size;
  const rows = [
    ["Academic terms with offerings", termsWithOfferings],
    ["Course offerings", offerings.length],
    ["Student groups", groups.length],
    ["Weekly time slots", slots.length],
    ["Rooms", rooms.length],
    ["Instructors", instructors.length]
  ];
  const list = h("div", { class: "readiness-list" });
  rows.forEach(([label, value]) => {
    list.appendChild(
      h("div", { class: "readiness-row" },
        h("span", { class: "readiness-key", text: label }),
        h("span", { class: "readiness-value", text: String(value) })
      )
    );
  });
  body.appendChild(list);
  if (!offerings.length || !groups.length || !slots.length) {
    body.appendChild(
      h("div", { class: "alert alert-warning", style: { marginTop: "12px" } },
        iconSpan("alert-triangle", 16),
        h("span", { text: "Add course offerings, student groups, and weekly time slots before generating a timetable." })
      )
    );
  }
  return h("section", { class: "card" }, body);
}

function buildConstraintsCard() {
  return h(
    "section",
    { class: "card" },
    h("div", { class: "card-body" },
      h("div", { class: "section-heading", text: "Hard academic constraints" }),
      h("p", { class: "section-help", text: "The solver always enforces these rules. They are not traded against quality." }),
      h("ul", { class: "constraint-list", style: { marginTop: "12px" } },
        CONSTRAINTS.map((item) =>
          h("li", null, iconSpan("shield-check", 15), h("span", { text: item }))
        )
      )
    )
  );
}

function buildCurrentTimetableCard() {
  const body = h("div", { class: "card-body current-tt" });
  const latest = state.latestSchedule;
  if (latest) {
    const quality = latest.quality;
    const lockedCount = latest.sessions.filter((session) => session.is_locked).length;
    body.appendChild(
      h("div", { class: "current-tt-grid" },
        h("div", { class: "result-item" },
          h("span", { class: "result-label", text: "Scheduled sessions" }),
          h("span", { class: "result-value", text: String(latest.scheduled_sessions ?? latest.sessions.length) })
        ),
        h("div", { class: "result-item" },
          h("span", { class: "result-label", text: "Quality score" }),
          h("span", {
            class: "result-value",
            text: quality && quality.score_percent != null ? `${Number(quality.score_percent).toFixed(1)}%` : "Not available"
          })
        ),
        h("div", { class: "result-item" },
          h("span", { class: "result-label", text: "Locked placements" }),
          h("span", { class: "result-value", text: String(lockedCount) })
        ),
        h("div", { class: "result-item" },
          h("span", { class: "result-label", text: "Status" }),
          h("span", null, badge(latest.is_current === false ? "Needs regeneration" : "Current", latest.is_current === false ? "amber" : "green"))
        )
      )
    );
    body.appendChild(
      h("div", { class: "current-tt-actions" },
        h("a", { class: "btn btn-secondary btn-sm", href: "#/timetable" }, iconSpan("calendar-days", 15), h("span", { text: "Open timetable" })),
        h("a", { class: "btn btn-ghost btn-sm", href: "#/diagnostics" }, iconSpan("activity", 15), h("span", { text: "Diagnostics" }))
      )
    );
  } else if (state.savedStale) {
    body.appendChild(
      h("div", { class: "alert alert-warning" },
        iconSpan("alert-triangle", 16),
        h("span", { text: "The saved timetable predates the current scheduling rules. Generate a new timetable to apply them." })
      )
    );
  } else {
    body.appendChild(h("p", { class: "muted", text: "No timetable is saved yet. Generate one to create the schedule." }));
  }
  return h(
    "section",
    { class: "card" },
    h("div", { class: "card-header plain" },
      h("div", null,
        h("div", { class: "card-title", text: "Current saved timetable" })
      )
    ),
    body
  );
}

function buildResultSummary() {
  const result = state.generation.result;
  if (!result || state.generation.running) return null;
  const quality = state.latestSchedule?.quality;
  const optimizerLabel =
    result.optimizer_name ||
    (state.optimizers.find((item) => item.id === result.optimizer) || {}).name ||
    result.optimizer ||
    "—";
  return h(
    "div",
    { class: "result-summary" },
    h("div", { class: "result-grid" },
      h("div", { class: "result-item" },
        h("span", { class: "result-label", text: "Sessions scheduled" }),
        h("span", { class: "result-value", text: String(result.scheduled_sessions) })
      ),
      h("div", { class: "result-item" },
        h("span", { class: "result-label", text: "Optimizer" }),
        h("span", { class: "result-value", text: optimizerLabel })
      ),
      h("div", { class: "result-item" },
        h("span", { class: "result-label", text: "Quality score" }),
        h("span", {
          class: "result-value",
          text: quality && quality.score_percent != null ? `${Number(quality.score_percent).toFixed(1)}%` : "Not available"
        })
      ),
      h("div", { class: "result-item" },
        h("span", { class: "result-label", text: "Saved" }),
        h("span", { class: "result-value", text: "Yes" })
      )
    ),
    h("div", { class: "result-actions" },
      h("a", { class: "btn btn-secondary btn-sm", href: "#/timetable" }, iconSpan("calendar-days", 15), h("span", { text: "Open timetable" })),
      h("a", { class: "btn btn-ghost btn-sm", href: "#/diagnostics" }, iconSpan("activity", 15), h("span", { text: "View diagnostics" }))
    )
  );
}

export function renderGenerationPage(container) {
  if (!container) return;
  clear(container);
  const running = state.generation.running;
  const status = state.generation.status || { kind: "", text: "" };

  const generateButton = h(
    "button",
    {
      type: "button",
      id: "generateButton",
      class: "btn btn-primary btn-lg",
      disabled: running || !state.dataReady
    },
    iconSpan(running ? "loader" : "sparkles", 18),
    h("span", { text: running ? "Solving…" : "Generate all terms" })
  );
  generateButton.addEventListener("click", () => {
    runGeneration();
  });

  const progress = running
    ? h("div", {
        class: "generation-progress",
        id: "generationProgress",
        role: "progressbar",
        "aria-label": "Timetable generation in progress",
        "aria-valuetext": "Generating timetable"
      },
      h("span", { class: "generation-progress-label", text: "Generating your timetable…" }),
      h("div", { class: "generation-progress-track", "aria-hidden": "true" },
        h("div", { class: "generation-progress-indicator" })
      )
    )
    : null;

  const statusIcon = status.kind === "success" ? "check-circle" : status.kind === "error" ? "alert-circle" : "info";
  const statusBox = h(
    "div",
    { class: `generation-status ${status.kind || ""}`, id: "generateStatus", role: "status", "aria-live": "polite" },
    iconSpan(statusIcon, 16),
    h("span", { text: status.text || "" })
  );

  const mainBody = h("div", { class: "card-body" },
    h("div", { class: "gen-intro" },
      h("div", { class: "gen-intro-icon", "aria-hidden": "true", html: iconHtml("sparkles", 20) }),
      h("div", null,
        h("h2", { text: "Generate timetable" }),
        h("p", {
          text: "The solver builds one timetable for all academic terms together so that instructor and room conflicts are avoided across terms. It aims to produce the highest-quality timetable possible while respecting every hard academic constraint, not merely any feasible timetable."
        })
      )
    ),
    h("ul", { class: "info-list" },
      h("li", null, iconSpan("layers", 16), h("span", { text: "All academic terms are scheduled together to avoid instructor and room conflicts." })),
      h("li", null, iconSpan("shield-check", 16), h("span", { text: "Hard constraints are always enforced before quality is considered: room fit, instructor availability, conflicts, daily limits, no-gap rules, and attendance-day rules." })),
      h("li", null, iconSpan("trending-up", 16), h("span", { text: "Among feasible timetables, the selected optimizer aims for the highest-quality result. Hard constraints are never traded for quality." }))
    ),
    h("div", null,
      h("div", { class: "section-heading", text: "Optimizer" }),
      h("p", { class: "section-help", text: "Choose the algorithm used to build the timetable. Available optimizers come from the backend." }),
      buildOptimizerSection()
    ),
    h("div", { class: "gen-action-row" },
      generateButton,
      h("span", {
        class: "gen-hint",
        text: !state.dataReady
          ? "Loading timetable data before generation can start."
          : "Generation can take a while. Manual changes are replaced, while locked placements are preserved."
      })
    ),
    progress,
    statusBox,
    buildResultSummary()
  );

  const mainCard = h("section", { class: "card gen-main" }, mainBody);
  const side = h("div", { class: "dashboard-stack" },
    buildReadinessCard(),
    buildCurrentTimetableCard(),
    buildConstraintsCard()
  );

  container.appendChild(h("div", { class: "generation-layout" }, mainCard, side));
}

export async function runGeneration() {
  if (state.generation.running) return;
  if (!state.dataReady) {
    const message = "Wait for timetable data to finish loading before generating.";
    setGenerationStatus("error", message);
    toast("error", message);
    rerenderGeneration();
    return;
  }
  state.generation.running = true;
  state.generation.result = null;
  setGenerationStatus("", "The solver is generating your timetable. This may take a little while…");
  rerenderGeneration();
  try {
    const optimizer = state.selectedOptimizerId || "cp_sat";
    const result = await api("/api/generate", {
      method: "POST",
      body: JSON.stringify({ optimizer })
    });
    state.generation.result = {
      scheduled_sessions: result.scheduled_sessions,
      optimizer: result.optimizer || optimizer,
      optimizer_name: result.optimizer_name || ""
    };
    renderSchedule(result);
    const optimizerLabel = result.optimizer_name ? ` using ${result.optimizer_name}` : "";
    const message = `${result.scheduled_sessions} sessions scheduled${optimizerLabel} and saved.`;
    setGenerationStatus("success", message);
    toast("success", message);
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    setGenerationStatus("error", message);
    toast("error", message);
  } finally {
    state.generation.running = false;
    rerenderGeneration();
  }
}
