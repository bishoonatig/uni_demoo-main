import { h, clear } from "./dom.js";
import { state } from "./state.js";
import { selectOptimizationMode } from "./state.js";
import { iconHtml } from "./icons.js";
import { toast, badge, iconSpan } from "./ui.js";
import { loadOptimizers } from "./generation.js";

function modeLabel(modeId, providedName = "") {
  if (providedName) return providedName;
  const mode = state.optimizationModes.find((item) => item.id === modeId);
  return mode ? mode.name : modeId || "Balanced Strategy";
}

function supportsMode(modeId) {
  const optimizer = state.optimizers.find((item) => item.id === state.selectedOptimizerId);
  if (!optimizer || !Array.isArray(optimizer.supported_modes)) return true;
  return optimizer.supported_modes.includes(modeId);
}

function ensureSupportedOptimizer(modeId) {
  if (supportsMode(modeId)) return false;
  const fallback =
    state.optimizers.find(
      (item) => Array.isArray(item.supported_modes) && item.supported_modes.includes(modeId)
    ) || state.optimizers.find((item) => item.id === "cp_sat");
  if (fallback) {
    state.selectedOptimizerId = fallback.id;
    return true;
  }
  return false;
}

function rerenderOptimization() {
  if (state.currentPage !== "optimization") return;
  const host = document.getElementById("pageRoot");
  if (host) renderOptimizationPage(host);
}

function buildModesSection() {
  const wrap = h("div", null);
  if (!state.optimizersLoaded) {
    wrap.appendChild(
      h("div", { class: "skeleton-table", "aria-hidden": "true" },
        h("div", { class: "skeleton", style: { width: "60%" } }),
        h("div", { class: "skeleton", style: { width: "75%" } }),
        h("div", { class: "skeleton", style: { width: "50%" } })
      )
    );
    return wrap;
  }
  if (state.optimizerError && !state.optimizationModes.length) {
    const retryButton = h("button", {
      type: "button",
      class: "btn btn-secondary btn-sm"
    }, iconSpan("refresh", 15), h("span", { text: "Retry" }));
    retryButton.addEventListener("click", async () => {
      retryButton.disabled = true;
      state.optimizersLoaded = false;
      await loadOptimizers();
      rerenderOptimization();
    });
    wrap.appendChild(
      h("div", { class: "optimizer-error" },
        h("div", { class: "alert alert-error", role: "alert" },
          iconSpan("alert-circle", 16),
          h("span", { text: `Could not load the scheduling strategies: ${state.optimizerError}.` })
        ),
        h("div", { style: { marginTop: "10px" } }, retryButton)
      )
    );
    return wrap;
  }
  if (!state.optimizationModes.length) {
    wrap.appendChild(
      h("div", { class: "alert alert-warning" },
        iconSpan("alert-triangle", 16),
        h("span", { text: "No scheduling strategies were returned. The builder uses Balanced Strategy." })
      )
    );
    return wrap;
  }

  const list = h("div", { class: "optimizer-list", role: "radiogroup", "aria-label": "Scheduling strategy" });
  state.optimizationModes.forEach((mode) => {
    const selected = mode.id === state.selectedOptimizationMode;
    const supported = supportsMode(mode.id);
    const radio = h("input", {
      type: "radio",
      name: "page-optimization-mode",
      value: mode.id,
      checked: selected
    });
    radio.addEventListener("change", () => {
      if (!radio.checked) return;
      selectOptimizationMode(mode.id);
      const switched = ensureSupportedOptimizer(mode.id);
      toast(
        "success",
        switched
          ? `${mode.name || mode.id} selected. The build method was switched to ${state.optimizers.find((item) => item.id === state.selectedOptimizerId)?.name || state.selectedOptimizerId} because it supports this strategy.`
          : `${mode.name || mode.id} selected for the next timetable.`
      );
      rerenderOptimization();
    });
    list.appendChild(
      h("label", { class: `optimizer-card${selected ? " selected" : ""}`, dataset: { optimizationMode: mode.id } },
        radio,
        h("div", { class: "optimizer-content" },
          h("div", { class: "optimizer-name" },
            h("span", { text: mode.name || mode.id }),
            mode.is_default ? badge("Default", "blue") : null,
            selected ? badge("Selected", "green") : null
          ),
          mode.description ? h("p", { class: "optimizer-desc", text: mode.description }) : null,
          !supported
            ? h("p", { class: "optimizer-desc muted", text: "The current build method does not support this strategy. If you select it, the page switches to a method that does." })
            : null
        )
      )
    );
  });
  wrap.appendChild(list);
  return wrap;
}

