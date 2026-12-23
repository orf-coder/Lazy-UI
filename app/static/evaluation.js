import { $, api, direction, el, language, send, setLanguage, t, translatePage } from "./common.js";

const MODES = ["vector", "hybrid", "hybrid_rerank"];
const TYPES = ["english", "urdu", "roman", "cross", "unanswerable"];
const FORMS = ["typed", "urdu", "english"];
const SCORES = ["hit_rate", "hit_first", "faithful", "correct", "refused", "language"];
const state = { runs: [], cases: [], documents: [], shown: null, editing: null };

const share = (score) => (score?.total ? score.count / score.total : null);
const percent = (value) => `${Math.round(value * 100)}%`;
const seconds = (value) => (value < 0.1 ? `${Math.round(value * 1000)} ms` : `${value.toFixed(value < 1 ? 2 : 1)} s`);
const run = () => state.runs.find((r) => r.id === state.shown);

// Charts: one small bar chart per measure. Every row is named, so colour never carries meaning alone.

function barChart(title, note, rows, maximum = 1) {
  const visible = rows.filter((row) => row.value != null);
  if (!visible.length) return null;
  return el(
    "figure",
    {},
    el("figcaption", {}, el("strong", { textContent: title }), note && el("small", { textContent: note })),
    ...visible.map((row) => {
      const bar = el("span", { className: "bar", data: { series: row.series } });
      bar.style.inlineSize = `${maximum ? (row.value / maximum) * 100 : 0}%`;
      const line = el(
        "div",
        { className: "row", tabIndex: 0 },
        el("span", { className: "label", textContent: row.name }),
        el("span", { className: "track" }, bar),
        el("span", { className: "value", textContent: row.text }),
      );
      line.setAttribute("aria-label", `${row.name}: ${row.text}. ${row.detail}`);
      line.onpointerenter = line.onfocus = () => showTooltip(line, row);
      line.onpointerleave = line.onblur = () => ($("tooltip").hidden = true);
      return line;
    }),
  );
}

function showTooltip(line, row) {
  const tooltip = $("tooltip");
  tooltip.replaceChildren(el("strong", { textContent: row.text }), ` ${row.name}`, el("br"), row.detail);
  tooltip.hidden = false;
  const box = line.getBoundingClientRect();
  tooltip.style.top = `${window.scrollY + box.top - tooltip.offsetHeight - 6}px`;
  tooltip.style.left = `${Math.max(8, Math.min(box.left + box.width / 3, innerWidth - tooltip.offsetWidth - 8))}px`;
}

const scoreRow = (name, series, score) => {
  const value = share(score);
  return { name, series, value, text: value == null ? "" : percent(value), detail: value == null ? "" : t("ofTotal", score.count, score.total) };
};
const timeRow = (name, series, scores) => ({
  name, series, value: scores?.median_seconds, text: scores ? seconds(scores.median_seconds) : "",
  detail: scores ? t("slowest", seconds(scores.slowest_seconds)) : "",
});

function renderResults() {
  const data = run()?.data;
  if (!data?.modes || !Object.keys(data.modes).length) {
    const message = data?.message || (state.runs.length ? t("noResults") : t("noRuns"));
    $("results").replaceChildren(el("p", { className: "hint", textContent: message }));
    renderFailures();
    return;
  }
  const modes = MODES.filter((mode) => data.modes[mode]);
  const slowest = Math.max(...modes.map((mode) => data.modes[mode].median_seconds));
  const scoreCharts = SCORES.map((score) =>
    barChart(t(score), t(`${score}_note`), modes.map((mode) => scoreRow(t(mode), mode, data.modes[mode][score]))),
  );
  const time = barChart(
    t("time"), t(data.with_answers ? "time_note" : "time_retrieval_note"), modes.map((mode) => timeRow(t(mode), mode, data.modes[mode])), slowest,
  );
  const types = TYPES.map((type) =>
    barChart(t(`type_${type}`), "", modes.map((mode) => scoreRow(t(mode), mode, data.modes[mode].by_type[type]))),
  );
  const forms = FORMS.filter((form) => data.roman_forms[form]);
  const romanCharts = forms.length ? [
    ...["hit_rate", "hit_first"].map((score) =>
      barChart(t(score), "", forms.map((form) => scoreRow(t(`form_${form}`), "single", data.roman_forms[form][score])))),
    barChart(t("searchTime"), "", forms.map((form) => timeRow(t(`form_${form}`), "single", data.roman_forms[form])),
      Math.max(...forms.map((form) => data.roman_forms[form].median_seconds))),
  ] : [];

  const block = (title, hint, charts) => {
    const drawn = charts.filter(Boolean);
    return drawn.length > 0 && el("section", {}, el("h2", { textContent: title }), hint && el("p", { className: "hint", textContent: hint }), el("div", { className: "charts" }, ...drawn));
  };
  const { settings } = data;
  $("results").replaceChildren(...[
    el("p", { className: "hint" }, t("runSummary", data.question_count, settings.passages_kept), " ",
      el("bdi", { textContent: `${settings.answer_model} · ${settings.embedding_model} · ${settings.reranker_model}` })),
    data.with_answers && el("p", { className: "note", textContent: settings.judge_model === settings.answer_model ? t("selfJudged", settings.judge_model) : t("judgedBy", settings.judge_model) }),
    data.message && el("p", { className: "note error", textContent: data.message }),
    data.skipped.length > 0 && el("p", { className: "note error", textContent: t("skipped", data.skipped.length) }),
    block(t("compareModes"), t("smallSample"), [...scoreCharts, time]),
    block(t("byType"), "", types),
    block(t("romanTitle"), t("romanHint", t(`form_${settings.roman_query}`)), romanCharts),
    numbersTable(data, modes, forms),
  ].filter(Boolean));
  renderFailures();
}

