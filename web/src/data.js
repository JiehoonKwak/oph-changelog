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
export const workflows = data.workflows ?? [];
export const workflowLink = (w) => "/workflows/" + w.workflow_id + "/";
export const fees = JSON.parse(read("build/web/fees.json"));
export const labels = {
  retina: "Retina",
  cataract_refractive: "Cataract & Refractive",
  glaucoma: "Glaucoma",
  cornea_external: "Cornea & External",
  pediatric_strabismus: "Pediatric & Strabismus",
  oculoplastics_orbit: "Oculoplastics & Orbit",
  neuro_oph: "Neuro-Ophthalmology",
  uveitis: "Uveitis",
  oncology_trauma: "Oncology & Trauma",
};
export const deptSummary = {
  retina: "Anti-VEGF, RVO, DME, nAMD",
  cataract_refractive: "DRG C05100, IOL 제외금액, 실손·시력교정술 판례",
  glaucoma: "MIGS 스텐트, Omidenepag, 복합점안제",
  cornea_external: "HA 점안제 한도, Dry Eye IPL",
  pediatric_strabismus: "Low-dose Atropine, 사시수술 급여",
  oculoplastics_orbit: "Tepezza, Ptosis repair",
  neuro_oph: "NMOSD, MOGAD, PLEX",
  uveitis: "Adalimumab, Yuflyma 20 mg",
  oncology_trauma: "Retinoblastoma, OGI, Orbit Fx",
};
const clinicalSubjectNames = {
  "drug:aflibercept_8mg": "Eylea 8 mg PFS",
  "drug:aflibercept_8mg_vial": "Eylea 8 mg 바이알",
  "drug:faricimab_vial": "Vabysmo 바이알",
  "drug:faricimab_pfs": "Vabysmo PFS",
  "drug:aflibercept_2mg": "Eylea 2 mg",
  "drug:bevacizumab": "Avastin",
  "drug:teprotumumab": "Tepezza",
  "drug:low_dose_atropine": "Atropine 0.05%",
  "device:trabecular_microstent": "MIGS 스텐트",
  "device:multifocal_iol": "Multifocal IOL",
  "device:dims_lens": "DIMS 렌즈",
  "device:ortho_k": "Ortho-K",
  "proc:ipl": "Dry Eye IPL",
  "proc:cataract_surgery": "백내장 DRG",
  "device:ai_fundus_screen": "안저영상 선별 AI",
  "device:ai_proptosis_measurement": "안구돌출도 측정 AI",
};
const clinicalIndicationNames = {
  "disease:rvo": "RVO",
  "disease:dme": "DME",
  "disease:amd": "AMD",
  "disease:namd": "nAMD",
  "disease:cataract": "Cataract",
  "disease:poag": "POAG",
  "disease:glaucoma": "Glaucoma",
  "disease:dry_eye": "Dry Eye",
  "disease:myopia": "Myopia",
  "disease:thyroid_eye_disease": "TED",
  "disease:orbital_fracture": "Orbit Fx",
  "proc:fundus_photography": "안저촬영",
};
export const eventTypes = {
  administrative_prenotice: "행정예고",
  hira_drug_committee: "약제급여평가위원회",
  mohw_health_policy_committee: "건강보험정책심의위원회",
  hira_fee_material: "심평원 수가 자료",
  mohw_material_guidance: "보건복지부 치료재료 안내",
  rare_disease_copay: "희귀질환 산정특례",
  fss_indemnity_dispute: "금감원 실손보험 분쟁",
  kmedi_dispute: "의료분쟁조정중재원 분쟁",
  kca_dispute: "한국소비자원 분쟁",
  fda_ema_regulatory: "해외 규제 정보",
  mohw_notice: "보건복지부 고시",
  hira_case_review: "심평원 심의사례",
  hira_off_label: "허가초과 비급여 사용 사례",
  hira_guideline: "심평원 기준",
  mfds_approval: "식약처 허가",
  mfds_safety: "안전 정보",
  neca_hta: "의료기술평가",
  observational_study: "관찰 연구",
  pivotal_trial: "임상 연구",
  court_ruling: "판결",
  guideline_update: "진료지침",
  law_revision: "법령 개정",
  financial_regulatory_policy: "금융·보험 감독 기준",
  patient_safety_alert: "환자안전 주의경보",
};
export const actorLabels = {
  insurer: "보험사",
  provider: "의료기관",
  patient: "환자",
  relative: "친족",
  agent: "대리인",
  intermediary: "중개기관",
  government: "정부",
};
export const authorityLabels = {
  statute: "법률",
  enforcement_decree: "시행령",
  enforcement_rule: "시행규칙",
  administrative_rule: "행정규칙·고시",
  self_regulatory_standard: "자율규제(표준내부통제기준)",
  operational_guidance: "운영 안내",
  court_ruling: "판결",
  dispute_precedent: "분쟁조정 사례",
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
    : (eventTypes[e.event_type] ?? e.event_type) + " " + e.lifecycle_dates.issued_at;

export function courtDates(file) {
  const judgment = events[file.event_id].lifecycle_dates.issued_at;
  const posted = file.published_at === judgment ? "" : ` · ${file.published_at} 게시`;
  return `${judgment} 선고${posted}`;
}

export function humanUrl(file) {
  if (!file) return "#";
  if (file.source_id === "pubmed") {
    const m = file.filename_raw.match(/^(\d+)\.xml$/);
    if (m) return `https://pubmed.ncbi.nlm.nih.gov/${m[1]}/`;
  }
  if (file.source_id === "clinicaltrials" && /^NCT\d{8}$/.test(file.artifact_id))
    return `https://clinicaltrials.gov/study/${file.artifact_id}`;
  if (file.source_id === "pmc") {
    const id = new URL(file.source_url).searchParams.get("id")?.replace(/^PMC/i, "");
    if (id) return `https://pmc.ncbi.nlm.nih.gov/articles/PMC${id}/`;
  }
  return file.source_url;
}

// Corrections and later Q&As can carry their own notice number within one event.
export function sourceNoticeLabel(file) {
  if (file.source_id !== "mohw") return null;
  const number = file.attribution.match(/제(\d{4}-\d+)호/)?.[1];
  return number && number !== events[file.event_id].notice_number
    ? file.attribution : null;
}

export function primaryFile(files) {
  if (!files || !files.length) return null;
  return (
    files.find((f) => f.artifact_role === "notice_text" &&
      f.attachment_version > 1 && sourceNoticeLabel(f)) ||
    files.find((f) =>
      !["drg_fee_lookup", "committee_minutes"].includes(f.artifact_role) &&
      f.filename_raw.toLowerCase().endsWith(".html")
    ) ||
    files.find((f) => f.source_id === "pubmed") ||
    files[0]
  );
}

export const grouped = Object.values(events)
  .map((e) => {
    const files = Object.values(artifacts).filter(
      (a) => a.event_id === e.event_id,
    );
    const items = Object.values(evidence).filter(
      (item) => artifacts[item.artifact_id].event_id === e.event_id,
    );
    const ids = [...new Set(items.flatMap((i) => i.entity_ids))];
    const hasSubstantive = items.some(
      (i) => i.change_kind === "substantive_change",
    );
    const carryOnly =
      items.length > 0 &&
      items.every((i) => i.change_kind === "carry_forward");
    const summary = e.before_vs_after_ko || Object.values(assertions)
      .filter(
        (a) =>
          a.status === "verified" &&
          a.supporting_evidence_ids.length > 0 &&
          items.some((i) => i.evidence_id === a.supporting_evidence_ids[0]),
      )
      .sort(
        (a, b) =>
          Number(
            evidence[b.supporting_evidence_ids[0]]?.change_kind ===
              "substantive_change",
          ) -
          Number(
            evidence[a.supporting_evidence_ids[0]]?.change_kind ===
              "substantive_change",
          ),
      )[0]?.summary_ko;
    return {
      ...e,
      files,
      primary: primaryFile(files),
      items,
      ids,
      hasSubstantive,
      carryOnly,
      summary,
      title: e.title_ko,
    };
  })
  .sort((a, b) =>
    b.lifecycle_dates.issued_at.localeCompare(a.lifecycle_dates.issued_at),
  );

export function keyword(ids) {
  return [
    ...new Set(
      (ids ?? []).filter(Boolean).flatMap((i) => {
        const entity = entities[i];
        if (!entity) return [i];
        const { names, parent_entity_id: parent } = entity;
        return [i, ...Object.values(names).flat(),
          ...(parent && entities[parent] ? Object.values(entities[parent].names).flat() : [])];
      }),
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

export const fileFor = (id) => artifacts[evidence[id]?.artifact_id];
export const sourcesFor = (a) => [
  ...new Set([
    ...(a.supporting_evidence_ids ?? []).map(fileFor),
    ...(a.checked_artifact_ids ?? []).map((id) => artifacts[id]),
  ].filter(Boolean)),
];
export const inlineSourcesFor = (a) => [
  ...new Set([
    ...sourcesFor(a),
    ...(a.linked_precedent_ids ?? []).map(fileFor),
  ].filter(Boolean)),
];

const workflowEventIds = new Map(
  workflows.map((w) => {
    const eventIds = new Set();
    for (const id of w.assertion_ids ?? []) {
      const a = assertions[id];
      if (!a) continue;
      for (const f of inlineSourcesFor(a)) {
        if (f?.event_id) eventIds.add(f.event_id);
      }
    }
    return [w.workflow_id, eventIds];
  }),
);

export function relatedWorkflows(e) {
  return workflows.filter(
    (w) =>
      (e.ids ?? []).includes(w.entity_id) ||
      workflowEventIds.get(w.workflow_id)?.has(e.event_id),
  );
}
// Print pagination often differs from the PDF. Prefer the cited clause over
// incidental spans (e.g. an approval date on the cover of a review report).
function pdfPages(text) {
  // In PDF paths each p.N/ segment identifies a page. In prose an unmarked
  // p.N can refer to the printed number, as in "PDF p.8(인쇄 p.16)".
  const explicit = text.startsWith("PDF/")
    ? /\bpp?\.(\d+(?:-\d+)?)(?=\/|$)/g
    : /\bPDF\s+(?:(\d+(?:~\d+)?)쪽|p\.(\d+))/g;
  const pages = [];
  for (const [, range, pageNumber] of text.matchAll(explicit)) {
    const [first, last = first] = (range || pageNumber).split(/[~-]/).map(Number);
    for (let page = first; page <= last; page++) pages.push(page);
  }
  return pages;
}

export function citationTargets(file, evidenceIds) {
  const href = humanUrl(file);
  const wholeFile = [{ href }];
  if (!/\.pdf$/i.test(file.filename_raw) || href.includes("#")) return wholeFile;

  const pages = new Set();
  for (const id of evidenceIds) {
    const ref = evidence[id];
    if (ref.artifact_id !== file.artifact_id) continue;
    const clause = pdfPages(ref.clause_path);
    const cited = clause.length ? clause : ref.claim_spans.flatMap((span) => pdfPages(span.locator));
    for (const page of cited) pages.add(page);
  }
  if (!pages.size) return wholeFile;
  return [...pages].sort((a, b) => a - b).map((page) => ({ href: href + "#page=" + page, page }));
}

// MFDS returns a permit, its model list and its withdrawal at one registry URL.
// Keep the underlying snapshots in References and in machine-readable evidence.
export function sourceLinks(files, evidenceIds) {
  const links = new Map();
  for (const file of files) {
    const key = file.source_id === "mfds_devices" ? file.source_url : file.artifact_id;
    const existing = links.get(key);
    if (!existing || file.published_at < existing.published_at) links.set(key, file);
  }
  return [...links.values()].map((file) => ({
    file,
    label: citationLabel(file),
    targets: citationTargets(file, evidenceIds),
  }));
}

export const subjects = {
  retina: "disease:rvo",
  cataract_refractive: "disease:cataract",
  glaucoma: "disease:glaucoma",
  cornea_external: "disease:dry_eye",
};

function citationLabel(file) {
  const ownNotice = sourceNoticeLabel(file);
  if (ownNotice) return ownNotice;
  const e = events[file.event_id];
  if (e.event_type === "court_ruling")
    return /\.pdf$/i.test(file.filename_raw) ? file.attribution : file.filename_raw.replace(/\.html$/i, "");
  if (file.source_id === "pubmed")
    return "PubMed " + file.filename_raw.replace(/\.xml$/, "");
  if (file.source_id === "pmc") return file.filename_raw.replace(/\.xml$/, "");
  if (file.source_id === "ajcc") {
    const label = /\.pdf$/i.test(file.filename_raw) ? "AJCC 부위별 판본표" : "ACS 개정 안내";
    return label + " " + file.published_at;
  }
  if (
    e.event_type === "hira_case_review" &&
    Object.values(events).some((other) =>
      other !== e && other.event_type === e.event_type &&
      other.lifecycle_dates.issued_at === e.lifecycle_dates.issued_at
    )
  ) return eventLabel(e) + " · " + e.title_ko.split(" · ")[0];
  if (file.source_id === "hira" && file.artifact_role === "committee_minutes")
    return file.attribution.replace(/^건강보험심사평가원 · /, "심평원 ") + " · " + file.published_at;
  if (file.artifact_role === "trial_registry") return file.artifact_id;
  if (file.artifact_role === "dispute_case")
    return (eventTypes[e.event_type] ?? e.event_type) + " " + file.published_at;
  if (["press_release", "statute_text", "regulatory_guidance"].includes(file.artifact_role))
    return file.attribution + " · " + file.published_at;
  const url = new URL(file.source_url);
  const name = file.filename_raw;
  if (file.source_id === "mfds") {
    if (file.artifact_role === "notice_text") return file.attribution;
    const type = url.searchParams.get("docType");
    const history = { EE: "효능·효과 이력", UD: "용법·용량 이력", NB: "사용상 주의사항 이력" };
    const kind = history[type] || (name.toLowerCase().endsWith(".html") ? "품목정보" : "심사보고서");
    return "식약처 " + kind + " " + (url.searchParams.get("itemSeq") || file.published_at);
  }
  if (file.source_id === "mfds_devices")
    return "의료기기 " + (url.searchParams.get("itemNoFullname") || file.published_at);
  if (file.source_id === "hira" && file.artifact_role === "guideline_summary")
    return file.attribution.replace(/^건강보험심사평가원 · /, "심평원 ") + " · " + file.published_at;
  if (file.source_id === "hira" && file.artifact_role === "operational_fee_table")
    return (/\.(xlsx?|zip)$/i.test(name) ? "심평원 수가파일 " : "심평원 수가책자 ") + file.published_at;
  const annex = name.match(/^\[([^\]]+)\]/)?.[1];
  const kind = annex || ({
    qa_doc: "질의응답",
    operational_fee_table: file.source_id === "hira_drg" ? "일자별 수가표"
      : file.source_id === "nhis_noncovered" ? "비급여 보고 안내" : undefined,
    amendment_table: "신구대비표",
    guideline_summary: file.source_id === "nhis_copay" ? "등록기준" : undefined,
    material_list: file.source_id !== "hira" ? "치료재료 목록"
      : name.includes("별도보상") ? "심평원 질병군 별도보상 목록"
      : name.includes("급여중지") ? "심평원 급여중지·삭제 목록" : "심평원 목록표",
    price_master: "약제 목록",
  })[file.artifact_role];
  if (kind) {
    const revision = file.attachment_version > 1
      ? " · " + file.published_at + (name.includes("정정") ? " 정정본" : " 공개본") : "";
    return eventLabel(e) + " (" + kind + revision + ")";
  }
  if (!e.notice_number) return eventLabel(e);
  const suffix = file.source_id === "hira" ? "심평원"
    : /\.hwpx?$/i.test(name) && /별지|별표/.test(name) ? "별지"
    : /\.xlsx?$/i.test(name) ? "목록표" : "고시문";
  return eventLabel(e) + " (" + suffix + ")";
}

export const related = (e, t) => (e.subspecialties ?? []).includes(t.subspecialty);

function shiftDay(iso, delta) {
  const d = new Date(iso + "T00:00:00Z");
  d.setUTCDate(d.getUTCDate() + delta);
  return d.toISOString().slice(0, 10);
}

export function datePresetsFor(rules, baseline) {
  const set = new Set([baseline]);
  const ended = [
    ...new Set(
      rules
        .map((a) => a.valid_to)
        .filter((d) => d && d < baseline),
    ),
  ].sort();
  if (ended.length) {
    const lastEnd = ended.at(-1);
    set.add(lastEnd);
    const next = shiftDay(lastEnd, 1);
    if (next <= baseline) set.add(next);
  } else {
    const starts = [
      ...new Set(
        rules
          .map((a) => a.valid_from)
          .filter((d) => d && d < baseline),
      ),
    ].sort();
    if (starts.length) set.add(starts.at(-1));
  }
  if (rules.some((a) => a.assertion_id === "dme-2022")) set.add("2022-08-19");
  if (rules.some((a) => a.assertion_id === "cataract-iol-2026"))
    set.add("2026-06-01");
  return [...set].sort().slice(-4);
}

// A verified source may document a restriction, a withdrawal or a fee schedule.
const findings = {
  outside_indication: ["danger", "적응증 외"],
  indication_removed: ["danger", "적응증 삭제"],
  permit_withdrawn: ["danger", "품목허가 취하"],
  temporary_correction_only: ["warn", "일시 교정 목적"],
  noncovered_listing: ["warn", "비급여 등재"],
  noncovered_with_exceptions: ["warn", "원칙상 비급여"],
  delisted: ["danger", "해당 코드 삭제"],
  coverage_suspended: ["danger", "급여 중지"],
  selective_benefit: ["warn", "선별급여"],
  selective_for_excess: ["warn", "초과분 선별급여"],
  focused_review: ["warn", "집중심사 대상"],
};
const uncertainty = {
  unverified_gap: "미확인",
  institution_specific: "기관별 판단",
  disputed: "이견 있음",
};
const trackTitles = {
  clinical_evidence: "임상 근거",
  mfds_label: "허가 자료",
  hira_coverage: "급여·수가 자료",
  real_world_practice: "현장과 분쟁",
};
const marker = (kind, note) => ({
  cls: { none: "muted", ok: "strong", warn: "em-warn", danger: "alert" }[kind],
  note,
});

export const findingsFor = (rule) => [
  ...new Set(rule.supporting_evidence_ids.map((id) =>
    evidence[id].structured_payload.regulatory_finding,
  ).filter(Boolean)),
];
export function findingLabel(rule) {
  return findingsFor(rule).map((key) => findings[key][1]).join(" · ");
}

export function drugListing(rule) {
  const code = rule.qualifiers.claim_code;
  if (!code) return;
  return rule.supporting_evidence_ids
    .map((id) => evidence[id].structured_payload)
    .find((p) => p.scope === "product_listing" && p.claim_code === code);
}

function procedureFee(rule) {
  const code = procedureCode(rule);
  if (!code || rule.status !== "verified") return;
  return rule.supporting_evidence_ids.map((id) => evidence[id]).find(
    ({ structured_payload: p }) =>
      p.relative_points != null && (p.edi_fee_code ?? p.edi_act_code) === code,
  );
}

function matrixCell(list, track) {
  const items = list.filter((a) => a.track === track);
  if (!items.length) return marker("none", "—");
  const notes = items.flatMap((a) => {
    if (uncertainty[a.status]) {
      const scope = a.qualifiers.scope === "prescription-exam" ? "검사료 " : "";
      return [["warn", scope + uncertainty[a.status]]];
    }
    return findingsFor(a).map((key) => {
      // The withdrawal and a later model roster may describe the same permit.
      if (key === "permit_withdrawn" && items.some((item) => !findingsFor(item).includes(key)))
        return ["danger", "일부 품목 취하"];
      if (a.qualifiers.scope === "lens-only" && key === "noncovered_with_exceptions")
        return ["warn", "렌즈 비급여 원칙"];
      return findings[key];
    });
  });
  const fee = items.map(procedureFee).find(Boolean);
  if (fee && !notes.length) {
    const points = fee.structured_payload.relative_points;
    return marker("ok", points.toLocaleString("ko-KR", { minimumFractionDigits: 2 }) + "점");
  }
  const ceiling = items.map((rule) => {
    if (!rule.qualifiers.material_code) return drugListing(rule)?.listed_ceiling_krw;
    return rule.supporting_evidence_ids
      .map((id) => evidence[id].structured_payload.listed_ceiling_krw)
      .find((amount) => amount != null);
  }).find((amount) => amount != null);
  if (ceiling != null && !notes.length)
    return marker("ok", "상한 " + ceiling.toLocaleString("ko-KR") + "원");
  if (!notes.length) return marker("ok", track === "hira_coverage" ? "기준 수록" : "자료 수록");
  return marker(
    notes.some(([kind]) => kind === "danger") ? "danger" : "warn",
    [...new Set(notes.map(([, note]) => note))].join(" · "),
  );
}

function matrixItem(rule) {
  const files = inlineSourcesFor(rule);
  const court = files.find((f) => events[f.event_id]?.event_type === "court_ruling");
  const denial = rule.linked_precedent_ids.find(
    (id) => evidence[id].structured_payload.outcome === "denied",
  );
  const gap = rule.gap_flags.includes("label_without_reimbursement");
  const finding = findingLabel(rule);
  const fee = procedureFee(rule);
  const source = fee ? fileFor(fee.evidence_id)
    : denial ? fileFor(denial) : court || primaryFile(files);
  const priority = denial || court ? 6
    : gap ? 5
    : finding || uncertainty[rule.status] ? 4
    : rule.pitfall_warnings.length ? 3
    : rule.track === "hira_coverage" ? 2 : 1;
  const evidenceIds = [...rule.supporting_evidence_ids, ...rule.linked_precedent_ids];
  return { rule, files, court, denial, gap, finding, source, evidenceIds, priority,
    href: citationTargets(source, evidenceIds)[0].href,
    label: [drugListing(rule)?.listed_ceiling_krw != null ? "약제 상한금액" : trackTitles[rule.track], finding || uncertainty[rule.status]].filter(Boolean).join(" · ") };
}

// Shared devices can have both active and delisted material codes. Link a
// permit to a code only if the subject itself identifies that exact product.
function materialCode(rule) {
  return rule.qualifiers.material_code ?? entities[rule.subject_entity_id].external_ids.hira_material_code;
}

function procedureCode(rule) {
  return rule.qualifiers.edi_fee_code ?? rule.qualifiers.edi_act_code;
}

function billingCode(rule) {
  return procedureCode(rule) ?? materialCode(rule) ?? rule.qualifiers.claim_code ??
    entities[rule.subject_entity_id].external_ids.hira_product_code;
}

function codeLabel(rule) {
  if (rule.qualifiers.edi_fee_code) return "수가코드";
  if (rule.qualifiers.edi_act_code) return "행위코드";
  return materialCode(rule) ? "재료코드" : "제품코드";
}

// Shared subject/indication pairs have the same assertions in every citing topic.
// Only an exact code search can show a past schedule without a current record.
function matrixGroups() {
  const groups = new Map();
  for (const t of topics) {
    for (const id of t.assertion_ids) {
      const a = assertions[id];
      if (
        !a ||
        a.indication_entity_id == null ||
        entities[a.subject_entity_id]?.entity_type === "workflow"
      ) continue;
      if (a.valid_from > t.as_of) continue;
      const procedure = procedureCode(a);
      const historic = a.valid_to && a.valid_to < t.as_of;
      if (historic && !procedure) continue;
      const day = historic ? a.valid_to : t.as_of;
      const key = [
        t.as_of,
        a.subject_entity_id,
        a.indication_entity_id,
        billingCode(a),
      ].join("|");
      let group = groups.get(key);
      if (!group || group.day < day) {
        group = { day, rules: new Set(), topics: new Set() };
        groups.set(key, group);
      }
      if (group.day === day) {
        group.rules.add(a);
        group.topics.add(t);
      }
    }
  }
  return groups.values();
}

export function homeMatrixRows() {
  const rows = [];
  for (const group of matrixGroups()) {
    const list = [...group.rules];
    const [t] = group.topics;
    const { subject_entity_id: subjId, indication_entity_id: indId } = list[0];
    if (indId == null || entities[subjId]?.entity_type === "workflow") continue;
    const items = list.map(matrixItem).sort((a, b) => b.priority - a.priority);
    const lead = items[0];
    const code = billingCode(lead.rule);
    const practice = list.some((a) => a.track === "real_world_practice");
    const notes = list.flatMap((a) => a.pitfall_warnings);
    const trap = items.some((item) => item.denial) ? marker("danger", "불인정 사례")
      : items.some((item) => item.court) ? marker("danger", "판례 주의")
      : items.some((item) => item.gap) ? marker("warn", "급여 미확인")
      : practice ? marker("warn", "현장 적용 확인")
      : list.some((a) => a.status === "unverified_gap") ? marker("warn", "추가 확인 필요")
      : notes.length ? marker("warn", "주의사항 수록")
      : marker("none", "—");
    const files = sourceLinks(
      [lead.source, ...items.flatMap((item) => item.files)],
      items.flatMap((item) => item.evidenceIds),
    );
    const priority = lead.priority + Number(list.length > 1) + Number(practice) +
      (subjId === "drug:aflibercept_2mg" && indId === "disease:rvo" ? 5 : 0);
    rows.push({
      id: [t.topic_id, subjId, indId, code].filter(Boolean).join("-").replace(/[^a-z0-9-]/gi, "-"),
      topics: [...group.topics],
      procedureCode: procedureCode(lead.rule),
      historicalDate: group.day < t.as_of ? group.day : undefined,
      subjectName: clinicalSubjectNames[subjId] || entities[subjId].names.ko,
      indicationName: code
        ? codeLabel(lead.rule) + " " + code
        : clinicalIndicationNames[indId] || entities[indId].names.ko,
      isGap: trap.cls !== "muted" || items.some(({rule, finding}) =>
        finding || rule.gap_flags.length || rule.status !== "verified"),
      priority,
      ev: matrixCell(list, "clinical_evidence"),
      mfds: matrixCell(list, "mfds_label"),
      hira: matrixCell(list, "hira_coverage"),
      trap,
      items,
      warnings: [...new Set(notes)],
      files,
      mainUrl: lead.href,
      terms: [
        keyword([subjId, indId]),
        // Shared notices also name unrelated drugs, even for rows citing a list to document a gap.
        ...files.flatMap(({ file: f }) => {
          const event = events[f.event_id];
          return code || event.subspecialties.length > 1 || f.artifact_role === "price_master"
            ? [event.notice_number] : [event.title_ko, event.notice_number];
        }),
        ...list.flatMap((a) => [a.summary_ko, ...Object.values(a.qualifiers)]),
      ].join(" "),
    });
  }
  return rows.sort((a, b) =>
    Number(!!a.historicalDate) - Number(!!b.historicalDate) || b.priority - a.priority,
  );
}

export function milestoneEvents() {
  const preferred = [
    "hira-case-2024-08-30-dme-aflibercept",
    "mfds-review-20260000172",
    "mohw-notice-2026-222",
    "mohw-notice-2026-269",
    "mohw-notice-2026-261",
  ];
  const picked = preferred.map((id) => grouped.find((e) => e.event_id === id)).filter(Boolean);
  return picked.length >= 4 ? picked : grouped.slice(0, 5).reverse();
}
