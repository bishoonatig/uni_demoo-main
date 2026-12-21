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

function formatFindingValue(value) {
  if (Array.isArray(value)) return value.map(formatFindingValue).join("; ");
  if (value && typeof value === "object") {
    return Object.entries(value)
      .map(([key, item]) => `${key.replaceAll("_", " ")}: ${formatFindingValue(item)}`)
      .join(", ");
  }
  return String(value);
}

function affectedDetails(affectedItems, label) {
  if (!Array.isArray(affectedItems) || !affectedItems.length) return null;
  return h(
    "details",
    { class: "finding-affected" },
    h("summary", { text: `${label} (${affectedItems.length})` }),
    h(
      "ul",
      null,
      affectedItems.map((item) =>
        h("li", {
          text: Object.entries(item)
            .map(([key, value]) => `${key.replaceAll("_", " ")}: ${formatFindingValue(value)}`)
            .join(" · ")
        })
      )
    )
  );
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

  const bottlenecksCard = buildBottlenecksCard(quality);
  if (bottlenecksCard) page.appendChild(bottlenecksCard);

  const notes = [
    ...METHOD_NOTES,
    ...(quality.assumptions || []),
    ...(quality.diagnostics?.limitations || []),
    ...(quality.diagnostics?.bottlenecks?.limitations || [])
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
          finding.evidence
            ? h("div", { class: "finding-extra", text: `Evidence: ${finding.evidence}` })
            : null,
          finding.potential_overall_points != null
            ? h("div", {
                class: "finding-extra",
                text:
                  `If this metric alone reached 100%, it could add up to ` +
                  `${Number(finding.potential_overall_points).toFixed(1)} points ` +
                  `to the overall score, assuming other metrics stay unchanged. ` +
                  "This is a theoretical estimate, not a guaranteed improvement."
              })
            : null,
          affectedDetails(finding.affected, "Affected groups / courses"),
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

function buildBottlenecksCard(quality) {
  const bottlenecks = quality.diagnostics?.bottlenecks;
  if (!bottlenecks) return null;
  const observed = Array.isArray(bottlenecks.findings) ? bottlenecks.findings : [];
  const items = observed.map((finding) =>
    h(
      "article",
      { class: "finding-card severity-info" },
      h("div", { class: "finding-title-row" },
        h("span", { class: "finding-title", text: finding.title || "Observed timetable factor" }),
        finding.severity ? badge(finding.severity, finding.severity === "high" ? "red" : finding.severity === "medium" ? "amber" : "blue") : null
      ),
      finding.category
        ? h("div", { class: "finding-key", text: [finding.category, finding.related_metric].filter(Boolean).join(" · ") })
        : null,
      ["evidence", "cause", "recommendation"].map((key) =>
        finding[key]
          ? h("p", { class: "finding-extra", text: `${key[0].toUpperCase()}${key.slice(1)}: ${finding[key]}` })
          : null
      ),
      affectedDetails(finding.affected, "Affected groups / sessions")
    )
  );
  const content = h("div", { class: "card-body metric-section" },
    h("h3", { class: "quality-section-title", text: "Specific groups, instructors, and sessions" }),
    h("p", {
      class: "section-help",
      text: "These are observed timetable factors that may make improvement harder; they are evidence to investigate, not proof that one factor alone caused a score."
    }),
    items.length
      ? h("div", { class: "findings-list" }, items)
      : h("div", { class: "quality-callout" },
          h("p", { text: "No specific group, instructor, room, or session bottleneck was identified by the current checks." })
        )
  );
  const flexibility = bottlenecks.flexibility;
  if (flexibility) {
    const blockers = (flexibility.blocker_counts || [])
      .slice(0, 4)
      .map((item) => `${item.label}: ${item.count}`)
      .join(" · ");
    content.appendChild(
      h("div", { class: "quality-callout" },
        h("strong", { text: "Scheduling flexibility" }),
        h("p", {
          text:
            `${Number(flexibility.constrained_sessions || 0)} of ${Number(flexibility.total_sessions || 0)} sessions have at most one checked alternative; ` +
            `average alternatives per session: ${flexibility.average_direct_alternatives ?? 0}.` +
            (blockers ? ` Common blockers: ${blockers}.` : "")
        })
      )
    );
  }
  return h("section", { class: "card" }, content);
}

let bottlenecksLoading = false;

async function loadQualityBottlenecks() {
  const latest = state.latestSchedule;
  const quality = latest?.quality;
  if (!quality || quality.diagnostics?.bottlenecks || bottlenecksLoading) return;
  const needsImprovement = quality.status !== "complete" ||
    (quality.components || []).some(
      (component) =>
        component.status === "incomplete" ||
        (component.score != null && Number(component.score) < 100)
    );
  if (!needsImprovement) return;
  bottlenecksLoading = true;
  try {
    const diagnostics = await api("/api/schedule/quality-diagnostics");
    if (state.latestSchedule !== latest || latest.quality !== quality) return;
    latest.quality.diagnostics = { ...(latest.quality.diagnostics || {}), bottlenecks: diagnostics };
    if (state.currentPage === "diagnostics") renderQualityPage();
  } catch (error) {
    if (state.currentPage === "diagnostics") {
      toast("error", `Detailed timetable analysis failed: ${error.message}`);
    }
  } finally {
    bottlenecksLoading = false;
  }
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
  loadQualityBottlenecks();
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
