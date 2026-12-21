import { h, clear } from "./dom.js";
import { api } from "./api.js";
import {
  state,
  getRecord,
  recordLabel,
  formatTime,
  formatDate,
  titleCase,
  dayNames,
  setGenerationStatus
} from "./state.js";
import {
  toast,
  confirmDialog,
  emptyState,
  badge,
  iconSpan,
  skeletonTable,
  setInlineStatus
} from "./ui.js";
import { iconHtml } from "./icons.js";
import { invalidateSchedule, renderScheduleView } from "./schedule.js";

const departmentOptions = () => () =>
  (state.data.departments || []).map((item) => ({ value: String(item.id), label: item.name }));
const termOptions = () => () =>
  (state.data.academic_terms || []).map((item) => ({ value: String(item.id), label: item.name }));
const courseOptions = () => () =>
  (state.data.courses || []).map((item) => ({ value: String(item.id), label: recordLabel("courses", item) }));
const instructorOptions = () => () =>
  (state.data.instructors || []).map((item) => ({ value: String(item.id), label: item.name }));

function instructorToggle(row, attribute, label) {
  const input = h("input", {
    type: "checkbox",
    checked: Boolean(row[attribute]),
    "aria-label": `${label} for ${row.name}`
  });
  input.addEventListener("change", () => handleInstructorToggle(row, attribute, label, input));
  return h("label", { class: "switch switch-sm" }, input, h("span", { class: "switch-track" }));
}

function roomTypeBadge(value) {
  const type = String(value || "");
  const variant = type === "LAB" ? "purple" : type === "SECTION" ? "teal" : "blue";
  return badge(titleCase(type.toLowerCase()), variant);
}

