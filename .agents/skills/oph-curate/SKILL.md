---
name: oph-curate
description: "Editorial SOP and deterministic curation workflow for oph-changelog: high-impact clinical/billing signal triage, 4-layer crosswalk authoring, upstream rights discipline, and wave-based backfill."
---

# oph-changelog Curation Skill

`oph-changelog` is a **Korean ophthalmology clinical decision changelog & Living Reference**, not a generic news feed. Every entry must help a practicing Korean ophthalmologist answer: _"What actually changed for my clinical or billing decision as of date X, and what hidden trap or denial precedent could catch me?"_

## 1. High-Impact Triage Filter (What Gets Curated vs Dropped)

- **Curate (`decision_impact = practice_or_billing_changing` or `notable_update`)**:
  - MOHW/HIRA drug coverage notices, administrative pre-notices (`행정예고` -> `lifecycle_stage = proposal_open`), DRG daily-fee ZIPs, non-DRG ophthalmic procedure/material fee changes (`S5070`, vitrectomy, laser, OCT/FA, IOLs, MIGS `별지 4` 50%/80%), HIRA `공개심의사례` & `심사지침`, annual `선별집중심사`, and NHIS rare-disease copayment (`산정특례`) changes.
  - HIRA `약평위` & MOHW `건정심` outcomes affecting ophthalmic drugs/devices (`lifecycle_stage = approved_pending_effective` or `proposal_open`).
  - MFDS approvals/label change orders (`변경명령`), safety letters/recalls (drugs & devices/IOLs), NECA `신의료기술`/`혁신의료기술` outcomes (defining legal non-covered vs illegal `임의비급여`).
  - FSS `실손보험 분쟁조정사례`, K-MEDI/KCA ophthalmology dispute precedents, and official Korean court rulings (`court_ruling` from `law.go.kr` / `scourt.go.kr`) across four practice-shaping tracks: indemnity/non-covered billing (`실손보험·비급여`), civil medical malpractice & informed consent (`의료과실·인과관계 추정·설명의무`), administrative sanctions (`신의료기술 시행중단·임의비급여·업무정지`), and criminal medical-law/fraud boundaries (`환자유인·의료광고·면허범위·확정 업무상과실`).
  - Tier-1 international clinical guidelines (AAO PPP, EURETINA, DRCR.net, ESCRS, EGS 6th, WGA, APGG, TFOS DEWS III, PEDIG, NANOS/ICON/MOGAD/NEMOS/IIH, SUN/EULAR/MIWGUC, EUGOGO/ATA-ETA, AJCC/UICC/NCCN/ESMO-EURACAN, BETT/OTS/IGATES), FDA/EMA ophthalmic actions, and practice-changing Tier-1 RCTs/Cochrane reviews.
- **Drop (do not pollute the changelog)**:
  - Promotional society emails, generic press digests, pre-judgment news/police-investigation reports, low-impact local journals (exclude KJO/JKOS), individual rulings that merely repeat an already-curated precedent without shifting clinical/consent/billing standards, and pure typographical/formatting edits (unless attached as an `editorial_wording` artifact revision under an existing `PolicyEvent`).

## 2. Deterministic Curation Workflow

1. **Record source availability first** (never touch clinical tables here):
   ```sh
   uv run oph check-sources
   ```
2. **Collect candidate signals deterministically** using per-source durable checkpoints, overlap, bounded pagination, and a stable orchestration receipt (`--state` and `--receipt` live outside tracked Git):
   ```sh
   uv run oph fetch-signals \
     --state /tmp/oph-signals-state.json \
     --receipt /tmp/oph-signals-receipt.json \
     --out /tmp/oph-signals.json \
     --overlap-days 2 \
     --max-pages 10
   ```
   If `receipt.retry_sources` is non-empty, retry only the failed sources or failed partitions without advancing failed watermarks:
   ```sh
   uv run oph fetch-signals \
     --state /tmp/oph-signals-state.json \
     --receipt /tmp/oph-signals-receipt.json \
     --out /tmp/oph-signals.json \
     --retry-failed
   ```
   Branch on `receipt.outcome`: `no_change` (`is_clean_no_op: true`) requires zero new/changed candidates and 100% complete coverage across all sources; `failed` or `candidates_found_with_gaps` indicates required-source errors or bounded pagination `coverage_gap`s that never masquerade as a clean no-op. Interpret `new_or_changed_signals` rather than reimplementing collection. Inspect available sources, `required` tiers, and key requirements with `uv run oph sources`.
