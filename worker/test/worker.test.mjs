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
