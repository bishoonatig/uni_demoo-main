import { h, clear, mount } from "./dom.js";
import { icon } from "./icons.js";
import { state } from "./state.js";

let modalSequence = 0;

export function iconSpan(name, size = 18) {
  return h("span", { class: "icon", html: icon(name, size) });
}

export function badge(label, variant = "neutral", iconName = null) {
  return h(
    "span",
    { class: `badge badge-${variant}` },
    iconName ? iconSpan(iconName, 12) : null,
    h("span", { text: label })
  );
}

export function setInlineStatus(element, message, kind = "") {
  if (!element) return;
  element.textContent = message || "";
  element.className = `status ${kind || ""}`.trim();
}

export function toast(kind, message) {
  const root = document.getElementById("toastRoot");
  if (!root) return;
  const variants = {
    success: { iconName: "check-circle", label: "Success" },
    error: { iconName: "alert-circle", label: "Error" },
    warning: { iconName: "alert-triangle", label: "Warning" },
    info: { iconName: "info", label: "Information" }
  };
  const config = variants[kind] || variants.info;
  const node = h(
    "div",
    {
      class: `toast toast-${kind || "info"}`,
      role: kind === "error" ? "alert" : "status"
    },
    h("span", { class: "toast-icon", "aria-hidden": "true", html: icon(config.iconName, 18) }),
    h("div", { class: "toast-body" },
      h("span", { class: "toast-title", text: config.label }),
      h("span", { class: "toast-message", text: message || "" })
    ),
    h("button", {
      type: "button",
      class: "toast-close",
      "aria-label": "Dismiss notification",
      html: icon("x", 14),
      on: { click: () => removeToast(node) }
    })
  );
  root.appendChild(node);
  const timer = window.setTimeout(() => removeToast(node), kind === "error" ? 6500 : 4500);
  node.addEventListener("mouseenter", () => window.clearTimeout(timer), { once: true });
}

function removeToast(node) {
  if (!node.isConnected) return;
  node.classList.add("toast-leaving");
  window.setTimeout(() => node.remove(), 180);
}

function syncModalScrollLock() {
  const root = document.getElementById("modalRoot");
  const hasModal = Boolean(root && root.childElementCount > 0);
  document.body.classList.toggle("modal-open", hasModal);
}

function trapFocus(dialog, event) {
  if (event.key !== "Tab") return;
  const focusable = Array.from(
    dialog.querySelectorAll(
      'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'
    )
  ).filter((el) => el.offsetParent !== null);
  if (!focusable.length) {
    event.preventDefault();
    dialog.focus();
    return;
  }
  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}

export function openModal({ title, subtitle = "", content, footer = null }) {
  const root = document.getElementById("modalRoot");
  const previousFocus = document.activeElement;
  const id = `modal-title-${++modalSequence}`;
  const errorHost = h("div", { class: "form-error modal-error", role: "alert", hidden: true });

  const closeButton = h("button", {
    type: "button",
    class: "icon-btn modal-close",
    "aria-label": "Close dialog",
    html: icon("x", 18)
  });

  const dialog = h(
    "div",
    { class: "modal", role: "dialog", "aria-modal": "true", "aria-labelledby": id, tabindex: "-1" },
    h("div", { class: "modal-header" },
      h("div", null,
        h("h2", { id, class: "modal-title", text: title }),
        subtitle ? h("p", { class: "modal-subtitle", text: subtitle }) : null
      ),
      closeButton
    ),
    h("div", { class: "modal-body" }, content),
    errorHost,
    footer ? h("div", { class: "modal-footer" }, footer) : null
  );

  const overlay = h("div", { class: "modal-overlay" }, dialog);

  let closed = false;
  const close = () => {
    if (closed) return;
    closed = true;
    overlay.remove();
    document.removeEventListener("keydown", onKeyDown, true);
    syncModalScrollLock();
    if (previousFocus && typeof previousFocus.focus === "function" && previousFocus.isConnected) {
      previousFocus.focus();
    }
  };

  const onKeyDown = (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      close();
      return;
    }
    trapFocus(dialog, event);
  };

  closeButton.addEventListener("click", close);
  overlay.addEventListener("mousedown", (event) => {
    if (event.target === overlay) close();
  });
  document.addEventListener("keydown", onKeyDown, true);

  root.appendChild(overlay);
  syncModalScrollLock();

  return {
    overlay,
    dialog,
    close,
    showError(message) {
      errorHost.textContent = message || "";
      errorHost.hidden = !message;
    },
    clearError() {
      errorHost.textContent = "";
      errorHost.hidden = true;
    }
  };
}