export const entityDefinitions = {
  academic_terms: {
    label: "Academic Terms",
    singular: "academic term",
    icon: "calendar",
    title: "Academic Terms",
    description: "Manage the academic terms used to organize course offerings and timetables.",
    tableTitle: "Academic terms",
    formSubtitle: "Create a term to group offerings and timetables.",
    supportsDeletion: true,
    reverse: true,
    searchPlaceholder: "Search academic terms...",
    emptyIcon: "calendar",
    emptyMessage: "Use the form to add the first academic term.",
    fields: [
      { name: "name", label: "Term name", type: "text", placeholder: "e.g. Fall 2026" },
      { name: "start_date", label: "Start date", type: "date", optional: true },
      { name: "end_date", label: "End date", type: "date", optional: true, help: "Must be on or after the start date." }
    ],
    columns: [
      { label: "Term name", render: (row) => h("span", { class: "cell-strong", text: row.name }) },
      { label: "Start date", render: (row) => formatDate(row.start_date) },
      { label: "End date", render: (row) => formatDate(row.end_date) }
    ],
    filters: []
  },
  departments: {
    label: "Departments",
    singular: "department",
    icon: "building",
    title: "Departments",
    description: "Manage departments that own courses and instructors.",
    tableTitle: "Departments",
    formSubtitle: "Add a department to the academic structure.",
    supportsDeletion: true,
    reverse: true,
    searchPlaceholder: "Search departments...",
    emptyIcon: "building",
    emptyMessage: "Use the form to add the first department.",
    fields: [
      { name: "name", label: "Department name", type: "text", placeholder: "e.g. Computer Science" }
    ],
    columns: [
      { label: "Department name", render: (row) => h("span", { class: "cell-strong", text: row.name }) }
    ],
    filters: []
  },
  courses: {
    label: "Courses",
    singular: "course",
    icon: "book-open",
    title: "Courses",
    description: "Manage the course catalog and assign each course to a department.",
    tableTitle: "Courses",
    formSubtitle: "Create a course and link it to a department.",
    supportsDeletion: true,
    reverse: true,
    searchPlaceholder: "Search courses by code or name...",
    emptyIcon: "book-open",
    emptyMessage: "Use the form to add the first course.",
    fields: [
      { name: "code", label: "Course code", type: "text", placeholder: "e.g. CSE4403" },
      { name: "name", label: "Course name", type: "text", placeholder: "e.g. Agile Software Development" },
      { name: "department_id", label: "Department", ref: "departments" }
    ],
    columns: [
      { label: "Code", render: (row) => h("span", { class: "code-badge", text: row.code }) },
      { label: "Course name", render: (row) => h("span", { class: "cell-strong", text: row.name }) },
      {
        label: "Department",
        render: (row) => recordLabel("departments", getRecord("departments", row.department_id))
      }
    ],
    filters: [
      {
        key: "department",
        label: "Department",
        allLabel: "All departments",
        options: departmentOptions(),
        match: (row, value) => String(row.department_id) === value
      }
    ]
  },
  instructors: {
    label: "Instructors",
    singular: "instructor",
    icon: "users",
    title: "Instructors",
    description: "Manage teaching staff and their availability rules.",
    tableTitle: "Instructors",
    formSubtitle: "Add an instructor and set availability.",
    supportsDeletion: true,
    reverse: true,
    searchPlaceholder: "Search instructors...",
    emptyIcon: "users",
    emptyMessage: "Use the form to add the first instructor.",
    fields: [
      { name: "name", label: "Instructor name", type: "text", placeholder: "Full name" },
      { name: "department_id", label: "Department", ref: "departments", optional: true },
      { name: "part_time", label: "Part-time instructor", type: "checkbox", value: false },
      {
        name: "friday_available",
        label: "Seconded: Friday / Saturday lecture fallback",
        type: "checkbox",
        value: false,
        help: "Seconded instructors can teach offline lectures on Friday, with Saturday as a fallback."
      }
    ],
    columns: [
      { label: "Instructor", render: (row) => h("span", { class: "cell-strong", text: row.name }) },
      {
        label: "Department",
        render: (row) =>
          row.department_id == null
            ? "—"
            : recordLabel("departments", getRecord("departments", row.department_id))
      },
      { label: "Part-time", render: (row) => instructorToggle(row, "part_time", "Part-time") },
      { label: "Seconded / Friday", render: (row) => instructorToggle(row, "friday_available", "Seconded / Friday") }
    ],
    filters: [
      {
        key: "department",
        label: "Department",
        allLabel: "All departments",
        options: departmentOptions(),
        match: (row, value) => String(row.department_id) === value
      },
      {
        key: "role",
        label: "Status",
        allLabel: "All",
        options: () => [
          { value: "part_time", label: "Part-time" },
          { value: "seconded", label: "Seconded / Friday" }
        ],
        match: (row, value) => (value === "part_time" ? Boolean(row.part_time) : Boolean(row.friday_available))
      }
    ]
  },
  rooms: {
    label: "Rooms",
    singular: "room",
    icon: "door",
    title: "Rooms",
    description: "Manage physical rooms, their capacity, and room type.",
    tableTitle: "Rooms",
    formSubtitle: "Add a room to the room inventory.",
    supportsDeletion: true,
    reverse: true,
    searchPlaceholder: "Search rooms...",
    emptyIcon: "door",
    emptyMessage: "Use the form to add the first room.",
    fields: [
      { name: "name", label: "Room name", type: "text", placeholder: "e.g. A-203" },
      { name: "capacity", label: "Capacity", type: "number", min: 1, placeholder: "e.g. 30" },
      {
        name: "room_type",
        label: "Room type",
        type: "select",
        options: [
          { value: "LECTURE", label: "Lecture" },
          { value: "SECTION", label: "Section" },
          { value: "LAB", label: "Lab" }
        ]
      }
    ],
    columns: [
      { label: "Room", render: (row) => h("span", { class: "cell-strong", text: row.name }) },
      { label: "Capacity", render: (row) => String(row.capacity) },
      { label: "Room type", render: (row) => roomTypeBadge(row.room_type) }
    ],
    filters: [
      {
        key: "type",
        label: "Room type",
        allLabel: "All types",
        options: () => [
          { value: "LECTURE", label: "Lecture" },
          { value: "SECTION", label: "Section" },
          { value: "LAB", label: "Lab" }
        ],
        match: (row, value) => String(row.room_type) === value
      }
    ]
  },
  time_slots: {
    label: "Time Slots",
    singular: "time slot",
    icon: "clock",
    title: "Time Slots",
    description: "Weekly teaching periods used by the scheduler.",
    tableTitle: "Weekly timetable periods",
    supportsDeletion: false,
    readOnly: true,
    reverse: false,
    searchPlaceholder: "Search time slots...",
    emptyIcon: "clock",
    emptyMessage: "No weekly time periods are defined.",
    fields: [],
    columns: [
      { label: "Day", render: (row) => dayNames[row.day_of_week - 1] || "—" },
      { label: "Period start", render: (row) => formatTime(row.start_time) },
      { label: "Period end", render: (row) => formatTime(row.end_time) }
    ],
    filters: [
      {
        key: "day",
        label: "Day",
        allLabel: "All days",
        options: () => dayNames.map((name, index) => ({ value: String(index + 1), label: name })),
        match: (row, value) => String(row.day_of_week) === value
      }
    ]
  },
  student_groups: {
    label: "Student Groups",
    singular: "student group",
    icon: "users-round",
    title: "Student Groups",
    description: "Student groups are generated automatically from course offering totals and cannot be edited manually.",
    tableTitle: "Student groups",
    supportsDeletion: false,
    readOnly: true,
    reverse: false,
    searchPlaceholder: "Search student groups by course, term, or group...",
    emptyIcon: "users-round",
    emptyMessage: "Student groups are generated automatically from course offering totals.",
    fields: [],
    columns: [
      { label: "Group", render: (row) => h("span", { class: "code-badge", text: row.group_label }) },
      { label: "Students", render: (row) => String(row.student_count) },
      {
        label: "Course",
        render: (row) => recordLabel("courses", getRecord("courses", row.course_id))
      },
      {
        label: "Term",
        render: (row) => recordLabel("academic_terms", getRecord("academic_terms", row.academic_term_id))
      }
    ],
    filters: [
      {
        key: "term",
        label: "Academic term",
        allLabel: "All terms",
        options: termOptions(),
        match: (row, value) => String(row.academic_term_id) === value
      },
      {
        key: "course",
        label: "Course",
        allLabel: "All courses",
        options: courseOptions(),
        match: (row, value) => String(row.course_id) === value
      }
    ]
  },
  course_offerings: {
    label: "Course Offerings",
    singular: "course offering",
    icon: "layers",
    title: "Course Offerings",
    description: "Assign courses, terms, instructors, and activity types. Student groups are generated from total students.",
    tableTitle: "Course offerings",
    formSubtitle: "Create an offering and its automatically generated groups.",
    supportsDeletion: true,
    supportsEdit: true,
    reverse: true,
    searchPlaceholder: "Search offerings by course, term, or instructor...",
    emptyIcon: "layers",
    emptyMessage: "Use the form to add the first course offering.",
    fields: [
      { name: "course_id", label: "Course", ref: "courses" },
      { name: "total_students", label: "Total students in this course", type: "number", min: 1, placeholder: "e.g. 120" },
      { name: "academic_term_id", label: "Academic term", ref: "academic_terms" },
      {
        name: "instructor_id",
        label: "Instructor (optional)",
        ref: "instructors",
        optional: true,
        help: "Every group gets this course's lecture, section, and lab when those activities are selected. Add the course again for another instructor; if several instructors teach the same activity, generation keeps one of them."
      },
      {
        name: "teaching_types",
        label: "Activities for this course",
        type: "multi-select",
        requiredMessage: "Select at least one teaching type: lecture, section, or lab.",
        options: [
          { value: "lecture", label: "Lecture" },
          { value: "section", label: "Section" },
          { value: "lab", label: "Lab" }
        ]
      },
      {
        name: "lecture_online",
        label: "Lecture is online",
        type: "checkbox",
        value: false,
        help: "Only available when Lecture is selected."
      }
    ],
    columns: [
      {
        label: "Course",
        render: (row) => h("span", { class: "cell-strong", text: recordLabel("courses", getRecord("courses", row.course_id)) })
      },
      {
        label: "Term",
        render: (row) => recordLabel("academic_terms", getRecord("academic_terms", row.academic_term_id))
      },
      {
        label: "Instructor",
        render: (row) =>
          row.instructor_id == null
            ? "Not assigned"
            : recordLabel("instructors", getRecord("instructors", row.instructor_id))
      },
      { label: "Students", render: (row) => String(row.total_students) },
      {
        label: "Activities",
        render: (row) =>
          h("div", { class: "activity-list" },
            (Array.isArray(row.teaching_types) ? row.teaching_types : []).map((type) =>
              badge(titleCase(type), type === "lab" ? "purple" : type === "section" ? "teal" : "blue")
            )
          )
      },
      { label: "Online lectures", render: (row) => (row.lecture_online ? "Yes" : "No") }
    ],
    filters: [
      {
        key: "term",
        label: "Academic term",
        allLabel: "All terms",
        options: termOptions(),
        match: (row, value) => String(row.academic_term_id) === value
      },
      {
        key: "instructor",
        label: "Instructor",
        allLabel: "All instructors",
        options: instructorOptions(),
        match: (row, value) => String(row.instructor_id) === value
      }
    ]
  }
};

