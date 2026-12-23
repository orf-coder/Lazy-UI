/** Whole-paper summaries. */

import { $, api, direction, el, library, place, send, t } from "./common.js";
import { citation, closeEvidence } from "./evidence.js";
import { activeJob, renderProgress, watch } from "./jobs.js";

export const FIELDS = ["question", "method", "data", "results", "limitations"];

const state = { summary: null, job: null, error: "" };
const chosen = () => library.documents.find((d) => d.id === $("summary-document").value);

/** The statements for one heading, each with buttons for the pages it came from. */
export function renderField(field) {
  if (field.state !== "stated") return el("p", { className: "absent", textContent: t(field.state) });
  const points = field.points.map((point) =>
    el("li", direction(point.text), point.text, " ", ...point.sources.map((source) => citation(source, place(source)))),
  );
  return el("ul", { className: "points" }, ...points);
}

function renderSummary(summary) {
  const isPdf = summary.extension === ".pdf";
  const size = t(isPdf ? "pages" : "sections", summary.pages);
  const list = (numbers) => numbers.join(", ");
  return el(
    "article",
    {},
    el("h2", { ...direction(summary.document_name), textContent: summary.document_name }),
    el("p", { className: "note", textContent: t("readAll", summary.passages, size) }),
    summary.unread_pages.length > 0 && el("p", { className: "note error", textContent: t("unreadPages", list(summary.unread_pages)) }),
    summary.empty_pages.length > 0 && el("p", { className: "note error", textContent: t("emptyPages", list(summary.empty_pages)) }),
    summary.removed > 0 && el("p", { className: "note", textContent: t("removedClaims", summary.removed) }),
    ...FIELDS.flatMap((name) => [el("h3", { textContent: t(`field_${name}`) }), renderField(summary.fields[name])]),
    el("p", { className: "note", textContent: t("writtenBy", summary.model) }),
  );
}

export function renderSummaryView() {
  const ready = library.documents.filter((d) => d.status === "ready");
  const current = $("summary-document").value;
  $("summary-document").replaceChildren(...ready.map((d) => el("option", { value: d.id, textContent: d.name })));
  if (ready.some((d) => d.id === current)) $("summary-document").value = current;
  else if (ready.length) loadSummary();
  else state.summary = null;

  const button = $("start-summary");
  button.textContent = t(state.summary ? "summarizeAgain" : "summarize");
  button.disabled = !ready.length || Boolean(state.job);
  const hint = t(ready.length ? "summaryHint" : "noDocuments");
  $("summary").replaceChildren(
    ...[
      state.job && renderProgress(state.job),
      state.error && el("p", { className: "note error", dir: "auto", textContent: state.error }),
      state.summary ? renderSummary(state.summary) : !state.job && el("p", { className: "hint", textContent: hint }),
    ].filter(Boolean),
  );
}

async function loadSummary() {
  closeEvidence();
  const id = $("summary-document").value;
  const language = $("summary-language").value;
  const isCurrent = () => id === $("summary-document").value && language === $("summary-language").value;
  state.error = "";
  try {
    const { summary } = await api(`documents/${id}/summary?language=${language}`);
    if (!isCurrent()) return;
    state.summary = summary;
  } catch (error) {
    if (!isCurrent()) return;
    Object.assign(state, { summary: null, error: error.message });
  }
  renderSummaryView();
}

async function follow(job) {
  const finished = await watch(job, (latest) => {
    state.job = latest;
    renderSummaryView();
  });
  state.job = null;
  await loadSummary();
  if (finished.status === "failed") state.error = finished.message;
  if (finished.status === "stopped") state.error = t("stoppedSummary");
  renderSummaryView();
}

async function start() {
  if (!chosen() || (state.summary && !confirm(t("confirmAgain")))) return;
  $("start-summary").disabled = true;
  try {
    const body = { language: $("summary-language").value, again: Boolean(state.summary) };
    await follow(await send("POST", `documents/${chosen().id}/summary`, body));
  } catch (error) {
    state.error = error.message;
    renderSummaryView();
  }
}

/** After a reload, show a summary that is still being written. */
export async function resumeSummary() {
  const job = await activeJob("summary");
  if (!job || state.job) return;
  $("summary-document").value = job.document_ids[0];
  $("summary-language").value = job.language;
  await follow(job);
}

$("start-summary").onclick = start;
$("summary-document").onchange = loadSummary;
$("summary-language").onchange = loadSummary;
