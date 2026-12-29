import { readFileSync } from "node:fs";
export const read = (file) => readFileSync("../" + file, "utf8");
export const data = JSON.parse(read("build/web/reference.json"));
export const {
  topics,
  entities,
  events,
  artifacts,
  evidence,
  assertions,
  sources,
} = data;
export const fees = JSON.parse(read("build/web/fees.json"));
export const labels = {
  retina: "망막",
  cataract_refractive: "백내장과 굴절",
  glaucoma: "녹내장",
  cornea_external: "각막과 외안부",
  pediatric_strabismus: "소아안과와 사시",
  oculoplastics_orbit: "안성형과 안와",
  neuro_oph: "신경안과",
  uveitis: "포도막염",
  oncology_trauma: "안종양과 외상",
};
export const eventTypes = {
  administrative_prenotice: "행정예고",
  hira_drug_committee: "약제급여평가위원회",
  mohw_health_policy_committee: "건강보험정책심의위원회",
  hira_fee_material: "심평원 수가 자료",
  rare_disease_copay: "희귀질환 산정특례",
  fss_indemnity_dispute: "금감원 실손보험 분쟁",
  kmedi_dispute: "의료분쟁조정중재원 분쟁",
  kca_dispute: "한국소비자원 분쟁",
  fda_ema_regulatory: "해외 규제 정보",
  mohw_notice: "보건복지부 고시",
  hira_case_review: "심평원 심의사례",
  hira_guideline: "심평원 기준",
  mfds_approval: "식약처 허가",
  mfds_safety: "안전 정보",
  neca_hta: "의료기술평가",
  observational_study: "관찰 연구",
  pivotal_trial: "임상 연구",
  court_ruling: "판결",
  guideline_update: "진료지침",
  law_revision: "법령 개정",
};
export const rights = {
  copyright_exempt_kr_law: "저작권법 제7조",
  kogl_1: "공공누리 제1유형",
  kogl_4_link_only: "공공누리 제4유형",
  proprietary_metadata_only: "서지 정보와 사실만 제공",
  cc_by: "CC BY",
  cc0: "CC0",
};
export const eventLabel = (e) =>
  e.notice_number
    ? "고시 제" + e.notice_number + "호"
    : eventTypes[e.event_type] + " " + e.lifecycle_dates.issued_at;
export const grouped = Object.values(events)
  .map((e) => {
    const files = Object.values(artifacts).filter(
      (a) => a.event_id === e.event_id,
    );
    const items = Object.values(evidence).filter(
      (item) => artifacts[item.artifact_id].event_id === e.event_id,
    );
    const ids = [...new Set(items.flatMap((i) => i.entity_ids))];
    const summary = Object.values(assertions)
      .filter(
        (a) =>
          a.status === "verified" &&
          items.some((i) => i.evidence_id === a.supporting_evidence_ids[0]),
      )
      .sort(
        (a, b) =>
          Number(
            evidence[b.supporting_evidence_ids[0]].change_kind ===
              "substantive_change",
          ) -
          Number(
            evidence[a.supporting_evidence_ids[0]].change_kind ===
              "substantive_change",
          ),
      )[0]?.summary_ko;
    return { ...e, files, items, ids, summary, title: e.title_ko };
  })
  .sort((a, b) =>
    b.lifecycle_dates.issued_at.localeCompare(a.lifecycle_dates.issued_at),
  );
export function keyword(ids) {
  return [
    ...new Set(
      ids.flatMap((i) => [i, ...Object.values(entities[i].names).flat()]),
    ),
  ].join(" ");
}
export const time = (s) =>
  new Intl.DateTimeFormat("sv-SE", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "Asia/Seoul",
  }).format(new Date(s));

export const fileFor = (id) => artifacts[evidence[id].artifact_id];
export const sourcesFor = (a) => [
  ...new Set([
    ...a.supporting_evidence_ids.map(fileFor),
    ...a.checked_artifact_ids.map((id) => artifacts[id]),
  ]),
];
export const inlineSourcesFor = (a) => [
  ...new Set([
    ...sourcesFor(a),
    ...a.linked_precedent_ids.map(fileFor),
  ]),
];
export const subjects = {
  retina: "disease:rvo",
  cataract_refractive: "disease:cataract",
  glaucoma: "disease:glaucoma",
  cornea_external: "disease:dry_eye",
};

export function citationLabel(file) {
  const e = events[file.event_id];
  if (file.source_id === "pubmed")
    return "PubMed · " + file.filename_raw.replace(/\.xml$/, "");
  if (file.artifact_role === "trial_registry") return file.artifact_id;
  if (file.artifact_role === "dispute_case")
    return eventTypes[e.event_type] + " " + file.published_at;
  if (!e.notice_number) return eventLabel(e);
  const name =
    file.artifact_role === "qa_doc"
      ? "질의응답"
      : file.source_id === "hira"
        ? "심평원"
        : file.filename_raw.toLowerCase().endsWith(".hwpx")
          ? "별지"
          : file.filename_raw.toLowerCase().endsWith(".xlsx")
            ? "목록표"
            : "고시문";
  return eventLabel(e) + " · " + name;
}

export const related = (e, t) =>
  e.ids.some((id) => !id.startsWith("endpoint:") && t.entity_ids.includes(id));