let active = null;

function iconButton(name, label, title, className, onClick) {
  return h("button", {
    type: "button",
    class: `icon-btn ${className || ""}`.trim(),
    title,
    "aria-label": label,
    html: iconHtml(name, 16),
    on: { click: onClick }
  });
}

function buildSearchText(entity, row) {
  const parts = [recordLabel(entity, row)];
  Object.values(row).forEach((value) => {
    if (value == null) return;
    if (Array.isArray(value)) parts.push(value.join(" "));
    else if (typeof value === "object") parts.push(JSON.stringify(value));
    else parts.push(String(value));
  });
  const referenceFields = {
    instructors: [["department_id", "departments"]],
    courses: [["department_id", "departments"]],
    student_groups: [["course_id", "courses"], ["academic_term_id", "academic_terms"]],
    course_offerings: [
      ["course_id", "courses"],
      ["academic_term_id", "academic_terms"],
      ["instructor_id", "instructors"]
    ]
  };
  (referenceFields[entity] || []).forEach(([key, target]) => {
    const record = getRecord(target, row[key]);
    if (record) parts.push(recordLabel(target, record));
  });
  return parts.join(" ").toLocaleLowerCase();
}

export function focusEntityForm() {
  const card = document.querySelector(".form-card");
  if (card) card.scrollIntoView({ behavior: "smooth", block: "start" });
  const first = document.querySelector('.form-card input:not([type="checkbox"]):not([type="radio"]), .form-card select');
  if (first) first.focus({ preventScroll: true });
}