function numbersTable(data, modes, forms) {
  const cell = (score) => (share(score) == null ? "–" : `${percent(share(score))} (${score.count}/${score.total})`);
  const row = (name, scores) => el("tr", {},
    el("th", { scope: "row", textContent: name }),
    ...SCORES.map((score) => el("td", { textContent: cell(scores[score]) })),
    el("td", { textContent: scores.mrr ?? "–" }),
    el("td", { textContent: seconds(scores.median_seconds) }),
    el("td", { textContent: seconds(scores.slowest_seconds) }));
  const headings = [...SCORES.map((score) => t(score)), "MRR", t("medianTime"), t("slowestTime")];
  return el("details", {}, el("summary", { textContent: t("allNumbers") }), el("div", { className: "scroll" }, el("table", {},
    el("thead", {}, el("tr", {}, el("td"), ...headings.map((heading) => el("th", { scope: "col", textContent: heading })))),
    el("tbody", {}, ...modes.map((mode) => row(t(mode), data.modes[mode])),
      ...forms.map((form) => row(`${t("type_roman")}: ${t(`form_${form}`)}`, data.roman_forms[form]))))));
}

function renderFailures() {
  const failures = run()?.data.failures || [];
  $("failures-section").hidden = !run()?.data.modes;
  const count = (mode) => failures.filter((failure) => failure.mode === mode).length;
  const chosen = $("failure-mode").value || MODES.at(-1);
  $("failure-mode").replaceChildren(...MODES.map((mode) => el("option", { value: mode, selected: mode === chosen, textContent: `${t(mode)} (${count(mode)})` })));
  const field = (label, text) => text && el("p", {}, el("small", { textContent: label }), el("span", { ...direction(text), textContent: text }));
  const rows = failures.filter((failure) => failure.mode === chosen).map((failure) =>
    el("li", {},
      el("details", {},
        el("summary", {}, el("span", { ...direction(failure.question), textContent: failure.question }),
          ...failure.reasons.map((reason) => el("span", { className: "reason", textContent: t(`reason_${reason}`) }))),
        field(t("expectedAnswer"), failure.answer),
        field(t("expectedPassage"), failure.evidence && `${failure.document}: ${failure.evidence}`),
        field(t("given"), failure.reply),
        failure.unsupported?.length > 0 && field(t("unsupportedSentences"), failure.unsupported.join("\n")),
        failure.searched_as !== failure.question && field(t("searchedAs"), failure.searched_as))));
  $("failures").replaceChildren(...(rows.length ? rows : [el("li", { className: "hint", textContent: t("noFailures") })]));
}

// Runs

async function loadRuns(showNewest = false) {
  state.runs = await api("evaluation/runs");
  if (showNewest || !run()) state.shown = state.runs[0]?.id ?? null;
  renderRuns();
  renderResults();
  clearTimeout(loadRuns.timer);
  if (state.runs.some((r) => r.data.status === "running")) loadRuns.timer = setTimeout(() => attempt(() => loadRuns()), 1500);
}

function renderRuns() {
  const active = state.runs.find((r) => r.data.status === "running");
  $("start").disabled = Boolean(active);
  $("progress").hidden = !active;
  if (active) {
    Object.assign($("progress-bar"), { max: active.data.total || 1, value: active.data.done });
    $("progress-text").textContent = t("progress", active.data.done, active.data.total);
    $("stop").onclick = () => attempt(() => send("POST", `evaluation/runs/${active.id}/stop`));
  }
  $("picker").hidden = $("delete-run").hidden = !state.runs.length;
  $("runs").replaceChildren(...state.runs.map((r) => {
    const date = new Date(r.created_at).toLocaleString(language() === "ur" ? "ur-PK" : "en-GB", { dateStyle: "medium", timeStyle: "short" });
    return el("option", { value: r.id, selected: r.id === state.shown, textContent: `${date} · ${t(`status_${r.data.status}`)}` });
  }));
}

