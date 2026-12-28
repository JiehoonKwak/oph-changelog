# oph-changelog Agent & Review Contract

## Project Purpose & Public Boundary

`oph-changelog` is a **Korean ophthalmology clinical decision changelog & Living Reference**—not a generic news crawler. Its core job is tracking high-impact changes across the four layers that actually affect clinical and billing decisions in Korea: **clinical evidence ↔ MFDS approval ↔ HIRA coverage, review precedents, and fees ↔ real-world practice (including indemnity/medical dispute pitfalls)**.

- **Public-safe files**: `VISION.md`, `AGENTS.md`, `data/AGENTS.md`, `content/AGENTS.md`, `README.md`, `LICENSE` (`MIT-No-Claude-1.0`), `data/`, `content/`, `src/`, `tests/`, `web/`, `worker/`, `.github/`, `.agents/checks.toml`, `.agents/skills/`.
- **Never commit to GitHub**: `/synced/`, local interview records, raw upstream binaries (`.hwp`, `.pdf`, `.xlsx`, `.zip`), personal overlay notes (`oph-personal`), or local machine paths/hostnames/session IDs. Full-text KOGL-4 / copyrighted guidelines (AAO PPP, AJCC, NCCN, 건정심 PDF, FSS/K-MEDI casebooks) belong exclusively in the separate private `oph-personal` repository; this public repository stores only metadata, structured numeric facts, and official links.
- **License & Provider Boundary**: Original work is `MIT-No-Claude-1.0` (Source-Available). Keep Anthropic / Claude SDKs, Actions, review bots, and API calls out of this repository, and keep Anthropic / Claude crawler & MCP blocking enforced in `web/public/robots.txt` and `worker/src/index.ts`.
- **Free Tier & Tooling**: GitHub Public + Cloudflare Free Tier (Pages + incremental ophthalmology-only D1 upsert + Workers `/mcp`, no R2). Use `uv` for Python; use `rhwp export-tables --json` for HIRA 2-column drug notice HWPs and CP949 filename decoding for HIRA ZIP archives.
- **Project CLI & Skills**:
  - CLI (`uv run oph ...`): `verify`, `compile`, `check-sources`, `fetch-signals`, `parse-notice`, `diff-clauses`, `query`, `personal-query`.
  - Curation SOP: `.agents/skills/oph-curate/SKILL.md`
  - Verification skill: `.agents/skills/verify-oph-changelog/SKILL.md`

## Code Review Rules

_(Consumed by the official OpenAI Codex GitHub App. Mechanical checks—privacy/RRN/KOGL-4/binary scanning, schema validation, bi-temporal overlaps, D1 row-write budgets, and formatting—are enforced deterministically by CI `oph verify` and `pytest`. Focus review strictly on substantive correctness, clinical/regulatory accuracy, and real runtime regressions.)_

### P0 — Block Merge Immediately

- **Clinical or Billing Misstatement**: Asserting coverage, approval, or fee figures unsupported by the linked primary source; stating unconditional reimbursement ("급여 가능") when a linked HIRA denial precedent (`공개심의사례`) or exclusion trap exists; or inferring coverage for an unverified strength/indication (e.g., Eylea 8mg RVO from a 2mg/biosimilar notice).
- **Broken Query or Deployment Contract**: Changes to `src/`, `worker/`, `web/`, or `.github/` that return wrong `as-of` / `known-at` results, leak future denials into historical cutoffs, silently drop verified clinical data during an upstream source failure, or break additive D1 schema migration / incremental sync on the live database.

### P1 — Require Fix Before Merge

- **Policy Lifecycle or Diff Misclassification**: Conflating an administrative pre-notice (`proposal_open` / `행정예고`) with an enacted notice (`effective_current` / `고시`), creating a duplicate `PolicyEvent` for a follow-up operational artifact of an existing notice, or flagging unchanged carry-forward clauses as `substantive_change`.
- **Unexplained Financial or Pricing Claims**: Presenting base-point × conversion-factor arithmetic as exact claims or clinic profit, or treating a confidential-rebate public display price (`약가유연계약 표시가`) as actual net acquisition/reimbursement cost.
- **Weakened Verification or Recall Coverage**: Weakening, skipping, or bypassing a fixture in `tests/recall/` or `tests/invariants/` instead of fixing the root cause.

### Explicit Safe Paths (Do Not Flag)

- Do **not** flag `status: "unverified_gap"` assertions that cite `checked_artifact_ids`—explicitly recording a verified gap is intended behavior.
- Do **not** flag `status: "upstream-failure"` in `data/events/sources.jsonl` when previously verified clinical records are preserved untouched.
- Do **not** request speculative defensive code, style nitpicks, or extra privacy/copyright checks already enforced by `src/oph_changelog/verify.py`.
