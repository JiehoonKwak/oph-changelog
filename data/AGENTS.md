# Clinical & Regulatory Data Review Rules (`data/`)

## Code Review Rules

When reviewing changes under `data/`, judge whether the structured clinical, regulatory, fee, and dispute records are **truthful, complete, and decision-useful for a Korean ophthalmologist**.

### What to Flag (P0 / P1)

- **Primary-Source Fidelity (P0)**: Any numeric cutoff, drug strength/route, indication, fee total, copayment rate, or effective date that contradicts the cited primary source or over-generalizes across strengths/indications/formulary tracks.
- **Omitted Denial or Dispute Pitfalls (P0)**: Adding or revising a coverage rule without linking known HIRA denial precedents (`공개심의사례`), private-indemnity (`실손보험`) exclusion precedents, or informed-consent traps that materially qualify the rule.
- **Carry-Forward vs Substantive Diff Errors (P1)**: Marking restated carry-forward clauses as `substantive_change`, splitting a follow-up operational file (`수정`, DRG daily-fee ZIP) into a second `PolicyEvent`, or omitting `proposal_notice_number` when finalizing a tracked `행정예고`.
- **Bi-Temporal & Publication-Date Accuracy (P1)**: Setting `observed_at` to today's crawl date instead of the artifact's actual publication date (hiding historical records under `known_at` queries), or conflating `proposal_open` / `approved_pending_effective` with `effective_current`.
- **Pricing Caveat Omission (P1)**: Reporting `약가유연계약` public display prices (`표시가`) as net prices, or reporting formula estimates without comparing against the official HIRA operational fee table.

### Explicit Safe Paths (Do Not Flag)

- Metadata-only records (`kogl_4_link_only`, `proprietary_metadata_only`) that intentionally omit full text and provide only structured numeric facts + official links are required by upstream rights—do not ask for full-text quotes.
- Routine `decision_impact: "operational_clarification"` or `"refresh_or_editorial"` entries do not require rewriting clinical narratives.