export function renderEntityPage(entity, container) {
  const definition = entityDefinitions[entity];
  if (state.editingOfferingId !== null && entity !== "course_offerings") {
    state.editingOfferingId = null;
  }
  clear(container);
  active = {
    entity,
    definition,
    container,
    view: { search: "", filters: {} },
    controls: { filters: {} },
    formStatus: null,
    form: null,
    formCard: null
  };

  const view = active.view;
  const searchInput = h("input", {
    type: "search",
    placeholder: definition.searchPlaceholder || `Search ${definition.label.toLowerCase()}...`,
    "aria-label": definition.searchPlaceholder || `Search ${definition.label.toLowerCase()}`
  });
  searchInput.value = view.search;
  searchInput.addEventListener("input", () => {
    view.search = searchInput.value;
    drawTable();
  });
  const searchBox = h("div", { class: "search-box" }, iconSpan("search", 16), searchInput);
  active.controls.search = searchInput;

  const filterNodes = [];
  (definition.filters || []).forEach((filter) => {
    const select = h(
      "select",
      { id: `filter-${filter.key}`, "aria-label": filter.label },
      h("option", { value: "" }, filter.allLabel || `All ${filter.label.toLowerCase()}`),
      filter.options().map((option) => h("option", { value: option.value, text: option.label }))
    );
    select.addEventListener("change", () => {
      if (select.value) view.filters[filter.key] = select.value;
      else delete view.filters[filter.key];
      drawTable();
    });
    active.controls.filters[filter.key] = select;
    filterNodes.push(
      h("div", { class: "filter-field" },
        h("label", { for: select.id, text: filter.label }),
        select
      )
    );
  });

  const countHost = h("span", { class: "record-count", id: "recordCount" });
  active.countHost = countHost;

  const refreshButton = h(
    "button",
    { type: "button", class: "btn btn-secondary btn-sm", title: `Reload ${definition.label.toLowerCase()}` },
    iconSpan("refresh", 15),
    h("span", { text: "Refresh" })
  );
  refreshButton.addEventListener("click", async () => {
    refreshButton.disabled = true;
    try {
      await refreshEntityData([entity]);
      toast("success", `${definition.label} refreshed.`);
    } catch (error) {
      toast("error", error.message);
    } finally {
      if (refreshButton.isConnected) refreshButton.disabled = false;
    }
  });

  const toolbar = h(
    "div",
    { class: "table-toolbar" },
    searchBox,
    filterNodes.length ? h("div", { class: "filter-group" }, filterNodes) : null,
    h("div", { class: "toolbar-spacer" }),
    countHost,
    refreshButton
  );

  const tableHost = h("div", null);
  active.tableHost = tableHost;
  const tableCard = h("section", { class: "card" }, toolbar, tableHost);

  const layout = h(
    "div",
    { class: `entity-layout${definition.readOnly ? " read-only" : ""}` },
    tableCard
  );

  if (!definition.readOnly) {
    const formHeaderHost = h("div", { class: "form-header" });
    const formBodyHost = h("div");
    const formCard = h("section", { class: "card form-card" }, formHeaderHost, formBodyHost);
    active.formHeaderHost = formHeaderHost;
    active.formBodyHost = formBodyHost;
    active.formCard = formCard;
    drawForm();
    layout.appendChild(formCard);
  }

  container.appendChild(layout);

  if (state.data[entity] === undefined) {
    countHost.textContent = "Loading…";
    tableHost.appendChild(
      h("div", { class: "table-wrap flush" },
        h("div", { class: "table-empty" }, skeletonTable(Math.max(3, (definition.columns || []).length), 5))
      )
    );
    return;
  }
  drawTable();
}

function clearFieldError(wrapper) {
  if (!wrapper) return;
  wrapper.classList.remove("has-error");
  const errorEl = wrapper.querySelector(".field-error");
  if (errorEl) errorEl.textContent = "";
  wrapper.querySelectorAll("input, select").forEach((control) => control.removeAttribute("aria-invalid"));
}

function setFieldError(wrapper, message) {
  if (!wrapper) return null;
  wrapper.classList.add("has-error");
  const errorEl = wrapper.querySelector(".field-error");
  if (errorEl) errorEl.textContent = message;
  const control = wrapper.querySelector('input:not([type="hidden"]), select');
  if (control) control.setAttribute("aria-invalid", "true");
  return control;
}

function wireClear(wrapper, control) {
  const clearError = () => clearFieldError(wrapper);
  control.addEventListener("input", clearError);
  control.addEventListener("change", clearError);
}

