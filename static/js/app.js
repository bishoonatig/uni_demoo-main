import { h, clear } from "./dom.js";
import { api } from "./api.js";
import { icon } from "./icons.js";
import { state, setGenerationStatus } from "./state.js";
import {
  toast,
  emptyState,
  setTopbarActions,
  updateDbIndicators,
  iconSpan
} from "./ui.js";
import {
  entityDefinitions,
  renderEntityPage,
  refreshAllData,
  focusEntityForm
} from "./entities.js";
import { renderSchedule, renderTimetablePage } from "./schedule.js";
import { renderQualityPage } from "./quality.js";
import { renderGenerationPage, loadOptimizers } from "./generation.js";
import { renderDashboard } from "./dashboard.js";

const ENTITY_PATHS = {
  academic_terms: "academic-terms",
  departments: "departments",
  courses: "courses",
  instructors: "instructors",
  rooms: "rooms",
  student_groups: "student-groups",
  course_offerings: "course-offerings",
  time_slots: "time-slots"
};

const ACADEMIC_ENTITIES = [
  "academic_terms",
  "departments",
  "courses",
  "instructors",
  "rooms",
  "student_groups",
  "course_offerings"
];

const ROUTES = [
  {
    key: "dashboard",
    path: "dashboard",
    title: "Dashboard",
    description: "Overview of academic records, timetable status, and system health.",
    icon: "dashboard",
    section: "Overview"
  },
  ...ACADEMIC_ENTITIES.map((entity) => ({
    key: entity,
    path: ENTITY_PATHS[entity],
    entity,
    title: entityDefinitions[entity].title,
    description: entityDefinitions[entity].description,
    icon: entityDefinitions[entity].icon,
    section: "Academic data"
  })),
  {
    key: "time_slots",
    path: "time-slots",
    entity: "time_slots",
    title: entityDefinitions.time_slots.title,
    description: entityDefinitions.time_slots.description,
    icon: entityDefinitions.time_slots.icon,
    section: "Scheduling"
  },
  {
    key: "timetable",
    path: "timetable",
    title: "Timetable",
    description: "View the saved weekly timetable for a term, group, instructor, or room. Edit, lock, swap, or remove sessions.",
    icon: "calendar-days",
    section: "Scheduling"
  },
  {
    key: "generation",
    path: "generation",
    title: "Generation",
    description: "Build a conflict-free timetable for all academic terms with the selected optimizer.",
    icon: "sparkles",
    section: "Scheduling"
  },
  {
    key: "diagnostics",
    path: "diagnostics",
    title: "Diagnostics & Quality",
    description: "Review the quality assessment, metrics, findings, and limitations for the current timetable.",
    icon: "activity",
    section: "Analysis"
  }
];

const NAV_SECTIONS = ["Overview", "Academic data", "Scheduling", "Analysis"];
const SIDEBAR_STORAGE_KEY = "aast-sidebar-collapsed";

function setupShellIcons() {
  const brand = document.getElementById("brandIcon");
  if (brand) brand.innerHTML = icon("graduation-cap", 20);
  const collapse = document.getElementById("sidebarCollapse");
  if (collapse) collapse.innerHTML = icon("panel-left", 18);
  const mobile = document.getElementById("mobileMenuButton");
  if (mobile) mobile.innerHTML = icon("menu", 20);
}

function renderSidebar() {
  const nav = document.getElementById("sidebarNav");
  if (!nav) return;
  clear(nav);
  NAV_SECTIONS.forEach((section) => {
    const items = ROUTES.filter((route) => route.section === section);
    if (!items.length) return;
    const group = h("div", { class: "nav-group" },
      h("div", { class: "nav-group-label", text: section })
    );
    items.forEach((route) => {
      group.appendChild(
        h(
          "a",
          {
            class: "nav-item",
            href: `#/${route.path}`,
            title: route.title,
            dataset: { routeKey: route.key }
          },
          h("span", { class: "icon", html: icon(route.icon || "info", 18) }),
          h("span", { class: "nav-label", text: route.title })
        )
      );
    });
    nav.appendChild(group);
  });
}

