import { z } from "zod";
import { crosswalkTool, feeTool, tools, workflowTool } from "./tools.ts";

const legacy = ["2025-11-25", "2025-06-18", "2025-03-26"];
const modern = "2026-07-28";
const supported = [modern, ...legacy];
const serverInfo = { name: "oph-changelog", version: "0.1.0" };
const capabilities = { tools: {} };
const instructions =
  "Cite source_url, event_id and sha256. Report linked precedents, gap_flags and limitations with any criteria. Empty results do not establish noncoverage.";
const message = z.object({
  jsonrpc: z.literal("2.0"),
  method: z.string(),
  id: z.union([z.string(), z.int()]).optional(),
  params: z.record(z.string(), z.unknown()).default({}),
});
const metadata = z.object({
  "io.modelcontextprotocol/protocolVersion": z.string(),
  "io.modelcontextprotocol/clientInfo": z.object({
    name: z.string(),
    version: z.string(),
  }),
  "io.modelcontextprotocol/clientCapabilities": z.object({}),
});

const tdmHeader = { "TDM-Reservation": "1" };
const blockedClientPattern =
  /(?:^|[^a-z])(?:anthropic|claudebot|claude-web|claude-user|claude-searchbot|claude-code|claude)(?:[^a-z]|$)/i;

function isBlockedClient(value: string | null | undefined) {
  return typeof value === "string" && blockedClientPattern.test(value);
}

function forbiddenClient() {
  return json({ error: "Access denied under MIT-No-Claude-1.0 license" }, 403);
}

function json(body: unknown, status = 200, extra: Record<string, string> = {}) {
  return Response.json(body, { status, headers: { ...tdmHeader, ...extra } });
}
function methodNotAllowed(allow: string) {
  return new Response(null, { status: 405, headers: { ...tdmHeader, Allow: allow } });
}

function decodeName(value: string | null) {
  if (!value?.startsWith("=?base64?") || !value.endsWith("?=")) return value;
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(
      Uint8Array.from(atob(value.slice(9, -2)), (c) => c.charCodeAt(0)),
    );
  } catch (e) {
    if (e instanceof TypeError || (e instanceof DOMException && e.name === "InvalidCharacterError"))
      return null;
    throw e;
  }
}