function drawTable() {
  if (!active) return;
  const { entity, definition, view, tableHost, countHost } = active;
  if (!tableHost || !tableHost.isConnected) return;
  const allRows = state.data[entity] || [];
  const query = view.search.trim().toLocaleLowerCase();
  const filtered = allRows.filter((row) => {
    if (query && !buildSearchText(entity, row).includes(query)) return false;
    for (const filter of definition.filters || []) {
      const value = view.filters[filter.key];
      if (value && !filter.match(row, value)) return false;
    }
    return true;
  });
  const isFiltered = Boolean(query) || Object.values(view.filters).some(Boolean);
  countHost.textContent = isFiltered
    ? `${filtered.length} of ${allRows.length} record${allRows.length === 1 ? "" : "s"}`
    : `${allRows.length} record${allRows.length === 1 ? "" : "s"}`;

  clear(tableHost);
  if (!allRows.length) {
    tableHost.appendChild(
      h("div", { class: "table-empty" },
        emptyState({
          iconName: definition.emptyIcon || "info",
          title: `No ${definition.label.toLowerCase()} yet`,
          message: definition.emptyMessage || "Records will appear here once available.",
          action: definition.readOnly
            ? null
            : { label: `Add ${definition.singular}`, onClick: focusEntityForm }
        })
      )
    );
    return;
  }
  if (!filtered.length) {
    tableHost.appendChild(
      h("div", { class: "table-empty" },
        emptyState({
          iconName: "search",
          title: "No matching records",
          message: "Adjust your search or filters to see more records.",
          action: {
            label: "Clear filters",
            variant: "secondary",
            onClick: () => {
              view.search = "";
              view.filters = {};
              if (active?.controls.search) active.controls.search.value = "";
              Object.values(active?.controls.filters || {}).forEach((select) => {
                select.value = "";
              });
              drawTable();
            }
          }
        })
      )
    );
    return;
  }

  const visibleRows = definition.reverse ? [...filtered].reverse() : filtered;
  const columns = definition.columns || [];
  const hasActions = Boolean(definition.supportsDeletion);
  const headRow = h("tr");
  columns.forEach((column) => {
    headRow.appendChild(h("th", { scope: "col", class: column.className || "", text: column.label }));
  });
  if (hasActions) headRow.appendChild(h("th", { scope: "col", class: "cell-actions", text: "Actions" }));
  const tbody = h("tbody");

  visibleRows.forEach((row) => {
    const tr = h("tr");
    columns.forEach((column) => {
      const cell = h("td", { class: column.className || "" });
      const content = column.render(row);
      if (content instanceof Node) cell.appendChild(content);
      else cell.textContent = content == null || content === "" ? "—" : String(content);
      tr.appendChild(cell);
    });
    if (hasActions) {
      const actionCell = h("td", { class: "cell-actions" });
      const actions = h("div", { class: "cell-actions-inner" });
      if (definition.supportsEdit) {
        actions.appendChild(
          iconButton(
            "pencil",
            `Edit ${recordLabel(entity, row)}`,
            "Edit course offering",
            "",
            () => startOfferingEdit(row)
          )
        );
      }
      actions.appendChild(
        iconButton(
          "trash",
          `Delete ${recordLabel(entity, row)}`,
          `Delete ${definition.label.toLowerCase()}`,
          "danger",
          (event) => confirmDeleteRecord(entity, row, event.currentTarget)
        )
      );
      actionCell.appendChild(actions);
      tr.appendChild(actionCell);
    }
    tbody.appendChild(tr);
  });

  const table = h("table", { class: "data-table" }, h("thead", null, headRow), tbody);
  tableHost.appendChild(h("div", { class: "table-wrap" }, table));
}

function makeField(field) {
  const wrapper = h("div", { class: "field", dataset: { field: field.name } });
  const id = `field-${field.name}`;
  const isMulti = field.type === "multi-select";
  const isCheckbox = field.type === "checkbox";
  const required = !field.optional && !isCheckbox;
  const label = h(
    "label",
    isMulti ? { class: "field-label" } : { class: "field-label", for: id },
    h("span", { text: field.label }),
    required ? h("span", { class: "required", "aria-hidden": "true", text: "*" }) : null
  );
  const help = field.help ? h("span", { class: "field-help", text: field.help }) : null;
  const error = h("div", { class: "field-error", id: `${field.name}-error`, role: "alert" });

  if (isMulti) {
    const chips = h("div", {
      class: "check-chips",
      id,
      role: "group",
      "aria-label": field.label,
      "aria-required": required ? "true" : null
    });
    (field.options || []).forEach((option) => {
      const input = h("input", {
        type: "checkbox",
        id: `${id}-${option.value}`,
        name: field.name,
        value: option.value
      });
      input.addEventListener("change", () => {
        clearFieldError(wrapper);
        if (active?.entity === "course_offerings" && field.name === "teaching_types") {
          updateLectureOnlineControl(active.form);
        }
      });
      chips.appendChild(
        h("label", { class: "check-chip" }, input, h("span", { text: option.label }))
      );
    });
    wrapper.append(...[label, chips, help, error].filter(Boolean));
    return wrapper;
  }

  if (isCheckbox) {
    wrapper.classList.add("field-checkbox");
    const input = h("input", {
      type: "checkbox",
      id,
      name: field.name,
      checked: Boolean(field.value),
      "aria-describedby": `${field.name}-error`
    });
    wireClear(wrapper, input);
    const switchWrap = h("label", { class: "switch" }, input, h("span", { class: "switch-track" }));
    wrapper.append(...[label, switchWrap, help, error].filter(Boolean));
    return wrapper;
  }

  if (field.ref || field.type === "select") {
    const control = h("select", {
      id,
      name: field.name,
      required,
      "aria-describedby": `${field.name}-error`
    });
    if (field.ref) {
      control.appendChild(
        h("option", { value: "" }, field.name === "instructor_id" ? "Not assigned" : `Choose ${field.label.toLowerCase()}`)
      );
      (state.data[field.ref] || []).forEach((item) => {
        control.appendChild(
          h("option", { value: String(item.id), text: recordLabel(field.ref, item) })
        );
      });
      if (field.ref === "courses" || field.ref === "instructors") {
        const placeholder = field.ref === "courses" ? "Search courses..." : "Search instructors...";
        const search = h("input", {
          type: "search",
          class: "field-search",
          autocomplete: "off",
          placeholder,
          "aria-label": placeholder
        });
        search.addEventListener("input", () => {
          const query = search.value.trim().toLocaleLowerCase();
          Array.from(control.options).forEach((option) => {
            option.hidden = option.value !== "" && !option.textContent.toLocaleLowerCase().includes(query);
          });
        });
        control.addEventListener("change", () => {
          search.value = "";
          Array.from(control.options).forEach((option) => {
            option.hidden = false;
          });
        });
        wireClear(wrapper, control);
        wrapper.append(...[label, search, control, help, error].filter(Boolean));
        return wrapper;
      }
    } else {
      (field.options || []).forEach((option) => {
        control.appendChild(h("option", { value: option.value, text: option.label }));
      });
    }
    wireClear(wrapper, control);
    wrapper.append(...[label, control, help, error].filter(Boolean));
    return wrapper;
  }

  const control = h("input", {
    type: field.type,
    id,
    name: field.name,
    placeholder: field.placeholder || null,
    min: field.min,
    step: field.type === "number" ? 1 : null,
    required,
    "aria-describedby": `${field.name}-error`
  });
  if (field.value !== undefined) control.value = field.value;
  wireClear(wrapper, control);
  wrapper.append(...[label, control, help, error].filter(Boolean));
  return wrapper;
}

