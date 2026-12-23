/** Literature review table for the ticked papers. */

import { $, api, direction, el, library, send, t } from "./common.js";
import { closeEvidence } from "./evidence.js";
import { activeJob, renderProgress, watch } from "./jobs.js";
import { FIELDS, renderField } from "./summary.js";

const COLUMNS = FIELDS.slice(1);
const state = { reviews: [], shown: "", job: null, error: "" };

function renderTable({ language, rows }) {
  const head = ["paper", ...COLUMNS.map((name) => `field_${name}`)].map((key) => el("th", { scope: "col", textContent: t(key) }));
  const body = rows.map((row) => {
    const gaps = [...row.empty_pages, ...row.unread_pages].sort((a, b) => a - b).join(", ");
    return el(
      "tr",
      {},
      el(
        "th",
        { scope: "row" },
        el("span", { ...direction(row.document_name), textContent: row.document_name }),
        gaps && el("p", { className: "note error", textContent: t("notCovered", gaps) }),
      ),
      ...COLUMNS.map((name) => el("td", {}, renderField(row.cells[name]))),
    );
  });
  return el(
    "div",
    { className: "table", tabIndex: 0, dir: language === "ur" ? "rtl" : "ltr" },
    el("table", {}, el("thead", {}, el("tr", {}, ...head)), el("tbody", {}, ...body)),
  );
}

function renderActions(record) {
  const file = (format, key) => el("a", { href: `/api/reviews/${record.id}/export/${format}`, download: "", textContent: t(key) });
  const remove = el("button", { type: "button", className: "quiet", textContent: t("deleteTable") });
  remove.onclick = async () => {
    if (!confirm(t("confirmTable"))) return;
    await api(`reviews/${record.id}`, { method: "DELETE" }).catch((error) => alert(error.message));
    await loadReviews();
  };
  return el("div", { className: "exports" }, file("docx", "exportWord"), file("csv", "exportCsv"), remove);
}

function title(record) {
  const date = new Date(record.created_at).toLocaleString(document.documentElement.lang, { dateStyle: "medium", timeStyle: "short" });
  return `${t("papers", record.data.rows.length)} · ${date}`;
}

export function renderReviewView() {
  const count = library.selected.size;
  const canStart = count >= 2 && count <= 20;
  $("start-review").textContent = t("makeTable", count);
  $("start-review").disabled = !canStart || Boolean(state.job);
  $("review-hint").textContent = canStart ? "" : t("tableHint");
  $("saved-reviews").hidden = !state.reviews.length;
  $("saved-review").replaceChildren(...state.reviews.map((r) => el("option", { value: r.id, textContent: title(r) })));
  const record = state.reviews.find((r) => r.id === state.shown) || state.reviews[0];
  if (record) $("saved-review").value = record.id;
  $("review").replaceChildren(
    ...[
      state.job && renderProgress(state.job),
      state.error && el("p", { className: "note error", dir: "auto", textContent: state.error }),
      record && renderActions(record),
      record ? renderTable(record.data) : !state.job && el("p", { className: "hint", textContent: t("tableIntro") }),
    ].filter(Boolean),
  );
}

async function loadReviews(shown = "") {
  closeEvidence();
  state.reviews = await api("reviews");
  state.shown = shown;
  renderReviewView();
}

async function follow(job) {
  state.error = "";
  const finished = await watch(job, (latest) => {
    state.job = latest;
    renderReviewView();
  });
  state.job = null;
  if (finished.status === "failed") state.error = finished.message;
  if (finished.status === "stopped") state.error = t("stoppedTable");
  await loadReviews(finished.result_id);
}

$("start-review").onclick = async () => {
  $("start-review").disabled = true;
  try {
    await follow(await send("POST", "reviews", { document_ids: [...library.selected], language: $("review-language").value }));
  } catch (error) {
    state.error = error.message;
    renderReviewView();
  }
};
$("saved-review").onchange = () => {
  closeEvidence();
  state.shown = $("saved-review").value;
  renderReviewView();
};

/** Load saved tables and, after a reload, show one that is still being made. */
export async function resumeReview() {
  await loadReviews();
  const job = await activeJob("review");
  if (job && !state.job) await follow(job);
}
