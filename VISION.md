---
status: confirmed
confirmed: 2026-12-30
---

# oph-changelog vision

## Purpose

Provide Korean ophthalmologists—and the author returning to clinical practice in 2028—with a publication-ready, source-available (`MIT-No-Claude-1.0`) Living Reference and changelog covering all ophthalmology subspecialties. It bridges the four-layer gap that causes real clinical and billing friction in Korea: **clinical evidence ↔ MFDS approval ↔ HIRA coverage, review precedents, and fees ↔ real-world practice**, served simultaneously as a readable, chart-led website, versioned SQLite/Parquet datasets, and a live public MCP interface.

## Ideal state

1. **Full ophthalmology living reference with bi-temporal history.** All 9 ophthalmology subspecialties have current-baseline topic pages (`as-of` effective date) backed by normalized entities, 4-layer crosswalks, quantitative fee/dosing models, and linked changelogs; historical data is backfilled continuously as capacity permits.
   - Check (delivery gate): `uv run oph verify` passes with 0 schema, foreign-key, or bi-temporal overlap errors across all 9 subspecialties at baseline (`as-of 2027-01-01`).
2. **Provenance-enforced separation of facts, precedents, and interpretation.** Every factual claim carries a verifiable upstream artifact SHA-256 and exact locator (`claim_spans`); numeric coverage cutoffs are paired with linked HIRA public review precedents (`공개심의사례`) so the site never falsely implies unconditional reimbursement.
   - Check (delivery gate): Planted-fault tests injecting an unsourced fact, a missing locator, or an unlinked denial precedent fail CI deterministically.
3. **High-recall automated daily curation with independent cross-model review.** An always-on Korean-IP runner collects Korean-IP and global open sources, parses attachments (`rhwp`, `openpyxl`), deduplicates follow-up artifacts into single `PolicyEvent`s, performs clause-level diffs separating `substantive_change` from `carry_forward`, and opens structured PRs reviewed by the official OpenAI Codex GitHub App.
   - Check (delivery gate): Golden Clinical Recall Harness passes all verified exemplars (`2026-222` CRVO vs carry-forward nAMD, `2024-235 수정2`, `2024-08-30` macular atrophy denial, `2026-261` + `12/28` DRG ZIP merge + exact `C05100` XLSX fees) and fails when any exemplar invariant is intentionally broken.
4. **Strict public/private separation and `MIT-No-Claude-1.0` rights hygiene.** Original work is licensed under `MIT-No-Claude-1.0` (MIT + No-Claude) with `TDM-Reservation: 1` and explicit Anthropic/Claude exclusions; upstream rights (Korean Copyright Act Art. 7, KOGL Type 1 vs Type 4, publisher copyrights) are strictly enforced; personal/proprietary notes (EyeWiki, textbooks, Zotero, hospital IRB protocols) live exclusively in a separate private `oph-personal` repo merged only locally via SQLite `ATTACH`.
   - Check (delivery gate): CI leak/rights scanner blocks any private overlay path, EyeWiki body text, KOGL-4 full-text copy, raw upstream binary attachment in tracked Git, or PHI pattern.
5. **Zero-card free-tier operation with publication-grade reading UX.** Runs entirely within GitHub Public + Cloudflare Free Tier (Pages + incremental D1 + Workers `/mcp`, no R2) + an always-on scheduled runner, with transparent per-source freshness status and chart-led, zero-slop typography.
   - Check (delivery gate): Desktop and mobile renders pass visual/reading-path review (light default + dark toggle, Pretendard, no KPI tile slop or edge accent bars); live `/mcp` answers `as-of date` queries with provenance; D1 sync stays strictly under 50% of the 100k daily row-write free limit.

## Human in the loop

- **Automated (conditional auto-merge):** Routine deterministic extraction, fee-table updates, and 4-layer source discrepancies (such as MFDS permit withdrawals alongside active HIRA fee rows or code-mapping lags) that agents resolve by cross-checking primary sources and documenting the facts and caveats with provenance, provided the PR passes all CI checks, recall tests, and independent OpenAI Codex GitHub App review with 0 P0/P1 findings.
- **User review required (`needs-doctor-review`):** PRs with unresolved Codex P0/P1 findings, novel clinical practice recommendations or editorial policy shifts that primary sources do not settle, and initial public GitHub repository publication or DNS cutover.

## Preferences

- Never trade away clinical scope or publication-ready quality for a toy MVP.
- Prefer structured entities, graphs, exact tables, and clear conclusions over verbose AI prose.
- Keep Anthropic / Claude models, crawlers, SDKs, Actions, and review bots excluded from the repository and live endpoints, as specified in `LICENSE` and `AGENTS.md`.
