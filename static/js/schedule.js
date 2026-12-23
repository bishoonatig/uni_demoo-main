import { h, clear } from "./dom.js";
import { iconHtml } from "./icons.js";
import {
  state,
  getRecord,
  recordLabel,
  formatTime,
  titleCase,
  dayNames,
  scheduleDayOrder,
  setGenerationStatus
} from "./state.js";
import { api } from "./api.js";
import { toast, confirmDialog, openModal, emptyState, badge, iconSpan } from "./ui.js";
import { refreshQualityAssessment, renderQualityPage } from "./quality.js";

let tt = null;

const ACTIVITY_VARIANTS = { lecture: "blue", section: "teal", lab: "purple" };

function populateTermOptions(select) {
  clear(select);
  select.appendChild(h("option", { value: "" }, "Choose a term"));
  (state.data.academic_terms || []).forEach((term) => {
    select.appendChild(h("option", { value: String(term.id), text: term.name }));
  });
}

function fieldBlock(labelText, control, help = null, extraClass = "") {
  return h(
    "div",
    { class: `field ${extraClass}`.trim() },
    h("label", { class: "field-label", for: control.id, text: labelText }),
    control,
    help ? h("span", { class: "field-help", text: help }) : null
  );
}

function scheduleSessionLabel(session) {
  const offering = getRecord("course_offerings", session.offering_id);
  const course = offering && getRecord("courses", offering.course_id);
  return `${course?.code || "Course"} · ${session.activity_type}`;
}

function sessionIsBiweekly(session) {
  return Boolean(session.is_biweekly);
}

function scheduleSessionSlotIds(session) {
  const slotIds = [session.time_slot_id];
  if (!sessionIsBiweekly(session)) return slotIds;
  const slots = state.data.time_slots || [];
  const slot = slots.find((item) => item.id === session.time_slot_id);
  if (!slot) return slotIds;
  const daySlots = slots
    .filter((item) => item.day_of_week === slot.day_of_week)
    .sort((a, b) => a.start_time.localeCompare(b.start_time));
  const slotIndex = daySlots.findIndex((item) => item.id === slot.id);
  if (slotIndex >= 0 && daySlots[slotIndex + 1]) slotIds.push(daySlots[slotIndex + 1].id);
  return slotIds;
}

function getGridPeriods() {
  const slots = state.data.time_slots || [];
  let periods = slots
    .filter((slot) => slot.day_of_week === 1)
    .sort((a, b) => a.start_time.localeCompare(b.start_time));
  if (!periods.length) {
    for (const day of scheduleDayOrder) {
      const daySlots = slots
        .filter((slot) => slot.day_of_week === day)
        .sort((a, b) => a.start_time.localeCompare(b.start_time));
      if (daySlots.length) {
        periods = daySlots;
        break;
      }
    }
  }
  return periods;
}

function termGroupTargets() {
  const latest = state.latestSchedule;
  const groups = (state.data.student_groups || []).filter(
    (group) => group.academic_term_id === latest?.academic_term_id
  );
  const groupsByNumber = new Map();
  groups.forEach((group) => {
    if (!groupsByNumber.has(group.group_number)) {
      groupsByNumber.set(group.group_number, {
        id: group.group_number,
        group_number: group.group_number,
        group_label: group.group_label
      });
    }
  });
  return [...groupsByNumber.values()].sort((a, b) => a.group_number - b.group_number);
}

export function selectedScheduleSessions() {
  const latest = state.latestSchedule;
  if (!latest || !state.scheduleView.target) return [];
  const mode = state.scheduleView.mode;
  let sessions;
  if (mode === "all_groups") {
    sessions = latest.sessions.filter((session) => session.academic_term_id === latest.academic_term_id);
  } else {
    const targetId = Number(state.scheduleView.target);
    if (mode === "group") {
      const groupIds = new Set(
        (state.data.student_groups || [])
          .filter(
            (group) =>
              group.academic_term_id === latest.academic_term_id &&
              group.group_number === targetId
          )
          .map((group) => group.id)
      );
      sessions = latest.sessions.filter(
        (session) =>
          session.academic_term_id === latest.academic_term_id &&
          session.group_ids.some((groupId) => groupIds.has(groupId))
      );
    } else if (mode === "instructor") {
      sessions = latest.sessions.filter((session) => session.instructor_id === targetId);
    } else {
      sessions = latest.sessions.filter(
        (session) => mode === "room" && session.room_id === targetId
      );
    }
  }
  const { courseId, departmentId } = state.scheduleView;
  if (!courseId && !departmentId) return sessions;
  return sessions.filter((session) => {
    const offering = getRecord("course_offerings", session.offering_id);
    if (!offering) return false;
    if (courseId && String(offering.course_id) !== String(courseId)) return false;
    if (departmentId) {
      const course = getRecord("courses", offering.course_id);
      if (!course || String(course.department_id) !== String(departmentId)) return false;
    }
    return true;
  });
}

