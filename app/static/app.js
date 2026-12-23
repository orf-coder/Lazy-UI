import { $, api, direction, el, language, library, place, setLanguage, t, translatePage } from "./common.js";
import { citation, closeEvidence } from "./evidence.js";
import { renderReviewView, resumeReview } from "./review.js";
import { renderSummaryView, resumeSummary } from "./summary.js";

const state = {
  conversations: [],
  conversationId: "", // empty until the first answer of a new conversation
  thread: [], // { question } while waiting, then { question, result } or { question, error }
};

// Documents

async function loadDocuments() {
  library.documents = await api("documents");
  const ready = new Set(library.documents.filter((d) => d.status === "ready").map((d) => d.id));
  library.selected = new Set([...library.selected].filter((id) => ready.has(id)));
  renderDocuments();
  renderSummaryView();
  clearTimeout(loadDocuments.timer);
  if (library.documents.some((d) => d.status === "indexing")) {
    loadDocuments.timer = setTimeout(() => loadDocuments().catch(() => {}), 1500);
  }
}

function renderDocuments() {
  const rows = library.documents.map((doc) => {
    const size = t(doc.extension === ".pdf" ? "pages" : "sections", doc.pages);
    const status = { ready: size, indexing: t("indexing"), failed: t("failed") }[doc.status];
    const box = el("input", {
      type: "checkbox",
      checked: library.selected.has(doc.id),
      disabled: doc.status !== "ready",
      onchange: () => {
        library.selected[box.checked ? "add" : "delete"](doc.id);
        renderScope();
      },
    });
    const label = el(
      "label",
      { title: doc.name },
      box,
      el("span", {}, el("bdi", { className: "name", textContent: doc.name }), el("small", { textContent: status })),
    );
    const remove = el("button", { type: "button", className: "quiet", textContent: "✕", onclick: () => deleteDocument(doc) });
    remove.setAttribute("aria-label", t("remove", doc.name));
    const note = doc.message && el("p", { className: "note", dir: "auto", textContent: doc.message });
    return el("li", { data: { status: doc.status } }, label, remove, note || null);
  });
  $("documents").replaceChildren(...(rows.length ? rows : [el("li", { className: "hint", textContent: t("noDocuments") })]));
  renderScope();
}

function renderScope() {
  const count = library.selected.size;
  const canCompare = count >= 2 && count <= 4;
  $("scope").textContent = !library.documents.length ? "" : count ? t("scopeSome", count) : t("scopeAll");
  $("compare").disabled = !canCompare;
  renderReviewView();
  if (!canCompare) $("compare").checked = false;
  $("compare-hint").textContent = canCompare ? "" : t("compareHint");
}

async function uploadFiles(files) {
  $("upload-errors").replaceChildren();
  for (const file of files) {
    const progress = el("p", { className: "note", dir: "auto", textContent: t("uploading", file.name) });
    $("upload-errors").append(progress);
    const form = new FormData();
    form.append("file", file);
    try {
      await api("documents", { method: "POST", body: form });
      progress.remove();
    } catch (error) {
      progress.className = "note error";
      progress.replaceChildren(el("bdi", { textContent: file.name }), `: ${error.message}`);
    }
    await loadDocuments().catch(() => {});
  }
}

async function deleteDocument(doc) {
  if (!confirm(t("confirmDocument", doc.name))) return;
  await api(`documents/${doc.id}`, { method: "DELETE" }).catch((error) => alert(error.message));
  await loadDocuments().catch(() => {});
}

// History

async function loadHistory() {
  state.conversations = await api("conversations");
  renderHistory();
}

function renderHistory() {
  const rows = state.conversations.map(({ id, question, turns }) => {
    const open = el("button", { type: "button", className: "past", ...direction(question), textContent: question });
    open.onclick = () => openConversation(id).catch((error) => alert(error.message));
    if (id === state.conversationId) open.setAttribute("aria-current", "true");
    const remove = el("button", { type: "button", className: "quiet", textContent: "✕" });
    remove.setAttribute("aria-label", t("remove", question));
    remove.onclick = async () => {
      if (!confirm(t("confirmConversation", turns))) return;
      await api(`conversations/${id}`, { method: "DELETE" }).catch((error) => alert(error.message));
      if (id === state.conversationId) newConversation();
      await loadHistory().catch(() => {});
    };
    return el("li", {}, open, turns > 1 && el("small", { textContent: turns, title: t("turns", turns) }), remove);
  });
  $("history").replaceChildren(...(rows.length ? rows : [el("li", { className: "hint", textContent: t("noHistory") })]));
}

async function openConversation(id) {
  const entries = await api(`conversations/${id}`);
  setConversation(id, entries.map(({ result }) => ({ question: result.question, result })));
  showView("ask");
  showLibrary(false);
}

function newConversation() {
  setConversation("", []);
  showView("ask");
  showLibrary(false);
  $("question").focus();
}

function setConversation(id, thread) {
  closeEvidence();
  Object.assign(state, { conversationId: id, thread });
  renderThread();
  renderHistory();
}

// Questions and answers

