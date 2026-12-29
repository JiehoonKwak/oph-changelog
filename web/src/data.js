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
  cataract_refractive: "DRG C05100, IOL 제외금액, 실손 판례",
  glaucoma: "MIGS 스텐트, Omidenepag, 복합점안제",
  cornea_external: "HA 점안제 한도, Dry Eye IPL",
  pediatric_strabismus: "Low-dose Atropine, 사시수술 급여",
  oculoplastics_orbit: "Tepezza, Ptosis repair",
  neuro_oph: "NMOSD, MOGAD, PLEX",
  uveitis: "Adalimumab, Yuflyma 20 mg",
  oncology_trauma: "Retinoblastoma, OGI, Orbit Fx",
};
const clinicalSubjectNames = {
  "drug:aflibercept_8mg": "Eylea 8 mg",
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
  "device:ai_fundus_screening": "DrNoon Fundus AI",
  "device:ai_proptosis_measurement": "안구돌출도 측정 AI",
};
const clinicalIndicationNames = {
  "disease:rvo": "RVO",
  "disease:dme": "DME",
  "disease:amd": "nAMD",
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

export function humanUrl(file) {
  if (!file) return "#";
  if (file.source_id === "pubmed") {
    const m = file.filename_raw.match(/^(\d+)\.xml$/);
    if (m) return `https://pubmed.ncbi.nlm.nih.gov/${m[1]}/`;
  }
  if (file.source_id === "pmc") {
    const id = new URL(file.source_url).searchParams.get("id")?.replace(/^PMC/i, "");
    if (id) return `https://pmc.ncbi.nlm.nih.gov/articles/PMC${id}/`;
  }
  return file.source_url;
}

export function primaryFile(files) {
  if (!files || !files.length) return null;
  return (
    files.find((f) => f.filename_raw.toLowerCase().endsWith(".html")) ||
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
    return "PubMed " + file.filename_raw.replace(/\.xml$/, "");
  if (file.source_id === "pmc") return file.filename_raw.replace(/\.xml$/, "");
  if (file.source_id === "ajcc") {
    const label = /\.pdf$/i.test(file.filename_raw) ? "AJCC 부위별 판본표" : "ACS 개정 안내";
    return label + " " + file.published_at;
  }
  if (file.artifact_role === "trial_registry") return file.artifact_id;
  if (file.artifact_role === "dispute_case")
    return eventTypes[e.event_type] + " " + file.published_at;
  const url = new URL(file.source_url);
  const name = file.filename_raw;
  if (file.source_id === "mfds") {
    const type = url.searchParams.get("docType");
    const kind = type === "EE"
      ? "효능·효과 이력"
      : type === "UD"
        ? "용법·용량 이력"
        : name.toLowerCase().endsWith(".html") ? "품목정보" : "심사보고서";
    return "식약처 " + kind + " " + (url.searchParams.get("itemSeq") || file.published_at);
  }
  if (file.source_id === "mfds_devices")
    return "의료기기 " + (url.searchParams.get("itemNoFullname") || file.published_at);
  const annex = name.match(/^\[([^\]]+)\]/)?.[1];
  const kind = annex || ({
    qa_doc: "질의응답",
    operational_fee_table: file.source_id === "hira_drg" ? "일자별 수가표"
      : file.source_id === "nhis_noncovered" ? "비급여 보고 안내" : "건강보험요양급여비용",
    amendment_table: "신구대비표",
    guideline_summary: file.source_id === "nhis_copay" ? "등록기준" : undefined,
    material_list: file.source_id === "hira" ? "심평원 목록표" : "치료재료 목록",
    price_master: "약제 목록",
  })[file.artifact_role];
  if (kind) return eventLabel(e) + " (" + kind + ")";
  if (!e.notice_number) return eventLabel(e);
  const suffix = file.source_id === "hira" ? "심평원"
    : /\.hwpx?$/i.test(name) && /별지|별표/.test(name) ? "별지"
    : /\.xlsx?$/i.test(name) ? "목록표" : "고시문";
  return eventLabel(e) + " (" + suffix + ")";
}

export const related = (e, t) => e.subspecialties.includes(t.subspecialty);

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

export function homeMatrixRows() {
  const baseline = topics[0].as_of;
  const rows = [];
  for (const t of topics) {
    const active = t.assertion_ids
      .map((id) => assertions[id])
      .filter((a) => a.valid_from <= baseline && (!a.valid_to || a.valid_to >= baseline));
    const byPair = new Map();
    for (const a of active) {
      const key = `${a.subject_entity_id}|${a.indication_entity_id}`;
      if (!byPair.has(key)) byPair.set(key, []);
      byPair.get(key).push(a);
    }
    for (const [key, list] of byPair.entries()) {
      const [subjId, indId] = key.split("|");
      const ev = list.find((a) => a.track === "clinical_evidence");
      const mfds = list.find((a) => a.track === "mfds_label");
      const hira = list.find((a) => a.track === "hira_coverage");
      const rwp = list.find((a) => a.track === "real_world_practice");
      const hasDenial = list.some((a) =>
        a.linked_precedent_ids.some(
          (id) => evidence[id]?.structured_payload?.outcome !== "approved",
        ),
      );
      const hasGap = list.some(
        (a) =>
          a.status !== "verified" ||
          a.gap_flags.length > 0 ||
          a.linked_precedent_ids.some(
            (id) => evidence[id]?.structured_payload?.outcome !== "approved",
          ),
      );
      const priority =
        (list.some((a) => a.gap_flags.includes("label_without_reimbursement")) ? 5 : 0) +
        (hasDenial ? 4 : 0) +
        (rwp ? 3 : 0) +
        (list.some((a) => a.status === "unverified_gap") ? 2 : 0) +
        (list.length >= 2 ? 2 : 0) +
        (subjId === "drug:aflibercept_2mg" && indId === "disease:rvo" ? 5 : 0);
      if (priority < 2) continue;

      const allFiles = [
        ...new Set(list.flatMap((a) => inlineSourcesFor(a))),
      ];
      const mainFile = primaryFile(allFiles);

      const cellFor = (a, kind) => {
        if (!a) return { cls: "muted", note: "—" };
        if (a.status === "unverified_gap") {
          return { cls: "muted", note: "급여 미확인" };
        }
        if (a.status === "institution_specific") {
          return { cls: "muted", note: "기관별 판단" };
        }
        if (a.status === "disputed") {
          return { cls: "muted", note: "이견 있음" };
        }
        const text = a.summary_ko || "";
        if (kind === "ev") {
          return { cls: "", note: "근거 수록" };
        }
        if (kind === "mfds") {
          if (/포함되지\s*않|허가\s*외|미허가/.test(text)) {
            return { cls: "alert", note: "적응증 외" };
          }
          return { cls: "", note: "허가" };
        }
        if (kind === "hira") {
          if (/비급여\s*목록|비급여로|비급여\s*대상/.test(text)) {
            return { cls: "muted", note: "비급여 등재" };
          }
          if (/선별급여/.test(text)) {
            return { cls: "", note: "선별급여" };
          }
          if (/선별집중심사/.test(text)) {
            return { cls: "muted", note: "집중심사 대상" };
          }
          return { cls: "strong", note: "기준 수록" };
        }
        return { cls: "muted", note: "현장 기록" };
      };

      const hasCourt = list.some((a) =>
        sourcesFor(a).some((f) => events[f.event_id]?.event_type === "court_ruling"),
      );
      let trapCell = { cls: "muted", note: "—" };
      if (hasDenial) {
        trapCell = { cls: "alert", note: "불인정 사례" };
      } else if (list.some((a) => a.gap_flags.includes("label_without_reimbursement"))) {
        trapCell = { cls: "alert", note: "허가 후 급여 공백" };
      } else if (rwp) {
        trapCell = {
          cls: hasCourt || rwp.status === "institution_specific" ? "alert" : "muted",
          note: hasCourt
            ? "실손 입원 기각"
            : rwp.status === "institution_specific"
              ? "허가 초과 경로"
              : "현장 적용 확인",
        };
      } else if (list.some((a) => a.status === "unverified_gap")) {
        trapCell = { cls: "muted", note: "고시 확인 필요" };
      }

      const evCell = cellFor(ev, "ev");
      const mfdsCell = cellFor(mfds, "mfds");
      const hiraCell = cellFor(hira, "hira");
      const isGapRow =
        hasGap ||
        trapCell.note !== "—" ||
        mfdsCell.cls === "alert" ||
        hiraCell.note === "비급여 등재" ||
        hiraCell.note === "급여 미확인";

      rows.push({
        id: `${t.topic_id}-${subjId}-${indId}`.replace(/[^a-z0-9-]/gi, "-"),
        topicId: t.topic_id,
        subspecialty: t.subspecialty,
        deptLabel: labels[t.subspecialty],
        subjectName: clinicalSubjectNames[subjId] || entities[subjId].names.ko,
        subjectRaw: entities[subjId].names.ko,
        indicationName: clinicalIndicationNames[indId] || entities[indId].names.ko,
        isGap: isGapRow,
        priority,
        ev: evCell,
        mfds: mfdsCell,
        hira: hiraCell,
        trap: trapCell,
        summaries: list.map((a) => a.summary_ko),
        files: allFiles.slice(0, 3),
        mainUrl: humanUrl(mainFile),
        mainLabel: mainFile ? citationLabel(mainFile) : "원문",
      });
    }
  }
  return rows.sort((a, b) => b.priority - a.priority).slice(0, 12);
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