function updateActiveNav(key) {
  document.querySelectorAll(".nav-item").forEach((link) => {
    const isActive = link.dataset.routeKey === key;
    link.classList.toggle("active", isActive);
    if (isActive) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
}

function applyCollapsedState() {
  const shell = document.getElementById("appShell");
  if (shell) shell.classList.toggle("sidebar-collapsed", state.sidebarCollapsed);
  const button = document.getElementById("sidebarCollapse");
  if (button) {
    const label = state.sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar";
    button.setAttribute("aria-label", label);
    button.title = label;
  }
}

function setPageHeader(route) {
  document.title = `${route.title} · AAST Campus Timetable Generator`;
  const title = document.getElementById("pageTitle");
  if (title) title.textContent = route.title;
  const description = document.getElementById("pageDescription");
  if (description) description.textContent = route.description || "";
  const crumbs = document.getElementById("breadcrumbs");
  if (!crumbs) return;
  clear(crumbs);
  const items = [
    h("li", null, h("a", { href: "#/dashboard", text: "AAST Campus" }))
  ];
  if (route.section && route.section !== "Overview") {
    items.push(
      h("li", { "aria-hidden": "true", class: "sep", text: "/" }),
      h("li", null, h("span", { text: route.section }))
    );
  }
  items.push(
    h("li", { "aria-hidden": "true", class: "sep", text: "/" }),
    h("li", null, h("span", { "aria-current": "page", text: route.title }))
  );
  crumbs.appendChild(h("ol", null, items));
}

function buildRouteActions(route) {
  if (state.loadError) return [];
  const actions = [];
  if (route.key === "dashboard") {
    const refreshButton = h(
      "button",
      { type: "button", class: "btn btn-secondary btn-sm", id: "refreshOverviewButton" },
      iconSpan("refresh", 15),
      h("span", { class: "btn-label", text: "Refresh overview" })
    );
    refreshButton.addEventListener("click", refreshOverview);
    actions.push(refreshButton);
  }
  if (route.entity && !entityDefinitions[route.entity].readOnly) {
    const addButton = h(
      "button",
      { type: "button", class: "btn btn-primary btn-sm", id: "addRecordAction" },
      iconSpan("plus", 15),
      h("span", { class: "btn-label", text: `Add ${entityDefinitions[route.entity].singular}` })
    );
    addButton.addEventListener("click", focusEntityForm);
    actions.push(addButton);
  }
  return actions;
}

async function refreshOverview() {
  const button = document.getElementById("refreshOverviewButton");
  if (button) button.disabled = true;
  try {
    await Promise.all([refreshAllData(), api("/api/health")]);
    state.db = { status: "connected", message: "PostgreSQL connected" };
    updateDbIndicators();
    renderCurrentPage();
    toast("success", "Overview refreshed.");
  } catch (error) {
    const detail = error instanceof Error ? error.message : String(error);
    state.db = { status: "error", message: `Database unavailable: ${detail}` };
    updateDbIndicators();
    toast("error", detail);
  } finally {
    const currentButton = document.getElementById("refreshOverviewButton");
    if (currentButton) currentButton.disabled = false;
  }
}

function getRouteFromHash() {
  const path = window.location.hash.replace(/^#\/?/, "").split("?")[0] || "dashboard";
  return ROUTES.find((route) => route.path === path) || ROUTES[0];
}

function buildLoadError() {
  return h(
    "div",
    { class: "card" },
    h("div", { class: "card-body" },
      emptyState({
        iconName: "alert-circle",
        title: "Could not load application data",
        message: state.loadError,
        action: {
          label: "Retry",
          onClick: () => window.location.reload()
        }
      })
    )
  );
}

function renderCurrentPage() {
  const route = getRouteFromHash();
  state.currentPage = route.key;
  if (route.key !== "course_offerings" && state.editingOfferingId !== null) {
    state.editingOfferingId = null;
  }
  updateActiveNav(route.key);
  setPageHeader(route);
  setTopbarActions(buildRouteActions(route));
  const root = document.getElementById("pageRoot");
  if (!root) return;
  if (state.loadError) {
    clear(root);
    root.appendChild(buildLoadError());
    return;
  }
  if (route.key === "dashboard") renderDashboard(root);
  else if (route.entity) renderEntityPage(route.entity, root);
  else if (route.key === "timetable") renderTimetablePage(root);
  else if (route.key === "generation") renderGenerationPage(root);
  else if (route.key === "diagnostics") renderQualityPage(root);
  window.scrollTo({ top: 0, behavior: "auto" });
}

function bindShellEvents() {
  const shell = document.getElementById("appShell");
  const collapseButton = document.getElementById("sidebarCollapse");
  const mobileButton = document.getElementById("mobileMenuButton");
  const backdrop = document.getElementById("sidebarBackdrop");

  if (collapseButton) {
    collapseButton.addEventListener("click", () => {
      state.sidebarCollapsed = !state.sidebarCollapsed;
      try {
        window.localStorage.setItem(SIDEBAR_STORAGE_KEY, state.sidebarCollapsed ? "1" : "0");
      } catch {
        // Ignore storage restrictions.
      }
      applyCollapsedState();
    });
  }

  const openMobile = () => {
    if (!shell || !backdrop || !mobileButton) return;
    shell.classList.add("sidebar-open");
    backdrop.hidden = false;
    mobileButton.setAttribute("aria-expanded", "true");
  };
  const closeMobile = () => {
    if (!shell || !backdrop || !mobileButton) return;
    shell.classList.remove("sidebar-open");
    backdrop.hidden = true;
    mobileButton.setAttribute("aria-expanded", "false");
  };

  if (mobileButton) {
    mobileButton.addEventListener("click", () => {
      if (shell?.classList.contains("sidebar-open")) closeMobile();
      else openMobile();
    });
  }
  if (backdrop) backdrop.addEventListener("click", closeMobile);
  const nav = document.getElementById("sidebarNav");
  if (nav) {
    nav.addEventListener("click", (event) => {
      if (event.target.closest(".nav-item")) closeMobile();
    });
  }
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && shell?.classList.contains("sidebar-open")) closeMobile();
  });
  window.addEventListener("resize", () => {
    if (window.innerWidth > 1024 && shell?.classList.contains("sidebar-open")) closeMobile();
  });
  window.addEventListener("hashchange", () => {
    closeMobile();
    renderCurrentPage();
  });
}