function updateLectureOnlineControl(form) {
  if (!active || active.entity !== "course_offerings" || !form) return;
  const online = form.querySelector("#field-lecture_online");
  if (!online) return;
  const lectureSelected = Array.from(form.querySelectorAll('input[name="teaching_types"]:checked')).some(
    (input) => input.value === "lecture"
  );
  online.disabled = !lectureSelected;
  if (!lectureSelected) online.checked = false;
}

function fillFormFromOffering(offering) {
  if (!active || !active.form || !offering) return;
  const definition = active.definition;
  definition.fields.forEach((field) => {
    if (field.type === "multi-select") {
      const selected = Array.isArray(offering.teaching_types) ? offering.teaching_types : [];
      active.form.querySelectorAll(`input[name="${field.name}"]`).forEach((input) => {
        input.checked = selected.includes(input.value);
      });
    } else if (field.type === "checkbox") {
      const control = active.form.querySelector(`#field-${field.name}`);
      if (control) control.checked = Boolean(offering[field.name]);
    } else {
      const control = active.form.querySelector(`#field-${field.name}`);
      if (control) control.value = offering[field.name] == null ? "" : offering[field.name];
    }
  });
  updateLectureOnlineControl(active.form);
}

function startOfferingEdit(offering) {
  if (!active || active.entity !== "course_offerings") return;
  state.editingOfferingId = offering.id;
  drawForm();
  setInlineStatus(active.formStatus, "Editing course offering.", "");
  if (active.formCard) active.formCard.scrollIntoView({ behavior: "smooth", block: "center" });
  const first = active.form?.querySelector('select, input:not([type="checkbox"])');
  if (first) first.focus({ preventScroll: true });
}

function cancelOfferingEdit() {
  state.editingOfferingId = null;
  if (active && active.entity === "course_offerings" && active.formCard) {
    drawForm();
    const first = active.form?.querySelector('select, input:not([type="checkbox"])');
    if (first) first.focus();
  }
}

function drawForm() {
  if (!active || active.definition.readOnly) return;
  const { entity, definition } = active;
  clear(active.formHeaderHost);
  clear(active.formBodyHost);
  let editingOffering = null;
  if (entity === "course_offerings" && state.editingOfferingId !== null) {
    editingOffering = getRecord("course_offerings", state.editingOfferingId);
    if (!editingOffering) state.editingOfferingId = null;
  }
  const editing = Boolean(editingOffering);
  const title = editing ? "Edit course offering" : `Add ${definition.singular}`;
  const subtitle = editing
    ? "Update this offering. Saved timetable for its term will be cleared and must be generated again."
    : definition.formSubtitle;

  active.formHeaderHost.appendChild(
    h("div", { class: "card-header" },
      h("div", null,
        h("h2", { class: "card-title", text: title }),
        subtitle ? h("p", { class: "card-subtitle", text: subtitle }) : null
      )
    )
  );

  const form = h("form", { id: "recordForm", novalidate: true });
  const grid = h("div", { class: "form-grid" }, definition.fields.map((field) => makeField(field)));
  form.appendChild(grid);
  const status = h("span", { class: "status", id: "formStatus", role: "status", "aria-live": "polite" });
  const cancelButton = h("button", {
    type: "button",
    class: "btn btn-secondary",
    id: "cancelEditButton",
    text: "Cancel",
    hidden: !editing
  });
  const submitButton = h("button", {
    type: "submit",
    class: "btn btn-primary",
    id: "submitRecordButton",
    text: editing ? "Save changes" : `Add ${definition.singular}`
  });
  form.appendChild(
    h("div", { class: "form-actions" },
      status,
      h("div", { class: "form-actions-buttons" }, cancelButton, submitButton)
    )
  );

  active.form = form;
  active.formStatus = status;
  active.submitButton = submitButton;
  active.cancelButton = cancelButton;
  active.formBodyHost.appendChild(h("div", { class: "card-body" }, form));

  if (editing) fillFormFromOffering(editingOffering);
  cancelButton.addEventListener("click", cancelOfferingEdit);
  form.addEventListener("submit", (event) => handleFormSubmit(event, form, submitButton));
  updateLectureOnlineControl(form);
}

