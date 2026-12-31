---
name: verify-oph-changelog
description: "Self-contained verification skill and feature map for oph-changelog: deterministic provenance/recall/D1-migration checks, browser UI rendering verification, Worker/MCP contract tests, and live deployment verification."
---

# Verify `oph-changelog`

Run this self-contained verification flow from the repository root before opening or merging a PR. Build and test offline after setup. Live source and deployment checks run separately.

## 1. Setup & Doctor

```sh
uv sync --locked
(cd worker && npm ci)
(cd web && npm ci)
uv run oph sources >/dev/null && uv run oph check-sources --dry-run
```

## 2. Deterministic Script Checks

- Covers: `src/oph_changelog/**`, `data/**`, `content/**`, `tests/**`, `worker/**`, `.github/deploy-cf.sh` @ 1c48a4d
- Tier: script
- Positive control: `uv run ruff check src tests && uv run oph verify && uv run pytest -q && uv run oph compile && (cd worker && npm run typecheck && npm test)` exits 0 across all 9 subspecialties, additive D1 migrations, MCP/REST endpoints, and Anthropic/Claude HTTP 403 blocking.
- Negative control: Injecting a missing `claim_spans` locator, unconditional coverage over a linked denial precedent, failed-source clinical record deletion, or `User-Agent: ClaudeBot/1.0` receiving 200 fails `oph verify`, `pytest`, or `worker` tests deterministically.

When verifying a checkout that records `status: "upstream-failure"` in `data/events/sources.jsonl`, pass the trusted last published release DB via `--baseline <path>` and `OPH_BASELINE_DB=<path>`.

For new or changed download links, use the [attachment check](features/README.md#1-provenance-public-hygiene--bi-temporal-engine). A matching local file alone cannot validate a published URL.

## 3. Browser & Render Verification

- Covers: `web/**`, `content/**`, `data/**` @ 324ea5e
- Tier: render
- Positive control: `(cd web && npm run build && npm run test:ui)` (after `uv run oph compile` above) builds all 12 static Astro routes and passes Playwright across `1440px` and `390px` in light and dark themes with zero console/page errors, zero horizontal overflow, accurate `as-of`/`known-at` transitions, DRG fee table/chart accuracy (`1,037,190`), and clickable precedent citation anchors.
- Negative control: Simulated `upstream-failure` in a clean worktree (`test_real_cli_clean_checkout_with_baseline_and_astro_failure_render`) rejects compilation without `--baseline` and renders visible `수집 실패` + `시도` status on `/sources/index.html` with `--baseline`.

## 4. Feature Map & Controls

Detailed per-feature verification recipes live in [features/README.md](features/README.md).
