import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { after, test } from "node:test";
import worker from "../src/index.ts";

const db = new DatabaseSync(":memory:");
after(() => db.close());
for (const name of ["d1-schema.sql", "d1.sql"]) {
  db.exec(readFileSync(new URL("../../build/" + name, import.meta.url), "utf8"));
}
db.exec("PRAGMA query_only = ON");
const DB = {
  prepare(sql) {
    const stmt = db.prepare(sql);
    let values = [];
    return {
      bind(...args) {
        values = args;
        return this;
      },
      all() {
        return { results: stmt.all(...values) };
      },
    };
  },
};

function http(path, init) {
  return worker.fetch(new Request("https://worker.test" + path, init), { DB });
}
function post(body, headers = {}) {
  return http("/mcp", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json, text/event-stream",
      ...headers,
    },
    body: JSON.stringify({ jsonrpc: "2.0", ...body }),
  });
}
async function rpc(method, params = {}) {
  const r = await post({ id: 0, method, params });
  assert.equal(r.status, 200);
  const msg = await r.json();
  assert.equal(msg.id, 0);
  assert.equal(msg.jsonrpc, "2.0");
  assert.ok(!msg.error, JSON.stringify(msg.error));
  return msg.result;
}
async function call(name, args = {}) {
  const result = await rpc("tools/call", { name, arguments: args });
  assert.equal(result.isError, false, JSON.stringify(result.content));
  assert.deepEqual(JSON.parse(result.content[0].text), result.structuredContent);
  return result.structuredContent;
}
function citation(record) {
  assert.match(record.sha256, /^[0-9a-f]{64}$/);
  assert.match(record.source_url, /^https?:\/\//);
  assert.ok(record.event_id && record.artifact_id);
}

test("Stateless MCP handshake, discovery and header checks", async () => {
  const clientInfo = { name: "test", version: "1" };
  const init = await rpc("initialize", {
    protocolVersion: "2025-11-25",
    capabilities: {},
    clientInfo,
  });
  assert.equal(init.protocolVersion, "2025-11-25");
  assert.ok(init.capabilities.tools);
  const notification = await post({ method: "notifications/initialized" });
  assert.equal(notification.status, 202);
  assert.equal(notification.headers.get("TDM-Reservation"), "1");
  assert.equal(await notification.text(), "");
  const getMcp = await http("/mcp");
  assert.equal(getMcp.status, 405);
  assert.equal(getMcp.headers.get("TDM-Reservation"), "1");
  const badOrigin = await post({ method: "tools/list", id: 1 }, { Origin: "https://other.test" });
  assert.equal(badOrigin.status, 403);
  assert.equal(badOrigin.headers.get("TDM-Reservation"), "1");
  const { tools } = await rpc("tools/list");
  assert.deepEqual(tools.map((t) => t.name).sort(), [
    "get_crosswalk_as_of",
    "get_drg_fees",
    "get_source_freshness",
    "get_workflow_as_of",
    "list_policy_events",
    "search_entities",
  ]);
  assert.ok(tools.every((t) => t.annotations.readOnlyHint && t.inputSchema.type === "object"));
  const version = "2026-07-28";
  const body = {
    id: 1,
    method: "server/discover",
    params: {
      _meta: {
        "io.modelcontextprotocol/clientInfo": clientInfo,
        "io.modelcontextprotocol/clientCapabilities": {},
        "io.modelcontextprotocol/protocolVersion": version,
      },
    },
  };
  const headers = {
    "MCP-Protocol-Version": version,
    "Mcp-Method": body.method,
  };
  assert.ok((await (await post(body, headers)).json()).result.supportedVersions.includes(version));
  assert.equal((await post({ ...body, method: "tools/list" }, headers)).status, 400);
  const badName = await post(
    { ...body, method: "tools/call", params: { ...body.params, name: "search_entities" } },
    { ...headers, "Mcp-Method": "tools/call", "Mcp-Name": "=?base64?***?=" },
  );
  assert.equal((await badName.json()).error.code, -32020);
});

test("Malformed JSON and invalid UTF-8 are JSON-RPC parse errors", async () => {
  for (const body of ["{", Uint8Array.of(0xff)]) {
    const response = await http("/mcp", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body,
    });
    assert.equal(response.status, 400);
    assert.equal((await response.json()).error.code, -32700);
  }
});

test("Entity search uses literal aliases, specialties and real references", async () => {
  const {
    entities: [rvo],
  } = await call("search_entities", {
    query: "rvo",
    subspecialty: "retina",
    limit: 1,
  });
  assert.equal(rvo.entity_id, "disease:rvo");
  citation(rvo.latest_reference);
  assert.equal(
    (await call("search_entities", { query: "RVO", subspecialty: "glaucoma" })).status,
    "no_match",
  );
  assert.deepEqual((await call("search_entities", { query: "%" })).entities, []);
});

test("Exact procedure and fee codes find their subjects and code-specific references", async () => {
  for (const [query, subject, code] of [
    ["s5121", "proc:vitrectomy", "S5121"],
    ["SS187", "proc:strabismus_surgery", "SS187"],
    ["C5071006", "proc:aqp4_antibody", "C5071006"],
  ]) {
    const { entities } = await call("search_entities", { query });
    assert.equal(entities.length, 1, query);
    assert.equal(entities[0].entity_id, subject);
    const ref = entities[0].latest_reference;
    citation(ref);
    const item = db.prepare("SELECT structured_payload FROM evidence WHERE evidence_id=?")
      .get(ref.evidence_id);
    const fact = JSON.parse(item.structured_payload);
    assert.equal(fact.edi_act_code ?? fact.edi_fee_code, code);
    if (code === "S5121") assert.equal(fact.relative_points, 12269.40);
  }
  const unrelated = { query: "S5121", subspecialty: "glaucoma" };
  assert.equal((await call("search_entities", unrelated)).status, "no_match");
});

