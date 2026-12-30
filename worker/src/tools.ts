import { z } from "zod";

const subspecialty = z
  .enum([
    "retina",
    "cataract_refractive",
    "glaucoma",
    "cornea_external",
    "pediatric_strabismus",
    "oculoplastics_orbit",
    "neuro_oph",
    "uveitis",
    "oncology_trauma",
  ])
  .optional();
const limit = z.int().min(1).max(30).default(10);
const as_of = z.iso.date().describe("Effective date, inclusive (YYYY-MM-DD)");
const known_at = z.iso
  .date()
  .optional()
  .describe("Only use information published by this date. Omit for retrospective review.");
const crosswalk = z.strictObject({
  entity_id: z
    .string()
    .max(120)
    .regex(/^[a-z]+:[a-z0-9_]+$/),
  as_of,
  known_at,
});
const drg = z.strictObject({
  code: z.string().regex(/^[a-zA-Z]\d{5}$/),
  as_of,
  known_at,
  facility_tier: z.enum(["상급종합", "종합병원", "병원", "의원", "요양·정신병원"]).optional(),
  stay_days: z.int().positive().default(1),
  copay_rate_pct: z.int().min(0).max(100).default(20),
  time_modifier: z.enum(["기본", "야간공휴"]).default("기본"),
});

const citation = `
  'artifact_id',a.artifact_id,'event_id',a.event_id,'source_url',a.source_url,
  'sha256',a.sha256,'attribution',a.attribution,'published_at',a.published_at`;
const evidenceCitation = `${citation},'evidence_id',e.evidence_id,'layer',e.layer,
  'clause_path',e.clause_path,'locators',(SELECT json_group_array(locator ORDER BY ordinal)
    FROM claim_spans s WHERE s.evidence_id=e.evidence_id)`;

async function rows<T>(db: D1Database, sql: string, ...values: (string | number | null)[]) {
  const statement = db.prepare(sql);
  return (await (values.length ? statement.bind(...values) : statement).all<T>()).results;
}

function results(key: string, items: { gap_flags: string[] }[]) {
  return {
    status: items.length ? "ok" : "no_match",
    gap_flags: [...new Set(items.flatMap((item) => item.gap_flags))],
    [key]: items,
  };
}

type Assertion = {
  valid_to: string | null;
  scheduled_to: string | null;
  scheduled_at: string | null;
  end_observed_at: string | null;
  qualifiers: string;
  pitfall_warnings?: string | null;
  gap_flags: string;
  evidence: string;
  checked_artifacts: string;
};

async function getCrosswalk(
  db: D1Database,
  { entity_id, as_of, known_at = "9999-12-31" }: z.infer<typeof crosswalk>,
) {
  // Keep this one consistent D1 snapshot, including the knowledge-time filters on every link.
  const rules = await rows<Assertion>(
    db,
    `
    WITH announced AS (
      SELECT *, date(lead(valid_from) OVER timeline, '-1 day') AS scheduled_to,
             lead(observed_at) OVER timeline AS scheduled_at
      FROM assertions
      WHERE (subject_entity_id=? OR indication_entity_id=?
        OR subject_entity_id IN (SELECT entity_id FROM entities WHERE parent_entity_id=?))
        AND observed_at<=?
      WINDOW timeline AS (
        PARTITION BY subject_entity_id,indication_entity_id,track,qualifiers ORDER BY valid_from
      )
    )
    SELECT r.*,
      (SELECT json_group_array(json_object(${evidenceCitation},
        'role',ae.role,'change_kind',e.change_kind,'structured_payload',json(e.structured_payload)
      ) ORDER BY ae.role,e.evidence_id)
      FROM assertion_evidence ae JOIN evidence e USING(evidence_id) JOIN artifacts a USING(artifact_id)
      WHERE ae.assertion_id=r.assertion_id AND a.published_at<=?) AS evidence,
      (SELECT json_group_array(json_object(${citation}))
      FROM checked_artifacts c JOIN artifacts a USING(artifact_id)
      WHERE c.assertion_id=r.assertion_id AND a.published_at<=?) AS checked_artifacts
    FROM announced r
    WHERE valid_from<=? AND (valid_to IS NULL OR valid_to>=? OR end_observed_at>?)
      AND (scheduled_to IS NULL OR scheduled_to>=?)
    ORDER BY r.assertion_id`,
    entity_id,
    entity_id,
    entity_id,
    known_at,
    known_at,
    known_at,
    as_of,
    as_of,
    known_at,
    as_of,
  );
  return results(
    "assertions",
    rules.map(({ scheduled_to, scheduled_at, ...rule }) => {
      // A later effective change (e.g. delisting) may already have been announced.
      if (rule.end_observed_at && rule.end_observed_at > known_at) {
        rule.valid_to = scheduled_to;
        rule.end_observed_at = scheduled_at;
      }
      const evidence: {
        role: string;
        structured_payload: { outcome?: string; crt_min_um?: number; crt_um?: number };
      }[] = JSON.parse(rule.evidence);
      const precedents = evidence.filter((e) => e.role === "precedent");
      const denial = precedents.some(
        ({ structured_payload: c }) =>
          c.outcome === "denied" &&
          evidence.some(
            (e) =>
              e.role === "support" &&
              (c.crt_um ?? 0) >= (e.structured_payload.crt_min_um ?? Infinity),
          ),
      );
      return {
        ...rule,
        evidence,
        precedents,
        qualifiers: JSON.parse(rule.qualifiers),
        pitfall_warnings: JSON.parse(rule.pitfall_warnings ?? "[]"),
        checked_artifacts: JSON.parse(rule.checked_artifacts),
        gap_flags: JSON.parse(rule.gap_flags).filter(
          (flag: string) => denial || flag !== "precedent_denial_despite_cutoff",
        ),
      };
    }),
  );
}

