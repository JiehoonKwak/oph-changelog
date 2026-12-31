# Clinical & Regulatory Data Review Rules (`data/`)

## Code Review Rules

When reviewing changes under `data/`, judge whether the structured clinical, regulatory, fee, and dispute records are **truthful, complete, and decision-useful for a Korean ophthalmologist**.

### What to Flag (P0 / P1)

_(Extends root `AGENTS.md` review rules with `data/`-specific checks.)_

- **Omitted Denial or Dispute Pitfalls (P0)**: Adding or revising a coverage rule without linking known HIRA denial precedents (`공개심의사례`), private-indemnity (`실손보험`) exclusion precedents, or informed-consent traps that materially qualify the rule.
- **Tracked Pre-Notice Linkage (P1)**: Omitting `proposal_notice_number` when finalizing a tracked `행정예고`.
- **Bi-Temporal Publication-Date Accuracy (P1)**: Setting `observed_at` to today's crawl date instead of the artifact's actual publication date (hiding historical records under `known_at` queries), or conflating `approved_pending_effective` with `effective_current`.
- **Formula-Estimate Comparison (P1)**: Reporting formula estimates without comparing against the official HIRA operational fee table.

### Explicit Safe Paths (Do Not Flag)

- Metadata-only records (`kogl_4_link_only`, `proprietary_metadata_only`) that intentionally omit full text and provide only structured numeric facts + official links are required by upstream rights—do not ask for full-text quotes.
- Routine `decision_impact: "operational_clarification"` or `"refresh_or_editorial"` entries do not require rewriting clinical narratives.