// A single stateless Streamable HTTP endpoint. No server-initiated messages or GET stream.
async function mcp(request: Request, db: D1Database) {
  const h = request.headers;
  const origin = h.get("Origin");
  if (origin !== null && origin !== new URL(request.url).origin)
    return new Response(null, { status: 403, headers: tdmHeader });
  if (request.method !== "POST") return methodNotAllowed("POST");
  if (h.get("Content-Type")?.split(";")[0].trim().toLowerCase() !== "application/json")
    return new Response(null, { status: 415, headers: tdmHeader });

  let id: string | number | null = null;
  const error = (code: number, message: string, status = 400, data?: object) =>
    json({ jsonrpc: "2.0", id, error: { code, message, data } }, status);
  let body;
  try {
    const reader = request.body?.getReader();
    const decoder = new TextDecoder("utf-8", { fatal: true });
    let payload = "";
    let bytes = 0;
    while (reader) {
      const { done, value } = await reader.read();
      if (done) break;
      bytes += value.byteLength;
      if (bytes > 65536) return error(-32600, "Request too large", 413);
      payload += decoder.decode(value, { stream: true });
    }
    body = JSON.parse(payload + decoder.decode());
  } catch (e) {
    if (e instanceof SyntaxError || e instanceof TypeError) return error(-32700, "Parse error");
    throw e;
  }
  const parsed = message.safeParse(body);
  if (!parsed.success) return error(-32600, "Invalid Request");
  id = parsed.data.id ?? null;
  const { method, params } = parsed.data;
  const version = h.get("MCP-Protocol-Version");
  const meta = metadata.safeParse(params._meta);
  const initClient =
    typeof params.clientInfo === "object" &&
    params.clientInfo !== null &&
    "name" in params.clientInfo &&
    typeof params.clientInfo.name === "string"
      ? params.clientInfo.name
      : null;
  if (
    isBlockedClient(initClient) ||
    (meta.success && isBlockedClient(meta.data["io.modelcontextprotocol/clientInfo"].name))
  ) {
    return forbiddenClient();
  }
  const current = version === modern || meta.success;
  if (
    current &&
    (!meta.success ||
      version !== meta.data["io.modelcontextprotocol/protocolVersion"] ||
      h.get("Mcp-Method") !== method ||
      (method === "tools/call" && decodeName(h.get("Mcp-Name")) !== params.name))
  ) {
    return error(-32020, "MCP header mismatch");
  }
  if (version !== null && !supported.includes(version)) {
    return error(-32022, "Unsupported protocol version", 400, {
      supported,
      requested: version,
    });
  }
  if (id === null) return new Response(null, { status: 202, headers: tdmHeader });

  const result = (value: object) =>
    json({
      jsonrpc: "2.0",
      id,
      result: current
        ? {
            resultType: "complete",
            _meta: { "io.modelcontextprotocol/serverInfo": serverInfo },
            ...value,
          }
        : value,
    });
  switch (method) {
    case "initialize": {
      const requested = params.protocolVersion;
      if (typeof requested !== "string") return error(-32602, "Missing protocolVersion");
      return result({
        protocolVersion: legacy.includes(requested) ? requested : legacy[0],
        serverInfo,
        capabilities,
        instructions,
      });
    }
    case "server/discover":
      return result({
        supportedVersions: supported,
        capabilities,
        instructions,
      });
    case "ping":
      return result({});
    case "tools/list":
      return result({ tools: tools.map((t) => t.definition) });
    case "tools/call": {
      const tool = tools.find((t) => t.definition.name === params.name);
      if (!tool) return error(-32602, "Unknown tool", 200);
      try {
        const structuredContent = await tool.call(
          db,
          params.arguments === undefined ? {} : params.arguments,
        );
        return result({
          structuredContent,
          content: [{ type: "text", text: JSON.stringify(structuredContent) }],
          isError: false,
        });
      } catch (e) {
        if (e instanceof z.ZodError)
          return result({
            isError: true,
            content: [{ type: "text", text: z.prettifyError(e) }],
          });
        return error(-32603, "Database query failed", 500);
      }
    }
    default:
      return error(-32601, "Method not found", current ? 404 : 200);
  }
}

async function rest(url: URL, db: D1Database) {
  try {
    if (url.pathname === "/api/health") {
      const { results } = await db.prepare("SELECT source_id FROM sources LIMIT 1").all();
      return results.length ? json({ status: "ok" }) : json({ status: "unavailable" }, 503);
    }
    const args: Record<string, unknown> = Object.fromEntries(url.searchParams);
    if (Object.keys(args).length !== url.searchParams.size)
      return json({ error: "Specify each parameter only once" }, 400);
    for (const key of ["stay_days", "copay_rate_pct"]) {
      const value = args[key];
      if (typeof value === "string" && /^\d+$/.test(value)) args[key] = Number(value);
    }
    const tool = url.searchParams.has("code")
      ? feeTool
      : url.searchParams.has("workflow_id")
        ? workflowTool
        : crosswalkTool;
    return json(await tool.call(db, args), 200, { "Cache-Control": "public, max-age=300" });
  } catch (e) {
    if (e instanceof z.ZodError) return json({ error: z.prettifyError(e) }, 400);
    return json({ status: "unavailable" }, 503);
  }
}

export default {
  async fetch(request: Request, { DB }: { DB: D1Database }) {
    if (isBlockedClient(request.headers.get("User-Agent"))) return forbiddenClient();
    const url = new URL(request.url);
    if (url.pathname === "/mcp") return mcp(request, DB);
    if (url.pathname !== "/api/as-of" && url.pathname !== "/api/health")
      return json({ error: "Not found" }, 404);
    if (request.method !== "GET") return methodNotAllowed("GET");
    return rest(url, DB);
  },
} satisfies ExportedHandler<{ DB: D1Database }>;