async function getFees(db: D1Database, p: z.infer<typeof drg>) {
  const known = p.known_at ?? "9999-12-31";
  const fees = await rows<Record<string, unknown> & {
    end_observed_at: string | null;
    scheduled_to: string | null;
  }>(
    db,
    `
    SELECT f.*,a.event_id,a.source_url,a.sha256,a.attribution,a.published_at,n.formula,n.scope,n.exclusions
    FROM fees f JOIN artifacts a USING(artifact_id) JOIN fee_assumptions n USING(code_system)
    WHERE f.code_system='drg' AND f.code=? AND stay_days=? AND copay_rate_pct=? AND time_modifier=?
      AND effective_from<=? AND (effective_to IS NULL OR effective_to>=?
        OR (end_observed_at>? AND scheduled_to>=?))
      AND f.observed_at<=? AND (? IS NULL OR facility_tier=?)
    ORDER BY facility_tier`,
    p.code.toUpperCase(),
    p.stay_days,
    p.copay_rate_pct,
    p.time_modifier,
    p.as_of,
    p.as_of,
    known,
    p.as_of,
    known,
    p.facility_tier ?? null,
    p.facility_tier ?? null,
  );
  return results(
    "fees",
    fees.map((f) => {
      if (f.end_observed_at && f.end_observed_at > known) {
        f.effective_to = f.scheduled_to;
        f.scheduled_to = f.end_observed_at = null;
      }
      return { ...f, status: "verified", gap_flags: [] };
    }),
  );
}

const search = z.strictObject({
  query: z.string().trim().min(1).max(120),
  subspecialty,
  limit,
});
async function searchEntities(
  db: D1Database,
  { query, subspecialty, limit }: z.infer<typeof search>,
) {
  const prefix = query.replace(/[!%_]/g, "!$&") + "%";
  // Only complete act and fee codes need the assertion lookup.
  const code = /^[a-z][a-z0-9]{4}(?:[a-z0-9]{3,4})?$/i.test(query)
    ? query.toUpperCase()
    : null;
  const entities = await rows<{
    subspecialties: string;
    latest_reference: string | null;
  }>(
    db,
    `
    WITH hits AS (
      SELECT entity_id FROM entities WHERE entity_id=?
      UNION SELECT entity_id FROM entities WHERE ko LIKE ? ESCAPE '!'
      UNION SELECT entity_id FROM entities WHERE en LIKE ? ESCAPE '!'
      UNION SELECT entity_id FROM aliases WHERE name LIKE ? ESCAPE '!'
      UNION SELECT subject_entity_id FROM assertions
        WHERE ? IS NOT NULL AND ? IN (json_extract(qualifiers, '$.edi_act_code'),
                                      json_extract(qualifiers, '$.edi_fee_code'))
    )
    SELECT n.entity_id,n.ko,n.en,n.entity_type,
      (SELECT json_group_array(subspecialty) FROM specialties s WHERE s.entity_id=n.entity_id) AS subspecialties,
      (SELECT json_object(${evidenceCitation})
       FROM evidence_entities x JOIN evidence e USING(evidence_id) JOIN artifacts a USING(artifact_id)
       WHERE x.entity_id=n.entity_id
       ORDER BY CASE WHEN ? IN (json_extract(e.structured_payload, '$.edi_act_code'),
                                json_extract(e.structured_payload, '$.edi_fee_code'))
                     THEN json_extract(e.structured_payload, '$.relative_points') IS NULL
                     ELSE 2 END,
                a.published_at DESC,e.evidence_id LIMIT 1) AS latest_reference
    FROM hits JOIN entities n USING(entity_id)
    WHERE ? IS NULL OR EXISTS (SELECT 1 FROM specialties s WHERE s.entity_id=n.entity_id AND subspecialty=?)
    ORDER BY n.entity_id LIMIT ?`,
    query,
    prefix,
    prefix,
    prefix,
    code,
    code,
    code,
    subspecialty ?? null,
    subspecialty ?? null,
    limit,
  );
  return results(
    "entities",
    entities.map((row) => ({
      ...row,
      subspecialties: JSON.parse(row.subspecialties),
      latest_reference: row.latest_reference && JSON.parse(row.latest_reference),
      status: row.latest_reference ? "referenced" : "ontology_only",
      gap_flags: [],
    })),
  );
}