test("Vabysmo vial joins product-specific coverage and labels without the syringe price", async () => {
  const query = async (entity_id) =>
    (await call("get_crosswalk_as_of", { entity_id, as_of: "2026-04-01" })).assertions;
  const vial = await query("drug:faricimab_vial");
  assert(vial.every((a) => a.subject_entity_id === "drug:faricimab_vial"));
  for (const indication of ["disease:namd", "disease:dme"]) {
    const tracks = vial.filter((a) => a.indication_entity_id === indication).map((a) => a.track);
    assert.deepEqual(tracks.sort(), ["hira_coverage", "mfds_label"]);
  }
  assert(!vial.some((a) => a.assertion_id === "listing-645001661"));
  const ingredient = await query("drug:faricimab");
  assert.deepEqual(new Set(ingredient.map((a) => a.subject_entity_id)),
    new Set(["drug:faricimab_vial", "drug:faricimab_pfs"]));
});

test("a scheduled delisting survives a price change published later", async () => {
  const query = async (as_of, known_at) => {
    const result = await call("get_crosswalk_as_of", {
      entity_id: "device:lacrimal_intubation_set", as_of, known_at,
    });
    const rows = result.assertions.filter((a) => a.qualifiers.material_code === "I0201046");
    assert.equal(rows.length, 1);
    return rows[0];
  };
  const original = await query("2013-04-01", "2013-02-19");
  assert.equal(original.valid_to, "2013-05-31");
  assert.equal(original.end_observed_at, "2013-02-19");
  const deleted = await query("2013-06-01", "2013-02-19");
  assert.equal(deleted.evidence[0].structured_payload.regulatory_finding, "delisted");
  const repriced = await query("2013-04-01", "2013-03-18");
  assert.equal(repriced.valid_to, "2013-05-31");
  assert.deepEqual(
    repriced.evidence.map((e) => e.structured_payload.listed_ceiling_krw).filter(Number.isFinite),
    [96610],
  );
});

test("a published material expiry still applies before the next price is public", async () => {
  const result = await call("get_crosswalk_as_of", {
    entity_id: "device:lacrimal_intubation_set", as_of: "2027-01-01", known_at: "2026-12-27",
  });
  assert(!result.assertions.some((r) => r.qualifiers.material_code === "I0201073"));
});

test("RVO boundary includes CRVO only from Nov 1 and keeps the 8 mg gap separate", async () => {
  const query = (as_of, known_at) =>
    call("get_crosswalk_as_of", { entity_id: "disease:rvo", as_of, known_at });
  const current = await query("2026-11-01");
  const originator = (result) =>
    result.assertions.find(
      (r) => r.subject_entity_id === "drug:aflibercept_2mg" && r.track === "hira_coverage",
    );
  const prior = originator(await query("2026-10-31"));
  assert.equal(prior.valid_to, "2026-10-31");
  assert.ok(prior.evidence.some((e) => e.structured_payload.scope === "brvo"));
  const oldView = originator(await query("2026-11-01", "2026-10-28"));
  assert.equal(oldView.assertion_id, prior.assertion_id);
  assert.equal(oldView.valid_to, null);
  const rule = originator(current);
  assert.match(rule.summary_ko, /CRVO/);
  assert.ok(
    rule.evidence.some(
      (e) => e.event_id === "mohw-notice-2026-222" && e.change_kind === "substantive_change",
    ),
  );
  for (const e of rule.evidence) {
    citation(e);
    assert.ok(e.locators.length);
  }
  const gap = current.assertions.find(
    (r) => r.subject_entity_id === "drug:aflibercept_8mg" && r.track === "hira_coverage",
  );
  assert.equal(gap.status, "unverified_gap");
  assert.ok(gap.gap_flags.includes("label_without_reimbursement"));
  citation(gap.checked_artifacts[0]);
  assert.deepEqual(
    await (await http("/api/as-of?entity_id=disease:rvo&as_of=2026-11-01")).json(),
    current,
  );
});

test("The DME denial and its flag appear together only after publication", async () => {
  const query = (known_at) =>
    call("get_crosswalk_as_of", {
      entity_id: "disease:dme",
      as_of: "2022-08-19",
      known_at,
    });
  const flag = "precedent_denial_despite_cutoff";
  const prior = await query("2024-08-29");
  assert.ok(!prior.gap_flags.includes(flag));
  assert.ok(!prior.assertions[0].evidence.some((e) => e.role === "precedent"));
  const review = await query("2024-08-30");
  assert.ok(review.assertions[0].gap_flags.includes(flag));
  const precedent = review.assertions[0].evidence.find((e) => e.role === "precedent");
  assert.deepEqual(prior.assertions[0].precedents, []);
  assert.deepEqual(review.assertions[0].precedents, [precedent]);
  citation(precedent);
  assert.equal(precedent.structured_payload.outcome, "denied");
  assert.equal(precedent.structured_payload.rationale, "severe_macular_atrophy");
});