function validateForm(entity, definition, form) {
  form.querySelectorAll(".field").forEach((wrapper) => clearFieldError(wrapper));
  let firstInvalid = null;
  const mark = (wrapper, message) => {
    const control = setFieldError(wrapper, message);
    if (!firstInvalid) firstInvalid = control;
  };
  definition.fields.forEach((field) => {
    if (field.type === "checkbox") return;
    const wrapper = form.querySelector(`.field[data-field="${field.name}"]`);
    if (!wrapper) return;
    if (field.type === "multi-select") {
      const selected = form.querySelectorAll(`input[name="${field.name}"]:checked`).length;
      if (!selected && !field.optional) {
        mark(wrapper, field.requiredMessage || `Select at least one ${field.label.toLowerCase()}.`);
      }
      return;
    }
    const control = form.querySelector(`#field-${field.name}`);
    if (!control) return;
    const value = control.value;
    if (!field.optional && String(value).trim() === "") {
      mark(
        wrapper,
        field.requiredMessage ||
          (field.ref ? `Choose ${field.label.toLowerCase()}.` : `${field.label} is required.`)
      );
      return;
    }
    if (field.type === "number" && value !== "") {
      const numeric = Number(value);
      if (!Number.isFinite(numeric)) {
        mark(wrapper, `Enter a valid number for ${field.label.toLowerCase()}.`);
      } else if (field.min !== undefined && numeric < field.min) {
        mark(wrapper, `Enter a value of at least ${field.min}.`);
      } else if (!Number.isInteger(numeric)) {
        mark(wrapper, "Enter a whole number.");
      }
    }
  });
  if (entity === "academic_terms") {
    const start = form.querySelector("#field-start_date")?.value;
    const end = form.querySelector("#field-end_date")?.value;
    if (start && end && end < start) {
      const wrapper = form.querySelector('.field[data-field="end_date"]');
      if (wrapper) mark(wrapper, "End date must be on or after the start date.");
    }
  }
  return firstInvalid;
}

function collectValues(definition, form) {
  const values = {};
  definition.fields.forEach((field) => {
    if (field.type === "multi-select") {
      values[field.name] = Array.from(
        form.querySelectorAll(`input[name="${field.name}"]:checked`)
      ).map((input) => input.value);
      return;
    }
    const control = form.querySelector(`#field-${field.name}`);
    if (!control) return;
    if (field.type === "checkbox") {
      values[field.name] = control.checked;
      return;
    }
    if (control.value === "" && field.optional && !field.ref) return;
    if (field.ref && control.value === "") {
      values[field.name] = null;
      return;
    }
    if (field.type === "number" || field.ref) {
      values[field.name] = Number(control.value);
      return;
    }
    values[field.name] = control.value || null;
  });
  return values;
}