// Test set

async function loadCases() {
  [state.cases, state.documents] = await Promise.all([api("evaluation/cases"), api("documents")]);
  renderCases();
  clearTimeout(loadCases.timer);
  if (state.documents.some((d) => d.status === "indexing")) loadCases.timer = setTimeout(() => attempt(loadCases), 1500);
}

function renderCases() {
  const rows = state.cases.map((item) => {
    const edit = el("button", { type: "button", className: "quiet", textContent: t("edit"), onclick: () => openEditor(item) });
    const remove = el("button", { type: "button", className: "quiet", textContent: "✕" });
    edit.setAttribute("aria-label", `${t("edit")}: ${item.question}`);
    remove.setAttribute("aria-label", t("remove", item.question));
    remove.onclick = () => confirm(t("confirmCase")) && attempt(async () => {
      await api(`evaluation/cases/${item.id}`, { method: "DELETE" });
      await loadCases();
    });
    return el("li", {},
      el("div", {}, el("p", { ...direction(item.question), textContent: item.question }),
        el("small", {}, t(`type_${item.type}`), item.document && " · ", item.document && el("bdi", { textContent: item.document })),
        item.problem && el("p", { className: "note error", textContent: t(item.problem) })),
      edit, remove);
  });
  $("cases").replaceChildren(...(rows.length ? rows : [el("li", { className: "hint", textContent: t("noCases") })]));
}

function openEditor(item) {
  const form = $("case-form").elements;
  state.editing = item?.id ?? null;
  $("editor-error").textContent = "";
  form.type.replaceChildren(...TYPES.map((type) => el("option", { value: type, textContent: t(`type_${type}`) })));
  const names = [...new Set([...state.documents.filter((d) => d.status === "ready").map((d) => d.name), ...(item?.document ? [item.document] : [])])];
  form.document.replaceChildren(...names.map((name) => el("option", { value: name, textContent: name })));
  for (const name of ["question", "evidence", "answer"]) form[name].value = item?.[name] ?? "";
  form.type.value = item?.type ?? "english";
  if (item?.document) form.document.value = item.document;
  form.type.onchange();
  $("editor").showModal();
}

$("case-form").elements.type.onchange = () => {
  $("expected").hidden = $("case-form").elements.type.value === "unanswerable";
};

$("case-form").onsubmit = async (event) => {
  event.preventDefault();
  const form = $("case-form").elements;
  const body = Object.fromEntries(["type", "question", "document", "evidence", "answer"].map((name) => [name, form[name].value]));
  try {
    const saved = await send(state.editing ? "PUT" : "POST", `evaluation/cases${state.editing ? `/${state.editing}` : ""}`, body);
    state.editing = saved.id;
    await loadCases();
    if (saved.problem) $("editor-error").textContent = `${t("savedWithProblem")} ${t(saved.problem)}`;
    else $("editor").close();
  } catch (error) {
    $("editor-error").textContent = error.message;
  }
};

// Page

async function attempt(action) {
  try {
    await action();
    $("error").textContent = "";
  } catch (error) {
    $("error").textContent = error.message;
  }
}

function renderPage() {
  translatePage();
  document.title = `${t("evaluation")} – Lazy UI`;
  renderRuns();
  renderResults();
  renderCases();
}

$("language").onclick = () => {
  setLanguage(language() === "ur" ? "en" : "ur");
  renderPage();
};
$("start").onclick = () => attempt(async () => {
  await send("POST", "evaluation/runs", { with_answers: $("with-answers").checked });
  await loadRuns(true);
});
$("runs").onchange = (event) => {
  state.shown = event.target.value;
  renderResults();
};
$("delete-run").onclick = () => confirm(t("confirmRun")) && attempt(async () => {
  await api(`evaluation/runs/${state.shown}`, { method: "DELETE" });
  await loadRuns();
});
$("failure-mode").onchange = renderFailures;
$("add-case").onclick = () => openEditor(null);
$("cancel").onclick = () => $("editor").close();
$("add-samples").onclick = () => confirm(t("confirmSamples")) && attempt(async () => {
  await send("POST", "evaluation/samples");
  await loadCases();
});

renderPage();
attempt(async () => {
  await Promise.all([loadRuns(), loadCases()]);
});