test("Fee result cites the exact operational row and follows the parent event", async () => {
  const args = { code: "C05100", as_of: "2027-01-01", facility_tier: "의원" };
  const result = await call("get_drg_fees", args);
  assert.equal(result.fees.length, 1);
  const [fee] = result.fees;
  citation(fee);
  assert.equal(fee.total_krw, 1037190);
  assert.equal(fee.event_id, "mohw-notice-2026-261");
  assert.ok(fee.sheet_cell_locator && fee.scope && fee.exclusions);
  // The 17 December notice preceded the operational workbook by eleven days.
  const early = { ...args, known_at: "2026-12-27" };
  const unpublished = await call("get_drg_fees", early);
  assert.equal(unpublished.status, "no_match");
  assert.deepEqual(unpublished.fees, []);
  const api = await http("/api/as-of?" + new URLSearchParams(early));
  assert.deepEqual(await api.json(), unpublished);
  assert.deepEqual(await call("get_drg_fees", { ...args, known_at: "2026-12-28" }), result);
  const { events } = await call("list_policy_events", {
    subspecialty: "cataract_refractive",
  });
  const matching = events.filter((e) => e.event_id === fee.event_id);
  assert.equal(matching.length, 1);
  const files = matching[0].artifacts;
  files.forEach(citation);
  assert.ok(files.some((a) => a.sha256 === fee.sha256));
  assert.ok(files.some((a) => a.published_at === "2026-12-17"));
  const filters = {
    ...args,
    stay_days: 2,
    copay_rate_pct: 20,
    time_modifier: "야간공휴",
  };
  const rest = await http("/api/as-of?" + new URLSearchParams(filters));
  const alternative = await call("get_drg_fees", filters);
  assert.equal(alternative.fees[0].stay_days, 2);
  assert.deepEqual(await rest.json(), alternative);
});

test("Night DRG lookup dates and payer calculation survive REST and MCP", async () => {
  const args = {
    code: "C05101", as_of: "2023-12-31", facility_tier: "종합병원",
    time_modifier: "야간공휴", stay_days: 30, copay_rate_pct: 20,
  };
  for (const known_at of ["2026-12-28", "2026-12-29"]) {
    const params = { ...args, known_at };
    const result = await call("get_drg_fees", params);
    const rest = await http("/api/as-of?" + new URLSearchParams(params));
    assert.deepEqual(await rest.json(), result);
    if (known_at === "2026-12-28") {
      assert.equal(result.status, "no_match");
      assert.deepEqual(result.fees, []);
      continue;
    }
    assert.equal(result.fees.length, 1);
    const [fee] = result.fees;
    citation(fee);
    assert.equal(fee.total_krw, 5998000);
    assert.equal(fee.patient_krw, 1299680);
    assert.equal(fee.insurer_krw, 4698320);
    assert.equal(fee.insurer_calculation, "total_krw - patient_krw");
    assert.equal(fee.published_at, known_at);
    assert.equal(new URL(fee.source_url).searchParams.get("ipatDdcnt"), "30");
  }
});

test("Bad dates and mixed filters fail, missing fees have no invented citation", async () => {
  const args = { code: "C05100", as_of: "2027-02-29" };
  assert.equal((await rpc("tools/call", { name: "get_drg_fees", arguments: args })).isError, true);
  assert.equal(
    (await http("/api/as-of?code=C05100&as_of=2027-01-01&entity_id=disease:rvo")).status,
    400,
  );
  const empty = await call("get_drg_fees", {
    code: "C05100",
    as_of: "1900-01-01",
  });
  assert.equal(empty.status, "no_match");
  assert.deepEqual(empty.fees, []);
});

test("Source freshness records and health probe the compiled database", async () => {
  const { sources } = await call("get_source_freshness");
  const source = sources.find((s) => s.source_id === "hira_drg");
  assert.ok(source.last_success_at && source.last_attempt_at);
  citation(source.last_retrieved_artifact);
  const health = await http("/api/health");
  assert.equal(health.headers.get("TDM-Reservation"), "1");
  assert.equal((await health.json()).status, "ok");
});

test("Specialty event filter excludes shared endpoints, OHT includes omidenepag, and 2026-06 cutoff shows 2026 IOL deduction", async () => {
  for (const subspecialty of ["cataract_refractive", "oncology_trauma"]) {
    const { events } = await call("list_policy_events", { subspecialty, limit: 30 });
    assert.ok(events.some((e) => e.event_id === "mohw-notice-2026-243"));
    assert.ok(!events.some((e) => e.event_id === "nhis-copay-2026-09-15"),
      "Sharing a copay guideline must not attach unrelated registrations to a specialty");
  }
  const { events: neuroEvents } = await call("list_policy_events", {
    subspecialty: "neuro_oph",
    limit: 30,
  });
  const neuroIds = neuroEvents.map((e) => e.event_id);
  for (const leaked of ["pubmed-40876598", "pubmed-41223900", "study-27602665"]) {
    assert.ok(!neuroIds.includes(leaked), `Shared endpoint leaked ${leaked} into neuro_oph`);
  }
  assert.ok(neuroIds.some((id) => id.includes("nmosd") || id.includes("mogad") || id.includes("2026-269")));

  const oht = await call("get_crosswalk_as_of", {
    entity_id: "disease:ocular_hypertension",
    as_of: "2026-11-05",
  });
  assert.ok(
    oht.assertions.some((a) => a.assertion_id === "omidenepag-oht" && a.subject_entity_id === "drug:omidenepag_isopropyl"),
  );

  const rest = await http("/api/as-of?entity_id=disease:cataract&as_of=2026-06-01&known_at=2026-06-01");
  assert.equal(rest.status, 200);
  assert.equal(rest.headers.get("TDM-Reservation"), "1");
  assert.equal(rest.headers.get("Cache-Control"), "public, max-age=300");
  const cat = await rest.json();
  assert.ok(cat.assertions.some((a) => a.assertion_id === "cataract-iol-2026"));
  assert.ok(!cat.assertions.some((a) => a.assertion_id === "cataract-iol-2027"));
});