async function handleFormSubmit(event, form, submitButton) {
  event.preventDefault();
  if (!active) return;
  const { entity, definition } = active;
  const firstInvalid = validateForm(entity, definition, form);
  if (firstInvalid) {
    setInlineStatus(active.formStatus, "Fix the highlighted fields.", "error");
    if (typeof firstInvalid.focus === "function") firstInvalid.focus();
    return;
  }
  const values = collectValues(definition, form);
  const wasEditing = entity === "course_offerings" && state.editingOfferingId !== null;
  const path = wasEditing
    ? `/api/data/course_offerings/${state.editingOfferingId}`
    : `/api/data/${entity}`;
  submitButton.disabled = true;
  submitButton.textContent = "Saving…";
  try {
    const result = await api(path, {
      method: wasEditing ? "PATCH" : "POST",
      body: JSON.stringify(values)
    });
    if (wasEditing) state.editingOfferingId = null;
    if (wasEditing) {
      await refreshEntityData(["course_offerings", "student_groups"]);
      invalidateSchedule(result.timetable_invalidated_terms || []);
      const derived = result.derived_sessions || {};
      const message = `Offering updated: ${result.group_count} groups; ${derived.lectures || 0} lectures, ${derived.sections || 0} sections, ${derived.labs || 0} labs per week.`;
      setInlineStatus(active?.formStatus, message, "success");
      toast("success", message);
    } else if (entity === "time_slots") {
      state.data.time_slots = result;
      drawForm();
      drawTable();
      const message = `Weekly schedule saved: ${result.length} periods.`;
      setInlineStatus(active?.formStatus, message, "success");
      toast("success", message);
    } else if (entity === "course_offerings") {
      const offeringFields = [
        "id", "course_id", "academic_term_id", "instructor_id",
        "total_students", "weekly_lectures", "weekly_sections",
        "weekly_labs", "has_lab", "lecture_online", "teaching_types"
      ];
      state.data.course_offerings = state.data.course_offerings || [];
      state.data.course_offerings.push(
        Object.fromEntries(offeringFields.map((field) => [field, result[field]]))
      );
      if ((result.groups || []).length) {
        state.data.student_groups = (state.data.student_groups || []).filter(
          (group) =>
            group.course_id !== result.course_id ||
            group.academic_term_id !== result.academic_term_id
        );
      }
      state.data.student_groups = state.data.student_groups || [];
      (result.groups || []).forEach((group) => {
        state.data.student_groups.push({
          ...group,
          course_id: result.course_id,
          academic_term_id: result.academic_term_id
        });
      });
      drawForm();
      drawTable();
      invalidateSchedule(result.timetable_invalidated_terms || []);
      const derived = result.derived_sessions || {};
      const message = `Offering saved: ${result.group_count} groups; ${derived.lectures || 0} lectures, ${derived.sections || 0} sections, ${derived.labs || 0} labs per week.`;
      setInlineStatus(active?.formStatus, message, "success");
      toast("success", message);
    } else {
      state.data[entity] = state.data[entity] || [];
      state.data[entity].push(result);
      drawForm();
      drawTable();
      setInlineStatus(active?.formStatus, "Record added.", "success");
      toast("success", "Record added.");
    }
  } catch (error) {
    setInlineStatus(active?.formStatus, error.message, "error");
    toast("error", error.message);
  } finally {
    if (submitButton.isConnected) {
      submitButton.disabled = false;
      submitButton.textContent = wasEditing ? "Save changes" : `Add ${definition.singular}`;
    }
  }
}

async function confirmDeleteRecord(entity, row, button) {
  const label = recordLabel(entity, row);
  let confirmation = `Delete ${label}?`;
  if (entity === "course_offerings") {
    const course = getRecord("courses", row.course_id);
    confirmation = `Delete ${course?.code || "this course"} offering? The saved timetable for this term will also be cleared and need to be generated again.`;
  }
  const confirmed = await confirmDialog({
    title: entity === "course_offerings" ? "Delete course offering" : "Delete record",
    message: confirmation,
    confirmLabel: "Delete",
    danger: true
  });
  if (!confirmed) return;
  if (button) button.disabled = true;
  try {
    const result = await api(`/api/data/${entity}/${row.id}`, { method: "DELETE" });
    if (entity === "course_offerings" && state.editingOfferingId === row.id) {
      state.editingOfferingId = null;
    }
    state.data[entity] = (state.data[entity] || []).filter((record) => record.id !== row.id);
    if (entity === "course_offerings") {
      await refreshEntityData(["student_groups"]);
    } else if (entity === "academic_terms") {
      await refreshEntityData(["academic_terms"]);
    } else {
      drawForm();
      drawTable();
    }
    invalidateSchedule(result.timetable_invalidated_terms || []);
    const message = `${entity === "course_offerings" ? "Course offering" : label} deleted.`;
    setInlineStatus(active?.formStatus, message, "success");
    toast("success", message);
  } catch (error) {
    setInlineStatus(active?.formStatus, error.message, "error");
    toast("error", error.message);
  } finally {
    if (button && button.isConnected) button.disabled = false;
  }
}

async function handleInstructorToggle(row, attribute, label, checkbox) {
  checkbox.disabled = true;
  try {
    const result = await api(`/api/data/instructors/${row.id}/permissions`, {
      method: "PATCH",
      body: JSON.stringify({ [attribute]: checkbox.checked })
    });
    await refreshEntityData(["instructors"]);
    if (state.latestSchedule) {
      if (result.schedule_outdated) {
        state.latestSchedule.is_current = false;
        const message = "Instructor availability changed. Generate the timetable again to apply the new rules.";
        setGenerationStatus("error", message);
        toast("warning", message);
      }
      renderScheduleView();
    }
    const message = `${row.name}: ${label} updated.`;
    setInlineStatus(active?.formStatus, message, "success");
    toast("success", message);
  } catch (error) {
    checkbox.checked = !checkbox.checked;
    checkbox.disabled = false;
    setInlineStatus(active?.formStatus, error.message, "error");
    toast("error", error.message);
  }
}

export async function refreshEntityData(entities = Object.keys(entityDefinitions)) {
  await Promise.all(
    entities.map(async (entity) => {
      state.data[entity] = await api(`/api/data/${entity}`);
    })
  );
  if (active && active.container.isConnected) {
    drawForm();
    drawTable();
  }
}

export async function refreshAllData() {
  await refreshEntityData(Object.keys(entityDefinitions));
}

