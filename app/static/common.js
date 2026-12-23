import { STRINGS } from "./strings.js";

export const $ = (id) => document.getElementById(id);

export const language = () => (localStorage.getItem("language") === "ur" ? "ur" : "en");
export const setLanguage = (value) => localStorage.setItem("language", value);

export function t(key, ...values) {
  const text = STRINGS[language()][key];
  return typeof text === "function" ? text(...values) : text;
}

/** Fill in every element marked with data-text or data-label. */
export function translatePage() {
  Object.assign(document.documentElement, { lang: language(), dir: language() === "ur" ? "rtl" : "ltr" });
  document.querySelectorAll("[data-text]").forEach((node) => (node.textContent = t(node.dataset.text)));
  document.querySelectorAll("[data-label]").forEach((node) => node.setAttribute("aria-label", t(node.dataset.label)));
  Object.assign($("language"), { textContent: t("switchTo"), lang: language() === "ur" ? "en" : "ur" });
}

/** Build an element. Document and model text is only ever added as text, never as HTML. */
export function el(tag, properties = {}, ...children) {
  const { data, ...rest } = properties;
  const node = Object.assign(document.createElement(tag), rest);
  Object.assign(node.dataset, data);
  node.append(...children.filter((child) => child != null && child !== false));
  return node;
}

/** Direction and font follow the text itself, not the interface language. */
export function direction(text) {
  const urdu = (text.match(/[\u0600-\u06FF]/g) || []).length;
  const latin = (text.match(/[A-Za-z]/g) || []).length;
  const isUrdu = urdu > 0 && urdu / (urdu + latin) >= 0.3;
  return { lang: isUrdu ? "ur" : "en", dir: isUrdu ? "rtl" : "ltr" };
}

export async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(`/api/${path}`, options);
  } catch {
    throw new Error(t("offline"));
  }
  if (response.status === 204) return null;
  const body = await response.json().catch(() => null);
  if (response.ok) return body;
  throw new Error(typeof body?.detail === "string" ? body.detail : t("failedRequest"));
}

/** The documents and which are ticked, shared by every view. */
export const library = { documents: [], selected: new Set() };

export const place = (source) => t(source.extension === ".pdf" ? "page" : "section", source.page);

export const send = (method, path, body = {}) =>
  api(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
