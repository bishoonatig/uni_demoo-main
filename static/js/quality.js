import { h, clear } from "./dom.js";
import { state } from "./state.js";
import { api } from "./api.js";
import { toast, emptyState, badge } from "./ui.js";

const CATEGORY_LABELS = {
  students: "Student Experience",
  instructors: "Instructor Experience",
  university: "University Resource Utilization"
};
const CATEGORY_ORDER = ["students", "instructors", "university"];

const METHOD_NOTES = [
  "Overall score = 33% Student Experience + 33% Instructor Experience + 34% University Resource Utilization.",
  "Metrics are equally weighted inside their stakeholder category. Not-applicable metrics are excluded and the remaining metrics in that category are reweighted.",
  "The overall score is withheld if any stakeholder category is incomplete or has no applicable metric.",
  "Hard constraints are pass/fail requirements and are not traded against quality scores. A high quality score does not prove feasibility or global optimality."
];

function svgEl(tag, attrs = {}) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
  return el;
}

function progressVariant(score) {
  if (score == null) return "";
  const value = Number(score);
  if (value >= 75) return "good";
  if (value >= 50) return "mid";
  return "bad";
}

function progressBar(score) {
  const value = Math.max(0, Math.min(100, Number(score) || 0));
  return h(
    "div",
    { class: "progress-track" },
    h("div", {
      class: `progress-fill ${progressVariant(score)}`,
      style: { width: `${value}%` }
    })
  );
}

function formatPercent(value) {
  return value == null ? "—" : `${Number(value).toFixed(1)}%`;
}

function statusVariant(status) {
  if (status === "complete") return "green";
  if (status === "incomplete") return "amber";
  if (status === "not_applicable") return "neutral";
  return "neutral";
}

function statusBadge(status) {
  return badge(String(status || "unknown").replaceAll("_", " "), statusVariant(status));
}

function buildScoreRing(quality) {
  const score = quality.score_percent;
  const wrap = h("div", { class: "score-ring-wrap" });
  const svg = svgEl("svg", {
    class: "score-ring",
    viewBox: "0 0 132 132",
    width: "132",
    height: "132",
    "aria-hidden": "true"
  });
  svg.appendChild(svgEl("circle", { class: "score-ring-track", cx: "66", cy: "66", r: "52" }));
  if (score != null) {
    const radius = 52;
    const circumference = 2 * Math.PI * radius;
    const clamped = Math.max(0, Math.min(100, Number(score)));
    svg.appendChild(
      svgEl("circle", {
        class: `score-ring-value ${progressVariant(score)}`,
        cx: "66",
        cy: "66",
        r: String(radius),
        "stroke-dasharray": `${(circumference * clamped) / 100} ${circumference}`
      })
    );
  }
  wrap.appendChild(svg);
  wrap.appendChild(
    h("div", { class: "score-ring-center" },
      h("span", { class: "score-ring-number", text: score == null ? "—" : `${Number(score).toFixed(1)}%` }),
      h("span", { class: "score-ring-caption", text: score == null ? "Unavailable" : "Overall score" })
    )
  );
  return wrap;
}

function buildQualityView(quality) {
  const page = h("div", { class: "quality-page" });
  const components = Array.isArray(quality.components) ? quality.components : [];
  const categories = quality.stakeholder_categories || {};
  const weights = quality.stakeholder_weights || {};

  let scoreNote;
  if (quality.score_percent == null) {
    const incompleteCategories = CATEGORY_ORDER.filter((key) => categories[key]?.status !== "complete");
    const hasNotApplicable = incompleteCategories.some((key) => categories[key]?.status === "not_applicable");
    scoreNote = hasNotApplicable
      ? "A stakeholder category has no applicable metric, so the weighted overall score cannot be calculated."
      : "A stakeholder category is incomplete, so the weighted overall score is withheld.";
  } else {
    scoreNote = "All three stakeholder categories have valid scores.";
  }

  const scoreCard = h(
    "div",
    { class: "card quality-score-card" },
    h("span", { class: "eyebrow", text: "Overall quality" }),
    buildScoreRing(quality),
    statusBadge(quality.status),
    h("p", { class: "quality-score-note", text: scoreNote })
  );

  const categoryHost = h("div", { class: "quality-categories" });
  CATEGORY_ORDER.forEach((key) => {
    const category = categories[key] || {};
    let categoryNote;
    if (category.status === "not_applicable") {
      categoryNote = "No applicable metric is available for this category in the current timetable.";
    } else if (category.status === "incomplete") {
      categoryNote = "Required data is missing or invalid; this category cannot be scored reliably.";
    } else if (category.reweighted) {
      categoryNote = "Applicable metrics scored; remaining metrics were reweighted within this category.";
    } else {
      categoryNote = "All metrics in this category were assessed.";
    }
    categoryHost.appendChild(
      h(
        "div",
        { class: "quality-category" },
        h("div", { class: "quality-category-top" },
          h("span", { text: CATEGORY_LABELS[key] || key }),
          statusBadge(category.status)
        ),
        h("strong", { text: category.score == null ? "—" : `${Number(category.score).toFixed(1)}%` }),
        category.score != null ? progressBar(category.score) : null,
        h("span", { class: "quality-category-weight", text: `${weights[key] ?? "—"}% of overall score` }),
        h("span", { class: "quality-category-note", text: categoryNote })
      )
    );
  });

  const overallCard = h(
    "div",
    { class: "card quality-overall-body" },
    h("div", { class: "quality-overall-top" },
      h("div", null,
        h("h2", { class: "quality-overall-title", text: "Timetable quality assessment" }),
        quality.description
          ? h("p", { class: "quality-overall-desc", text: quality.description })
          : null
      ),
      statusBadge(quality.status)
    ),
    categoryHost,
    quality.score_percent == null
      ? buildMissingScoreCallout(categories)
      : null
  );

  page.appendChild(h("div", { class: "quality-overview" }, scoreCard, overallCard));

  const metricGroups = [
    { key: "students", title: "Student Experience" },
    { key: "instructors", title: "Instructor Experience" },
    { key: "university", title: "University Resource Utilization" }
  ];

  metricGroups.forEach((group) => {
    const category = categories[group.key] || {};
    const groupComponents = components.filter((item) => item.category === group.key);
    if (!groupComponents.length) return;
    const section = h(
      "section",
      { class: "card" },
      h("div", { class: "card-body metric-section" },
        h("div", { class: "metric-section-heading" },
          h("h4", { text: group.title }),
          h("span", {
            text: `${weights[group.key] ?? "—"}% stakeholder weight · ${category.status || "unknown"}`
          })
        ),
        h("div", { class: "metric-list" },
          groupComponents.map((component) =>
            h(
              "article",
              { class: "metric-card" },
              h("div", { class: "metric-title-row" },
                h("span", { class: "metric-title", text: component.label || component.key || "Metric" }),
                statusBadge(component.status)
              ),
              h("div", { class: "metric-value", text: formatPercent(component.score) }),
              h("div", { class: "metric-weight", text: `${component.weight ?? "—"}% of category` }),
              component.score != null
                ? h("div", { class: "metric-progress" }, progressBar(component.score))
                : null,
              h("div", {
                class: "metric-explanation",
                text: component.explanation || "No metric explanation was provided."
              })
            )
          )
        )
      )
    );
    page.appendChild(section);
  });

  page.appendChild(buildFindingsCard(quality));

  const notes = [
    ...METHOD_NOTES,
    ...(quality.assumptions || []),
    ...(quality.diagnostics?.limitations || [])
  ].filter((item, index, all) => item && all.indexOf(item) === index);

  page.appendChild(
    h(
      "details",
      { class: "method-card" },
      h("summary", { text: "Scoring methodology, assumptions and limitations" }),
      h("ul", { class: "method-list" }, notes.map((note) => h("li", { text: note })))
    )
  );

  return page;
}