export function confirmDialog({
  title,
  message,
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  danger = false
}) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      modal.close();
      resolve(value);
    };
    const cancelButton = h("button", {
      type: "button",
      class: "btn btn-secondary",
      text: cancelLabel
    });
    const confirmButton = h("button", {
      type: "button",
      class: `btn ${danger ? "btn-danger" : "btn-primary"}`,
      text: confirmLabel
    });

    const modal = openModal({
      title,
      content: h("p", { class: "modal-message", text: message }),
      footer: [cancelButton, confirmButton]
    });

    cancelButton.addEventListener("click", () => finish(false));
    confirmButton.addEventListener("click", () => finish(true));

    // Escape, the close button or a backdrop click remove the overlay.
    const observer = new MutationObserver(() => {
      if (!modal.overlay.isConnected) {
        observer.disconnect();
        if (!settled) {
          settled = true;
          resolve(false);
        }
      }
    });
    observer.observe(document.getElementById("modalRoot"), { childList: true });

    window.setTimeout(() => {
      if (cancelButton.isConnected) cancelButton.focus();
      else if (confirmButton.isConnected) confirmButton.focus();
    }, 0);
  });
}

export function emptyState({ iconName = "info", title, message = "", action = null }) {
  return h(
    "div",
    { class: "empty-state" },
    h("div", { class: "empty-icon", "aria-hidden": "true", html: icon(iconName, 24) }),
    h("h3", { class: "empty-title", text: title }),
    message ? h("p", { class: "empty-message", text: message }) : null,
    action
      ? h("button", {
          type: "button",
          class: `btn ${action.variant === "secondary" ? "btn-secondary" : "btn-primary"}`,
          text: action.label,
          on: { click: action.onClick }
        })
      : null
  );
}

export function skeletonTable(columns = 4, rows = 5) {
  const rowNodes = [];
  for (let r = 0; r < rows; r += 1) {
    const cells = [];
    for (let c = 0; c < columns; c += 1) {
      cells.push(
        h("div", { class: "skeleton-row-cell" },
          h("div", { class: "skeleton", style: { width: `${55 + ((r + c) * 13) % 38}%` } })
        )
      );
    }
    rowNodes.push(h("div", { class: "skeleton-row" }, cells));
  }
  return h("div", { class: "skeleton-table", "aria-hidden": "true" }, rowNodes);
}

export function setTopbarActions(nodes) {
  const host = document.getElementById("topbarActions");
  if (!host) return;
  clear(host);
  const list = Array.isArray(nodes) ? nodes : [nodes];
  list.filter(Boolean).forEach((node) => host.appendChild(node));
}

export function updateDbIndicators() {
  const pill = document.getElementById("dbPill");
  const sidebar = document.getElementById("sidebarDb");
  const { status, message } = state.db;
  const renderInto = (el, compact) => {
    if (!el) return;
    el.className = `${compact ? "sidebar-db" : "db-pill"} status-${status || "checking"}`;
    el.title = message || "";
    mount(
      el,
      h("span", { class: "db-dot", "aria-hidden": "true" }),
      h("span", { class: "db-text", text: message || "" })
    );
  };
  renderInto(pill, false);
  renderInto(sidebar, true);
}