async function ask(event) {
  event.preventDefault();
  const question = $("question").value.trim();
  if (!question || $("send").disabled) return;
  const item = { question };
  const { thread } = state; // the user may open another conversation while this one is answered
  thread.push(item);
  $("question").value = "";
  $("send").disabled = true;
  renderThread();
  try {
    const body = { question, document_ids: [...library.selected], compare: $("compare").checked, reply_language: $("reply-language").value, conversation_id: state.conversationId || null };
    const entry = await api("ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    item.result = entry.result;
    if (state.thread === thread) state.conversationId = entry.result.conversation_id;
    loadHistory().catch(() => {});
  } catch (error) {
    item.error = error.message;
    if (!$("question").value) $("question").value = question;
  } finally {
    $("send").disabled = false;
    renderThread();
  }
}

function renderThread() {
  const items = state.thread.map((item) =>
    el(
      "article",
      {},
      el("h2", { ...direction(item.question), textContent: item.question }),
      item.error
        ? el("p", { className: "note error", dir: "auto", textContent: item.error })
        : item.result
          ? renderAnswer(item.result)
          : el("p", { className: "working", textContent: t("working") }),
    ),
  );
  const empty = el("div", { className: "empty" }, el("h2", { textContent: t("emptyTitle") }), el("p", { textContent: t("emptyBody") }));
  $("thread").replaceChildren(...(items.length ? items : [empty]));
  $("new-conversation").hidden = !items.length;
  $("question").placeholder = t(items.length ? "followUpPlaceholder" : "placeholder");
  items.at(-1)?.scrollIntoView({ block: "start" });
}

function renderAnswer(result) {
  const paragraphs = result.answer.split(/\n+/).filter(Boolean).map((text) => {
    const parts = text.split(/(\[\d+\])/).map((part) => {
      const source = /^\[\d+\]$/.test(part) && result.sources[Number(part.slice(1, -1)) - 1];
      return source ? citation(source) : part;
    });
    return el("p", direction(text), ...parts);
  });
  const missing = (result.without_evidence || []).map(
    (id) => result.sources.find((s) => s.document_id === id)?.document_name,
  ).filter(Boolean);
  const shown = result.found && !result.uncited ? result.sources.filter((s) => s.cited) : result.sources;

  return el(
    "div",
    { className: result.found ? "answer" : "answer missing" },
    ...paragraphs,
    result.standalone && result.standalone !== result.question &&
      el("p", { className: "note" }, `${t("understoodAs")} `, el("bdi", { ...direction(result.standalone), textContent: result.standalone })),
    result.searched_as && result.searched_as !== (result.standalone || result.question) &&
      el("p", { className: "note" }, `${t("searchedAs")} `, el("bdi", { ...direction(result.searched_as), textContent: result.searched_as })),
    result.cut_off && el("p", { className: "note error", textContent: t("cutOff") }),
    result.uncited && el("p", { className: "note error", textContent: t("uncited") }),
    result.found && missing.length > 0 &&
      el("p", { className: "note" }, `${t("withoutEvidence")} `, el("bdi", { textContent: missing.join(", ") })),
    shown.length > 0 &&
      el(
        "details",
        { open: result.found && !result.uncited },
        el("summary", { textContent: t(result.found && !result.uncited ? "sources" : "closest") }),
        el("ol", {}, ...shown.map((source) =>
          el("li", {}, citation(source), el("bdi", { textContent: source.document_name }), el("small", { textContent: place(source) })),
        )),
      ),
  );
}

// Interface

const showLibrary = (open) => document.body.classList.toggle("library-open", open);

function renderInterface() {
  translatePage();
  renderDocuments();
  renderHistory();
  renderThread();
  renderSummaryView();
}

/** Switch between asking, summaries and the review table. */
function showView(name) {
  closeEvidence();
  for (const button of $("views").children) button.setAttribute("aria-pressed", button.dataset.view === name);
  for (const view of document.querySelectorAll(".view")) view.hidden = view.id !== `view-${name}`;
}

$("views").onclick = (event) => event.target.dataset.view && showView(event.target.dataset.view);
$("language").onclick = () => {
  setLanguage(language() === "ur" ? "en" : "ur");
  closeEvidence();
  renderInterface();
};
$("files").onchange = async (event) => {
  const files = [...event.target.files];
  event.target.value = "";
  await uploadFiles(files);
};
$("upload").ondragover = (event) => event.preventDefault();
$("upload").ondrop = (event) => {
  event.preventDefault();
  uploadFiles([...event.dataTransfer.files]);
};
$("new-conversation").onclick = newConversation;
$("ask").onsubmit = ask;
$("question").onkeydown = (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) ask(event);
};
$("close-evidence").onclick = closeEvidence;
$("open-library").onclick = () => showLibrary(true);
$("close-library").onclick = () => showLibrary(false);
document.onkeydown = (event) => {
  if (event.key !== "Escape") return;
  if (!$("evidence").hidden) closeEvidence();
  else showLibrary(false);
};

renderInterface();
Promise.all([
  loadDocuments().then(resumeSummary),
  loadHistory(),
  resumeReview(),
]).catch((error) => $("upload-errors").replaceChildren(el("p", { className: "note error", textContent: error.message })));
