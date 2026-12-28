# oph-changelog Agent & Review Contract

## Project Memory & Privacy Boundaries

- **Public-safe files**: `VISION.md`, `AGENTS.md`, `README.md`, `LICENSE` (`MIT-No-Claude-1.0`), `data/`, `content/`, `src/`, `tests/`, `web/`, `worker/`, `.github/`.
- **Strictly local / never commit to GitHub**: `/synced/` (gitignored; holds design discussions in `synced/design/`, raw upstream attachment caches in `synced/raw-cache/`, and scratch scripts).
- **Private clinical overlay**: Personal notes, EyeWiki/textbook/Zotero excerpts, and hospital-specific off-label IRB protocols belong exclusively in the separate private `oph-personal` repository. `oph-changelog` must NEVER import, reference, or bundle files from `oph-personal`.

## Non-Negotiable Constraints

- **License**: Original work is `MIT-No-Claude-1.0` (MIT + No-Claude; excludes Anthropic, PBC and Claude-family models/crawlers/services). Respect upstream rights: Korean Copyright Act Art. 7 (statutes/MOHW notices), KOGL Type 1 (attribution required), KOGL Type 4 & copyrighted literature (metadata, structured numeric facts, and official links only — never mirror full text or raw binary files into Git).
- **Provider restriction**: Keep Anthropic / Claude SDKs, Actions, review bots, and API calls out of the entire repository, and keep Anthropic / Claude crawler & MCP blocking enforced in `web/public/robots.txt` and `worker/src/index.ts`. Use the official OpenAI Codex GitHub App for PR review.
- **Free Tier Discipline**: Architecture targets GitHub Public + Cloudflare Free Tier (Pages + D1 incremental ophthalmology-only upsert + Workers `/mcp`, no R2) + M1 always-on runner for Korean-IP collection and draft PR generation.
- **Python Tooling**: Use `uv` for all Python dependencies and commands. Use `rhwp export-tables --json` (not `export-structure --mode clause`) for HIRA 2-column drug notice HWPs, and decode CP949 filenames in HIRA ZIP archives.

## Code Review Rules

_(Consumed by the official OpenAI Codex GitHub App and human reviewers on every PR.)_

### P0 — Block Merge Immediately

- **Provenance Violation**: Any `EvidenceItem` missing `artifact_id`, `sha256`, or non-empty `claim_spans` locator; any `verified` `Assertion` lacking supporting evidence links.
- **Privacy or Rights Leak**: Any patient-identifying information (PHI/RRN), private `oph-personal` / `synced/` content, EyeWiki/textbook body text, KOGL-4 full-text copy, or raw upstream `.hwp`/`.pdf`/`.xlsx` binary committed to tracked Git.
- **Unverified Clinical/Billing Overclaim**: Stating unconditional reimbursement ("급여 가능") when a linked HIRA denial precedent (`공개심의사례`) exists, or asserting coverage for an unverified strength/indication (e.g. inferring Eylea 8mg RVO reimbursement from a 2mg/biosimilar notice without verifying the 8mg notice).
- **Free-Tier Breakage**: Any D1 sync step that performs full-table wipe/re-insert instead of ophthalmology-filtered incremental upsert, risking the 100k daily row-write cap.

### P1 — Require Fix or `needs-doctor-review`

- **Event Duplication / Diff Misclassification**: Creating a separate `PolicyEvent` for a follow-up operational artifact of an existing notice (e.g. `12/28` DRG daily-fee ZIP vs `12/17` `2026-261`), failing to bump `attachment_version` on same-notice revisions (`수정2`), or flagging unchanged carry-forward clauses as `substantive_change`.
- **Bi-Temporal Errors**: Missing or inverted `effective_from`/`effective_to`/`issued_at` dates, or overlapping active assertions for the same `(subject, indication, track, qualifiers)`.
- **Unexplained Financial Estimates**: Presenting base-point × conversion-factor arithmetic as exact claims or clinic profit without comparing against the official HIRA operational daily-fee XLSX and stating assumptions (add-ons, non-covered IOLs, clinic costs).
- **Recall Regression**: Any change that weakens, skips, or fails a fixture in `tests/recall/` or `tests/invariants/`.