test("Anthropic and Claude clients are blocked with 403 on HTTP and MCP", async () => {
  for (const ua of ["ClaudeBot/1.0", "anthropic-ai", "Claude-User/1.0"]) {
    const res = await http("/api/health", { headers: { "User-Agent": ua } });
    assert.equal(res.status, 403);
    assert.equal(res.headers.get("TDM-Reservation"), "1");
  }
  const mcpRes = await post({
    id: 99,
    method: "initialize",
    params: {
      protocolVersion: "2025-11-25",
      capabilities: {},
      clientInfo: { name: "claude-desktop", version: "1.0" },
    },
  });
  assert.equal(mcpRes.status, 403);
  assert.equal(mcpRes.headers.get("TDM-Reservation"), "1");

  const allowed = await http("/api/health", { headers: { "User-Agent": "oph-verifier/1.0" } });
  assert.equal(allowed.status, 200);
});

test("DRG early end only applies once published, bounded by the original schedule", async () => {
  const args = {
    code: "C05100",
    facility_tier: "의원",
    copay_rate_pct: 10,
    as_of: "2026-12-01",
    known_at: "2026-11-29",
  };
  const original = await call("get_drg_fees", args);
  assert.equal(original.fees[0].effective_to, "2026-12-31");
  assert.equal(original.fees[0].end_observed_at, null);
  assert.equal(original.fees[0].scheduled_to, null);
  assert.deepEqual(
    await (await http("/api/as-of?" + new URLSearchParams(args))).json(),
    original,
  );
  for (const change of [{ known_at: "2026-11-30" }, { as_of: "2027-01-01" }]) {
    const result = await call("get_drg_fees", { ...args, ...change });
    assert.equal(result.status, "no_match");
  }
});