3. **Cache & parse primary artifacts locally** strictly outside tracked Git (never commit `.hwp`, `.pdf`, `.xlsx`, or `.zip` files):
   - For direct HIRA board or attachment fetches, always use the repository's `COLLECTOR_AGENT` (`oph-changelog-collector/0.2`) / `fetch_bytes`—never bare `Mozilla/5.0` or `python-requests` defaults, which HIRA's WAF silently tarpits.
   - Parse cached HIRA 2-column HWPs (`rhwp export-tables --json`), DRG ZIP/XLSX, or HTML notices/cases:
     ```sh
     uv run oph parse-notice <local-cache-path>/<file>
     ```
   - Separate true substantive changes from restated carry-forward clauses before editing `data/`:
     ```sh
     uv run oph diff-clauses <local-cache-path>/old.txt <local-cache-path>/new.txt
     ```
4. **Author structured 4-layer updates** across `data/` and `content/`:
   - Attach follow-up files (`수정2`, DRG operational ZIP, Q&A) to the existing `PolicyEvent` with incremented `attachment_version` rather than creating a duplicate event.
   - Deduplicate court rulings (`court_ruling`) at three levels: collapse duplicate `law.go.kr` `precSeq` IDs for the same `(court, docket)`, attach `law.go.kr` full text to an existing `scourt_major_rulings` `PolicyEvent` when later published, and link appellate/Supreme Court reversals or affirmations to prior-instance events via `supersedes_event_id` (or anchor on the finalized upper-court ruling) rather than listing redundant lower-court duplicates.
   - Link finalized notices back to tracked `행정예고` via `proposal_notice_number`.
   - Always set `decision_impact`, `lifecycle_stage`, concise `before_vs_after_ko`, and explicit `pitfall_warnings` when a denial precedent, `실손보험` exclusion, `약가유연계약 표시가` caveat, or consent trap exists.
   - Set `observed_at` to the artifact's actual publication date, never today's crawl date.
   - Keep `status: "unverified_gap"` with `checked_artifact_ids` whenever approval exists without verified coverage.
   - In topic prose, use `{{assertion_id#evidence_id}}` to cite one supporting item or linked precedent when the full set behind `{{assertion_id}}` covers several different decisions.
5. **Verify locally before opening a PR**: Run `.agents/skills/verify-oph-changelog/SKILL.md` end-to-end. Open a GitHub PR with affected entities, clause diff, freshness summary, and official links for official OpenAI Codex GitHub App review.

## 3. Upstream Rights Boundary (Public vs Private Overlay)

| Upstream License Class                                                                                                                           | Allowed in Public `oph-changelog`                                                                                                                              | Full-Text / Binary Home                                                                     |
| ------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| `copyright_exempt_kr_law` (statutes, MOHW 고시, 행정예고, 심사지침 공고)                                                                         | Structured facts, clause diffs, short excerpts, official URLs + SHA-256                                                                                        | Never commit raw `.hwp`/`.pdf`/`.xlsx`/`.zip` to Git                                        |
| `kogl_1` / `cc_by` / `cc0` (`data.go.kr` OpenAPIs, openFDA, EMA S01, TFOS DEWS III, NEMOS, IIH)                                                  | Structured facts & summaries with mandatory attribution + official URL                                                                                         | Local gitignored cache only                                                                 |
| `kogl_4_link_only` (MOHW 건정심 PDFs) & `proprietary_metadata_only` (AAO PPP, AJCC, NCCN, EURETINA, ESCRS, FSS, K-MEDI, KCA, paywalled journals) | **Metadata, revision dates, structured numeric facts, and official links ONLY.** Never mirror full text or feed AAO PPP body text into automated LLM pipelines | Separate private personal overlay repository (merged locally only via `oph personal-query`) |

## 4. Prioritized Backfill Playbook (Run On Demand)

When running historical backfill, execute in clinically prioritized tiers—one clean, reviewable PR per subtopic:

- **Core high-impact tier (2020–2026)**: Retina anti-VEGF full history + HIRA denial precedents; Cataract DRG multi-year fees + IOL deduction rules + FSS 실손 cases; Glaucoma novel drops & MIGS `별지 4` selective reimbursement.
- **Broad subspecialty tier**: Cornea (dry eye/keratoplasty), Pediatric/Strabismus denials, Oculoplastics (ptosis/TED), Uveitis biologics, Neuro-oph (NMOSD/MOGAD), Ocular oncology/trauma.
- **Historical tail (2015–2019)**: Earlier policy inflection points, landmark trials, and international guideline revision history.
