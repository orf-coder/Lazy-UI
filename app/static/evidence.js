/** The panel beside the conversation that shows a cited passage and its page. */

import { $, direction, el, library, place, t } from "./common.js";

/** A button that shows the source. It is labelled with the source's number unless given a label. */
export function citation(source, label = "") {
  const button = el("button", { type: "button", className: "cite", textContent: label || source.number });
  button.setAttribute("aria-label", label ? `${source.document_name}, ${label}` : t("showSource", source.number));
  button.onclick = () => openEvidence(source, button);
  return button;
}

let evidenceOpener = null;
let highlightedUrl = null;

function openEvidence(source, opener) {
  closeEvidence();
  evidenceOpener = opener;
  opener.classList.add("active");

  const exists = library.documents.some((d) => d.id === source.document_id);
  const isPdf = source.extension === ".pdf";
  const file = `/api/documents/${source.document_id}/file`;
  $("evidence-title").replaceChildren(
    el("bdi", { textContent: source.document_name }), el("small", { textContent: place(source) }),
  );
  Object.assign($("passage"), { textContent: source.text, ...direction(source.text) });
  $("open-file").hidden = !exists;
  $("open-file").href = isPdf ? `${file}#page=${source.page}` : file;
  $("evidence").hidden = false;
  document.body.classList.add("with-evidence");
  $("evidence-title").focus();
  if (exists && isPdf) showPdf(source, file, opener);
}

/** Show the cited page with the passage highlighted, or without it and say so. */
async function showPdf(source, file, opener) {
  let url = file;
  let notice = "";
  try {
    const response = await fetch(`/api/documents/${source.document_id}/highlight`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ page: source.page, text: source.text }),
    });
    if (!response.ok) throw new Error();
    url = URL.createObjectURL(await response.blob());
  } catch {
    notice = t("notLocated");
  }
  if (evidenceOpener !== opener) {
    if (url !== file) URL.revokeObjectURL(url);
    return; // another citation was opened, or the panel closed, in the meantime
  }
  if (url !== file) highlightedUrl = url;
  $("locate-notice").textContent = notice;
  // A new frame each time: changing only "#page" does not move an open PDF viewer.
  $("viewer").replaceChildren(el("iframe", { src: `${url}#page=${source.page}&navpanes=0`, title: source.document_name }));
}

export function closeEvidence() {
  $("evidence").hidden = true;
  $("viewer").replaceChildren();
  $("locate-notice").textContent = "";
  document.body.classList.remove("with-evidence");
  if (highlightedUrl) URL.revokeObjectURL(highlightedUrl);
  highlightedUrl = null;
  const opener = evidenceOpener;
  evidenceOpener = null;
  opener?.classList.remove("active");
  opener?.focus();
}