test("list_policy_events known_at filters events, attachments, and redacts future corrected_at", async () => {
  const early = await call("list_policy_events", {
    subspecialty: "cataract_refractive",
    known_at: "2026-12-17",
    limit: 30,
  });
  const drg261 = early.events.find((e) => e.event_id === "mohw-notice-2026-261");
  assert.ok(drg261);
  assert.ok(drg261.artifacts.every((a) => a.published_at <= "2026-12-17"));
  assert.ok(!drg261.artifacts.some((a) => a.published_at === "2026-12-28"));
  assert.ok(early.events.every((e) => e.issued_at <= "2026-12-17"));

  // Real DB check: known_at suppresses events with zero visible artifacts, derives historical lifecycle_stage, and omits helper columns.
  const febReal = await call("list_policy_events", {
    known_at: "2026-02-19",
    limit: 30,
  });
  assert.ok(febReal.events.every((e) => e.artifacts.length > 0));
  assert.ok(febReal.events.every((e) => !("superseded_known" in e)));
  const pilotBefore = febReal.events.find((e) => e.event_id === "fss-kma-pilot-2026-02");
  assert.ok(pilotBefore);
  assert.equal(pilotBefore.lifecycle_stage, "effective_current");
  const decReal = await call("list_policy_events", {
    subspecialty: "cataract_refractive",
    known_at: "2026-12-29",
    limit: 30,
  });
  const pilotAfter = decReal.events.find((e) => e.event_id === "fss-kma-pilot-2026-02");
  if (pilotAfter) {
    assert.equal(pilotAfter.lifecycle_stage, "superseded");
  }

  // Reject workflow:* in get_crosswalk_as_of (MCP + REST).
  const rejectedCrosswalk = await rpc("tools/call", {
    name: "get_crosswalk_as_of",
    arguments: {
      entity_id: "workflow:indemnity_medical_consultation",
      as_of: "2027-03-15",
    },
  });
  assert.equal(rejectedCrosswalk.isError, true);
  const rejectedRest = await http(
    "/api/as-of?entity_id=workflow:indemnity_medical_consultation&as_of=2027-03-15",
  );
  assert.equal(rejectedRest.status, 400);

  // Synthetic DB test for corrected_at redaction, historical lifecycle_stage, zero-artifact suppression, and get_workflow_as_of (MCP + REST).
  const mem = new DatabaseSync(":memory:");
  try {
    mem.exec(readFileSync(new URL("../../build/d1-schema.sql", import.meta.url), "utf8"));
    const sha1 = "1".repeat(64);
    const sha2 = "2".repeat(64);
    const sha3 = "3".repeat(64);
    const sha4 = "4".repeat(64);
    mem.exec(`
      INSERT INTO sources VALUES ('fsc', '2026-12-29T00:00:00Z', '2026-12-29T00:00:00Z', 'ok');
      INSERT INTO entities VALUES ('workflow:indemnity_medical_consultation', 'workflow', '실손 의료자문', 'Indemnity Medical Consultation', '{}', NULL, NULL);
      INSERT INTO specialties VALUES ('workflow:indemnity_medical_consultation', 'cataract_refractive');
      INSERT INTO events VALUES
        ('fsc-wf-2026-02', 'financial_regulatory_policy', NULL, NULL, 'superseded', 'notable_update', '후속 대체 요약', NULL, NULL, '2026-02-01', '2026-02-01', 'day', '2026-12-31', '2026-06-15', NULL, '["cataract_refractive"]'),
        ('fsc-wf-2026-delayed', 'financial_regulatory_policy', NULL, NULL, 'effective_current', 'notable_update', NULL, NULL, NULL, '2026-02-10', '2026-02-10', 'day', NULL, NULL, NULL, '["cataract_refractive"]'),
        ('fsc-wf-2026-12', 'financial_regulatory_policy', NULL, NULL, 'approved_pending_effective', 'practice_or_billing_changing', NULL, NULL, NULL, '2026-12-15', '2027-03-01', 'month', NULL, NULL, 'fsc-wf-2026-02', '["cataract_refractive"]');
      INSERT INTO artifacts VALUES
        ('art-feb', 'fsc-wf-2026-02', 'fsc', 'press_release', 'https://example.org/feb', 'feb.pdf', 1, '${sha1}', '2026-02-01T00:00:00Z', '2026-02-01', 'kogl_1', 'FSC', 1),
        ('art-delayed', 'fsc-wf-2026-delayed', 'fsc', 'press_release', 'https://example.org/delayed', 'delayed.pdf', 1, '${sha4}', '2026-02-25T00:00:00Z', '2026-02-25', 'kogl_1', 'FSC', 1),
        ('art-dec', 'fsc-wf-2026-12', 'fsc', 'press_release', 'https://example.org/dec', 'dec.pdf', 1, '${sha2}', '2026-12-20T00:00:00Z', '2026-12-20', 'kogl_1', 'FSC', 1),
        ('art-excl', 'fsc-wf-2026-02', 'fsc', 'regulatory_guidance', 'https://example.org/excl', 'excl.pdf', 1, '${sha3}', '2026-02-01T00:00:00Z', '2026-02-01', 'kogl_1', 'FSC', 1);
      INSERT INTO evidence VALUES
        ('ev-feb', 'art-feb', '${sha1}', 'regulatory_policy', '1.', 'new', NULL, '{"actor":"insurer","applicable_settings":["outpatient"],"applicable_tiers":["의원","병원"],"applies_to_ophthalmology":true,"authority_type":"operational_guidance","scope":"workflow_rule"}'),
        ('ev-dec', 'art-dec', '${sha2}', 'regulatory_policy', '1.', 'substantive_change', 'ev-feb', '{"actor":"insurer","applicable_settings":["outpatient"],"applicable_tiers":["상급종합"],"applies_to_ophthalmology":true,"authority_type":"administrative_rule","scope":"workflow_rule"}'),
        ('ev-excl', 'art-excl', '${sha3}', 'regulatory_policy', '2.', 'new', NULL, '{"actor":"provider","applicable_settings":["inpatient"],"applicable_tiers":["의원"],"applies_to_ophthalmology":false,"authority_type":"operational_guidance","scope":"workflow_rule"}');
      INSERT INTO evidence_entities VALUES
        ('ev-feb', 'workflow:indemnity_medical_consultation'),
        ('ev-dec', 'workflow:indemnity_medical_consultation'),
        ('ev-excl', 'workflow:indemnity_medical_consultation');
      INSERT INTO claim_spans VALUES
        ('ev-feb', 1, 'p.1', 'feb', '${sha1}'),
        ('ev-dec', 1, 'p.1', 'dec', '${sha2}'),
        ('ev-excl', 1, 'p.2', 'excl', '${sha3}');
      INSERT INTO assertions VALUES
        ('wf-r1-feb', 'workflow:indemnity_medical_consultation', NULL, 'real_world_practice', '{"rule_key":"panel_rule"}', '2026-02-01', 'day', NULL, '2026-02-01', NULL, 'verified', '기존 자문 규정', '[]', '[]'),
        ('wf-r1-mar', 'workflow:indemnity_medical_consultation', NULL, 'real_world_practice', '{"rule_key":"panel_rule"}', '2027-03-01', 'month', NULL, '2026-12-15', NULL, 'verified', '개정 자문 규정', '[]', '[]'),
        ('wf-r2-excl', 'workflow:indemnity_medical_consultation', NULL, 'real_world_practice', '{"rule_key":"non_oph_pilot"}', '2026-02-01', 'day', NULL, '2026-02-01', NULL, 'verified', '비안과 시범 규정', '[]', '[]');
      INSERT INTO assertion_evidence VALUES
        ('wf-r1-feb', 'ev-feb', 'support'),
        ('wf-r1-mar', 'ev-dec', 'support'),
        ('wf-r2-excl', 'ev-excl', 'support');
    `);
    const memDB = {
      prepare(sql) {
        const stmt = mem.prepare(sql);
        let values = [];
        return {
          bind(...args) {
            values = args;
            return this;
          },
          all() {
            return { results: stmt.all(...values) };
          },
        };
      },
    };
    const memFetch = (path, init) =>
      worker.fetch(new Request("https://worker.test" + path, init), { DB: memDB });
    const memRpc = async (name, args) => {
      const r = await memFetch("/mcp", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name, arguments: args } }),
      });
      assert.equal(r.status, 200);
      return (await r.json()).result;
    };
    const memCall = async (name, args) => {
      const result = await memRpc(name, args);
      assert.equal(result.isError, false, JSON.stringify(result.content));
      return result.structuredContent;
    };

    // get_crosswalk_as_of must reject workflow:* entities rather than leaking excluded items.
    const wfCrosswalk = await memRpc("get_crosswalk_as_of", {
      entity_id: "workflow:indemnity_medical_consultation",
      as_of: "2027-03-15",
    });
    assert.equal(wfCrosswalk.isError, true);

    // At 2026-02-19: delayed-artifact event suppressed (no 0-artifact rows),
    // and fsc-wf-2026-02 is effective_current (not yet superseded).
    const feb19 = await memCall("list_policy_events", {
      known_at: "2026-02-19",
    });
    assert.deepEqual(feb19.events.map((e) => e.event_id), ["fsc-wf-2026-02"]);
    assert.ok(feb19.events.every((e) => e.artifacts.length > 0));
    assert.equal(feb19.events[0].lifecycle_stage, "effective_current");
    assert.ok(!("superseded_known" in feb19.events[0]));

    // On 2026-12-15 (successor issued_at=12-15, but its first artifact published_at=12-20):
    // successor is still hidden, so predecessor MUST remain effective_current with redacted end/summary.
    const dec15 = await memCall("list_policy_events", {
      known_at: "2026-12-15",
    });
    assert.equal(dec15.events.find((e) => e.event_id === "fsc-wf-2026-12"), undefined);
    const febBeforeSuccessorPub = dec15.events.find((e) => e.event_id === "fsc-wf-2026-02");
    assert.equal(febBeforeSuccessorPub.lifecycle_stage, "effective_current");
    assert.equal(febBeforeSuccessorPub.effective_to, null);
    assert.equal(febBeforeSuccessorPub.before_vs_after_ko, null);
    assert.ok(febBeforeSuccessorPub.gap_flags.includes("summary_redacted_for_known_at"));
    assert.ok(!("superseded_known" in febBeforeSuccessorPub));

    // On 2026-12-20 (when successor artifact is public): predecessor becomes superseded.
    const dec20 = await memCall("list_policy_events", {
      known_at: "2026-12-20",
    });
    assert.ok(dec20.events.find((e) => e.event_id === "fsc-wf-2026-12"));
    const febAfterSupersede = dec20.events.find((e) => e.event_id === "fsc-wf-2026-02");
    assert.equal(febAfterSupersede.lifecycle_stage, "superseded");
    assert.equal(febAfterSupersede.effective_to, "2026-12-31");
    assert.ok(!("superseded_known" in febAfterSupersede));

    const beforeCorrection = await memCall("list_policy_events", {
      known_at: "2026-06-01",
    });
    const febBeforeCorrection = beforeCorrection.events.find(
      (e) => e.event_id === "fsc-wf-2026-02",
    );
    assert.equal(febBeforeCorrection.corrected_at, null);
    assert.equal(febBeforeCorrection.lifecycle_stage, "effective_current");

    const afterCorrection = await memCall("list_policy_events", {
      known_at: "2026-06-15",
    });
    const febAfterCorrection = afterCorrection.events.find(
      (e) => e.event_id === "fsc-wf-2026-02",
    );
    assert.equal(febAfterCorrection.corrected_at, "2026-06-15");

    // Month-precision transition: March returns both predecessor and uncertain successor; exclusions separated
    const march = await memCall("get_workflow_as_of", {
      workflow_id: "workflow:indemnity_medical_consultation",
      as_of: "2027-03-15",
    });
    assert.equal(march.status, "ok");
    assert.deepEqual(march.assertions.map((a) => a.assertion_id), ["wf-r1-feb", "wf-r1-mar"]);
    assert.deepEqual(march.exclusions.map((a) => a.assertion_id), ["wf-r2-excl"]);
    assert.ok(march.gap_flags.includes("commencement_date_month_only"));
    assert.ok(march.gap_flags.includes("ophthalmology_excluded"));
    const marRule = march.assertions.find((a) => a.assertion_id === "wf-r1-mar");
    assert.equal(marRule.effective_date_uncertain, true);
    assert.equal(marRule.commencement_window, "2027-03");

    // April: predecessor ended, successor definitively active
    const april = await memCall("get_workflow_as_of", {
      workflow_id: "workflow:indemnity_medical_consultation",
      as_of: "2027-04-01",
    });
    assert.deepEqual(april.assertions.map((a) => a.assertion_id), ["wf-r1-mar"]);
    assert.equal(april.assertions[0].effective_date_uncertain, false);
    assert.ok(!april.assertions[0].gap_flags.includes("commencement_date_month_only"));

    // Tier filter & REST parity
    const clinic = await memCall("get_workflow_as_of", {
      workflow_id: "workflow:indemnity_medical_consultation",
      as_of: "2027-03-15",
      facility_tier: "의원",
    });
    assert.deepEqual(clinic.assertions.map((a) => a.assertion_id), ["wf-r1-feb"]);
    assert.deepEqual(clinic.exclusions.map((a) => a.assertion_id), ["wf-r2-excl"]);
    const restRes = await memFetch(
      "/api/as-of?" +
        new URLSearchParams({
          workflow_id: "workflow:indemnity_medical_consultation",
          as_of: "2027-03-15",
          facility_tier: "의원",
        }),
    );
    assert.equal(restRes.status, 200);
    assert.deepEqual(await restRes.json(), clinic);
  } finally {
    mem.close();
  }

  // Real compiled DB: at known_at=2026-02-18, managed benefit (eff. 2026-02-19) is still pending
  // and fss-kma-pilot-2026-02 exposes no retroactive effective_to and is not yet superseded.
  const realFeb18 = await call("list_policy_events", {
    known_at: "2026-02-18",
    limit: 30,
  });
  const managedFeb18 = realFeb18.events.find(
    (e) => e.event_id === "law-managed-benefit-2026",
  );
  assert.ok(managedFeb18);
  assert.equal(managedFeb18.lifecycle_stage, "approved_pending_effective");
  assert.ok(managedFeb18.artifacts.length > 0);
  const kmaFeb18 = realFeb18.events.find(
    (e) => e.event_id === "fss-kma-pilot-2026-02",
  );
  assert.ok(kmaFeb18);
  assert.equal(kmaFeb18.lifecycle_stage, "effective_current");
  assert.equal(kmaFeb18.effective_to, null);
  assert.equal(kmaFeb18.before_vs_after_ko, null);
  assert.ok(kmaFeb18.gap_flags.includes("summary_redacted_for_known_at"));

  // Superseded billing notice without explicit supersedes_event_id link must stay
  // superseded after its end was observed (not resurrect as effective_current),
  // while remaining effective_current before end_observed_at.
  const apr27 = await call("list_policy_events", {
    known_at: "2026-04-27",
    subspecialty: "cataract_refractive",
    limit: 30,
  });
  const notice151After = apr27.events.find(
    (e) => e.event_id === "mohw-notice-2025-151",
  );
  assert.ok(notice151After);
  assert.equal(notice151After.lifecycle_stage, "superseded");
  assert.equal(notice151After.effective_to, "2026-04-26");

  const apr20 = await call("list_policy_events", {
    known_at: "2026-04-20",
    subspecialty: "cataract_refractive",
    limit: 30,
  });
  const notice151Before = apr20.events.find(
    (e) => e.event_id === "mohw-notice-2025-151",
  );
  assert.ok(notice151Before);
  assert.equal(notice151Before.lifecycle_stage, "effective_current");
  assert.equal(notice151Before.effective_to, null);
  assert.equal(notice151Before.before_vs_after_ko, null);
  assert.ok(notice151Before.gap_flags.includes("summary_redacted_for_known_at"));

  // Historical event summary must not leak future corrections published after known_at.
  const feb21Glaucoma = await call("list_policy_events", {
    known_at: "2022-02-21",
    subspecialty: "glaucoma",
    limit: 30,
  });
  const notice41Before = feb21Glaucoma.events.find(
    (e) => e.event_id === "mohw-notice-2022-41",
  );
  assert.ok(notice41Before);
  assert.equal(notice41Before.corrected_at, null);
  assert.equal(notice41Before.before_vs_after_ko, null);
  assert.ok(notice41Before.gap_flags.includes("summary_redacted_for_known_at"));

  const feb23Glaucoma = await call("list_policy_events", {
    known_at: "2022-02-23",
    subspecialty: "glaucoma",
    limit: 30,
  });
  const notice41After = feb23Glaucoma.events.find(
    (e) => e.event_id === "mohw-notice-2022-41",
  );
  assert.ok(notice41After);
  assert.equal(notice41After.corrected_at, "2022-02-23");

  // Unrelated intermediate price-change end_observed_at (2012-03-13) must NOT
  // leak a future delisting effective_to (2018-10-31) on known_at=2012-03-13.
  const mar13_2012 = await call("list_policy_events", {
    known_at: "2012-03-13",
    limit: 30,
  });
  const notice2012_20 = mar13_2012.events.find(
    (e) => e.event_id === "mohw-notice-2012-20",
  );
  assert.ok(notice2012_20);
  assert.equal(notice2012_20.lifecycle_stage, "effective_current");
  assert.equal(notice2012_20.effective_to, null);
  assert.equal(notice2012_20.before_vs_after_ko, null);
  assert.ok(notice2012_20.gap_flags.includes("summary_redacted_for_known_at"));

  // effective_current event with a later-announced effective_to (mohw-notice-2026-239,
  // end_observed_at=2026-12-28) must redact effective_to before 2026-12-28 and show it on 2026-12-28.
  const dec27 = await call("list_policy_events", {
    known_at: "2026-12-27",
    subspecialty: "glaucoma",
    limit: 30,
  });
  const notice239Before = dec27.events.find(
    (e) => e.event_id === "mohw-notice-2026-239",
  );
  assert.ok(notice239Before);
  assert.equal(notice239Before.effective_to, null);
  assert.ok(notice239Before.gap_flags.includes("summary_redacted_for_known_at"));

  const dec28 = await call("list_policy_events", {
    known_at: "2026-12-28",
    subspecialty: "glaucoma",
    limit: 30,
  });
  const notice239After = dec28.events.find(
    (e) => e.event_id === "mohw-notice-2026-239",
  );
  assert.ok(notice239After);
  assert.equal(notice239After.effective_to, "2026-12-31");
});