export function renderTimetablePage(container) {
  tt = null;
  clear(container);
  const latest = state.latestSchedule;
  if (!latest) {
    container.appendChild(
      emptyState({
        iconName: "calendar-days",
        title: "No timetable yet",
        message: "Your classes will appear here. Build a timetable to schedule all terms together.",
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

  if (state.selectedTermId == null) {
    state.selectedTermId = latest.academic_term_id != null
      ? String(latest.academic_term_id)
      : latest.sessions[0]
        ? String(latest.sessions[0].academic_term_id)
        : "";
  }
  latest.academic_term_id = Number(state.selectedTermId);

  const termSelect = h("select", { id: "termSelect" });
  populateTermOptions(termSelect);
  termSelect.value = state.selectedTermId != null ? String(state.selectedTermId) : "";

  const modeSelect = h(
    "select",
    { id: "scheduleMode" },
    h("option", { value: "all_groups" }, "All student groups"),
    h("option", { value: "group" }, "Student group"),
    h("option", { value: "instructor" }, "Instructor"),
    h("option", { value: "room" }, "Room")
  );
  modeSelect.value = state.scheduleView.mode;

  const targetSelect = h("select", { id: "scheduleTarget" });

  const courseSelect = h(
    "select",
    { id: "scheduleCourseFilter" },
    h("option", { value: "" }, "All courses"),
    (state.data.courses || []).map((course) =>
      h("option", { value: String(course.id), text: recordLabel("courses", course) })
    )
  );
  courseSelect.value = state.scheduleView.courseId || "";

  const departmentSelect = h(
    "select",
    { id: "scheduleDepartmentFilter" },
    h("option", { value: "" }, "All departments"),
    (state.data.departments || []).map((department) =>
      h("option", { value: String(department.id), text: department.name })
    )
  );
  departmentSelect.value = state.scheduleView.departmentId || "";

  const downloadButton = h(
    "button",
    { type: "button", id: "downloadScheduleButton", class: "btn btn-secondary" },
    iconSpan("download", 16),
    h("span", { class: "btn-label", text: "Download PNG" })
  );

  const swapSelectionText = h("span", { id: "scheduleSwapSelection", class: "swap-bar-text" });
  const swapTimeCheckbox = h("input", { type: "checkbox", id: "swapTimeCheckbox", checked: true });
  const swapRoomCheckbox = h("input", { type: "checkbox", id: "swapRoomCheckbox", checked: true });
  const swapButton = h("button", { type: "button", id: "swapSessionsButton", class: "btn btn-primary btn-sm", text: "Swap sessions", disabled: true });
  const cancelSwapButton = h("button", { type: "button", id: "cancelSwapButton", class: "btn btn-secondary btn-sm", text: "Cancel" });
  const swapBar = h(
    "div",
    { class: "swap-bar", id: "scheduleSwapControls", hidden: true },
    swapSelectionText,
    h("div", { class: "swap-fields" },
      h("label", { class: "swap-check" }, swapTimeCheckbox, h("span", { text: "Day/time" })),
      h("label", { class: "swap-check" }, swapRoomCheckbox, h("span", { text: "Room" }))
    ),
    h("div", { class: "form-actions-buttons" }, swapButton, cancelSwapButton)
  );

  const controls = h(
    "div",
    { class: "tt-controls" },
    fieldBlock("Academic term", termSelect, null, "tt-term"),
    fieldBlock("View", modeSelect),
    fieldBlock("Show", targetSelect),
    h(
      "div",
      { class: "tt-filter-row" },
      h("div", { class: "tt-filter-label" }, iconSpan("filter", 13), h("span", { text: "Filter by" })),
      fieldBlock("Course", courseSelect),
      fieldBlock("Department", departmentSelect),
      h("div", { class: "tt-download" }, downloadButton)
    )
  );

  const scheduleTitle = h("h2", { class: "tt-title", id: "scheduleTitle" });
  const scheduleMeta = h("span", { class: "tt-meta", id: "scheduleMeta" });
  const warningHost = h("div", { id: "ttWarning" });
  const resultsHost = h("div", { id: "scheduleResults" });

  const toolbarCard = h("section", { class: "card tt-toolbar" }, controls, swapBar);
  const content = h(
    "section",
    null,
    h("div", { class: "tt-title-row" }, scheduleTitle, scheduleMeta),
    warningHost,
    resultsHost,
    h("p", {
      class: "footnote",
      text: "You can edit or remove single classes in the timetable. Changes are saved automatically. Building the timetable again replaces all manual changes."
    })
  );

  container.appendChild(toolbarCard);
  container.appendChild(content);

  tt = {
    root: container,
    toolbarCard,
    termSelect,
    modeSelect,
    targetSelect,
    courseSelect,
    departmentSelect,
    swapBar,
    swapSelectionText,
    swapTime: swapTimeCheckbox,
    swapRoom: swapRoomCheckbox,
    swapButton,
    swapCancel: cancelSwapButton,
    scheduleTitle,
    scheduleMeta,
    warningHost,
    resultsHost
  };

  termSelect.addEventListener("change", () => {
    state.selectedTermId = termSelect.value;
    if (state.latestSchedule) {
      state.latestSchedule.academic_term_id = Number(termSelect.value);
      populateScheduleTargets(true);
    }
  });
  modeSelect.addEventListener("change", () => {
    state.scheduleView.mode = modeSelect.value;
    populateScheduleTargets(false);
  });
  targetSelect.addEventListener("change", () => {
    state.scheduleView.target = targetSelect.value;
    renderScheduleView();
  });
  courseSelect.addEventListener("change", () => {
    state.scheduleView.courseId = courseSelect.value;
    renderScheduleView();
  });
  departmentSelect.addEventListener("change", () => {
    state.scheduleView.departmentId = departmentSelect.value;
    renderScheduleView();
  });
  downloadButton.addEventListener("click", () => downloadScheduleImage());
  swapTimeCheckbox.addEventListener("change", updateSwapControls);
  swapRoomCheckbox.addEventListener("change", updateSwapControls);
  swapButton.addEventListener("click", () => swapSelectedScheduleSessions());
  cancelSwapButton.addEventListener("click", () => {
    state.swapSelection = [];
    updateSwapControls();
    renderScheduleView();
  });

  updateSwapControls();
  populateScheduleTargets(true);
}

function populateScheduleTargets(preserveSelection = true) {
  if (!tt || !tt.root.isConnected || !state.latestSchedule) return;
  const previous = preserveSelection ? (state.scheduleView.target || tt.targetSelect.value) : "";
  const mode = state.scheduleView.mode;
  const targetEntity = mode === "instructor" ? "instructors" : mode === "room" ? "rooms" : "student_groups";
  const targets = mode === "all_groups"
    ? [null]
    : mode === "group"
      ? termGroupTargets()
      : (state.data[targetEntity] || []);

  clear(tt.targetSelect);
  targets.forEach((target) => {
    const option = h(
      "option",
      { value: target ? String(target.id) : "all" },
      target
        ? mode === "group"
          ? `Group ${target.group_label}`
          : recordLabel(targetEntity, target)
        : "All groups"
    );
    tt.targetSelect.appendChild(option);
  });

  let selected = "";
  if (targets.some((target) => target && String(target.id) === String(previous))) {
    selected = String(previous);
  } else if (targets.length) {
    selected = targets[0] ? String(targets[0].id) : "all";
  }
  state.scheduleView.target = selected;
  tt.targetSelect.value = selected;
  tt.targetSelect.disabled = mode === "all_groups";
  renderScheduleView();
}

function showNoTarget() {
  if (!tt) return;
  tt.scheduleTitle.textContent = "No matching schedule";
  tt.scheduleMeta.textContent = "";
  clear(tt.warningHost);
  tt.resultsHost.replaceChildren(
    emptyState({
      iconName: "calendar-days",
      title: "No classes",
      message: "Choose a student group, instructor, or room."
    })
  );
  updateSwapControls();
}

function createProgress(score) {
  const value = Math.max(0, Math.min(100, Number(score) || 0));
  const variant = Number(score) >= 85 ? "good" : Number(score) >= 70 ? "ok" : Number(score) >= 55 ? "mid" : "bad";
  return h("div", { class: "progress-track" },
    h("div", { class: `progress-fill ${variant}`, style: { width: `${value}%` } })
  );
}

export function renderScheduleView() {
  const latest = state.latestSchedule;
  if (!latest || !tt || !tt.root.isConnected) return;
  const mode = state.scheduleView.mode;
  const targetId = Number(state.scheduleView.target);
  let target = null;
  let titleText = "";

  if (mode === "all_groups") {
    const term = getRecord("academic_terms", latest.academic_term_id);
    titleText = `${term?.name || "Academic term"} · All student groups`;
  } else if (mode === "group") {
    target = termGroupTargets().find((group) => group.id === targetId);
    if (!target) {
      showNoTarget();
      return;
    }
    const term = getRecord("academic_terms", latest.academic_term_id);
    titleText = `${term?.name || "Term"} · Group ${target.group_label}`;
  } else if (mode === "room") {
    target = getRecord("rooms", targetId);
    if (!target) {
      showNoTarget();
      return;
    }
    titleText = `${target.name} · All terms`;
  } else {
    target = getRecord("instructors", targetId);
    if (!target) {
      showNoTarget();
      return;
    }
    titleText = target.name;
  }

  tt.scheduleTitle.textContent = titleText;
  const sessions = selectedScheduleSessions();
  tt.scheduleMeta.textContent = `${sessions.length} session${sessions.length === 1 ? "" : "s"} shown`;

  clear(tt.warningHost);
  if (latest.is_current === false) {
    tt.warningHost.appendChild(
      h("div", { class: "alert alert-warning tt-stale" },
        iconSpan("alert-triangle", 16),
        h("span", { text: "This saved timetable uses old scheduling rules. Generate a new timetable to apply the current rules." })
      )
    );
  }

  renderGrid(sessions);
  updateSwapControls();
}

function renderGrid(sessions) {
  if (!tt) return;
  const periods = getGridPeriods();
  if (!periods.length) {
    tt.resultsHost.replaceChildren(
      emptyState({
        iconName: "clock",
        title: "No weekly teaching periods",
        message: "No teaching periods are defined, so the timetable cannot be shown."
      })
    );
    return;
  }
  const roomsById = Object.fromEntries((state.data.rooms || []).map((room) => [room.id, room]));
  const groupsById = Object.fromEntries((state.data.student_groups || []).map((group) => [group.id, group]));
  const sessionsBySlot = new Map();
  sessions.forEach((session) => {
    scheduleSessionSlotIds(session).forEach((slotId) => {
      if (!sessionsBySlot.has(slotId)) sessionsBySlot.set(slotId, []);
      sessionsBySlot.get(slotId).push(session);
    });
  });

  const table = h("table", {
    class: "timetable-table",
    style: { minWidth: `${140 + periods.length * 260}px` }
  });
  const headRow = h("tr", null, h("th", { class: "time-col", scope: "col", text: "Day" }));
  periods.forEach((period, index) => {
    headRow.appendChild(
      h("th", { scope: "col" },
        h("span", { class: "period-name", text: `Period ${index + 1}` }),
        h("span", { class: "period-time", text: `${formatTime(period.start_time)}–${formatTime(period.end_time)}` })
      )
    );
  });
  const thead = h("thead", null, headRow);
  const tbody = h("tbody");
  const timeSlots = state.data.time_slots || [];

  scheduleDayOrder.forEach((day) => {
    const row = h("tr", null,
      h("th", { class: "time-cell", scope: "row" },
        h("span", { class: "period-name", text: dayNames[day - 1] })
      )
    );
    periods.forEach((period) => {
      const slot = timeSlots.find(
        (item) => item.day_of_week === day && item.start_time === period.start_time
      );
      const slotSessions = slot ? sessionsBySlot.get(slot.id) || [] : [];
      const cell = h("td", { class: "tt-cell" });
      slotSessions.forEach((session) => {
        cell.appendChild(createSessionCard(session, roomsById, groupsById));
      });
      row.appendChild(cell);
    });
    tbody.appendChild(row);
  });

  table.append(thead, tbody);
  const wrap = h("div", { class: "timetable-wrap" }, table);
  tt.resultsHost.replaceChildren(wrap);
}

function createSessionCard(session, roomsById, groupsById) {
  const offering = getRecord("course_offerings", session.offering_id);
  const course = offering && getRecord("courses", offering.course_id);
  const type = String(session.activity_type || "").toLowerCase();
  const typeLabel = titleCase(type);
  const term = getRecord("academic_terms", session.academic_term_id);
  const mode = state.scheduleView.mode;
  const selectedForSwap = state.swapSelection.includes(session.session_id);
  const label = scheduleSessionLabel(session);

  const headerItems = [badge(typeLabel, ACTIVITY_VARIANTS[type] || "neutral")];
  if (session.is_online) headerItems.push(badge("Online", "teal"));
  if (sessionIsBiweekly(session)) headerItems.push(badge("Every other week", "neutral"));
  if (session.is_locked) headerItems.push(badge("Locked", "amber", "lock"));

  const roomName = roomsById[session.room_id]?.name || "-";
  const roomLine = session.is_online
    ? `Online${session.room_id ? ` · Room: ${roomName}` : ""}`
    : `Room: ${roomName}`;
  const groupLine = `Groups: ${session.group_ids.map((id) => groupsById[id]?.group_label || "?").join(" + ")}`;

  const editButton = h("button", {
    type: "button",
    class: "btn btn-ghost btn-xs",
    title: "Edit class",
    "aria-label": `Edit ${label}`
  }, iconSpan("pencil", 13), h("span", { text: "Edit" }));
  editButton.addEventListener("click", () => startScheduleSessionEdit(session));

  const removeButton = h("button", {
    type: "button",
    class: "btn btn-ghost btn-xs danger",
    title: session.is_locked ? "Unlock this class before removing it" : "Remove class",
    "aria-label": `Remove ${label}`,
    disabled: Boolean(session.is_locked)
  }, iconSpan("trash", 13), h("span", { text: "Remove" }));
  removeButton.addEventListener("click", () => deleteScheduleSession(session));

  const swapButton = h("button", {
    type: "button",
    class: "btn btn-ghost btn-xs",
    title: session.is_locked ? "Unlock this class before swapping it" : "Select class to swap",
    "aria-label": `${selectedForSwap ? "Unselect" : "Select"} ${label} for swap`,
    disabled: Boolean(session.is_locked) || (state.swapSelection.length === 2 && !selectedForSwap)
  }, iconSpan("swap", 13), h("span", { text: selectedForSwap ? "Selected" : "Swap" }));
  swapButton.addEventListener("click", () => {
    if (!state.swapSelection.includes(session.session_id)) {
      state.swapSelection.push(session.session_id);
    } else {
      state.swapSelection = state.swapSelection.filter((id) => id !== session.session_id);
    }
    updateSwapControls();
    renderScheduleView();
  });

  const lockButton = h("button", {
    type: "button",
    class: "btn btn-ghost btn-xs",
    title: session.is_locked ? "Unlock class" : "Lock class",
    "aria-label": `${session.is_locked ? "Unlock" : "Lock"} class ${label}`
  }, iconSpan(session.is_locked ? "unlock" : "lock", 13), h("span", { text: session.is_locked ? "Unlock" : "Lock" }));
  lockButton.addEventListener("click", () => toggleScheduleSessionLock(session));

  return h(
    "article",
    {
      class: `session-card type-${type}${selectedForSwap ? " swap-selected" : ""}`,
      dataset: { sessionId: String(session.session_id) }
    },
    h("div", { class: "session-head" }, headerItems),
    h("strong", { class: "session-course", text: course ? `${course.code} · ${course.name}` : "Course" }),
    h("div", { class: "session-meta" },
      (mode === "instructor" || mode === "room")
        ? h("span", { class: "session-term", text: `Term: ${term?.name || "Term"}` })
        : null,
      h("span", { class: "session-line", text: `Instructor: ${session.instructor_name || "Not assigned"}` }),
      h("span", { class: "session-line", text: roomLine }),
      h("span", { class: "session-line", text: groupLine })
    ),
    h("div", { class: "session-actions" }, editButton, removeButton, swapButton, lockButton)
  );
}

function updateSwapControls() {
  if (!tt) return;
  tt.swapBar.hidden = state.swapSelection.length === 0;
  const selected = state.swapSelection
    .map((sessionId) => state.latestSchedule?.sessions.find((session) => session.session_id === sessionId))
    .filter(Boolean);
  tt.swapSelectionText.textContent = selected.length
    ? `Selected: ${selected.map(scheduleSessionLabel).join(" ↔ ")}`
    : "";
  const canSwap = selected.length === 2 && (tt.swapTime.checked || tt.swapRoom.checked);
  if (tt.swapButton) tt.swapButton.disabled = !canSwap;
}

function startScheduleSessionEdit(session) {
  if (!state.latestSchedule) return;
  const offering = getRecord("course_offerings", session.offering_id);
  const course = offering && getRecord("courses", offering.course_id);
  const type = String(session.activity_type || "").toLowerCase();

  const instructorSelect = h(
    "select",
    { id: "schedule-edit-instructor" },
    h("option", { value: "" }, "Not assigned"),
    (state.data.instructors || []).map((instructor) =>
      h("option", { value: String(instructor.id), selected: instructor.id === session.instructor_id, text: instructor.name })
    )
  );

  const dayOrder = new Map(scheduleDayOrder.map((day, index) => [day, index]));
  const sortedSlots = [...(state.data.time_slots || [])].sort(
    (a, b) =>
      (dayOrder.get(a.day_of_week) ?? 99) - (dayOrder.get(b.day_of_week) ?? 99) ||
      a.start_time.localeCompare(b.start_time)
  );
  const periodSelect = h(
    "select",
    { id: "schedule-edit-period", required: true, disabled: Boolean(session.is_locked) },
    sortedSlots.map((slot) =>
      h("option", {
        value: String(slot.id),
        selected: slot.id === session.time_slot_id,
        text: `${dayNames[slot.day_of_week - 1]} ${formatTime(slot.start_time)}–${formatTime(slot.end_time)}`
      })
    )
  );

  const roomSelect = h(
    "select",
    { id: "schedule-edit-room" },
    h("option", { value: "" }, "No room"),
    (state.data.rooms || []).map((room) =>
      h("option", {
        value: String(room.id),
        selected: room.id === session.room_id,
        text: `${room.name} · ${room.capacity} · ${room.room_type}`
      })
    )
  );

  const form = h(
    "form",
    { class: "modal-form", novalidate: true },
    fieldBlock("Instructor", instructorSelect, null, "full"),
    fieldBlock(
      "Day and time",
      periodSelect,
      session.is_locked ? "Locked: unlock this class to change its day or time." : null,
      "full"
    ),
    fieldBlock(
      "Room",
      roomSelect,
      session.is_online ? "Online classes cannot use a physical room." : null,
      "full"
    )
  );

  const cancelButton = h("button", { type: "button", class: "btn btn-secondary", text: "Cancel" });
  const saveButton = h("button", { type: "button", class: "btn btn-primary", text: "Save changes" });
  const modal = openModal({
    title: "Edit class",
    subtitle: `${course?.code || "Course"} · ${titleCase(type)}`,
    content: form,
    footer: [cancelButton, saveButton]
  });

  cancelButton.addEventListener("click", () => modal.close());
  saveButton.addEventListener("click", () => form.requestSubmit());

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    modal.clearError();
    saveButton.disabled = true;
    try {
      const updated = await api(`/api/schedule/sessions/${session.session_id}`, {
        method: "PATCH",
        body: JSON.stringify({
          instructor_id: instructorSelect.value ? Number(instructorSelect.value) : null,
          time_slot_id: Number(periodSelect.value),
          room_id: roomSelect.value ? Number(roomSelect.value) : null
        })
      });
      const latest = state.latestSchedule;
      if (latest) {
        const index = latest.sessions.findIndex((item) => item.session_id === updated.session_id);
        if (index !== -1) latest.sessions[index] = updated;
      }
      modal.close();
      toast("success", "Class updated.");
      renderScheduleView();
      await refreshQualityAssessment();
    } catch (error) {
      modal.showError(error.message);
      saveButton.disabled = false;
    }
  });

  window.setTimeout(() => {
    if (modal.dialog.isConnected) instructorSelect.focus();
  }, 0);
}

async function toggleScheduleSessionLock(session) {
  const shouldLock = !session.is_locked;
  const message = shouldLock
    ? "Lock this class to its current room, day, and time? Later timetable builds will keep it in the same place."
    : "Unlock this class? Later timetable builds may move it.";
  const confirmed = await confirmDialog({
    title: shouldLock ? "Lock class" : "Unlock class",
    message,
    confirmLabel: shouldLock ? "Lock class" : "Unlock class",
    danger: !shouldLock
  });
  if (!confirmed) return;
  try {
    const updated = await api(`/api/schedule/sessions/${session.session_id}/lock`, {
      method: shouldLock ? "POST" : "DELETE"
    });
    const latest = state.latestSchedule;
    if (latest) {
      const index = latest.sessions.findIndex((item) => item.session_id === updated.session_id);
      if (index >= 0) latest.sessions[index] = updated;
    }
    toast(
      "success",
      shouldLock
        ? "Class locked. Later builds will keep its room and time."
        : "Class unlocked."
    );
    renderScheduleView();
    await refreshQualityAssessment();
  } catch (error) {
    toast("error", error.message);
  }
}

async function deleteScheduleSession(session) {
  const confirmed = await confirmDialog({
    title: "Remove class",
    message: "Remove this class from the saved timetable? Building the timetable again will restore it.",
    confirmLabel: "Remove",
    danger: true
  });
  if (!confirmed) return;
  try {
    await api(`/api/schedule/sessions/${session.session_id}`, { method: "DELETE" });
    const latest = state.latestSchedule;
    if (latest) {
      latest.sessions = latest.sessions.filter((item) => item.session_id !== session.session_id);
      latest.scheduled_sessions = latest.sessions.length;
    }
    state.swapSelection = state.swapSelection.filter((id) => id !== session.session_id);
    updateSwapControls();
    toast("success", "Class removed from the saved timetable.");
    renderScheduleView();
    await refreshQualityAssessment();
  } catch (error) {
    toast("error", error.message);
  }
}

async function swapSelectedScheduleSessions() {
  if (state.swapSelection.length !== 2 || !state.latestSchedule || !tt) return;
  const button = tt.swapButton;
  if (button) button.disabled = true;
  try {
    const result = await api("/api/schedule/sessions/swap", {
      method: "POST",
      body: JSON.stringify({
        first_session_id: state.swapSelection[0],
        second_session_id: state.swapSelection[1],
        swap_time: tt.swapTime.checked,
        swap_room: tt.swapRoom.checked
      })
    });
    result.sessions.forEach((updated) => {
      const index = state.latestSchedule.sessions.findIndex(
        (session) => session.session_id === updated.session_id
      );
      if (index !== -1) state.latestSchedule.sessions[index] = updated;
    });
    state.swapSelection = [];
    toast("success", "Classes swapped and saved.");
    updateSwapControls();
    renderScheduleView();
    await refreshQualityAssessment();
  } catch (error) {
    toast("error", error.message);
    updateSwapControls();
  }
}

export function renderSchedule(result) {
  state.latestSchedule = result;
  state.swapSelection = [];
  const currentTerm = state.selectedTermId;
  const hasSelectedTerm = result.sessions.some(
    (session) => String(session.academic_term_id) === String(currentTerm)
  );
  if (!hasSelectedTerm && result.sessions.length) {
    state.selectedTermId = String(result.sessions[0].academic_term_id);
  }
  result.academic_term_id = Number(state.selectedTermId);
  if (state.currentPage === "diagnostics") renderQualityPage();
  if (tt && tt.root.isConnected) {
    populateTermOptions(tt.termSelect);
    tt.termSelect.value = state.selectedTermId != null ? String(state.selectedTermId) : "";
    tt.toolbarCard.hidden = false;
    updateSwapControls();
    populateScheduleTargets(false);
  }
}

export function invalidateSchedule(terms) {
  const latest = state.latestSchedule;
  if (
    !latest ||
    !Array.isArray(terms) ||
    !latest.sessions.some((session) => terms.includes(Number(session.academic_term_id)))
  ) {
    return;
  }
  state.latestSchedule = null;
  state.swapSelection = [];
  setGenerationStatus("", "Course offerings changed. Build the timetable again to apply the changes.");
  if (state.currentPage === "diagnostics") renderQualityPage();
  if (tt && tt.root.isConnected) {
    renderTimetablePage(tt.root);
  }
  toast("info", "Course offerings changed. Build the timetable again to apply the changes.");
}

function drawWrappedText(context, value, x, y, maxWidth, lineHeight, maxLines = 3) {
  const words = String(value).split(/\s+/);
  let line = "";
  let lineNumber = 0;
  for (const word of words) {
    const candidate = line ? `${line} ${word}` : word;
    if (context.measureText(candidate).width > maxWidth && line) {
      context.fillText(line, x, y + lineNumber * lineHeight);
      lineNumber += 1;
      line = word;
      if (lineNumber >= maxLines) return;
    } else {
      line = candidate;
    }
  }
  if (line && lineNumber < maxLines) context.fillText(line, x, y + lineNumber * lineHeight);
}

function downloadScheduleImage() {
  if (!state.latestSchedule || !tt || !state.scheduleView.target) return;
  const periods = getGridPeriods();
  if (!periods.length) return;
  const canvas = document.createElement("canvas");
  canvas.width = 1800;
  canvas.height = 1420;
  const context = canvas.getContext("2d");
  context.fillStyle = "#f4f6f9";
  context.fillRect(0, 0, canvas.width, canvas.height);

  const titleText = tt.scheduleTitle?.textContent || "Timetable";
  context.fillStyle = "#0f1b2d";
  context.font = 'bold 32px "Segoe UI", sans-serif';
  context.fillText(titleText, 48, 56);
  context.fillStyle = "#667085";
  context.font = '16px "Segoe UI", sans-serif';
  const mode = state.scheduleView.mode;
  context.fillText(
    mode === "all_groups"
      ? "All student groups timetable"
      : mode === "group"
        ? "Student group timetable"
        : mode === "room"
          ? "Room timetable across all terms"
          : "Instructor timetable across all terms",
    48,
    88
  );

  const margin = 48;
  const left = margin;
  const dayColWidth = 150;
  const top = 130;
  const headerHeight = 52;
  const colWidth = (canvas.width - margin * 2 - dayColWidth) / periods.length;
  const rowHeight = (canvas.height - top - headerHeight - margin) / scheduleDayOrder.length;

  context.fillStyle = "#0f1b2d";
  context.fillRect(left, top, canvas.width - margin * 2, headerHeight);
  context.fillStyle = "#ffffff";
  context.font = 'bold 15px "Segoe UI", sans-serif';
  context.fillText("Day", left + 16, top + 32);
  periods.forEach((period, index) => {
    const x = left + dayColWidth + index * colWidth;
    context.fillText(`Period ${index + 1}`, x + 14, top + 22);
    context.font = '12px "Segoe UI", sans-serif';
    context.fillText(`${formatTime(period.start_time)}–${formatTime(period.end_time)}`, x + 14, top + 40);
    context.font = 'bold 15px "Segoe UI", sans-serif';
  });

  const sessions = selectedScheduleSessions();
  const roomsById = Object.fromEntries((state.data.rooms || []).map((room) => [room.id, room]));
  const groupsById = Object.fromEntries((state.data.student_groups || []).map((group) => [group.id, group]));
  const sessionsBySlot = new Map();
  sessions.forEach((session) => {
    scheduleSessionSlotIds(session).forEach((slotId) => {
      if (!sessionsBySlot.has(slotId)) sessionsBySlot.set(slotId, []);
      sessionsBySlot.get(slotId).push(session);
    });
  });
  const colors = {
    lecture: { fill: "#eff6ff", accent: "#2563eb" },
    section: { fill: "#ecfdf5", accent: "#0e9384" },
    lab: { fill: "#f5f3ff", accent: "#7c3aed" }
  };
  const timeSlots = state.data.time_slots || [];

  scheduleDayOrder.forEach((day, dayIndex) => {
    const y = top + headerHeight + dayIndex * rowHeight;
    context.fillStyle = "#f1f5f9";
    context.fillRect(left, y, dayColWidth, rowHeight);
    context.strokeStyle = "#cbd5e1";
    context.lineWidth = 1;
    context.strokeRect(left, y, dayColWidth, rowHeight);
    context.fillStyle = "#0f1b2d";
    context.font = 'bold 14px "Segoe UI", sans-serif';
    context.fillText(dayNames[day - 1], left + 14, y + 34);

    periods.forEach((period, periodIndex) => {
      const x = left + dayColWidth + periodIndex * colWidth;
      context.fillStyle = periodIndex % 2 ? "#f8fafc" : "#ffffff";
      context.fillRect(x, y, colWidth, rowHeight);
      context.strokeStyle = "#e4e7ec";
      context.lineWidth = 1;
      context.strokeRect(x, y, colWidth, rowHeight);

      const slot = timeSlots.find(
        (item) => item.day_of_week === day && item.start_time === period.start_time
      );
      const cellSessions = slot ? sessionsBySlot.get(slot.id) || [] : [];
      const maxCards = 2;
      const cardH = Math.max(66, Math.floor((rowHeight - 20) / maxCards));
      const cardGap = 6;
      cellSessions.slice(0, maxCards).forEach((session, index) => {
        const type = String(session.activity_type || "").toLowerCase();
        const palette = colors[type] || colors.lecture;
        const cardX = x + 7;
        const cardW = colWidth - 14;
        const cardY = y + 7 + index * (cardH + cardGap);
        const offering = getRecord("course_offerings", session.offering_id);
        const course = offering && getRecord("courses", offering.course_id);
        const term = getRecord("academic_terms", session.academic_term_id);
        const typeLabel = titleCase(type);
        const activityLabel = (mode === "instructor" || mode === "room")
          ? `${typeLabel} · ${term?.name || "Term"}`
          : typeLabel;
        const cadence = sessionIsBiweekly(session) ? " · Every other week" : "";
        context.save();
        context.beginPath();
        context.rect(cardX, cardY, cardW, cardH);
        context.clip();
        context.fillStyle = palette.fill;
        context.fillRect(cardX, cardY, cardW, cardH);
        context.fillStyle = palette.accent;
        context.fillRect(cardX, cardY, 4, cardH);
        context.fillStyle = "#0f1b2d";
        context.font = 'bold 12px "Segoe UI", sans-serif';
        drawWrappedText(
          context,
          course ? `${course.code} · ${course.name}` : "Course",
          cardX + 12,
          cardY + 17,
          cardW - 20,
          12,
          2
        );
        context.fillStyle = "#475467";
        context.font = '11px "Segoe UI", sans-serif';
        drawWrappedText(
          context,
          `${activityLabel}${cadence} · ${session.instructor_name || "Not assigned"}`,
          cardX + 12,
          cardY + 44,
          cardW - 20,
          11,
          1
        );
        const roomLabel = session.is_online
          ? `Online${session.room_id ? ` · ${roomsById[session.room_id]?.name || "-"}` : ""}`
          : roomsById[session.room_id]?.name || "-";
        drawWrappedText(
          context,
          `${roomLabel} · Groups: ${session.group_ids.map((id) => groupsById[id]?.group_label || "?").join(" + ")}`,
          cardX + 12,
          cardY + 60,
          cardW - 20,
          11,
          1
        );
        context.restore();
      });
      if (cellSessions.length > maxCards) {
        context.fillStyle = "#667085";
        context.font = '11px "Segoe UI", sans-serif';
        context.fillText(`+${cellSessions.length - maxCards} more`, x + 14, y + rowHeight - 10);
      }
    });
  });

  const link = document.createElement("a");
  const slug = titleText.replace(/[^a-z0-9_-]+/gi, "_");
  link.download = `${slug || "timetable"}.png`;
  link.href = canvas.toDataURL("image/png");
  document.body.append(link);
  link.click();
  link.remove();
}
