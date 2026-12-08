import { escapeHTML as esc, safeHref } from "../paper-format.js";
import { icon } from "./ui.js";

export function sourceLinks(paper) {
  const homepage = safeHref(paper.url);
  const doi = /^10\.\d{4,9}\/\S+$/.test(paper.doi || "")
    ? safeHref("https://doi.org/" + paper.doi.replace(/#/g, "%23").replace(/\?/g, "%3F")) : "";
  const pdf = safeHref(paper.pdf_url);
  const candidates = [];
  if (homepage) candidates.push(["论文主页", homepage]);
  if (pdf) candidates.push(["PDF", pdf]);
  if (doi) candidates.push(["DOI", doi]);
  if (/^[A-Za-z0-9_-]{8,14}$/.test(paper.openreview_id || "")) {
    candidates.push(["OpenReview", safeHref("https://openreview.net/forum?id=" + encodeURIComponent(paper.openreview_id))]);
  }
  const priority = { "论文主页": 0, PDF: 1, OpenReview: 2, DOI: 3 };
  const links = [];
  for (const candidate of candidates) {
    const existing = links.findIndex(([, href]) => href === candidate[1]);
    if (existing < 0) links.push(candidate);
    else if (priority[candidate[0]] > priority[links[existing][0]]) links[existing] = candidate;
  }
  return links;
}

export function externalLink(label, href) {
  return `<a class="ext-link" href="${esc(href)}" target="_blank" rel="noopener noreferrer">${esc(label)}${icon("external", true)}</a>`;
}

export const displayCategoryValue = (value) => String(value).replace(/\s*->\s*/g, " → ");

export function metadata(paper) {
  const values = [paper.track, paper.presentation, paper.topic].filter(Boolean).map(displayCategoryValue);
  return `<span class="venue-tag">${esc(paper.venue)} · ${esc(paper.year)}</span>${values.map((value) => `<span>${esc(value)}</span>`).join("")}`;
}