test("Cross-cutting workflows serve claims 30d trap, patient safety tier filter, legal duties, and visual disability", async () => {
  const claims = await call("get_workflow_as_of", {
    workflow_id: "workflow:claims_mechanics",
    as_of: "2027-01-01",
    setting: "patient_fee_verification_appeal",
  });
  assert.equal(claims.status, "ok");
  assert.deepEqual(
    claims.assertions.map((a) => a.assertion_id),
    ["wf-claims-patient-verify-30d-trap"],
  );
  const claimsRest = await http(
    "/api/as-of?" +
      new URLSearchParams({
        workflow_id: "workflow:claims_mechanics",
        as_of: "2027-01-01",
        setting: "patient_fee_verification_appeal",
      }),
  );
  assert.equal(claimsRest.status, 200);
  assert.deepEqual(await claimsRest.json(), claims);

  const clinicSafety = await call("get_workflow_as_of", {
    workflow_id: "workflow:patient_safety_kops",
    as_of: "2027-01-01",
    facility_tier: "의원",
  });
  assert.deepEqual(
    clinicSafety.assertions.map((a) => a.assertion_id).sort(),
    [
      "wf-safety-autonomous-reporting-protections",
      "wf-safety-kops-ophtho-alerts",
      "wf-safety-small-facility-exemption",
    ],
  );

  const tertiarySafety = await call("get_workflow_as_of", {
    workflow_id: "workflow:patient_safety_kops",
    as_of: "2027-01-01",
    facility_tier: "상급종합",
  });
  assert.deepEqual(
    tertiarySafety.assertions.map((a) => a.assertion_id).sort(),
    [
      "wf-safety-autonomous-reporting-protections",
      "wf-safety-committee-personnel-hospital",
      "wf-safety-kops-ophtho-alerts",
      "wf-safety-mandatory-reporting-hospital",
    ],
  );

  const generalAuto = await call("get_workflow_as_of", {
    workflow_id: "workflow:patient_safety_kops",
    as_of: "2027-01-01",
    facility_tier: "종합병원",
    setting: "autonomous_safety_reporting",
  });
  assert.deepEqual(
    generalAuto.assertions.map((a) => a.assertion_id),
    ["wf-safety-autonomous-reporting-protections"],
  );
  const generalAutoRest = await http(
    "/api/as-of?" +
      new URLSearchParams({
        workflow_id: "workflow:patient_safety_kops",
        as_of: "2027-01-01",
        facility_tier: "종합병원",
        setting: "autonomous_safety_reporting",
      }),
  );
  assert.equal(generalAutoRest.status, 200);
  assert.deepEqual(await generalAutoRest.json(), generalAuto);

  const legal = await call("get_workflow_as_of", {
    workflow_id: "workflow:legal_duties_consent",
    as_of: "2027-01-01",
  });
  assert.equal(legal.assertions.length, 5);
  const legalRest = await http(
    "/api/as-of?" +
      new URLSearchParams({
        workflow_id: "workflow:legal_duties_consent",
        as_of: "2027-01-01",
      }),
  );
  assert.equal(legalRest.status, 200);
  assert.deepEqual(await legalRest.json(), legal);

  const disability = await call("get_workflow_as_of", {
    workflow_id: "workflow:visual_disability",
    as_of: "2027-01-01",
  });
  assert.equal(disability.assertions.length, 5);

  // Assistive devices rule must be active throughout 2026 after 2026-03-25 on both MCP and REST.
  const nov2026 = await call("get_workflow_as_of", {
    workflow_id: "workflow:visual_disability",
    as_of: "2026-11-01",
    setting: "assistive_devices",
  });
  assert.deepEqual(
    nov2026.assertions.map((a) => a.assertion_id),
    ["wf-disability-assistive-devices"],
  );
  const nov2026Rest = await http(
    "/api/as-of?" +
      new URLSearchParams({
        workflow_id: "workflow:visual_disability",
        as_of: "2026-11-01",
        setting: "assistive_devices",
      }),
  );
  assert.equal(nov2026Rest.status, 200);
  assert.deepEqual(await nov2026Rest.json(), nov2026);

  // KOPS alert #27 must redact Jan 28, 2021 joint-release summary on known_at=2020-12-12
  // and reveal both attachments + summary on known_at=2021-01-28.
  const dec12 = await call("list_policy_events", {
    known_at: "2020-12-12",
    limit: 30,
  });
  const kopsBefore = dec12.events.find(
    (e) => e.event_id === "kops-alert-2020-endophthalmitis",
  );
  assert.ok(kopsBefore);
  assert.equal(kopsBefore.before_vs_after_ko, null);
  assert.ok(kopsBefore.gap_flags.includes("summary_redacted_for_known_at"));
  assert.deepEqual(
    kopsBefore.artifacts.map((a) => a.artifact_id),
    ["kops-alert-480-pdf"],
  );

  const jan28 = await call("list_policy_events", {
    known_at: "2021-01-28",
    limit: 30,
  });
  const kopsAfter = jan28.events.find(
    (e) => e.event_id === "kops-alert-2020-endophthalmitis",
  );
  assert.ok(kopsAfter);
  assert.match(kopsAfter.before_vs_after_ko ?? "", /136건/);
  assert.deepEqual(
    kopsAfter.artifacts.map((a) => a.artifact_id).sort(),
    ["kops-alert-480-joint-2021-pdf", "kops-alert-480-pdf"],
  );
});