function buildMissingScoreCallout(categories) {
  const unavailable = CATEGORY_ORDER
    .filter((key) => categories[key]?.status !== "complete")
    .map((key) => `${CATEGORY_LABELS[key]} (${categories[key]?.status?.replaceAll("_", " ") || "unknown"})`);
  const callout = h(
    "div",
    { class: "quality-callout" },
    h("strong", { text: "Why is there no overall score?" }),
    h("p", {
      text: `The overall formula is 33% Student Experience + 33% Instructor Experience + 34% University Resource Utilization. Every category must have a valid score. Currently unavailable: ${unavailable.join(", ") || "category data"}. Individual completed categories and metrics are still shown below.`
    })
  );
  return callout;
}

function buildFindingsCard(quality) {
  const findings = quality.diagnostics?.findings || [];
  const list = h("div", { class: "findings-list" });
  if (!findings.length) {
    list.appendChild(
      h(
        "div",
        { class: "quality-callout" },
        h("strong", { text: "No actionable low-score findings" }),
        h("p", {
          text: "No assessed metric is currently below the diagnostic threshold. Not-applicable or incomplete metrics are reported separately and are not treated as low scores."
        })
      )
    );
  } else {
    findings.forEach((finding) => {
      const severity = String(finding.severity || "info").toLowerCase();
      const variant = severity === "critical" ? "red" : severity === "warning" ? "amber" : "blue";
      list.appendChild(
        h(
          "article",
          { class: `finding-card severity-${severity}` },
          h("div", { class: "finding-title-row" },
            h("span", { class: "finding-title", text: finding.title || "Quality finding" }),
            badge(severity, variant)
          ),
          h("div", { class: "finding-score", text: formatPercent(finding.score) }),
          h("div", {
            class: "finding-recommendation",
            text: finding.recommendation || ""
          }),
          finding.key ? h("div", { class: "finding-key", text: `Metric: ${finding.key}` }) : null
        )
      );
    });
  }
  return h(
    "section",
    { class: "card" },
    h("div", { class: "card-body metric-section" },
      h("h3", { class: "quality-section-title", text: "Quality findings" }),
      list
    )
  );
}

export function renderQualityPage(host = document.getElementById("pageRoot")) {
  if (!host) return;
  clear(host);
  const quality = state.latestSchedule?.quality || null;
  if (!quality) {
    host.appendChild(
      emptyState({
        iconName: "activity",
        title: "No quality assessment yet",
        message: "Generate or load a timetable to assess its quality and view backend findings.",
        action: {
          label: "Go to generation",
          onClick: () => {
            window.location.hash = "#/generation";
          }
        }
      })
    );
    return;
  }
  host.appendChild(buildQualityView(quality));
}

export async function refreshQualityAssessment() {
  if (!state.latestSchedule) return;
  try {
    const saved = await api("/api/schedule");
    state.latestSchedule.quality = saved.quality || null;
    if (state.currentPage === "diagnostics") renderQualityPage();
  } catch (error) {
    toast(
      "error",
      `Schedule saved, but quality assessment could not be refreshed: ${error.message}`
    );
  }
}