function buildDifferenceCard() {
  return h("section", { class: "card" },
    h("div", { class: "card-header plain" },
      h("div", { class: "card-title", text: "How the strategies differ" })
    ),
    h("div", { class: "card-body" },
      h("p", { class: "muted", text: "Every strategy uses the same required scheduling rules. The strategy only changes the quality goals the builder balances." }),
      h("p", null,
        h("strong", { text: "Balanced Strategy: " }),
        h("span", { text: "Balances student needs, instructor needs, and university room use together." })
      ),
      h("p", null,
        h("strong", { text: "Instructor-Focused Strategy: " }),
        h("span", { text: "Gives priority to fewer gaps for instructors, fewer teaching days, balanced daily teaching loads, and fair treatment of all instructors, while keeping student needs safe. Uses the Best Quality (CP-SAT) method." })
      )
    )
  );
}

function buildCurrentSelectionCard() {
  const mode = state.optimizationModes.find((item) => item.id === state.selectedOptimizationMode);
  const optimizer = state.optimizers.find((item) => item.id === state.selectedOptimizerId);
  const supported = supportsMode(state.selectedOptimizationMode);
  return h("section", { class: "card" },
    h("div", { class: "card-header plain" },
      h("div", { class: "card-title", text: "Current selection" })
    ),
    h("div", { class: "card-body" },
      h("div", { class: "system-list" },
        h("div", { class: "system-row" },
          h("span", { class: "system-key", text: "Selected strategy" }),
          h("span", { class: "system-value ok", id: "currentOptimizationMode", text: modeLabel(state.selectedOptimizationMode, mode?.name || "") })
        ),
        h("div", { class: "system-row" },
          h("span", { class: "system-key", text: "Build method" }),
          h("span", { class: "system-value", text: optimizer ? optimizer.name || optimizer.id : state.optimizersLoaded ? "Not available" : "Loading…" })
        ),
        h("div", { class: "system-row" },
          h("span", { class: "system-key", text: "Status" }),
          h("span", { class: `system-value ${supported ? "ok" : "warn"}`,
            text: supported ? "Ready to build the timetable" : "Select a compatible build method on the Generation page" })
        )
      ),
      h("p", { class: "footnote", text: "Your choice is saved in this browser, so it is kept when you move between pages or refresh. The Generation page sends it with every build request. Balanced Strategy is the default for new users." }),
      h("div", { class: "overview-actions" },
        h("a", { class: "btn btn-primary btn-sm", href: "#/generation" },
          iconSpan("sparkles", 15), h("span", { text: "Go to Generation" })
        )
      )
    )
  );
}

function buildConstraintsNote() {
  return h("section", { class: "card" },
    h("div", { class: "card-body" },
      h("div", { class: "section-heading", text: "Required scheduling rules" }),
      h("p", { class: "section-help", text: "Both strategies always apply all required scheduling rules: room fit, instructor availability, no clashes, daily limits, no-gap rules, days on campus, Friday rules, and locked classes." })
    )
  );
}

export function renderOptimizationPage(container) {
  if (!container) return;
  clear(container);
  const intro = h("section", { class: "card" },
    h("div", { class: "card-body" },
      h("div", { class: "gen-intro" },
        h("div", { class: "gen-intro-icon", "aria-hidden": "true", html: iconHtml("cpu", 20) }),
        h("div", null,
          h("h2", { text: "Scheduling Strategy" }),
          h("p", { text: "Choose what the builder should focus on when it builds the timetable. The available strategies come from the server." })
        )
      ),
      h("div", null,
        h("div", { class: "section-heading", text: "Scheduling Strategy" }),
        h("p", { class: "section-help", text: "Select the strategy for the next timetable build. The required scheduling rules stay the same for every strategy." }),
        buildModesSection()
      )
    )
  );
  container.appendChild(
    h("div", { class: "generation-layout" },
      intro,
      h("div", { class: "dashboard-stack" },
        buildCurrentSelectionCard(),
        buildDifferenceCard(),
        buildConstraintsNote()
      )
    )
  );
}