const history = z.strictObject({ subspecialty, limit });
async function listEvents(db: D1Database, { subspecialty, limit }: z.infer<typeof history>) {
  const events = await rows<{ artifacts: string; subspecialties: string }>(
    db,
    `
    SELECT p.*,
      (SELECT json_group_array(json_object(${citation},'artifact_role',a.artifact_role,
        'attachment_version',a.attachment_version) ORDER BY a.published_at,a.artifact_id)
      FROM artifacts a WHERE a.event_id=p.event_id) AS artifacts
    FROM events p
    WHERE ? IS NULL OR ? IN (SELECT value FROM json_each(p.subspecialties))
    ORDER BY p.issued_at DESC,p.event_id LIMIT ?`,
    subspecialty ?? null,
    subspecialty ?? null,
    limit,
  );
  return results(
    "events",
    events.map((row) => ({
      ...row,
      artifacts: JSON.parse(row.artifacts),
      subspecialties: JSON.parse(row.subspecialties),
      status: "published",
      gap_flags: [],
    })),
  );
}

async function getSources(db: D1Database) {
  const sources = await rows<{ last_retrieved_artifact: string | null }>(
    db,
    `
    SELECT s.*,(SELECT json_object(${citation},'retrieved_at',a.retrieved_at)
      FROM artifacts a WHERE a.source_id=s.source_id ORDER BY a.retrieved_at DESC LIMIT 1)
      AS last_retrieved_artifact FROM sources s ORDER BY s.source_id`,
  );
  return results(
    "sources",
    sources.map((row) => ({
      ...row,
      last_retrieved_artifact:
        row.last_retrieved_artifact && JSON.parse(row.last_retrieved_artifact),
      gap_flags: [],
    })),
  );
}

// Both transports validate against the schemas advertised to MCP clients.
function tool<T extends z.ZodObject>(
  name: string,
  description: string,
  schema: T,
  run: (db: D1Database, p: z.infer<T>) => Promise<object>,
) {
  return {
    definition: {
      name,
      description,
      inputSchema: z.toJSONSchema(schema, { io: "input" }),
      annotations: { readOnlyHint: true, openWorldHint: false },
    },
    call(db: D1Database, args: unknown) {
      return run(db, schema.parse(args));
    },
  };
}

export const crosswalkTool = tool(
  "get_crosswalk_as_of",
  "Find assertions by subject or indication. A group includes its mapped products. Each assertion applies only to its named subject. Check status, gap flags, and evidence with role precedent. Checked artifacts do not establish coverage.",
  crosswalk,
  getCrosswalk,
);
export const feeTool = tool(
  "get_drg_fees",
  "Read the operational DRG table in KRW. Nominal points calculations are comparisons only. Check scope and exclusions.",
  drg,
  getFees,
);
export const tools = [
  tool(
    "search_entities",
    "Match an exact entity ID, HIRA act or fee code, or a Korean, English or alias prefix. The latest matching reference is for identification only. Use the crosswalk for claims.",
    search,
    searchEntities,
  ),
  crosswalkTool,
  feeTool,
  tool(
    "list_policy_events",
    "List events by issue date, grouping revised attachments and operational tables under the original event.",
    history,
    listEvents,
  ),
  tool(
    "get_source_freshness",
    "Read recorded collection attempts and the most recently retrieved artifact per source. A successful check does not imply complete coverage.",
    z.strictObject({}),
    getSources,
  ),
];
