/** Progress of slow tasks, which keep running on the server when the page is closed. */

import { api, el, send, t } from "./common.js";

const isActive = (job) => job.status === "waiting" || job.status === "running";

export const activeJob = async (kind) => (await api("jobs")).findLast((job) => job.kind === kind && isActive(job));

/** Poll until the job ends, calling onChange each time. Returns the finished job. */
export async function watch(job, onChange) {
  while (isActive(job)) {
    onChange(job);
    await new Promise((resolve) => setTimeout(resolve, 1000));
    const jobs = await api("jobs").catch(() => null);
    if (!jobs) continue; // the server may be back in a moment
    job = jobs.find((j) => j.id === job.id) || { ...job, status: "failed", message: t("jobLost") };
  }
  return job;
}

export function renderProgress(job) {
  const stop = el("button", { type: "button", className: "plain", textContent: t("stop"), disabled: job.stopping });
  stop.onclick = () => {
    stop.disabled = true;
    send("POST", `jobs/${job.id}/stop`).catch(() => (stop.disabled = false));
  };
  const paper = job.papers ? `${t("paperOf", job.paper, job.papers)} ` : "";
  const text = job.stopping ? t("stopping") : job.stage ? paper + t(`stage_${job.stage}`, job.done, job.total) : t("waiting");
  const bar = el("progress", { max: job.total || 1 });
  if (job.total) bar.value = job.done;
  bar.setAttribute("aria-label", text);
  return el("div", { className: "progress" }, el("p", { role: "status", textContent: text }), bar, stop);
}
