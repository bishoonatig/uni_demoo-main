import { h, clear } from "./dom.js";
import {
  state,
  setGenerationStatus,
  selectOptimizationMode,
  saveLastGenerationMeta
} from "./state.js";
import { api } from "./api.js";
import { iconHtml } from "./icons.js";
import { toast, badge, iconSpan } from "./ui.js";
import { renderSchedule } from "./schedule.js";

const CONSTRAINTS = [
  "No instructor, room, or student group has two classes at the same time.",
  "The room size and room type must fit each in-person class.",
  "Each instructor and each student group has at most four classes per day.",
  "Student groups come to campus on at most five days per week, with at least two days off.",
  "No free periods between a student group's classes on the same day.",
  "A student group with three or more courses per week gets at least three different courses on each attended day other than Friday.",
  "Friday is used only by Friday-available instructors. Seconded in-person lectures use Friday, then Saturday, in two periods in a row every other week.",
  "Online lectures do not use a room.",
  "Locked classes keep their room and day/time."
];

export async function loadOptimizers() {
  try {
    const [optimizers, modes] = await Promise.all([
      api("/api/optimizers"),
      api("/api/optimization-modes")
    ]);
    state.optimizers = Array.isArray(optimizers) ? optimizers : [];
    state.optimizationModes = Array.isArray(modes) ? modes : [];
    state.optimizerError = "";
    if (!state.optimizers.some((item) => item.id === state.selectedOptimizerId)) {
      const fallback = state.optimizers.find((item) => item.is_default) || state.optimizers[0];
      state.selectedOptimizerId = fallback ? fallback.id : "cp_sat";
    }
    if (!state.optimizationModes.some((item) => item.id === state.selectedOptimizationMode)) {
      const fallback = state.optimizationModes.find((item) => item.is_default) || state.optimizationModes[0];
      state.selectedOptimizationMode = fallback ? fallback.id : "balanced";
    }
  } catch (error) {
    console.warn("Could not fetch generation options:", error);
    state.optimizers = [];
    state.optimizationModes = [];
    state.optimizerError = error instanceof Error ? error.message : String(error);
  } finally {
    state.optimizersLoaded = true;
  }
}

function optimizerSupportsMode(modeId) {
  const selected = state.optimizers.find((item) => item.id === state.selectedOptimizerId);
  if (!selected || !Array.isArray(selected.supported_modes)) return true;
  return selected.supported_modes.includes(modeId);
}

function optimizationModeLabel(modeId, providedName = "") {
  if (providedName) return providedName;
  const mode = state.optimizationModes.find((item) => item.id === modeId);
  return mode ? mode.name : modeId || "Balanced Strategy";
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
              h("div", { class: "alert alert-error", role: "alert" },
          iconSpan("alert-circle", 16),
          h("span", { text: `Could not load the timetable options: ${state.optimizerError}. The default method (CP-SAT) and Balanced Strategy will be used.` })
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
        h("span", { text: "No build methods were returned. The default method (CP-SAT) will be used." })
      )
    );
    return wrap;
  }
  const list = h("div", { class: "optimizer-list", role: "radiogroup", "aria-label": "Build method" });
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
        if (!optimizerSupportsMode(state.selectedOptimizationMode)) {
          selectOptimizationMode("balanced");
        }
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