async function bootstrap() {
  setupShellIcons();
  try {
    state.sidebarCollapsed = window.localStorage.getItem(SIDEBAR_STORAGE_KEY) === "1";
  } catch {
    state.sidebarCollapsed = false;
  }
  applyCollapsedState();
  renderSidebar();
  bindShellEvents();
  if (!window.location.hash) {
    window.history.replaceState(null, "", "#/dashboard");
  }
  renderCurrentPage();
  updateDbIndicators();

  try {
    const [, savedSchedule] = await Promise.all([
      refreshAllData(),
      api("/api/schedule"),
      loadOptimizers(),
      api("/api/health")
    ]);
    state.dataReady = true;
    state.db = { status: "connected", message: "PostgreSQL connected" };
    updateDbIndicators();
    if (savedSchedule.sessions.length) {
      if (savedSchedule.is_current) {
        renderSchedule(savedSchedule);
        setGenerationStatus(
          "success",
          `${savedSchedule.scheduled_sessions} saved sessions loaded. Choose a term to view its schedule.`
        );
      } else {
        state.savedStale = true;
        setGenerationStatus(
          "error",
          "The saved timetable predates the current scheduling rules. Generate a new timetable to apply them."
        );
      }
    }
  } catch (error) {
    const detail = error instanceof Error ? error.message : String(error);
    state.loadError = detail;
    state.dataReady = false;
    state.db = { status: "error", message: `Startup failed: ${detail}` };
    setGenerationStatus("error", `Could not load application data: ${detail}`);
    updateDbIndicators();
    toast("error", `Could not load application data: ${detail}`);
  }
  renderCurrentPage();
}

bootstrap();
