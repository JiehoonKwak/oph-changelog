import { courtDates, eventLabel, grouped, humanUrl } from "../data.js";

const SITE = "https://eyechangelog.floaters.dev";
const HIGH_IMPACT = new Set(["practice_or_billing_changing", "notable_update"]);

function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&apos;");
}

function isoDate(d) {
  return d && /^\d{4}-\d{2}-\d{2}$/.test(d) ? `${d}T00:00:00Z` : "2026-01-01T00:00:00Z";
}

export const GET = () => {
  const items = grouped
    .filter((e) => HIGH_IMPACT.has(e.decision_impact ?? "notable_update"))
    .map((event) => {
      const { issued_at, effective_from, corrected_at } = event.lifecycle_dates;
      const court = event.event_type === "court_ruling";
      const published = court ? event.primary.published_at : issued_at;
      const dates = court
        ? courtDates(event.primary)
        : `시행일: ${effective_from} · 공개일: ${issued_at}`;
      return { event, published, updated: corrected_at ?? published, dates };
    })
    .sort((a, b) => b.published.localeCompare(a.published))
    .slice(0, 50);

  const updated = isoDate(items.map((item) => item.updated).sort().at(-1));

  const entries = items.map(({ event: e, published, updated, dates }) => {
    const link = `${SITE}/changelog/#${encodeURIComponent(e.event_id)}`;
    const stage = e.lifecycle_stage ?? "effective_current";
    const impact = e.decision_impact ?? "notable_update";
    const summaryParts = [
      e.before_vs_after_ko || e.summary || e.title,
      dates,
      ...e.files.slice(0, 3).map((f) => `원문: ${humanUrl(f)}`),
    ].filter(Boolean);
    return [
      "  <entry>",
      `    <id>${esc(link)}</id>`,
      `    <title>${esc(`${eventLabel(e)} — ${e.title}`)}</title>`,
      `    <link href="${esc(link)}" rel="alternate" />`,
      `    <published>${esc(isoDate(published))}</published>`,
      `    <updated>${esc(isoDate(updated))}</updated>`,
      `    <category term="${esc(impact)}" />`,
      `    <category term="${esc(stage)}" />`,
      `    <summary type="text">${esc(summaryParts.join("\n"))}</summary>`,
      "  </entry>",
    ].join("\n");
  });

  const xml = [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<feed xmlns="http://www.w3.org/2005/Atom" xml:lang="ko">',
    `  <id>${SITE}/feed.xml</id>`,
    "  <title>Ophthalmology Changelog — 고임팩트 변경 피드</title>",
    "  <subtitle>한국 안과 임상 근거, MFDS 허가, HIRA 급여·심의사례 및 수가 변경 이력</subtitle>",
    `  <link href="${SITE}/feed.xml" rel="self" type="application/atom+xml" />`,
    `  <link href="${SITE}/" rel="alternate" type="text/html" />`,
    "  <author>",
    "    <name>Ophthalmology Changelog</name>",
    `    <uri>${SITE}/</uri>`,
    "  </author>",
    `  <updated>${esc(updated)}</updated>`,
    "  <rights>MIT-No-Claude-1.0 (https://eyechangelog.floaters.dev/license.txt)</rights>",
    ...entries,
    "</feed>",
    "",
  ].join("\n");

  return new Response(xml, {
    headers: { "Content-Type": "application/atom+xml; charset=utf-8" },
  });
};