function buildOptimizationModeSection() {
  const wrap = h("div", null);
  if (!state.optimizersLoaded) {
    wrap.appendChild(
      h("div", { class: "skeleton-table", "aria-hidden": "true" },
        h("div", { class: "skeleton", style: { width: "60%" } }),
        h("div", { class: "skeleton", style: { width: "75%" } })
      )
    );
    return wrap;
  }
  if (!state.optimizationModes.length) {
    wrap.appendChild(
      h("div", { class: "alert alert-warning" },
        iconSpan("alert-triangle", 16),
        h("span", { text: "No scheduling strategies were returned. The builder will use Balanced Strategy." })
      )
    );
    return wrap;
  }
  const list = h("div", { class: "optimizer-list", role: "radiogroup", "aria-label": "Scheduling strategy" });
  state.optimizationModes.forEach((mode) => {
    const supported = optimizerSupportsMode(mode.id);
    const selected = mode.id === state.selectedOptimizationMode;
    const radio = h("input", {
      type: "radio",
      name: "optimization-mode",
      value: mode.id,
      checked: selected,
      disabled: !supported
    });
    radio.addEventListener("change", () => {
      if (radio.checked) {
        selectOptimizationMode(mode.id);
        rerenderGeneration();
      }
    });
    const card = h(
      "label",
      { class: `optimizer-card${selected ? " selected" : ""}`, dataset: { optimizationMode: mode.id } },
      radio,
      h("div", { class: "optimizer-content" },
        h("div", { class: "optimizer-name" },
          h("span", { text: mode.name || mode.id }),
          mode.is_default ? badge("Default", "blue") : null
        ),
        mode.description
          ? h("p", { class: "optimizer-desc", text: mode.description })
          : null,
        !supported
          ? h("p", { class: "optimizer-desc muted", text: "Available only with the Best Quality (CP-SAT) method." })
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
    ["Terms with course offerings", termsWithOfferings],
    ["Course offerings", offerings.length],
    ["Student groups", groups.length],
    ["Weekly teaching periods", slots.length],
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
        h("span", { text: "Add course offerings, student groups, and weekly teaching periods before you build a timetable." })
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
      h("div", { class: "section-heading", text: "Required scheduling rules" }),
      h("p", { class: "section-help", text: "The builder always applies these rules. It never trades them for a higher score." }),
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
          h("span", { class: "result-label", text: "Scheduled classes" }),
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
          h("span", { class: "result-label", text: "Locked classes" }),
          h("span", { class: "result-value", text: String(lockedCount) })
        ),
        h("div", { class: "result-item" },
          h("span", { class: "result-label", text: "Status" }),
          h("span", null, badge(latest.is_current === false ? "Out of date" : "Current", latest.is_current === false ? "amber" : "green"))
        )
      )
    );
    body.appendChild(
      h("div", { class: "current-tt-actions" },
        h("a", { class: "btn btn-secondary btn-sm", href: "#/timetable" }, iconSpan("calendar-days", 15), h("span", { text: "Open timetable" })),
        h("a", { class: "btn btn-ghost btn-sm", href: "#/diagnostics" }, iconSpan("activity", 15), h("span", { text: "Schedule Check" }))
      )
    );
  } else if (state.savedStale) {
    body.appendChild(
      h("div", { class: "alert alert-warning" },
        iconSpan("alert-triangle", 16),
        h("span", { text: "The saved timetable uses old scheduling rules. Generate a new timetable to apply the current rules." })
      )
    );
  } else {
    body.appendChild(h("p", { class: "muted", text: "No timetable is saved yet. Generate one to create the timetable." }));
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
  const modeLabel = optimizationModeLabel(
    result.optimization_mode,
    result.optimization_mode_name
  );
  return h(
    "div",
    { class: "result-summary" },
    h("div", { class: "result-grid" },
      h("div", { class: "result-item" },
        h("span", { class: "result-label", text: "Classes scheduled" }),
        h("span", { class: "result-value", text: String(result.scheduled_sessions) })
      ),
      h("div", { class: "result-item" },
        h("span", { class: "result-label", text: "Scheduling strategy" }),
        h("span", { class: "result-value", text: modeLabel })
      ),
      h("div", { class: "result-item" },
        h("span", { class: "result-label", text: "Build method" }),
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
      h("a", { class: "btn btn-ghost btn-sm", href: "#/diagnostics" }, iconSpan("activity", 15), h("span", { text: "View schedule check" }))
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
    h("span", { text: running ? "Building…" : "Generate timetable for all terms" })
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
          text: "The builder makes one timetable for all academic terms together, so instructors and rooms do not clash between terms. It aims for the best quality timetable while following every required scheduling rule. It does more than find any valid timetable."
        })
      )
    ),
    h("ul", { class: "info-list" },
      h("li", null, iconSpan("layers", 16), h("span", { text: "All academic terms are scheduled together to avoid clashes between instructors and rooms." })),
      h("li", null, iconSpan("shield-check", 16), h("span", { text: "Required scheduling rules always come first, before quality: room fit, instructor availability, no clashes, daily limits, no-gap rules, and days on campus." })),
      h("li", null, iconSpan("trending-up", 16), h("span", { text: "Among valid timetables, the selected build method aims for the best quality result. Required rules are never traded for quality." }))
    ),
    h("div", null,
      h("div", { class: "section-heading", text: "Scheduling Strategy" }),
      h("p", { class: "section-help", text: "Choose what the builder should focus on. The required scheduling rules stay the same for every strategy." }),
      buildOptimizationModeSection()
    ),
    h("div", null,
      h("div", { class: "section-heading", text: "Build method" }),
      h("p", { class: "section-help", text: "Choose how the timetable is built. The available methods come from the server." }),
      buildOptimizerSection()
    ),
    h("div", { class: "gen-action-row" },
      generateButton,
      h("span", {
        class: "gen-hint",
        text: !state.dataReady
          ? "Wait for the timetable data to finish loading before you generate."
          : "Building can take a few minutes. Manual changes are replaced, but locked classes stay in place."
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
    const message = "Wait for the timetable data to finish loading before you generate.";
    setGenerationStatus("error", message);
    toast("error", message);
    rerenderGeneration();
    return;
  }
  state.generation.running = true;
  state.generation.result = null;
  setGenerationStatus("", "The timetable is being built. This may take a little while…");
  rerenderGeneration();
  try {
    const optimizer = state.selectedOptimizerId || "cp_sat";
    const optimizationMode = state.selectedOptimizationMode || "balanced";
    const result = await api("/api/generate", {
      method: "POST",
      body: JSON.stringify({ optimizer, optimization_mode: optimizationMode })
    });
    state.generation.result = {
      scheduled_sessions: result.scheduled_sessions,
      optimizer: result.optimizer || optimizer,
      optimizer_name: result.optimizer_name || "",
      optimization_mode: result.optimization_mode || optimizationMode,
      optimization_mode_name: result.optimization_mode_name || ""
    };
    state.lastGeneration = saveLastGenerationMeta({
      optimizer: state.generation.result.optimizer,
      optimizer_name: state.generation.result.optimizer_name,
      optimization_mode: state.generation.result.optimization_mode,
      optimization_mode_name: state.generation.result.optimization_mode_name,
      saved_at: new Date().toISOString()
    }) || state.lastGeneration;
    renderSchedule(result);
    const optimizerLabel = result.optimizer_name ? ` with the ${result.optimizer_name} method` : "";
    const modeLabel = optimizationModeLabel(
      result.optimization_mode || optimizationMode,
      result.optimization_mode_name
    );
    const message = `Timetable built and saved: ${result.scheduled_sessions} classes scheduled with ${modeLabel}${optimizerLabel}.`;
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
