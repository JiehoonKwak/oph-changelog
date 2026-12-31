# `oph-changelog` Verification Feature Map

## 1. Provenance, Public Hygiene & Bi-Temporal Engine

- Covers: `src/oph_changelog/*.py`, `data/**`, `content/**`, `tests/**` @ 1c48a4d
- Tier: script
- Positive control: `uv run oph verify && uv run pytest -q && uv run oph compile` exits 0 across all 9 subspecialties, and emits SQLite + Parquet + web JSON + D1 SQL within the 50,000-row budget.
- Negative control: Injecting a missing `claim_spans` locator, unconditional coverage claim over a linked denial precedent, local personal-workflow path leak, or failed-source clinical record deletion causes `uv run pytest -q` / `oph verify` to exit non-zero.

For direct PDF, HWP, HWPX, XLS, XLSX and ZIP attachments, run `uv run oph verify --recheck mohw-222-annex mohw-222-comparison` with the affected artifact IDs. Expect matching SHA-256 values for the downloaded bytes. The test `test_download_recheck_detects_a_wrong_attachment_even_with_a_good_digest` substitutes a different download without changing the pinned digest and expects a mismatch. A transport failure leaves the link unconfirmed. Recheck the source and locator before accepting a replacement digest.

For `material_list` XLSX files, `uv run oph verify --recheck mohw-2020-252-glaucoma` also compares every cited `sheet!cell` value after the digest matches. Use the exact tab name and a separate locator per header, code, price or date. Identical values in consecutive rows of one column may share a locator such as `I군!B2:B6`. Recheck compares each cell, including the interior rows. A metadata-only HIRA note can cite a standalone ISO date or percentage. Run `test_material_recheck_rejects_the_wrong_column_in_a_matching_file` for the base vs FX-adjusted ceiling case. XLS files have digest checks only. Verify that the cited column applies to the service date and product separately.

## 2. Additive D1 Sync, Worker REST & MCP Interface

- Covers: `worker/**`, `src/oph_changelog/compile_db.py`, `.github/deploy-cf.sh` @ 324ea5e
- Tier: script
- Positive control: `uv run oph compile && (cd worker && npm run typecheck && npm test)` passes all MCP handshake, bi-temporal cutoff, specialty-filter, source-freshness, and Anthropic/Claude HTTP 403 blocking tests.
- Negative control: Sending `User-Agent: ClaudeBot/1.0` or MCP `clientInfo.name: "claude-desktop"` must return HTTP `403`; leaking shared endpoint studies into `neuro_oph` or failing to emit `ALTER TABLE ... ADD COLUMN` against an older schema DB must fail tests.
- Deployment guard: Run `uv run pytest -q tests/invariants/test_contract.py -k d1_daily_budget`. Prepend `build/d1-reserve.sql` to the deployed SQL. A no-op has no reservation. Crossing the UTC-day limit must fail before content changes. The next day starts a new tally.

## 3. Living Reference Web UI & Failure Transparency

- Covers: `web/**`, `content/**`, `data/**` @ 324ea5e
- Tier: render
- Positive control: `uv run oph compile && (cd web && npm run build && npm run test:ui)` renders all 12 static pages across `1440px` and `390px` in light and dark themes with zero console/page errors, accurate `as-of` / `known-at` transitions, DRG fee table/chart accuracy (`1,037,190`), and clickable precedent citations.
- For 2023 C05100/C05101 general hospital night or holiday stays at 20%, retain the workbook gap under a same-day cutoff. Retrospective results link the matching HIRA lookup for each stay length and label the calculated insurer share. Check the source-generation boundary in `tests/recall/test_engine.py` and `worker/test/worker.test.mjs`. `tests/recall/test_drg.py` compares all available cached responses with their exact columns.
- Negative control: Simulated `upstream-failure` in a clean worktree (`test_real_cli_clean_checkout_with_baseline_and_astro_failure_render`) fails without `--baseline` and renders visible `수집 실패` + `시도` status on `/sources/index.html` with `--baseline`.

## 4. Deterministic Signal Collection & Clause Diff CLI

- Covers: `src/oph_changelog/signals.py`, `src/oph_changelog/freshness.py`, `src/oph_changelog/cli.py` @ 1c48a4d
- Tier: script
- Positive control: `uv run oph sources` outputs the complete source registry with upstream license classes and `required` tiers; `uv run oph diff-clauses` distinguishes `carry_forward`, `editorial_wording`, and `substantive_change`; `uv run oph fetch-signals --state /tmp/state.json --receipt /tmp/receipt.json --sources hira_notices nhis_copay` paginates past page 2 until crossing the overlap window, writes a `schema_version: 1` receipt, classifies a repeat unchanged run as `no_change`, and `--retry-failed` retries only failed sources or partitions.
- HIRA case index: Run `uv run oph fetch-signals --sources hira_case_reviews --since 2020-01-01`. Check `errors` first. Verify the 2024-08-30 DME release and both 2024-10-31 Luxturna registration numbers. Only dated title matches and links are signals. An incomplete index must produce a source error even if no ophthalmic titles match.
- Negative control: Requesting an unknown `source_id` fails with a clear non-zero exit; hitting `--max-pages` before crossing the cutoff records `coverage_gap` without advancing `last_success_at` or setting `is_clean_no_op: true`; flipping a restricted dispute or committee source's `private_fulltext_only` flag to `False` fails `test_source_registry_marks_restricted_sources_private_fulltext_only`.
